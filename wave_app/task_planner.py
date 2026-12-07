"""Deterministic, read-only multi-step planning grounded in a Screen Model."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

SCHEMA_NAME = "wave.task_plan"
SCHEMA_VERSION = "1.1"
_DEFAULT_MAX_AGE_SECONDS = 30
_STOP_WORDS = {
    "a", "an", "the", "to", "on", "in", "at", "for", "from", "with",
    "please", "could", "would", "can", "me", "my", "i", "and", "then",
    "of", "into", "this", "that", "screen", "window", "app", "application",
    "click", "tap", "press", "select", "choose", "open", "launch", "go",
    "fill", "enter", "type", "write", "input", "set", "find", "locate",
    "show", "look", "read", "check", "review", "use", "button", "field",
    "textbox", "text", "box", "control",
}
_ACTION_PATTERN = re.compile(
    r"\b(?P<verb>go\s+to|type|enter|fill|write|click|tap|press|select|choose|open|launch)\b",
    re.IGNORECASE,
)
_INPUT_VERBS = {"type", "enter", "fill", "write"}
_SELECT_VERBS = {"click", "tap", "press", "select", "choose", "open", "launch", "go to"}
_CONNECTOR_END = re.compile(r"\s+(?:and\s+then|then|and)\s*$", re.IGNORECASE)
_LEADING_PREPOSITION = re.compile(r"^(?:(?:into|in|on|at|to|the|a|an)\s+)+", re.IGNORECASE)
_VALUE_SUFFIX = re.compile(r"\s+(?:with|as)\s+.+$", re.IGNORECASE)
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
            if (
                relation.get("type") == "candidate_label"
                and relation.get("status") == "inferred"
                and related
                and str(related.get("text") or "").strip()
            ):
                label = str(related["text"]).strip()
                inferred = True
                break
    return label or "(unlabelled)", inferred


def _parse_actions(instruction: str) -> list[dict[str, str]]:
    """Extract ordered action/target phrases without interpreting requested values."""
    matches = list(_ACTION_PATTERN.finditer(instruction))
    if not matches:
        return [{
            "verb": "inspect",
            "target_phrase": instruction,
            "operation": "inspect_element",
            "required_role": "any",
        }]

    actions = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(instruction)
        phrase = instruction[match.end():end].strip(" ,.;:")
        phrase = _VALUE_SUFFIX.sub("", phrase)
        phrase = _CONNECTOR_END.sub("", phrase).strip(" ,.;:")
        phrase = _LEADING_PREPOSITION.sub("", phrase).strip()
        verb = re.sub(r"\s+", " ", match.group("verb").casefold())
        if verb in _INPUT_VERBS:
            operation, role = "focus_input", "input"
        elif verb in _SELECT_VERBS:
            operation, role = "select_control", "interactive_control"
        else:
            operation, role = "inspect_element", "any"
        actions.append({
            "verb": verb,
            "target_phrase": phrase,
            "operation": operation,
            "required_role": role,
        })
    return actions


def _score_candidate(target_tokens: set[str], label: str, inferred: bool) -> float:
    label_tokens = _tokens(label) - _STOP_WORDS
    if not target_tokens or not label_tokens:
        return 0.0
    overlap = len(target_tokens & label_tokens) / len(target_tokens)
    if overlap == 0:
        return 0.0
    score = min(1.0, overlap * 0.75 + 0.25)
    if inferred:
        score = max(0.0, score - 0.15)
    return round(score, 3)


def _match_action(
    action: dict[str, str],
    action_index: int,
    elements: list[dict[str, Any]],
    by_id: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any] | None, str | None]:
    target_tokens = _tokens(action["target_phrase"]) - _STOP_WORDS
    if not target_tokens:
        return [], None, "The action does not specify a target."

    candidates = []
    for element in elements:
        role = str(element.get("role") or "")
        if not element.get("actionable"):
            continue
        if action["required_role"] != "any" and role != action["required_role"]:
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
            "action_index": action_index,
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
    if not candidates:
        return [], None, (
            f"Action {action_index} target '{action['target_phrase']}' was not found "
            "as an actionable element in the current Screen Model."
        )
    if len(candidates) > 1 and candidates[0]["match_score"] - candidates[1]["match_score"] < 0.12:
        return candidates, None, (
            f"Action {action_index} target '{action['target_phrase']}' is ambiguous; "
            "more than one visible control is a plausible match."
        )

    selected = candidates[0]
    if selected["label"] == "(unlabelled)":
        return candidates, None, f"Action {action_index} matched an unlabelled control."
    if selected["label_is_inferred"]:
        return candidates, None, (
            f"Action {action_index} target label is inferred from spatial proximity; "
            "visually confirm it before planning this step."
        )
    return candidates, selected, None


def build_task_plan(
    instruction: str,
    screen_model: dict[str, Any],
    *,
    now: datetime | None = None,
    max_age_seconds: int = _DEFAULT_MAX_AGE_SECONDS,
) -> dict[str, Any]:
    """Build an ordered proposal from visible elements; never execute or invent targets."""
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
    actions = _parse_actions(instruction)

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
        for action_index, action in enumerate(actions, start=1):
            action_candidates, selected, issue = _match_action(
                action, action_index, elements, by_id
            )
            candidates.extend(action_candidates)
            if issue:
                blockers.append(issue)
                status = "needs_clarification" if "ambiguous" in issue or "inferred" in issue or "unlabelled" in issue else "blocked"
                # Do not propose later steps when an earlier step is unresolved.
                break

            previous_step = steps[-1]["step"] if steps else None
            steps.append({
                "step": action_index,
                "action_verb": action["verb"],
                "operation": action["operation"],
                "description": (
                    f"Proposed {action['verb']} target: {selected['label']}. "
                    "This is a plan only; no interaction has occurred."
                ),
                "target_element_id": selected["element_id"],
                "target_label": selected["label"],
                "target_bounds": selected["bounds"],
                "evidence_ids": selected["evidence_ids"],
                "depends_on": [previous_step] if previous_step is not None else [],
                "requires_user_approval": True,
            })
        else:
            status = "ready_for_approval" if steps else "blocked"

    # Defensive grounding: every proposed target and evidence reference must exist.
    evidence_ids = {
        str(evidence.get("id"))
        for element in elements
        for evidence in element.get("evidence", [])
        if evidence.get("id")
    }
    for step in steps:
        if step["target_element_id"] not in ids:
            raise ValueError("Planner generated a target absent from the Screen Model.")
        if any(evidence_id not in evidence_ids for evidence_id in step["evidence_ids"]):
            raise ValueError("Planner generated an evidence reference absent from the Screen Model.")
    for candidate in candidates:
        if candidate["element_id"] not in ids:
            raise ValueError("Planner generated a candidate absent from the Screen Model.")

    return {
        "schema": {"name": SCHEMA_NAME, "version": SCHEMA_VERSION},
        "created_at": requested_at.isoformat(),
        "screen_capture": {
            "captured_at": capture.get("captured_at"),
            "active_window": capture.get("active_window", "Unknown"),
        },
        "instruction": instruction,
        "goal": instruction or "No task instruction supplied",
        "status": status,
        "context": {
            "screen_kind": (screen_model.get("interpretation") or {}).get("screen_kind", "unknown"),
            "active_window": capture.get("active_window", "Unknown"),
            "screen_model_version": screen_model.get("schema", {}).get("version"),
        },
        "workflow_scope": "current_screen_only",
        "requested_action_count": len(actions) if instruction else 0,
        "planned_action_count": len(steps),
        "target_candidates": candidates,
        "steps": steps,
        "blockers": blockers,
        "continuation_policy": (
            "Only controls present in this capture can be planned. After an action changes "
            "the visible UI, capture a fresh Screen Model and create a new plan; future-screen "
            "controls are never inferred or fabricated."
        ),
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
