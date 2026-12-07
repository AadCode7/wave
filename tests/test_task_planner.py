import unittest
from datetime import datetime, timedelta, timezone

from wave_app.task_planner import build_task_plan


class TaskPlannerTests(unittest.TestCase):
    def make_model(self, captured_at=None):
        captured_at = captured_at or datetime.now(timezone.utc).isoformat()
        return {
            "schema": {"name": "wave.screen_model", "version": "1.1"},
            "capture": {"captured_at": captured_at, "active_window": "Example App", "screen": {"width": 1000, "height": 800}},
            "interpretation": {"screen_kind": "form"},
            "elements": [
                {
                    "id": "screen_0000", "role": "input", "text": "Email",
                    "bounds": {"x": 100, "y": 120, "width": 300, "height": 32},
                    "confidence": 1.0, "actionable": True, "relationships": [],
                    "evidence": [{"id": "uia_000", "source": "uia", "text": "Email", "confidence": 1.0}],
                },
                {
                    "id": "screen_0001", "role": "interactive_control", "text": "Continue",
                    "bounds": {"x": 100, "y": 180, "width": 120, "height": 36},
                    "confidence": 1.0, "actionable": True, "relationships": [],
                    "evidence": [{"id": "uia_001", "source": "uia", "text": "Continue", "confidence": 1.0}],
                },
                {
                    "id": "screen_0002", "role": "interactive_control", "text": "Cancel",
                    "bounds": {"x": 250, "y": 180, "width": 120, "height": 36},
                    "confidence": 1.0, "actionable": True, "relationships": [],
                    "evidence": [{"id": "uia_002", "source": "uia", "text": "Cancel", "confidence": 1.0}],
                },
            ],
        }

    def test_exact_control_target_is_grounded_and_requires_approval(self):
        model = self.make_model()
        plan = build_task_plan("click Continue", model)
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["steps"][0]["target_element_id"], "screen_0001")
        self.assertEqual(plan["steps"][0]["target_bounds"], model["elements"][1]["bounds"])
        self.assertTrue(plan["approval"]["required"])
        self.assertFalse(plan["approval"]["granted"])
        self.assertFalse(plan["approval"]["execution_performed"])

    def test_input_task_only_targets_input_role(self):
        plan = build_task_plan("type into Email", self.make_model())
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["steps"][0]["operation"], "focus_input")
        self.assertEqual(plan["steps"][0]["target_element_id"], "screen_0000")

    def test_ambiguous_targets_require_clarification(self):
        model = self.make_model()
        model["elements"].append({
            "id": "screen_0003", "role": "interactive_control", "text": "Continue",
            "bounds": {"x": 400, "y": 180, "width": 120, "height": 36},
            "confidence": 1.0, "actionable": True, "relationships": [], "evidence": [],
        })
        plan = build_task_plan("click Continue", model)
        self.assertEqual(plan["status"], "needs_clarification")
        self.assertFalse(plan["steps"])

    def test_missing_target_is_blocked_without_fabricated_coordinates(self):
        plan = build_task_plan("click Submit", self.make_model())
        self.assertEqual(plan["status"], "blocked")
        self.assertFalse(plan["steps"])
        self.assertIn("No matching actionable element", plan["blockers"][0])

    def test_stale_model_is_rejected(self):
        old = (datetime.now(timezone.utc) - timedelta(seconds=90)).isoformat()
        plan = build_task_plan("click Continue", self.make_model(old))
        self.assertEqual(plan["status"], "blocked")
        self.assertIn("stale", plan["blockers"][0])

    def test_unknown_schema_version_is_rejected(self):
        model = self.make_model()
        model["schema"]["version"] = "2.0"
        plan = build_task_plan("click Continue", model)
        self.assertEqual(plan["status"], "blocked")
        self.assertFalse(plan["steps"])

    def test_inferred_label_requires_clarification(self):
        model = self.make_model()
        model["elements"][0]["text"] = ""
        model["elements"].append({
            "id": "screen_0003", "role": "text", "text": "Email",
            "bounds": {"x": 100, "y": 90, "width": 60, "height": 18},
            "confidence": 0.9, "actionable": False, "relationships": [], "evidence": [],
        })
        model["elements"][0]["relationships"] = [{"target_id": "screen_0003", "status": "inferred"}]
        plan = build_task_plan("type into Email", model)
        self.assertEqual(plan["status"], "needs_clarification")
        self.assertFalse(plan["steps"])
        self.assertTrue(any("inferred" in item for item in plan["blockers"]))

    def test_empty_instruction_is_blocked(self):
        plan = build_task_plan("", self.make_model())
        self.assertEqual(plan["status"], "blocked")
        self.assertIn("instruction is required", plan["blockers"][0])


if __name__ == "__main__":
    unittest.main()
