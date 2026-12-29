from copy import deepcopy
import json
import unittest

import home_panel_core
from home_panel_core.json_codec import encode_document
from home_panel_core.runtime_model.panel_runtime import decode_document, to_panel_config, validate_document
from home_panel_core.runtime_model.socket_wire import decode_socket_scale, encode_socket_scale
from home_panel_core.testing import DOCUMENT


class ModelTests(unittest.TestCase):
    def test_fixture_and_canonical_roundtrip(self):
        report = validate_document(DOCUMENT)
        self.assertEqual(report["rooms"], 3)
        self.assertEqual(report["widgets"], 3)
        self.assertFalse(report["deployment_ready"])
        self.assertEqual(report["flash_bindings"], report["bindings"])
        self.assertEqual(decode_document(encode_document(DOCUMENT)), DOCUMENT)

    def test_full_geometry_ids_features_and_profiles(self):
        for change in (lambda d: d["rooms"].append(deepcopy(d["rooms"][0])),
                       lambda d: d["style"]["layout"].update(nav_button_height=1),
                       lambda d: d.update(requires=[]),
                       lambda d: d["rooms"][1]["widgets"][0]["settings"].update(entity="light.bad")):
            doc = deepcopy(DOCUMENT); change(doc)
            with self.assertRaises(ValueError): validate_document(doc)

    def test_codec_and_framing(self):
        self.assertEqual(encode_document({"b": "\u041a\u0443\u0445\u043d\u044f", "a": [1, 2.0]}),
                         '{"a":[1,2.0],"b":"\u041a\u0443\u0445\u043d\u044f"}'.encode())
        for raw in (b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":"\\ud800"}'):
            with self.assertRaises(ValueError): decode_document(raw)

    def test_climate_readback_uses_two_subscriptions_and_consistent_units(self):
        doc = deepcopy(DOCUMENT)
        doc["requires"].append("widget.climate")
        card = {"id": "ac", "type": "climate", "settings": {"entity": "climate.ac", "name": "AC"}}
        doc["rooms"][0]["widgets"] = [card]
        doc["rooms"][2]["widgets"] = [deepcopy(card)]
        before = validate_document(DOCUMENT)
        report = validate_document(doc)
        self.assertEqual(report["bindings"], before["bindings"] + 2)
        self.assertEqual(report["flash_bindings"], before["flash_bindings"] + 1)
        self.assertEqual(report["room_content_height"]["room"], doc["style"]["layout"]["climate_card_height"])
        for fields in ({"entity": "sensor.temp"}, {"entity": "climate." + "x" * 120}, {"unit": "C"},
                       {"unit": "\u00b0F"}, {"allow_control": True}, {"climate": {}}):
            changed = deepcopy(doc)
            changed["rooms"][2]["widgets"][0]["settings"].update(fields)
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                validate_document(changed)
        doc["rooms"][2]["widgets"][0]["settings"]["unit"] = "\u00b0C"
        validate_document(doc)

    def test_flash_budget_keeps_appliance_attributes_and_coalesces_shared_sources(self):
        doc = deepcopy(DOCUMENT)
        doc["requires"] = sorted({*doc["requires"], "widget.climate", "widget.light", "widget.sensor",
                                  "widget.humidifier", "widget.socket"})
        first = doc["rooms"][0]
        first["widgets"] = [
            {"id": "thermometer", "type": "sensor", "settings": {"entity": "sensor.shared", "name": "Sensor"}},
            {"id": "ac", "type": "climate", "settings": {"entity": "climate.ac", "name": "AC"}},
            {"id": "light", "type": "light", "settings": {"entity": "light.rgb", "name": "Lamp",
                                                         "light_type": "rgb_color_temp"}},
            {"id": "simple", "type": "humidifier", "settings": {"entity": "humidifier.simple", "name": "Simple"}},
        ]
        second = doc["rooms"][1]
        second["kind"] = "room"
        second["widgets"] = [
            {"id": "tank", "type": "humidifier", "settings": {"entity": "humidifier.tank", "name": "Tank",
                "humidifier": {"water_entity": "sensor.shared", "water_attribute": "tank",
                               "modes": [{"label": "Auto", "value": "Auto"}]}}},
            {"id": "plug", "type": "socket", "settings": {"entity": "switch.plug", "name": "Plug", "widget": "socket",
                "socket": {"power": {"entity": "sensor.shared"}, "sensors": [
                    {"entity": "sensor.shared", "attribute": "tank", "kind": "text", "name": "Tank"}]}}},
        ]
        repeat = deepcopy(first["widgets"][3])
        repeat["settings"]["name"] = "Repeated"
        doc["rooms"][2]["widgets"] = [repeat, deepcopy(second["widgets"][1])]
        report = validate_document(doc)
        self.assertEqual((report["bindings"], report["flash_bindings"]), (18, 12))

    def test_packaged_asset_and_version(self):
        self.assertEqual(home_panel_core.__version__, "0.1.10.dev0")
        self.assertIn("export function", home_panel_core.asset_path("runtime-draft.mjs").read_text())
        with self.assertRaises(ValueError): home_panel_core.asset_path("../secrets.yaml")

    def test_socket_decimal_scale_round_trip_preserves_legacy_documents(self):
        doc = deepcopy(DOCUMENT)
        doc["rooms"] = doc["rooms"][:1]
        doc["requires"].append("widget.socket")
        power = {"entity": "sensor.meter", "kind": "numeric", "name": "Power",
                 "unit": "W", "precision": 2, "scale": 0.125}
        doc["rooms"][0]["widgets"] = [{"id": "plug", "type": "socket", "settings": {
            "entity": "switch.plug", "name": "Socket", "widget": "socket", "socket": {"power": power},
        }}]
        before = validate_document(doc)
        numeric = encode_document(doc)
        self.assertIn(b'"scale":0.125', numeric)
        power["scale"] = encode_socket_scale(power["scale"])
        encoded = encode_document(doc)
        self.assertIn(b'"scale":"0.125"', encoded)
        parsed = decode_document(encoded)
        after = validate_document(parsed)
        for field in ("bindings", "widgets", "rooms", "room_content_height"):
            self.assertEqual(after[field], before[field])
        self.assertEqual(encode_document(parsed), encoded)
        restored = to_panel_config(parsed)
        self.assertEqual(restored["pages"]["room"]["entities"][0]["socket"]["power"]["scale"], 0.125)
        self.assertEqual(power["scale"], "0.125")

    def test_socket_decimal_scale_boundaries(self):
        for value, text in ((1, "1"), (1000, "1000"), (0.001, "0.001"), (1e-12, "0.000000000001")):
            self.assertEqual(encode_socket_scale(value), text)
            self.assertEqual(decode_socket_scale(text), value)
        for value in (2.0 ** -126, 3.40282346e38):
            self.assertEqual(decode_socket_scale(encode_socket_scale(value)), value)
        for text in ("0", "", "0.0", "01", "+1", "-1", ".125", "1.", "1.00", "1e-3",
                     " 1", "0x1", "9" * 40, "0." + "0" * 39 + "1", "1" * 65):
            with self.subTest(text=text), self.assertRaises(ValueError):
                decode_socket_scale(text)
