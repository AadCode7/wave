import unittest
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from wave_app.perception import _get_active_window


class CaptureTimestampTests(unittest.TestCase):
    def test_capture_timestamp_is_taken_before_screen_capture_finishes(self):
        import numpy as np

        from wave_app.perception import PerceptionEngine

        engine = PerceptionEngine(SimpleNamespace(enable_windows_ui=False, enable_ocr=False))
        capture_started = {}

        def slow_capture():
            capture_started["at"] = datetime.now(timezone.utc)
            time.sleep(0.02)
            return np.zeros((20, 30, 3), dtype=np.uint8), 30, 20

        engine.capture = slow_capture
        with patch.object(engine, "_change_percent", return_value=0.0), \
             patch.object(engine, "_windows_ui"), \
             patch.object(engine, "_ocr"):
            snapshot, _ = engine.scan_once()

        captured_at = datetime.fromisoformat(snapshot.captured_at)
        self.assertLessEqual(captured_at, capture_started["at"])


class ForegroundWindowTests(unittest.TestCase):
    def test_wraps_windows_foreground_handle(self):
        expected = object()
        desktop = Mock()
        desktop.window.return_value = expected
        user32 = Mock()
        user32.GetForegroundWindow.return_value = 12345

        result = _get_active_window(desktop, user32=user32)

        self.assertIs(result, expected)
        desktop.window.assert_called_once_with(handle=12345)

    def test_returns_none_when_no_foreground_window_exists(self):
        desktop = Mock()
        user32 = Mock()
        user32.GetForegroundWindow.return_value = 0

        result = _get_active_window(desktop, user32=user32)

        self.assertIsNone(result)
        desktop.window.assert_not_called()

    def test_returns_none_when_pywinauto_cannot_wrap_handle(self):
        desktop = Mock()
        desktop.window.side_effect = RuntimeError("window unavailable")
        user32 = Mock()
        user32.GetForegroundWindow.return_value = 12345

        result = _get_active_window(desktop, user32=user32)

        self.assertIsNone(result)


class VisibleWindowAutomationTests(unittest.TestCase):
    def test_reads_controls_from_all_visible_windows_not_only_foreground(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        from wave_app.perception import PerceptionEngine
        from wave_app.screen_graph import ScreenSnapshot

        def make_control(label, x):
            control = Mock()
            control.window_text.return_value = label
            control.rectangle.return_value = SimpleNamespace(
                left=x, top=120, right=x + 120, bottom=156
            )
            control.element_info.control_type = "Button"
            return control

        foreground = Mock()
        foreground.window_text.return_value = "Active Browser"
        foreground.rectangle.return_value = SimpleNamespace(
            left=0, top=0, right=1000, bottom=800
        )
        foreground.descendants.return_value = [make_control("Sign In", 100)]

        background = Mock()
        background.window_text.return_value = "Visible File Explorer"
        background.rectangle.return_value = SimpleNamespace(
            left=50, top=40, right=900, bottom=760
        )
        background.descendants.return_value = [make_control("DSP", 300)]

        desktop = Mock()
        desktop.windows.return_value = [foreground, background]
        fake_pywinauto = SimpleNamespace(Desktop=Mock(return_value=desktop))
        engine = PerceptionEngine(SimpleNamespace(enable_windows_ui=True))
        snapshot = ScreenSnapshot.create(1000, 800)

        window_metadata = [
            {"title": "Active Browser", "foreground": True, "minimized": False},
            {"title": "Visible File Explorer", "foreground": False, "minimized": False},
        ]
        with patch("wave_app.perception.platform.system", return_value="Windows"), \
             patch("wave_app.perception._get_active_window", return_value=foreground), \
             patch("wave_app.perception._enumerate_application_windows", return_value=window_metadata), \
             patch.dict("sys.modules", {"pywinauto": fake_pywinauto}):
            engine._windows_ui(snapshot)

        self.assertEqual(snapshot.active_window, "Active Browser")
        self.assertEqual({item.text for item in snapshot.elements}, {"Sign In", "DSP"})
        self.assertEqual(
            {item.window_title for item in snapshot.elements},
            {"Active Browser", "Visible File Explorer"},
        )
        desktop.windows.assert_called_once_with(visible_only=True)

    def test_ignores_minimized_windows_and_controls_outside_the_desktop(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        from wave_app.perception import PerceptionEngine
        from wave_app.screen_graph import ScreenSnapshot

        control = Mock()
        control.window_text.return_value = "Offscreen"
        control.rectangle.return_value = SimpleNamespace(
            left=1200, top=120, right=1400, bottom=156
        )
        control.element_info.control_type = "Button"
        window = Mock()
        window.window_text.return_value = "Minimized app"
        window.rectangle.return_value = SimpleNamespace(
            left=0, top=0, right=1000, bottom=800
        )
        window.descendants.return_value = [control]
        desktop = Mock()
        desktop.windows.return_value = [window]
        fake_pywinauto = SimpleNamespace(Desktop=Mock(return_value=desktop))
        engine = PerceptionEngine(SimpleNamespace(enable_windows_ui=True))
        snapshot = ScreenSnapshot.create(1000, 800)

        with patch("wave_app.perception.platform.system", return_value="Windows"), \
             patch("wave_app.perception._get_active_window", return_value=None), \
             patch("wave_app.perception._enumerate_application_windows", return_value=[
                 {"title": "Minimized app", "minimized": True, "foreground": False}
             ]), \
             patch.dict("sys.modules", {"pywinauto": fake_pywinauto}):
            engine._windows_ui(snapshot)

        self.assertEqual(snapshot.elements, [])

class EmptyEditableSurfaceTests(unittest.TestCase):
    def test_blank_edit_control_is_retained_for_empty_documents(self):
        from wave_app.perception import PerceptionEngine
        from wave_app.screen_graph import ScreenSnapshot

        rect = SimpleNamespace(left=200, top=150, right=900, bottom=700)
        control = Mock()
        control.window_text.return_value = ""
        control.rectangle.return_value = rect
        control.element_info.control_type = "Edit"
        foreground = Mock()
        foreground.window_text.return_value = "Untitled - Notepad"
        foreground.rectangle.return_value = SimpleNamespace(left=100, top=80, right=1000, bottom=700)
        foreground.descendants.return_value = [control]
        desktop = Mock()
        desktop.windows.return_value = [foreground]
        fake_pywinauto = SimpleNamespace(Desktop=Mock(return_value=desktop))
        engine = PerceptionEngine(SimpleNamespace(enable_windows_ui=True))
        snapshot = ScreenSnapshot.create(1920, 1080)
        with (
            patch("wave_app.perception.platform.system", return_value="Windows"),
            patch("wave_app.perception._get_active_window", return_value=foreground),
            patch("wave_app.perception._enumerate_application_windows", return_value=[{"title": "Untitled - Notepad"}]),
            patch.dict("sys.modules", {"pywinauto": fake_pywinauto}),
        ):
            engine._windows_ui(snapshot)
        self.assertEqual(len(snapshot.elements), 1)
        self.assertEqual(snapshot.elements[0].element_type, "edit")
        self.assertEqual(snapshot.elements[0].text, "")
        self.assertEqual(snapshot.application_windows[0]["title"], "Untitled - Notepad")


class MultiPassOCRTests(unittest.TestCase):
    def test_enhanced_ocr_pass_is_scaled_back_and_duplicate_lines_are_merged(self):
        import numpy as np

        from wave_app.perception import PerceptionEngine
        from wave_app.screen_graph import ScreenSnapshot

        def ocr_data(left, top, width, height, confidence):
            return {
                "text": ["DSP"],
                "conf": [str(confidence)],
                "left": [left],
                "top": [top],
                "width": [width],
                "height": [height],
                "block_num": [1],
                "par_num": [1],
                "line_num": [1],
            }

        empty_ocr_data = {
            "text": [], "conf": [], "left": [], "top": [],
            "width": [], "height": [], "block_num": [], "par_num": [], "line_num": [],
        }
        fake_tesseract = SimpleNamespace(
            Output=SimpleNamespace(DICT="dict"),
            image_to_data=Mock(side_effect=[
                ocr_data(100, 50, 40, 16, 70),
                empty_ocr_data, empty_ocr_data, empty_ocr_data,
                ocr_data(150, 75, 60, 24, 88),
                empty_ocr_data, empty_ocr_data, empty_ocr_data,
            ]),
            pytesseract=SimpleNamespace(tesseract_cmd=""),
        )
        config = SimpleNamespace(
            enable_ocr=True, tesseract_cmd="", ocr_language="eng", max_ocr_items=160
        )
        engine = PerceptionEngine(config)
        snapshot = ScreenSnapshot.create(800, 600)

        with patch.dict("sys.modules", {"pytesseract": fake_tesseract}):
            engine._ocr(np.zeros((600, 800, 3), dtype=np.uint8), snapshot)

        self.assertEqual(len(snapshot.elements), 1)
        self.assertEqual(snapshot.elements[0].text, "DSP")
        self.assertEqual(snapshot.elements[0].bounds, (100, 50, 40, 16))
        self.assertAlmostEqual(snapshot.elements[0].confidence, 0.88, places=2)
        self.assertEqual(fake_tesseract.image_to_data.call_count, 8)


class OCROnlyDesktopScanTests(unittest.TestCase):
    def test_scan_once_does_not_enumerate_or_activate_windows(self):
        import numpy as np
        from unittest.mock import Mock, patch

        from wave_app.perception import PerceptionEngine

        engine = PerceptionEngine(SimpleNamespace())
        engine.capture = Mock(return_value=(np.zeros((800, 1200, 3), dtype=np.uint8), 1200, 800))
        engine._change_percent = Mock(return_value=0.0)
        engine._windows_ui = Mock(side_effect=AssertionError("UIA must not run in OCR-only mode"))
        engine._ocr = Mock()

        with patch.object(engine, "_windows_ui") as windows_ui:
            snapshot, frame = engine.scan_once()

        windows_ui.assert_not_called()
        engine._ocr.assert_called_once()
        self.assertEqual(snapshot.screen_width, 1200)
        self.assertEqual(snapshot.screen_height, 800)
        self.assertEqual(frame.shape[:2], (800, 1200))
        self.assertEqual(snapshot.application_windows, [])

class ForcedScanRequestTests(unittest.TestCase):
    def test_scan_request_is_thread_safe_and_remains_pending_until_worker_consumes_it(self):
        from wave_app.perception import PerceptionWorker

        worker = PerceptionWorker(SimpleNamespace())
        self.assertFalse(worker._scan_requested.is_set())
        worker.request_scan()
        self.assertTrue(worker._scan_requested.is_set())
        worker._scan_requested.clear()
        self.assertFalse(worker._scan_requested.is_set())


if __name__ == "__main__":
    unittest.main()
