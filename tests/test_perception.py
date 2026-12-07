import unittest
from unittest.mock import Mock

from wave_app.perception import _get_active_window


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


if __name__ == "__main__":
    unittest.main()
