import unittest

from wave_app.screen_graph import ScreenElement, ScreenSnapshot


class ScreenGraphTests(unittest.TestCase):
    def test_snapshot_serializes_element_bounds_as_list(self):
        snapshot = ScreenSnapshot.create(1920, 1080)
        snapshot.add_element(ScreenElement(
            element_id="ocr_000",
            element_type="text",
            text="Hello",
            bounds=(10, 20, 100, 30),
            confidence=0.95,
            source="ocr",
        ))
        payload = snapshot.to_dict()
        self.assertEqual(payload["screen_width"], 1920)
        self.assertEqual(payload["elements"][0]["bounds"], [10, 20, 100, 30])

    def test_concise_text_respects_limit(self):
        snapshot = ScreenSnapshot.create(800, 600)
        for index in range(3):
            snapshot.add_element(ScreenElement(
                element_id=f"e{index}", element_type="text", text=f"Text {index}",
                bounds=(0, 0, 10, 10), confidence=1.0, source="test",
            ))
        output = snapshot.concise_text(limit=1)
        self.assertIn("Text 0", output)
        self.assertIn("2 more elements omitted", output)


if __name__ == "__main__":
    unittest.main()
