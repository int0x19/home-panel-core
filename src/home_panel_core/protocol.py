"""Bounded transport framing; widget/schema validation stays in the shared model."""

from dataclasses import dataclass, field
from enum import StrEnum
import json
import math
import re
from typing import Mapping, Protocol

API = "/panel/runtime/api/"
MAX_DOCUMENT_BYTES = 65536
MAX_METADATA_BYTES = 16384
LIGHT_READBACK_WRITE = "light-readback-write.v1"
LIGHT_RUNTIME_SOURCE = "light-runtime-source.v1"
LIGHT_MIXED_SOURCES = "light-mixed-sources.v1"
LIGHT_JSON_SOURCES = "light-json-sources.v1"
CLIMATE_JSON_READBACK = "climate-json-readback.v1"
APPLIANCE_JSON_READBACK = "appliance-json-readback.v1"
JSON_LIGHT_PROFILES = frozenset({"dimmer", "color_temp", "rgb", "rgb_color_temp"})
UINT32_MAX = 4294967295
_DIGEST = re.compile(r"[0-9a-f]{64}")
_NONCE = re.compile(r"[0-9a-f]{32}")
_FEATURE = re.compile(r"[a-z][a-z0-9_.-]{0,63}")
_DEVICE_ID = re.compile(r"esp32-efuse-([0-9a-f]{12})")


class PanelError(Exception):
    """Errors contain fixed descriptions, never device text, URLs or credentials."""


class ProtocolError(PanelError):
    pass


class TransportError(PanelError):
    pass


class IdentityMismatch(PanelError):
    pass


class OutcomeUnknown(PanelError):
    """A job may have run, including candidate storage; do not resubmit automatically."""


class CandidateConflict(PanelError):
    """The imported baseline or existing candidate no longer permits this Send."""


class PanelHTTPError(PanelError):
    def __init__(self, status: int):
        self.status = status
        super().__init__(f"Panel API returned HTTP {status}")


class Source(StrEnum):
    ACTIVE = "active"
    CANDIDATE = "candidate"
    BACKUP = "backup"


@dataclass(frozen=True)
class HTTPResponse:
    status: int
    headers: tuple[tuple[str, str], ...]
    body: bytes = field(repr=False)

    def header(self, name: str) -> str | None:
        values = [value for key, value in self.headers if key.lower() == name.lower()]
        if len(values) > 1:
            raise ProtocolError("Duplicate protocol response header")
        return values[0] if values else None


class Transport(Protocol):
    async def request(self, method: str, path: str, *, headers: Mapping[str, str],
                      body: bytes | None, max_bytes: int) -> HTTPResponse: ...


def integer(value, label: str, minimum=0, maximum=UINT32_MAX - 1) -> int:
    if type(value) is not int or not minimum <= value <= maximum:
        raise ProtocolError(f"Invalid {label}")
    return value


def boolean(value, label: str) -> bool:
    if type(value) is not bool:
        raise ProtocolError(f"Invalid {label}")
    return value


def digest(value) -> str:
    if not isinstance(value, str) or not _DIGEST.fullmatch(value):
        raise ProtocolError("Invalid content digest")
    return value


def nonce(value) -> str:
    if not isinstance(value, str) or not _NONCE.fullmatch(value):
        raise ProtocolError("Invalid runtime session")
    return value


def device_identifier(value) -> str:
    match = _DEVICE_ID.fullmatch(value) if isinstance(value, str) else None
    if not match or int(match[1][:2], 16) & 1 or int(match[1], 16) == 0:
        raise ProtocolError("Invalid stable panel identity")
    return value


def names(value, label: str, maximum=256) -> tuple[str, ...]:
    if (not isinstance(value, list) or len(value) > maximum or
            any(not isinstance(item, str) or not _FEATURE.fullmatch(item) for item in value) or
            len(set(value)) != len(value)):
        raise ProtocolError(f"Invalid {label}")
    return tuple(value)


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProtocolError("Duplicate JSON key")
        result[key] = value
    return result


def _constant(_value):
    raise ProtocolError("Non-finite JSON value")


def json_object(data: bytes, maximum: int = MAX_METADATA_BYTES) -> dict:
    if not isinstance(data, bytes) or not data or len(data) > maximum:
        raise ProtocolError("Empty or oversized JSON response")
    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=_object, parse_constant=_constant)
        pending, nodes = [(value, 0)], 0
        while pending:
            item, depth = pending.pop()
            nodes += 1
            if depth > 16 or nodes > 16384:
                raise ProtocolError("Response exceeds JSON depth/node budget")
            if isinstance(item, str):
                item.encode("utf-8")
            elif isinstance(item, dict):
                pending.extend((entry, depth + 1) for pair in item.items() for entry in pair)
            elif isinstance(item, list):
                pending.extend((entry, depth + 1) for entry in item)
            elif isinstance(item, float) and not math.isfinite(item):
                raise ProtocolError("Non-finite JSON value")
    except (ValueError, UnicodeError, RecursionError):
        raise ProtocolError("Invalid JSON response") from None
    if not isinstance(value, dict):
        raise ProtocolError("Expected JSON object")
    return value


@dataclass(frozen=True)
class FileInfo:
    present: bool
    valid: bool
    status: int
    model_status: int
    bytes: int
    revision: int
    sha256: str

    @classmethod
    def parse(cls, value, maximum: int):
        if not isinstance(value, dict):
            raise ProtocolError("Missing file metadata")
        present = boolean(value.get("present"), "file presence")
        valid = boolean(value.get("valid"), "file validity")
        size = integer(value.get("bytes"), "file bytes", maximum=2**64 - 1)
        revision = integer(value.get("revision"), "document revision", maximum=UINT32_MAX)
        sha = value.get("sha256")
        if sha != "":
            digest(sha)
        if valid and (not present or not 0 < size <= maximum or not revision or not sha):
            raise ProtocolError("Inconsistent valid file metadata")
        return cls(present, valid, integer(value.get("status"), "file status"),
                   integer(value.get("model_status"), "model status"), size, revision, sha)


@dataclass(frozen=True)
class FlashWriteState:
    writable: bool
    pending_trial: bool
    uncertain: bool
    high_water_revision: int
    storage_status: int
    storage_warnings: int

    @property
    def ready(self) -> bool:
        return (self.writable and not self.pending_trial and not self.uncertain and
                self.storage_status == 0 and self.storage_warnings == 0)

    @classmethod
    def parse(cls, value):
        keys = ("writable", "pending_trial", "uncertain", "high_water_revision", "storage_status", "storage_warnings")
        if not all(key in value for key in keys):
            return None  # Older/incomplete metadata stays readable, never send-ready.
        return cls(*(boolean(value[key], key) for key in keys[:3]),
                   *(integer(value[key], key, maximum=UINT32_MAX) for key in keys[3:]))


@dataclass(frozen=True)
class FlashBootState:
    apply_enabled: bool
    phase: int

    @classmethod
    def parse(cls, value):
        if not all(key in value for key in ("apply_enabled", "boot_phase")):
            return None
        return cls(boolean(value["apply_enabled"], "flash trials"),
                   integer(value["boot_phase"], "flash boot phase", maximum=UINT32_MAX))


@dataclass(frozen=True)
class RuntimeStatus:
    session_id: str = field(repr=False)
    revision: int
    max_bytes: int
    features: frozenset[str]
    sd_ready: bool
    busy: bool
    restarting: bool
    dispatch_enabled: bool
    loaded_source: str
    loaded_revision: int
    export_lifetime_ms: int | None
    files: tuple[FileInfo, ...]
    device_id: str | None = None
    storage: str = "sd-files"
    storage_available: bool | None = None
    storage_generation: str | None = None
    write_base_sha256: str | None = None
    flash_write: FlashWriteState | None = None
    flash_boot: FlashBootState | None = None

    @property
    def storage_ready(self) -> bool:
        return self.sd_ready if self.storage_available is None else self.storage_available

    @property
    def management_ready(self) -> bool:
        return False

    @property
    def authority(self) -> str:
        return "unreported"

    def file(self, source: Source) -> FileInfo:
        return self.files[list(Source).index(Source(source))]

    @classmethod
    def parse(cls, value: dict):
        if type(value.get("version")) is not int or value["version"] != 1:
            raise ProtocolError("Unsupported runtime API version")
        session = nonce(value.get("session_id"))
        if value.get("csrf") != session:
            raise ProtocolError("Runtime session and nonce disagree")
        maximum = integer(value.get("max_bytes"), "input ceiling", 1, MAX_DOCUMENT_BYTES)
        features = names(value.get("features", []), "API features", 64)
        device_id = None
        if "capabilities.v1" in features and value.get("device_id") is not None:
            device_id = device_identifier(value["device_id"])
        lifetime = value.get("export_lifetime_ms")
        if "export.v1" in features:
            lifetime = integer(lifetime, "export lifetime", 1)
        sd_ready = boolean(value.get("sd_ready"), "SD status")
        storage = value.get("storage", "sd-files")
        if storage not in ("sd-files", "flash-nvs"):
            raise ProtocolError("Unsupported configuration storage")
        storage_ready = sd_ready
        generation = None
        loaded_sources = {"builtin", "file", "backup"}
        if storage == "flash-nvs":
            if "flash-maintenance.v1" not in features:
                raise ProtocolError("Flash storage feature is unavailable")
            storage_ready = boolean(value.get("storage_ready"), "storage status")
            generation = value.get("storage_generation")
            if (not isinstance(generation, str) or not 1 <= len(generation) <= 20 or
                    not generation.isascii() or not generation.isdecimal() or
                    (len(generation) > 1 and generation[0] == "0") or int(generation) > 2**64 - 1):
                raise ProtocolError("Invalid flash storage generation")
            loaded_sources = {"builtin", "flash-confirmed", "flash-previous", "flash-trial"}
        elif "storage_ready" in value:
            storage_ready = boolean(value["storage_ready"], "storage status")
            if storage_ready != sd_ready:
                raise ProtocolError("SD and configuration storage status disagree")
        if "flash-maintenance.v1" in features and storage != "flash-nvs":
            raise ProtocolError("Flash storage profile is missing")
        write_base = None
        if "write-base.v1" in features:
            if storage != "flash-nvs" or "write_base_sha256" not in value:
                raise ProtocolError("Missing flash write-base profile")
            if value["write_base_sha256"] is not None:
                write_base = digest(value["write_base_sha256"])
        loaded = value.get("loaded_source")
        if not isinstance(loaded, str) or loaded not in loaded_sources:
            raise ProtocolError("Invalid loaded source")
        return cls(session, integer(value.get("revision"), "operation revision"), maximum,
                   frozenset(features), sd_ready,
                   boolean(value.get("busy"), "busy status"), boolean(value.get("restarting"), "restart status"),
                   boolean(value.get("dispatch_enabled"), "dispatch status"), loaded,
                   integer(value.get("loaded_revision"), "loaded document revision", maximum=UINT32_MAX), lifetime,
                   tuple(FileInfo.parse(value.get(key), maximum) for key in (*Source, "temporary")), device_id,
                   storage, storage_ready, generation, write_base,
                   FlashWriteState.parse(value) if storage == "flash-nvs" else None,
                   FlashBootState.parse(value) if storage == "flash-nvs" else None)


@dataclass(frozen=True)
class ReadOnlyLight:
    entity: str
    min_color_temperature: int
    max_color_temperature: int

    def matches(self, settings: dict, *, runtime_source: bool) -> bool:
        if set(settings) != {"entity", "light_type", "min_color_temperature", "max_color_temperature"}:
            return False
        if settings["light_type"] != "rgb_color_temp":
            return False
        try:
            source = self.parse({key: value for key, value in settings.items() if key != "light_type"})
        except ProtocolError:
            return False
        if source.entity == self.entity:
            return source == self
        return runtime_source and 1000 <= source.min_color_temperature < source.max_color_temperature <= 40000

    @classmethod
    def parse(cls, value):
        if (not isinstance(value, dict) or set(value) != {"entity", "min_color_temperature", "max_color_temperature"}
                or not isinstance(value["entity"], str) or len(value["entity"]) > 127
                or not re.fullmatch(r"light\.[a-z0-9_]+", value["entity"])):
            raise ProtocolError("Invalid read-only light source")
        minimum = integer(value["min_color_temperature"], "minimum Kelvin", 1, 0x7FFFFFFF)
        maximum = integer(value["max_color_temperature"], "maximum Kelvin", 1, 0x7FFFFFFF)
        if minimum >= maximum:
            raise ProtocolError("Invalid read-only light range")
        return cls(value["entity"], minimum, maximum)


@dataclass(frozen=True)
class JsonLightInventory:
    profiles: tuple[str, ...]
    max_sources: int
    min_kelvin: int
    max_kelvin: int

    @classmethod
    def parse(cls, value):
        if not isinstance(value, dict) or set(value) != {"profiles", "max_sources", "min_kelvin", "max_kelvin"}:
            raise ProtocolError("Invalid JSON light inventory")
        profiles = names(value["profiles"], "JSON light profiles", len(JSON_LIGHT_PROFILES))
        minimum = integer(value["min_kelvin"], "minimum Kelvin", 1000, 40000)
        maximum = integer(value["max_kelvin"], "maximum Kelvin", 1000, 40000)
        if not profiles or not set(profiles) <= JSON_LIGHT_PROFILES or minimum >= maximum:
            raise ProtocolError("Unsupported JSON light inventory")
        return cls(profiles, integer(value["max_sources"], "JSON light source limit", 1, 4), minimum, maximum)

    def profile(self, settings: dict) -> tuple[str, str, int, int]:
        if set(settings) - {"entity", "light_type", "min_color_temperature", "max_color_temperature"}:
            raise ProtocolError("Invalid JSON light settings")
        entity = settings.get("entity")
        kind = settings.get("light_type", "dimmer")
        minimum = integer(settings.get("min_color_temperature", 2700), "minimum Kelvin", 1, 0x7FFFFFFF)
        maximum = integer(settings.get("max_color_temperature", 6500), "maximum Kelvin", 1, 0x7FFFFFFF)
        if (not isinstance(entity, str) or len(entity) > 127 or not re.fullmatch(r"light\.[a-z0-9_]+", entity) or
                kind not in self.profiles or minimum >= maximum or
                (kind in {"color_temp", "rgb_color_temp"} and not self.min_kelvin <= minimum < maximum <= self.max_kelvin)):
            raise ProtocolError("Unsupported JSON light source")
        return entity, kind, minimum, maximum


@dataclass(frozen=True)
class JsonApplianceInventory:
    max_humidifiers: int
    max_sockets: int

    @classmethod
    def parse(cls, value):
        if not isinstance(value, dict) or set(value) != {"max_humidifiers", "max_sockets"}:
            raise ProtocolError("Invalid JSON appliance inventory")
        return cls(integer(value["max_humidifiers"], "humidifier source limit", 1, 2),
                   integer(value["max_sockets"], "socket source limit", 1, 1))


@dataclass(frozen=True)
class DecoderInventory:
    action_icons: tuple[str, ...]
    interactions: tuple[str, ...]
    font_sizes: tuple[int, ...]
    layout_keys: tuple[str, ...]
    theme_keys: tuple[str, ...]
    read_only_light: ReadOnlyLight | None = None
    json_lights: JsonLightInventory | None = None
    json_appliances: JsonApplianceInventory | None = None

    @classmethod
    def parse(cls, value):
        if not isinstance(value, dict):
            raise ProtocolError("Missing decoder inventory")
        fonts = value.get("font_sizes")
        if not isinstance(fonts, list) or not 1 <= len(fonts) <= 16:
            raise ProtocolError("Invalid font inventory")
        fonts = tuple(integer(size, "font size", 1, 128) for size in fonts)
        if len(set(fonts)) != len(fonts):
            raise ProtocolError("Duplicate font size")
        light = value.get("read_only_light")
        json_lights = value.get("json_lights")
        json_appliances = value.get("json_appliances")
        return cls(names(value.get("action_icons"), "action icons", 64),
                   names(value.get("interactions"), "action interactions", 16), fonts,
                   names(value.get("layout_keys"), "layout keys"), names(value.get("theme_keys"), "theme keys"),
                   ReadOnlyLight.parse(light) if light is not None else None,
                   JsonLightInventory.parse(json_lights) if json_lights is not None else None,
                   JsonApplianceInventory.parse(json_appliances) if json_appliances is not None else None)


@dataclass(frozen=True)
class RuntimeCapabilities:
    device_id: str
    session_id: str = field(repr=False)
    schema_versions: tuple[int, ...]
    features: frozenset[str]
    widget_types: tuple[str, ...]
    room_kinds: tuple[str, ...]
    width: int
    height: int
    limits: tuple[tuple[str, int], ...]
    limits_measured_on_device: bool
    validation: DecoderInventory
    preview_compiled: bool
    assets_inventory_complete: bool

    @property
    def runtime_light_source(self) -> bool:
        return LIGHT_RUNTIME_SOURCE in self.features

    @property
    def mixed_light_sources(self) -> bool:
        return LIGHT_MIXED_SOURCES in self.features

    @property
    def json_climate(self) -> bool:
        return CLIMATE_JSON_READBACK in self.features

    @property
    def management_ready(self) -> bool:
        return False

    @property
    def deployment_ready(self) -> bool:
        return False

    @property
    def authority(self) -> str:
        return "unmanaged"

    def limit(self, name: str) -> int:
        return dict(self.limits)[name]

    @classmethod
    def parse(cls, value):
        if (value.get("format") != "home-panel-capabilities" or
                integer(value.get("metadata_version"), "metadata version", 1) != 1 or
                integer(value.get("protocol_version"), "protocol version", 1) != 1 or
                value.get("target") not in ("esp32-action-preview", "esp32-readings-preview") or
                value.get("config_format") != "home-panel-runtime" or
                value.get("identity_source") != "esp32-efuse-mac48"):
            raise ProtocolError("Unsupported capability profile")
        schemas = value.get("schema_versions")
        if not isinstance(schemas, list) or not 1 <= len(schemas) <= 8:
            raise ProtocolError("Invalid schema inventory")
        schemas = tuple(integer(version, "schema version", 1) for version in schemas)
        if len(set(schemas)) != len(schemas):
            raise ProtocolError("Duplicate schema version")
        display, limits, runtime = value.get("display"), value.get("limits"), value.get("runtime")
        assets, authority = value.get("assets"), value.get("authority")
        if not all(isinstance(item, dict) for item in (display, limits, runtime, assets, authority)):
            raise ProtocolError("Missing capability sections")
        preview = boolean(runtime.get("preview_compiled"), "preview compilation")
        for state in (runtime.get("production_rooms"), runtime.get("dispatch_enabled"), value.get("management_ready"),
                      value.get("deployment_ready"), authority.get("enforced"), assets.get("upload")):
            if boolean(state, "unsupported management/dispatch flag"):
                raise ProtocolError("Unsupported managed/production capability profile")
        if authority.get("mode") != "unmanaged" or assets.get("source") != "firmware":
            raise ProtocolError("Unsupported authority/asset profile")
        fields = ("document_bytes", "scratch_bytes", "model_bytes", "presentation_bytes", "rooms", "room_pages",
                  "widgets", "entity_bindings", "subscriptions", "views", "attention_sources", "string_bytes",
                  "id_bytes", "depth", "nodes")
        parsed_limits = tuple((key, integer(limits.get(key), "capability limit")) for key in fields)
        if not 0 < limits["document_bytes"] <= MAX_DOCUMENT_BYTES:
            raise ProtocolError("Unsupported document ceiling")
        features = frozenset(names(value.get("features"), "configuration features", 64))
        widgets = names(value.get("widget_types"), "widget types", 64)
        if value["target"] == "esp32-readings-preview":
            required = {"rooms.v1", "style.v1", "widget.action", "action-pages.v1", "script-controls.v1",
                        "widget.sensor", "widget.status", "sensor-groups.v1"}
            if (not required <= features or set(widgets) != {"action", "sensor", "status"} or
                    not 0 < limits["entity_bindings"] <= limits["widgets"] or
                    limits["subscriptions"] != limits["entity_bindings"] or
                    limits["views"] or limits["attention_sources"]):
                raise ProtocolError("Inconsistent readings capability profile")
        validation = DecoderInventory.parse(value.get("validation"))
        if validation.read_only_light is not None and (value["target"] != "esp32-readings-preview" or
                "widget.light" in features or 1 not in schemas or not preview):
            raise ProtocolError("Unsupported read-only light profile")
        if LIGHT_READBACK_WRITE in features and validation.read_only_light is None:
            raise ProtocolError("Missing read-only light write profile")
        if LIGHT_RUNTIME_SOURCE in features and LIGHT_READBACK_WRITE not in features:
            raise ProtocolError("Missing opt-in light write profile")
        if LIGHT_MIXED_SOURCES in features and LIGHT_RUNTIME_SOURCE not in features:
            raise ProtocolError("Missing opt-in runtime source for mixed lights")
        if (LIGHT_JSON_SOURCES in features) != (validation.json_lights is not None):
            raise ProtocolError("Missing JSON light marker or inventory")
        if validation.json_lights is not None and (value["target"] != "esp32-readings-preview" or
                validation.read_only_light is not None or "widget.light" in features or 1 not in schemas or not preview or
                validation.json_lights.max_sources > limits["entity_bindings"]):
            raise ProtocolError("Inconsistent JSON light capability profile")
        if "widget.climate" in features or (CLIMATE_JSON_READBACK in features and (
                value["target"] != "esp32-readings-preview" or not preview or 1 not in schemas or
                validation.read_only_light is not None)):
            raise ProtocolError("Inconsistent JSON climate capability profile")
        if ((APPLIANCE_JSON_READBACK in features) != (validation.json_appliances is not None) or
                {"widget.humidifier", "widget.socket"} & features or
                (validation.json_appliances is not None and (value["target"] != "esp32-readings-preview" or
                 not preview or 1 not in schemas or validation.read_only_light is not None))):
            raise ProtocolError("Inconsistent JSON appliance capability profile")
        return cls(device_identifier(value.get("device_id")), nonce(value.get("session_id")), schemas,
                   features, widgets, names(value.get("room_kinds"), "room kinds", 16),
                   integer(display.get("width"), "display width", 1, 4096),
                   integer(display.get("height"), "display height", 1, 4096), parsed_limits,
                   boolean(value.get("limits_measured_on_device"), "measured limits flag"),
                   validation, preview,
                   boolean(assets.get("inventory_complete"), "asset inventory flag"))


@dataclass(frozen=True)
class RuntimeSnapshot:
    status: RuntimeStatus
    capabilities: RuntimeCapabilities


@dataclass(frozen=True)
class ExportedDocument:
    source: Source
    revision: int
    sha256: str
    data: bytes = field(repr=False)


@dataclass(frozen=True)
class ValidationResult:
    valid: bool
    status: int
    model_status: int
    model_error: int
    document_revision: int
    rooms: int


@dataclass(frozen=True)
class CandidateSendResult:
    revision: int
    sha256: str
    bytes: int
    changed: bool
    snapshot: RuntimeSnapshot


@dataclass(frozen=True)
class CandidateApplyReceipt:
    revision: int
    sha256: str
    snapshot: RuntimeSnapshot


class ActivationState(StrEnum):
    UNCHANGED = "unchanged"
    RESTARTING = "restarting"
    CONFIRMING = "confirming"
    CONFIRMED = "confirmed"
    ROLLED_BACK = "rolled_back"
    UNVERIFIED = "unverified"


@dataclass(frozen=True)
class ActivationResult:
    state: ActivationState
    snapshot: RuntimeSnapshot
