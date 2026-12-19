import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from wave_app.agent_graph import run_agent_graph


class LangGraphOrchestrationTests(unittest.TestCase):
    def make_model(self):
        return {
            "schema": {"name": "wave.screen_model", "version": "1.1"},
            "capture": {
                "captured_at": datetime.now(timezone.utc).isoformat(),
                "active_window": "Example App",
                "screen": {"width": 1000, "height": 800},
                "application_windows": [],
            },
            "interpretation": {"screen_kind": "application", "visible_text": []},
            "elements": [{
                "id": "continue_button",
                "role": "interactive_control",
                "element_type": "button",
                "text": "Continue",
                "bounds": {"x": 100, "y": 100, "width": 120, "height": 36},
                "confidence": 1.0,
                "actionable": True,
                "relationships": [],
                "evidence": [{
                    "id": "uia_continue",
                    "source": "uia",
                    "text": "Continue",
                    "confidence": 1.0,
                }],
            }],
        }

    def action(self, target):
        return {
            "operation": "click",
            "target": target,
            "target_phrase": target,
            "value": "",
            "text_value": "",
            "key": "",
            "direction": "",
            "amount": 0,
            "verb": "click",
            "required_role": "any",
            "description": f"Click {target}",
            "expected_outcome": "The next screen appears",
        }

    def test_graph_observes_supervises_and_grounds_action(self):
        expected = {
            "source": "gemini_vision",
            "goal_summary": "Continue",
            "actions": [self.action("Continue")],
            "warning": "",
            "goal_complete": False,
        }
        with patch("wave_app.agent_graph.decompose_task", return_value=expected):
            result = run_agent_graph(
                object(), "Click Continue", self.make_model(), mode="initial"
            )

        self.assertEqual(result["actions"][0]["target"], "Continue")
        trace = result["agent_graph"]["trace"]
        self.assertEqual([item["node"] for item in trace], ["observe", "screen_analyst", "supervisor", "click_target_worker", "ground"])
        self.assertTrue(result["agent_graph"]["grounded"])
        self.assertEqual(result["agent_graph"]["scope"], "pointer_actions_text_entry_keyboard_and_scroll")
        self.assertEqual(result["agent_graph"]["worker_report"]["target_label"], "Continue")
        self.assertEqual(trace[-1]["status"], "ok")

    def test_graph_requests_replacement_after_grounding_failure(self):
        calls = []

        def fake_supervisor(*args, **kwargs):
            calls.append(kwargs.get("grounding_feedback", ""))
            action = self.action("Missing target") if len(calls) == 1 else self.action("Continue")
            return {
                "source": "gemini_vision",
                "goal_summary": "Continue",
                "actions": [action],
                "warning": "",
                "goal_complete": False,
            }

        with patch("wave_app.agent_graph.decompose_task", side_effect=fake_supervisor):
            result = run_agent_graph(
                object(), "Click Continue", self.make_model(), mode="replan"
            )

        self.assertEqual(len(calls), 2)
        self.assertIn("not grounded", calls[1])
        self.assertEqual(result["actions"][0]["target"], "Continue")
        self.assertEqual(result["agent_graph"]["grounding_attempts"], 1)
        self.assertTrue(result["agent_graph"]["grounded"])

    def test_graph_routes_explicit_double_click_through_pointer_worker(self):
        expected = {
            "source": "gemini_vision",
            "goal_summary": "Open the folder",
            "actions": [self.action("Continue")],
            "warning": "",
            "goal_complete": False,
        }
        with patch("wave_app.agent_graph.decompose_task", return_value=expected):
            result = run_agent_graph(
                object(), "Double-click Continue", self.make_model(), mode="initial"
            )
        self.assertEqual(result["actions"][0]["operation"], "double_click")
        self.assertEqual(result["agent_graph"]["worker_report"]["operation"], "double_click")
        self.assertTrue(result["agent_graph"]["grounded"])

    def test_graph_routes_explicit_right_click_through_pointer_worker(self):
        action = self.action("Continue")
        action["operation"] = "click"
        expected = {
            "source": "gemini_vision",
            "goal_summary": "Open the context menu",
            "actions": [action],
            "warning": "",
            "goal_complete": False,
        }
        with patch("wave_app.agent_graph.decompose_task", return_value=expected):
            result = run_agent_graph(
                object(), "Right-click Continue", self.make_model(), mode="initial"
            )
        self.assertEqual(result["actions"][0]["operation"], "right_click")
        self.assertEqual(result["agent_graph"]["worker_report"]["operation"], "right_click")
        self.assertTrue(result["agent_graph"]["grounded"])

    def test_graph_routes_target_free_scroll_through_pointer_worker(self):
        action = {
            "operation": "scroll",
            "target": "",
            "target_phrase": "",
            "direction": "down",
            "amount": 4,
            "description": "Scroll down",
        }
        expected = {
            "source": "gemini_vision",
            "goal_summary": "Scroll down",
            "actions": [action],
            "warning": "",
            "goal_complete": False,
        }
        with patch("wave_app.agent_graph.decompose_task", return_value=expected):
            result = run_agent_graph(
                object(), "Scroll down", self.make_model(), mode="initial"
            )
        self.assertEqual(result["actions"][0]["operation"], "scroll")
        self.assertEqual(result["actions"][0]["direction"], "down")
        self.assertEqual(result["actions"][0]["amount"], 4)
        self.assertEqual(result["agent_graph"]["worker_report"]["status"], "resolved")
        self.assertTrue(result["agent_graph"]["grounded"])

    def test_graph_routes_typing_through_text_entry_worker(self):
        model = self.make_model()
        model["elements"].append({
            "id": "name_input",
            "role": "input",
            "element_type": "Edit",
            "text": "Name",
            "bounds": {"x": 100, "y": 180, "width": 220, "height": 32},
            "actionable": True,
            "sources": ["uia"],
            "evidence": [{"id": "uia_name", "source": "uia", "text": "Name"}],
            "relationships": [],
        })
        expected = {
            "source": "local_fallback",
            "goal_summary": "Type hello into Name",
            "actions": [{
                "operation": "type_text",
                "target": "Name",
                "target_phrase": "Name",
                "value": "hello",
                "text_value": "hello",
            }],
            "warning": "",
            "goal_complete": False,
        }
        with patch("wave_app.agent_graph.decompose_task", return_value=expected):
            result = run_agent_graph(object(), "Type hello into Name", model, mode="initial")
        self.assertEqual(result["actions"][0]["operation"], "type_text")
        self.assertEqual(result["actions"][0]["text_value"], "hello")
        self.assertTrue(result["agent_graph"]["grounded"])
        self.assertEqual(result["agent_graph"]["worker_report"]["target_label"], "Name")
        self.assertEqual(
            [item["node"] for item in result["agent_graph"]["trace"]],
            ["observe", "screen_analyst", "supervisor", "text_entry_worker", "ground"],
        )


    def test_graph_routes_explicit_keypress_through_keyboard_worker(self):
        expected = {
            "source": "local_fallback",
            "goal_summary": "Press Enter",
            "actions": [{
                "operation": "press_key",
                "target": "",
                "target_phrase": "",
                "key": "ENTER",
                "value": "",
                "text_value": "",
                "direction": "",
                "amount": 0,
                "description": "Press Enter",
            }],
            "warning": "",
            "goal_complete": False,
        }
        with patch("wave_app.agent_graph.decompose_task", return_value=expected):
            result = run_agent_graph(object(), "Press Enter", self.make_model(), mode="initial")
        self.assertEqual(result["actions"][0]["operation"], "press_key")
        self.assertEqual(result["actions"][0]["key"], "ENTER")
        self.assertEqual(result["agent_graph"]["worker_report"]["key"], "ENTER")
        self.assertTrue(result["agent_graph"]["grounded"])
        self.assertIn(
            "keyboard_worker",
            [item["node"] for item in result["agent_graph"]["trace"]],
        )


    def test_graph_fails_closed_without_a_valid_screen_capture(self):
        result = run_agent_graph(
            object(), "Click Continue", {"elements": []}, mode="initial"
        )
        self.assertEqual(result["actions"], [])
        self.assertFalse(result["goal_complete"])
        self.assertIn("Screen Model v1.1", result["warning"])
        self.assertEqual(result["agent_graph"]["trace"][0]["node"], "observe")

    def test_graph_accepts_screen_model_without_capture_timestamp(self):
        model = self.make_model()
        model["capture"].pop("captured_at")
        expected = {
            "source": "gemini_vision",
            "goal_summary": "Continue",
            "actions": [self.action("Continue")],
            "warning": "",
            "goal_complete": False,
        }
        with patch("wave_app.agent_graph.decompose_task", return_value=expected):
            result = run_agent_graph(object(), "Click Continue", model, mode="initial")
        self.assertEqual(result["actions"][0]["target"], "Continue")
        self.assertTrue(result["agent_graph"]["grounded"])

    def test_graph_does_not_claim_completion_when_supervisor_is_deferred(self):
        expected = {
            "source": "rate_limited",
            "goal_summary": "Continue",
            "actions": [],
            "warning": "Rate limited",
            "goal_complete": False,
            "deferred": True,
            "retry_after_seconds": 15,
        }
        with patch("wave_app.agent_graph.decompose_task", return_value=expected):
            result = run_agent_graph(
                object(), "Click Continue", self.make_model(), mode="replan"
            )
        self.assertTrue(result["deferred"])
        self.assertFalse(result["goal_complete"])
        self.assertEqual(result["actions"], [])


    def test_app_profile_type_bypasses_pointer_and_text_entry_workers(self):
        model = self.make_model()
        model["capture"]["application_windows"] = [
            {"title": "Untitled - Notepad", "foreground": False}
        ]
        action = {
            "operation": "app_profile_type",
            "target": "Untitled - Notepad",
            "target_phrase": "Untitled - Notepad",
            "target_window_title": "Untitled - Notepad",
            "coordinate_profile": "app_default",
            "value": "hello",
            "text_value": "hello",
            "verb": "type",
            "required_role": "application_window",
            "description": "Click the app coordinate and type",
            "expected_outcome": "Text appears in Notepad",
        }
        with patch("wave_app.agent_graph.decompose_task", return_value={
            "source": "local_fallback",
            "goal_summary": "Type hello in Notepad",
            "actions": [action],
            "warning": "",
            "goal_complete": False,
        }):
            result = run_agent_graph(
                object(), "Type hello in Notepad", model, mode="initial"
            )
        trace = result["agent_graph"]["trace"]
        nodes = [item["node"] for item in trace]
        self.assertNotIn("click_target_worker", nodes)
        self.assertNotIn("text_entry_worker", nodes)
        self.assertEqual(nodes, ["observe", "screen_analyst", "supervisor", "ground"])
        self.assertEqual(result["actions"][0]["operation"], "app_profile_type")
        self.assertTrue(result["agent_graph"]["grounded"])
        self.assertEqual(trace[-1]["status"], "not_required")


    def test_graph_bypasses_pointer_and_text_workers_for_app_profile_typing(self):
        expected = {
            "source": "local_coordinate_profile",
            "goal_summary": "Type hello into Notepad",
            "actions": [{
                "operation": "app_profile_type",
                "target": "Untitled - Notepad",
                "target_phrase": "Untitled - Notepad",
                "target_window_title": "Untitled - Notepad",
                "coordinate_profile": "app_default",
                "value": "hello",
                "text_value": "hello",
                "verb": "type",
                "required_role": "application_window",
                "description": "Click Notepad profile coordinate and type",
            }],
            "warning": "",
            "goal_complete": False,
        }
        with patch("wave_app.agent_graph.decompose_task", return_value=expected):
            result = run_agent_graph(
                object(), "Type hello into Notepad", self.make_model(), mode="initial"
            )
        self.assertEqual(result["actions"][0]["operation"], "app_profile_type")
        self.assertTrue(result["agent_graph"]["grounded"])
        self.assertEqual(
            [item["node"] for item in result["agent_graph"]["trace"]],
            ["observe", "screen_analyst", "supervisor", "ground"],
        )
        self.assertNotIn("click_target_worker", [
            item["node"] for item in result["agent_graph"]["trace"]
        ])
        self.assertNotIn("text_entry_worker", [
            item["node"] for item in result["agent_graph"]["trace"]
        ])


if __name__ == "__main__":
    unittest.main()
