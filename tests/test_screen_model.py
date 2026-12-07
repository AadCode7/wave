import unittest

from wave_app.screen_graph import ScreenElement, ScreenSnapshot
from wave_app.screen_model import build_screen_model, concise_model_summary


class ScreenModelTests(unittest.TestCase):
    def make_snapshot(self):
        snapshot = ScreenSnapshot.create(1000, 800)
        snapshot.active_window = "Example"
        snapshot.add_element(ScreenElement(
            element_id="uia_000", element_type="edit", text="Email",
            bounds=(300, 200, 250, 32), confidence=1.0, source="uia",
        ))
        snapshot.add_element(ScreenElement(
            element_id="ocr_000", element_type="text", text="Email",
            bounds=(310, 205, 45, 16), confidence=0.91, source="ocr",
        ))
        snapshot.add_element(ScreenElement(
            element_id="ocr_001", element_type="text", text="Email address",
            bounds=(180, 205, 100, 20), confidence=0.88, source="ocr",
        ))
        snapshot.add_element(ScreenElement(
            element_id="uia_001", element_type="Button", text="Continue",
            bounds=(300, 260, 120, 36), confidence=1.0, source="uia", clickable=True,
        ))
        return snapshot

    def test_model_has_versioned_schema_and_capture_metadata(self):
        model = build_screen_model(self.make_snapshot())
        self.assertEqual(model["schema"]["name"], "wave.screen_model")
        self.assertEqual(model["schema"]["version"], "1.0")
        self.assertEqual(model["capture"]["screen"], {"width": 1000, "height": 800})

    def test_duplicate_ocr_is_retained_as_evidence_not_duplicate_element(self):
        model = build_screen_model(self.make_snapshot())
        self.assertEqual(model["summary"]["raw_observation_count"], 4)
        self.assertEqual(model["summary"]["canonical_element_count"], 3)
        edit = next(item for item in model["elements"] if item["element_type"] == "edit")
        self.assertEqual(edit["sources"], ["ocr", "uia"])
        self.assertEqual({entry["id"] for entry in edit["evidence"]}, {"uia_000", "ocr_000"})

    def test_input_label_relationship_is_explicitly_inferred(self):
        model = build_screen_model(self.make_snapshot())
        edit = next(item for item in model["elements"] if item["element_type"] == "edit")
        self.assertEqual(len(edit["relationships"]), 1)
        relation = edit["relationships"][0]
        self.assertEqual(relation["status"], "inferred")
        self.assertEqual(relation["basis"], "spatial_heuristic")

    def test_text_normalization_collapses_whitespace_and_case(self):\n        from wave_app.screen_model import _normalise_text\n        self.assertEqual(_normalise_text("  EMAIL\\t Address  "), "email address")\n\n    def test_normalized_coordinates_and_compact_summary(self):
        model = build_screen_model(self.make_snapshot())
        button = next(item for item in model["elements"] if item["text"] == "Continue")
        self.assertEqual(button["normalized_bounds"]["x"], 0.3)
        summary = concise_model_summary(model)
        self.assertIn("Active window: Example", summary)
        self.assertIn("Continue", summary)


if __name__ == "__main__":
    unittest.main()
