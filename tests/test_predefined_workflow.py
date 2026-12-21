import unittest

from wave_app.predefined_tasks import resolve_predefined_task
from wave_app.workflow_manager import ScreenTransitionManager


class PredefinedWorkflowPlanningTests(unittest.TestCase):
    def test_registered_task_becomes_single_target_free_workflow_step(self):
        resolved = resolve_predefined_task("open youtube")
        self.assertIsNotNone(resolved)
        manager = ScreenTransitionManager()
        model = {
            "schema": {"name": "wave.screen_model", "version": "1.1"},
            "capture": {
                "captured_at": "2026-12-21T00:00:00+00:00",
                "active_window": "Desktop",
                "screen": {"width": 1920, "height": 1080},
            },
            "interpretation": {"screen_kind": "desktop"},
            "elements": [],
        }
        state = manager.start(
            "open youtube",
            model,
            actions=[resolved["action"]],
            goal_summary=resolved["name"],
            plan_source="predefined_task",
            replan_after_each_step=False,
        )
        self.assertEqual(state["status"], "awaiting_user_action")
        step = state["current_plan"]["steps"][0]
        self.assertEqual(step["operation"], "run_predefined")
        self.assertEqual(step["predefined_task_id"], "open_youtube")
        self.assertTrue(step["auto_approve"])
        self.assertEqual(step["target_element_id"], "")


if __name__ == "__main__":
    unittest.main()
