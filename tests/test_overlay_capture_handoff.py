import unittest
from datetime import datetime, timedelta, timezone

from wave_app.overlay import _capture_is_newer_than
from wave_app.screen_graph import ScreenSnapshot


class CaptureHandoffTests(unittest.TestCase):
    def test_capture_started_before_instruction_dialog_closed_is_rejected(self):
        threshold = datetime.now(timezone.utc)
        snapshot = ScreenSnapshot.create(1000, 800)
        snapshot.captured_at = (threshold - timedelta(milliseconds=1)).isoformat()
        self.assertFalse(_capture_is_newer_than(snapshot, threshold))

    def test_capture_started_after_instruction_dialog_closed_is_accepted(self):
        threshold = datetime.now(timezone.utc)
        snapshot = ScreenSnapshot.create(1000, 800)
        snapshot.captured_at = (threshold + timedelta(milliseconds=1)).isoformat()
        self.assertTrue(_capture_is_newer_than(snapshot, threshold))

    def test_capture_with_invalid_timestamp_is_rejected(self):
        snapshot = ScreenSnapshot.create(1000, 800)
        snapshot.captured_at = "not-a-timestamp"
        self.assertFalse(_capture_is_newer_than(snapshot, datetime.now(timezone.utc)))


if __name__ == "__main__":
    unittest.main()
