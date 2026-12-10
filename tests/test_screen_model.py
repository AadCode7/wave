import unittest

from wave_app.screen_graph import ScreenElement, ScreenSnapshot
from wave_app.screen_model import (
    _normalise_text,
    build_screen_model,
    concise_model_summary,
)


class ScreenModelTests(unittest.TestCase):
    def make_snapshot(self):
        snapshot = ScreenSnapshot.create(1000, 800)
        snapshot.active_window = "Example"
        snapshot.application_windows = [{"title": "Untitled - Notepad", "minimized": False, "foreground": False}]
        snapshot.add_element(ScreenElement(
            element_id="uia_000", element_type="Edit", text="",
            bounds=(300, 200, 250, 32), confidence=1.0, source="uia",
        ))
        snapshot.add_element(ScreenElement(
            element_id="ocr_000", element_type="text", text="Email",
            bounds=(180, 205, 100, 20), confidence=0.91, source="ocr",
        ))
        snapshot.add_element(ScreenElement(
            element_id="uia_001", element_type="Button", text="Continue",
            bounds=(300, 260, 120, 36), confidence=1.0, source="uia", clickable=True,
        ))
        snapshot.add_element(ScreenElement(
            element_id="uia_002", element_type="CheckBox", text="Remember me",
            bounds=(300, 310, 140, 24), confidence=1.0, source="uia",
        ))
        return snapshot

    def test_model_has_versioned_schema_and_capture_metadata(self):
        model = build_screen_model(self.make_snapshot())
        self.assertEqual(model["schema"]["name"], "wave.screen_model")
        self.assertEqual(model["schema"]["version"], "1.1")
        self.assertEqual(model["capture"]["screen"], {"width": 1000, "height": 800})
        self.assertEqual(model["capture"]["application_windows"][0]["title"], "Untitled - Notepad")

    def test_duplicate_ocr_is_retained_as_evidence_not_duplicate_element(self):
        snapshot = self.make_snapshot()
        snapshot.add_element(ScreenElement(
            element_id="ocr_001", element_type="text", text="Continue",
            bounds=(310, 268, 80, 16), confidence=0.91, source="ocr",
        ))
        model = build_screen_model(snapshot)
        self.assertEqual(model["summary"]["raw_observation_count"], 5)
        self.assertEqual(model["summary"]["canonical_element_count"], 4)
        button = next(item for item in model["elements"] if item["text"] == "Continue")
        self.assertEqual(button["sources"], ["ocr", "uia"])
        self.assertEqual({entry["id"] for entry in button["evidence"]}, {"uia_001", "ocr_001"})

    def test_input_label_relationship_is_explicit_and_conservative(self):
        model = build_screen_model(self.make_snapshot())
        edit = next(item for item in model["elements"] if item["element_type"] == "Edit")
        self.assertEqual(len(edit["relationships"]), 1)
        relation = edit["relationships"][0]
        self.assertEqual(relation["status"], "inferred")
        self.assertEqual(relation["basis"], "spatial_heuristic")
        self.assertGreaterEqual(relation["confidence"], 0.55)

    def test_actionable_controls_include_checkbox_and_button(self):
        model = build_screen_model(self.make_snapshot())
        actionable = [item for item in model["elements"] if item["actionable"]]
        self.assertEqual({item["text"] for item in actionable if item["text"]}, {"Continue", "Remember me"})
        self.assertEqual(model["summary"]["interactive_count"], 2)
        self.assertEqual(model["summary"]["actionable_count"], 3)

    def test_interpretation_is_compact_and_classifies_form(self):
        model = build_screen_model(self.make_snapshot())
        interpretation = model["interpretation"]
        self.assertEqual(interpretation["screen_kind"], "form")
        self.assertIn("form", interpretation["description"])
        self.assertEqual(len(interpretation["primary_elements"]), 3)
        inferred_input = next(item for item in interpretation["primary_elements"] if item["role"] == "input")
        self.assertEqual(inferred_input["label"], "Email (inferred)")
        self.assertTrue(inferred_input["label_is_inferred"])
        compact = concise_model_summary(model)
        self.assertIn("Window: Example", compact)
        self.assertIn("Untitled - Notepad (background)", compact)
        self.assertIn("Continue", compact)
        self.assertIn("Unverified spatial associations", compact)
        self.assertLess(len(compact.splitlines()), 15)

    def test_verified_notepad_process_gets_semantic_canvas_when_uia_editor_is_missing(self):
        snapshot = ScreenSnapshot.create(1920, 1080)
        snapshot.active_window = "Untitled - Notepad"
        snapshot.application_windows = [{
            "title": "Untitled - Notepad",
            "process_name": "notepad.exe",
            "foreground": True,
            "client_bounds": {"x": 120, "y": 90, "width": 1200, "height": 850},
        }]
        model = build_screen_model(snapshot)
        canvas = next(item for item in model["elements"] if item["element_type"] == "document_canvas")
        self.assertEqual(canvas["role"], "input")
        self.assertTrue(canvas["actionable"])
        self.assertEqual(canvas["text"], "Notepad document canvas")
        self.assertEqual(canvas["sources"], ["app_profile"])
        self.assertEqual(model["interpretation"]["screen_kind"], "document_editor")
        self.assertGreater(canvas["bounds"]["y"], 90)
        self.assertEqual(canvas["bounds"]["x"], 126)

    def test_ocr_caption_text_is_not_exposed_as_an_action_target(self):
        snapshot = ScreenSnapshot.create(1200, 800)
        snapshot.active_window = "Untitled - Notepad"
        snapshot.application_windows = [{
            "title": "Untitled - Notepad",
            "process_name": "notepad.exe",
            "foreground": True,
            "bounds": {"x": 100, "y": 80, "width": 1000, "height": 650},
            "client_bounds": {"x": 105, "y": 115, "width": 990, "height": 610},
        }]
        snapshot.add_element(ScreenElement(
            element_id="ocr_caption", element_type="text", text="Untitled",
            bounds=(130, 88, 65, 18), confidence=0.98, source="ocr",
        ))
        model = build_screen_model(snapshot)
        caption = next(item for item in model["elements"] if item["text"] == "Untitled")
        self.assertEqual(caption["role"], "chrome_text")
        self.assertFalse(caption["actionable"])

    def test_notepad_profile_does_not_override_direct_uia_editor(self):
        snapshot = ScreenSnapshot.create(1920, 1080)
        snapshot.application_windows = [{
            "title": "Untitled - Notepad", "process_name": "notepad.exe",
            "foreground": True,
            "client_bounds": {"x": 100, "y": 100, "width": 1000, "height": 700},
        }]
        snapshot.add_element(ScreenElement(
            element_id="uia_editor", element_type="Edit", text="",
            bounds=(110, 180, 900, 580), confidence=1.0, source="uia",
        ))
        model = build_screen_model(snapshot)
        self.assertFalse(any(item["element_type"] == "document_canvas" for item in model["elements"]))

    def test_text_normalization_collapses_whitespace_and_case(self):
        self.assertEqual(_normalise_text("  EMAIL    Address  "), "email address")

    def test_normalized_coordinates(self):
        model = build_screen_model(self.make_snapshot())
        button = next(item for item in model["elements"] if item["text"] == "Continue")
        self.assertEqual(button["normalized_bounds"]["x"], 0.3)


class BrowserDocumentRoleTests(unittest.TestCase):
    def test_dom_select_state_enriches_matching_uia_select(self):
        from wave_app.screen_graph import ScreenElement, ScreenSnapshot
        from wave_app.screen_model import build_screen_model

        snapshot = ScreenSnapshot.create(800, 600)
        snapshot.add_element(ScreenElement(
            element_id="uia_select",
            element_type="combobox",
            text="Retrieval strategy",
            bounds=(100, 120, 240, 36),
            confidence=1.0,
            source="uia",
        ))
        snapshot.add_element(ScreenElement(
            element_id="dom_select",
            element_type="combobox",
            text="Retrieval strategy",
            bounds=(100, 120, 240, 36),
            confidence=1.0,
            source="dom",
            state={"option_labels": ["Dense", "Hybrid"]},
        ))
        model = build_screen_model(snapshot)
        self.assertEqual(len(model["elements"]), 1)
        self.assertIn("dom", model["elements"][0]["sources"])
        self.assertEqual(model["elements"][0]["state"]["option_labels"], ["Dense", "Hybrid"])

    def test_dom_control_state_is_preserved(self):
        from wave_app.screen_graph import ScreenElement, ScreenSnapshot
        from wave_app.screen_model import build_screen_model

        snapshot = ScreenSnapshot.create(800, 600)
        snapshot.add_element(ScreenElement(
            element_id="dom_select",
            element_type="combobox",
            text="Retrieval strategy",
            bounds=(100, 120, 240, 36),
            confidence=1.0,
            source="dom",
            clickable=False,
            state={"option_labels": ["Dense", "Hybrid"], "disabled": False},
        ))
        model = build_screen_model(snapshot)
        element = model["elements"][0]
        self.assertEqual(element["state"]["option_labels"], ["Dense", "Hybrid"])
        self.assertFalse(element["state"]["disabled"])

    def test_chrome_page_document_is_text_not_an_input(self):
        from wave_app.screen_graph import ScreenElement, ScreenSnapshot
        from wave_app.screen_model import build_screen_model

        snapshot = ScreenSnapshot.create(1400, 900)
        snapshot.active_window = "PharmaRAG - Google Chrome"
        snapshot.add_element(ScreenElement(
            element_id="uia_document",
            element_type="document",
            text="PharmaRAG query page",
            bounds=(0, 100, 1200, 700),
            confidence=1.0,
            source="uia",
            clickable=False,
        ))
        model = build_screen_model(snapshot)
        document = next(item for item in model["elements"] if item["element_type"] == "document")
        self.assertEqual(document["role"], "text")
        self.assertFalse(document["actionable"])
        self.assertEqual(model["summary"]["input_count"], 0)


if __name__ == "__main__":
    unittest.main()
