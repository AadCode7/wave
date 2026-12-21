import unittest
from pathlib import Path

from wave_app.file_explorer_agent import resolve_file_explorer_task


class FileExplorerAgentTests(unittest.TestCase):
    def test_open_downloads_routes_to_allowlisted_open_path(self):
        result = resolve_file_explorer_task("open Downloads")
        self.assertIsNotNone(result)
        action = result["actions"][0]
        self.assertEqual(action["operation"], "windows_tool")
        self.assertEqual(action["tool_id"], "open_path")
        self.assertTrue(action["tool_args"]["path"].endswith("Downloads"))

    def test_create_folder_routes_as_approved_native_tool(self):
        result = resolve_file_explorer_task("create folder called WAVE Projects in Downloads")
        self.assertEqual(result["actions"][0]["tool_id"], "create_folder")
        self.assertEqual(result["actions"][0]["tool_args"]["name"], "WAVE Projects")
        self.assertFalse(result["actions"][0]["auto_approve"])

    def test_create_new_folder_without_name_requests_clarification_not_keyboard_guess(self):
        result = resolve_file_explorer_task("create a new folder")
        self.assertIsNotNone(result)
        self.assertEqual(result["actions"], [])
        self.assertFalse(result["goal_complete"])
        self.assertIn("Which folder name", result["warning"])
        self.assertIn("native filesystem tool", result["warning"])

    def test_search_for_named_folder_routes_to_bounded_native_search(self):
        result = resolve_file_explorer_task("search for the tests folder")
        self.assertIsNotNone(result)
        action = result["actions"][0]
        self.assertEqual(action["tool_id"], "search_files")
        self.assertEqual(action["tool_args"]["pattern"], "the tests")
        self.assertEqual(action["tool_args"]["path"], str(Path.home()))
        self.assertEqual(action["tool_args"]["max_results"], 100)

    def test_search_files_does_not_use_shell(self):
        result = resolve_file_explorer_task("find report.pdf in Documents")
        self.assertEqual(result["actions"][0]["tool_id"], "search_files")
        self.assertEqual(result["actions"][0]["tool_args"]["pattern"], "report.pdf")

    def test_unrecognized_task_is_left_for_existing_supervisor(self):
        self.assertIsNone(resolve_file_explorer_task("organize all my files intelligently"))


if __name__ == "__main__":
    unittest.main()
