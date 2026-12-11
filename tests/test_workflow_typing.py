import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from wave_app.action_executor import execute_approved_step
from wave_app.task_interpreter import _normalise_actions
from wave_app.workflow_manager import ScreenTransitionManager


class FakeMouse:
    def __init__(self):
        self.position = None
        self.clicks = []

    def click(self, button, count):
        self.clicks.append((button, count))


class FakeKeyboard:
    def __init__(self):
        self.typed = []
        self.pressed = []
        self.released = []

    def press(self, key):
        self.pressed.append(key)

    def release(self, key):
        self.released.append(key)

    def type(self, value):
        self.typed.append(value)


class WorkflowTypingIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.screen = {
            "schema": {"name": "wave.screen_model", "version": "1.1"},
            "capture": {
                "captured_at": self.now.isoformat(),
                "active_window": "Example App",
                "screen": {"width": 1200, "height": 800},
            },
            "interpretation": {"screen_kind": "form"},
            "elements": [{
                "id": "email_input",
                "role": "input",
                "element_type": "Edit",
                "text": "Email",
                "bounds": {"x": 100, "y": 150, "width": 320, "height": 36},
                "actionable": True,
                "clickable": False,
                "sources": ["uia"],
                "evidence": [{
                    "id": "email_uia",
                    "source": "uia",
                    "text": "Email",
                    "confidence": 1.0,
                }],
                "relationships": [],
            }],
        }

    def test_typing_never_grounds_to_a_button_with_the_same_label(self):
        button_screen = {
            **self.screen,
            "elements": [{
                "id": "email_button",
                "role": "interactive_control",
                "element_type": "Button",
                "text": "Email",
                "bounds": {"x": 100, "y": 150, "width": 120, "height": 36},
                "actionable": True,
                "clickable": True,
                "sources": ["uia"],
                "evidence": [{
                    "id": "email_button_uia",
                    "source": "uia",
                    "text": "Email",
                    "confidence": 1.0,
                }],
                "relationships": [],
            }],
        }
        actions, _, _ = _normalise_actions({
            "actions": [{
                "operation": "type_text",
                "target": "Email",
                "value": "not a click",
            }],
        }, button_screen)

        manager = ScreenTransitionManager()
        state = manager.start("Enter the email address", button_screen, actions=actions)
        self.assertEqual(state["status"], "awaiting_fresh_scan")
        self.assertFalse(state["current_plan"]["steps"])

    @patch("wave_app.action_executor.platform.system", return_value="Windows")
    def test_supervisor_text_value_is_grounded_approved_typed_and_recorded(self, _platform):
        typed_value = "aadit@example.com"
        actions, summary, goal_complete = _normalise_actions({
            "goal_summary": "Enter the email address",
            "actions": [{
                "operation": "type_text",
                "target": "Email",
                "value": typed_value,
                "description": "Enter the requested email address",
                "expected_outcome": "The email value appears in the Email field",
            }],
        }, self.screen)
        self.assertFalse(goal_complete)
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["text_value"], typed_value)

        manager = ScreenTransitionManager()
        state = manager.start(
            "Enter the email address",
            self.screen,
            actions=actions,
            goal_summary=summary,
            plan_source="groq_vision",
        )
        self.assertEqual(state["status"], "awaiting_user_action")
        step = state["current_plan"]["steps"][0]
        self.assertEqual(step["operation"], "type_text")
        self.assertEqual(step["target_element_id"], "email_input")
        self.assertEqual(step["target_label"], "Email")
        self.assertEqual(step["text_value"], typed_value)
        self.assertTrue(step["clear_before_type"])
        self.assertTrue(step["requires_user_approval"])

        mouse, keyboard = FakeMouse(), FakeKeyboard()
        result = execute_approved_step(
            step,
            self.screen,
            approved=True,
            now=self.now,
            foreground_title="Example App",
            mouse_controller=mouse,
            keyboard_controller=keyboard,
        )
        self.assertEqual(mouse.position, (260, 168))
        self.assertEqual(len(mouse.clicks), 1)
        self.assertEqual(mouse.clicks[0][1], 1)
        self.assertEqual(keyboard.typed, [typed_value])
        self.assertEqual(result["mouse_click_count"], 1)
        self.assertTrue(result["input_text_sent"])
        self.assertTrue(result["input_cleared"])
        self.assertEqual(len(keyboard.pressed), 3)
        self.assertEqual(len(keyboard.released), 3)
        self.assertEqual(result["input_character_count"], len(typed_value))
        self.assertNotIn("text_value", result)

        completed = manager.record_step_executed(result)
        self.assertEqual(completed["completed_action_count"], 1)
        recorded = completed["completed_steps"][0]
        self.assertTrue(recorded["execution_by_wave"])
        self.assertTrue(recorded["execution_result"]["input_text_sent"])
        self.assertEqual(recorded["execution_result"]["input_character_count"], len(typed_value))
        self.assertNotIn(typed_value, str(recorded))


if __name__ == "__main__":
    unittest.main()
