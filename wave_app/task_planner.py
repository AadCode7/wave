"""Deterministic, read-only task planning grounded in a Screen Model."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

SCHEMA_NAME = "wave.task_plan"
SCHEMA_VERSION = "1.0"
_DEFAULT_MAX_AGE_SECONDS = 30
_STOP_WORDS = {
    "a", "an", "the", "to", "on", "in", "at", "for", "from", "with",
    "please", "could", "would", "can", "me", "my", "i", "and", "then",
    "of", "into", "this", "that", "screen", "window", "app", "application",
    "click", "tap", "press", "select", "choose", "open", "launch", "go",
    "fill", "enter", "type", "write", "input", "set", "find", "locate",
    "show", "look", "read", "check", "review", "use", "button", "field",
}
_SELECT_WORDS = {"click", "tap", "press", "select", "choose", "open", "launch", "go"}
_INPUT_WORDS = {"fill", "enter", "type", "write", "input"}
_TOKEN_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)


def _tokens(value: str) -> set[str]:
    return {token.casefold() for token in _TOKEN_RE.findall(value or "")}


def _parse_timestamp(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _display_label(element: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> tuple[str, bool]:
    label = str(element.get("text") or "").strip()
    inferred = False
    if not label:
        for relation in element.get("relationships", []):
            related = by_id.get(relation.get("target_id"))
            if related and str(related.get("text") or "").strip():
                label = str(related["text"]).strip()
                inferred = True
                break
    return label or "(unlabelled)", inferred


def _intent(instruction: str) -> tuple[str, str]:
    words = _tokens(instruction)
    if words & _INPUT_WORDS:
        return "enter_text", "input"
    if words & _SELECT_WORDS:
        return "select_control", "interactive_control"
    return "inspect", "any"


def _score_candidate(target_tokens: set[str], label: str, inferred: bool) -> float:
    label_tokens = _tokens(label)
    if not target_tokens or not label_tokens:
        return 0.0
    overlap = len(target_tokens & label_tokens) / len(target_tokens)
    score = min(1.0, overlap * 0.75 + 0.25)
    if inferred:
        score = max(0.0, score - 0.15)
    return round(score, 3)


def build_task_plan(
    instruction: str,
    screen_model: dict[str, Any],
    *,
    now: datetime | None = None,
    max_age_seconds: int = _DEFAULT_MAX_AGE_SECONDS,
) -> dict[str, Any]:
    """Create a proposal; never invent targets, coordinates, values, or execute actions."""
    requested_at = now or datetime.now(timezone.utc)
    if requested_at.tzinfo is None:
        requested_at = requested_at.replace(tzinfo=timezone.utc)
    requested_at = requested_at.astimezone(timezone.utc)
    instruction = " ".join((instruction or "").split())
    capture = screen_model.get("capture") or {}
    captured_at = _parse_timestamp(str(capture.get("captured_at") or ""))
    elements = screen_model.get("elements") or []
    ids = {str(item.get("id")) for item in elements if item.get("id")}
    blockers: list[str] = []
    candidates: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []
    status = "blocked"
    goal = instruction or "No task instruction supplied"
    action_type, required_role = _intent(instruction)

    if not instruction:
        blockers.append("A task instruction is required.")
    if screen_model.get("schema", {}).get("name") != "wave.screen_model":
        blockers.append("The supplied document is not a recognized WAVE Screen Model.")
    if screen_model.get("schema", {}).get("version") != "1.1":
        blockers.append("Only Screen Model version 1.1 is supported by this planner.")
    if captured_at is None:
        blockers.append("The Screen Model has no valid capture timestamp.")
    elif (requested_at - captured_at).total_seconds() > max_age_seconds:
        blockers.append(
            f"The Screen Model is stale (older than {max_age_seconds} seconds); scan the screen again."
        )
    elif (captured_at - requested_at).total_seconds() > 5:
        blockers.append("The Screen Model capture timestamp is in the future; capture a fresh screen.")

    if not blockers:
        by_id = {str(item.get("id")): item for item in elements if item.get("id")}
        target_tokens = _tokens(instruction) - _STOP_WORDS
        for element in elements:
            role = str(element.get("role") or "")
            if not element.get("actionable"):
                continue
            if required_role != "any" and role != required_role:
                continue
            label, inferred = _display_label(element, by_id)
            score = _score_candidate(target_tokens, label, inferred)
            if score < 0.35:
                continue
            bounds = element.get("bounds")
            if not isinstance(bounds, dict) or not all(
                isinstance(bounds.get(key), int) for key in ("x", "y", "width", "height")
            ):
                continue
            candidates.append({
                "element_id": str(element["id"]),
                "role": role,
                "label": label,
                "label_is_inferred": inferred,
                "bounds": {key: bounds[key] for key in ("x", "y", "width", "height")},
                "confidence": round(float(element.get("confidence", 0.0)), 3),
                "match_score": score,
                "evidence_ids": [
                    str(evidence["id"])
                    for evidence in element.get("evidence", [])
                    if evidence.get("id")
                ],
            })
        candidates.sort(key=lambda item: (item["match_score"], item["confidence"]), reverse=True)
        candidates = candidates[:5]

        if not target_tokens:
            blockers.append("The instruction does not identify a specific screen target.")
        elif not candidates:
            blockers.append("No matching actionable element was found in the current Screen Model.")
        elif len(candidates) > 1 and candidates[0]["match_score"] - candidates[1]["match_score"] < 0.12:
            status = "needs_clarification"
            blockers.append("More than one visible control is a plausible target; clarify which one.")
        else:
            selected = candidates[0]
            if selected["label"] == "(unlabelled)":
                status = "needs_clarification"
                blockers.append("The best-matching control is unlabelled; confirm the intended target.")
            elif selected["label_is_inferred"]:
                status = "needs_clarification"
                blockers.append("The target label is inferred from spatial proximity; visually confirm the target before a step can be proposed.")
            else:
                status = "ready_for_approval"
                operation = "focus_input" if action_type == "enter_text" else (
                    "select_control" if action_type == "select_control" else "inspect_element"
                )
                steps.append({
                    "step": 1,
                    "operation": operation,
                    "description": (
                        f"Proposed target: {selected['label']}. "
                        "This is a plan only; no interaction has occurred."
                    ),
                    "target_element_id": selected["element_id"],
                    "target_bounds": selected["bounds"],
                    "requires_user_approval": True,
                })

    # Defensive grounding check: all references must exist in the supplied model.
    for step in steps:
        if step["target_element_id"] not in ids:
            raise ValueError("Planner generated a target that is absent from the Screen Model.")
    for candidate in candidates:
        if candidate["element_id"] not in ids:
            raise ValueError("Planner generated a candidate that is absent from the Screen Model.")

    return {
        "schema": {"name": SCHEMA_NAME, "version": SCHEMA_VERSION},
        "created_at": requested_at.isoformat(),
        "screen_capture": {
            "captured_at": capture.get("captured_at"),
            "active_window": capture.get("active_window", "Unknown"),
        },
        "instruction": instruction,
        "goal": goal,
        "status": status,
        "context": {
            "screen_kind": (screen_model.get("interpretation") or {}).get("screen_kind", "unknown"),
            "active_window": capture.get("active_window", "Unknown"),
            "screen_model_version": screen_model.get("schema", {}).get("version"),
        },
        "target_candidates": candidates,
        "steps": steps,
        "blockers": blockers,
        "approval": {
            "required": True,
            "granted": False,
            "execution_performed": False,
        },
        "policy": {
            "targets_must_exist_in_screen_model": True,
            "coordinates_are_copied_from_screen_model": True,
            "automatic_actions_permitted": False,
        },
    }
