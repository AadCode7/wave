import unittest

from wave_app.task_interpreter import _normalise_actions, visible_target_inventory


class NativeSelectSupervisorActionTests(unittest.TestCase):
    def setUp(self):
        self.model = {
            "schema": {"name": "wave.screen_model", "version": "1.1"},
            "capture": {
                "captured_at": "2026-12-10T05:00:00+00:00",
                "active_window": "PharmaRAG - Google Chrome",
                "screen": {"width": 1400, "height": 900},
                "application_windows": [],
            },
            "elements": [{
                "id": "screen_0001",
                "role": "input",
                "element_type": "combobox",
                "text": "Retrieval strategy",
                "actionable": True,
                "bounds": {"x": 100, "y": 200, "width": 300, "height": 40},
                "sources": ["dom"],
                "state": {"option_labels": ["Dense", "BM25", "Hybrid"]},
                "evidence": [{"id": "dom_0001", "source": "dom", "text": "Retrieval strategy", "confidence": 1.0}],
            }],
        }

    def test_inventory_exposes_only_observed_native_select_options(self):
        inventory = visible_target_inventory(self.model)
        self.assertEqual(inventory[0]["options"], ["Dense", "BM25", "Hybrid"])

    def test_exact_visible_option_is_normalized(self):
        actions, _, complete = _normalise_actions({
            "actions": [{
                "operation": "select_option",
                "target": "Retrieval strategy",
                "value": "Hybrid",
            }],
            "goal_complete": False,
        }, self.model)
        self.assertFalse(complete)
        self.assertEqual(actions[0]["operation"], "select_option")
        self.assertEqual(actions[0]["option_label"], "Hybrid")
        self.assertEqual(actions[0]["target"], "Retrieval strategy")

    def test_option_not_in_current_inventory_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "current DOM select option inventory"):
            _normalise_actions({
                "actions": [{
                    "operation": "select_option",
                    "target": "Retrieval strategy",
                    "value": "GraphRAG++",
                }],
            }, self.model)

    def test_uia_only_select_cannot_use_dom_select_option(self):
        model = {**self.model, "elements": [dict(self.model["elements"][0])]}
        model["elements"][0]["sources"] = ["uia"]
        model["elements"][0]["evidence"] = [{
            "id": "uia_0001", "source": "uia", "text": "Retrieval strategy", "confidence": 1.0
        }]
        with self.assertRaisesRegex(ValueError, "native DOM select"):
            _normalise_actions({
                "actions": [{
                    "operation": "select_option",
                    "target": "Retrieval strategy",
                    "value": "Hybrid",
                }],
            }, model)


    def _pharmarag_skill_model(self):
        model = {
            **self.model,
            "app_context": {"application": "PharmaRAG", "page": "query", "page_state": "ready"},
            "elements": [
                {
                    "id": "screen_retrieval",
                    "role": "input",
                    "element_type": "combobox",
                    "text": "Retrieval strategy",
                    "bounds": {"x": 100, "y": 100, "width": 200, "height": 30},
                    "actionable": True,
                    "sources": ["dom"],
                    "state": {
                        "option_labels": ["Hybrid", "GraphRAG — coming next"],
                        "implemented_option_labels": ["Hybrid"],
                    },
                    "evidence": [{"id": "dom_retrieval", "source": "dom"}],
                },
                {
                    "id": "screen_reranking",
                    "role": "input",
                    "element_type": "combobox",
                    "text": "Reranking strategy",
                    "bounds": {"x": 100, "y": 150, "width": 200, "height": 30},
                    "actionable": True,
                    "sources": ["dom"],
                    "state": {
                        "option_labels": ["None", "Cohere Rerank"],
                        "implemented_option_labels": ["None"],
                    },
                    "evidence": [{"id": "dom_reranking", "source": "dom"}],
                },
                {
                    "id": "screen_question",
                    "role": "input",
                    "element_type": "edit",
                    "text": "Question",
                    "bounds": {"x": 100, "y": 200, "width": 400, "height": 60},
                    "actionable": True,
                    "sources": ["dom"],
                    "state": {"input_type": "text"},
                    "evidence": [{"id": "dom_question", "source": "dom"}],
                },
                {
                    "id": "screen_submit",
                    "role": "interactive_control",
                    "element_type": "button",
                    "text": "Ask",
                    "bounds": {"x": 100, "y": 280, "width": 100, "height": 30},
                    "actionable": True,
                    "sources": ["dom"],
                    "state": {},
                    "evidence": [{"id": "dom_submit", "source": "dom"}],
                },
                {
                    "id": "screen_query_nav",
                    "role": "interactive_control",
                    "element_type": "hyperlink",
                    "text": "Query",
                    "bounds": {"x": 10, "y": 10, "width": 100, "height": 30},
                    "actionable": True,
                    "sources": ["dom"],
                    "state": {"same_origin_link": True},
                    "evidence": [{"id": "dom_query_nav", "source": "dom"}],
                },
            ],
        }
        return model

    def test_visible_target_inventory_exposes_only_implemented_options(self):
        from wave_app.task_interpreter import visible_target_inventory
        model = self._pharmarag_skill_model()
        inventory = visible_target_inventory(model)
        retrieval = next(item for item in inventory if item["label"] == "Retrieval strategy")
        self.assertEqual(retrieval["options"], ["Hybrid"])
        self.assertNotIn("GraphRAG — coming next", retrieval["options"])

    def test_set_strategies_skill_uses_exact_implemented_options(self):
        model = self._pharmarag_skill_model()
        actions, _, _ = _normalise_actions({
            "actions": [{
                "operation": "pharmarag_skill",
                "skill": "set_strategies",
                "target": "Retrieval strategy",
                "arguments": {"retrieval": "Hybrid", "reranking": "None"},
            }],
        }, model)
        self.assertEqual(actions[0]["operation"], "pharmarag_skill")
        self.assertEqual(actions[0]["skill"], "set_strategies")
        self.assertEqual(actions[0]["arguments"], {"retrieval": "Hybrid", "reranking": "None"})

    def test_set_strategies_skill_rejects_unimplemented_option(self):
        model = self._pharmarag_skill_model()
        with self.assertRaisesRegex(ValueError, "retrieval option is not currently visible"):
            _normalise_actions({
                "actions": [{
                    "operation": "pharmarag_skill",
                    "skill": "set_strategies",
                    "target": "Retrieval strategy",
                    "arguments": {"retrieval": "GraphRAG — coming next", "reranking": "None"},
                }],
            }, model)

    def test_ask_skill_requires_visible_question_and_submit_controls(self):
        model = self._pharmarag_skill_model()
        actions, _, _ = _normalise_actions({
            "actions": [{
                "operation": "pharmarag_skill",
                "skill": "ask",
                "target": "Question",
                "arguments": {"question": "Explain the mechanism of action of metformin."},
            }],
        }, model)
        self.assertEqual(actions[0]["skill"], "ask")
        self.assertEqual(actions[0]["arguments"]["question"], "Explain the mechanism of action of metformin.")

    def test_go_to_skill_requires_visible_same_origin_link(self):
        model = self._pharmarag_skill_model()
        actions, _, _ = _normalise_actions({
            "actions": [{
                "operation": "pharmarag_skill",
                "skill": "go_to",
                "target": "Query",
                "arguments": {"section": "Query"},
            }],
        }, model)
        self.assertEqual(actions[0]["skill"], "go_to")
        model["elements"][-1]["state"]["same_origin_link"] = False
        with self.assertRaisesRegex(ValueError, "same-origin"):
            _normalise_actions({
                "actions": [{
                    "operation": "pharmarag_skill",
                    "skill": "go_to",
                    "target": "Query",
                    "arguments": {"section": "Query"},
                }],
            }, model)

    def test_logged_out_access_denied_and_loading_states_block_actions(self):
        for page_state in ("logged_out", "access_denied", "loading"):
            model = {**self.model, "app_context": {
                "application": "PharmaRAG",
                "page_state": page_state,
            }}
            with self.subTest(page_state=page_state):
                with self.assertRaisesRegex(ValueError, page_state):
                    _normalise_actions({
                        "actions": [{
                            "operation": "click",
                            "target": "Submit",
                        }],
                    }, model)

    def test_unpopulated_strategy_select_blocks_select_option(self):
        model = {**self.model, "app_context": {
            "application": "PharmaRAG",
            "page_state": "selects_not_populated",
        }}
        with self.assertRaisesRegex(ValueError, "options are not populated"):
            _normalise_actions({
                "actions": [{
                    "operation": "select_option",
                    "target": "Retrieval strategy",
                    "value": "Hybrid",
                }],
            }, model)


if __name__ == "__main__":
    unittest.main()
