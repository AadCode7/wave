import unittest

from wave_app.task_interpreter import _normalise_actions, _fallback_actions


class TaskInterpreterTests(unittest.TestCase):
    def test_normalises_grounded_semantic_action_sequence(self):
        actions, summary, goal_complete = _normalise_actions({
            "goal_summary": "Create a folder in Documents",
            "actions": [
                {
                    "operation": "double_click", "target": "Documents",
                    "description": "Open Documents",
                },
                {
                    "operation": "press_key", "key": "CTRL+SHIFT+N",
                    "description": "Start creating a new folder",
                },
                {
                    "operation": "type_text", "target": "Folder name",
                    "value": "DSP",
                    "description": "Enter the requested folder name",
                },
                {
                    "operation": "press_key", "key": "ENTER",
                    "description": "Confirm the folder name",
                },
            ],
        })
        self.assertEqual(summary, "Create a folder in Documents")
        self.assertFalse(goal_complete)
        self.assertEqual([item["operation"] for item in actions], [
            "double_click", "press_key", "type_text", "press_key"
        ])
        self.assertEqual(actions[2]["target_phrase"], "Folder name")
        self.assertEqual(actions[2]["text_value"], "DSP")
        self.assertEqual(actions[1]["key"], "CTRL+SHIFT+N")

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

    def test_local_fallback_preserves_explicit_typed_value(self):
        actions = _fallback_actions("type into Email with aadit@example.com")
        self.assertEqual(actions[0]["operation"], "type_text")
        self.assertEqual(actions[0]["target"], "Email")
        self.assertEqual(actions[0]["value"], "aadit@example.com")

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

    def test_rejects_goal_complete_response_with_remaining_actions(self):
        with self.assertRaises(ValueError):
            _normalise_actions({
                "goal_complete": True,
                "actions": [{"operation": "click", "target": "Continue"}],
            })


if __name__ == "__main__":
    unittest.main()
