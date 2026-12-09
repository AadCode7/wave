import unittest

from wave_app.app_profiles.pharmarag import (
    build_pharmarag_context,
    detect_pharmarag,
)


class PharmaRAGProfileTests(unittest.TestCase):
    def test_recognizes_pharmarag_from_visible_window_title(self):
        self.assertTrue(detect_pharmarag("PharmaRAG | Query", []))

    def test_recognizes_pharmarag_from_visible_domain_text(self):
        self.assertTrue(detect_pharmarag("Google Chrome", [
            {"text": "https://pharmarag.vercel.app/"}
        ]))

    def test_does_not_classify_unrelated_applications(self):
        self.assertFalse(detect_pharmarag("Google Chrome", [
            {"text": "Google Search"},
            {"text": "A pharmaceutical research article"},
        ]))

    def test_query_page_receives_query_workflow_guidance(self):
        context = build_pharmarag_context("PharmaRAG", [
            {"text": "Ask a question"},
            {"text": "Retrieval strategy"},
            {"text": "Reranking strategy"},
        ])
        self.assertEqual(context["application"], "PharmaRAG")
        self.assertEqual(context["page"], "query")
        self.assertIn("ask_question", context["workflows"])
        self.assertEqual(
            context["controls_reference"]["query"]["question"]["html_id"],
            "query-input",
        )

    def test_knowledge_base_page_receives_upload_constraints(self):
        context = build_pharmarag_context("PharmaRAG", [
            {"text": "Upload document"},
            {"text": "Chunking strategy"},
            {"text": "Embedding strategy"},
        ])
        self.assertEqual(context["page"], "knowledge_base")
        constraints = " ".join(context["workflows"]["upload_document"])
        self.assertIn("do not combine", constraints)
        self.assertIn("explicit user approval", constraints)

    def test_profile_marks_html_ids_as_documentation_not_desktop_selectors(self):
        context = build_pharmarag_context("PharmaRAG", [])
        self.assertTrue(any(
            "not desktop selectors" in item
            for item in context["constraints"]
        ))


if __name__ == "__main__":
    unittest.main()
