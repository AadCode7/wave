import sys
import types
import unittest
from unittest.mock import patch

from wave_app.predefined_tasks import (
    PREDEFINED_TASKS,
    execute_predefined_task,
    resolve_predefined_task,
)


class FakeKeyboard:
    def __init__(self):
        self.events = []

    def press(self, key):
        self.events.append(("press", key))

    def release(self, key):
        self.events.append(("release", key))

    def type(self, value):
        self.events.append(("type", value))


class PredefinedTaskTests(unittest.TestCase):
    def test_open_youtube_resolves_to_code_defined_auto_run_action(self):
        resolved = resolve_predefined_task("Open YouTube")
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved["task_id"], "open_youtube")
        self.assertEqual(resolved["action"]["operation"], "run_predefined")
        self.assertTrue(resolved["action"]["auto_approve"])

    def test_unknown_instruction_does_not_match_a_predefined_task(self):
        self.assertIsNone(resolve_predefined_task("open a random website"))

    def test_routine_launches_chrome_directly_with_youtube_url_from_run_dialog(self):
        fake_keyboard = FakeKeyboard()
        fake_key = types.SimpleNamespace(cmd="WIN", enter="ENTER", ctrl="CTRL")
        fake_keycode = types.SimpleNamespace(from_char=lambda char: char)
        fake_module = types.ModuleType("pynput.keyboard")
        fake_module.Key = fake_key
        fake_module.KeyCode = fake_keycode
        fake_module.Controller = lambda: fake_keyboard
        with patch.dict(sys.modules, {"pynput": types.ModuleType("pynput"), "pynput.keyboard": fake_module}):
            result = execute_predefined_task(
                "open_youtube",
                keyboard_controller=fake_keyboard,
                sleep_fn=lambda _seconds: None,
            )
        self.assertEqual(result["steps_sent"], 3)
        self.assertTrue(result["text_sent"])
        typed_values = [event[1] for event in fake_keyboard.events if event[0] == "type"]
        self.assertEqual(typed_values, ["chrome https://www.youtube.com"])
        task = PREDEFINED_TASKS["open_youtube"]
        self.assertEqual(task["url"], "https://www.youtube.com")
        self.assertEqual(task["browser"], "chrome")
        self.assertEqual(task["steps"][0]["key"], "WIN+R")
        self.assertEqual(task["steps"][1]["text"], f'{task["browser"]} {task["url"]}')
        self.assertNotIn("CTRL+L", [step.get("key") for step in task["steps"]])


if __name__ == "__main__":
    unittest.main()
