import unittest


class PharmaRAGApprovalPolicyTests(unittest.TestCase):
    def setUp(self):
        self.model = {
            "app_context": {"application": "PharmaRAG", "page": "query"},
            "elements": [{
                "id": "screen_0001",
                "role": "input",
                "element_type": "edit",
                "text": "Question",
                "actionable": True,
                "evidence": [{"source": "uia", "id": "uia_1"}],
            }, {
                "id": "screen_0002",
                "role": "input",
                "element_type": "combobox",
                "text": "Retrieval strategy",
                "actionable": True,
                "evidence": [{"source": "uia", "id": "uia_2"}],
            }, {
                "id": "screen_0003",
                "role": "interactive_control",
                "element_type": "button",
                "text": "Submit",
                "actionable": True,
                "evidence": [{"source": "uia", "id": "uia_3"}],
            }, {
                "id": "screen_0004",
                "role": "text",
                "element_type": "text",
                "text": "https://pharmarag.vercel.app/query",
                "actionable": False,
                "evidence": [{"source": "uia", "id": "uia_4"}],
            }],
        }

    def test_question_typing_is_auto_approved(self):
        from wave_app.approval_policy import should_auto_approve_pharmarag_step
        self.assertTrue(should_auto_approve_pharmarag_step({
            "operation": "type_text", "target_element_id": "screen_0001",
            "target_label": "Question",
        }, self.model))

    def test_strategy_selection_is_auto_approved(self):
        from wave_app.approval_policy import should_auto_approve_pharmarag_step
        self.assertTrue(should_auto_approve_pharmarag_step({
            "operation": "select_control", "target_element_id": "screen_0002",
            "target_label": "Retrieval strategy",
        }, self.model))

    def test_native_strategy_option_is_auto_approved_only_when_visible(self):
        from wave_app.approval_policy import should_auto_approve_pharmarag_step
        model = {**self.model, "elements": [dict(item) for item in self.model["elements"]]}
        model["elements"][1]["sources"] = ["dom"]
        model["elements"][1]["state"] = {"option_labels": ["Dense", "Hybrid"]}
        step = {
            "operation": "select_option",
            "target_element_id": "screen_0002",
            "target_label": "Retrieval strategy",
            "option_label": "Hybrid",
        }
        self.assertTrue(should_auto_approve_pharmarag_step(step, model))
        step["option_label"] = "GraphRAG++"
        self.assertFalse(should_auto_approve_pharmarag_step(step, model))

    def test_navigation_auto_approval_requires_same_origin_link_evidence(self):
        from wave_app.approval_policy import should_auto_approve_pharmarag_step
        model = {**self.model, "elements": self.model["elements"] + [{
            "id": "screen_0005",
            "role": "interactive_control",
            "element_type": "hyperlink",
            "text": "Query",
            "actionable": True,
            "sources": ["dom"],
            "state": {"same_origin_link": True},
            "evidence": [{"source": "dom", "id": "dom_5"}],
        }]}
        step = {
            "operation": "click",
            "target_element_id": "screen_0005",
            "target_label": "Query",
        }
        self.assertTrue(should_auto_approve_pharmarag_step(step, model))
        model["elements"][-1]["state"]["same_origin_link"] = False
        self.assertFalse(should_auto_approve_pharmarag_step(step, model))

    def test_navigation_buttons_are_not_auto_approved(self):
        from wave_app.approval_policy import should_auto_approve_pharmarag_step
        model = {**self.model, "elements": self.model["elements"] + [{
            "id": "screen_0005",
            "role": "interactive_control",
            "element_type": "button",
            "text": "Query",
            "actionable": True,
            "sources": ["dom"],
            "state": {},
            "evidence": [{"source": "dom", "id": "dom_5"}],
        }]}
        self.assertFalse(should_auto_approve_pharmarag_step({
            "operation": "click",
            "target_element_id": "screen_0005",
            "target_label": "Query",
        }, model))

    def test_ask_skill_auto_approves_only_with_visible_question_and_submit_controls(self):
        from wave_app.approval_policy import should_auto_approve_pharmarag_step
        model = {**self.model, "elements": [dict(item) for item in self.model["elements"]]}
        model["elements"].extend([
            {
                "id": "screen_question",
                "role": "input",
                "element_type": "edit",
                "text": "Question",
                "actionable": True,
                "sources": ["dom"],
                "evidence": [{"source": "dom", "id": "dom_question"}],
            },
            {
                "id": "screen_ask",
                "role": "interactive_control",
                "element_type": "button",
                "text": "Ask",
                "actionable": True,
                "sources": ["dom"],
                "evidence": [{"source": "dom", "id": "dom_ask"}],
            },
        ])
        step = {
            "operation": "pharmarag_skill",
            "skill": "ask",
            "target_element_id": "screen_question",
            "target_label": "Question",
            "arguments": {"question": "Explain metformin."},
        }
        self.assertTrue(should_auto_approve_pharmarag_step(step, model))
        model["elements"].pop()
        self.assertFalse(should_auto_approve_pharmarag_step(step, model))

    def test_set_strategies_skill_requires_both_visible_implemented_options(self):
        from wave_app.approval_policy import should_auto_approve_pharmarag_step
        model = {**self.model, "elements": [dict(item) for item in self.model["elements"]]}
        retrieval = model["elements"][1]
        retrieval["sources"] = ["dom"]
        retrieval["state"] = {"implemented_option_labels": ["Hybrid"]}
        model["elements"].append({
            "id": "screen_rerank",
            "role": "input",
            "element_type": "combobox",
            "text": "Reranking strategy",
            "actionable": True,
            "sources": ["dom"],
            "state": {"implemented_option_labels": ["None"]},
        })
        step = {
            "operation": "pharmarag_skill",
            "skill": "set_strategies",
            "target_element_id": retrieval["id"],
            "target_label": "Retrieval strategy",
            "arguments": {"retrieval": "Hybrid", "reranking": "None"},
        }
        self.assertTrue(should_auto_approve_pharmarag_step(step, model))
        model["elements"][-1]["state"]["implemented_option_labels"] = []
        self.assertFalse(should_auto_approve_pharmarag_step(step, model))

    def test_query_submission_is_never_auto_approved(self):
        from wave_app.approval_policy import should_auto_approve_pharmarag_step
        self.assertFalse(should_auto_approve_pharmarag_step({
            "operation": "click", "target_element_id": "screen_0003",
            "target_label": "Submit",
        }, self.model))

    def test_other_domain_is_never_auto_approved(self):
        from wave_app.approval_policy import should_auto_approve_pharmarag_step
        model = {**self.model, "elements": [
            item for item in self.model["elements"]
            if "pharmarag.vercel.app" not in item["text"]
        ]}
        self.assertFalse(should_auto_approve_pharmarag_step({
            "operation": "type_text", "target_element_id": "screen_0001",
            "target_label": "Question",
        }, model))

    def test_ocr_only_target_is_never_auto_approved(self):
        from wave_app.approval_policy import should_auto_approve_pharmarag_step
        model = {**self.model, "elements": [dict(item) for item in self.model["elements"]]}
        model["elements"][0]["evidence"] = [{"source": "ocr", "id": "ocr_1"}]
        self.assertFalse(should_auto_approve_pharmarag_step({
            "operation": "type_text", "target_element_id": "screen_0001",
            "target_label": "Question",
        }, model))


if __name__ == "__main__":
    unittest.main()
