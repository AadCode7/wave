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

    def test_windows_tool_action_is_planned_for_approval_with_args(self):
        manager = ScreenTransitionManager()
        action = {"operation": "windows_tool", "tool_id": "create_folder",
                  "tool_args": {"path": "C:/Downloads", "name": "WAVE"},
                  "description": "Create WAVE folder", "expected_outcome": "Folder created"}
        state = manager.start("create folder WAVE", self.make_model(), actions=[action])
        self.assertEqual(state["status"], "awaiting_user_action")
        step = state["current_plan"]["steps"][0]
        self.assertEqual(step["operation"], "windows_tool")
        self.assertEqual(step["tool_id"], "create_folder")
        self.assertEqual(step["tool_args"]["name"], "WAVE")
        self.assertTrue(step["requires_user_approval"])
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

    def test_right_click_operation_survives_workflow_instruction_reconstruction(self):
        manager = ScreenTransitionManager()
        instruction = manager._action_instruction({
            "verb": "click",
            "operation": "right_click",
            "target_phrase": "Continue",
        })
        self.assertEqual(instruction, "right click Continue")
        state = manager.start("right click Continue", self.make_model())
        self.assertEqual(state["status"], "awaiting_user_action")
        self.assertEqual(state["current_plan"]["steps"][0]["operation"], "right_click")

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

    def test_same_capture_timestamp_does_not_block_next_scan_event(self):
        manager = ScreenTransitionManager()
        first = self.make_model()
        manager.start("type into Email then click Continue", first)
        manager.confirm_step_completed()
        state = manager.on_fresh_screen(first)
        self.assertEqual(state["status"], "awaiting_user_action")
        self.assertEqual(state["current_action_index"], 1)
        self.assertEqual(state["current_plan"]["steps"][0]["target_label"], "Continue")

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


    def test_named_app_coordinate_typing_is_ready_without_editable_input_inventory(self):
        manager = ScreenTransitionManager()
        model = self.make_model()
        model["capture"]["application_windows"] = [
            {
                "title": "Untitled - Notepad",
                "foreground": False,
                "bounds": {"x": 0, "y": 0, "width": 960, "height": 540},
                "client_bounds": {"x": 8, "y": 38, "width": 944, "height": 494},
            }
        ]
        state = manager.start(
            "Type hello into Notepad",
            model,
            actions=[{
                "verb": "type", "target_phrase": "Untitled - Notepad",
                "target_window_title": "Untitled - Notepad",
                "operation": "app_profile_type", "required_role": "application_window",
                "text_value": "hello", "coordinate_profile": "app_default",
                "description": "Click the app profile point and type",
            }],
        )
        self.assertEqual(state["status"], "awaiting_user_action")
        step = state["current_plan"]["steps"][0]
        self.assertEqual(step["operation"], "app_profile_type")
        self.assertEqual(step["target_window_title"], "Untitled - Notepad")
        self.assertEqual(step["text_value"], "hello")
        self.assertEqual(step["target_bounds"], {"x": 472, "y": 277, "width": 16, "height": 16})


    def test_explicit_two_line_sequence_uses_fresh_screen_and_skips_semantic_substitution(self):
        manager = ScreenTransitionManager()
        first = self.make_model()
        first["elements"] = [{
            "id": "pipeline",
            "role": "text",
            "text": "Pipeline Trace",
            "bounds": {"x": 200, "y": 220, "width": 150, "height": 26},
            "confidence": 0.99,
            "actionable": False,
            "relationships": [],
            "evidence": [{"id": "ocr_pipeline", "source": "ocr", "text": "Pipeline Trace"}],
        }]
        actions = [
            {
                "verb": "click", "target_phrase": "Pipeline Trace",
                "operation": "click", "require_exact_target": True,
                "description": "Step 1: Click on Pipeline Trace",
            },
            {
                "verb": "click", "target_phrase": "Sign out",
                "operation": "click", "require_exact_target": True,
                "description": "Step 2: Click on Sign out",
            },
        ]
        state = manager.start(
            "Click on Pipeline Trace\nClick on Sign out",
            first,
            actions=actions,
            goal_summary="Execute 2 user-listed steps in order",
            plan_source="explicit_multiline",
            replan_after_each_step=False,
        )
        self.assertEqual(state["status"], "awaiting_user_action")
        self.assertEqual(state["action_count"], 2)
        self.assertEqual(state["current_plan"]["steps"][0]["target_label"], "Pipeline Trace")
        self.assertFalse(manager.should_replan_after_fresh_capture)

        manager.record_step_executed({
            "executed": True, "operation": "click_text",
            "target_label": "Pipeline Trace", "mouse_click_count": 1,
        })
        self.assertFalse(manager.should_replan_after_fresh_capture)

        second = self.make_model(
            (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat()
        )
        second["elements"] = [{
            "id": "sign_out",
            "role": "text",
            "text": "Sign out",
            "bounds": {"x": 840, "y": 60, "width": 90, "height": 24},
            "confidence": 0.99,
            "actionable": False,
            "relationships": [],
            "evidence": [{"id": "ocr_sign_out", "source": "ocr", "text": "Sign out"}],
        }]
        state = manager.on_fresh_screen(second)
        self.assertEqual(state["status"], "awaiting_user_action")
        self.assertEqual(state["current_action_index"], 1)
        self.assertEqual(state["current_plan"]["steps"][0]["target_label"], "Sign out")
        self.assertEqual(state["current_plan"]["steps"][0]["target_element_id"], "sign_out")

        manager.record_step_executed({
            "executed": True, "operation": "click_text",
            "target_label": "Sign out", "mouse_click_count": 1,
        })
        final_screen = self.make_model(
            (datetime.now(timezone.utc) + timedelta(seconds=2)).isoformat()
        )
        state = manager.on_fresh_screen(final_screen)
        self.assertEqual(state["status"], "completed")
        self.assertEqual(state["completed_action_count"], 2)



if __name__ == "__main__":
    unittest.main()
