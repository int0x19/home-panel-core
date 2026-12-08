"""Explicit single-credential candidate Send over the existing flash Upload API."""

import asyncio
from dataclasses import replace

from .json_codec import encode_document
from .protocol import (
    CLIMATE_JSON_READBACK,
    LIGHT_JSON_SOURCES, LIGHT_MIXED_SOURCES, LIGHT_READBACK_WRITE, LIGHT_RUNTIME_SOURCE, MAX_DOCUMENT_BYTES, UINT32_MAX,
    CandidateConflict, CandidateSendResult, FileInfo,
    IdentityMismatch, OutcomeUnknown, PanelError, PanelHTTPError, ProtocolError,
    RuntimeSnapshot, Source, TransportError,
)
from .runtime_model.panel_runtime import DEFAULT_LIMITS, decode_document, validate_document


def _ready(snapshot):
    state = snapshot.status
    required = {"capabilities.v1", "flash-maintenance.v1", "write-base.v1", "export.v1"}
    if (state.storage != "flash-nvs" or not required <= state.features or
            state.write_base_sha256 is None or state.flash_write is None):
        raise ProtocolError("Guarded flash candidate upload is unavailable")
    if (not state.storage_ready or state.busy or state.restarting or not state.flash_write.ready):
        raise CandidateConflict("Flash is not idle and writable; inspect status before sending")
    if state.revision >= UINT32_MAX - 1 or int(state.storage_generation) == 2**64 - 1:
        raise CandidateConflict("Configuration counters are exhausted")
    if state.flash_write.high_water_revision < max(info.revision for info in state.files):
        raise ProtocolError("Flash revision metadata is inconsistent")


def _same_import(expected, actual):
    if expected != actual:
        raise CandidateConflict("Imported panel snapshot changed; reload and review the draft")


def _light_bindings(document, caps, compiled):
    if compiled is None:
        raise ValueError
    sources = {}
    placements = 0
    for room in document["rooms"]:
        seen = set()
        for widget in room["widgets"]:
            if widget["type"] != "light":
                continue
            source = {key: value for key, value in widget["settings"].items() if key != "name"}
            if not compiled.matches(source, runtime_source=caps.runtime_light_source):
                raise ValueError
            entity = source["entity"]
            if entity in seen or source != sources.setdefault(entity, source):
                raise ValueError
            seen.add(entity)
            placements += 1
    if placements != 1 and not (caps.mixed_light_sources and len(sources) == 2 and compiled.entity in sources):
        raise ValueError
    return len(sources)


def _model(data, snapshot):
    caps = snapshot.capabilities
    limits = replace(DEFAULT_LIMITS, **{name: caps.limit(key) for name, key in (
        ("document_bytes", "document_bytes"), ("rooms", "rooms"), ("room_pages", "room_pages"),
        ("widgets", "widgets"), ("views", "views"), ("attention_sources", "attention_sources"),
        ("bindings", "entity_bindings"), ("string_bytes", "string_bytes"), ("depth", "depth"), ("nodes", "nodes"))})
    try:
        document = decode_document(data, limits)
        # The marker is transport metadata, not a document feature.
        features = caps.features - {CLIMATE_JSON_READBACK, LIGHT_READBACK_WRITE, LIGHT_RUNTIME_SOURCE, LIGHT_MIXED_SOURCES,
                                    LIGHT_JSON_SOURCES, "widget.light"}
        light = caps.validation.read_only_light if LIGHT_READBACK_WRITE in caps.features else None
        json_lights = caps.validation.json_lights if LIGHT_JSON_SOURCES in caps.features else None
        requires_light = (isinstance(document, dict) and isinstance(document.get("requires"), list)
                          and "widget.light" in document["requires"])
        if requires_light and (light is not None or json_lights is not None):
            features |= {"widget.light"}
            # Allow the maximum attribute inventory while parsing, then deduct
            # four for each actual light binding (never for an unused slot).
            extra = 4 * json_lights.max_sources if json_lights is not None else 8 if caps.mixed_light_sources else 4
            limits = replace(limits, bindings=limits.bindings + extra)
        requires_climate = (isinstance(document, dict) and isinstance(document.get("requires"), list)
                            and "widget.climate" in document["requires"])
        if requires_climate and caps.json_climate:
            features |= {"widget.climate"}
            # The wire has two HA subscriptions per climate, but flash limits
            # the number of unique entity IDs. Enforce that limit after parsing.
            limits = replace(limits, bindings=limits.bindings + caps.limit("entity_bindings"))
        report = validate_document(document, limits=limits, supported_features=features)
        if requires_climate:
            widgets = [widget for room in document["rooms"] for widget in room["widgets"]]
            climates = [widget["settings"] for widget in widgets if widget["type"] == "climate"]
            if (not climates or any("climate" in settings for settings in climates) or
                    len({widget["settings"]["entity"] for widget in widgets}) > caps.limit("entity_bindings")):
                raise ValueError
        if requires_light and json_lights is not None:
            _check_json_lights(document, caps, json_lights)
        elif requires_light:
            if report["bindings"] - 4 * _light_bindings(document, caps, light) > caps.limit("entity_bindings"):
                raise ValueError
        if encode_document(document) != data:
            raise ValueError
    except (ValueError, ProtocolError):
        raise ValueError("Candidate must be canonical supported runtime JSON within panel limits") from None
    return report["revision"], report["sha256"]


def _check_json_lights(document, caps, inventory):
    sources = {}
    entities = set()
    for room in document["rooms"]:
        local = set()
        for widget in room["widgets"]:
            settings = widget["settings"]
            entity = settings["entity"]
            if entity in local:
                raise ValueError
            local.add(entity)
            entities.add(entity)
            if widget["type"] == "light":
                profile = inventory.profile({key: value for key, value in settings.items() if key != "name"})
                if profile != sources.setdefault(entity, profile):
                    raise ValueError
    # Flash counts unique primary sources, not the HA attribute subscriptions.
    if not 0 < len(sources) <= inventory.max_sources or len(entities) > caps.limit("entity_bindings"):
        raise ValueError


def _after_candidate_change(before, after, info, high_water_revision):
    state = after.status
    if (state.write_base_sha256 is None or state.write_base_sha256 == before.status.write_base_sha256 or
            before.capabilities != after.capabilities):
        raise ProtocolError("Candidate write-base or capabilities did not match the receipt")
    files = list(before.status.files)
    files[list(Source).index(Source.CANDIDATE)] = info
    predicted = replace(before.status, revision=before.status.revision + 1,
        storage_generation=str(int(before.status.storage_generation) + 1),
        write_base_sha256=state.write_base_sha256, files=tuple(files),
        flash_write=replace(before.status.flash_write, high_water_revision=high_water_revision))
    if state != predicted:
        raise ProtocolError("Storage changed beyond the acknowledged candidate operation")


async def send_candidate(client, data: bytes, expected: RuntimeSnapshot) -> CandidateSendResult:
    if not isinstance(data, bytes) or not 1 <= len(data) <= MAX_DOCUMENT_BYTES:
        raise ValueError("Candidate must be nonempty bounded bytes")
    if not isinstance(expected, RuntimeSnapshot):
        raise ValueError("An imported panel snapshot is required")
    if client._expected_device_id is None or client._expected_device_id != expected.capabilities.device_id:
        raise IdentityMismatch("Candidate Send requires the explicitly paired panel identity")
    _ready(expected)
    revision, sha256 = _model(data, expected)
    info = FileInfo(True, True, 1, 0, len(data), revision, sha256)
    old = expected.status.file(Source.CANDIDATE)
    already_staged = old == info
    if old.present and not already_staged:
        raise CandidateConflict("Discard the existing candidate explicitly before sending another")
    if not already_staged and revision <= expected.status.flash_write.high_water_revision:
        raise CandidateConflict("Candidate revision must exceed the flash high-water revision")
    attempted = False
    try:
        async with asyncio.timeout(client._timeout), client._lock:
            before = await client._snapshot()
            _same_import(expected, before)
            _ready(before)
            if not already_staged:
                attempted = True
                try:
                    _, receipt = await client._job("upload", expected.status, data, raw=True, candidate=True)
                except PanelHTTPError:
                    attempted = False  # Definitive pre-queue refusal; polling failures are OutcomeUnknown.
                    raise
                if receipt["status"] != 200:
                    if receipt["revision"] == before.status.revision and receipt["status"] in {400, 409, 413}:
                        attempted = False
                        raise PanelHTTPError(receipt["status"])
                    raise OutcomeUnknown("Candidate storage result is unverified; inspect status, do not retry")
            after = await client._snapshot()
            if already_staged:
                _same_import(before, after)
            else:
                _after_candidate_change(before, after, info, revision)
            exported = await client._export(Source.CANDIDATE, after.status)
            if exported.data != data:
                raise ProtocolError("Candidate readback differs from sent bytes")
            final = await client._snapshot()
            _same_import(after, final)
            return CandidateSendResult(revision, sha256, len(data), not already_staged, final)
    except TimeoutError:
        if attempted:
            raise OutcomeUnknown("Candidate Send timed out; inspect status, do not retry") from None
        raise TransportError("Candidate verification timed out") from None
    except PanelError:
        if attempted:
            raise OutcomeUnknown("Candidate Send was not verified; inspect status, do not retry") from None
        raise
