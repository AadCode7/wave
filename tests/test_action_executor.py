import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from wave_app.action_executor import ActionExecutionError, execute_approved_step


class FakeMouse:
    def __init__(self):
        self.position = None
        self.clicks = []
        self.scrolls = []

    def click(self, button, count):
        self.clicks.append((button, count))

    def scroll(self, dx, dy):
        self.scrolls.append((dx, dy))


class FakeKeyboard:
    def __init__(self):
        self.pressed = []
        self.released = []
        self.typed = []

    def press(self, key):
        self.pressed.append(key)

    def release(self, key):
        self.released.append(key)

    def type(self, value):
        self.typed.append(value)


class ActionExecutorTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.model = {
            "schema": {"name": "wave.screen_model", "version": "1.1"},
            "capture": {
                "captured_at": self.now.isoformat(),
                "active_window": "Example App",
                "screen": {"width": 1000, "height": 800},
            },
            "elements": [{
                "id": "screen_0001",
                "role": "interactive_control",
                "text": "Continue",
                "actionable": True,
                "bounds": {"x": 100, "y": 180, "width": 120, "height": 36},
                "relationships": [],
                "evidence": [{"id": "uia_001"}],
            }],
        }
        self.step = {
            "operation": "select_control",
            "target_element_id": "screen_0001",
            "target_label": "Continue",
            "target_bounds": {"x": 100, "y": 180, "width": 120, "height": 36},
            "evidence_ids": ["uia_001"],
        }

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_executor_accepts_screen_model_v12(self):
        model = {
            "schema": {"name": "wave.screen_model", "version": "1.2"},
            "capture": {"screen": {"width": 1200, "height": 800}},
            "elements": [{
                "id": "ocr_file", "role": "text", "text": "Project Notes",
                "bounds": {"x": 220, "y": 180, "width": 110, "height": 24},
                "actionable": False,
                "evidence": [{"id": "ocr_project_notes", "source": "ocr", "text": "Project Notes"}],
            }],
        }
        step = {
            "operation": "select_control", "target_element_id": "ocr_file",
            "target_label": "Project Notes",
            "target_bounds": {"x": 220, "y": 180, "width": 110, "height": 24},
            "evidence_ids": ["ocr_project_notes"],
        }
        target = _resolve_target(step, model)
        self.assertEqual(target["label"], "Project Notes")
        self.assertEqual(target["x"], 275)
        self.assertEqual(target["y"], 192)

    def test_types_into_blank_uia_edit_surface(self, _platform):
        model = {**self.model, "elements": [{
            "id": "screen_blank", "role": "input", "element_type": "edit", "text": "",
            "actionable": True, "bounds": {"x": 100, "y": 100, "width": 700, "height": 500},
            "relationships": [], "evidence": [{"id": "uia_edit", "source": "uia", "text": ""}],
        }]}
        step = {
            "operation": "type_text", "target_element_id": "screen_blank",
            "target_label": "Editable text area",
            "target_bounds": {"x": 100, "y": 100, "width": 700, "height": 500},
            "evidence_ids": ["uia_edit"], "text_value": "hello typing test",
        }
        mouse, keyboard = FakeMouse(), FakeKeyboard()
        result = execute_approved_step(
            step, model, approved=True, now=datetime.now(timezone.utc), foreground_title="Example App",
            mouse_controller=mouse, keyboard_controller=keyboard,
        )
        self.assertTrue(result["executed"])
        self.assertEqual(mouse.position, (450, 350))
        self.assertEqual(keyboard.typed, ["hello typing test"])

    @patch("wave_app.action_executor._activate_application_window", return_value="Untitled - Notepad")
    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_approved_activation_uses_observed_window_title_and_requires_fresh_capture(self, _platform, activate):
        model = {**self.model, "capture": {**self.model["capture"], "application_windows": [
            {"title": "Untitled - Notepad", "foreground": False, "minimized": False}
        ]}}
        step = {"operation": "activate_window", "target_label": "Untitled - Notepad"}
        result = execute_approved_step(
            step, model, approved=True, now=self.now, foreground_title="Example App"
        )
        self.assertTrue(result["executed"])
        self.assertEqual(result["operation"], "activate_window")
        self.assertTrue(result["requires_fresh_capture"])
        activate.assert_called_once_with("Untitled - Notepad")

    @patch("wave_app.action_executor.get_foreground_window_title", return_value="Example App")
    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    @patch("wave_app.windows_tools.run_tool", return_value={"opened": True, "path": "C:/Downloads"})
    def test_windows_tool_requires_approval_and_uses_allowlisted_dispatch(self, run_tool, _platform, _foreground):
        step = {"operation": "windows_tool", "tool_id": "open_path",
                "tool_args": {"path": "C:/Downloads"}}
        result = execute_approved_step(step, self.model, approved=True, now=self.now,
                                       foreground_title="Example App")
        self.assertTrue(result["executed"])
        self.assertEqual(result["tool_id"], "open_path")
        self.assertTrue(result["requires_fresh_capture"])
        run_tool.assert_called_once_with("open_path", {"path": "C:/Downloads"})
    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_approved_click_uses_center_of_grounded_bounds(self, _platform):
        mouse = FakeMouse()
        result = execute_approved_step(
            self.step, self.model, approved=True, now=self.now,
            foreground_title="Example App", mouse_controller=mouse,
        )
        self.assertTrue(result["executed"])
        self.assertEqual(mouse.position, (160, 198))
        self.assertEqual(len(mouse.clicks), 1)
        self.assertEqual(mouse.clicks[0][1], 1)
        self.assertEqual(result["mouse_click_count"], 1)
        self.assertEqual(result["target_label"], "Continue")
        self.assertFalse(result["input_text_sent"])

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_approved_click_on_ocr_text_uses_its_bounding_box(self, _platform):
        model = {**self.model, "elements": [{
            "id": "screen_text_0001", "role": "text", "text": "Privacy policy",
            "actionable": False, "sources": ["ocr"], "confidence": 0.91,
            "bounds": {"x": 400, "y": 650, "width": 120, "height": 24},
            "relationships": [],
            "evidence": [{
                "id": "ocr_001", "source": "ocr", "text": "Privacy policy",
                "confidence": 0.91,
            }],
        }]}
        step = {
            "operation": "click_text", "target_element_id": "screen_text_0001",
            "target_label": "Privacy policy", "evidence_ids": ["ocr_001"],
        }
        mouse = FakeMouse()
        result = execute_approved_step(
            step, model, approved=True, now=self.now,
            foreground_title="Example App", mouse_controller=mouse,
        )
        self.assertEqual(mouse.position, (460, 662))
        self.assertEqual(result["operation"], "click_text")
        self.assertFalse(result["clickability_verified"])
        self.assertEqual(len(mouse.clicks), 1)

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_low_confidence_ocr_text_can_be_clicked_after_explicit_approval(self, _platform):
        model = {**self.model, "elements": [{
            "id": "screen_text_0001", "role": "text", "text": "Privacy policy",
            "actionable": False, "sources": ["ocr"], "confidence": 0.50,
            "bounds": {"x": 400, "y": 650, "width": 120, "height": 24},
            "relationships": [],
            "evidence": [{
                "id": "ocr_001", "source": "ocr", "text": "Privacy policy",
                "confidence": 0.50,
            }],
        }]}
        step = {
            "operation": "click_text", "target_element_id": "screen_text_0001",
            "target_label": "Privacy policy", "evidence_ids": ["ocr_001"],
        }
        mouse = FakeMouse()
        result = execute_approved_step(
            step, model, approved=True, now=self.now,
            foreground_title="Example App", mouse_controller=mouse,
        )
        self.assertTrue(result["executed"])
        self.assertEqual(mouse.position, (460, 662))
        self.assertEqual(len(mouse.clicks), 1)

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_ui_automation_text_node_can_be_clicked(self, _platform):
        model = {**self.model, "elements": [{
            "id": "screen_ui_text_0001", "role": "ui_control", "text": "Sign In",
            "actionable": False, "sources": ["uia"], "confidence": 1.0,
            "bounds": {"x": 300, "y": 220, "width": 90, "height": 28},
            "relationships": [],
            "evidence": [{
                "id": "uia_text_001", "source": "uia", "text": "Sign In",
                "confidence": 1.0,
            }],
        }]}
        step = {
            "operation": "click_text", "target_element_id": "screen_ui_text_0001",
            "target_label": "Sign In", "evidence_ids": ["uia_text_001"],
        }
        mouse = FakeMouse()
        result = execute_approved_step(
            step, model, approved=True, now=self.now,
            foreground_title="Example App", mouse_controller=mouse,
        )
        self.assertTrue(result["executed"])
        self.assertEqual(mouse.position, (345, 234))

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_unapproved_action_is_rejected(self, _platform):
        mouse = FakeMouse()
        with self.assertRaises(ActionExecutionError):
            execute_approved_step(
                self.step, self.model, approved=False, now=self.now,
                foreground_title="Example App", mouse_controller=mouse,
            )
        self.assertEqual(mouse.clicks, [])

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_old_capture_timestamp_does_not_block_an_approved_action(self, _platform):
        old_model = {**self.model, "capture": {**self.model["capture"],
            "captured_at": (self.now - timedelta(seconds=60)).isoformat()}}
        mouse = FakeMouse()
        result = execute_approved_step(
            self.step, old_model, approved=True, now=self.now,
            foreground_title="Example App", mouse_controller=mouse,
        )
        self.assertTrue(result["executed"])
        self.assertEqual(mouse.clicks[0][1], 1)

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_foreground_window_identity_does_not_block_desktop_coordinate_action(self, _platform):
        mouse = FakeMouse()
        result = execute_approved_step(
            self.step, self.model, approved=True, now=self.now,
            foreground_title="Different App", mouse_controller=mouse,
        )
        self.assertTrue(result["executed"])
        self.assertEqual(len(mouse.clicks), 1)
        self.assertEqual(mouse.clicks[0][1], 1)

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_ocr_text_can_be_double_clicked_as_a_coordinate_target(self, _platform):
        model = {**self.model, "elements": [{
            "id": "ocr_folder", "role": "text", "element_type": "text",
            "text": "DSP", "actionable": False,
            "bounds": {"x": 300, "y": 220, "width": 70, "height": 24},
            "relationships": [],
            "evidence": [{"id": "ocr_dsp", "source": "ocr", "text": "DSP"}],
        }]}
        step = {
            "operation": "double_click", "target_element_id": "ocr_folder",
            "target_label": "DSP",
            "target_bounds": {"x": 300, "y": 220, "width": 70, "height": 24},
            "evidence_ids": ["ocr_dsp"],
        }
        mouse = FakeMouse()
        result = execute_approved_step(
            step, model, approved=True, now=self.now,
            foreground_title="Different App", mouse_controller=mouse,
        )
        self.assertTrue(result["executed"])
        self.assertEqual(mouse.position, (335, 232))
        self.assertEqual(len(mouse.clicks), 2)
        self.assertEqual([click[1] for click in mouse.clicks], [1, 1])

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_revalidates_same_control_when_uia_element_ids_are_reordered(self, _platform):
        reordered = {**self.model, "elements": [
            {
                "id": "screen_0001", "role": "interactive_control", "text": "Delete",
                "actionable": True,
                "bounds": {"x": 500, "y": 500, "width": 100, "height": 36},
                "relationships": [],
                "evidence": [{"id": "uia_009", "source": "uia", "text": "Delete"}],
            },
            {
                "id": "screen_0002", "role": "interactive_control", "text": "Continue",
                "actionable": True,
                "bounds": {"x": 102, "y": 181, "width": 118, "height": 35},
                "relationships": [],
                "evidence": [{"id": "uia_010", "source": "uia", "text": "Continue"}],
            },
        ]}
        mouse = FakeMouse()
        result = execute_approved_step(
            self.step, reordered, approved=True, now=self.now,
            foreground_title="Example App", mouse_controller=mouse,
        )
        self.assertTrue(result["executed"])
        self.assertEqual(mouse.position, (161, 198))
        self.assertEqual(result["target_element_id"], "screen_0002")
        self.assertEqual(result["planned_target_element_id"], "screen_0001")

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_revalidation_does_not_choose_same_label_far_away(self, _platform):
        moved = {**self.model, "elements": [{
            "id": "screen_0002", "role": "interactive_control", "text": "Continue",
            "actionable": True,
            "bounds": {"x": 600, "y": 600, "width": 120, "height": 36},
            "relationships": [],
            "evidence": [{"id": "uia_010", "source": "uia", "text": "Continue"}],
        }]}
        mouse = FakeMouse()
        with self.assertRaises(ActionExecutionError):
            execute_approved_step(
                self.step, moved, approved=True, now=self.now,
                foreground_title="Example App", mouse_controller=mouse,
            )
        self.assertEqual(mouse.clicks, [])

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_changed_target_label_is_rejected(self, _platform):
        changed = {**self.model, "elements": [{**self.model["elements"][0], "text": "Delete"}]}
        mouse = FakeMouse()
        with self.assertRaises(ActionExecutionError):
            execute_approved_step(
                self.step, changed, approved=True, now=self.now,
                foreground_title="Example App", mouse_controller=mouse,
            )
        self.assertEqual(mouse.clicks, [])

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_unsupported_operation_is_rejected(self, _platform):
        step = {**self.step, "operation": "type_text"}
        mouse = FakeMouse()
        with self.assertRaises(ActionExecutionError):
            execute_approved_step(
                step, self.model, approved=True, now=self.now,
                foreground_title="Example App", mouse_controller=mouse,
            )
        self.assertEqual(mouse.clicks, [])

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_out_of_screen_target_is_rejected(self, _platform):
        changed = {**self.model, "elements": [{**self.model["elements"][0],
            "bounds": {"x": 990, "y": 790, "width": 50, "height": 40}}]}
        mouse = FakeMouse()
        with self.assertRaises(ActionExecutionError):
            execute_approved_step(
                self.step, changed, approved=True, now=self.now,
                foreground_title="Example App", mouse_controller=mouse,
            )
        self.assertEqual(mouse.clicks, [])

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_approved_double_click_sends_two_mouse_clicks(self, _platform):
        mouse = FakeMouse()
        step = {**self.step, "operation": "double_click"}
        result = execute_approved_step(
            step, self.model, approved=True, now=self.now,
            foreground_title="Example App", mouse_controller=mouse,
        )
        self.assertTrue(result["executed"])
        self.assertEqual(mouse.position, (160, 198))
        self.assertEqual(len(mouse.clicks), 2)
        self.assertEqual([click[1] for click in mouse.clicks], [1, 1])
        self.assertEqual(result["mouse_click_count"], 2)

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_approved_right_click_uses_right_mouse_button(self, _platform):
        mouse = FakeMouse()
        step = {**self.step, "operation": "right_click"}
        result = execute_approved_step(
            step, self.model, approved=True, now=self.now,
            foreground_title="Example App", mouse_controller=mouse,
        )
        self.assertTrue(result["executed"])
        self.assertEqual(mouse.position, (160, 198))
        self.assertEqual(len(mouse.clicks), 1)
        self.assertEqual(getattr(mouse.clicks[0][0], "name", mouse.clicks[0][0]), "right")
        self.assertEqual(mouse.clicks[0][1], 1)
        self.assertEqual(result["operation"], "right_click")

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_approved_type_text_clicks_verified_input_and_types_exact_value(self, _platform):
        model = {**self.model, "elements": [{
            "id": "email_input", "role": "input", "text": "Email",
            "actionable": True,
            "bounds": {"x": 100, "y": 120, "width": 300, "height": 32},
            "relationships": [],
            "evidence": [{"id": "email_evidence", "source": "uia", "text": "Email"}],
        }]}
        step = {
            "operation": "type_text", "target_element_id": "email_input",
            "target_label": "Email", "target_bounds": model["elements"][0]["bounds"],
            "evidence_ids": ["email_evidence"], "text_value": "aadit@example.com",
        }
        mouse, keyboard = FakeMouse(), FakeKeyboard()
        result = execute_approved_step(
            step, model, approved=True, now=self.now,
            foreground_title="Example App", mouse_controller=mouse,
            keyboard_controller=keyboard,
        )
        self.assertEqual(mouse.position, (250, 136))
        self.assertEqual(len(mouse.clicks), 1)
        self.assertEqual(mouse.clicks[0][1], 1)
        self.assertEqual(keyboard.typed, ["aadit@example.com"])
        self.assertTrue(result["input_focus_requested"])
        self.assertEqual(result["mouse_click_count"], 1)
        self.assertTrue(result["input_text_sent"])
        self.assertEqual(result["input_character_count"], 17)
        self.assertNotIn("text_value", result)

    @patch("wave_app.action_executor.time.sleep")
    @patch("wave_app.action_executor._send_unicode_text")
    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_production_typing_uses_native_unicode_when_no_test_keyboard_is_injected(
        self, _platform, send_unicode, _sleep
    ):
        model = {**self.model, "elements": [{
            "id": "email_input", "role": "input", "text": "Email",
            "actionable": True,
            "bounds": {"x": 100, "y": 120, "width": 300, "height": 32},
            "relationships": [],
            "evidence": [{"id": "email_evidence", "source": "uia", "text": "Email"}],
        }]}
        step = {
            "operation": "type_text", "target_element_id": "email_input",
            "target_label": "Email", "target_bounds": model["elements"][0]["bounds"],
            "evidence_ids": ["email_evidence"], "text_value": "Power & sleep – 30 минут",
        }
        mouse = FakeMouse()
        result = execute_approved_step(
            step, model, approved=True, now=self.now,
            foreground_title="Example App", mouse_controller=mouse,
        )
        self.assertEqual(mouse.clicks[0][1], 1)
        send_unicode.assert_called_once_with("Power & sleep – 30 минут")
        self.assertTrue(result["input_text_sent"])

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_type_text_rejects_empty_value_before_moving_or_clicking(self, _platform):
        model = {**self.model, "elements": [{
            "id": "email_input", "role": "input", "text": "Email",
            "actionable": True,
            "bounds": {"x": 100, "y": 120, "width": 300, "height": 32},
            "relationships": [],
            "evidence": [{"id": "email_evidence", "source": "uia", "text": "Email"}],
        }]}
        step = {
            "operation": "type_text", "target_element_id": "email_input",
            "target_label": "Email", "target_bounds": model["elements"][0]["bounds"],
            "evidence_ids": ["email_evidence"], "text_value": "",
        }
        mouse, keyboard = FakeMouse(), FakeKeyboard()
        with self.assertRaises(ActionExecutionError):
            execute_approved_step(
                step, model, approved=True, now=self.now,
                foreground_title="Example App", mouse_controller=mouse,
                keyboard_controller=keyboard,
            )
        self.assertIsNone(mouse.position)
        self.assertEqual(mouse.clicks, [])
        self.assertEqual(keyboard.typed, [])

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_type_text_allows_multiline_text_and_preserves_exact_value(self, _platform):
        model = {**self.model, "elements": [{
            "id": "email_input", "role": "input", "element_type": "edit", "text": "Email",
            "actionable": True,
            "bounds": {"x": 100, "y": 120, "width": 300, "height": 32},
            "relationships": [],
            "evidence": [{"id": "email_evidence", "source": "uia", "text": "Email"}],
        }]}
        value = "first line\nsecond line\t😀 !?"
        step = {
            "operation": "type_text", "target_element_id": "email_input",
            "target_label": "Email", "target_bounds": model["elements"][0]["bounds"],
            "evidence_ids": ["email_evidence"], "text_value": value,
        }
        mouse, keyboard = FakeMouse(), FakeKeyboard()
        result = execute_approved_step(
            step, model, approved=True, now=self.now,
            foreground_title="Example App", mouse_controller=mouse,
            keyboard_controller=keyboard,
        )
        self.assertTrue(result["input_text_sent"])
        self.assertEqual(keyboard.typed, [value])
        self.assertEqual(len(mouse.clicks), 1)
        self.assertEqual(mouse.clicks[0][1], 1)

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_type_text_rejects_non_input_targets_without_clicking(self, _platform):
        step = {
            **self.step,
            "operation": "type_text",
            "text_value": "Aadit",
        }
        mouse, keyboard = FakeMouse(), FakeKeyboard()
        with self.assertRaises(ActionExecutionError):
            execute_approved_step(
                step, self.model, approved=True, now=self.now,
                foreground_title="Example App", mouse_controller=mouse,
                keyboard_controller=keyboard,
            )
        self.assertIsNone(mouse.position)
        self.assertEqual(mouse.clicks, [])
        self.assertEqual(keyboard.typed, [])

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_type_text_rejects_values_over_2000_characters_before_clicking(self, _platform):
        model = {**self.model, "elements": [{
            "id": "email_input", "role": "input", "text": "Email",
            "actionable": True,
            "bounds": {"x": 100, "y": 120, "width": 300, "height": 32},
            "relationships": [],
            "evidence": [{"id": "email_evidence", "source": "uia", "text": "Email"}],
        }]}
        step = {
            "operation": "type_text", "target_element_id": "email_input",
            "target_label": "Email", "target_bounds": model["elements"][0]["bounds"],
            "evidence_ids": ["email_evidence"], "text_value": "x" * 2001,
        }
        mouse, keyboard = FakeMouse(), FakeKeyboard()
        with self.assertRaises(ActionExecutionError):
            execute_approved_step(
                step, model, approved=True, now=self.now,
                foreground_title="Example App", mouse_controller=mouse,
                keyboard_controller=keyboard,
            )
        self.assertIsNone(mouse.position)
        self.assertEqual(mouse.clicks, [])
        self.assertEqual(keyboard.typed, [])

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_revalidation_refuses_two_nearby_same_label_controls(self, _platform):
        model = {**self.model, "elements": [
            {
                "id": "screen_0002", "role": "interactive_control", "text": "Continue",
                "actionable": True,
                "bounds": {"x": 100, "y": 180, "width": 120, "height": 36},
                "relationships": [],
                "evidence": [{"id": "uia_002", "source": "uia", "text": "Continue"}],
            },
            {
                "id": "screen_0003", "role": "interactive_control", "text": "Continue",
                "actionable": True,
                "bounds": {"x": 101, "y": 181, "width": 120, "height": 36},
                "relationships": [],
                "evidence": [{"id": "uia_003", "source": "uia", "text": "Continue"}],
            },
        ]}
        mouse = FakeMouse()
        with self.assertRaises(ActionExecutionError):
            execute_approved_step(
                self.step, model, approved=True, now=self.now,
                foreground_title="Example App", mouse_controller=mouse,
            )
        self.assertIsNone(mouse.position)
        self.assertEqual(mouse.clicks, [])

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_approved_press_key_sends_only_allowlisted_shortcut(self, _platform):
        keyboard = FakeKeyboard()
        result = execute_approved_step(
            {"operation": "press_key", "key": "CTRL+L"},
            self.model, approved=True, now=self.now,
            foreground_title="Example App", keyboard_controller=keyboard,
        )
        self.assertTrue(result["executed"])
        self.assertEqual(result["key_sent"], "CTRL+L")
        self.assertEqual(len(keyboard.pressed), 2)
        self.assertEqual(len(keyboard.released), 2)

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_unapproved_key_action_is_rejected(self, _platform):
        keyboard = FakeKeyboard()
        with self.assertRaises(ActionExecutionError):
            execute_approved_step(
                {"operation": "press_key", "key": "CTRL+L"},
                self.model, approved=False, now=self.now,
                foreground_title="Example App", keyboard_controller=keyboard,
            )
        self.assertEqual(keyboard.pressed, [])

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_disallowed_key_chord_is_rejected(self, _platform):
        keyboard = FakeKeyboard()
        with self.assertRaises(ActionExecutionError):
            execute_approved_step(
                {"operation": "press_key", "key": "CTRL+ALT+DELETE"},
                self.model, approved=True, now=self.now,
                foreground_title="Example App", keyboard_controller=keyboard,
            )
        self.assertEqual(keyboard.pressed, [])

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_approved_scroll_uses_bounded_amount(self, _platform):
        class ScrollMouse(FakeMouse):
            def __init__(self):
                super().__init__()
                self.scrolls = []
            def scroll(self, dx, dy):
                self.scrolls.append((dx, dy))

        mouse = ScrollMouse()
        result = execute_approved_step(
            {"operation": "scroll", "direction": "down", "amount": 20},
            self.model, approved=True, now=self.now,
            foreground_title="Example App", mouse_controller=mouse,
        )
        self.assertEqual(mouse.position, (500, 400))
        self.assertEqual(mouse.scrolls, [(0, -8)])
        self.assertEqual(result["amount"], 8)


    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_scroll_uses_current_pointer_location_instead_of_forcing_screen_centre(self, _platform):
        mouse = FakeMouse()
        mouse.position = (420, 360)
        result = execute_approved_step(
            {"operation": "scroll", "direction": "down", "amount": 4},
            self.model,
            approved=True,
            now=self.now,
            foreground_title="Example App",
            mouse_controller=mouse,
        )
        self.assertEqual(mouse.position, (420, 360))
        self.assertEqual(mouse.scrolls, [(0, -4)])
        self.assertEqual(result["scroll_position"], {"x": 420, "y": 360})

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_approved_enter_key_is_sent_to_keyboard_controller(self, _platform):
        keyboard = FakeKeyboard()
        result = execute_approved_step(
            {"operation": "press_key", "key": "ENTER"},
            self.model,
            approved=True,
            now=self.now,
            foreground_title="Example App",
            keyboard_controller=keyboard,
        )
        self.assertTrue(result["executed"])
        self.assertEqual(result["key_sent"], "ENTER")
        self.assertEqual(len(keyboard.pressed), 1)
        self.assertEqual(keyboard.pressed, keyboard.released)


class SemanticDocumentCanvasResolutionTests(unittest.TestCase):
    def test_app_profile_canvas_is_revalidated_as_an_input_target(self):
        from wave_app.action_executor import _resolve_target

        model = {
            "schema": {"name": "wave.screen_model", "version": "1.1"},
            "capture": {"screen": {"width": 1920, "height": 1080}},
            "elements": [{
                "id": "canvas",
                "role": "input",
                "element_type": "document_canvas",
                "text": "Notepad document canvas",
                "bounds": {"x": 126, "y": 178, "width": 1188, "height": 756},
                "actionable": True,
                "evidence": [{
                    "id": "profile_notepad_document_canvas",
                    "source": "app_profile",
                    "text": "Notepad document canvas",
                }],
                "relationships": [],
            }],
        }
        target = _resolve_target({
            "operation": "type_text",
            "target_element_id": "canvas",
            "target_label": "Notepad document canvas",
            "target_bounds": {"x": 126, "y": 178, "width": 1188, "height": 756},
        }, model)
        self.assertEqual(target["label"], "Notepad document canvas")
        self.assertEqual(target["x"], 720)
        self.assertEqual(target["y"], 556)



    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_typing_into_semantic_notepad_document_canvas_executes(self, _platform):
        model = {
            "schema": {"name": "wave.screen_model", "version": "1.1"},
            "capture": {"screen": {"width": 1920, "height": 1080}},
            "elements": [{
                "id": "canvas",
                "role": "input",
                "element_type": "document_canvas",
                "text": "Notepad document canvas",
                "bounds": {"x": 126, "y": 178, "width": 1188, "height": 756},
                "actionable": True,
                "evidence": [{
                    "id": "profile_notepad_document_canvas",
                    "source": "app_profile",
                    "text": "Notepad document canvas",
                }],
                "relationships": [],
            }],
        }
        step = {
            "operation": "type_text",
            "target_element_id": "canvas",
            "target_label": "Notepad document canvas",
            "target_bounds": {"x": 126, "y": 178, "width": 1188, "height": 756},
            "evidence_ids": ["profile_notepad_document_canvas"],
            "text_value": "hello from WAVE",
        }
        mouse, keyboard = FakeMouse(), FakeKeyboard()
        result = execute_approved_step(
            step, model, approved=True, now=datetime.now(timezone.utc),
            foreground_title="Notepad", mouse_controller=mouse,
            keyboard_controller=keyboard,
        )
        self.assertTrue(result["input_text_sent"])
        self.assertEqual(keyboard.typed, ["hello from WAVE"])


    @patch("wave_app.action_executor._window_rect_for_title", return_value={"x": 100, "y": 80, "width": 1000, "height": 700})
    @patch("wave_app.action_executor._activate_application_window", return_value="Untitled - Notepad")
    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_app_profile_typing_clicks_inside_named_window_without_input_inventory(self, _platform, activate, rect):
        model = {
            "schema": {"name": "wave.screen_model", "version": "1.1"},
            "capture": {
                "screen": {"width": 1920, "height": 1080},
                # Deliberately no Screen Model window inventory: executor resolves
                # the named app from live Windows window titles.
                "application_windows": [],
            },
            "elements": [],
        }
        step = {
            "operation": "app_profile_type",
            "target_window_title": "Untitled - Notepad",
            "target_label": "Untitled - Notepad",
            "coordinate_profile": "app_default",
            "text_value": "hello from WAVE",
        }
        mouse, keyboard = FakeMouse(), FakeKeyboard()
        result = execute_approved_step(
            step, model, approved=True, now=datetime.now(timezone.utc),
            foreground_title="Example App", mouse_controller=mouse,
            keyboard_controller=keyboard,
        )
        self.assertTrue(result["input_text_sent"])
        self.assertEqual(mouse.position, (600, 430))
        self.assertEqual(len(mouse.clicks), 1)
        self.assertEqual(keyboard.typed, ["hello from WAVE"])
        activate.assert_called_once_with("Untitled - Notepad")
        rect.assert_called_once_with("Untitled - Notepad")


    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_typing_accepts_punctuation_emoji_and_multiline_text(self, _platform):
        model = {
            "schema": {"name": "wave.screen_model", "version": "1.1"},
            "capture": {"active_window": "Example App", "screen": {"width": 1000, "height": 800}},
            "elements": [{
            "id": "screen_blank", "role": "input", "element_type": "edit", "text": "",
            "actionable": True, "bounds": {"x": 100, "y": 100, "width": 700, "height": 500},
            "relationships": [], "evidence": [{"id": "uia_edit", "source": "uia", "text": ""}],
        }]}
        value = "Hello, world! @#$%^&*() — café — नमस्ते 😀\nSecond line\tTabbed"
        step = {
            "operation": "type_text", "target_element_id": "screen_blank",
            "target_label": "Editable text area",
            "target_bounds": {"x": 100, "y": 100, "width": 700, "height": 500},
            "evidence_ids": ["uia_edit"], "text_value": value,
        }
        mouse, keyboard = FakeMouse(), FakeKeyboard()
        result = execute_approved_step(
            step, model, approved=True, now=datetime.now(timezone.utc),
            foreground_title="Example App", mouse_controller=mouse,
            keyboard_controller=keyboard,
        )
        self.assertTrue(result["input_text_sent"])
        self.assertEqual(keyboard.typed, [value])
        self.assertEqual(result["input_character_count"], len(value))

    @patch("ctypes.WinDLL")
    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_unicode_sender_builds_correct_utf16_events_for_emoji_and_punctuation(self, _platform, win_dll):
        import ctypes
        from wave_app.action_executor import _send_unicode_text

        import unittest.mock
        user32 = unittest.mock.MagicMock()
        win_dll.return_value = user32
        value = "A!?😀"
        expected_units = [0x0041, 0x0021, 0x003F, 0xD83D, 0xDE00]
        user32.SendInput.return_value = len(expected_units) * 2

        method = _send_unicode_text(value)

        self.assertEqual(method, "sendinput")
        args = user32.SendInput.call_args.args
        self.assertEqual(args[0], len(expected_units) * 2)
        events = args[1]
        self.assertEqual(
            [events[index].ki.wScan for index in range(0, len(events), 2)],
            expected_units,
        )
        self.assertEqual(
            [events[index].ki.dwFlags for index in range(0, len(events), 2)],
            [0x0004] * len(expected_units),
        )
        self.assertEqual(
            [events[index].ki.dwFlags for index in range(1, len(events), 2)],
            [0x0006] * len(expected_units),
        )
        expected_input_size = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
        self.assertEqual(ctypes.sizeof(type(events[0])), expected_input_size)
        self.assertEqual(args[2], expected_input_size)

    @patch("wave_app.action_executor._paste_unicode_text_via_clipboard", return_value="clipboard_paste")
    @patch("ctypes.WinDLL")
    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_unicode_sender_uses_clipboard_when_windows_rejects_entire_input_batch(
        self, _platform, win_dll, paste,
    ):
        import unittest.mock
        from wave_app.action_executor import _send_unicode_text

        user32 = unittest.mock.MagicMock()
        user32.SendInput.return_value = 0
        win_dll.return_value = user32

        self.assertEqual(_send_unicode_text("😀"), "clipboard_paste")
        paste.assert_called_once_with("😀")



if __name__ == "__main__":
    unittest.main()
