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
