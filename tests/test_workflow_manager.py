import unittest
from datetime import datetime, timedelta, timezone

from wave_app.workflow_manager import ScreenTransitionManager


class ScreenTransitionManagerTests(unittest.TestCase):
    def make_model(self, captured_at=None, include_continue=True):
        captured_at = captured_at or datetime.now(timezone.utc).isoformat()
        elements = [
            {
                "id": "screen_0000", "role": "input", "text": "Email",
                "bounds": {"x": 100, "y": 120, "width": 300, "height": 32},
                "confidence": 1.0, "actionable": True, "relationships": [],
                "evidence": [{"id": "uia_000", "source": "uia", "text": "Email", "confidence": 1.0}],
            }
        ]
        if include_continue:
            elements.append({
                "id": "screen_0001", "role": "interactive_control", "text": "Continue",
                "bounds": {"x": 100, "y": 180, "width": 120, "height": 36},
                "confidence": 1.0, "actionable": True, "relationships": [],
                "evidence": [{"id": "uia_001", "source": "uia", "text": "Continue", "confidence": 1.0}],
            })
        return {
            "schema": {"name": "wave.screen_model", "version": "1.1"},
            "capture": {
                "captured_at": captured_at,
                "active_window": "Example App",
                "screen": {"width": 1000, "height": 800},
            },
            "interpretation": {"screen_kind": "form"},
            "elements": elements,
        }

    def test_replans_next_action_from_a_fresh_changed_screen(self):
        manager = ScreenTransitionManager()
        first = self.make_model()
        state = manager.start("type into Email then click Continue", first)
        self.assertEqual(state["status"], "awaiting_user_action")
        self.assertEqual(state["current_plan"]["steps"][0]["target_element_id"], "screen_0000")

        manager.confirm_step_completed()
        later = datetime.now(timezone.utc) + timedelta(seconds=1)
        second = self.make_model(later.isoformat())
        second["capture"]["active_window"] = "Example App - Next Page"
        second["elements"] = [{
            "id": "screen_1000", "role": "interactive_control", "text": "Continue",
            "bounds": {"x": 400, "y": 300, "width": 130, "height": 40},
            "confidence": 1.0, "actionable": True, "relationships": [],
            "evidence": [{"id": "uia_100", "source": "uia", "text": "Continue", "confidence": 1.0}],
        }]
        state = manager.on_fresh_screen(second)
        self.assertEqual(state["status"], "awaiting_user_action")
        self.assertEqual(state["current_action_index"], 1)
        self.assertEqual(state["current_plan"]["steps"][0]["target_element_id"], "screen_1000")
        self.assertTrue(state["screen_change_detected"])
        self.assertEqual(state["current_plan"]["steps"][0]["depends_on"], [1])

    def test_user_can_choose_between_duplicate_visible_click_targets(self):
        manager = ScreenTransitionManager()
        model = self.make_model()
        model["elements"].extend([
            {
                "id": "screen_0002", "role": "interactive_control", "text": "Sign In",
                "bounds": {"x": 120, "y": 140, "width": 120, "height": 36},
                "confidence": 1.0, "actionable": True, "sources": ["uia"],
                "relationships": [],
                "evidence": [{"id": "uia_002", "source": "uia", "text": "Sign In"}],
            },
            {
                "id": "screen_0003", "role": "interactive_control", "text": "Sign In",
                "bounds": {"x": 120, "y": 520, "width": 120, "height": 36},
                "confidence": 1.0, "actionable": True, "sources": ["uia"],
                "relationships": [],
                "evidence": [{"id": "uia_003", "source": "uia", "text": "Sign In"}],
            },
        ])
        state = manager.start("click Sign In", model)
        self.assertEqual(state["status"], "blocked")
        self.assertEqual(len(state["current_plan"]["target_candidates"]), 2)

        state = manager.select_candidate(1)
        self.assertEqual(state["status"], "awaiting_user_action")
        step = state["current_plan"]["steps"][0]
        self.assertEqual(step["target_element_id"], "screen_0003")
        self.assertEqual(step["operation"], "select_control")
        self.assertTrue(state["current_plan"]["selected_candidate_by_user"])

    def test_stale_capture_does_not_advance_workflow(self):
        manager = ScreenTransitionManager()
        first = self.make_model()
        manager.start("type into Email then click Continue", first)
        manager.confirm_step_completed()
        state = manager.on_fresh_screen(first)
        self.assertEqual(state["status"], "awaiting_fresh_scan")
        self.assertEqual(state["current_action_index"], 0)
        self.assertTrue(state["blockers"])

    def test_missing_next_target_is_retried_automatically(self):
        manager = ScreenTransitionManager()
        first = self.make_model()
        manager.start("type into Email then click Continue", first)
        manager.confirm_step_completed()
        later = self.make_model((datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat(), include_continue=False)
        state = manager.on_fresh_screen(later)
        self.assertEqual(state["status"], "awaiting_fresh_scan")
        self.assertEqual(state["current_action_index"], 1)
        self.assertEqual(state["automatic_target_retries"], 1)

        retry = self.make_model((datetime.now(timezone.utc) + timedelta(seconds=2)).isoformat())
        state = manager.on_fresh_screen(retry)
        self.assertEqual(state["status"], "awaiting_user_action")
        self.assertEqual(state["current_plan"]["steps"][0]["target_label"], "Continue")

    def test_initial_missing_target_gets_two_automatic_retries_then_blocks(self):
        manager = ScreenTransitionManager()
        first = self.make_model(include_continue=False)
        state = manager.start("click Sign Out", first)
        self.assertEqual(state["status"], "awaiting_fresh_scan")
        self.assertEqual(state["automatic_target_retries"], 1)

        second = self.make_model((datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat(), include_continue=False)
        state = manager.on_fresh_screen(second)
        self.assertEqual(state["status"], "awaiting_fresh_scan")
        self.assertEqual(state["automatic_target_retries"], 2)

        third = self.make_model((datetime.now(timezone.utc) + timedelta(seconds=2)).isoformat(), include_continue=False)
        state = manager.on_fresh_screen(third)
        self.assertEqual(state["status"], "blocked")
        self.assertEqual(state["automatic_target_retries"], 2)
        self.assertTrue(any("not found" in item for item in state["blockers"]))

    def test_wave_executed_step_is_recorded_as_executed_not_manual(self):
        manager = ScreenTransitionManager()
        first = self.make_model()
        state = manager.start("click Continue", first)
        self.assertEqual(state["status"], "awaiting_user_action")

        execution_result = {
            "executed": True,
            "operation": "select_control",
            "target_label": "Continue",
            "click_position": {"x": 160, "y": 198},
        }
        state = manager.record_step_executed(execution_result)
        self.assertTrue(state["awaiting_fresh_scan"])
        self.assertTrue(state["completed_steps"][0]["execution_by_wave"])
        self.assertEqual(
            state["completed_steps"][0]["execution_result"]["click_position"],
            {"x": 160, "y": 198},
        )

        later = self.make_model(
            (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat()
        )
        state = manager.on_fresh_screen(later)
        self.assertEqual(state["status"], "completed")
        self.assertTrue(state["completed_steps"][0]["execution_by_wave"])

    def test_workflow_finishes_after_last_confirmed_step_and_fresh_scan(self):
        manager = ScreenTransitionManager()
        first = self.make_model()
        manager.start("type into Email", first)
        manager.confirm_step_completed()
        later = self.make_model((datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat())
        state = manager.on_fresh_screen(later)
        self.assertEqual(state["status"], "completed")
        self.assertEqual(state["completed_action_count"], 1)

    def test_langgraph_trace_is_retained_in_workflow_state(self):
        manager = ScreenTransitionManager()
        manager.set_agent_graph_trace({
            "framework": "langgraph",
            "trace": [{"node": "observe", "status": "ok"}],
            "grounded": True,
        })
        state = manager.to_dict()
        self.assertEqual(state["agent_graph"]["framework"], "langgraph")
        self.assertTrue(state["agent_graph"]["grounded"])
        self.assertEqual(state["agent_graph"]["trace"][0]["node"], "observe")

    def test_cancel_stops_the_workflow(self):
        manager = ScreenTransitionManager()
        manager.start("type into Email then click Continue", self.make_model())
        state = manager.cancel()
        self.assertEqual(state["status"], "cancelled")
        self.assertFalse(state["awaiting_fresh_scan"])

    def test_open_folder_instruction_survives_workflow_replanning(self):
        manager = ScreenTransitionManager()
        model = self.make_model()
        model["elements"].append({
            "id": "screen_dsp_folder", "role": "interactive_control",
            "text": "DSP",
            "bounds": {"x": 220, "y": 260, "width": 180, "height": 28},
            "confidence": 1.0, "actionable": True, "relationships": [],
            "evidence": [{"id": "uia_dsp", "source": "uia", "text": "DSP"}],
        })
        state = manager.start("open folder DSP", model)
        self.assertEqual(state["status"], "awaiting_user_action")
        self.assertEqual(state["current_plan"]["steps"][0]["target_label"], "DSP")
        self.assertEqual(state["current_plan"]["steps"][0]["operation"], "double_click")

    def test_click_twice_instruction_survives_workflow_replanning(self):
        manager = ScreenTransitionManager()
        model = self.make_model()
        model["elements"].append({
            "id": "screen_dsp_folder", "role": "interactive_control", "text": "DSP",
            "bounds": {"x": 220, "y": 260, "width": 180, "height": 28},
            "confidence": 1.0, "actionable": True, "relationships": [],
            "evidence": [{"id": "uia_dsp", "source": "uia", "text": "DSP"}],
        })
        state = manager.start("click DSP twice", model)
        self.assertEqual(state["status"], "awaiting_user_action")
        self.assertEqual(state["current_plan"]["steps"][0]["operation"], "double_click")

    def test_semantic_type_text_action_is_grounded_to_input_and_preserves_value(self):
        manager = ScreenTransitionManager()
        actions = [{
            "verb": "type", "target_phrase": "Email", "operation": "type_text",
            "required_role": "input", "text_value": "aadit@example.com",
            "description": "Enter the user's email address",
            "expected_outcome": "The email is visible in the field",
        }]
        state = manager.start(
            "Fill in the email address", self.make_model(),
            actions=actions, goal_summary="Complete the email form",
            plan_source="groq_vision",
        )
        self.assertEqual(state["status"], "awaiting_user_action")
        step = state["current_plan"]["steps"][0]
        self.assertEqual(step["operation"], "type_text")
        self.assertEqual(step["target_label"], "Email")
        self.assertEqual(step["text_value"], "aadit@example.com")
        self.assertEqual(state["plan_source"], "groq_vision")

    def test_semantic_key_action_does_not_require_a_fake_screen_target(self):
        manager = ScreenTransitionManager()
        actions = [{
            "verb": "press", "target_phrase": "", "operation": "press_key",
            "required_role": "any", "key": "CTRL+L",
            "description": "Focus the browser address bar",
        }]
        state = manager.start(
            "Navigate to a website", self.make_model(),
            actions=actions, goal_summary="Open a website",
        )
        self.assertEqual(state["status"], "awaiting_user_action")
        step = state["current_plan"]["steps"][0]
        self.assertEqual(step["operation"], "press_key")
        self.assertEqual(step["key"], "CTRL+L")
        self.assertEqual(step["target_element_id"], "")
        self.assertIn("created_at", state["current_plan"])
        self.assertIn("screen_capture", state["current_plan"])
        self.assertFalse(state["current_plan"]["policy"]["targets_must_exist_in_screen_model"])

    def test_semantic_scroll_action_is_bounded_and_requires_approval(self):
        manager = ScreenTransitionManager()
        actions = [{
            "verb": "scroll", "target_phrase": "", "operation": "scroll",
            "required_role": "any", "direction": "down", "amount": 4,
            "description": "Scroll down to the next section",
        }]
        state = manager.start(
            "Find the next section", self.make_model(),
            actions=actions, goal_summary="Find the next section",
        )
        self.assertEqual(state["status"], "awaiting_user_action")
        step = state["current_plan"]["steps"][0]
        self.assertEqual(step["operation"], "scroll")
        self.assertEqual(step["direction"], "down")
        self.assertEqual(step["amount"], 4)

    def test_adaptive_replan_replaces_only_unfinished_actions(self):
        manager = ScreenTransitionManager()
        first = self.make_model()
        initial_actions = [
            {
                "verb": "click", "target_phrase": "Continue", "operation": "click",
                "required_role": "any", "description": "Continue to the next page",
            },
            {
                "verb": "press", "target_phrase": "", "operation": "press_key",
                "required_role": "any", "key": "CTRL+L",
                "description": "Focus the address bar",
            },
        ]
        manager.start("Complete the task then navigate", first, actions=initial_actions)
        manager.record_step_executed({
            "executed": True, "operation": "select_control",
            "target_label": "Continue", "mouse_click_count": 1,
        })
        revised_remaining = [{
            "verb": "scroll", "target_phrase": "", "operation": "scroll",
            "required_role": "any", "direction": "down", "amount": 2,
            "description": "Scroll to the next section",
        }]
        manager.replace_remaining_actions(
            revised_remaining, goal_summary="Revised goal summary",
            plan_source="groq_vision",
        )
        later = self.make_model(
            (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat()
        )
        state = manager.on_fresh_screen(later)
        self.assertEqual(state["status"], "awaiting_user_action")
        self.assertEqual(state["current_action_index"], 1)
        self.assertEqual(state["action_count"], 2)
        self.assertEqual(state["current_plan"]["steps"][0]["operation"], "scroll")
        self.assertEqual(state["goal_summary"], "Revised goal summary")
        self.assertEqual(state["plan_source"], "groq_vision")

    def test_blocked_target_can_be_replaced_with_a_new_current_screen_action(self):
        manager = ScreenTransitionManager()
        first = self.make_model()
        state = manager.start(
            "Open the requested settings",
            first,
            actions=[{
                "verb": "click", "target_phrase": "Missing settings label",
                "operation": "click", "required_role": "any",
                "description": "Open the settings section",
            }],
        )
        self.assertEqual(state["status"], "awaiting_fresh_scan")

        second = self.make_model((datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat())
        state = manager.on_fresh_screen(second)
        self.assertEqual(state["status"], "awaiting_fresh_scan")

        third = self.make_model((datetime.now(timezone.utc) + timedelta(seconds=2)).isoformat())
        state = manager.on_fresh_screen(third)
        self.assertEqual(state["status"], "blocked")

        state = manager.replace_current_action(
            [{
                "verb": "click", "target_phrase": "Continue",
                "operation": "click", "required_role": "any",
                "description": "Use the currently visible Continue control",
            }],
            third,
            goal_summary="Continue using the control visible now",
            plan_source="groq_vision",
        )
        self.assertEqual(state["status"], "awaiting_user_action")
        self.assertEqual(state["current_action_index"], 0)
        self.assertEqual(state["current_plan"]["steps"][0]["target_label"], "Continue")
        self.assertEqual(state["plan_source"], "groq_vision")

    def test_same_missing_target_is_not_replanned_forever_on_unchanged_screen(self):
        manager = ScreenTransitionManager()
        first = self.make_model()
        missing = {
            "verb": "click", "target_phrase": "Untitled - Notepad",
            "operation": "click", "required_role": "any",
            "description": "Do not click the window title",
        }
        manager.start("Type hello into Notepad", first, actions=[missing])
        second = self.make_model((datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat())
        manager.on_fresh_screen(second)
        third = self.make_model((datetime.now(timezone.utc) + timedelta(seconds=2)).isoformat())
        manager.on_fresh_screen(third)
        fourth = self.make_model((datetime.now(timezone.utc) + timedelta(seconds=3)).isoformat())
        state = manager.on_fresh_screen(fourth)
        self.assertEqual(state["status"], "blocked")

        state = manager.replace_current_action(
            [dict(missing)], fourth,
            goal_summary="Try the same target again",
            plan_source="groq_vision",
        )
        self.assertEqual(state["status"], "blocked")
        self.assertIn("repeated the same unresolved target", state["blockers"][0])

    def test_blocked_current_action_can_be_marked_complete_without_execution(self):
        manager = ScreenTransitionManager()
        first = self.make_model()
        state = manager.start(
            "Open the requested settings",
            first,
            actions=[{
                "verb": "click", "target_phrase": "Missing settings label",
                "operation": "click", "required_role": "any",
                "description": "Open the settings section",
            }],
        )
        second = self.make_model((datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat())
        manager.on_fresh_screen(second)
        third = self.make_model((datetime.now(timezone.utc) + timedelta(seconds=2)).isoformat())
        state = manager.on_fresh_screen(third)
        self.assertEqual(state["status"], "blocked")

        state = manager.replace_current_action(
            [], third, goal_summary="The requested change is already visible",
            plan_source="groq_vision", goal_complete=True,
        )
        self.assertEqual(state["status"], "completed")
        self.assertEqual(state["action_count"], 0)
        self.assertEqual(state["current_plan"], None)

    def test_adaptive_replan_can_mark_goal_complete(self):
        manager = ScreenTransitionManager()
        first = self.make_model()
        manager.start("Click Continue", first)
        manager.record_step_executed({
            "executed": True, "operation": "select_control",
            "target_label": "Continue", "mouse_click_count": 1,
        })
        manager.replace_remaining_actions(
            [], goal_summary="The requested task is complete",
            plan_source="groq_vision",
        )
        later = self.make_model(
            (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat()
        )
        state = manager.on_fresh_screen(later)
        self.assertEqual(state["status"], "completed")
        self.assertEqual(state["action_count"], 1)


    def test_high_level_pharmarag_skill_becomes_one_grounded_step(self):
        manager = ScreenTransitionManager()
        model = self.make_model(include_continue=False)
        model["app_context"] = {
            "application": "PharmaRAG",
            "page": "query",
            "page_state": "ready",
        }
        model["elements"].append({
            "id": "screen_query_nav",
            "role": "interactive_control",
            "element_type": "hyperlink",
            "text": "Query",
            "bounds": {"x": 20, "y": 40, "width": 100, "height": 30},
            "confidence": 1.0,
            "actionable": True,
            "sources": ["dom"],
            "state": {"same_origin_link": True},
            "relationships": [],
            "evidence": [{"id": "dom_query_nav", "source": "dom", "text": "Query"}],
        })
        action = {
            "operation": "pharmarag_skill",
            "skill": "go_to",
            "arguments": {"section": "Query"},
            "target": "Query",
            "target_phrase": "Query",
            "verb": "run PharmaRAG go_to",
            "required_role": "interactive_control",
            "target_kind": "interactive_control",
            "text_value": "",
            "option_label": "",
            "key": "",
            "direction": "",
            "amount": 0,
            "description": "Navigate to Query",
            "expected_outcome": "Query page is visible",
        }
        state = manager.start("navigate to Query", model, actions=[action], plan_source="gemini_vision")
        step = state["current_plan"]["steps"][0]
        self.assertEqual(step["operation"], "pharmarag_skill")
        self.assertEqual(step["skill"], "go_to")
        self.assertEqual(step["target_element_id"], "screen_query_nav")
        self.assertEqual(step["arguments"], {"section": "Query"})

    def test_high_level_pharmarag_strategy_skill_grounds_to_native_select(self):
        manager = ScreenTransitionManager()
        model = self.make_model(include_continue=False)
        model["app_context"] = {
            "application": "PharmaRAG",
            "page": "query",
            "page_state": "ready",
        }
        model["elements"].extend([
            {
                "id": "screen_retrieval",
                "role": "input",
                "element_type": "combobox",
                "text": "Retrieval strategy",
                "bounds": {"x": 100, "y": 100, "width": 200, "height": 30},
                "confidence": 1.0,
                "actionable": True,
                "sources": ["dom"],
                "state": {"implemented_option_labels": ["Hybrid"]},
                "relationships": [],
                "evidence": [{"id": "dom_retrieval", "source": "dom", "text": "Retrieval strategy"}],
            },
            {
                "id": "screen_reranking",
                "role": "input",
                "element_type": "combobox",
                "text": "Reranking strategy",
                "bounds": {"x": 100, "y": 150, "width": 200, "height": 30},
                "confidence": 1.0,
                "actionable": True,
                "sources": ["dom"],
                "state": {"implemented_option_labels": ["None"]},
                "relationships": [],
                "evidence": [{"id": "dom_reranking", "source": "dom", "text": "Reranking strategy"}],
            },
        ])
        action = {
            "operation": "pharmarag_skill",
            "skill": "set_strategies",
            "arguments": {"retrieval": "Hybrid", "reranking": "None"},
            "target": "Retrieval strategy",
            "target_phrase": "Retrieval strategy",
            "verb": "run PharmaRAG set_strategies",
            "required_role": "input",
            "target_kind": "input",
            "text_value": "",
            "option_label": "",
            "key": "",
            "direction": "",
            "amount": 0,
            "description": "Set PharmaRAG strategies",
            "expected_outcome": "Both selected strategies match the requested labels",
        }
        state = manager.start("set PharmaRAG strategies", model, actions=[action], plan_source="gemini_vision")
        step = state["current_plan"]["steps"][0]
        self.assertEqual(step["operation"], "pharmarag_skill")
        self.assertEqual(step["skill"], "set_strategies")
        self.assertEqual(step["target_element_id"], "screen_retrieval")
        self.assertEqual(step["arguments"], {"retrieval": "Hybrid", "reranking": "None"})

    def test_high_level_pharmarag_ask_skill_grounds_to_question_input(self):
        manager = ScreenTransitionManager()
        model = self.make_model(include_continue=False)
        model["app_context"] = {
            "application": "PharmaRAG",
            "page": "query",
            "page_state": "ready",
        }
        model["elements"].extend([
            {
                "id": "screen_question",
                "role": "input",
                "element_type": "edit",
                "text": "Question",
                "bounds": {"x": 100, "y": 100, "width": 400, "height": 60},
                "confidence": 1.0,
                "actionable": True,
                "sources": ["dom"],
                "state": {"input_type": "text"},
                "relationships": [],
                "evidence": [{"id": "dom_question", "source": "dom", "text": "Question"}],
            },
            {
                "id": "screen_ask",
                "role": "interactive_control",
                "element_type": "button",
                "text": "Ask",
                "bounds": {"x": 100, "y": 180, "width": 100, "height": 30},
                "confidence": 1.0,
                "actionable": True,
                "sources": ["dom"],
                "state": {},
                "relationships": [],
                "evidence": [{"id": "dom_ask", "source": "dom", "text": "Ask"}],
            },
        ])
        action = {
            "operation": "pharmarag_skill",
            "skill": "ask",
            "arguments": {"question": "Explain metformin."},
            "target": "Question",
            "target_phrase": "Question",
            "verb": "run PharmaRAG ask",
            "required_role": "input",
            "target_kind": "input",
            "text_value": "",
            "option_label": "",
            "key": "",
            "direction": "",
            "amount": 0,
            "description": "Ask PharmaRAG",
            "expected_outcome": "The answer and sources are visible",
        }
        state = manager.start("ask PharmaRAG", model, actions=[action], plan_source="gemini_vision")
        step = state["current_plan"]["steps"][0]
        self.assertEqual(step["operation"], "pharmarag_skill")
        self.assertEqual(step["skill"], "ask")
        self.assertEqual(step["target_element_id"], "screen_question")
        self.assertEqual(step["arguments"], {"question": "Explain metformin."})

    def test_trace_records_observation_decision_authorization_and_result(self):
        manager = ScreenTransitionManager()
        state = manager.start("click Continue", self.make_model())
        self.assertEqual(
            [item["event"] for item in state["trace"][:3]],
            ["task_started", "observation", "decision"],
        )
        manager.authorize_current_step("policy")
        state = manager.to_dict()
        step = state["current_plan"]["steps"][0]
        self.assertFalse(step["requires_user_approval"])
        self.assertFalse(state["current_plan"]["approval"]["required"])
        self.assertEqual(state["current_plan"]["approval"]["authorization_source"], "policy")
        manager.record_step_executed({
            "executed": True,
            "operation": "click",
            "verified": False,
            "postcondition": "action_dispatched",
        })
        state = manager.to_dict()
        self.assertEqual(state["trace"][-1]["event"], "result")
        self.assertTrue(state["current_plan"]["approval"]["execution_performed"])

    def test_initial_workflow_is_capped_at_thirty_steps(self):
        manager = ScreenTransitionManager()
        model = self.make_model()
        actions = [{
            "operation": "click",
            "target": "Continue",
            "target_phrase": "Continue",
            "verb": "click",
            "required_role": "any",
            "position_hint": "",
            "target_kind": "",
            "text_value": "",
        } for _ in range(35)]
        state = manager.start("complete a long task", model, actions=actions)
        self.assertEqual(state["action_count"], 30)
        self.assertIn("hard limit", state["plan_warning"].casefold())


if __name__ == "__main__":
    unittest.main()
