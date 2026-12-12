import unittest
from datetime import datetime, timezone

from wave_app.worker_agents import resolve_click_target, resolve_pointer_action, resolve_keyboard_action


class ClickTargetWorkerTests(unittest.TestCase):
    def make_model(self):
        return {
            "schema": {"name": "wave.screen_model", "version": "1.1"},
            "capture": {
                "captured_at": datetime.now(timezone.utc).isoformat(),
                "active_window": "Example App",
                "screen": {"width": 1000, "height": 800},
            },
            "elements": [
                {
                    "id": "continue_button",
                    "role": "interactive_control",
                    "element_type": "button",
                    "text": "Continue",
                    "bounds": {"x": 100, "y": 100, "width": 120, "height": 36},
                    "actionable": True,
                    "sources": ["uia"],
                    "evidence": [{"id": "uia_continue", "source": "uia", "text": "Continue"}],
                },
                {
                    "id": "help_link",
                    "role": "text",
                    "element_type": "hyperlink",
                    "text": "Help centre",
                    "bounds": {"x": 100, "y": 160, "width": 120, "height": 24},
                    "actionable": True,
                    "sources": ["uia"],
                    "evidence": [{"id": "uia_help", "source": "uia", "text": "Help centre"}],
                },
                {
                    "id": "plain_ocr_text",
                    "role": "text",
                    "element_type": "text",
                    "text": "Terms and conditions",
                    "bounds": {"x": 100, "y": 220, "width": 200, "height": 24},
                    "actionable": False,
                    "sources": ["ocr"],
                    "evidence": [{"id": "ocr_terms", "source": "ocr", "text": "Terms and conditions"}],
                },
                {
                    "id": "name_input",
                    "role": "input",
                    "element_type": "edit",
                    "text": "Name",
                    "bounds": {"x": 100, "y": 280, "width": 200, "height": 30},
                    "actionable": True,
                    "sources": ["uia"],
                    "evidence": [{"id": "uia_name", "source": "uia", "text": "Name"}],
                },
            ],
        }

    def click(self, target):
        return {"operation": "click", "target": target, "target_phrase": target}

    def test_resolves_button_to_exact_clickable_control(self):
        result = resolve_click_target(self.click("Continue"), self.make_model())
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["target_element_id"], "continue_button")
        self.assertEqual(result["target_label"], "Continue")
        self.assertEqual(result["target_role"], "interactive_control")

    def test_resolves_semantically_clickable_text(self):
        result = resolve_click_target(self.click("Help centre"), self.make_model())
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["target_element_id"], "help_link")
        self.assertEqual(result["step"]["operation"], "click_text")

    def test_ocr_text_is_resolved_as_a_coordinate_click_target(self):
        model = self.make_model()
        model["elements"] = [model["elements"][2]]
        result = resolve_click_target(self.click("Terms and conditions"), model)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["target_element_id"], "plain_ocr_text")
        self.assertEqual(result["step"]["operation"], "click_text")

    def test_ocr_target_must_match_exactly_not_a_similar_folder_name(self):
        model = self.make_model()
        model["elements"] = [{
            "id": "sheffield_folder",
            "role": "text",
            "element_type": "text",
            "text": "Sheffield",
            "bounds": {"x": 250, "y": 180, "width": 100, "height": 24},
            "actionable": False,
            "sources": ["ocr"],
            "evidence": [{"id": "ocr_sheffield", "source": "ocr", "text": "Sheffield"}],
        }]
        result = resolve_pointer_action(
            {"operation": "click", "target": "schemas", "target_phrase": "schemas"},
            "Double click schemas folder",
            model,
        )
        self.assertEqual(result["status"], "blocked")
        self.assertIn("No exact visible-text match", result["reason"])

    def test_supervisor_cannot_replace_the_users_requested_folder_with_another_visible_label(self):
        model = self.make_model()
        model["elements"] = [
            {
                "id": "sheffield_folder",
                "role": "text",
                "element_type": "text",
                "text": "Sheffield",
                "bounds": {"x": 250, "y": 180, "width": 100, "height": 24},
                "actionable": False,
                "sources": ["ocr"],
                "evidence": [{"id": "ocr_sheffield", "source": "ocr", "text": "Sheffield"}],
            },
            {
                "id": "schemas_folder",
                "role": "text",
                "element_type": "text",
                "text": "schemas",
                "bounds": {"x": 420, "y": 180, "width": 90, "height": 24},
                "actionable": False,
                "sources": ["ocr"],
                "evidence": [{"id": "ocr_schemas", "source": "ocr", "text": "schemas"}],
            },
        ]
        # Simulate the supervisor incorrectly returning Sheffield even though
        # the user's original instruction explicitly requested schemas.
        result = resolve_pointer_action(
            {"operation": "click", "target": "Sheffield", "target_phrase": "Sheffield"},
            "Double click on 'schemas folder'",
            model,
        )
        self.assertNotEqual(result["status"], "resolved")
        self.assertNotEqual(result.get("target_element_id"), "sheffield_folder")

    def test_ocr_target_selects_exact_match_when_similar_labels_are_present(self):
        model = self.make_model()
        model["elements"] = [
            {
                "id": "sheffield_folder",
                "role": "text",
                "element_type": "text",
                "text": "Sheffield",
                "bounds": {"x": 250, "y": 180, "width": 100, "height": 24},
                "actionable": False,
                "sources": ["ocr"],
                "evidence": [{"id": "ocr_sheffield", "source": "ocr", "text": "Sheffield"}],
            },
            {
                "id": "schemas_folder",
                "role": "text",
                "element_type": "text",
                "text": "schemas",
                "bounds": {"x": 420, "y": 180, "width": 90, "height": 24},
                "actionable": False,
                "sources": ["ocr"],
                "evidence": [{"id": "ocr_schemas", "source": "ocr", "text": "schemas"}],
            },
        ]
        result = resolve_pointer_action(
            {"operation": "click", "target": "schemas", "target_phrase": "schemas"},
            "Double click schemas folder",
            model,
        )
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["target_element_id"], "schemas_folder")

    def test_rejects_input_fields_as_click_targets(self):
        model = self.make_model()
        model["elements"] = [model["elements"][3]]
        result = resolve_click_target(self.click("Name"), model)
        self.assertEqual(result["status"], "blocked")

    def test_rejects_ambiguous_duplicate_clickable_labels(self):
        model = self.make_model()
        duplicate = dict(model["elements"][0])
        duplicate["id"] = "continue_button_2"
        duplicate["bounds"] = {"x": 600, "y": 100, "width": 120, "height": 36}
        duplicate["evidence"] = [{"id": "uia_continue_2", "source": "uia", "text": "Continue"}]
        model["elements"].append(duplicate)
        result = resolve_click_target(self.click("Continue"), model)
        self.assertEqual(result["status"], "blocked")
        self.assertIn("ambiguous", result["reason"])

    def test_explicit_double_click_is_preserved(self):
        result = resolve_pointer_action(
            {"operation": "click", "target": "Continue", "target_phrase": "Continue"},
            "Double click Continue",
            self.make_model(),
        )
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["action"]["operation"], "double_click")
        self.assertEqual(result["step"]["operation"], "double_click")

    def test_repeated_explicit_double_click_requests_never_downgrade(self):
        model = self.make_model()
        for instruction in (
            "Double click Continue",
            "Double-click on Continue",
            "Click Continue twice",
            "Click twice on Continue",
        ):
            with self.subTest(instruction=instruction):
                result = resolve_pointer_action(
                    {"operation": "click", "target": "Continue", "target_phrase": "Continue"},
                    instruction,
                    model,
                )
                self.assertEqual(result["status"], "resolved")
                self.assertEqual(result["action"]["operation"], "double_click")
                self.assertEqual(result["step"]["operation"], "double_click")

    def test_open_folder_is_promoted_to_double_click(self):
        model = self.make_model()
        folder = {
            "id": "dsp_folder",
            "role": "interactive_control",
            "element_type": "listitem",
            "text": "DSP",
            "bounds": {"x": 220, "y": 180, "width": 90, "height": 80},
            "actionable": True,
            "sources": ["uia"],
            "evidence": [{"id": "uia_dsp", "source": "uia", "text": "DSP"}],
        }
        model["elements"] = [folder]
        result = resolve_pointer_action(
            {"operation": "click", "target": "DSP", "target_phrase": "DSP"},
            "Open DSP folder",
            model,
        )
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["action"]["operation"], "double_click")
        self.assertEqual(result["target_element_id"], "dsp_folder")

    def test_open_desktop_application_shortcut_uses_double_click(self):
        model = self.make_model()
        model["capture"]["active_window"] = "Program Manager"
        model["interpretation"] = {"screen_kind": "desktop"}
        model["elements"] = [{
            "id": "notepad_shortcut",
            "role": "interactive_control",
            "element_type": "listitem",
            "text": "Notepad",
            "bounds": {"x": 80, "y": 120, "width": 80, "height": 90},
            "actionable": True,
            "sources": ["uia"],
            "evidence": [{"id": "uia_notepad", "source": "uia", "text": "Notepad"}],
        }]
        result = resolve_pointer_action(
            {"operation": "click", "target": "Notepad", "target_phrase": "Notepad"},
            "Open Notepad",
            model,
        )
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["action"]["operation"], "double_click")

    def test_open_in_an_application_remains_single_click(self):
        result = resolve_pointer_action(
            {"operation": "click", "target": "Continue", "target_phrase": "Continue"},
            "Open Continue",
            self.make_model(),
        )
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["action"]["operation"], "click")

    def test_unrequested_double_click_is_rejected(self):
        result = resolve_pointer_action(
            {"operation": "double_click", "target": "Continue", "target_phrase": "Continue"},
            "Open Continue",
            self.make_model(),
        )
        self.assertEqual(result["status"], "blocked")
        self.assertIn("without explicit double-click intent", result["reason"])

    def test_explicit_right_click_resolves_actionable_control(self):
        result = resolve_pointer_action(
            {"operation": "click", "target": "Continue", "target_phrase": "Continue"},
            "Right-click Continue",
            self.make_model(),
        )
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["action"]["operation"], "right_click")
        self.assertEqual(result["step"]["operation"], "right_click")

    def test_right_click_is_not_inferred_without_user_request(self):
        result = resolve_pointer_action(
            {"operation": "right_click", "target": "Continue", "target_phrase": "Continue"},
            "Click Continue",
            self.make_model(),
        )
        self.assertEqual(result["status"], "blocked")
        self.assertIn("only when explicitly requested", result["reason"])

    def test_scroll_is_target_free_and_bounded(self):
        result = resolve_pointer_action(
            {"operation": "scroll", "target": "unneeded target", "target_phrase": "unneeded target", "direction": "down", "amount": 20},
            "Scroll down",
            self.make_model(),
        )
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["action"]["direction"], "down")
        self.assertEqual(result["action"]["amount"], 8)
        self.assertEqual(result["action"]["target"], "")
        self.assertEqual(result["action"]["target_phrase"], "")
        self.assertEqual(result["target_label"], "")
        self.assertEqual(result["target_role"], "scroll_region")

    def test_scroll_requires_a_valid_direction(self):
        result = resolve_pointer_action(
            {"operation": "scroll", "direction": "diagonal", "amount": 3},
            "Scroll",
            self.make_model(),
        )
        self.assertEqual(result["status"], "blocked")
        self.assertIn("explicit up, down, left or right", result["reason"])

    def test_text_entry_worker_resolves_only_direct_editable_inputs(self):
        from wave_app.worker_agents import resolve_text_entry_action
        model = self.make_model()
        action = {
            "operation": "type_text",
            "target": "Name",
            "target_phrase": "Name",
            "text_value": "Aadit",
        }
        result = resolve_text_entry_action(action, model)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["target_element_id"], "name_input")
        self.assertEqual(result["action"]["text_value"], "Aadit")
        self.assertEqual(result["step"]["operation"], "type_text")

    def test_text_entry_worker_rejects_buttons_and_ocr_text(self):
        from wave_app.worker_agents import resolve_text_entry_action
        model = self.make_model()
        model["elements"] = [model["elements"][0], model["elements"][2]]
        result = resolve_text_entry_action({
            "operation": "type_text", "target": "Continue",
            "target_phrase": "Continue", "text_value": "Aadit",
        }, model)
        self.assertEqual(result["status"], "blocked")
        self.assertIn("No directly observed editable field", result["reason"])

    def test_rejects_non_click_operations(self):
        result = resolve_click_target(
            {"operation": "type_text", "target": "Name"},
            self.make_model(),
        )
        self.assertEqual(result["status"], "blocked")
        self.assertIn("supports click, double-click", result["reason"])


    def test_keyboard_worker_resolves_explicit_enter_command(self):
        result = resolve_keyboard_action(
            {"operation": "press_key", "key": "ENTER"},
            "Press Enter",
        )
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["action"]["operation"], "press_key")
        self.assertEqual(result["key"], "ENTER")

    def test_keyboard_worker_rejects_keypress_without_explicit_user_intent(self):
        result = resolve_keyboard_action(
            {"operation": "press_key", "key": "ENTER"},
            "Continue with the next step",
        )
        self.assertEqual(result["status"], "blocked")
        self.assertIn("explicit user command", result["reason"])

    def test_keyboard_worker_rejects_supervisor_key_substitution(self):
        result = resolve_keyboard_action(
            {"operation": "press_key", "key": "CTRL+L"},
            "Press Enter",
        )
        self.assertEqual(result["status"], "blocked")
        self.assertIn("will not substitute", result["reason"])

    def test_keyboard_worker_rejects_keys_outside_executor_allowlist(self):
        result = resolve_keyboard_action(
            {"operation": "press_key", "key": "CTRL+ALT+DELETE"},
            "Press Ctrl+Alt+Delete",
        )
        self.assertEqual(result["status"], "blocked")
        self.assertIn("not in WAVE's keyboard allowlist", result["reason"])


class NotepadNaturalTypingResolutionTests(unittest.TestCase):
    def test_type_text_in_notepad_resolves_to_canvas_click_target(self):
        from wave_app.worker_agents import resolve_text_entry_action

        canvas = {
            "id": "notepad_canvas",
            "role": "input",
            "element_type": "document_canvas",
            "text": "Notepad document canvas",
            "bounds": {"x": 120, "y": 160, "width": 900, "height": 600},
            "actionable": True,
            "sources": ["app_profile"],
            "evidence": [{
                "id": "canvas_evidence",
                "source": "app_profile",
                "text": "Notepad document canvas",
            }],
            "relationships": [],
        }
        model = {
            "schema": {"name": "wave.screen_model", "version": "1.1"},
            "capture": {
                "active_window": "Untitled - Notepad",
                "screen": {"width": 1920, "height": 1080},
                "application_windows": [{
                    "title": "Untitled - Notepad",
                    "process_name": "notepad.exe",
                    "foreground": True,
                }],
            },
            "elements": [canvas],
        }
        result = resolve_text_entry_action({
            "operation": "type_text",
            "target": "Notepad",
            "target_phrase": "Notepad",
            "text_value": "Hello World",
        }, model)
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["target_element_id"], "notepad_canvas")
        self.assertEqual(result["step"]["operation"], "type_text")
        self.assertEqual(result["step"]["target_bounds"], canvas["bounds"])
        self.assertEqual(result["step"]["text_value"], "Hello World")
        self.assertEqual(result["action"]["target_phrase"], "Notepad document canvas")

    def test_notepad_canvas_is_not_used_when_notepad_is_not_foreground(self):
        from wave_app.worker_agents import resolve_text_entry_action

        model = {
            "schema": {"name": "wave.screen_model", "version": "1.1"},
            "capture": {
                "active_window": "Google Chrome",
                "screen": {"width": 1920, "height": 1080},
            },
            "elements": [{
                "id": "canvas", "role": "input", "element_type": "document_canvas",
                "text": "Notepad document canvas",
                "bounds": {"x": 100, "y": 100, "width": 800, "height": 500},
                "actionable": True, "sources": ["app_profile"],
                "evidence": [{"id": "canvas_evidence", "source": "app_profile", "text": "Notepad document canvas"}],
            }],
        }
        result = resolve_text_entry_action({
            "operation": "type_text", "target": "Notepad",
            "target_phrase": "Notepad", "text_value": "Hello World",
        }, model)
        self.assertEqual(result["status"], "blocked")


if __name__ == "__main__":
    unittest.main()
