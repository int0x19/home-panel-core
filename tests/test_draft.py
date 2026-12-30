"""Shared logical sensor edits; no browser, HA, firmware source or device I/O."""

from copy import deepcopy
import json
from pathlib import Path
import random
import shutil
import subprocess
import unittest

from home_panel_core import asset_path
from home_panel_core.runtime_model.panel_runtime import validate_document
from home_panel_core.testing import DOCUMENT, FakeTransport, capability_document


@unittest.skipUnless(shutil.which("node"), "Node required for shared draft asset")
class SensorDraftTests(unittest.TestCase):
    def setUp(self):
        self.doc = deepcopy(DOCUMENT)
        self.caps = capability_document(FakeTransport(with_capabilities=True).state, readings=True)

    def run_edits(self, *operations, document=None, caps=None):
        source = self.doc if document is None else document
        result = subprocess.run(["node", str(Path(__file__).with_name("draft_driver.mjs")), str(asset_path("runtime-draft.mjs"))],
            input=json.dumps({"document":source, "capabilities":self.caps if caps is None else caps, "operations":operations}),
            capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report["unchanged"])
        return report

    def sensor(self, id="temperature", entity="sensor.bedroom_temperature", **settings):
        return {"type":"put_sensor", "room":"room", "target":"room", "id":id,
                "settings":{"entity":entity, "name":"Temperature", **settings}}

    def status(self, **settings):
        return {"type":"put_status", "room":"room", "target":"room", "id":"plug_problem",
                "settings":{"entity":"binary_sensor.plug_problem", "name":"Plug fault",
                            "device_class":"problem", **settings}}

    def test_climate_is_negotiated_and_never_grouped_or_compact(self):
        add = {"type": "put_climate", "room": "room", "target": "room", "id": "ac",
               "settings": {"entity": "climate.test", "name": "AC", "unit": "\u00b0F"}}
        self.assertEqual(self.run_edits(add)["errors"], ["capability"])
        self.caps["features"].append("climate-json-readback.v1")
        report = self.run_edits(add, self.sensor())
        self.assertEqual(report["errors"], [])
        doc = report["document"]
        self.assertTrue(report["writable"])
        self.assertIn("widget.climate", doc["requires"])
        self.assertEqual(report["plans"][0]["height"], validate_document(doc)["room_content_height"]["room"])
        self.assertEqual(self.run_edits({**add, "target": "actions"})["errors"], ["sensor_page"])
        repeated = {**add, "target": "empty", "settings": {**add["settings"], "unit": "\u00b0C"}}
        self.assertEqual(self.run_edits(repeated, document=doc)["errors"], ["climate_unit"])
        move = self.run_edits({**add, "previous": "ac", "target": "empty"}, document=doc)
        self.assertEqual(move["document"]["rooms"][2]["widgets"][0]["id"], "ac")
        removed = self.run_edits({"type": "delete_climate", "room": "empty", "id": "ac"}, document=move["document"])
        self.assertNotIn("widget.climate", removed["document"]["requires"])
        self.caps["features"].remove("climate-json-readback.v1")
        self.assertFalse(self.run_edits(document=doc)["writable"])

    def test_appliances_preserve_profiles_and_match_flash_geometry_and_budget(self):
        add_hum = {"type":"put_humidifier", "room":"room", "target":"room", "id":"humidifier",
                   "settings":{"entity":"humidifier.test", "name":"Humidifier", "humidifier":{
                       "modes":[{"label":m, "value":m} for m in ("Auto", "Low", "Mid", "High")],
                       "water_entity":"sensor.tank", "water_attribute":"level"}}}
        add_plug = {"type":"put_socket", "room":"room", "target":"room", "id":"plug",
                    "settings":{"entity":"switch.plug", "name":"Plug", "widget":"socket", "socket":{
                        "power":{"entity":"sensor.power", "kind":"numeric", "name":"Power", "scale":"1",
                                 "precision":1, "unit":"W"}}}}
        self.assertEqual(self.run_edits(add_hum, add_plug)["errors"], ["capability", "capability"])
        caps = deepcopy(self.caps)
        caps["features"].append("appliance-json-readback.v1")
        caps["validation"]["json_appliances"] = {"max_humidifiers":2, "max_sockets":1}
        light = {"type":"put_light", "room":"room", "target":"room", "id":"lamp", "name":"Lamp",
                 "source":{"entity":"light.lamp", "light_type":"dimmer"}}
        caps["features"].append("light-json-sources.v1")
        caps["validation"]["json_lights"] = {"profiles":["dimmer"], "max_sources":2, "min_kelvin":1000, "max_kelvin":40000}
        caps["limits"].update(widgets=32, entity_bindings=32, subscriptions=32)
        report = self.run_edits(add_hum, add_plug, light, self.sensor("power", "sensor.power"), caps=caps)
        self.assertEqual(report["errors"], [])
        doc = report["document"]
        check = validate_document(doc)
        self.assertEqual(report["plans"][0]["height"], check["room_content_height"]["room"])
        self.assertEqual(check["flash_bindings"], 11)
        self.assertTrue(report["writable"])
        self.assertFalse(self.run_edits(document=doc)["writable"])
        repeats = self.run_edits({**add_plug, "target":"empty"}, document=doc, caps=caps)
        self.assertEqual(repeats["errors"], [])
        caps["limits"]["entity_bindings"] = 11
        self.assertEqual(self.run_edits(self.sensor("extra", "sensor.extra"), document=doc, caps=caps)["errors"], ["binding_limit"])
        second = deepcopy(add_plug)
        second["settings"]["entity"] = "switch.other"
        second["target"] = "empty"
        self.assertEqual(self.run_edits(second, document=doc, caps=caps)["errors"], ["appliance_limit"])
        broken = deepcopy(add_plug)
        broken["settings"]["socket"]["power"]["scale"] = 1
        self.assertEqual(self.run_edits(broken, caps=caps)["errors"], ["appliance_fields"])
        removed = self.run_edits({"type":"delete_socket", "room":"room", "id":"plug"}, document=doc, caps=caps)
        self.assertNotIn("widget.socket", removed["document"]["requires"])

    def test_light_uses_only_negotiated_profile_and_counts_as_a_compact_tile(self):
        add = {"type":"put_light", "room":"room", "target":"room", "id":"known_light", "name":"Corner Light"}
        self.assertEqual(self.run_edits(add)["errors"], ["capability"])
        self.caps["validation"]["read_only_light"] = {
            "entity":"light.bedroom_corner_light", "min_color_temperature":2000, "max_color_temperature":7042}
        report = self.run_edits(add)
        self.assertEqual(report["errors"], [])
        doc = report["document"]
        self.assertEqual(doc["rooms"][0]["widgets"][0]["settings"], {
            "name":"Corner Light", "entity":"light.bedroom_corner_light", "light_type":"rgb_color_temp",
            "min_color_temperature":2000, "max_color_temperature":7042})
        self.assertEqual(report["plans"][0]["height"], validate_document(doc)["room_content_height"]["room"])
        self.assertIn("widget.light", doc["requires"])
        self.assertNotIn("widget.light", self.caps["features"])
        self.assertFalse(report["writable"])
        self.caps["features"].append("light-readback-write.v1")
        self.assertTrue(self.run_edits(document=doc)["writable"])
        duplicate = deepcopy(doc)
        duplicate["rooms"][2]["widgets"].append(deepcopy(doc["rooms"][0]["widgets"][0]))
        self.assertFalse(self.run_edits(document=duplicate)["writable"])
        self.assertEqual(self.run_edits({**add, "target":"empty", "id":"duplicate"}, document=doc)["errors"], ["duplicate"])
        self.assertEqual(self.run_edits({**add, "target":"actions"})["errors"], ["sensor_page"])
        moved = self.run_edits({**add, "previous":"known_light", "target":"empty", "name":"Lamp"}, document=doc)
        self.assertEqual(moved["errors"], [])
        self.assertEqual(moved["document"]["rooms"][2]["widgets"][0]["id"], "known_light")
        removed = self.run_edits({"type":"delete_light", "room":"empty", "id":"known_light"}, document=moved["document"])
        self.assertNotIn("widget.light", removed["document"]["requires"])
        self.caps["validation"]["read_only_light"]["max_color_temperature"] = 6500
        self.assertFalse(self.run_edits(document=doc)["writable"])
        self.assertEqual(self.run_edits({**add, "previous":"known_light"}, document=doc)["errors"], ["opaque_room"])

    def test_binary_status_edit_move_delete_and_shared_geometry(self):
        add = self.status()
        report = self.run_edits(self.sensor(), add, {"type":"move_status", "room":"room", "id":"plug_problem", "offset":-1})
        self.assertEqual(report["errors"], [])
        doc = report["document"]
        self.assertEqual(doc["rooms"][0]["widgets"][0]["type"], "status")
        self.assertIn("widget.status", doc["requires"])
        self.assertEqual(report["plans"][0]["height"], validate_document(doc)["room_content_height"]["room"])
        move = self.status(name="Outlet fault")
        move.update(previous="plug_problem", id="ignored", target="empty")
        report = self.run_edits(move, document=doc)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["document"]["rooms"][2]["widgets"][0],
                         {"id":"plug_problem", "type":"status", "settings":move["settings"]})
        report = self.run_edits({"type":"delete_status", "room":"empty", "id":"plug_problem"}, document=report["document"])
        self.assertEqual(report["errors"], [])
        self.assertNotIn("widget.status", report["document"]["requires"])

    def test_runtime_light_requires_opt_in_and_preserves_source_on_rename(self):
        compiled = {"entity":"light.corner", "min_color_temperature":2000, "max_color_temperature":7042}
        self.caps["validation"]["read_only_light"] = compiled
        self.caps["features"].append("light-readback-write.v1")
        source = {"entity":"light.selected", "light_type":"rgb_color_temp",
                  "min_color_temperature":1700, "max_color_temperature":6500}
        add = {"type":"put_light", "room":"room", "target":"room", "id":"light_tile", "name":"Selected"}
        self.assertEqual(self.run_edits({**add, "source":source})["errors"], ["capability"])
        self.caps["features"].append("light-runtime-source.v1")
        report = self.run_edits({**add, "source":source})
        self.assertEqual(report["errors"], [])
        self.assertTrue(report["writable"])
        self.assertNotIn("light-runtime-source.v1", report["document"]["requires"])
        renamed = self.run_edits({**add, "previous":"light_tile", "name":"New name"}, document=report["document"])
        self.assertEqual(renamed["document"]["rooms"][0]["widgets"][-1]["settings"], {**source, "name":"New name"})
        for change in ({"min_color_temperature":999}, {"max_color_temperature":40001}, {"entity":"light.corner"}):
            self.assertEqual(self.run_edits({**add, "source":{**source, **change}})["errors"], ["capability"])
        self.caps["features"].remove("light-runtime-source.v1")
        self.assertFalse(self.run_edits(document=report["document"])["writable"])

    def test_mixed_light_authoring_matches_room_and_source_limits(self):
        self.caps["validation"]["read_only_light"] = {
            "entity": "light.corner", "min_color_temperature": 2000, "max_color_temperature": 7042}
        self.caps["features"].extend(["light-readback-write.v1", "light-runtime-source.v1"])
        source = {"entity": "light.selected", "light_type": "rgb_color_temp",
                  "min_color_temperature": 1700, "max_color_temperature": 6500}
        add = {"type": "put_light", "room": "room", "target": "room", "id": "corner", "name": "Corner"}
        second = {**add, "id": "selected", "name": "Selected", "source": source}
        single = self.run_edits(add)
        self.assertIsNone(single["additions"][0])
        self.assertEqual(self.run_edits(second, document=single["document"])["errors"], ["duplicate"])
        self.caps["features"].append("light-mixed-sources.v1")
        self.assertEqual(self.run_edits(document=single["document"])["additions"][0], {"source": None})
        pair = self.run_edits(second, document=single["document"])
        self.assertEqual(pair["errors"], [])
        self.assertTrue(pair["writable"])
        self.assertIsNone(pair["additions"][0])
        self.assertEqual(pair["additions"][2]["source"]["entity"], "light.corner")
        self.assertNotIn("light-mixed-sources.v1", pair["document"]["requires"])
        self.assertEqual(pair["plans"][0]["height"], validate_document(pair["document"])["room_content_height"]["room"])
        repeated = self.run_edits({**second, "target": "empty", "id": "repeat"}, document=pair["document"])
        self.assertEqual(repeated["errors"], [])
        self.assertTrue(repeated["writable"])
        for operation in (
                {**second, "target": "empty", "id": "extra", "source": {**source, "entity": "light.third"}},
                {**second, "target": "empty", "id": "extra"},
                {**second, "previous": "selected", "source": {**source, "min_color_temperature": 1800}},
                {"type": "delete_light", "room": "room", "id": "corner"},
        ):
            with self.subTest(operation=operation):
                self.assertEqual(self.run_edits(operation, document=repeated["document"])["errors"], ["duplicate"])
        legacy = deepcopy(self.caps)
        legacy["features"].remove("light-mixed-sources.v1")
        self.assertFalse(self.run_edits(document=pair["document"], caps=legacy)["writable"])

    def test_json_light_add_move_repeat_and_refuse_fifth_source(self):
        caps = capability_document(FakeTransport(with_capabilities=True).state, json_lights=True)
        add = {"type": "put_light", "room": "room", "target": "room", "id": "mirror", "name": "Mirror"}
        white = {"entity": "light.mirror", "light_type": "color_temp", "min_color_temperature": 2000,
                 "max_color_temperature": 6536}
        self.assertEqual(self.run_edits(caps=caps)["additions"][0], {"source": None})
        operations = [{**add, "source": white}, *(
            {**add, "id": kind, "source": {"entity": f"light.{kind}", "light_type": kind}}
            for kind in ("dimmer", "rgb", "rgb_color_temp"))]
        report = self.run_edits(*operations, caps=caps)
        self.assertEqual(report["errors"], [])
        self.assertTrue(report["writable"])
        doc = report["document"]
        self.assertNotIn("light-json-sources.v1", doc["requires"])
        self.assertIsNone(report["additions"][0])
        moved = self.run_edits({**add, "previous": "mirror", "target": "empty"}, document=doc, caps=caps)
        self.assertEqual(moved["errors"], [])
        self.assertEqual(moved["document"]["rooms"][-1]["widgets"][0]["id"], "mirror")
        repeat = {**add, "id": "repeat", "target": "empty", "source": white}
        self.assertTrue(self.run_edits(repeat, document=doc, caps=caps)["writable"])
        for source in ({**white, "entity": "light.fifth"}, {**white, "max_color_temperature": 6500}):
            self.assertEqual(self.run_edits({**repeat, "source": source}, document=doc, caps=caps)["errors"], ["duplicate"])

    def test_status_requires_inventory_and_stays_read_only_without_support(self):
        doc = self.run_edits(self.status())["document"]
        for field, value in (("features", "widget.status"), ("widget_types", "status")):
            caps = deepcopy(self.caps)
            caps[field].remove(value)
            self.assertEqual(self.run_edits(self.status(), caps=caps)["errors"], ["capability"])
            report = self.run_edits({"type":"delete_status", "room":"room", "id":"plug_problem"}, document=doc, caps=caps)
            self.assertEqual(report["errors"], ["opaque_sensor"])
            self.assertEqual(report["document"], doc)
        for settings, error in (({"entity":"switch.plug"}, "entity"), ({"entity":"sensor.power"}, "entity"),
                                ({"group":"air"}, "sensor_fields"), ({"unit":"kWh"}, "sensor_fields")):
            self.assertEqual(self.run_edits(self.status(**settings))["errors"], [error])
        self.assertEqual(self.run_edits({**self.status(), "target":"actions"})["errors"], ["sensor_page"])
        self.assertEqual(self.run_edits(self.status(), self.status())["errors"], ["duplicate"])
        self.caps["limits"]["entity_bindings"] = 3
        self.assertEqual(self.run_edits(self.status())["errors"], ["binding_limit"])

    def test_named_and_unnamed_groups_stable_ids_and_cross_room_move(self):
        temperature = self.sensor(group="comfort", unit="\u00b0C", device_class="temperature")
        humidity = self.sensor("humidity", "sensor.bedroom_humidity", group="comfort", unit="%", device_class="humidity")
        temperature["group_name"] = "\u041a\u043e\u043c\u043d\u0430\u0442\u0430"
        report = self.run_edits(temperature, humidity)
        self.assertEqual(report["errors"], [])
        doc = report["document"]
        self.assertEqual(doc["rooms"][0]["groups"], {"comfort":{"name":"\u041a\u043e\u043c\u043d\u0430\u0442\u0430"}})
        self.assertEqual(report["plans"][0]["height"], doc["style"]["layout"]["sensor_group_height"])
        edit = self.sensor(id="ignored", group="comfort", unit="K")
        edit.update(previous="temperature", group_name="")
        report = self.run_edits(edit, document=doc)
        self.assertEqual(report["document"]["rooms"][0]["groups"], {"comfort":{}})
        self.assertEqual(report["document"]["rooms"][0]["widgets"][0]["id"], "temperature")
        edit.update(target="empty", group_name="Air")
        report = self.run_edits(edit, document=report["document"])
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["document"]["rooms"][2]["groups"], {"comfort":{"name":"Air"}})
        report = self.run_edits({"type":"delete_sensor", "room":"room", "id":"humidity"}, document=report["document"])
        self.assertEqual(report["document"]["rooms"][0]["groups"], {})
        self.assertIn("sensor-groups.v1", report["document"]["requires"])
        validate_document(report["document"])

    def test_last_sensor_removal_prunes_owned_features(self):
        report = self.run_edits(self.sensor(group="air"), {"type":"delete_sensor", "room":"room", "id":"temperature"})
        self.assertEqual(report["errors"], [])
        self.assertNotIn("widget.sensor", report["document"]["requires"])
        self.assertNotIn("sensor-groups.v1", report["document"]["requires"])
        self.assertEqual(report["document"], self.doc)

    def test_features_widget_inventory_and_action_pages_are_enforced(self):
        for change in (lambda c:c["features"].remove("widget.sensor"), lambda c:c["widget_types"].remove("sensor"),
                       lambda c:c["features"].remove("sensor-groups.v1")):
            caps = deepcopy(self.caps); change(caps)
            self.assertEqual(self.run_edits(self.sensor(group="air"), caps=caps)["errors"], ["capability"])
        operation = self.sensor(); operation["target"] = "actions"
        self.assertEqual(self.run_edits(operation)["errors"], ["sensor_page"])
        report = self.run_edits(self.sensor(), {"type":"room_settings", "room":"room", "name":"Actions", "kind":"actions"})
        self.assertEqual(report["errors"], ["sensor_page"])
        self.assertNotIn("kind", report["document"]["rooms"][0])

    def test_bad_settings_and_duplicate_placements_are_atomic(self):
        for fields, code in (({"entity":"light.no"}, "entity"), ({"name":""}, "text"),
                             ({"name":"\ud800"}, "text"), ({"unit":42}, "text"),
                             ({"unit":"bad\nunit"}, "text"), ({"device_class":""}, "text"),
                             ({"group":"not an id"}, "group"), ({"simulator":{"value":25}}, "sensor_fields")):
            report = self.run_edits(self.sensor(**fields))
            self.assertEqual(report["errors"], [code], fields)
            self.assertEqual(report["document"], self.doc)
        operation = self.sensor(group="air"); operation["group_name"] = "\u042f" * 129
        self.assertEqual(self.run_edits(operation)["errors"], ["text"])
        report = self.run_edits(self.sensor(), self.sensor("other"), self.sensor(entity="sensor.other"))
        self.assertEqual(report["errors"], ["duplicate", "duplicate"])

    def test_repeated_sources_share_binding_budget_but_ids_remain_room_local(self):
        self.caps["limits"]["entity_bindings"] = 4  # Three existing actions plus one sensor.
        repeated = self.sensor(); repeated["target"] = "empty"
        report = self.run_edits(self.sensor(), repeated, self.sensor("humidity", "sensor.humidity"))
        self.assertEqual(report["errors"], ["binding_limit"])
        self.assertEqual(validate_document(report["document"])["bindings"], 4)

    def test_opaque_fields_are_preserved_and_not_silently_overwritten(self):
        doc = self.run_edits(self.sensor(group="air"))["document"]
        doc["rooms"][0]["groups"]["air"]["future"] = {"keep":True}
        report = self.run_edits(self.sensor("humidity", "sensor.humidity", group="air"),
            {"type":"delete_room", "room":"room"},
            {"type":"room_settings", "room":"room", "name":"Kitchen", "kind":"room"}, document=doc)
        self.assertEqual(report["errors"], ["opaque_room", "opaque_room"])
        self.assertEqual(report["document"]["rooms"][0]["groups"], doc["rooms"][0]["groups"])
        self.assertEqual(report["document"]["rooms"][0]["widgets"], doc["rooms"][0]["widgets"])

    def test_groups_named_like_object_properties_are_safe(self):
        for group in ("__proto__", "constructor", "to_string"):
            operation = self.sensor(group=group); operation["group_name"] = "Air"
            report = self.run_edits(operation)
            self.assertEqual(report["errors"], [])
            self.assertEqual(report["document"]["rooms"][0]["groups"], {group:{"name":"Air"}})
            validate_document(report["document"])

    def test_mixed_actions_use_available_space_and_group_title_changes_fit_atomically(self):
        doc = deepcopy(self.doc)
        doc["rooms"][0]["widgets"] = doc["rooms"][1]["widgets"]
        doc["rooms"][1]["widgets"] = []
        report = self.run_edits(self.sensor(group="air"), document=doc)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["plans"][0]["height"], 212)
        doc = self.run_edits(*(self.sensor(f"s{i}", f"sensor.s{i}", group="air") for i in range(9)))["document"]
        doc["style"]["layout"]["sensor_group_height"] = 80
        report = self.run_edits({**self.sensor("ignored", "sensor.s0", group="air"), "previous":"s0", "group_name":"Air"}, document=doc)
        self.assertEqual(report["errors"], ["room_full"])
        self.assertEqual(report["document"], doc)

    def test_planner_matches_python_for_named_groups_nonadjacent_members_and_moves(self):
        rng = random.Random(56)
        for columns in range(1, 7):
            for named in (False, True):
                doc = deepcopy(self.doc)
                doc["style"]["layout"]["sensor_group_columns"] = columns
                operations = [self.sensor(f"s{i}", f"sensor.s{i}", group="air") for i in range(4)]
                operations[0]["group_name"] = "Air" if named else ""
                doc = self.run_edits(*operations, document=doc)["document"]
                doc["rooms"][0]["widgets"].extend(doc["rooms"][1]["widgets"][:2])
                doc["rooms"][1]["widgets"] = []
                rng.shuffle(doc["rooms"][0]["widgets"])
                report = self.run_edits({"type":"move_sensor", "room":"room", "id":"s1", "offset":1}, document=doc)
                model = validate_document(report["document"])
                self.assertEqual(report["plans"][0]["height"], model["room_content_height"]["room"])
                self.assertEqual(report["plans"][0]["available"], model["room_available_height"])

    def test_dense_group_width_guard_matches_native_contract(self):
        doc = deepcopy(self.doc)
        doc["style"]["layout"].update(sensor_group_columns=6, sensor_icon_size=24)
        report = self.run_edits(*(self.sensor(f"s{i}", f"sensor.s{i}", group="air") for i in range(6)), document=doc)
        self.assertEqual(report["errors"], ["geometry"])
        self.assertEqual(len(report["document"]["rooms"][0]["widgets"]), 5)


if __name__ == "__main__":
    unittest.main()
