import unittest
from datetime import datetime, timezone

from wave_app.worker_agents import resolve_click_target


class ClickTargetWorkerTests(unittest.TestCase):
    def make_model(self):
        return {
            "schema": {"name": "wave.screen_model", "version": "1.1"},
            "capture": {
                "captured_at": datetime.now(timezone.utc).isoformat(),
                "active_window": "Example App",
                "screen": {"width": 1000, "height": 800},
            },
            "elements": [
                {
                    "id": "continue_button",
                    "role": "interactive_control",
                    "element_type": "button",
                    "text": "Continue",
                    "bounds": {"x": 100, "y": 100, "width": 120, "height": 36},
                    "actionable": True,
                    "sources": ["uia"],
                    "evidence": [{"id": "uia_continue", "source": "uia", "text": "Continue"}],
                },
                {
                    "id": "help_link",
                    "role": "text",
                    "element_type": "hyperlink",
                    "text": "Help centre",
                    "bounds": {"x": 100, "y": 160, "width": 120, "height": 24},
                    "actionable": True,
                    "sources": ["uia"],
                    "evidence": [{"id": "uia_help", "source": "uia", "text": "Help centre"}],
                },
                {
                    "id": "plain_ocr_text",
                    "role": "text",
                    "element_type": "text",
                    "text": "Terms and conditions",
                    "bounds": {"x": 100, "y": 220, "width": 200, "height": 24},
                    "actionable": False,
                    "sources": ["ocr"],
                    "evidence": [{"id": "ocr_terms", "source": "ocr", "text": "Terms and conditions"}],
                },
                {
                    "id": "name_input",
                    "role": "input",
                    "element_type": "edit",
                    "text": "Name",
                    "bounds": {"x": 100, "y": 280, "width": 200, "height": 30},
                    "actionable": True,
                    "sources": ["uia"],
                    "evidence": [{"id": "uia_name", "source": "uia", "text": "Name"}],
                },
            ],
        }

    def click(self, target):
        return {"operation": "click", "target": target, "target_phrase": target}

    def test_resolves_button_to_exact_clickable_control(self):
        result = resolve_click_target(self.click("Continue"), self.make_model())
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["target_element_id"], "continue_button")
        self.assertEqual(result["target_label"], "Continue")
        self.assertEqual(result["target_role"], "interactive_control")

    def test_resolves_semantically_clickable_text(self):
        result = resolve_click_target(self.click("Help centre"), self.make_model())
        self.assertEqual(result["status"], "resolved")
        self.assertEqual(result["target_element_id"], "help_link")
        self.assertEqual(result["step"]["operation"], "click_text")

    def test_rejects_ordinary_ocr_text_as_click_target(self):
        model = self.make_model()
        model["elements"] = [model["elements"][2]]
        result = resolve_click_target(self.click("Terms and conditions"), model)
        self.assertEqual(result["status"], "blocked")
        self.assertIn("OCR text alone", result["reason"])

    def test_rejects_input_fields_as_click_targets(self):
        model = self.make_model()
        model["elements"] = [model["elements"][3]]
        result = resolve_click_target(self.click("Name"), model)
        self.assertEqual(result["status"], "blocked")

    def test_rejects_ambiguous_duplicate_clickable_labels(self):
        model = self.make_model()
        duplicate = dict(model["elements"][0])
        duplicate["id"] = "continue_button_2"
        duplicate["bounds"] = {"x": 600, "y": 100, "width": 120, "height": 36}
        duplicate["evidence"] = [{"id": "uia_continue_2", "source": "uia", "text": "Continue"}]
        model["elements"].append(duplicate)
        result = resolve_click_target(self.click("Continue"), model)
        self.assertEqual(result["status"], "blocked")
        self.assertIn("ambiguous", result["reason"])

    def test_rejects_non_click_operations(self):
        result = resolve_click_target(
            {"operation": "type_text", "target": "Name"},
            self.make_model(),
        )
        self.assertEqual(result["status"], "blocked")
        self.assertIn("supports click actions only", result["reason"])


if __name__ == "__main__":
    unittest.main()
