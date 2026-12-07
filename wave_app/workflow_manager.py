"""Stateful workflow orchestration across user-approved actions and fresh captures.

WAVE can execute one explicitly approved, validated mouse click per step. The
manager itself never performs desktop I/O and always requires a newer screen
capture before planning the next action.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from wave_app.task_planner import _parse_actions, build_task_plan

SCHEMA_NAME = "wave.workflow_session"
SCHEMA_VERSION = "1.1"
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


class ScreenTransitionManager:
    """Coordinate sequential planning across user-confirmed actions and fresh scans."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.instruction = ""
        self.actions: list[dict[str, str]] = []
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

    @property
    def awaiting_fresh_scan(self) -> bool:
        return self.status == "awaiting_fresh_scan"

    def start(self, instruction: str, screen_model: dict[str, Any]) -> dict[str, Any]:
        self.reset()
        self.instruction = " ".join((instruction or "").split())
        if not self.instruction:
            self.status = "blocked"
            self.blockers = ["A task instruction is required."]
            return self.to_dict()

        self.actions = _parse_actions(self.instruction)
        self.current_index = 0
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
        if action.get("operation") == "double_click" and verb != "open folder":
            verb = "double click"
        if verb == "open folder":
            return f"open folder {target}".strip()
        return f"{verb} {target}".strip()

    def _plan_current(self, screen_model: dict[str, Any]) -> None:
        if self.current_index >= len(self.actions):
            self.status = "completed"
            self.current_plan = None
            self.blockers = []
            return

        action = self.actions[self.current_index]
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
            step["action_verb"] = action["verb"]
            step["description"] = (
                f"Proposed {action['verb']} target: {step['target_label']}. "
                "WAVE will request explicit approval before any supported click."
            )
            self.current_plan["instruction"] = self.instruction
            self.current_plan["goal"] = self.instruction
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
            if action["operation"] == "select_control"
            and candidate.get("role") in {"text", "ui_control"}
            else action["operation"]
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
        """Require a fresh capture before retrying the same, not-yet-executed step."""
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
                "wave_executes_single_approved_clicks": True,
                "batch_execution_permitted": False,
                "fresh_screen_required_between_steps": True,
            },
        }
