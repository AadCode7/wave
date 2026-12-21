import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wave_app.windows_tools import WindowsToolError, create_folder, copy_file, list_directory, run_tool


class WindowsToolsTests(unittest.TestCase):
    @patch("wave_app.windows_tools.platform.system", return_value="Windows")
    def test_list_directory_returns_bounded_structured_entries(self, _system):
        with tempfile.TemporaryDirectory() as temp:
            Path(temp, "alpha.txt").write_text("ok", encoding="utf-8")
            result = list_directory(temp)
            self.assertEqual(result["path"], str(Path(temp).resolve()))
            self.assertEqual(result["entries"][0]["name"], "alpha.txt")

    @patch("wave_app.windows_tools.platform.system", return_value="Windows")
    def test_create_folder_and_reject_invalid_name(self, _system):
        with tempfile.TemporaryDirectory() as temp:
            result = create_folder(temp, "WAVE Projects")
            self.assertTrue(Path(result["path"]).is_dir())
            with self.assertRaises(WindowsToolError):
                create_folder(temp, "../escape")

    @patch("wave_app.windows_tools.platform.system", return_value="Windows")
    def test_copy_does_not_overwrite_existing_file(self, _system):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp, "source.txt")
            destination = Path(temp, "destination.txt")
            source.write_text("source", encoding="utf-8")
            destination.write_text("existing", encoding="utf-8")
            with self.assertRaises(WindowsToolError):
                copy_file(str(source), str(destination))
            self.assertEqual(destination.read_text(encoding="utf-8"), "existing")

    def test_dispatch_rejects_unknown_tool_ids(self):
        with self.assertRaises(WindowsToolError):
            run_tool("run_shell_command", {"command": "not allowed"})

    @patch("wave_app.windows_tools.platform.system", return_value="Linux")
    def test_native_tools_fail_closed_off_windows(self, _system):
        with self.assertRaises(WindowsToolError):
            list_directory(".")


if __name__ == "__main__":
    unittest.main()
