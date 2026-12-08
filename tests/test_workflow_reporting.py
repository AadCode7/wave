import unittest

from wave_app.overlay import _workflow_completion_summary


class WorkflowCompletionReportingTests(unittest.TestCase):
    def test_typing_reports_its_input_focus_click_and_keeps_value_out_of_summary(self):
        state = {
            "completed_steps": [{
                "execution_by_wave": True,
                "execution_result": {
                    "executed": True,
                    "operation": "type_text",
                    "mouse_click_count": 1,
                    "input_text_sent": True,
                    "input_character_count": 17,
                },
            }],
        }

        click_count, manual_count, summary = _workflow_completion_summary(state)
        self.assertEqual(click_count, 1)
        self.assertEqual(manual_count, 0)
        self.assertIn("1 approved mouse click", summary)
        self.assertIn("typed text into 1 verified input field", summary)

    def test_double_click_reports_two_actual_mouse_clicks(self):
        state = {
            "completed_steps": [{
                "execution_by_wave": True,
                "execution_result": {
                    "executed": True,
                    "operation": "double_click",
                    "mouse_click_count": 2,
                },
            }],
        }

        click_count, _, summary = _workflow_completion_summary(state)
        self.assertEqual(click_count, 2)
        self.assertIn("2 approved mouse click", summary)

    def test_manual_confirmation_is_not_reported_as_executed_by_wave(self):
        state = {
            "completed_steps": [{
                "execution_by_wave": False,
                "confirmed_by_user": True,
                "operation": "select_control",
            }],
        }

        click_count, manual_count, summary = _workflow_completion_summary(state)
        self.assertEqual(click_count, 0)
        self.assertEqual(manual_count, 1)
        self.assertIn("confirmed 1 step", summary)
        self.assertIn("did not send any mouse clicks", summary)


if __name__ == "__main__":
    unittest.main()
