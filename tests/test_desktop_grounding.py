import sys
import types
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from wave_app.action_executor import _resolve_target
from wave_app.config import AppConfig
from wave_app.perception import PerceptionEngine
from wave_app.screen_graph import ScreenSnapshot
from wave_app.screen_model import build_screen_model
from wave_app.worker_agents import resolve_text_entry_action


class FocusedTypingGroundingTests(unittest.TestCase):
    def test_focused_blank_editable_field_is_a_valid_typing_target(self):
        model = {
            "capture": {"active_window": "Untitled - Notepad", "screen": {"width": 1200, "height": 800}},
            "elements": [{
                "id": "screen_0000",
                "role": "input",
                "element_type": "edit",
                "text": "",
                "actionable": True,
                "bounds": {"x": 100, "y": 140, "width": 900, "height": 580},
                "evidence": [{"id": "uia_focused_editable", "source": "uia", "text": ""}],
            }],
        }
        result = resolve_text_entry_action({
            "operation": "type_text",
            "target": "focused text field",
            "text_value": "Hello from WAVE",
        }, model)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["target_element_id"], "screen_0000")
        self.assertEqual(result["step"]["target_bounds"], model["elements"][0]["bounds"])
        self.assertEqual(result["step"]["text_value"], "Hello from WAVE")

    def test_missing_target_uses_only_one_observed_focused_field(self):
        model = {
            "elements": [{
                "id": "screen_0000",
                "role": "input",
                "element_type": "edit",
                "text": "",
                "actionable": True,
                "bounds": {"x": 20, "y": 30, "width": 300, "height": 100},
                "evidence": [{"id": "uia_focused_editable", "source": "uia", "text": ""}],
            }],
        }
        result = resolve_text_entry_action({
            "operation": "type_text", "text_value": "Hello",
        }, model)
        self.assertEqual(result["status"], "resolved")

    def test_arbitrary_ocr_region_is_not_a_focused_typing_target(self):
        model = {"elements": [{
            "id": "ocr_blank",
            "role": "text",
            "element_type": "text",
            "text": "Some visible label",
            "actionable": False,
            "bounds": {"x": 20, "y": 30, "width": 100, "height": 20},
            "evidence": [{"id": "ocr", "source": "ocr", "text": "Some visible label"}],
        }]}
        result = resolve_text_entry_action({
            "operation": "type_text", "text_value": "Hello",
        }, model)
        self.assertEqual(result["status"], "blocked")


class SmartTypingSurfaceTests(unittest.TestCase):
    def make_element(self, element_id, kind, text, x=100, y=100, width=300, height=35, name="", automation_id="", source="uia"):
        return {
            "id": element_id, "role": "input", "element_type": kind, "text": text,
            "name": name, "automation_id": automation_id,
            "bounds": {"x": x, "y": y, "width": width, "height": height},
            "actionable": True, "sources": [source],
            "evidence": [{"id": element_id + "_evidence", "source": source, "text": text}],
        }

    def resolve(self, element, target, value="sample text", active="Mail App"):
        return resolve_text_entry_action({
            "operation": "type_text", "target": target, "target_phrase": target,
            "text_value": value,
        }, {"capture": {"active_window": active}, "elements": [element]})

    def test_named_searchbox_resolves_by_control_type(self):
        element = self.make_element("search", "searchbox", "", automation_id="SearchBox")
        result = self.resolve(element, "Search")
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["target_element_id"], "search")

    def test_named_textbox_resolves_by_accessible_name(self):
        element = self.make_element("email", "edit", "", name="Email address")
        result = self.resolve(element, "Email address", "test@example.com")
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["target_element_id"], "email")

    def test_generic_current_field_uses_observed_focus(self):
        element = self.make_element("focused", "edit", "")
        element["evidence"] = [
            {"id": "uia_focused_editable", "source": "uia", "text": ""},
            {"id": "focused_evidence", "source": "uia", "text": ""},
        ]
        result = self.resolve(element, "focused field", "hello")
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["target_element_id"], "focused")

    def test_ocr_only_region_never_becomes_typing_target(self):
        element = self.make_element("ocr", "textbox", "", source="ocr")
        result = self.resolve(element, "Search")
        self.assertEqual(result["status"], "blocked")

    def test_two_searchboxes_matching_same_name_are_blocked(self):
        first = self.make_element("search_one", "searchbox", "", automation_id="Search")
        second = self.make_element("search_two", "searchbox", "", automation_id="Search", x=500)
        result = resolve_text_entry_action({
            "operation": "type_text", "target": "Search", "text_value": "query",
        }, {"capture": {"active_window": "Browser"}, "elements": [first, second]})
        self.assertEqual(result["status"], "blocked")
        self.assertIn("will not guess", result["reason"])

class LabelToInputGroundingTests(unittest.TestCase):
    def make_model(self, fields):
        return {
            "capture": {"active_window": "Mail App"},
            "elements": fields,
        }

    def element(self, element_id, role, kind, text, x, y, width, height):
        source = "uia"
        return {
            "id": element_id,
            "role": role,
            "element_type": kind,
            "text": text,
            "bounds": {"x": x, "y": y, "width": width, "height": height},
            "actionable": role == "input",
            "evidence": [{"id": element_id + "_evidence", "source": source, "text": text}],
        }

    def test_email_label_resolves_to_input_below_not_label_bounds(self):
        model = self.make_model([
            self.element("email_label", "text", "Text", "Email", 100, 100, 70, 22),
            self.element("email_box", "input", "Edit", "", 100, 130, 320, 36),
        ])
        result = resolve_text_entry_action({
            "operation": "type_text", "target": "Email",
            "text_value": "aadit@example.com",
        }, model)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["target_element_id"], "email_box")
        self.assertEqual(result["step"]["target_bounds"], model["elements"][1]["bounds"])
        self.assertEqual(result["step"]["text_value"], "aadit@example.com")
        self.assertEqual(result["grounding_method"], "label_to_nearby_input")

    def test_normalized_merged_uia_sources_are_accepted(self):
        model = self.make_model([
            {
                **self.element("email_label", "text", "Text", "Email", 100, 100, 70, 22),
                "sources": ["uia", "ocr"],
                "evidence": [{"id": "email_label", "source": "ocr", "text": "Email"}],
            },
            {
                **self.element("email_box", "input", "Edit", "", 100, 130, 320, 36),
                "sources": ["uia"],
                "evidence": [{"id": "email_box", "source": "uia", "text": ""}],
            },
        ])
        result = resolve_text_entry_action({
            "operation": "type_text", "target": "Email", "text_value": "x",
        }, model)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["target_element_id"], "email_box")

    def test_label_does_not_resolve_to_button_or_ocr_only_region(self):
        model = self.make_model([
            self.element("email_label", "text", "Text", "Email", 100, 100, 70, 22),
            self.element("email_button", "interactive_control", "Button", "Email", 100, 130, 120, 36),
        ])
        result = resolve_text_entry_action({
            "operation": "type_text", "target": "Email", "text_value": "x",
        }, model)
        self.assertEqual(result["status"], "blocked")

    def test_duplicate_nearby_inputs_are_not_guessed(self):
        model = self.make_model([
            self.element("email_label", "text", "Text", "Email", 100, 100, 70, 22),
            self.element("input_one", "input", "Edit", "", 100, 130, 320, 36),
            self.element("input_two", "input", "Edit", "", 100, 135, 320, 36),
        ])
        result = resolve_text_entry_action({
            "operation": "type_text", "target": "Email", "text_value": "x",
        }, model)
        self.assertEqual(result["status"], "blocked")
        self.assertGreater(result["candidate_count"], 1)


class ForegroundEditableProbeTests(unittest.TestCase):
    def test_probe_adds_only_the_currently_focused_editable_control(self):
        focused = SimpleNamespace(
            element_info=SimpleNamespace(control_type="Edit"),
            rectangle=lambda: SimpleNamespace(left=40, top=50, right=540, bottom=350),
            window_text=lambda: "",
        )
        foreground = SimpleNamespace(
            window_text=lambda: "Untitled - Notepad",
            get_focus=lambda: focused,
        )
        fake_pywinauto = types.SimpleNamespace(Desktop=lambda backend: object())
        snapshot = ScreenSnapshot.create(1000, 700)
        engine = PerceptionEngine(AppConfig(enable_windows_ui=True))
        with (
            patch("wave_app.perception.platform.system", return_value="Windows"),
            patch("wave_app.perception._enumerate_application_windows", return_value=[{
                "title": "Untitled - Notepad", "process_name": "notepad.exe", "foreground": True,
                "client_bounds": {"x": 10, "y": 30, "width": 900, "height": 600},
            }]),
            patch("wave_app.perception._get_active_window", return_value=foreground),
            patch.dict(sys.modules, {"pywinauto": fake_pywinauto}),
        ):
            engine._foreground_editable_context(snapshot)
        self.assertEqual(snapshot.active_window, "Untitled - Notepad")
        self.assertEqual(len(snapshot.elements), 1)
        self.assertEqual(snapshot.elements[0].element_type, "edit")
        self.assertEqual(snapshot.elements[0].bounds, (40, 50, 500, 300))
        self.assertEqual(snapshot.elements[0].source, "uia")

        # The real screen-model builder replaces element IDs, so the worker
        # must recognize the focused field through its preserved evidence ID.
        model = build_screen_model(snapshot)
        result = resolve_text_entry_action({
            "operation": "type_text",
            "text_value": "Focused field test",
        }, model)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["target_label"], "Editable text area")


class OcrCoordinateClickTests(unittest.TestCase):
    def test_single_click_can_execute_against_exact_ocr_text_hitbox(self):
        model = {
            "schema": {"name": "wave.screen_model", "version": "1.1"},
            "capture": {"screen": {"width": 1200, "height": 800}},
            "elements": [{
                "id": "ocr_file",
                "role": "text",
                "element_type": "text",
                "text": "Project Notes",
                "bounds": {"x": 220, "y": 180, "width": 110, "height": 24},
                "actionable": False,
                "evidence": [{"id": "ocr_project_notes", "source": "ocr", "text": "Project Notes"}],
            }],
        }
        step = {
            "operation": "select_control",
            "target_element_id": "ocr_file",
            "target_label": "Project Notes",
            "target_bounds": {"x": 220, "y": 180, "width": 110, "height": 24},
            "evidence_ids": ["ocr_project_notes"],
        }
        target = _resolve_target(step, model)
        self.assertEqual(target["label"], "Project Notes")
        self.assertEqual(target["x"], 275)
        self.assertEqual(target["y"], 192)


    def test_visual_label_can_ground_nonstandard_uia_pane_as_typing_surface(self):
        # Some Windows/browser controls expose their input area as Pane or
        # Custom rather than Edit/TextBox. The label + nearby rectangle still
        # identifies a plausible focus target; executor clicks it before typing.
        label = {
            "id": "search_label", "role": "text", "element_type": "text",
            "text": "Search", "bounds": {"x": 100, "y": 80, "width": 70, "height": 24},
            "actionable": False, "sources": ["uia"],
            "evidence": [{"id": "search_label_evidence", "source": "uia", "text": "Search"}],
        }
        surface = {
            "id": "search_surface", "role": "input", "element_type": "pane",
            "text": "", "name": "", "automation_id": "SearchSurface",
            "bounds": {"x": 100, "y": 110, "width": 420, "height": 38},
            "actionable": True, "sources": ["uia"],
            "evidence": [{"id": "search_surface_evidence", "source": "uia", "text": ""}],
        }
        result = resolve_text_entry_action({
            "operation": "type_text", "target": "Search",
            "target_phrase": "Search", "text_value": "machine learning",
        }, {"capture": {"active_window": "Browser"}, "elements": [label, surface]})
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["target_element_id"], "search_surface")
        self.assertEqual(result["grounding_method"], "label_to_nearby_input")
        self.assertEqual(result["step"]["target_bounds"], surface["bounds"])





class FixedApplicationZoneTypingTests(unittest.TestCase):
    def make_window(self, title, process, x=80, y=40, width=1000, height=700):
        return {
            "title": title, "process_name": process, "foreground": False,
            "client_bounds": {"x": x, "y": y, "width": width, "height": height},
        }

    def resolve(self, target, windows):
        model = {
            "capture": {
                "active_window": "Unrelated app",
                "application_windows": windows,
                "screen": {"width": 1920, "height": 1080},
            },
            "elements": [],
        }
        return resolve_text_entry_action({
            "operation": "type_text", "target": target, "target_phrase": target,
            "text_value": "Hello World",
        }, model)

    def test_notepad_uses_fixed_relative_document_canvas_without_uia_edit(self):
        result = self.resolve("Notepad", [self.make_window("Untitled - Notepad", "notepad.exe")])
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["grounding_method"], "app_profile_coordinates")
        self.assertEqual(result["step"]["app_profile"], "notepad_canvas")
        bounds = result["step"]["target_bounds"]
        self.assertEqual((bounds["x"] + 8, bounds["y"] + 8), (580, 355))

    def test_explorer_uses_location_bar_zone_when_no_edit_control_is_exposed(self):
        result = self.resolve("File Explorer", [self.make_window("Home", "explorer.exe")])
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["step"]["app_profile"], "explorer_location")
        self.assertEqual(result["target_label"], "Application location bar")

    def test_chrome_uses_address_bar_zone_when_no_edit_control_is_exposed(self):
        result = self.resolve("Chrome", [self.make_window("Google Chrome", "chrome.exe")])
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["step"]["app_profile"], "browser_address")

    def test_ambiguous_windows_are_not_arbitrarily_selected(self):
        result = self.resolve("Notepad", [
            self.make_window("Untitled - Notepad", "notepad.exe"),
            self.make_window("Notes - Notepad", "notepad.exe"),
        ])
        self.assertEqual(result["status"], "blocked")


if __name__ == "__main__":
    unittest.main()
