import tempfile
import unittest
from pathlib import Path

from wave_app.task_memory import TaskMemory


class TaskMemoryTests(unittest.TestCase):
    def test_successful_strategy_is_persisted_and_retrieved_locally(self):
        with tempfile.TemporaryDirectory() as temp:
            memory = TaskMemory(Path(temp) / "memory.sqlite3")
            memory.record_success("open Downloads folder", [{
                "operation": "windows_tool", "tool_id": "open_path",
                "target_phrase": "Downloads", "description": "Open Downloads",
                "text_value": "do not store this secret",
            }])
            found = memory.find_similar("please open Downloads folder")
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]["strategy"][0]["tool_id"], "open_path")
            self.assertNotIn("secret", str(found[0]["strategy"]))

    def test_text_entry_payload_is_redacted_from_saved_goal(self):
        with tempfile.TemporaryDirectory() as temp:
            memory = TaskMemory(Path(temp) / "memory.sqlite3")
            memory.record_success("Type super-secret-password into Notepad", [{"operation": "type_text", "description": "Type super-secret-password into Notepad"}])
            found = memory.find_similar("Type super-secret-password into Notepad")
            self.assertEqual(len(found), 1)
            self.assertNotIn("super-secret-password", found[0]["goal"])
            self.assertIn("[REDACTED]", found[0]["goal"])
    def test_unrelated_instruction_does_not_match(self):
        with tempfile.TemporaryDirectory() as temp:
            memory = TaskMemory(Path(temp) / "memory.sqlite3")
            memory.record_success("open Downloads folder", [{"operation": "click"}])
            self.assertEqual(memory.find_similar("write a poem about oceans"), [])


if __name__ == "__main__":
    unittest.main()
