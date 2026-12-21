import unittest
from datetime import datetime, timedelta, timezone

from wave_app.task_planner import build_task_plan, _parse_actions


class TaskPlannerTests(unittest.TestCase):
    def make_model(self, captured_at=None):
        captured_at = captured_at or datetime.now(timezone.utc).isoformat()
        return {
            "schema": {"name": "wave.screen_model", "version": "1.1"},
            "capture": {"captured_at": captured_at, "active_window": "Example App", "screen": {"width": 1000, "height": 800}},
            "interpretation": {"screen_kind": "form"},
            "elements": [
                {
                    "id": "screen_0000", "role": "input", "text": "Email",
                    "bounds": {"x": 100, "y": 120, "width": 300, "height": 32},
                    "confidence": 1.0, "actionable": True, "relationships": [],
                    "evidence": [{"id": "uia_000", "source": "uia", "text": "Email", "confidence": 1.0}],
                },
                {
                    "id": "screen_0001", "role": "interactive_control", "text": "Continue",
                    "bounds": {"x": 100, "y": 180, "width": 120, "height": 36},
                    "confidence": 1.0, "actionable": True, "relationships": [],
                    "evidence": [{"id": "uia_001", "source": "uia", "text": "Continue", "confidence": 1.0}],
                },
                {
                    "id": "screen_0002", "role": "interactive_control", "text": "Cancel",
                    "bounds": {"x": 250, "y": 180, "width": 120, "height": 36},
                    "confidence": 1.0, "actionable": True, "relationships": [],
                    "evidence": [{"id": "uia_002", "source": "uia", "text": "Cancel", "confidence": 1.0}],
                },
            ],
        }

    def test_notepad_canvas_is_a_valid_semantic_typing_target(self):
        model = self.make_model()
        model["elements"] = [{
            "id": "notepad_canvas",
            "role": "input",
            "element_type": "document_canvas",
            "text": "Notepad document canvas",
            "bounds": {"x": 126, "y": 178, "width": 1188, "height": 756},
            "confidence": 0.92,
            "actionable": True,
            "relationships": [],
            "evidence": [{
                "id": "profile_notepad_document_canvas",
                "source": "app_profile",
                "text": "Notepad document canvas",
                "confidence": 0.92,
            }],
        }]
        plan = build_task_plan(
            "type into Notepad document canvas with hello typing test", model
        )
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["steps"][0]["operation"], "type_text")
        self.assertEqual(plan["steps"][0]["target_element_id"], "notepad_canvas")
        self.assertEqual(plan["steps"][0]["text_value"], "hello typing test")

    def test_exact_control_target_is_grounded_and_requires_approval(self):
        model = self.make_model()
        plan = build_task_plan("click Continue", model)
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["steps"][0]["target_element_id"], "screen_0001")
        self.assertEqual(plan["steps"][0]["target_bounds"], model["elements"][1]["bounds"])
        self.assertTrue(plan["approval"]["required"])
        self.assertFalse(plan["approval"]["granted"])
        self.assertFalse(plan["approval"]["execution_performed"])

    def test_right_click_targets_only_actionable_control(self):
        plan = build_task_plan("right click Continue", self.make_model())
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["steps"][0]["operation"], "right_click")
        self.assertEqual(plan["steps"][0]["target_element_id"], "screen_0001")

    def test_open_folder_suffix_is_parsed_as_double_click(self):
        model = self.make_model()
        model["elements"] = [{
            "id": "dsp_folder",
            "role": "interactive_control",
            "element_type": "listitem",
            "text": "DSP",
            "bounds": {"x": 120, "y": 140, "width": 90, "height": 80},
            "confidence": 1.0,
            "actionable": True,
            "relationships": [],
            "evidence": [{"id": "uia_dsp", "source": "uia", "text": "DSP", "confidence": 1.0}],
        }]
        plan = build_task_plan("open DSP folder", model)
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["steps"][0]["operation"], "double_click")
        self.assertEqual(plan["steps"][0]["target_element_id"], "dsp_folder")

    def test_scroll_command_is_parsed_without_a_target(self):
        action = _parse_actions("scroll down by 4")[0]
        self.assertEqual(action["operation"], "scroll")
        self.assertEqual(action["target_phrase"], "")
        self.assertEqual(action["direction"], "down")
        self.assertEqual(action["amount"], "4")

    def test_input_task_only_targets_input_role(self):
        plan = build_task_plan("type into Email", self.make_model())
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["steps"][0]["operation"], "focus_input")
        self.assertEqual(plan["steps"][0]["target_element_id"], "screen_0000")

    def test_blank_uia_edit_is_a_grounded_editable_text_area(self):
        model = self.make_model()
        model["elements"] = [{
            "id": "screen_blank_edit", "role": "input", "element_type": "edit", "text": "",
            "bounds": {"x": 120, "y": 100, "width": 700, "height": 500},
            "confidence": 1.0, "actionable": True, "relationships": [],
            "evidence": [{"id": "uia_blank", "source": "uia", "text": "", "confidence": 1.0}],
        }]
        plan = build_task_plan("type into Editable text area with hello typing test", model)
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["steps"][0]["target_element_id"], "screen_blank_edit")
        self.assertEqual(plan["steps"][0]["target_label"], "Editable text area")
        self.assertEqual(plan["steps"][0]["text_value"], "hello typing test")

    def test_multi_action_instruction_creates_ordered_dependent_steps(self):
        model = self.make_model()
        plan = build_task_plan("type into Email and then click Continue", model)
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["requested_action_count"], 2)
        self.assertEqual(plan["planned_action_count"], 2)
        self.assertEqual([step["target_element_id"] for step in plan["steps"]], [
            "screen_0000", "screen_0001"
        ])
        self.assertEqual(plan["steps"][0]["depends_on"], [])
        self.assertEqual(plan["steps"][1]["depends_on"], [1])
        self.assertEqual(plan["steps"][0]["operation"], "focus_input")
        self.assertEqual(plan["steps"][1]["operation"], "select_control")

    def test_multi_action_values_are_not_treated_as_target_labels(self):
        plan = build_task_plan(
            "fill Email with aadit@example.com and click Continue", self.make_model()
        )
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["steps"][0]["target_element_id"], "screen_0000")
        self.assertEqual(plan["steps"][0]["operation"], "type_text")
        self.assertEqual(plan["steps"][0]["text_value"], "aadit@example.com")
        self.assertNotIn("aadit", str(plan["target_candidates"]))

    def test_missing_second_target_keeps_only_grounded_prefix_and_blocks(self):
        model = self.make_model()
        plan = build_task_plan("click Continue then click Submit", model)
        self.assertEqual(plan["status"], "blocked")
        self.assertEqual(len(plan["steps"]), 1)
        self.assertEqual(plan["steps"][0]["target_element_id"], "screen_0001")
        self.assertIn("Submit", plan["blockers"][0])

    def test_exact_sign_in_label_beats_a_qualified_partial_match(self):
        model = self.make_model()
        model["elements"].extend([
            {
                "id": "screen_0003", "role": "interactive_control", "text": "Sign in",
                "bounds": {"x": 100, "y": 300, "width": 120, "height": 36},
                "confidence": 1.0, "actionable": True, "relationships": [],
                "evidence": [{"id": "uia_003", "source": "uia", "text": "Sign in", "confidence": 1.0}],
            },
            {
                "id": "screen_0004", "role": "interactive_control", "text": "Sign in with Google",
                "bounds": {"x": 250, "y": 300, "width": 180, "height": 36},
                "confidence": 1.0, "actionable": True, "relationships": [],
                "evidence": [{"id": "uia_004", "source": "uia", "text": "Sign in with Google", "confidence": 1.0}],
            },
        ])
        plan = build_task_plan("click Sign in Button", model)
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["steps"][0]["target_element_id"], "screen_0003")
        self.assertEqual(plan["target_candidates"][0]["label"], "Sign in")

    def test_same_physical_sign_in_control_is_not_counted_twice(self):
        model = self.make_model()
        model["elements"].extend([
            {
                "id": "screen_0003", "role": "interactive_control", "text": "Sign In",
                "bounds": {"x": 100, "y": 300, "width": 120, "height": 36},
                "confidence": 0.95, "actionable": True, "relationships": [],
                "evidence": [{"id": "uia_003", "source": "uia", "text": "Sign In", "confidence": 0.95}],
            },
            {
                "id": "screen_0004", "role": "interactive_control", "text": "Sign in",
                "bounds": {"x": 102, "y": 301, "width": 116, "height": 34},
                "confidence": 1.0, "actionable": True, "relationships": [],
                "evidence": [{"id": "uia_004", "source": "uia", "text": "Sign in", "confidence": 1.0}],
            },
        ])
        plan = build_task_plan("click Sign in Button", model)
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["steps"][0]["target_element_id"], "screen_0004")
        self.assertEqual(len(plan["target_candidates"]), 1)

    def test_exact_sign_in_control_wins_over_qualified_label_and_ocr_duplicate(self):
        model = self.make_model()
        model["elements"].extend([
            {
                "id": "screen_signin_button", "role": "interactive_control", "text": "Sign In",
                "bounds": {"x": 100, "y": 300, "width": 140, "height": 40},
                "confidence": 0.98, "actionable": True, "relationships": [],
                "evidence": [{"id": "uia_signin", "source": "uia", "text": "Sign In"}],
            },
            {
                "id": "screen_signin_ocr", "role": "text", "text": "Sign In",
                # OCR bounds only the left-aligned glyphs inside the button.
                "bounds": {"x": 112, "y": 312, "width": 48, "height": 18},
                "confidence": 0.96, "actionable": False, "sources": ["ocr"],
                "relationships": [],
                "evidence": [{"id": "ocr_signin", "source": "ocr", "text": "Sign In"}],
            },
            {
                "id": "screen_google_button", "role": "interactive_control",
                "text": "Sign In using Google",
                "bounds": {"x": 300, "y": 300, "width": 190, "height": 40},
                "confidence": 1.0, "actionable": True, "relationships": [],
                "evidence": [{"id": "uia_google", "source": "uia", "text": "Sign In using Google"}],
            },
        ])
        plan = build_task_plan("Click on Sign In", model)
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["steps"][0]["target_element_id"], "screen_signin_button")
        self.assertEqual(plan["steps"][0]["target_label"], "Sign In")
        self.assertEqual(plan["steps"][0]["operation"], "select_control")
        self.assertEqual(len(plan["target_candidates"]), 1)

    def test_top_qualifier_selects_topmost_matching_control(self):
        model = self.make_model()
        model["elements"].extend([
            {
                "id": "screen_0003", "role": "interactive_control", "text": "Sign In",
                "bounds": {"x": 120, "y": 140, "width": 120, "height": 36},
                "confidence": 1.0, "actionable": True, "relationships": [],
                "evidence": [{"id": "uia_003", "source": "uia", "text": "Sign In", "confidence": 1.0}],
            },
            {
                "id": "screen_0004", "role": "interactive_control", "text": "Sign In",
                "bounds": {"x": 120, "y": 520, "width": 120, "height": 36},
                "confidence": 1.0, "actionable": True, "relationships": [],
                "evidence": [{"id": "uia_004", "source": "uia", "text": "Sign In", "confidence": 1.0}],
            },
        ])
        plan = build_task_plan("click the top Sign In button", model)
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["steps"][0]["target_element_id"], "screen_0003")
        self.assertEqual(plan["steps"][0]["target_bounds"]["y"], 140)

    def test_separate_sign_in_controls_remain_ambiguous(self):
        model = self.make_model()
        model["elements"].extend([
            {
                "id": "screen_0003", "role": "interactive_control", "text": "Sign in",
                "bounds": {"x": 100, "y": 300, "width": 120, "height": 36},
                "confidence": 1.0, "actionable": True, "relationships": [],
                "evidence": [{"id": "uia_003", "source": "uia", "text": "Sign in", "confidence": 1.0}],
            },
            {
                "id": "screen_0004", "role": "interactive_control", "text": "Sign in",
                "bounds": {"x": 400, "y": 300, "width": 120, "height": 36},
                "confidence": 1.0, "actionable": True, "relationships": [],
                "evidence": [{"id": "uia_004", "source": "uia", "text": "Sign in", "confidence": 1.0}],
            },
        ])
        plan = build_task_plan("click Sign in Button", model)
        self.assertEqual(plan["status"], "needs_clarification")
        self.assertFalse(plan["steps"])
        self.assertEqual(len(plan["target_candidates"]), 2)

    def test_ocr_text_can_be_selected_as_a_coordinate_target(self):
        model = self.make_model()
        model["elements"].append({
            "id": "screen_ocr_0001", "role": "text", "text": "Privacy policy",
            "bounds": {"x": 420, "y": 650, "width": 118, "height": 22},
            "confidence": 0.92, "actionable": False, "sources": ["ocr"],
            "relationships": [],
            "evidence": [{
                "id": "ocr_001", "source": "ocr", "text": "Privacy policy",
                "confidence": 0.92,
            }],
        })
        plan = build_task_plan("click Privacy policy", model)
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["steps"][0]["operation"], "click_text")
        self.assertEqual(plan["steps"][0]["target_element_id"], "screen_ocr_0001")

    def test_actionable_uia_text_can_be_clicked(self):
        model = self.make_model()
        model["elements"].append({
            "id": "privacy_link", "role": "text", "element_type": "hyperlink",
            "text": "Privacy policy",
            "bounds": {"x": 420, "y": 650, "width": 118, "height": 22},
            "confidence": 1.0, "actionable": True, "sources": ["uia"],
            "relationships": [],
            "evidence": [{
                "id": "uia_privacy", "source": "uia", "text": "Privacy policy",
                "confidence": 1.0,
            }],
        })
        plan = build_task_plan("click Privacy policy", model)
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["steps"][0]["target_element_id"], "privacy_link")
        self.assertEqual(plan["steps"][0]["operation"], "click_text")

    def test_misspelled_button_descriptor_does_not_change_the_target(self):
        model = self.make_model()
        model["elements"].append({
            "id": "screen_0003", "role": "interactive_control", "text": "Sign In",
            "bounds": {"x": 120, "y": 140, "width": 120, "height": 36},
            "confidence": 1.0, "actionable": True, "relationships": [],
            "evidence": [{"id": "uia_003", "source": "uia", "text": "Sign In", "confidence": 1.0}],
        })
        plan = build_task_plan("click top 'Sign In' buttton", model)
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["steps"][0]["target_label"], "Sign In")

    def test_ambiguous_targets_require_clarification(self):
        model = self.make_model()
        model["elements"].append({
            "id": "screen_0003", "role": "interactive_control", "text": "Continue",
            "bounds": {"x": 400, "y": 180, "width": 120, "height": 36},
            "confidence": 1.0, "actionable": True, "relationships": [],
            "evidence": [{"id": "uia_continue_duplicate", "source": "uia", "text": "Continue"}],
        })
        plan = build_task_plan("click Continue", model)
        self.assertEqual(plan["status"], "needs_clarification")
        self.assertFalse(plan["steps"])

    def test_missing_target_is_blocked_without_fabricated_coordinates(self):
        plan = build_task_plan("click Submit", self.make_model())
        self.assertEqual(plan["status"], "blocked")
        self.assertFalse(plan["steps"])
        self.assertIn("Submit", plan["blockers"][0])

    def test_old_capture_timestamp_does_not_block_planning(self):
        old = (datetime.now(timezone.utc) - timedelta(days=365)).isoformat()
        plan = build_task_plan("click Continue", self.make_model(old))
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["steps"][0]["target_element_id"], "screen_0001")

    def test_missing_capture_timestamp_does_not_block_planning(self):
        model = self.make_model()
        model["capture"].pop("captured_at")
        plan = build_task_plan("click Continue", model)
        self.assertEqual(plan["status"], "ready_for_approval")

    def test_screen_model_v12_is_supported(self):
        model = self.make_model()
        model["schema"]["version"] = "1.2"
        plan = build_task_plan("click Continue", model)
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["context"]["screen_model_version"], "1.2")
        self.assertEqual(plan["steps"][0]["target_element_id"], "screen_0001")

    def test_unknown_schema_version_is_rejected(self):
        model = self.make_model()
        model["schema"]["version"] = "2.0"
        plan = build_task_plan("click Continue", model)
        self.assertEqual(plan["status"], "blocked")
        self.assertFalse(plan["steps"])

    def test_inferred_label_requires_clarification(self):
        model = self.make_model()
        model["elements"][0]["text"] = ""
        model["elements"].append({
            "id": "screen_0003", "role": "text", "text": "Email",
            "bounds": {"x": 100, "y": 90, "width": 60, "height": 18},
            "confidence": 0.9, "actionable": False, "relationships": [], "evidence": [],
        })
        model["elements"][0]["relationships"] = [{
            "type": "candidate_label", "target_id": "screen_0003", "status": "inferred"
        }]
        plan = build_task_plan("type into Email", model)
        self.assertEqual(plan["status"], "needs_clarification")
        self.assertFalse(plan["steps"])
        self.assertTrue(any("inferred" in item for item in plan["blockers"]))

    def test_empty_instruction_is_blocked(self):
        plan = build_task_plan("", self.make_model())
        self.assertEqual(plan["status"], "blocked")
        self.assertIn("instruction is required", plan["blockers"][0])

    def test_open_folder_maps_to_double_click_on_exact_folder_control(self):
        model = self.make_model()
        model["elements"].append({
            "id": "screen_dsp_folder", "role": "interactive_control",
            "text": "DSP", "bounds": {"x": 220, "y": 260, "width": 180, "height": 28},
            "confidence": 1.0, "actionable": True, "relationships": [],
            "evidence": [{"id": "uia_dsp", "source": "uia", "text": "DSP"}],
        })
        plan = build_task_plan("open folder 'DSP'", model)
        self.assertEqual(plan["status"], "ready_for_approval")
        self.assertEqual(plan["steps"][0]["target_label"], "DSP")
        self.assertEqual(plan["steps"][0]["operation"], "double_click")

    def test_click_twice_maps_to_double_click(self):
        model = self.make_model()
        model["elements"].append({
            "id": "screen_dsp_folder", "role": "interactive_control",
            "text": "DSP", "bounds": {"x": 220, "y": 260, "width": 180, "height": 28},
            "confidence": 1.0, "actionable": True, "relationships": [],
            "evidence": [{"id": "uia_dsp", "source": "uia", "text": "DSP"}],
        })
        for instruction in ("click DSP twice", "click two times on DSP", "double-click DSP"):
            with self.subTest(instruction=instruction):
                plan = build_task_plan(instruction, model)
                self.assertEqual(plan["status"], "ready_for_approval")
                self.assertEqual(plan["steps"][0]["operation"], "double_click")
                self.assertEqual(plan["steps"][0]["target_label"], "DSP")


    def test_explicit_sequence_requires_exact_visible_label_and_accepts_ocr_text(self):
        model = self.make_model()
        model["elements"] = [{
            "id": "ocr_pipeline",
            "role": "text",
            "text": "Pipeline Trace",
            "bounds": {"x": 300, "y": 240, "width": 140, "height": 24},
            "confidence": 0.98,
            "actionable": False,
            "relationships": [],
            "evidence": [{"id": "ocr_pipeline_label", "source": "ocr", "text": "Pipeline Trace"}],
        }]
        exact = build_task_plan(
            "click Pipeline Trace", model, require_exact_target=True,
        )
        self.assertEqual(exact["status"], "ready_for_approval")
        self.assertEqual(exact["steps"][0]["target_label"], "Pipeline Trace")
        self.assertEqual(exact["steps"][0]["operation"], "click_text")

        model["elements"][0]["text"] = "Pipeline Trace Details"
        model["elements"][0]["evidence"][0]["text"] = "Pipeline Trace Details"
        partial = build_task_plan(
            "click Pipeline Trace", model, require_exact_target=True,
        )
        self.assertEqual(partial["status"], "blocked")
        self.assertFalse(partial["steps"])
        self.assertTrue(any("Pipeline Trace" in item for item in partial["blockers"]))



if __name__ == "__main__":
    unittest.main()
