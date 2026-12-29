"""Protocol/client regression against installed core, no firmware checkout."""

import asyncio
from copy import deepcopy
from dataclasses import FrozenInstanceError
import hashlib
import json
import unittest

from home_panel_core import (HTTPResponse, IdentityMismatch, OutcomeUnknown, PanelConfigClient, PanelHTTPError, ProtocolError, RuntimeCapabilities, RuntimeStatus, Source, TransportError)
from home_panel_core.protocol import (
    API, APPLIANCE_JSON_READBACK, LIGHT_JSON_SOURCES, LIGHT_MIXED_SOURCES, LIGHT_READBACK_WRITE,
    LIGHT_RUNTIME_SOURCE, RuntimeSnapshot, json_object,
)
from home_panel_core.candidate import _model
from home_panel_core.json_codec import encode_document
from home_panel_core.runtime_model.panel_runtime import validate_document
from home_panel_core.testing import DEVICE_ID, TOKEN, STATUS, DOCUMENT, PILOT_FEATURES, FakeTransport, capability_document, response, metadata

class ProtocolTests(unittest.TestCase):
    def test_json_appliance_markers_limits_and_canonical_wire_profiles(self):
        state = FakeTransport(with_capabilities=True).state
        baseline = capability_document(state, readings=True)
        advertised = deepcopy(baseline)
        advertised["runtime"]["preview_compiled"] = True
        advertised["limits"].update(widgets=32, entity_bindings=32, subscriptions=32)
        advertised["features"].append(APPLIANCE_JSON_READBACK)
        advertised["validation"]["json_appliances"] = {"max_humidifiers": 2, "max_sockets": 1}

        def snapshot(caps):
            return RuntimeSnapshot(RuntimeStatus.parse(state), RuntimeCapabilities.parse(caps))

        caps = snapshot(advertised).capabilities
        self.assertEqual(caps.validation.json_appliances.max_humidifiers, 2)
        self.assertFalse(caps.deployment_ready)
        self.assertNotIn("widget.humidifier", caps.features)
        for issue in ("marker", "inventory", "limits", "bare_feature", "preview"):
            broken = deepcopy(advertised)
            if issue == "marker":
                broken["features"].remove(APPLIANCE_JSON_READBACK)
            elif issue == "inventory":
                del broken["validation"]["json_appliances"]
            elif issue == "limits":
                broken["validation"]["json_appliances"]["max_sockets"] = 2
            elif issue == "bare_feature":
                broken["features"].append("widget.socket")
            else:
                broken["runtime"]["preview_compiled"] = False
            with self.subTest(issue=issue), self.assertRaises(ProtocolError):
                snapshot(broken)

        doc = deepcopy(DOCUMENT)
        doc["requires"] = sorted({*doc["requires"], "widget.humidifier", "widget.socket"})
        cards = [
            {"id": "humidifier", "type": "humidifier",
             "settings": {"entity": "humidifier.basic", "name": "Humidifier"}},
            {"id": "humidifier2", "type": "humidifier", "settings": {"entity": "humidifier.tank", "name": "Tank",
                "humidifier": {"water_entity": "sensor.tank", "modes": [{"label": "Auto", "value": "Auto"}]}}},
            {"id": "socket", "type": "socket", "settings": {"entity": "switch.plug", "name": "Plug",
                "widget": "socket", "socket": {"power": {"entity": "sensor.plug_power", "name": "Power",
                    "kind": "numeric", "scale": "1", "precision": 1, "unit": "W"}}}},
        ]
        doc["rooms"][0]["widgets"] = cards
        repeat = deepcopy(cards[1])
        repeat["settings"]["name"] = "Another room"
        doc["rooms"][2]["widgets"] = [repeat]
        wire = encode_document(doc)
        self.assertEqual(_model(wire, snapshot(advertised))[0], doc["revision"])
        with self.assertRaises(ValueError):
            _model(wire, snapshot(baseline))
        budget = validate_document(doc)["flash_bindings"]
        self.assertEqual(budget, 13)
        for limit in (budget, budget - 1):
            limited = deepcopy(advertised)
            limited["limits"].update(entity_bindings=limit, subscriptions=limit)
            if limit == budget:
                self.assertEqual(_model(wire, snapshot(limited))[0], doc["revision"])
            else:
                with self.assertRaises(ValueError):
                    _model(wire, snapshot(limited))
        for issue in ("numeric_scale", "no_unit", "third_humidifier", "second_socket", "conflicting_repeat",
                      "duplicate", "marker_in_document"):
            broken = deepcopy(doc)
            power = broken["rooms"][0]["widgets"][2]["settings"]["socket"]["power"]
            last = broken["rooms"][2]["widgets"]
            if issue == "numeric_scale":
                power["scale"] = 1
            elif issue == "no_unit":
                del power["unit"]
            elif issue == "third_humidifier":
                last[0]["settings"]["entity"] = "humidifier.third"
            elif issue == "second_socket":
                last.append(deepcopy(cards[2]))
                last[-1]["settings"]["entity"] = "switch.another"
            elif issue == "conflicting_repeat":
                last[0]["settings"]["humidifier"]["water_entity"] = "sensor.other"
            elif issue == "duplicate":
                broken["rooms"][0]["widgets"].append({**repeat, "id": "duplicate"})
            else:
                broken["requires"].append(APPLIANCE_JSON_READBACK)
            with self.subTest(issue=issue), self.assertRaises(ValueError):
                _model(encode_document(broken), snapshot(advertised))

    def test_json_lights_inventory_and_unique_source_budget(self):
        state = FakeTransport(with_capabilities=True).state
        advertised = capability_document(state, json_lights=True)

        def snapshot(caps):
            return RuntimeSnapshot(RuntimeStatus.parse(state), RuntimeCapabilities.parse(caps))

        for invalid in ({"max_sources": 5}, {"profiles": ["rgbw"]}, {"profiles": ["rgb", "rgb"]},
                        {"min_kelvin": 500}, {"min_kelvin": 40000}):
            caps = deepcopy(advertised)
            caps["validation"]["json_lights"].update(invalid)
            with self.subTest(invalid=invalid), self.assertRaises(ProtocolError):
                snapshot(caps)
        for missing in ("features", "validation"):
            caps = deepcopy(advertised)
            if missing == "features":
                caps["features"].remove(LIGHT_JSON_SOURCES)
            else:
                del caps["validation"]["json_lights"]
            with self.assertRaises(ProtocolError):
                snapshot(caps)

        doc = deepcopy(DOCUMENT)
        doc["requires"] = sorted({*doc["requires"], "widget.light"})
        doc["rooms"][0]["widgets"] = [
            {"id": kind, "type": "light", "settings": {"entity": f"light.{kind}", "name": kind, "light_type": kind}}
            for kind in ("dimmer", "color_temp", "rgb", "rgb_color_temp")]
        doc["rooms"][-1]["widgets"] = [deepcopy(doc["rooms"][0]["widgets"][0])]
        data = encode_document(doc)
        self.assertEqual(_model(data, snapshot(advertised)), (doc["revision"], hashlib.sha256(data).hexdigest()))
        budget = validate_document(doc)["flash_bindings"]
        self.assertEqual(budget, 7)  # Four lights and three existing script bindings.
        for limit in (budget, budget - 1):
            limited = deepcopy(advertised)
            limited["limits"].update(entity_bindings=limit, subscriptions=limit)
            if limit == budget:
                self.assertEqual(_model(data, snapshot(limited))[0], doc["revision"])
            else:
                with self.assertRaises(ValueError):
                    _model(data, snapshot(limited))
        with self.assertRaises(ValueError):
            _model(data, snapshot(capability_document(state, readings=True)))
        for variant in ("fifth", "conflict", "same_room", "kelvin", "feature", "rgbw"):
            invalid = deepcopy(doc)
            first = invalid["rooms"][0]["widgets"]
            repeat = invalid["rooms"][-1]["widgets"][0]
            if variant == "fifth": repeat["settings"]["entity"] = "light.fifth"
            if variant == "conflict": repeat["settings"]["light_type"] = "rgb"
            if variant == "same_room": first.append({**repeat, "id": "same_room"})
            if variant == "kelvin": first[1]["settings"]["min_color_temperature"] = 999
            if variant == "feature": invalid["requires"].append(LIGHT_JSON_SOURCES)
            if variant == "rgbw": first[2]["settings"]["light_type"] = "rgbw"
            with self.subTest(variant=variant), self.assertRaises(ValueError):
                _model(encode_document(invalid), snapshot(advertised))

    def test_mixed_lights_require_opt_in_and_keep_exact_logical_binding_limit(self):
        fake = FakeTransport(with_capabilities=True)
        value = capability_document(fake.state, readings=True)
        value["runtime"]["preview_compiled"] = True
        compiled = {"entity": "light.corner", "min_color_temperature": 2000, "max_color_temperature": 6500}
        value["validation"]["read_only_light"] = compiled
        value["features"].extend((LIGHT_READBACK_WRITE, LIGHT_MIXED_SOURCES))
        with self.assertRaises(ProtocolError):
            RuntimeCapabilities.parse(value)
        value["features"].append(LIGHT_RUNTIME_SOURCE)

        def snapshot(metadata=value):
            return RuntimeSnapshot(RuntimeStatus.parse(fake.state), RuntimeCapabilities.parse(metadata))

        doc = deepcopy(DOCUMENT)
        doc["requires"] = sorted({*doc["requires"], "widget.light"})
        def tile(id, profile):
            return {"id": id, "type": "light", "settings": {**profile, "name": "Light", "light_type": "rgb_color_temp"}}
        known = tile("compiled", compiled)
        alternate = tile("alternate", {"entity": "light.other", "min_color_temperature": 1700, "max_color_temperature": 6500})
        doc["rooms"].extend([
            {"id": "light_room", "name": "Light", "groups": {}, "widgets": [known, alternate]},
            {"id": "repeated_room", "name": "Repeat", "groups": {}, "widgets": [deepcopy(alternate)]},
        ])
        caps = snapshot().capabilities
        self.assertTrue(caps.mixed_light_sources)
        self.assertNotIn("widget.light", caps.features)
        data = encode_document(doc)
        self.assertEqual(_model(data, snapshot()), (doc["revision"], hashlib.sha256(data).hexdigest()))

        legacy = deepcopy(value)
        legacy["features"].remove(LIGHT_MIXED_SOURCES)
        self.assertFalse(snapshot(legacy).capabilities.mixed_light_sources)
        with self.assertRaises(ValueError):
            _model(data, snapshot(legacy))

        for change in ("wrong_compiled", "two_alternates", "third_source", "same_room", "conflicting_range",
                       "repeated_alone", "marker_in_document"):
            with self.subTest(change=change), self.assertRaises(ValueError):
                changed = deepcopy(doc)
                pair, repeat = (room["widgets"] for room in changed["rooms"][-2:])
                if change == "wrong_compiled": pair[0]["settings"]["max_color_temperature"] -= 1
                if change == "two_alternates": pair[0]["settings"]["entity"] = "light.another"
                if change == "third_source": repeat[0]["settings"]["entity"] = "light.third"
                if change == "same_room":
                    item = repeat.pop(); item["id"] = "extra"; pair.append(item)
                if change == "conflicting_range": repeat[0]["settings"]["min_color_temperature"] += 1
                if change == "repeated_alone": pair.pop(0)
                if change == "marker_in_document": changed["requires"].append(LIGHT_MIXED_SOURCES)
                _model(encode_document(changed), snapshot())

        single = deepcopy(doc)
        single["rooms"][-2]["widgets"].pop()
        single["rooms"][-1]["widgets"].clear()
        for document, light_count in ((doc, 2), (single, 1)):
            budget = validate_document(document)["bindings"] - 4 * light_count
            limited = deepcopy(value)
            limited["limits"].update(entity_bindings=budget, subscriptions=budget)
            self.assertEqual(_model(encode_document(document), snapshot(limited))[0], document["revision"])
            limited["limits"].update(entity_bindings=budget - 1, subscriptions=budget - 1)
            with self.assertRaises(ValueError):
                _model(encode_document(document), snapshot(limited))

    def test_runtime_light_is_bounded_and_preserves_compiled_profile(self):
        fake = FakeTransport(with_capabilities=True)
        value = capability_document(fake.state, readings=True)
        value["runtime"]["preview_compiled"] = True
        value["features"].append(LIGHT_RUNTIME_SOURCE)
        compiled = {"entity":"light.corner", "min_color_temperature":2000, "max_color_temperature":6500}
        value["validation"]["read_only_light"] = compiled
        with self.assertRaises(ProtocolError):
            RuntimeCapabilities.parse(value)
        value["features"].append(LIGHT_READBACK_WRITE)
        caps = RuntimeCapabilities.parse(value)
        self.assertTrue(caps.runtime_light_source)
        self.assertNotIn("widget.light", caps.features)
        snapshot = RuntimeSnapshot(RuntimeStatus.parse(fake.state), caps)
        doc = deepcopy(DOCUMENT)
        doc["requires"] = sorted({*doc["requires"], "widget.light"})
        settings = {"entity":"light.other", "name":"Other", "light_type":"rgb_color_temp",
                    "min_color_temperature":1000, "max_color_temperature":40000}
        widget = {"id":"new_light", "type":"light", "settings":settings}
        doc["rooms"][0]["widgets"].append(widget)
        self.assertEqual(_model(encode_document(doc), snapshot)[0], doc["revision"])
        for change in ({"entity":"light.corner"}, {"entity":"switch.other"}, {"entity":"light." + "a"*122},
                       {"min_color_temperature":999}, {"max_color_temperature":40001}, {"light_type":"rgb"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                altered = deepcopy(doc)
                altered["rooms"][0]["widgets"][-1]["settings"].update(change)
                _model(encode_document(altered), snapshot)
        doc["requires"].append(LIGHT_RUNTIME_SOURCE)
        with self.assertRaises(ValueError):
            _model(encode_document(doc), snapshot)

    def test_optional_single_light_profile_does_not_widen_the_decoder_inventory(self):
        value = capability_document(FakeTransport(with_capabilities=True).state, readings=True)
        value["runtime"]["preview_compiled"] = True
        baseline = RuntimeCapabilities.parse(value)
        self.assertIsNone(baseline.validation.read_only_light)
        source = {"entity": "light.bedroom_corner_light", "min_color_temperature": 2000, "max_color_temperature": 7042}
        value["validation"]["read_only_light"] = source
        actual = RuntimeCapabilities.parse(value)
        self.assertEqual(actual.validation.read_only_light.entity, source["entity"])
        self.assertEqual(actual.features, baseline.features)
        self.assertEqual(actual.widget_types, baseline.widget_types)
        for patch in ({"entity":"switch.test"}, {"entity":"light." + "x" * 128}, {"min_color_temperature":True},
                      {"max_color_temperature":2000}, {"max_color_temperature":0x80000000}, {"interaction":"tap"}):
            with self.subTest(patch=patch), self.assertRaises(ProtocolError):
                invalid = deepcopy(value)
                invalid["validation"]["read_only_light"] = {**source, **patch}
                RuntimeCapabilities.parse(invalid)
        changed = deepcopy(value)
        changed["features"].append("widget.light")
        with self.assertRaises(ProtocolError):
            RuntimeCapabilities.parse(changed)

    def test_candidate_light_write_requires_an_exact_single_source(self):
        fake = FakeTransport(with_capabilities=True)
        value = capability_document(fake.state, readings=True)
        value["runtime"]["preview_compiled"] = True
        value["features"].append(LIGHT_READBACK_WRITE)
        with self.assertRaises(ProtocolError):
            RuntimeCapabilities.parse(value)
        profile = {"entity":"light.bedroom_corner_light", "min_color_temperature":2000, "max_color_temperature":7042}
        value["validation"]["read_only_light"] = profile
        snapshot = RuntimeSnapshot(RuntimeStatus.parse(fake.state), RuntimeCapabilities.parse(value))
        doc = deepcopy(DOCUMENT)
        doc["requires"] = sorted({*doc["requires"], "widget.light"})
        widget = {"id":"corner_light", "type":"light", "settings":{**profile, "name":"Corner Light",
                                                                  "light_type":"rgb_color_temp"}}
        doc["rooms"][0]["widgets"].append(widget)
        data = encode_document(doc)
        self.assertEqual(_model(data, snapshot), (doc["revision"], hashlib.sha256(data).hexdigest()))
        self.assertEqual(_model(encode_document(DOCUMENT), snapshot)[0], DOCUMENT["revision"])
        budget = validate_document(doc)["bindings"] - 4
        for limit in (budget, budget - 1):
            constrained = deepcopy(value)
            constrained["limits"].update(entity_bindings=limit, subscriptions=limit)
            limited = RuntimeSnapshot(snapshot.status, RuntimeCapabilities.parse(constrained))
            if limit == budget:
                self.assertEqual(_model(data, limited)[0], doc["revision"])
            else:
                with self.assertRaises(ValueError):
                    _model(data, limited)
        for change in ("other", "range", "implicit-range", "duplicates", "controls", "no-placement", "marker-in-requires"):
            with self.subTest(change=change), self.assertRaises(ValueError):
                changed = deepcopy(doc)
                widgets = changed["rooms"][0]["widgets"]
                settings = widgets[-1]["settings"]
                if change == "other": settings["entity"] = "light.other"
                elif change == "range": settings["max_color_temperature"] -= 1
                elif change == "implicit-range": del settings["min_color_temperature"]
                elif change == "duplicates": changed["rooms"][2]["widgets"].append(deepcopy(widget))
                elif change == "controls": settings["interaction"] = "tap"
                elif change == "no-placement": widgets.pop()
                elif change == "marker-in-requires": changed["requires"].append(LIGHT_READBACK_WRITE)
                _model(encode_document(changed), snapshot)
        value["features"].remove(LIGHT_READBACK_WRITE)
        with self.assertRaises(ValueError):
            _model(data, RuntimeSnapshot(snapshot.status, RuntimeCapabilities.parse(value)))

    def test_current_profile_does_not_invent_management_capabilities(self):
        value = json.loads(STATUS.read_bytes())
        parsed = RuntimeStatus.parse(value)
        self.assertIsNone(parsed.device_id)
        self.assertFalse(parsed.management_ready)
        self.assertEqual(parsed.authority, "unreported")
        self.assertEqual(parsed.max_bytes, 16384)
        value["revision"] = 99
        self.assertEqual(parsed.revision, 1)
        with self.assertRaises(FrozenInstanceError): parsed.revision = 2
        self.assertNotIn(parsed.session_id, repr(parsed))

    def test_rejects_bad_status_types_versions_and_limits(self):
        for key, value in (("version", True), ("version", 2), ("revision", True),
                ("revision", -1), ("max_bytes", 65537), ("max_bytes", 0), ("sd_ready", 1),
                ("session_id", "bad"), ("csrf", "0" * 32), ("features", ["export.v1"] * 2),
                ("features", [False]), ("features", "export.v1"), ("export_lifetime_ms", 0),
                ("loaded_source", "unknown"), ("loaded_source", [])):
            with self.subTest(key=key, value=value), self.assertRaises(ProtocolError):
                state = json.loads(STATUS.read_bytes()); state[key] = value
                RuntimeStatus.parse(state)

    def test_flash_sources_do_not_require_sd_and_legacy_status_remains_supported(self):
        legacy = RuntimeStatus.parse(json.loads(STATUS.read_bytes()))
        self.assertEqual(legacy.storage, "sd-files")
        self.assertEqual(legacy.storage_ready, legacy.sd_ready)
        for source in ("builtin", "flash-confirmed", "flash-previous", "flash-trial"):
            raw = deepcopy(FakeTransport(with_capabilities=True).state)
            raw.update(storage="flash-nvs", storage_ready=True, sd_ready=False, loaded_source=source,
                       storage_generation="9007199254740993")
            raw["features"].append("flash-maintenance.v1")
            parsed = RuntimeStatus.parse(raw)
            self.assertEqual(parsed.loaded_source, source)
            self.assertTrue(parsed.storage_ready)
            self.assertEqual(parsed.storage_generation, "9007199254740993")
            self.assertFalse(parsed.sd_ready or parsed.management_ready)

    def test_storage_profile_is_explicit_and_typed(self):
        for patch in ({"storage": "unknown"}, {"storage": []}, {"storage_ready": 1},
                      {"storage_ready": False}, {"loaded_source": "flash-confirmed"},
                      {"storage": "flash-nvs", "storage_ready": True}):
            raw = deepcopy(FakeTransport(with_capabilities=True).state)
            raw.update(patch)
            with self.subTest(patch=patch), self.assertRaises(ProtocolError):
                RuntimeStatus.parse(raw)
        raw = deepcopy(FakeTransport(with_capabilities=True).state)
        raw["features"].append("flash-maintenance.v1")
        with self.assertRaises(ProtocolError): RuntimeStatus.parse(raw)
        raw["storage"] = "flash-nvs"
        with self.assertRaises(ProtocolError): RuntimeStatus.parse(raw)
        raw.update(storage_ready=True, storage_generation="62", loaded_source="file")
        with self.assertRaises(ProtocolError): RuntimeStatus.parse(raw)

    def test_flash_generation_must_be_a_canonical_uint64_string(self):
        for generation in (None, 0, True, "", "01", "+1", "-1", "1.0", "18446744073709551616", "\u0661"):
            raw = deepcopy(FakeTransport(with_capabilities=True).state)
            raw.update(storage="flash-nvs", storage_ready=True, storage_generation=generation)
            raw["features"].append("flash-maintenance.v1")
            with self.subTest(generation=generation), self.assertRaises(ProtocolError):
                RuntimeStatus.parse(raw)
        raw["storage_generation"] = "18446744073709551615"
        self.assertEqual(RuntimeStatus.parse(raw).storage_generation, "18446744073709551615")

    def test_write_base_is_explicit_typed_and_does_not_enable_writes(self):
        raw = deepcopy(FakeTransport(with_capabilities=True).state)
        raw.update(storage="flash-nvs", storage_ready=True, sd_ready=False, storage_generation="62",
                   write_base_sha256="a" * 64)
        raw["features"].extend(["flash-maintenance.v1", "write-base.v1"])
        parsed = RuntimeStatus.parse(raw)
        self.assertEqual(parsed.write_base_sha256, "a" * 64)
        self.assertFalse(parsed.management_ready)
        for value in (False, 12, "", "A" * 64, "a" * 63, []):
            raw["write_base_sha256"] = value
            with self.subTest(value=value), self.assertRaises(ProtocolError): RuntimeStatus.parse(raw)
        raw["write_base_sha256"] = None
        self.assertIsNone(RuntimeStatus.parse(raw).write_base_sha256)
        del raw["write_base_sha256"]
        with self.assertRaises(ProtocolError): RuntimeStatus.parse(raw)
        legacy = deepcopy(FakeTransport(with_capabilities=True).state)
        legacy["features"].append("write-base.v1"); legacy["write_base_sha256"] = "a" * 64
        with self.assertRaises(ProtocolError): RuntimeStatus.parse(legacy)
        legacy["features"].remove("write-base.v1")
        self.assertIsNone(RuntimeStatus.parse(legacy).write_base_sha256)

    def test_invalid_files_can_be_reported_but_valid_metadata_must_be_consistent(self):
        state = json.loads(STATUS.read_bytes())
        state["active"].update(present=True, bytes=2**32, status=4)
        self.assertFalse(RuntimeStatus.parse(state).file(Source.ACTIVE).valid)
        state["active"]["valid"] = True
        with self.assertRaises(ProtocolError): RuntimeStatus.parse(state)

    def test_json_framing_rejects_duplicates_nesting_unicode_nonfinite_and_oversize(self):
        for data in (b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":1e9999}', b'{"x":"\\ud800"}',
                     b'[]', b'{"x":' + b'[' * 20 + b'0' + b']' * 20 + b'}', b'x' * 16385):
                with self.subTest(data=data[:20]), self.assertRaises(ProtocolError): json_object(data)

    def test_device_id_is_only_accepted_with_negotiated_feature(self):
        state = json.loads(STATUS.read_bytes()); state["device_id"] = DEVICE_ID
        self.assertIsNone(RuntimeStatus.parse(state).device_id)
        state["features"].append("capabilities.v1")
        self.assertEqual(RuntimeStatus.parse(state).device_id, DEVICE_ID)
        for value in ("", "1.2.3.4", "esp32-efuse-000000000000", "esp32-efuse-ff0000000045", "esp32-efuse-02000000004A"):
            state["device_id"] = value
            with self.subTest(value=value), self.assertRaises(ProtocolError): RuntimeStatus.parse(state)
        state["device_id"] = None
        self.assertIsNone(RuntimeStatus.parse(state).device_id)

    def test_capability_profile_is_bounded_immutable_and_never_arms_writes(self):
        state = FakeTransport(with_capabilities=True).state
        raw = capability_document(state)
        parsed = RuntimeCapabilities.parse(raw)
        self.assertEqual(parsed.device_id, DEVICE_ID)
        self.assertEqual(parsed.features, PILOT_FEATURES)
        self.assertEqual(parsed.limit("widgets"), 12)
        self.assertFalse(parsed.management_ready or parsed.deployment_ready or parsed.limits_measured_on_device)
        self.assertFalse(parsed.assets_inventory_complete)
        self.assertEqual(parsed.authority, "unmanaged")
        raw["validation"]["layout_keys"].clear()
        self.assertTrue(parsed.validation.layout_keys)
        self.assertNotIn(parsed.session_id, repr(parsed))

    def test_capabilities_reject_unknown_profile_or_enabled_management(self):
        source = capability_document(FakeTransport(with_capabilities=True).state)
        for key, value in (("metadata_version", 2), ("protocol_version", True), ("target", "host-contract"),
                           ("identity_source", "ip"), ("schema_versions", [True]), ("schema_versions", [1, 1]),
                           ("management_ready", True), ("deployment_ready", True), ("limits", {})):
            raw = deepcopy(source); raw[key] = value
            with self.subTest(key=key), self.assertRaises(ProtocolError): RuntimeCapabilities.parse(raw)
        for section, key, value in (("authority", "enforced", True), ("runtime", "dispatch_enabled", True),
                                    ("assets", "upload", True), ("validation", "layout_keys", ["x"] * 300)):
            raw = deepcopy(source); raw[section][key] = value
            with self.subTest(section=section, key=key), self.assertRaises(ProtocolError): RuntimeCapabilities.parse(raw)

    def test_readings_profile_is_explicit_bounded_and_still_unmanaged(self):
        source = capability_document(FakeTransport(with_capabilities=True).state, readings=True)
        parsed = RuntimeCapabilities.parse(source)
        self.assertEqual(parsed.widget_types, ("action", "sensor", "status"))
        self.assertEqual(parsed.limit("subscriptions"), parsed.limit("entity_bindings"))
        self.assertIn("sensor-groups.v1", parsed.features)
        self.assertFalse(parsed.deployment_ready or parsed.management_ready)
        self.assertEqual(parsed.authority, "unmanaged")
        for key, value in (("entity_bindings", 0), ("entity_bindings", 13), ("subscriptions", 0),
                           ("views", 1), ("attention_sources", 1)):
            raw = deepcopy(source); raw["limits"][key] = value
            with self.subTest(key=key), self.assertRaises(ProtocolError): RuntimeCapabilities.parse(raw)
        for key, value in (("widget_types", ["action", "sensor"]), ("features", sorted(PILOT_FEATURES))):
            raw = deepcopy(source); raw[key] = value
            with self.subTest(key=key), self.assertRaises(ProtocolError): RuntimeCapabilities.parse(raw)


class ClientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.transport = FakeTransport()
        self.client = PanelConfigClient(self.transport, TOKEN, poll_interval=0.001)

    async def test_status_and_all_exact_sources_do_not_write_configuration(self):
        before = deepcopy(self.transport.state)
        self.assertEqual((await self.client.status()).loaded_source, "builtin")
        for source in Source:
            result = await self.client.export(source)
            self.assertEqual(result.data, self.transport.documents[source])
            self.assertEqual(result.sha256, hashlib.sha256(result.data).hexdigest())
            self.assertEqual(result.revision, self.transport.state[source]["revision"])
        self.assertEqual(before, self.transport.state)
        self.assertNotIn(TOKEN, repr(self.client))
        self.assertTrue(all(path in {API + "export", API + "validate"}
            for method, path, *_ in self.transport.calls if method == "POST"))
        for name in ("upload", "apply", "restore", "discard", "scan"):
            self.assertFalse(hasattr(self.client, name))

    async def test_validate_returns_shared_report_and_works_without_sd(self):
        self.transport.state["sd_ready"] = False
        result = await self.client.validate(self.transport.documents[Source.ACTIVE])
        self.assertTrue(result.valid); self.assertEqual(result.document_revision, 31)
        result = await self.client.validate(b"broken")
        self.assertFalse(result.valid); self.assertEqual(result.status, 400)
        with self.assertRaises(ValueError): await self.client.validate(b"x" * 16385)
        self.assertEqual(sum(method == "POST" for method, *_ in self.transport.calls), 2)

    async def test_changed_write_base_invalidates_read_check_even_at_the_same_generation(self):
        from home_panel_core.read_backend import PanelReadBackend, ReadConflict
        fake = FakeTransport(with_capabilities=True)
        fake.state.update(storage="flash-nvs", storage_ready=True, sd_ready=False,
                          storage_generation="62", write_base_sha256="a" * 64)
        fake.state["features"].extend(["flash-maintenance.v1", "write-base.v1"])
        def change(method, path, result):
            if method == "POST" and path == "validate": fake.state["write_base_sha256"] = "b" * 64
            return result
        fake.change = change
        backend = PanelReadBackend(PanelConfigClient(fake, TOKEN))
        with self.assertRaises(ReadConflict): await backend.check_document(fake.documents[Source.ACTIVE])
        self.assertTrue(backend.requires_status_refresh)
        self.assertEqual(sum(method == "POST" for method, *_ in fake.calls), 1)
        self.assertEqual((await backend.inspect()).status.write_base_sha256, "b" * 64)
        self.assertFalse(backend.requires_status_refresh)

    async def test_flash_snapshot_and_exact_export_work_without_sd(self):
        fake = FakeTransport(with_capabilities=True)
        fake.state.update(storage="flash-nvs", storage_ready=True, sd_ready=False, loaded_source="flash-confirmed",
                          storage_generation="9007199254740993")
        fake.state["features"].append("flash-maintenance.v1")
        client = PanelConfigClient(fake, TOKEN)
        snapshot = await client.snapshot()
        self.assertTrue(snapshot.status.storage_ready)
        self.assertFalse(snapshot.status.sd_ready or snapshot.capabilities.management_ready)
        for source in Source:
            exported = await client.export(source)
            self.assertEqual(exported.data, fake.documents[source])
        self.assertTrue((await client.validate(fake.documents[Source.ACTIVE])).valid)
        for method, _path, headers, *_ in fake.calls:
            if method == "POST":
                self.assertEqual(headers["X-Panel-Storage-Generation"], "9007199254740993")
        self.assertTrue(all(path in {API + "export", API + "validate"}
                            for method, path, *_ in fake.calls if method == "POST"))

    async def test_unavailable_flash_never_submits_an_export(self):
        fake = FakeTransport(with_capabilities=True)
        fake.state.update(storage="flash-nvs", storage_ready=False, sd_ready=False, storage_generation="62")
        fake.state["features"].append("flash-maintenance.v1")
        with self.assertRaises(PanelHTTPError) as error:
            await PanelConfigClient(fake, TOKEN).export()
        self.assertEqual(error.exception.status, 503)
        self.assertFalse(any(method == "POST" for method, *_ in fake.calls))

    async def test_missing_features_busy_and_missing_source_never_submit(self):
        for key, value, expected in (("features", [], ProtocolError), ("busy", True, PanelHTTPError),
                                     ("restarting", True, PanelHTTPError), ("sd_ready", False, PanelHTTPError)):
            with self.subTest(key=key):
                old = self.transport.state[key]; self.transport.state[key] = value
                with self.assertRaises(expected): await self.client.export()
                self.transport.state[key] = old
        self.transport.state["active"] = json.loads(STATUS.read_bytes())["active"]
        with self.assertRaises(PanelHTTPError) as error: await self.client.export()
        self.assertEqual(error.exception.status, 404)
        self.assertFalse(any(method == "POST" for method, *_ in self.transport.calls))
        with self.assertRaises(ValueError): await self.client.export("temporary")

    async def test_old_v1_status_without_export_features_remains_read_only(self):
        self.transport.state.pop("features")
        self.transport.state.pop("export_lifetime_ms")
        self.transport.state["device_id"] = "unreviewed-extension"
        self.transport.state["management_ready"] = True
        state = await self.client.status()
        self.assertFalse(state.features)
        self.assertIsNone(state.device_id)
        self.assertFalse(state.management_ready)
        with self.assertRaises(ProtocolError): await self.client.export()
        with self.assertRaises(ProtocolError): await self.client.validate(b"broken")
        self.assertFalse(any(method == "POST" for method, *_ in self.transport.calls))

    async def test_acceptance_and_receipt_identity_guards(self):
        for stage, field, value in (("export", "id", True), ("export", "session_id", "0" * 32),
                ("export", "revision", 2), ("jobs/1", "id", 2), ("jobs/1", "revision", 2),
                ("jobs/1", "session_id", "0" * 32), ("jobs/1", "download", "https://other.invalid/token"),
                ("jobs/1", "source", "backup"), ("jobs/1", "sha256", "0" * 64), ("jobs/1", "bytes", True)):
            with self.subTest(stage=stage, field=field):
                fake = FakeTransport()
                def change(_method, suffix, result):
                    if suffix == stage:
                        obj = json.loads(result.body); obj[field] = value
                        return response(obj, status=result.status)
                    return result
                fake.change = change
                with self.assertRaises(ProtocolError): await PanelConfigClient(fake, TOKEN).export()
                self.assertFalse(any("downloads/" in path for _, path, *_ in fake.calls))

    async def test_download_digest_size_source_session_and_duplicate_header_guards(self):
        def replace_header(result, key, value):
            return HTTPResponse(result.status, tuple((k, value if k == key else v) for k, v in result.headers), result.body)
        transforms = [
            lambda r: HTTPResponse(200, r.headers, r.body[:-1] + b" "),
            lambda r: replace_header(r, "Content-Length", "1"),
            lambda r: replace_header(r, "X-Panel-Session", "0" * 32),
            lambda r: replace_header(r, "X-Panel-SHA256", "0" * 64),
            lambda r: replace_header(r, "Content-Disposition", "attachment; filename=panel-backup.json"),
            lambda r: HTTPResponse(200, (*r.headers, ("x-panel-sha256", "0" * 64)), r.body),
            lambda r: HTTPResponse(200, (*r.headers, ("Content-Encoding", "gzip")), r.body),
        ]
        for transform in transforms:
            with self.subTest(transform=transform):
                fake = FakeTransport()
                fake.change = lambda _m, p, r: transform(r) if p.startswith("downloads/") else r
                with self.assertRaises(ProtocolError): await PanelConfigClient(fake, TOKEN).export()

    async def test_http_errors_are_typed_redacted_and_never_retried(self):
        for status in (301, 401, 403, 404, 409, 410, 429, 503):
            with self.subTest(status=status):
                fake = FakeTransport()
                fake.change = lambda *_: response({"error": TOKEN}, status=status)
                with self.assertRaises(PanelHTTPError) as error: await PanelConfigClient(fake, TOKEN).export()
                self.assertEqual(error.exception.status, status)
                self.assertNotIn(TOKEN, str(error.exception))
                self.assertEqual(len(fake.calls), 1)

    async def test_job_eviction_and_expired_download_are_not_retried(self):
        for prefix, status in (("jobs/", 404), ("downloads/", 410)):
            fake = FakeTransport()
            fake.change = lambda m, p, r: response({"error": TOKEN}, status=status) if p.startswith(prefix) else r
            with self.assertRaises(PanelHTTPError) as error: await PanelConfigClient(fake, TOKEN).export()
            self.assertEqual(error.exception.status, status)
            self.assertEqual(sum(method == "POST" for method, *_ in fake.calls), 1)

    async def test_validation_report_consistency_and_memory_failure(self):
        for code, report_status, error_type in ((200, 1, ProtocolError), (400, 0, ProtocolError),
                                               (503, 9, PanelHTTPError)):
            fake = FakeTransport()
            def change(method, suffix, result):
                if suffix.startswith("jobs/"):
                    value = json.loads(result.body)
                    value["status"] = code
                    value["validation"]["status"] = report_status
                    return response(value)
                return result
            fake.change = change
            with self.assertRaises(error_type): await PanelConfigClient(fake, TOKEN).validate(b"broken")

    async def test_actual_payload_envelope_is_checked_even_with_matching_hash(self):
        for key, value in (("format", "other"), ("schema_version", True), ("schema_version", 2)):
            fake = FakeTransport()
            doc = json.loads(fake.documents[Source.ACTIVE]); doc[key] = value
            fake.documents[Source.ACTIVE] = encode_document(doc)
            fake.state["active"] = metadata(fake.documents[Source.ACTIVE])
            with self.assertRaises(ProtocolError): await PanelConfigClient(fake, TOKEN).export()

    async def test_post_transport_loss_and_pending_timeout_do_not_resubmit(self):
        def lost(method, _path, result):
            if method == "POST": raise TransportError("Transport unavailable")
            return result
        self.transport.change = lost
        with self.assertRaises(OutcomeUnknown): await self.client.export()
        self.assertEqual(sum(m == "POST" for m, *_ in self.transport.calls), 1)
        self.transport = FakeTransport()
        self.transport.change = lambda m, p, r: response(dict(json.loads(r.body), done=False, status=202)) if p.startswith("jobs/") else r
        client = PanelConfigClient(self.transport, TOKEN, poll_interval=0.001, max_polls=2)
        with self.assertRaises(OutcomeUnknown): await client.export()
        self.assertEqual(sum(m == "POST" for m, *_ in self.transport.calls), 1)

    async def test_overall_timeout_and_cancellation_never_retry(self):
        class Slow(FakeTransport):
            async def request(self, *args, **kwargs):
                await asyncio.sleep(1)
                return await super().request(*args, **kwargs)
        with self.assertRaises(TransportError):
            await PanelConfigClient(Slow(), TOKEN, operation_timeout=0.005).status()
        task = asyncio.create_task(PanelConfigClient(Slow(), TOKEN).export())
        await asyncio.sleep(0); task.cancel()
        with self.assertRaises(asyncio.CancelledError): await task

    async def test_waiting_for_client_lock_is_bounded_and_poll_loss_is_unknown(self):
        client = PanelConfigClient(self.transport, TOKEN, operation_timeout=0.005)
        await client._lock.acquire()
        try:
            with self.assertRaises(TransportError): await client.status()
        finally:
            client._lock.release()
        self.assertEqual(self.transport.calls, [])
        def lost(method, path, result):
            if path.startswith("jobs/"): raise TransportError("Connection lost")
            return result
        self.transport.change = lost
        with self.assertRaises(OutcomeUnknown): await self.client.export()
        self.assertEqual(sum(m == "POST" for m, *_ in self.transport.calls), 1)

    async def test_one_client_serializes_complete_operations(self):
        await asyncio.gather(self.client.export(), self.client.export(Source.BACKUP), self.client.validate(b"broken"))
        paths = [p.removeprefix(API) for _, p, *_ in self.transport.calls]
        self.assertEqual(paths, ["status", "export", "jobs/1", "downloads/1",
            "status", "export", "jobs/2", "downloads/2", "status", "validate", "jobs/3"])

    async def test_negotiated_metadata_and_explicit_identity_pin(self):
        fake = FakeTransport(with_capabilities=True)
        client = PanelConfigClient(fake, TOKEN, expected_device_id=DEVICE_ID)
        caps = await client.capabilities()
        self.assertEqual(caps.device_id, DEVICE_ID)
        self.assertEqual((await client.export()).revision, 31)
        self.assertTrue((await client.validate(fake.documents[Source.ACTIVE])).valid)
        fake.state["session_id"] = fake.state["csrf"] = "2" * 32
        self.assertEqual((await client.capabilities()).device_id, DEVICE_ID)
        fake.state["device_id"] = "esp32-efuse-020000000046"
        before = len(fake.calls)
        for operation in (client.status, client.capabilities, client.export):
            with self.assertRaises(IdentityMismatch): await operation()
        self.assertEqual([method for method, *_ in fake.calls[before:]], ["GET", "GET", "GET"])

    async def test_metadata_session_id_byte_limit_and_receipt_id_guards(self):
        for key, value in (("device_id", "esp32-efuse-020000000046"), ("session_id", "2" * 32),
                           ("limits", {**capability_document(FakeTransport(with_capabilities=True).state)["limits"],
                                       "document_bytes": 8192})):
            fake = FakeTransport(with_capabilities=True)
            def change(_method, suffix, result):
                if suffix == "capabilities":
                    data = json.loads(result.body); data[key] = value
                    return response(data)
                return result
            fake.change = change
            with self.subTest(key=key), self.assertRaises(ProtocolError): await PanelConfigClient(fake, TOKEN).capabilities()
        for stage in ("export", "jobs/1"):
            fake = FakeTransport(with_capabilities=True)
            def change(method, suffix, result):
                if suffix == stage:
                    data = json.loads(result.body); data["device_id"] = "esp32-efuse-020000000046"
                    return response(data, status=result.status)
                return result
            fake.change = change
            with self.subTest(stage=stage), self.assertRaises(ProtocolError): await PanelConfigClient(fake, TOKEN).export()

    async def test_pinning_old_firmware_or_unavailable_identity_fails_without_post(self):
        for fake in (FakeTransport(), FakeTransport(with_capabilities=True)):
            fake.state.pop("device_id", None)
            client = PanelConfigClient(fake, TOKEN, expected_device_id=DEVICE_ID)
            with self.assertRaises(IdentityMismatch): await client.export()
            self.assertFalse(any(m == "POST" for m, *_ in fake.calls))
        with self.assertRaises(ProtocolError): await self.client.capabilities()


if __name__ == "__main__": unittest.main()
