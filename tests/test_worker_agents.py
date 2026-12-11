import unittest
from datetime import datetime, timezone

from wave_app.worker_agents import (
    guard_screen,
    infer_worker_role,
    prepare_text_entry_action,
    validate_option_action,
    validate_worker_action,
)


def make_input(element_id, *, kind="edit", text="", bounds=None, source="uia", state=None):
    return {
        "id": element_id,
        "role": "input",
        "element_type": kind,
        "text": text,
        "actionable": True,
        "bounds": bounds or {"x": 100, "y": 100, "width": 500, "height": 250},
        "state": state or {},
        "evidence": [{"id": f"evidence_{element_id}", "source": source, "text": text}],
        "sources": [source],
        "relationships": [],
    }


def make_model(elements, app_context=None):
    return {
        "schema": {"name": "wave.screen_model", "version": "1.1"},
        "capture": {
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "active_window": "Example",
            "screen": {"width": 1200, "height": 800},
            "application_windows": [],
        },
        "elements": elements,
        "app_context": app_context or {},
    }


class SpecialistWorkerTests(unittest.TestCase):
    def test_role_routing_uses_operation_and_intent(self):
        self.assertEqual(infer_worker_role({"operation": "type_text"}), "text_entry")
        self.assertEqual(infer_worker_role({"operation": "select_option"}), "option_selector")
        self.assertEqual(infer_worker_role({"operation": "click", "target": "Submit"}), "submitter")
        self.assertEqual(infer_worker_role({"operation": "click", "target": "Knowledge Base"}), "navigator")
        self.assertEqual(infer_worker_role(None, "reader"), "reader")

    def test_text_entry_resolves_blank_editor_instead_of_caption_text(self):
        editor = make_input("blank_editor")
        model = make_model([
            {**editor, "element_type": "edit"},
            {
                "id": "caption", "role": "text", "element_type": "text", "text": "Untitled",
                "actionable": False, "bounds": {"x": 300, "y": 10, "width": 100, "height": 20},
                "evidence": [{"id": "caption_text", "source": "ocr", "text": "Untitled"}],
            },
        ])
        action, blocker = prepare_text_entry_action({
            "operation": "type_text", "target": "Untitled",
            "target_phrase": "Untitled", "value": "hello typing test",
        }, model)
        self.assertEqual(blocker, "")
        self.assertEqual(action["target_phrase"], "Editable text area")
        self.assertEqual(action["value"], "hello typing test")
        self.assertEqual(action["worker_target_element_id"], "blank_editor")

    def test_text_entry_resolves_single_unlabelled_dom_textarea(self):
        textarea = make_input(
            "query_textarea", kind="textarea", source="dom",
            state={"input_type": "textarea"},
            bounds={"x": 100, "y": 150, "width": 700, "height": 180},
        )
        action, blocker = prepare_text_entry_action({
            "operation": "type_text", "target": "Untitled",
            "target_phrase": "Untitled", "value": "Explain the retrieval trace",
        }, make_model([textarea]))
        self.assertEqual(blocker, "")
        self.assertEqual(action["target_phrase"], "Unlabelled text area")

    def test_text_entry_does_not_guess_between_multiple_blank_fields(self):
        first = make_input("first", bounds={"x": 100, "y": 100, "width": 300, "height": 40})
        second = make_input("second", bounds={"x": 100, "y": 180, "width": 300, "height": 40})
        action, blocker = prepare_text_entry_action({
            "operation": "type_text", "target": "Untitled",
            "target_phrase": "Untitled", "value": "hello",
        }, make_model([first, second]))
        self.assertIsNone(action)
        self.assertIn("cannot safely choose", blocker)

    def test_text_entry_excludes_password_and_file_inputs(self):
        password = make_input("password", kind="input", source="dom", state={"input_type": "password"})
        file_input = make_input("file", kind="input", source="dom", state={"input_type": "file"})
        action, blocker = prepare_text_entry_action({
            "operation": "type_text", "target": "Password",
            "target_phrase": "Password", "value": "hello",
        }, make_model([password, file_input]))
        self.assertIsNone(action)
        self.assertIn("No directly observed editable input", blocker)

    def test_option_selector_requires_exact_current_option(self):
        control = make_input(
            "strategy", kind="combobox", text="Retrieval strategy", source="dom",
            state={"implemented_option_labels": ["Hybrid", "Dense"]},
        )
        action, blocker = validate_option_action({
            "operation": "select_option", "target": "Retrieval strategy",
            "target_phrase": "Retrieval strategy", "value": "Hybrid",
        }, make_model([control]))
        self.assertEqual(blocker, "")
        self.assertEqual(action["worker_role"], "option_selector")
        _, blocker = validate_option_action({
            "operation": "select_option", "target": "Retrieval strategy",
            "target_phrase": "Retrieval strategy", "value": "Invented",
        }, make_model([control]))
        self.assertIn("not present", blocker)



    def test_option_selector_preserves_pharmarag_strategy_skill(self):
        retrieval = make_input(
            "retrieval", kind="combobox", text="Retrieval strategy", source="dom",
            state={"implemented_option_labels": ["Hybrid"]},
        )
        reranking = make_input(
            "reranking", kind="combobox", text="Reranking strategy", source="dom",
            state={"implemented_option_labels": ["Cohere"]},
            bounds={"x": 100, "y": 180, "width": 300, "height": 36},
        )
        action, blocker = validate_option_action({
            "operation": "pharmarag_skill", "skill": "set_strategies",
            "target": "Retrieval strategy", "target_phrase": "Retrieval strategy",
            "arguments": {"retrieval": "Hybrid", "reranking": "Cohere"},
        }, make_model([retrieval, reranking], {
            "application": "PharmaRAG", "page": "query", "page_state": "ready",
        }))
        self.assertEqual(blocker, "")
        self.assertEqual(action["worker_role"], "option_selector")

    def test_option_selector_accepts_unselected_checkbox_only(self):
        checkbox = make_input(
            "graph_checkbox", kind="checkbox", text="Enable Graph Index",
            state={"checked": False},
        )
        action, blocker = validate_option_action({
            "operation": "click", "target": "Enable Graph Index",
            "target_phrase": "Enable Graph Index",
        }, make_model([checkbox]))
        self.assertEqual(blocker, "")
        self.assertEqual(action["worker_role"], "option_selector")
        checkbox["state"]["checked"] = True
        action, blocker = validate_option_action({
            "operation": "click", "target": "Enable Graph Index",
            "target_phrase": "Enable Graph Index",
        }, make_model([checkbox]))
        self.assertIsNone(action)
        self.assertIn("already selected", blocker)

    def test_guard_blocks_pharmarag_loading_and_access_denied_states(self):
        for state in ("loading", "logged_out", "access_denied"):
            blocker = guard_screen(make_model([], {
                "application": "PharmaRAG", "page_state": state,
            }))
            self.assertIn(state, blocker)

    def test_submitter_requires_unique_visible_control(self):
        model = make_model([{
            "id": "submit", "role": "interactive_control", "element_type": "button",
            "text": "Submit", "actionable": True,
            "bounds": {"x": 100, "y": 100, "width": 100, "height": 32},
            "evidence": [{"id": "submit_evidence", "source": "uia", "text": "Submit"}],
        }])
        action, blocker = validate_worker_action("submitter", {
            "operation": "click", "target": "Submit", "target_phrase": "Submit",
        }, model)
        self.assertEqual(blocker, "")
        self.assertEqual(action["worker_role"], "submitter")


if __name__ == "__main__":
    unittest.main()
