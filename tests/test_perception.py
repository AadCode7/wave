import unittest
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from wave_app.perception import _get_active_window, _pharmarag_address_value



class BrowserAddressDetectionTests(unittest.TestCase):
    def test_extracts_pharmarag_url_from_chrome_address_control(self):
        value = _pharmarag_address_value(
            "Edit",
            "Address and search bar",
            "https://pharmarag.vercel.app/admin",
        )
        self.assertEqual(value, "https://pharmarag.vercel.app/admin")

    def test_normalizes_domain_without_scheme(self):
        value = _pharmarag_address_value(
            "Edit", "Address and search bar", "pharmarag.vercel.app/"
        )
        self.assertEqual(value, "https://pharmarag.vercel.app/")

    def test_does_not_treat_regular_text_input_as_browser_url(self):
        self.assertEqual(
            _pharmarag_address_value("Edit", "Question", "pharmarag.vercel.app"),
            "",
        )

    def test_does_not_capture_unrelated_browser_addresses(self):
        self.assertEqual(
            _pharmarag_address_value(
                "Edit", "Address and search bar", "https://example.com"
            ),
            "",
        )


    def test_pharmarag_address_query_and_credentials_are_redacted(self):
        self.assertEqual(
            _pharmarag_address_value(
                "Edit", "Address and search bar",
                "https://user:pass@pharmarag.vercel.app/query?token=secret#answer",
            ),
            "https://pharmarag.vercel.app/query",
        )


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


class ForegroundOnlyAutomationTests(unittest.TestCase):
    def test_only_foreground_window_is_enumerated_for_click_targets(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        from wave_app.perception import PerceptionEngine
        from wave_app.screen_graph import ScreenSnapshot

        rect = SimpleNamespace(left=100, top=120, right=220, bottom=156)
        control = Mock()
        control.window_text.return_value = "Sign In"
        control.rectangle.return_value = rect
        control.element_info.control_type = "Button"

        foreground = Mock()
        foreground.window_text.return_value = "Active Browser"
        foreground.descendants.return_value = [control]

        desktop = Mock()
        desktop.windows.side_effect = AssertionError(
            "Background windows must not be enumerated as click targets"
        )

        fake_pywinauto = SimpleNamespace(Desktop=Mock(return_value=desktop))
        config = SimpleNamespace(enable_windows_ui=True)
        engine = PerceptionEngine(config)
        snapshot = ScreenSnapshot.create(1000, 800)

        with patch("wave_app.perception.platform.system", return_value="Windows"), \
             patch("wave_app.perception._get_active_window", return_value=foreground), \
             patch.dict("sys.modules", {"pywinauto": fake_pywinauto}):
            engine._windows_ui(snapshot)

        self.assertEqual(snapshot.active_window, "Active Browser")
        self.assertEqual(len(snapshot.elements), 1)
        self.assertEqual(snapshot.elements[0].text, "Sign In")
        self.assertTrue(snapshot.elements[0].clickable)
        desktop.windows.assert_not_called()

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
        foreground.descendants.return_value = [control]
        desktop = Mock()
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


class ChromeDocumentRoleTests(unittest.TestCase):
    def _capture_document(self, title, process_name):
        from wave_app.perception import PerceptionEngine
        from wave_app.screen_graph import ScreenSnapshot

        control = Mock()
        control.window_text.return_value = ""
        control.rectangle.return_value = SimpleNamespace(left=100, top=100, right=900, bottom=700)
        control.element_info.control_type = "Document"
        control.element_info.name = "Document"
        control.is_keyboard_focusable.return_value = True
        foreground = Mock()
        foreground.window_text.return_value = title
        foreground.descendants.return_value = [control]
        desktop = Mock()
        engine = PerceptionEngine(SimpleNamespace(enable_windows_ui=True, max_uia_items=1500))
        snapshot = ScreenSnapshot.create(1200, 800)
        snapshot.active_window = title
        windows = [{
            "title": title, "foreground": True, "process_name": process_name,
            "client_bounds": {"x": 0, "y": 0, "width": 1200, "height": 800},
        }]
        with (
            patch("wave_app.perception.platform.system", return_value="Windows"),
            patch("wave_app.perception._get_active_window", return_value=foreground),
            patch("wave_app.perception._enumerate_application_windows", return_value=windows),
            patch.dict("sys.modules", {"pywinauto": SimpleNamespace(Desktop=Mock(return_value=desktop))}),
        ):
            engine._windows_ui(snapshot)
        return snapshot

    def test_chrome_page_document_is_not_an_input(self):
        snapshot = self._capture_document("PharmaRAG - Google Chrome", "chrome.exe")
        self.assertEqual(snapshot.elements[0].element_type, "document")

    def test_notepad_document_canvas_remains_editable(self):
        snapshot = self._capture_document("Untitled - Notepad", "notepad.exe")
        self.assertEqual(snapshot.elements[0].element_type, "edit")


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

        fake_tesseract = SimpleNamespace(
            Output=SimpleNamespace(DICT="dict"),
            image_to_data=Mock(side_effect=[
                ocr_data(100, 50, 40, 16, 70),
                ocr_data(150, 75, 60, 24, 88),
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
        self.assertEqual(fake_tesseract.image_to_data.call_count, 2)


class UiaInventoryLimitTests(unittest.TestCase):
    def test_browser_tree_can_exceed_legacy_250_control_limit(self):
        from wave_app.perception import PerceptionEngine
        from wave_app.screen_graph import ScreenSnapshot

        controls = []
        for index in range(320):
            control = Mock()
            control.window_text.return_value = f"Control {index}"
            control.rectangle.return_value = SimpleNamespace(
                left=10, top=10 + index, right=150, bottom=30 + index
            )
            control.element_info.control_type = "Button"
            control.element_info.name = f"Control {index}"
            controls.append(control)
        foreground = Mock()
        foreground.window_text.return_value = "Chrome"
        foreground.descendants.return_value = controls
        engine = PerceptionEngine(SimpleNamespace(
            enable_windows_ui=True, max_uia_items=500
        ))
        snapshot = ScreenSnapshot.create(1200, 900)
        fake_pywinauto = SimpleNamespace(Desktop=Mock())
        with (
            patch("wave_app.perception.platform.system", return_value="Windows"),
            patch("wave_app.perception._get_active_window", return_value=foreground),
            patch("wave_app.perception._enumerate_application_windows", return_value=[]),
            patch.dict("sys.modules", {"pywinauto": fake_pywinauto}),
        ):
            engine._windows_ui(snapshot)
        self.assertEqual(len(snapshot.elements), 320)


class ForcedScanRequestTests(unittest.TestCase):
    def test_scan_request_is_thread_safe_and_remains_pending_until_worker_consumes_it(self):
        from wave_app.perception import PerceptionWorker

        worker = PerceptionWorker(SimpleNamespace())
        self.assertFalse(worker._scan_requested.is_set())
        worker.request_scan()
        self.assertTrue(worker._scan_requested.is_set())
        worker._scan_requested.clear()
        self.assertFalse(worker._scan_requested.is_set())


class WindowsDxcamCaptureTests(unittest.TestCase):
    def test_windows_capture_uses_dxgi_and_releases_camera(self):
        import numpy as np

        from wave_app.perception import PerceptionEngine

        frame = np.zeros((12, 20, 3), dtype=np.uint8)
        fake_camera = Mock()
        fake_camera.grab.return_value = frame
        fake_dxcam = SimpleNamespace(create=Mock(return_value=fake_camera))
        engine = PerceptionEngine(SimpleNamespace(enable_windows_ui=False, enable_ocr=False))

        with patch("wave_app.perception.platform.system", return_value="Windows"), \
             patch.dict("sys.modules", {"dxcam": fake_dxcam}):
            first, first_width, first_height = engine.capture()
            second, second_width, second_height = engine.capture()
            engine.close()

        fake_dxcam.create.assert_called_once_with(
            output_idx=0,
            output_color="BGR",
            backend="dxgi",
            processor_backend="cv2",
        )
        self.assertEqual(fake_camera.grab.call_count, 2)
        fake_camera.grab.assert_called_with(new_frame_only=False)
        fake_camera.release.assert_called_once_with()
        self.assertEqual((first_width, first_height), (20, 12))
        self.assertEqual((second_width, second_height), (20, 12))
        self.assertEqual(first.shape, (12, 20, 3))
        self.assertEqual(second.shape, (12, 20, 3))
        self.assertIsNone(engine._grabber)

    def test_windows_capture_rejects_missing_dxcam_frame(self):
        from wave_app.perception import PerceptionEngine

        fake_camera = Mock()
        fake_camera.grab.return_value = None
        fake_dxcam = SimpleNamespace(create=Mock(return_value=fake_camera))
        engine = PerceptionEngine(SimpleNamespace(enable_windows_ui=False, enable_ocr=False))

        with patch("wave_app.perception.platform.system", return_value="Windows"), \
             patch.dict("sys.modules", {"dxcam": fake_dxcam}):
            with self.assertRaisesRegex(RuntimeError, "DXcam returned no frame"):
                engine.capture()

    def test_non_windows_capture_keeps_scoped_mss_backend(self):
        import numpy as np

        from wave_app.perception import PerceptionEngine

        screenshot = np.zeros((12, 20, 4), dtype=np.uint8)
        fake_grabber = MagicMock()
        fake_grabber.__enter__.return_value = fake_grabber
        fake_grabber.__exit__.side_effect = lambda *_args: fake_grabber.close()
        fake_grabber.monitors = [None, {"left": 0, "top": 0, "width": 20, "height": 12}]
        fake_grabber.grab.return_value = screenshot
        engine = PerceptionEngine(SimpleNamespace(enable_windows_ui=False, enable_ocr=False))

        with patch("wave_app.perception.platform.system", return_value="Linux"), \
             patch("wave_app.perception.mss.mss", return_value=fake_grabber) as create:
            captured, width, height = engine.capture()

        create.assert_called_once_with()
        fake_grabber.grab.assert_called_once_with(fake_grabber.monitors[0])
        fake_grabber.close.assert_called_once_with()
        self.assertEqual((width, height), (20, 12))
        self.assertEqual(captured.shape, (12, 20, 3))

    def test_close_is_safe_before_first_capture(self):
        from wave_app.perception import PerceptionEngine

        engine = PerceptionEngine(SimpleNamespace())
        engine.close()
        self.assertIsNone(engine._grabber)


if __name__ == "__main__":
    unittest.main()
