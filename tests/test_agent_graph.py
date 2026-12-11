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
        self.assertEqual(
            [item["node"] for item in trace],
            ["observe", "screen_analyst", "supervisor", "guard", "navigator", "ground"],
        )
        self.assertEqual(result["worker_role"], "navigator")
        self.assertEqual(result["worker_report"]["status"], "prepared")
        self.assertTrue(result["agent_graph"]["grounded"])
        self.assertEqual(trace[-1]["status"], "ok")


    def test_text_entry_worker_replaces_caption_target_with_blank_editor(self):
        model = self.make_model()
        model["elements"] = [
            {
                "id": "blank_editor", "role": "input", "element_type": "edit", "text": "",
                "bounds": {"x": 100, "y": 150, "width": 700, "height": 500},
                "confidence": 1.0, "actionable": True, "relationships": [],
                "evidence": [{"id": "editor_evidence", "source": "uia", "text": ""}],
                "sources": ["uia"],
            },
            {
                "id": "caption", "role": "text", "element_type": "text", "text": "Untitled",
                "bounds": {"x": 300, "y": 10, "width": 100, "height": 20},
                "confidence": 1.0, "actionable": False, "relationships": [],
                "evidence": [{"id": "caption_evidence", "source": "ocr", "text": "Untitled"}],
                "sources": ["ocr"],
            },
        ]
        expected_action = {
            "operation": "type_text", "target": "Untitled", "target_phrase": "Untitled",
            "value": "hello typing test", "text_value": "hello typing test",
        }
        with patch("wave_app.agent_graph.decompose_task", return_value={
            "source": "gemini_vision", "goal_summary": "Type into Notepad",
            "actions": [expected_action], "warning": "", "goal_complete": False,
        }):
            result = run_agent_graph(object(), "Type hello typing test into Notepad", model)
        self.assertEqual(result["actions"][0]["target_phrase"], "Editable text area")
        self.assertEqual(result["actions"][0]["value"], "hello typing test")
        self.assertEqual(result["worker_role"], "text_entry")
        self.assertTrue(result["agent_graph"]["grounded"])


    def test_reader_worker_returns_a_read_only_report(self):
        expected = {
            "source": "gemini_vision", "goal_summary": "Read the answer",
            "worker_role": "reader", "actions": [], "warning": "", "goal_complete": False,
        }
        with patch("wave_app.agent_graph.decompose_task", return_value=expected), \\
             patch("wave_app.agent_graph.read_screen_with_gemini", return_value="The visible answer is 42."):
            result = run_agent_graph(object(), "Read the answer", self.make_model())
        self.assertEqual(result["reader_report"], "The visible answer is 42.")
        self.assertTrue(result["goal_complete"])
        self.assertEqual(result["worker_role"], "reader")
        self.assertFalse(result["actions"])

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

    def test_graph_fails_closed_without_a_valid_screen_capture(self):
        result = run_agent_graph(
            object(), "Click Continue", {"elements": []}, mode="initial"
        )
        self.assertEqual(result["actions"], [])
        self.assertFalse(result["goal_complete"])
        self.assertIn("capture timestamp", result["warning"])
        self.assertEqual(result["agent_graph"]["trace"][0]["node"], "observe")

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


if __name__ == "__main__":
    unittest.main()
