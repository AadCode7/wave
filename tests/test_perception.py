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


if __name__ == "__main__":
    unittest.main()
