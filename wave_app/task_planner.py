"""Deterministic, read-only multi-step planning grounded in a Screen Model."""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from datetime import datetime, timezone
from typing import Any

SCHEMA_NAME = "wave.task_plan"
SCHEMA_VERSION = "1.2"
_DEFAULT_MAX_AGE_SECONDS = 30
_STOP_WORDS = {
    "a", "an", "the", "to", "on", "in", "at", "for", "from", "with",
    "please", "could", "would", "can", "me", "my", "i", "and", "then",
    "of", "into", "this", "that", "screen", "window", "app", "application",
    "click", "tap", "press", "select", "choose", "open", "launch", "go",
    "fill", "enter", "type", "write", "input", "set", "find", "locate",
    "show", "look", "read", "check", "review", "use", "button", "field",
    "textbox", "text", "box", "control", "folder", "directory", "file", "document",
}
_ACTION_PATTERN = re.compile(
    r"\b(?P<verb>double\s+click|double-click|right\s+click|right-click|go\s+to|scroll|type|enter|fill|write|click|tap|press|select|choose|open|launch)\b",
    re.IGNORECASE,
)
_INPUT_VERBS = {"type", "enter", "fill", "write"}
_SELECT_VERBS = {"click", "tap", "press", "select", "choose", "open", "launch", "go to"}
_DOUBLE_CLICK_VERBS = {"double click", "double-click"}
_RIGHT_CLICK_VERBS = {"right click", "right-click"}
_TARGET_KIND_SUFFIX = re.compile(r"\s+(?P<kind>folder|directory)$", re.IGNORECASE)
_SCROLL_DIRECTION = re.compile(r"^(up|down|left|right)\b", re.IGNORECASE)
_SCROLL_AMOUNT = re.compile(r"\b(?:by|for)\s+(\d+)\b", re.IGNORECASE)
_TARGET_KIND_PREFIX = re.compile(r"^(?:the\s+)?(?P<kind>folder|directory|file|document)\s+", re.IGNORECASE)
_DOUBLE_CLICK_SUFFIX = re.compile(r"\s+(?:twice|two\s+times)$", re.IGNORECASE)
_DOUBLE_CLICK_PREFIX = re.compile(r"^(?:twice|two\s+times)\s+(?:(?:on|at|the)\s+)*", re.IGNORECASE)
_CONNECTOR_END = re.compile(r"\s+(?:and\s+then|then|and)\s*$", re.IGNORECASE)
_LEADING_PREPOSITION = re.compile(r"^(?:(?:into|in|on|at|to|the|a|an)\s+)+", re.IGNORECASE)
_VALUE_CAPTURE = re.compile(r"\s+(?:with|as)\s+(.+)$", re.IGNORECASE)
_VALUE_SUFFIX = re.compile(r"\s+(?:with|as)\s+.+$", re.IGNORECASE)
_TOKEN_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)
# Keep "in" because it changes the meaning of labels such as "Sign in".
_POSITION_PREFIX = re.compile(r"^(top|upper|bottom|lower|leftmost|left|rightmost|right)\b\s*", re.IGNORECASE)
_MATCH_IGNORED_WORDS = (_STOP_WORDS - {"in"}) | {
    "menu", "link", "tab", "button", "checkbox", "radio", "toggle",
    "item", "dropdown", "option", "control", "top", "upper", "bottom",
    "lower", "leftmost", "rightmost",
}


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
    if not label and element.get("role") == "input" and str(element.get("element_type") or "").casefold() == "edit":
        # UIA directly identifies this as an editable control even when the document is empty.
        return "Editable text area", False
    return label or "(unlabelled)", inferred


def _parse_actions(instruction: str) -> list[dict[str, str]]:
    """Extract ordered actions, including explicit double-click and folder-open intent."""
    matches = list(_ACTION_PATTERN.finditer(instruction))
    if not matches:
        return [{
            "verb": "inspect",
            "target_phrase": instruction,
            "operation": "inspect_element",
            "required_role": "any",
            "position_hint": "",
            "target_kind": "",
        }]

    actions = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(instruction)
        phrase = instruction[match.end():end].strip(" ,.;:")
        phrase = _CONNECTOR_END.sub("", phrase).strip(" ,.;:")
        value_match = _VALUE_CAPTURE.search(phrase)
        text_value = value_match.group(1).strip().strip("\\\"'") if value_match else ""
        phrase = _VALUE_SUFFIX.sub("", phrase)
        phrase = _LEADING_PREPOSITION.sub("", phrase).strip()
        double_click_suffix = bool(_DOUBLE_CLICK_SUFFIX.search(phrase))
        double_click_prefix = bool(_DOUBLE_CLICK_PREFIX.match(phrase))
        phrase = _DOUBLE_CLICK_SUFFIX.sub("", phrase).strip()
        phrase = _DOUBLE_CLICK_PREFIX.sub("", phrase).strip()
        kind_match = _TARGET_KIND_PREFIX.match(phrase)
        target_kind = kind_match.group("kind").casefold() if kind_match else ""
        if kind_match:
            phrase = phrase[kind_match.end():].strip()
        else:
_TARGET_KIND_SUFFIX = re.compile(r"\s+(?P<kind>folder|directory)$", re.IGNORECASE)
            if suffix_match:
                target_kind = suffix_match.group("kind").casefold()
                phrase = phrase[:suffix_match.start()].strip()
        position_match = _POSITION_PREFIX.match(phrase)
        position_hint = position_match.group(1).casefold() if position_match else ""
        if position_match:
            phrase = phrase[position_match.end():].strip()
        verb = re.sub(r"\s+", " ", match.group("verb").casefold())
        scroll_direction = ""
        scroll_amount = 3
        if verb == "scroll":
_SCROLL_DIRECTION = re.compile(r"^(up|down|left|right)\b", re.IGNORECASE)
            scroll_direction = direction_match.group(1).casefold() if direction_match else ""
_SCROLL_AMOUNT = re.compile(r"\b(?:by|for)\s+(\d+)\b", re.IGNORECASE)
            if amount_match:
                scroll_amount = min(8, max(1, int(amount_match.group(1))))
            phrase = ""
            operation, role = "scroll", "any"
        elif verb in _RIGHT_CLICK_VERBS:
            operation, role = "right_click", "interactive_control"
        elif verb in _INPUT_VERBS:
            operation, role = ("type_text" if text_value else "focus_input"), "input"
        elif verb in _DOUBLE_CLICK_VERBS or double_click_suffix or double_click_prefix or (
            verb in {"open", "launch"} and target_kind in {"folder", "directory"}
        ):
            operation, role = "double_click", "interactive_control"
            if verb in {"open", "launch"} and target_kind in {"folder", "directory"}:
                verb = "open folder"
        elif verb in _SELECT_VERBS:
            operation, role = "select_control", "any"
        else:
            operation, role = "inspect_element", "any"
        actions.append({
            "verb": verb,
            "target_phrase": phrase,
            "operation": operation,
            "required_role": role,
            "position_hint": position_hint,
            "target_kind": target_kind,
            "text_value": text_value,
            "direction": scroll_direction,
            "amount": str(scroll_amount) if verb == "scroll" else "0",
        })
    return actions

def _match_tokens(value: str) -> set[str]:
    tokens = _tokens(value)
    ignored = set(_MATCH_IGNORED_WORDS)
    # Ignore misspelled generic UI descriptors such as "buttton".
    for token in tokens:
        if any(SequenceMatcher(None, token, word).ratio() >= 0.78 for word in (
            "button", "control", "checkbox", "textbox", "field", "link", "text"
        )):
            ignored.add(token)
    return tokens - ignored


def _score_candidate(target_tokens: set[str], label: str, inferred: bool) -> float:
    label_tokens = _match_tokens(label)
    if not target_tokens or not label_tokens:
        return 0.0
    intersection = len(target_tokens & label_tokens)
    if intersection == 0:
        return 0.0

    # Jaccard similarity penalizes labels that merely contain the requested
    # words plus unrelated qualifiers (e.g. "Sign in with Google").
    score = intersection / len(target_tokens | label_tokens)
    if inferred:
        score = max(0.0, score - 0.15)
    return round(score, 3)


def _same_physical_control(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """Detect duplicate detector records for one exact-labelled physical target.

    OCR text and UI Automation controls can describe the same visible button
    using different semantic roles. Role equality is therefore not required;
    exact normalized labels plus near-identical hitbox geometry are required.
    """
    if _normalised_label(left["label"]) != _normalised_label(right["label"]):
        return False

    a, b = left["bounds"], right["bounds"]
    ax1, ay1 = a["x"], a["y"]
    ax2, ay2 = ax1 + a["width"], ay1 + a["height"]
    bx1, by1 = b["x"], b["y"]
    bx2, by2 = bx1 + b["width"], by1 + b["height"]
    intersection_width = max(0, min(ax2, bx2) - max(ax1, bx1))
    intersection_height = max(0, min(ay2, by2) - max(ay1, by1))
    intersection = intersection_width * intersection_height
    area_a = a["width"] * a["height"]
    area_b = b["width"] * b["height"]
    smaller_area = min(area_a, area_b)
    if smaller_area <= 0:
        return False

    overlap_of_smaller = intersection / smaller_area
    center_a = (ax1 + a["width"] / 2, ay1 + a["height"] / 2)
    center_b = (bx1 + b["width"] / 2, by1 + b["height"] / 2)
    center_distance = (
        (center_a[0] - center_b[0]) ** 2 + (center_a[1] - center_b[1]) ** 2
    ) ** 0.5
    min_dimension = min(a["width"], a["height"], b["width"], b["height"])
    close_centres = center_distance <= max(8.0, min_dimension * 0.2)
    # OCR usually bounds only the glyphs, while UIA bounds the full button.
    # A fully contained text box is the same physical target even when the
    # button's label is left-aligned and the two centres are not close.
    smaller_is_contained = intersection >= smaller_area * 0.98
    return overlap_of_smaller >= 0.9 and (close_centres or smaller_is_contained)


def _normalised_label(value: str) -> str:
    return " ".join((value or "").casefold().split())


def _collapse_duplicate_candidates(
    candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Keep one precise representative for multiple records of one physical control."""
    groups: list[list[dict[str, Any]]] = []
    for candidate in candidates:
        matching_group = next(
            (
                group for group in groups
                if any(_same_physical_control(candidate, member) for member in group)
            ),
            None,
        )
        if matching_group is None:
            groups.append([candidate])
        else:
            matching_group.append(candidate)

    representatives = []
    for group in groups:
        # Prefer the tightest hitbox, then higher detector confidence, then stable ID.
        role_priority = {
            "interactive_control": 0,
            "input": 0,
            "ui_control": 1,
            "text": 2,
        }
        representative = min(
            group,
            key=lambda item: (
                role_priority.get(item["role"], 3),
                0 if item.get("actionable") else 1,
                item["bounds"]["width"] * item["bounds"]["height"],
                -item["confidence"],
                item["element_id"],
            ),
        )
        representatives.append(representative)
    return representatives


def _match_action(
    action: dict[str, str],
    action_index: int,
    elements: list[dict[str, Any]],
    by_id: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any] | None, str | None]:
    target_tokens = _match_tokens(action["target_phrase"])
    if not target_tokens:
        return [], None, "The action does not specify a target."

    candidates = []
    for element in elements:
        role = str(element.get("role") or "")
        evidence_sources = {
            str(item.get("source") or "").casefold()
            for item in (element.get("evidence") or [])
            if isinstance(item, dict)
        }
        evidence_sources.update(
            str(source).casefold() for source in (element.get("sources") or [])
        )
        has_direct_click_evidence = bool(evidence_sources.intersection({"uia", "dom"}))
        is_interactive_control = (
            role == "interactive_control"
            and bool(element.get("actionable"))
            and has_direct_click_evidence
        )
        is_input_target = (
            role == "input"
            and bool(element.get("actionable"))
            and action["operation"] in {"focus_input", "type_text", "inspect_element"}
        )
        is_visible_text_target = (
            action["operation"] in {"select_control", "click_text"}
            and role in {"text", "ui_control"}
            and bool(element.get("actionable"))
            and has_direct_click_evidence
            and bool(str(element.get("text") or "").strip())
        )
        if action["operation"] in {"double_click", "right_click"} and not is_interactive_control:
            continue
        if not (is_interactive_control or is_input_target or is_visible_text_target):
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
            "actionable": bool(element.get("actionable")),
            "match_score": score,
            "evidence_ids": [
                str(evidence["id"])
                for evidence in element.get("evidence", [])
                if evidence.get("id")
            ],
        })

    candidates = _collapse_duplicate_candidates(candidates)

    # If the requested words exactly identify a visible label after removing
    # generic UI descriptors, do not let broader labels such as
    # "Sign In using Google" compete with the exact "Sign In" target.
    exact_candidates = [
        item for item in candidates
        if _match_tokens(item["label"]) == target_tokens
    ]
    if exact_candidates:
        candidates = exact_candidates

    candidates.sort(key=lambda item: (item["match_score"], item["confidence"]), reverse=True)
    candidates = candidates[:10]
    if not candidates:
        return [], None, (
            f"Action {action_index} target '{action['target_phrase']}' was not found "
            "as visible text or a control in the current Screen Model."
        )
    best_score = candidates[0]["match_score"]
    plausible = [
        item for item in candidates
        if best_score - item["match_score"] < 0.12
    ]
    position_hint = action.get("position_hint", "")
    if len(plausible) > 1 and position_hint:
        def position_value(item: dict[str, Any]) -> float:
            bounds = item["bounds"]
            if position_hint in {"top", "upper"}:
                return bounds["y"] + bounds["height"] / 2
            if position_hint in {"bottom", "lower"}:
                return -(bounds["y"] + bounds["height"] / 2)
            if position_hint in {"left", "leftmost"}:
                return bounds["x"] + bounds["width"] / 2
            return -(bounds["x"] + bounds["width"] / 2)

        plausible.sort(key=position_value)
        first_position = position_value(plausible[0])
        second_position = position_value(plausible[1])
        if abs(second_position - first_position) >= 12:
            candidates = plausible
            selected = plausible[0]
        else:
            return plausible, None, (
                f"Action {action_index} target '{action['target_phrase']}' remains ambiguous; "
                f"the {position_hint} position does not distinguish the visible matches."
            )
    elif len(plausible) > 1:
        return candidates, None, (
            f"Action {action_index} target '{action['target_phrase']}' is ambiguous; "
            "more than one visible control is a plausible match. Add a position such as "
            "'top' or 'bottom' to distinguish them."
        )
    else:
        selected = plausible[0]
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
            selected_operation = (
                "click_text"
                if action["operation"] == "select_control" and selected["role"] in {"text", "ui_control"}
                else action["operation"]
            )
            description = f"Proposed {action['verb']} target: {selected['label']}. "
            if selected_operation == "click_text":
                description += (
                    "The target is directly observed visible text; whether it is actually "
                    "clickable cannot be verified from its label alone."
                )
            else:
                description += "This is a plan only; no interaction has occurred."
            steps.append({
                "step": action_index,
                "action_verb": action["verb"],
                "operation": selected_operation,
                "description": description,
                "target_element_id": selected["element_id"],
                "target_label": selected["label"],
                "target_bounds": selected["bounds"],
                "evidence_ids": selected["evidence_ids"],
                "text_value": action.get("text_value", ""),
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
