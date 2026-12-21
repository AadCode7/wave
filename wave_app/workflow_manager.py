"""Stateful workflow orchestration across user-approved actions and screen scans.

WAVE can execute one explicitly approved, validated desktop action per step. The
manager itself never performs desktop I/O. A subsequent scan event advances the
workflow; capture timestamps are recorded for diagnostics but are not enforced.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from wave_app.task_planner import _parse_actions, build_task_plan

SCHEMA_NAME = "wave.workflow_session"
SCHEMA_VERSION = "1.2"
MAX_AUTOMATIC_TARGET_RETRIES = 2


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def _fingerprint(model: dict[str, Any]) -> str:
    """Fingerprint semantic screen evidence, not pixels or volatile timestamps."""
    capture = model.get("capture") or {}
    elements = []
    for element in model.get("elements") or []:
        bounds = element.get("bounds") or {}
        elements.append((
            str(element.get("role") or ""),
            " ".join(str(element.get("text") or "").split()).casefold(),
            tuple(bounds.get(key) for key in ("x", "y", "width", "height")),
        ))
    payload = json.dumps(
        {"window": capture.get("active_window"), "elements": elements},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _app_profile_preview_bounds(
    screen_model: dict[str, Any],
    action: dict[str, Any],
) -> dict[str, int]:
    """Calculate a real, non-zero preview hitbox for an app-profile typing step."""
    from wave_app.app_coordinate_profiles import profile_for_app, profile_point

    title = " ".join(str(
        action.get("target_window_title")
        or action.get("target_phrase")
        or action.get("target")
        or ""
    ).split())
    if not title:
        return {}

    capture = screen_model.get("capture") or {}
    windows = capture.get("application_windows") or []
    profile_name = profile_for_app(title)["name"]
    wanted = title.casefold()
    matches = []
    for window in windows:
        observed_title = " ".join(str(window.get("title") or "").split()).casefold()
        process_name = str(window.get("process_name") or "").casefold()
        if not observed_title or window.get("visible") is False or window.get("minimized") is True:
            continue
        title_match = wanted == observed_title or wanted in observed_title or observed_title in wanted
        process_match = (
            (profile_name == "notepad" and process_name in {"notepad.exe", "notepadapp.exe"})
            or (profile_name == "chrome" and process_name == "chrome.exe")
            or (profile_name == "edge" and process_name == "msedge.exe")
            or (profile_name == "firefox" and process_name == "firefox.exe")
            or (profile_name == "file explorer" and process_name == "explorer.exe")
        )
        if title_match or process_match:
            matches.append(window)

    if len(matches) > 1:
        foreground = [item for item in matches if item.get("foreground") is True]
        matches = foreground if len(foreground) == 1 else []
    if len(matches) != 1:
        return {}

    try:
        x, y = profile_point(matches[0], title)
    except (TypeError, ValueError):
        return {}
    # A 16x16 preview box marks the actual click point. It is not a fake
    # zero-size rectangle and is calculated from the captured client bounds.
    return {"x": x - 8, "y": y - 8, "width": 16, "height": 16}


class ScreenTransitionManager:
    """Coordinate sequential planning across user-confirmed actions and subsequent scans."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.instruction = ""
        self.goal_summary = ""
        self.plan_source = "local"
        self.plan_warning = ""
        self.actions: list[dict[str, Any]] = []
        self.current_index = 0
        self.completed_steps: list[dict[str, Any]] = []
        self.status = "idle"
        self.current_plan: dict[str, Any] | None = None
        self.last_capture_at: str | None = None
        self.last_fingerprint: str | None = None
        self.screen_change_detected: bool | None = None
        self.expected_capture_at: str | None = None
        self._step_confirmed = False
        self._automatic_target_retries = 0
        self.blockers: list[str] = []
        self.agent_graph_trace: dict[str, Any] = {}
        self.replan_after_each_step = True

    def set_agent_graph_trace(self, trace: dict[str, Any] | None) -> None:
        """Attach the latest LangGraph reasoning trace to persisted workflow state."""
        self.agent_graph_trace = dict(trace) if isinstance(trace, dict) else {}

    @property
    def awaiting_fresh_scan(self) -> bool:
        return self.status == "awaiting_fresh_scan"

    @property
    def should_replan_after_fresh_capture(self) -> bool:
        """True after a confirmed step, but not for a missing-target retry."""
        return self.status == "awaiting_fresh_scan" and self._step_confirmed and self.replan_after_each_step

    def replace_remaining_actions(
        self,
        actions: list[dict[str, Any]],
        *,
        goal_summary: str = "",
        plan_source: str = "groq_vision",
        plan_warning: str = "",
    ) -> None:
        """Replace only future actions after a fresh-screen semantic replan."""
        if not self.should_replan_after_fresh_capture:
            raise RuntimeError("Remaining actions can only be replanned after a confirmed step.")
        completed_prefix = self.actions[:self.current_index + 1]
        if len(completed_prefix) != self.current_index + 1:
            raise RuntimeError("Workflow action index is inconsistent.")
        self.actions = completed_prefix + list(actions)
        if goal_summary:
            self.goal_summary = goal_summary
        self.plan_source = plan_source
        self.plan_warning = plan_warning

    def replace_current_action(
        self,
        actions: list[dict[str, Any]],
        screen_model: dict[str, Any],
        *,
        goal_summary: str = "",
        plan_source: str = "groq_vision",
        plan_warning: str = "",
        goal_complete: bool = False,
    ) -> dict[str, Any]:
        """Replace a blocked, unexecuted action using a new screen-aware proposal."""
        if self.status != "blocked" or self._step_confirmed:
            raise RuntimeError("A current action can only be replaced while it is blocked and unexecuted.")

        completed_prefix = self.actions[:self.current_index]
        if len(completed_prefix) != self.current_index:
            raise RuntimeError("Workflow action index is inconsistent.")

        if actions:
            previous = self.actions[self.current_index] if self.current_index < len(self.actions) else {}
            proposed = actions[0]
            previous_signature = (
                str(previous.get("operation") or ""),
                " ".join(str(previous.get("target_phrase") or previous.get("target") or "").casefold().split()),
            )
            proposed_signature = (
                str(proposed.get("operation") or ""),
                " ".join(str(proposed.get("target_phrase") or proposed.get("target") or "").casefold().split()),
            )
            if (
                previous_signature == proposed_signature
                and self.last_fingerprint is not None
                and self.last_fingerprint == _fingerprint(screen_model)
            ):
                self.blockers = [
                    "WAVE stopped because the supervisor repeated the same unresolved target "
                    "on an unchanged screen. No further automatic retry will be made."
                ]
                return self.to_dict()

        if goal_summary:
            self.goal_summary = goal_summary
        self.plan_source = plan_source
        self.plan_warning = plan_warning
        self._automatic_target_retries = 0
        self.expected_capture_at = None
        self._step_confirmed = False

        if goal_complete:
            self.actions = completed_prefix
            self.current_index = len(self.actions)
            self.current_plan = None
            self.status = "completed"
            self.blockers = []
            return self.to_dict()

        if not actions:
            self.blockers = [
                plan_warning or "The supervisor could not propose a safe next action from this screen."
            ]
            return self.to_dict()

        # The supervisor contract is one next action, even if a provider returns more.
        self.actions = completed_prefix + [dict(actions[0])]
        self.current_index = len(completed_prefix)
        self._plan_current(screen_model)
        self._arm_missing_target_retry(screen_model)
        return self.to_dict()

    def start(
        self,
        instruction: str,
        screen_model: dict[str, Any],
        *,
        actions: list[dict[str, Any]] | None = None,
        goal_summary: str = "",
        plan_source: str = "local",
        plan_warning: str = "",
        replan_after_each_step: bool = True,
    ) -> dict[str, Any]:
        self.reset()
        self.instruction = "\n".join(
            line.strip() for line in (instruction or "").splitlines() if line.strip()
        )
        self.replan_after_each_step = bool(replan_after_each_step)
        if not self.instruction:
            self.status = "blocked"
            self.blockers = ["A task instruction is required."]
            return self.to_dict()

        self.actions = list(actions) if actions is not None else _parse_actions(self.instruction)
        self.goal_summary = goal_summary or self.instruction
        self.plan_source = plan_source
        self.plan_warning = plan_warning
        if not self.actions:
            self.status = "blocked"
            self.blockers = ["The task interpreter did not produce any actionable steps."]
            return self.to_dict()
        self.current_index = 0
        self._plan_current(screen_model)
        self._arm_missing_target_retry(screen_model)
        return self.to_dict()

    def _arm_missing_target_retry(self, screen_model: dict[str, Any]) -> None:
        """Retry transient target misses on later scan events, with a strict limit."""
        if self.status != "blocked" or self._automatic_target_retries >= MAX_AUTOMATIC_TARGET_RETRIES:
            return
        target_was_missing = any(
            "was not found as visible text or a control" in item
            for item in self.blockers
        )
        if not target_was_missing:
            return

        captured_at = (screen_model.get("capture") or {}).get("captured_at")
        self._automatic_target_retries += 1
        self.expected_capture_at = captured_at if isinstance(captured_at, str) else None
        self.status = "awaiting_fresh_scan"
        self.blockers = [
            f"The target was not detected on this capture. Automatically rescanning "
            f"({self._automatic_target_retries}/{MAX_AUTOMATIC_TARGET_RETRIES})."
        ]

    def _action_instruction(self, action: dict[str, str]) -> str:
        verb = action["verb"]
        target = action["target_phrase"]
        if verb == "inspect":
            return target
        operation = action.get("operation")
        if operation == "double_click":
            return f"double click {target}".strip()
        if operation == "right_click":
            return f"right click {target}".strip()
        if operation == "type_text":
            return f"type into {target}".strip()
        if operation == "focus_input":
            return f"type into {target}".strip()
        if operation == "click":
            return f"click {target}".strip()
        return f"{verb} {target}".strip()

    def _plan_current(self, screen_model: dict[str, Any]) -> None:
        if self.current_index >= len(self.actions):
            self.status = "completed"
            self.current_plan = None
            self.blockers = []
            return

        action = self.actions[self.current_index]
        operation = action.get("operation", "select_control")
        if operation in {"press_key", "scroll", "activate_window", "app_profile_type", "run_predefined", "windows_tool"}:
            capture = screen_model.get("capture") or {}
            captured_at = capture.get("captured_at")
            active_window = str(capture.get("active_window") or "Unknown")
            preview_bounds = (
                _app_profile_preview_bounds(screen_model, action)
                if operation == "app_profile_type" else {}
            )
            self.current_plan = {
                "schema": {"name": "wave.task_plan", "version": "1.2"},
                "created_at": datetime.now(timezone.utc).isoformat(),
                "screen_capture": {
                    "captured_at": captured_at,
                    "active_window": active_window,
                },
                "instruction": self.instruction,
                "goal": self.goal_summary,
                "status": "ready_for_approval",
                "context": {
                    "screen_kind": (screen_model.get("interpretation") or {}).get("screen_kind", "unknown"),
                    "active_window": active_window,
                    "screen_model_version": screen_model.get("schema", {}).get("version"),
                },
                "workflow_scope": "current_screen_only",
                "requested_action_count": len(self.actions),
                "planned_action_count": 1,
                "target_candidates": [],
                "steps": [{
                    "step": self.current_index + 1,
                    "action_verb": action.get("verb", operation),
                    "operation": operation,
                    "description": action.get("description", operation),
                    "target_element_id": "",
                    "target_label": action.get("description", action.get("tool_id", "Windows tool")) if operation == "windows_tool" else action.get("target_window_title", action.get("target_phrase", action.get("target", "Current foreground application"))) if operation in {"activate_window", "app_profile_type"} else "Current foreground application",
                    "target_bounds": preview_bounds,
                    "evidence_ids": [],
                    "depends_on": [self.current_index] if self.current_index else [],
                    "requires_user_approval": True,
                    "key": action.get("key", ""),
                    "direction": action.get("direction", ""),
                    "amount": action.get("amount", 0),
                    "text_value": action.get("text_value", action.get("value", "")),
                    "target_window_title": action.get("target_window_title", action.get("target_phrase", "")),
                    "coordinate_profile": action.get("coordinate_profile", "app_default"),
                    "expected_outcome": action.get("expected_outcome", ""),
                    "predefined_task_id": action.get("predefined_task_id", ""),
                    "tool_id": action.get("tool_id", ""),
                    "tool_args": action.get("tool_args", {}),
                    "auto_approve": bool(action.get("auto_approve", False)),
                }],
                "blockers": [],
                "continuation_policy": (
                    "Application activation changes the foreground context. Capture a Screen Model "
                    "and verify the requested application is foreground before planning any interaction."
                    if operation == "activate_window" else
                    "The named app is activated, then WAVE clicks its fixed coordinate profile inside the existing window and types. Window placement is unchanged; OCR/UIA input detection is not a prerequisite."
                    if operation == "app_profile_type" else
                    "This allowlisted Windows tool uses a validated local API and does not synthesize arbitrary shell commands. "
                    "A fresh desktop capture is required after it completes."
                    if operation == "windows_tool" else
                    "This keyboard or scroll action applies to the current foreground application. "
                    "Capture the screen again before planning the next action."
                ),
                "approval": {"required": True, "granted": False, "execution_performed": False},
                "policy": {
                    "targets_must_exist_in_screen_model": False,
                    "coordinates_are_copied_from_screen_model": False,
                    "automatic_actions_permitted": False,
                },
            }
        else:
            self.current_plan = build_task_plan(
                self._action_instruction(action),
                screen_model,
                require_exact_target=bool(action.get("require_exact_target")),
            )
        self.last_capture_at = (screen_model.get("capture") or {}).get("captured_at")
        self.last_fingerprint = _fingerprint(screen_model)
        self.blockers = list(self.current_plan.get("blockers") or [])

        if self.current_plan.get("status") == "ready_for_approval" and self.current_plan.get("steps"):
            step = self.current_plan["steps"][0]
            global_step = self.current_index + 1
            step["step"] = global_step
            step["depends_on"] = [global_step - 1] if global_step > 1 else []
            step["action_verb"] = action.get("verb", operation)
            step["description"] = (
                action.get("description")
                or f"Proposed {action.get('verb', operation)} target: {step['target_label']}."
            )
            step["expected_outcome"] = action.get("expected_outcome", "")
            step["text_value"] = action.get("text_value", action.get("value", ""))
            step["key"] = action.get("key", "")
            step["direction"] = action.get("direction", "")
            step["amount"] = action.get("amount", 0)
            if operation == "type_text":
                step["operation"] = "type_text"
            elif operation == "activate_window":
                step["operation"] = "activate_window"
            elif operation == "app_profile_type":
                step["operation"] = "app_profile_type"
                step["target_window_title"] = action.get("target_window_title", action.get("target_phrase", ""))
                step["coordinate_profile"] = action.get("coordinate_profile", "app_default")
            self.current_plan["instruction"] = self.instruction
            self.current_plan["goal"] = self.goal_summary
            self.current_plan["plan_source"] = self.plan_source
            self.current_plan["plan_warning"] = self.plan_warning
            self.current_plan["requested_action_count"] = len(self.actions)
            self.current_plan["planned_action_count"] = 1
            for candidate in self.current_plan.get("target_candidates", []):
                candidate["action_index"] = self.current_index + 1
            self.status = "awaiting_user_action"
            self.blockers = []
        else:
            self.status = "blocked"

    def select_candidate(self, candidate_index: int) -> dict[str, Any]:
        """Resolve an ambiguous target using the user's explicit candidate choice."""
        if self.status != "blocked" or not self.current_plan:
            raise RuntimeError("There is no ambiguous target awaiting selection.")
        candidates = self.current_plan.get("target_candidates") or []
        if type(candidate_index) is not int or not 0 <= candidate_index < len(candidates):
            raise ValueError("The selected target candidate is no longer available.")
        candidate = candidates[candidate_index]
        action = self.actions[self.current_index]
        operation = (
            "click_text"
            if action.get("operation") in {"select_control", "click"}
            and candidate.get("role") in {"text", "ui_control"}
            else "select_control"
            if action.get("operation") == "click"
            else action.get("operation", "select_control")
        )
        step_number = self.current_index + 1
        self.current_plan["steps"] = [{
            "step": step_number,
            "action_verb": action["verb"],
            "operation": operation,
            "description": (
                f"User selected visible target: {candidate['label']}. "
                "WAVE will request explicit approval before clicking."
            ),
            "target_element_id": candidate["element_id"],
            "target_label": candidate["label"],
            "target_bounds": dict(candidate["bounds"]),
            "evidence_ids": list(candidate.get("evidence_ids") or []),
            "depends_on": [step_number - 1] if step_number > 1 else [],
            "requires_user_approval": True,
            "text_value": action.get("text_value", action.get("value", "")),
            "key": action.get("key", ""),
            "direction": action.get("direction", ""),
            "amount": action.get("amount", 0),
            "expected_outcome": action.get("expected_outcome", ""),
        }]
        self.current_plan["status"] = "ready_for_approval"
        self.current_plan["planned_action_count"] = 1
        self.current_plan["selected_candidate_by_user"] = True
        self.status = "awaiting_user_action"
        self.blockers = []
        return self.to_dict()

    def confirm_step_completed(self) -> dict[str, Any]:
        if self.status != "awaiting_user_action" or not self.current_plan:
            raise RuntimeError("There is no proposed workflow step awaiting completion.")

        step = self.current_plan["steps"][0]
        self.completed_steps.append({
            "step": step["step"],
            "action_verb": step["action_verb"],
            "operation": step["operation"],
            "target_element_id": step["target_element_id"],
            "target_label": step["target_label"],
            "expected_outcome": step.get("expected_outcome", ""),
            "confirmed_by_user": True,
            "execution_by_wave": False,
            "execution_result": None,
            "screen_capture_at": self.last_capture_at,
        })
        self.expected_capture_at = datetime.now(timezone.utc).isoformat()
        self._step_confirmed = True
        self.status = "awaiting_fresh_scan"
        self.blockers = []
        return self.to_dict()

    def record_step_executed(self, execution_result: dict[str, Any]) -> dict[str, Any]:
        """Record one action after the executor reports a successful approved click."""
        if self.status != "awaiting_user_action" or not self.current_plan:
            raise RuntimeError("There is no proposed workflow step awaiting execution.")
        if not isinstance(execution_result, dict) or execution_result.get("executed") is not True:
            raise RuntimeError("A successful execution result is required.")
        step = self.current_plan["steps"][0]
        self.completed_steps.append({
            "step": step["step"],
            "action_verb": step["action_verb"],
            "operation": step["operation"],
            "target_element_id": step["target_element_id"],
            "target_label": step["target_label"],
            "expected_outcome": step.get("expected_outcome", ""),
            "confirmed_by_user": True,
            "execution_by_wave": True,
            "execution_result": dict(execution_result),
            "screen_capture_at": self.last_capture_at,
        })
        self.expected_capture_at = datetime.now(timezone.utc).isoformat()
        self._step_confirmed = True
        self.status = "awaiting_fresh_scan"
        self.blockers = []
        return self.to_dict()

    def request_replan_scan(self, reason: str) -> dict[str, Any]:
        """Queue a subsequent scan before retrying the same, not-yet-executed step."""
        if self.status != "awaiting_user_action":
            raise RuntimeError("A revalidation scan requires a pending workflow step.")
        self.expected_capture_at = datetime.now(timezone.utc).isoformat()
        self._step_confirmed = False
        self.status = "awaiting_fresh_scan"
        self.blockers = [str(reason or "The target must be revalidated on a fresh screen.")]
        return self.to_dict()

    def request_retry_scan(self) -> dict[str, Any]:
        if self.status != "blocked":
            raise RuntimeError("A retry scan is only available when workflow planning is blocked.")
        self.expected_capture_at = datetime.now(timezone.utc).isoformat()
        self._step_confirmed = False
        self.status = "awaiting_fresh_scan"
        return self.to_dict()

    def on_fresh_screen(self, screen_model: dict[str, Any]) -> dict[str, Any]:
        if not self.awaiting_fresh_scan:
            return self.to_dict()

        # Every call represents a completed scan event. Do not reject it based
        # on capture timestamps; timestamp freshness enforcement is disabled.
        fresh_capture = (screen_model.get("capture") or {}).get("captured_at")

        previous_fingerprint = self.last_fingerprint
        next_fingerprint = _fingerprint(screen_model)
        self.screen_change_detected = (
            previous_fingerprint is not None and previous_fingerprint != next_fingerprint
        )
        if self._step_confirmed and self.completed_steps:
            self.completed_steps[-1]["post_action_capture_at"] = fresh_capture
            self.completed_steps[-1]["screen_changed_after_action"] = self.screen_change_detected

        if self._step_confirmed:
            self.current_index += 1
            self._step_confirmed = False
            self._automatic_target_retries = 0

        self.expected_capture_at = None
        self._plan_current(screen_model)
        self._arm_missing_target_retry(screen_model)
        return self.to_dict()

    def cancel(self) -> dict[str, Any]:
        self.status = "cancelled"
        self.current_plan = None
        self._step_confirmed = False
        self.blockers = []
        return self.to_dict()

    def to_dict(self) -> dict[str, Any]:
        current_action = (
            self.actions[self.current_index]
            if 0 <= self.current_index < len(self.actions)
            else None
        )
        return {
            "schema": {"name": SCHEMA_NAME, "version": SCHEMA_VERSION},
            "instruction": self.instruction,
            "goal_summary": self.goal_summary,
            "planned_actions": list(self.actions),
            "plan_source": self.plan_source,
            "plan_warning": self.plan_warning,
            "agent_graph": dict(self.agent_graph_trace),
            "status": self.status,
            "action_count": len(self.actions),
            "current_action_index": self.current_index,
            "completed_action_count": len(self.completed_steps),
            "completed_steps": list(self.completed_steps),
            "current_action": current_action,
            "current_plan_status": (
                self.current_plan.get("status") if self.current_plan else None
            ),
            "current_plan": self.current_plan,
            "last_capture_at": self.last_capture_at,
            "screen_change_detected": self.screen_change_detected,
            "awaiting_fresh_scan": self.awaiting_fresh_scan,
            "automatic_target_retries": self._automatic_target_retries,
            "blockers": list(self.blockers),
            "execution_policy": {
                "user_approval_required_for_each_action": True,
                "wave_executes_single_approved_action_per_approval": True,
                "batch_execution_permitted": False,
                "fresh_screen_required_between_steps": True,
                "adaptive_replanning_enabled": self.replan_after_each_step,
            },
        }
