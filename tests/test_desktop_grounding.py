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


if __name__ == "__main__":
    unittest.main()
