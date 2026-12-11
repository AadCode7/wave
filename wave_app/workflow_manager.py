"""Stateful workflow orchestration across user-approved actions and fresh captures.

WAVE can execute one explicitly approved, validated desktop action per step. The manager itself never performs desktop I/O. It authorizes only one action at a time, records whether authorization came from the user or the narrow local policy, and requires a newer screen capture before planning the next action.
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
MAX_WORKFLOW_STEPS = 30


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


class ScreenTransitionManager:
    """Coordinate sequential planning across user-confirmed actions and fresh scans."""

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
        self.trace: list[dict[str, Any]] = []

    def _record_trace(self, event: str, **details: Any) -> None:
        entry = {
            "at": datetime.now(timezone.utc).isoformat(),
            "event": event,
            **details,
        }
        self.trace.append(entry)
        if len(self.trace) > 200:
            del self.trace[:-200]

    def _record_observation(self, screen_model: dict[str, Any]) -> None:
        elements = screen_model.get("elements") or []
        self._record_trace(
            "observation",
            captured_at=(screen_model.get("capture") or {}).get("captured_at"),
            active_window=(screen_model.get("capture") or {}).get("active_window"),
            screen_kind=(screen_model.get("interpretation") or {}).get("screen_kind"),
            element_count=len(elements),
            actionable_count=sum(1 for item in elements if item.get("actionable")),
            roles=sorted({
                str(item.get("role") or "")
                for item in elements if item.get("role")
            }),
            sources=sorted({
                source for item in elements for source in (item.get("sources") or [])
            }),
        )

    def set_agent_graph_trace(self, trace: dict[str, Any] | None) -> None:
        """Attach the latest LangGraph reasoning trace to persisted workflow state."""
        self.agent_graph_trace = dict(trace) if isinstance(trace, dict) else {}

    @property
    def awaiting_fresh_scan(self) -> bool:
        return self.status == "awaiting_fresh_scan"

    @property
    def should_replan_after_fresh_capture(self) -> bool:
        """True after a confirmed step, but not for a missing-target retry."""
        return self.status == "awaiting_fresh_scan" and self._step_confirmed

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
        remaining_capacity = MAX_WORKFLOW_STEPS - len(completed_prefix)
        if remaining_capacity <= 0:
            self.status = "blocked"
            self.current_plan = None
            self.blockers = [f"The hard workflow limit of {MAX_WORKFLOW_STEPS} steps has been reached."]
            return
        self.actions = completed_prefix + list(actions[:remaining_capacity])
        if len(actions) > remaining_capacity:
            self.plan_warning = f"Workflow stopped at the hard limit of {MAX_WORKFLOW_STEPS} steps."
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
        if len(completed_prefix) >= MAX_WORKFLOW_STEPS:
            self.current_plan = None
            self.status = "blocked"
            self.blockers = [f"The hard workflow limit of {MAX_WORKFLOW_STEPS} steps has been reached."]
            return self.to_dict()

        # The supervisor contract is one next action, even if a provider returns more.
        self.actions = completed_prefix + [dict(actions[0])]
        self.current_index = len(completed_prefix)
        self._record_trace("replan_started", plan_source=plan_source, action_count=len(self.actions))
        self._record_observation(screen_model)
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
    ) -> dict[str, Any]:
        self.reset()
        self.instruction = " ".join((instruction or "").split())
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
        if len(self.actions) > MAX_WORKFLOW_STEPS:
            self.actions = self.actions[:MAX_WORKFLOW_STEPS]
            self.plan_warning = (
                f"The proposed workflow exceeded the hard limit and was capped at "
                f"{MAX_WORKFLOW_STEPS} steps."
            )
        self.current_index = 0
        self._record_trace("task_started", plan_source=plan_source, action_count=len(self.actions))
        self._record_observation(screen_model)
        self._plan_current(screen_model)
        self._arm_missing_target_retry(screen_model)
        return self.to_dict()

    def _arm_missing_target_retry(self, screen_model: dict[str, Any]) -> None:
        """Retry transient target misses on later captures, with a strict limit."""
        if self.status != "blocked" or self._automatic_target_retries >= MAX_AUTOMATIC_TARGET_RETRIES:
            return
        target_was_missing = any(
            "was not found as visible text or a control" in item
            for item in self.blockers
        )
        if not target_was_missing:
            return

        captured_at = (screen_model.get("capture") or {}).get("captured_at")
        if not _timestamp(captured_at):
            return
        self._automatic_target_retries += 1
        self.expected_capture_at = captured_at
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
        if operation == "type_text":
            return f"type into {target}".strip()
        if operation == "select_option":
            return f"select {target}".strip()
        if operation == "pharmarag_skill":
            skill = action.get("skill")
            if skill in {"ask", "set_strategies"}:
                return f"focus input {target}".strip()
            return f"click {target}".strip()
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
        if operation in {"press_key", "scroll", "activate_window"}:
            capture = screen_model.get("capture") or {}
            captured_at = capture.get("captured_at")
            active_window = str(capture.get("active_window") or "Unknown")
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
                    "target_label": action.get("target_phrase", action.get("target", "Current foreground application")) if operation == "activate_window" else "Current foreground application",
                    "target_bounds": {"x": 0, "y": 0, "width": 0, "height": 0},
                    "evidence_ids": [],
                    "depends_on": [self.current_index] if self.current_index else [],
                    "requires_user_approval": True,
                    "key": action.get("key", ""),
                    "direction": action.get("direction", ""),
                    "amount": action.get("amount", 0),
                    "text_value": action.get("text_value", action.get("value", "")),
                    "clear_before_type": action.get("clear_before_type", True),
                    "expected_outcome": action.get("expected_outcome", ""),
                }],
                "blockers": [],
                "continuation_policy": (
                    "Application activation changes the foreground context. Capture a fresh Screen Model "
                    "and verify the requested application is foreground before planning any interaction."
                    if operation == "activate_window" else
                    "This keyboard or scroll action applies to the current foreground application. "
                    "Capture a fresh Screen Model before planning the next action."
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
            step["clear_before_type"] = action.get("clear_before_type", True)
            step["key"] = action.get("key", "")
            step["direction"] = action.get("direction", "")
            step["amount"] = action.get("amount", 0)
            if operation == "type_text":
                step["operation"] = "type_text"
            elif operation == "select_option":
                step["operation"] = "select_option"
                step["option_label"] = action.get("option_label", action.get("value", ""))
            elif operation == "pharmarag_skill":
                step["operation"] = "pharmarag_skill"
                step["skill"] = action.get("skill", "")
                step["arguments"] = dict(action.get("arguments") or {})
                step["action_verb"] = action.get("verb") or f"run PharmaRAG {action.get('skill', 'skill')}"
                step["description"] = action.get("description") or step.get("description", "")
                step["expected_outcome"] = action.get("expected_outcome") or step.get("expected_outcome", "")
            elif operation == "activate_window":
                step["operation"] = "activate_window"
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

        planned_step = (
            (self.current_plan.get("steps") or [None])[0]
            if self.current_plan else None
        )
        self._record_trace(
            "decision",
            action_index=self.current_index + 1,
            operation=planned_step.get("operation") if planned_step else None,
            target_label=planned_step.get("target_label") if planned_step else None,
            status=self.status,
            plan_source=self.plan_source,
            blockers=list(self.blockers),
        )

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
            "clear_before_type": action.get("clear_before_type", True),
            "option_label": action.get("option_label", action.get("value", "")),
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

    def authorize_current_step(self, source: str) -> dict[str, Any]:
        """Record whether the current step was authorized by user or local policy."""
        if self.status != "awaiting_user_action" or not self.current_plan:
            raise RuntimeError("There is no proposed workflow step awaiting authorization.")
        if source not in {"user", "policy"}:
            raise ValueError("Authorization source must be user or policy.")
        step = self.current_plan["steps"][0]
        step["requires_user_approval"] = source == "user"
        approval = self.current_plan.setdefault("approval", {})
        approval.update({
            "required": source == "user",
            "granted": True,
            "execution_performed": False,
            "authorization_source": source,
        })
        self._record_trace(
            "authorization", step=step["step"], operation=step["operation"],
            target_label=step["target_label"], source=source,
        )
        return self.to_dict()

    def confirm_step_completed(self) -> dict[str, Any]:
        if self.status != "awaiting_user_action" or not self.current_plan:
            raise RuntimeError("There is no proposed workflow step awaiting completion.")

        step = self.current_plan["steps"][0]
        step["requires_user_approval"] = False
        approval = self.current_plan.setdefault("approval", {})
        approval.update({
            "required": False, "granted": True,
            "execution_performed": False, "authorization_source": "manual_user_action",
        })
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
        self._record_trace(
            "result", step=step["step"], operation=step["operation"],
            target_label=step["target_label"], outcome="confirmed_manually",
        )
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
        approval = self.current_plan.setdefault("approval", {})
        approval["execution_performed"] = True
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
        self._record_trace(
            "result", step=step["step"], operation=step["operation"],
            target_label=step["target_label"],
            outcome="executed", verified=execution_result.get("verified"),
            postcondition=execution_result.get("postcondition"),
        )
        self.expected_capture_at = datetime.now(timezone.utc).isoformat()
        self._step_confirmed = True
        self.status = "awaiting_fresh_scan"
        self.blockers = []
        return self.to_dict()

    def request_replan_scan(self, reason: str) -> dict[str, Any]:
        """Require a fresh capture before retrying the same, not-yet-executed step."""
        if self.status != "awaiting_user_action":
            raise RuntimeError("A revalidation scan requires a pending workflow step.")
        self.expected_capture_at = datetime.now(timezone.utc).isoformat()
        self._step_confirmed = False
        self.status = "awaiting_fresh_scan"
        self.blockers = [str(reason or "The target must be revalidated on a fresh screen.")]
        self._record_trace("revalidation_requested", reason=self.blockers[0])
        return self.to_dict()

    def request_retry_scan(self) -> dict[str, Any]:
        if self.status != "blocked":
            raise RuntimeError("A retry scan is only available when workflow planning is blocked.")
        self.expected_capture_at = datetime.now(timezone.utc).isoformat()
        self._step_confirmed = False
        self.status = "awaiting_fresh_scan"
        self._record_trace("retry_requested")
        return self.to_dict()

    def on_fresh_screen(self, screen_model: dict[str, Any]) -> dict[str, Any]:
        if not self.awaiting_fresh_scan:
            return self.to_dict()

        self._record_observation(screen_model)
        fresh_capture = (screen_model.get("capture") or {}).get("captured_at")
        previous = _timestamp(self.expected_capture_at)
        current = _timestamp(fresh_capture)
        if current is None or previous is None or current <= previous:
            self.blockers = [
                "The scan did not produce a newer capture timestamp. Waiting for another fresh scan."
            ]
            return self.to_dict()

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
        self._record_trace("workflow_stopped", completed_action_count=len(self.completed_steps))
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
            "trace": list(self.trace),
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
                "explicit_approval_required_outside_allowlist": True,
                "automatic_approval_scope": "PharmaRAG low-risk allowlist only",
                "wave_executes_single_action_per_authorization": True,
                "batch_execution_permitted": False,
                "fresh_screen_required_between_steps": True,
            },
        }
