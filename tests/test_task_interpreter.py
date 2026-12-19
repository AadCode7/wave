import io
import json
import unittest
import urllib.error
from unittest.mock import MagicMock, patch


from wave_app.config import AppConfig
from wave_app.task_interpreter import (
    GeminiTaskDecomposer,
    _normalise_actions,
    _fallback_actions,
    explicit_multiline_actions,
    visible_target_inventory,
    _canonical_visible_target,
)


class TaskInterpreterTests(unittest.TestCase):
    def make_screen_model(self):
        return {
            "schema": {"name": "wave.screen_model", "version": "1.1"},
            "capture": {
                "active_window": "Settings",
                "screen": {"width": 1920, "height": 1080},
            },
            "interpretation": {"screen_kind": "interactive_application"},
            "elements": [
                {
                    "id": "screen_1",
                    "role": "interactive_control",
                    "text": "Screen, sleep, & hibernate",
                    "bounds": {"x": 300, "y": 240, "width": 420, "height": 42},
                    "actionable": True,
                    "evidence": [{"id": "uia_1", "source": "uia", "text": "Screen, sleep, & hibernate"}],
                },
                {
                    "id": "screen_2",
                    "role": "interactive_control",
                    "text": "Power & battery",
                    "bounds": {"x": 300, "y": 300, "width": 420, "height": 42},
                    "actionable": True,
                    "evidence": [{"id": "uia_2", "source": "uia", "text": "Power & battery"}],
                },
            ],
        }

    def test_normalises_one_grounded_semantic_action(self):
        actions, summary, goal_complete = _normalise_actions({
            "goal_summary": "Change the sleep settings",
            "actions": [{
                "operation": "click",
                "target": "Screen, sleep, & hibernate",
                "description": "Open the display and sleep settings",
            }],
        }, self.make_screen_model())
        self.assertEqual(summary, "Change the sleep settings")
        self.assertFalse(goal_complete)
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["target_phrase"], "Screen, sleep, & hibernate")

    def test_normalises_right_click_on_a_visible_actionable_control(self):
        actions, _, _ = _normalise_actions({
            "actions": [{
                "operation": "right_click",
                "target": "Power & battery",
            }],
        }, self.make_screen_model())
        self.assertEqual(actions[0]["operation"], "right_click")
        self.assertEqual(actions[0]["target_phrase"], "Power & battery")

    def test_normalises_target_free_scroll_action(self):
        actions, _, _ = _normalise_actions({
            "actions": [{
                "operation": "scroll",
                "target": "",
                "direction": "down",
                "amount": 20,
            }],
        }, self.make_screen_model())
        self.assertEqual(actions[0]["operation"], "scroll")
        self.assertEqual(actions[0]["target_phrase"], "")
        self.assertEqual(actions[0]["direction"], "down")
        self.assertEqual(actions[0]["amount"], 8)

    def test_local_fallback_parses_right_click_intent(self):
        actions = _fallback_actions("right click Continue", self.make_screen_model())
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["operation"], "right_click")
        self.assertEqual(actions[0]["target_phrase"], "Continue")

    def test_local_fallback_parses_open_folder_as_double_click(self):
        actions = _fallback_actions("open DSP folder", self.make_screen_model())
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["operation"], "double_click")
        self.assertEqual(actions[0]["target_phrase"], "DSP")
        self.assertEqual(actions[0]["target_kind"], "folder")

    def test_local_fallback_parses_scroll_direction_and_amount(self):
        actions = _fallback_actions("scroll down by 4", self.make_screen_model())
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["operation"], "scroll")
        self.assertEqual(actions[0]["direction"], "down")
        self.assertEqual(actions[0]["amount"], 4)
        self.assertEqual(actions[0]["target_phrase"], "")

    def test_model_paraphrase_is_reconciled_to_exact_visible_label(self):
        actions, _, _ = _normalise_actions({
            "actions": [{
                "operation": "click",
                "target": "Screen & Sleep",
                "description": "Open display and sleep settings",
            }],
        }, self.make_screen_model())
        self.assertEqual(actions[0]["target_phrase"], "Screen, sleep, & hibernate")

    def test_label_reconciliation_prefers_complete_screen_label_over_short_word_match(self):
        model = self.make_screen_model()
        model["elements"].append({
            "id": "screen_3",
            "role": "interactive_control",
            "text": "Sleep",
            "bounds": {"x": 800, "y": 400, "width": 180, "height": 36},
            "actionable": True,
            "evidence": [{"id": "uia_3", "source": "uia", "text": "Sleep"}],
        })
        actions, _, _ = _normalise_actions({
            "actions": [{
                "operation": "click",
                "target": "Screen & Sleep",
                "description": "Open display and sleep settings",
            }],
        }, model)
        self.assertEqual(actions[0]["target_phrase"], "Screen, sleep, & hibernate")

    def test_click_canonicalization_can_use_ocr_text_as_coordinate_target(self):
        model = self.make_screen_model()
        model["elements"].append({
            "id": "ocr_power",
            "role": "text",
            "text": "Power",
            "bounds": {"x": 800, "y": 500, "width": 80, "height": 24},
            "actionable": False,
            "evidence": [{"id": "ocr_power_text", "source": "ocr", "text": "Power"}],
        })
        self.assertEqual(
            _canonical_visible_target("Power", "click", model),
            "Power",
        )

    def test_visible_inventory_prioritises_observed_targets(self):
        inventory = visible_target_inventory(self.make_screen_model())
        self.assertEqual(inventory[0]["label"], "Screen, sleep, & hibernate")
        self.assertTrue(inventory[0]["actionable"])
        self.assertIn("position", inventory[0])
        self.assertEqual(inventory[0]["bounds"], {"x": 300, "y": 240, "width": 420, "height": 42})
        self.assertEqual(inventory[0]["sources"], ["uia"])

    def test_rejects_application_window_title_as_click_target(self):
        model = self.make_screen_model()
        model["capture"]["application_windows"] = [{"title": "Untitled - Notepad"}]
        with self.assertRaisesRegex(ValueError, "application window title"):
            _normalise_actions({"actions": [{"operation": "click", "target": "Untitled - Notepad"}]}, model)

    def test_rejects_activate_window_because_desktop_actions_use_visible_screen_targets(self):
        model = self.make_screen_model()
        model["capture"]["application_windows"] = [{"title": "File Explorer", "foreground": False}]
        with self.assertRaisesRegex(ValueError, "unsupported operation"):
            _normalise_actions({
                "actions": [{"operation": "activate_window", "target": "File Explorer"}]
            }, model)

    def test_fallback_does_not_insert_foreground_activation_before_typing(self):
        model = self.make_screen_model()
        model["capture"]["application_windows"] = [
            {"title": "Untitled - Notepad", "foreground": False}
        ]
        actions = _fallback_actions("Type hello typing test into Notepad", model)
        self.assertFalse(any(item["operation"] == "activate_window" for item in actions))

    def test_rejects_activation_for_an_exact_observed_background_window(self):
        model = self.make_screen_model()
        model["capture"]["application_windows"] = [{"title": "Untitled - Notepad", "foreground": False}]
        with self.assertRaisesRegex(ValueError, "unsupported operation"):
            _normalise_actions({
                "actions": [{"operation": "activate_window", "target": "Untitled - Notepad"}]
            }, model)

    def test_rejects_activation_for_an_unobserved_window(self):
        with self.assertRaisesRegex(ValueError, "unsupported operation"):
            _normalise_actions({"actions": [{"operation": "activate_window", "target": "Notepad"}]}, self.make_screen_model())

    def test_rejects_type_action_without_explicit_value(self):
        with self.assertRaises(ValueError):
            _normalise_actions({
                "actions": [{"operation": "type_text", "target": "Name"}]
            })

    def test_rejects_click_action_without_target(self):
        with self.assertRaises(ValueError):
            _normalise_actions({
                "actions": [{"operation": "click", "target": ""}]
            })

    def test_rejects_unsupported_operations(self):
        with self.assertRaises(ValueError):
            _normalise_actions({
                "actions": [{"operation": "run_shell_command"}]
            })

    def test_local_fallback_does_not_activate_named_background_app_before_typing(self):
        model = self.make_screen_model()
        model["capture"]["application_windows"] = [
            {"title": "Untitled - Notepad", "foreground": False}
        ]
        actions = _fallback_actions("Type hello typing test into Notepad", model)
        self.assertFalse(any(item["operation"] == "activate_window" for item in actions))
        self.assertEqual(actions[0]["operation"], "app_profile_type")
        self.assertEqual(actions[0]["target_window_title"], "Untitled - Notepad")
        self.assertEqual(actions[0]["text_value"], "hello typing test")

    def test_local_fallback_uses_notepad_canvas_when_uia_edit_is_absent(self):
        model = self.make_screen_model()
        model["capture"]["application_windows"] = [{
            "title": "Untitled - Notepad",
            "foreground": True,
            "process_name": "notepad.exe",
        }]
        model["elements"] = [{
            "id": "canvas",
            "role": "input",
            "element_type": "document_canvas",
            "text": "Notepad document canvas",
            "actionable": True,
            "bounds": {"x": 100, "y": 180, "width": 900, "height": 600},
            "evidence": [{
                "id": "profile_notepad_document_canvas",
                "source": "app_profile",
                "text": "Notepad document canvas",
            }],
        }]
        actions = _fallback_actions("Type hello typing test into Notepad", model)
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["operation"], "app_profile_type")
        self.assertEqual(actions[0]["target_window_title"], "Untitled - Notepad")

    def test_local_fallback_preserves_explicit_typed_value(self):
        actions = _fallback_actions("type into Email with aadit@example.com")
        self.assertEqual(actions[0]["operation"], "type_text")
        self.assertEqual(actions[0]["target"], "Email")
        self.assertEqual(actions[0]["value"], "aadit@example.com")

    def test_local_fallback_preserves_explicit_multi_action_sequences(self):
        actions = _fallback_actions("click Continue then click Finish")
        self.assertEqual(len(actions), 2)
        self.assertEqual([item["target"] for item in actions], ["Continue", "Finish"])

    def test_rejects_key_chords_outside_executor_allowlist(self):
        with self.assertRaises(ValueError):
            _normalise_actions({
                "actions": [{"operation": "press_key", "key": "CTRL+ALT+DELETE"}]
            })

    def test_accepts_empty_action_list_only_when_goal_is_complete(self):
        actions, summary, goal_complete = _normalise_actions({
            "goal_summary": "The folder is created",
            "goal_complete": True,
            "actions": [],
        })
        self.assertEqual(actions, [])
        self.assertTrue(goal_complete)

    def test_rejects_empty_action_list_when_goal_is_not_complete(self):
        with self.assertRaises(ValueError):
            _normalise_actions({"goal_complete": False, "actions": []})

    def test_local_fallback_does_not_turn_non_action_request_into_a_click(self):
        actions = _fallback_actions("Summarize what is visible on this screen")
        self.assertEqual(actions, [])

    def test_multiple_actions_from_model_are_reduced_to_one(self):
        actions, _, _ = _normalise_actions({
            "actions": [
                {"operation": "click", "target": "Continue"},
                {"operation": "click", "target": "Finish"},
            ]
        })
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["target"], "Continue")


    def test_gemini_supervisor_sends_only_decoded_screen_text(self):
        config = AppConfig(
            enable_gemini=True,
            gemini_api_key="test-key",
            gemini_model="test-text-model",
        )
        response_payload = {
            "candidates": [{
                "content": {
                    "parts": [{
                        "text": json.dumps({
                            "goal_summary": "Continue",
                            "goal_complete": False,
                            "actions": [{"operation": "click", "target": "Continue"}],
                        })
                    }]
                }
            }]
        }
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(
            response_payload
        ).encode("utf-8")
        response.__exit__.return_value = False
        with (
            patch("wave_app.task_interpreter.build_gemini_request") as build_request,
            patch("wave_app.task_interpreter.open_gemini_url", return_value=response),
        ):
            build_request.side_effect = lambda payload, key, model: payload
            result = GeminiTaskDecomposer(config).decompose(
                "Click Continue",
                self.make_screen_model(),
                frame_bgr=object(),
            )

        self.assertEqual(result["source"], "gemini_text")
        self.assertEqual(result["actions"][0]["target"], "Continue")
        self.assertEqual(build_request.call_count, 1)
        payload = build_request.call_args.args[0]
        self.assertEqual(len(payload["contents"][0]["parts"]), 1)
        self.assertNotIn("inlineData", json.dumps(payload))

    def test_gemini_rate_limit_defers_workflow_without_using_local_actions(self):
        from wave_app.gemini_http import GeminiRateLimitError

        config = AppConfig(
            enable_gemini=True,
            gemini_api_key="test-key",
            gemini_model="gemini-3.8-flash",
        )
        with patch(
            "wave_app.task_interpreter.open_gemini_url",
            side_effect=GeminiRateLimitError(
                "Gemini quota reached", retry_after_seconds=3600, attempts=3
            ),
        ):
            result = GeminiTaskDecomposer(config).decompose(
                "Click Continue", self.make_screen_model()
            )
        self.assertEqual(result["source"], "rate_limited")
        self.assertTrue(result["deferred"])
        self.assertEqual(result["retry_after_seconds"], 3600)
        self.assertEqual(result["actions"], [])

    def test_rejects_goal_complete_response_with_remaining_actions(self):
        with self.assertRaises(ValueError):
            _normalise_actions({
                "goal_complete": True,
                "actions": [{"operation": "click", "target": "Continue"}],
            })


    def test_local_fallback_parses_explicit_keyboard_commands(self):
        actions = _fallback_actions("Press Ctrl+L", self.make_screen_model())
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["operation"], "press_key")
        self.assertEqual(actions[0]["key"], "CTRL+L")

    def test_local_fallback_does_not_turn_ordinary_text_into_a_keypress(self):
        actions = _fallback_actions("Type hello into Name", self.make_screen_model())
        self.assertEqual(actions[0]["operation"], "type_text")
        self.assertEqual(actions[0]["text_value"], "hello")


    def test_explicit_typing_intent_overrides_gemini_click_on_label(self):
        config = AppConfig(enable_gemini=True, gemini_api_key="test-key", gemini_model="test-text-model")
        response_payload = {
            "candidates": [{
                "content": {"parts": [{"text": json.dumps({
                    "goal_summary": "Fill the email form",
                    "goal_complete": False,
                    "actions": [{"operation": "click", "target": "Email"}],
                })}]}
            }]
        }
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(response_payload).encode("utf-8")
        response.__exit__.return_value = False
        model = self.make_screen_model()
        model["elements"] = [{
            "id": "email_label", "role": "text", "element_type": "Text",
            "text": "Email", "bounds": {"x": 100, "y": 100, "width": 70, "height": 22},
            "actionable": False, "sources": ["uia"],
            "evidence": [{"id": "label", "source": "uia", "text": "Email"}],
        }]
        with (
            patch("wave_app.task_interpreter.build_gemini_request", side_effect=lambda payload, key, model: payload),
            patch("wave_app.task_interpreter.open_gemini_url", return_value=response),
        ):
            result = GeminiTaskDecomposer(config).decompose(
                "Type aadit@example.com in Email", model,
            )
        self.assertEqual(result["actions"][0]["operation"], "type_text")
        self.assertEqual(result["actions"][0]["target"], "Email")
        self.assertEqual(result["actions"][0]["text_value"], "aadit@example.com")
        self.assertTrue(result.get("typing_intent_enforced", False))

    def test_explicit_typing_intent_extracts_exact_value_and_label(self):
        from wave_app.task_interpreter import _explicit_typing_intent
        result = _explicit_typing_intent('Type "Aadit Test" in Email')
        self.assertEqual(result, {"value": "Aadit Test", "label": "Email"})

    def test_explicit_typing_intent_handles_enter_text_in_field(self):
        from wave_app.task_interpreter import _explicit_typing_intent
        result = _explicit_typing_intent("Enter aadit@example.com into Email")
        self.assertEqual(result, {"value": "aadit@example.com", "label": "Email"})

    def test_local_fallback_parses_type_text_in_notepad(self):
        model = self.make_screen_model()
        model["capture"]["active_window"] = "Untitled - Notepad"
        model["capture"]["application_windows"] = [{
            "title": "Untitled - Notepad",
            "process_name": "notepad.exe",
            "foreground": True,
        }]
        model["elements"] = [{
            "id": "notepad_canvas",
            "role": "input",
            "element_type": "document_canvas",
            "text": "Notepad document canvas",
            "bounds": {"x": 120, "y": 160, "width": 900, "height": 600},
            "actionable": True,
            "sources": ["app_profile"],
            "evidence": [{"id": "canvas_evidence", "source": "app_profile", "text": "Notepad document canvas"}],
        }]
        actions = _fallback_actions("Type Hello World in Notepad", model)
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["operation"], "app_profile_type")
        self.assertEqual(actions[0]["text_value"], "Hello World")
        self.assertEqual(actions[0]["target_window_title"], "Untitled - Notepad")
        self.assertEqual(actions[0]["coordinate_profile"], "app_default")


    def test_explicit_notepad_typing_routes_to_app_profile_without_editable_control(self):
        model = self.make_screen_model()
        model["capture"]["application_windows"] = [{
            "title": "Untitled - Notepad", "process_name": "notepad.exe", "foreground": False,
        }]
        model["elements"] = []
        result = GeminiTaskDecomposer(AppConfig()).decompose(
            "Type Hello World into Notepad", model,
        )
        action = result["actions"][0]
        self.assertEqual(action["operation"], "app_profile_type")
        self.assertEqual(action["target_window_title"], "Untitled - Notepad")
        self.assertEqual(action["text_value"], "Hello World")


    def test_explicit_notepad_typing_uses_coordinate_profile_without_window_inventory(self):
        model = self.make_screen_model()
        model["capture"]["application_windows"] = []
        model["elements"] = []
        result = GeminiTaskDecomposer(AppConfig()).decompose(
            "Type Hello World into Notepad", model,
        )
        action = result["actions"][0]
        self.assertEqual(action["operation"], "app_profile_type")
        self.assertEqual(action["target_window_title"], "Notepad")
        self.assertEqual(action["text_value"], "Hello World")


    def test_explicit_notepad_typing_bypasses_gemini_and_returns_coordinate_action(self):
        config = AppConfig(
            enable_gemini=True,
            gemini_api_key="test-key",
            gemini_model="test-text-model",
        )
        model = self.make_screen_model()
        model["capture"]["application_windows"] = [
            {"title": "Untitled - Notepad", "process_name": "notepad.exe", "foreground": False}
        ]
        model["elements"] = []
        with (
            patch("wave_app.task_interpreter.build_gemini_request") as build_request,
            patch("wave_app.task_interpreter.open_gemini_url") as open_gemini,
        ):
            result = GeminiTaskDecomposer(config).decompose(
                "Type Hello World into Notepad", model,
            )
        self.assertEqual(result["source"], "local_coordinate_profile")
        self.assertEqual(result["actions"][0]["operation"], "app_profile_type")
        self.assertEqual(result["actions"][0]["target_window_title"], "Untitled - Notepad")
        self.assertEqual(result["actions"][0]["text_value"], "Hello World")
        self.assertTrue(result["typing_intent_enforced"])
        build_request.assert_not_called()
        open_gemini.assert_not_called()


    def test_explicit_chrome_browser_typing_uses_address_bar_coordinate_profile(self):
        model = self.make_screen_model()
        model["capture"]["application_windows"] = [{
            "title": "Google Chrome", "process_name": "chrome.exe", "foreground": True,
        }]
        model["elements"] = []
        result = GeminiTaskDecomposer(AppConfig()).decompose(
            "Type weather in Chrome browser", model,
        )
        action = result["actions"][0]
        self.assertEqual(action["operation"], "app_profile_type")
        self.assertEqual(action["target_window_title"], "Google Chrome")
        self.assertEqual(action["text_value"], "weather")


    def test_explicit_multiline_actions_preserve_each_target_in_order(self):
        instruction = "Click on Pipeline Trace\nClick on Sign out"
        actions = explicit_multiline_actions(instruction, self.make_screen_model())
        self.assertEqual(len(actions), 2)
        self.assertEqual([item["operation"] for item in actions], ["click", "click"])
        self.assertEqual(
            [item["target_phrase"] for item in actions],
            ["Pipeline Trace", "Sign out"],
        )
        self.assertTrue(all(item["require_exact_target"] for item in actions))
        self.assertEqual(
            [item["explicit_line_number"] for item in actions],
            [1, 2],
        )

    def test_multiline_parser_rejects_lines_with_multiple_or_unsupported_actions(self):
        self.assertIsNone(explicit_multiline_actions(
            "Click Pipeline Trace and click Sign out\nClick Continue",
            self.make_screen_model(),
        ))
        self.assertIsNone(explicit_multiline_actions(
            "Look at Pipeline Trace\nClick Sign out",
            self.make_screen_model(),
        ))



if __name__ == "__main__":
    unittest.main()
