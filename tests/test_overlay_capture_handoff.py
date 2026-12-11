import unittest
from datetime import datetime, timedelta, timezone

from wave_app.overlay import _capture_is_newer_than, _workflow_completion_summary
from wave_app.screen_graph import ScreenSnapshot


class CaptureHandoffTests(unittest.TestCase):
    def test_older_capture_is_accepted_when_timestamp_ordering_is_disabled(self):
        threshold = datetime.now(timezone.utc)
        snapshot = ScreenSnapshot.create(1000, 800)
        snapshot.captured_at = (threshold - timedelta(milliseconds=1)).isoformat()
        self.assertTrue(_capture_is_newer_than(snapshot, threshold))

    def test_capture_started_after_instruction_dialog_closed_is_accepted(self):
        threshold = datetime.now(timezone.utc)
        snapshot = ScreenSnapshot.create(1000, 800)
        snapshot.captured_at = (threshold + timedelta(milliseconds=1)).isoformat()
        self.assertTrue(_capture_is_newer_than(snapshot, threshold))

    def test_completion_summary_reports_approved_clicks_sent_by_wave(self):
        click_count, manual_count, summary = _workflow_completion_summary({
            "completed_steps": [{
                "execution_by_wave": True,
                "execution_result": {"executed": True, "mouse_click_count": 1},
            }]
        })
        self.assertEqual(click_count, 1)
        self.assertEqual(manual_count, 0)
        self.assertIn("WAVE sent 1 approved mouse click", summary)

    def test_completion_summary_distinguishes_manual_steps(self):
        click_count, manual_count, summary = _workflow_completion_summary({
            "completed_steps": [{
                "execution_by_wave": False,
                "execution_result": None,
            }]
        })
        self.assertEqual(click_count, 0)
        self.assertEqual(manual_count, 1)
        self.assertIn("WAVE did not send any mouse clicks", summary)
        self.assertIn("completed manually", summary)

    def test_capture_with_invalid_timestamp_is_accepted_when_timestamp_ordering_is_disabled(self):
        snapshot = ScreenSnapshot.create(1000, 800)
        snapshot.captured_at = "not-a-timestamp"
        self.assertTrue(_capture_is_newer_than(snapshot, datetime.now(timezone.utc)))


if __name__ == "__main__":
    unittest.main()
