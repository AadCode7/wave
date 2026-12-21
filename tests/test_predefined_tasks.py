import unittest
from unittest.mock import Mock

from wave_app.predefined_tasks import PREDEFINED_TASKS, execute_predefined_task, resolve_predefined_task


class PredefinedTaskTests(unittest.TestCase):
    def test_open_youtube_resolves_to_code_defined_auto_run_action(self):
        resolved = resolve_predefined_task("Open YouTube")
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved["task_id"], "open_youtube")
        self.assertEqual(resolved["action"]["operation"], "run_predefined")
        self.assertTrue(resolved["action"]["auto_approve"])

    def test_unknown_instruction_does_not_match_a_predefined_task(self):
        self.assertIsNone(resolve_predefined_task("open a random website"))

    def test_routine_opens_configured_url_directly_without_run_dialog_or_keyboard(self):
        opener = Mock(return_value=True)
        result = execute_predefined_task("open_youtube", url_opener=opener)
        opener.assert_called_once_with("https://www.youtube.com", new=2)
        self.assertEqual(result, {"steps_sent": 1, "text_sent": False})
        task = PREDEFINED_TASKS["open_youtube"]
        self.assertEqual(task["url"], "https://www.youtube.com")
        self.assertEqual(task["steps"], ({"kind": "open_url"},))

    def test_invalid_url_is_rejected_before_opening(self):
        task = PREDEFINED_TASKS["open_youtube"]
        original = task["url"]
        task["url"] = "javascript:alert(1)"
        opener = Mock(return_value=True)
        try:
            with self.assertRaises(ValueError):
                execute_predefined_task("open_youtube", url_opener=opener)
            opener.assert_not_called()
        finally:
            task["url"] = original


if __name__ == "__main__":
    unittest.main()
