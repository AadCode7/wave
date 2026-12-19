"""Specialist pointer worker for WAVE's screen-grounded desktop workflow.

The worker resolves one mouse action from the user's intent and the current
Screen Model. It never performs desktop I/O; ActionExecutor remains the sole
input boundary after approval and fresh-screen validation.
"""
from __future__ import annotations

import re
from typing import Any

from wave_app.task_planner import build_task_plan
from wave_app.action_executor import _ALLOWED_KEY_CHORDS

_CLICKABLE_ROLES = {"interactive_control", "ui_control", "text"}
_DIRECT_SOURCES = {"uia", "dom"}
_DOUBLE_CLICK_INTENT = re.compile(r"\bdouble[\s-]+click\b|\bclick\b.{0,80}\b(?:twice|two\s+times)\b", re.I)
_RIGHT_CLICK_INTENT = re.compile(r"\bright[\s-]+click\b|\bcontext[\s-]+click\b", re.I)
_SCROLL_INTENT = re.compile(r"\bscroll\s+(up|down|left|right)\b", re.I)
_OPEN_FOLDER_INTENT = re.compile(
    r"\bopen\b.{0,100}\b(?:folder|directory)\b|\bopen\s+(?:the\s+)?(?:folder|directory)\b",
    re.I,
)
_OPEN_INTENT = re.compile(r"\b(?:open|launch)\b", re.I)
_DESKTOP_TITLES = {"desktop", "program manager", "windows desktop"}
_DESKTOP_ITEM_TYPES = {"listitem", "treeitem", "shortcut", "application", "folder", "directory"}


def build_clickable_screen_model(screen_model: dict[str, Any]) -> dict[str, Any]:
    """Project the current observation onto directly evidenced clickable elements."""
    clickable_elements: list[dict[str, Any]] = []
    for element in screen_model.get("elements") or []:
        if str(element.get("role") or "") not in _CLICKABLE_ROLES:
            continue
        label = " ".join(str(element.get("text") or "").split())
        if not label:
            continue
        bounds = element.get("bounds") or {}
        if not all(type(bounds.get(key)) is int for key in ("x", "y", "width", "height")):
            continue
        if bounds["width"] <= 0 or bounds["height"] <= 0:
            continue

        sources = {str(source).casefold() for source in (element.get("sources") or [])}
        sources.update(
            str(item.get("source") or "").casefold()
            for item in (element.get("evidence") or [])
            if isinstance(item, dict)
        )
        # OCR does not prove semantic clickability, but it does provide a
        # directly observed text hitbox that can be used for coordinate input.
        if not sources.intersection(_DIRECT_SOURCES | {"ocr"}):
            continue
        if element.get("actionable") is not True and not (
            str(element.get("role") or "") == "text" and "ocr" in sources
        ):
            continue
        clickable_elements.append(element)

    projected = dict(screen_model)
    projected["elements"] = clickable_elements
    return projected


def _is_desktop(screen_model: dict[str, Any]) -> bool:
    interpretation = screen_model.get("interpretation") or {}
    capture = screen_model.get("capture") or {}
    title = " ".join(str(capture.get("active_window") or "").casefold().split())
    return (
        str(interpretation.get("screen_kind") or "").casefold() == "desktop"
        or title in _DESKTOP_TITLES
    )


def _resolve_target(
    operation: str,
    target: str,
    screen_model: dict[str, Any],
) -> dict[str, Any]:
    clickable_model = build_clickable_screen_model(screen_model)
    if not clickable_model["elements"]:
        return {
            "status": "blocked",
            "reason": (
                "The current screen contains no labelled actionable controls with "
                "direct UI Automation or DOM evidence. OCR-only text is not enough "
                "to establish clickability."
            ),
            "candidate_count": 0,
        }

    # Never fuzzy-match at the action boundary. The supervisor must return
    # the exact observed label; otherwise a nearby or similar label could be
    # selected by the planner even though its coordinates are valid.
    wanted = " ".join(target.casefold().split())
    exact_matches = [
        element for element in clickable_model["elements"]
        if " ".join(str(element.get("text") or "").casefold().split()) == wanted
    ]
    if not exact_matches:
        return {
            "status": "blocked",
            "reason": (
                f"No exact visible-text match for '{target}' exists in the current screen capture. "
                "WAVE will not click a similar or nearby label."
            ),
            "candidate_count": 0,
        }
    clickable_model["elements"] = exact_matches

    plan = build_task_plan(f"{operation.replace('_', ' ')} {target}", clickable_model)
    if plan.get("status") != "ready_for_approval" or not plan.get("steps"):
        blockers = plan.get("blockers") or [
            "The requested target could not be uniquely resolved."
        ]
        return {
            "status": "blocked",
            "reason": " ".join(str(item) for item in blockers)[:700],
            "candidate_count": len(clickable_model["elements"]),
            "plan_status": plan.get("status", "blocked"),
        }

    step = plan["steps"][0]
    target_element = next(
        (
            element for element in clickable_model["elements"]
            if str(element.get("id")) == str(step["target_element_id"])
        ),
        {},
    )
    return {
        "status": "resolved",
        "reason": "",
        "candidate_count": len(clickable_model["elements"]),
        "target_element_id": step["target_element_id"],
        "target_label": step["target_label"],
        "target_role": str(target_element.get("role") or ""),
        "target_element_type": str(target_element.get("element_type") or "").casefold(),
        "screen_model": clickable_model,
        "step": step,
    }


def _requested_pointer_target(instruction: str) -> str:
    """Extract the object explicitly named by the user, not by the supervisor."""
    text = " ".join(str(instruction or "").split())
    quoted = re.search(
        r"\b(?:double[\s-]+click|right[\s-]+click|click|open|select|choose|tap)"
        r"\s+(?:(?:twice|two\s+times)\s+)?(?:on\s+)?(?:the\s+)?['\"]([^'\"]+)['\"]",
        text,
        re.IGNORECASE,
    )
    if quoted:
        value = quoted.group(1).strip()
    else:
        unquoted = re.search(
            r"\b(?:double[\s-]+click|right[\s-]+click|click|open|select|choose|tap)"
            r"\s+(?:(?:twice|two\s+times)\s+)?(?:on\s+)?(?:the\s+)?(.+?)(?:[.!?]|$)",
            text,
            re.IGNORECASE,
        )
        if not unquoted:
            return ""
        value = unquoted.group(1).strip()
    value = re.sub(r"^(?:folder|directory|file|item)\s+", "", value, flags=re.IGNORECASE)
    value = re.sub(r"\s+(?:folder|directory|file|item|twice|two\s+times)$", "", value, flags=re.IGNORECASE)
    return " ".join(value.casefold().split())

def resolve_pointer_action(
    action: dict[str, Any],
    instruction: str,
    screen_model: dict[str, Any],
) -> dict[str, Any]:
    """Resolve click, double-click, right-click or bounded scroll intent."""
    operation = str(action.get("operation") or "").strip().casefold()
    user_instruction = " ".join(str(instruction or "").split())

    if _RIGHT_CLICK_INTENT.search(user_instruction):
        operation = "right_click"
    elif _DOUBLE_CLICK_INTENT.search(user_instruction):
        operation = "double_click"
    elif scroll_match := _SCROLL_INTENT.search(user_instruction):
        operation = "scroll"
        action = {**action, "direction": scroll_match.group(1).casefold()}

    if operation == "scroll":
        direction = str(action.get("direction") or "").strip().casefold()
        if direction not in {"up", "down", "left", "right"}:
            return {
                "status": "blocked",
                "reason": "Scroll requires an explicit up, down, left or right direction.",
                "candidate_count": 0,
            }
        try:
            amount = int(action.get("amount") or 3)
        except (TypeError, ValueError):
            amount = 3
        amount = min(8, max(1, amount))
        normalized = {
            **action,
            "operation": "scroll",
            "target": "",
            "target_phrase": "",
            "verb": "scroll",
            "required_role": "any",
            "direction": direction,
            "amount": amount,
        }
        return {
            "status": "resolved",
            "reason": "",
            "candidate_count": 0,
            "action": normalized,
            "target_label": "",
            "target_role": "scroll_region",
        }

    if operation not in {"click", "double_click", "right_click"}:
        return {
            "status": "blocked",
            "reason": (
                "The Pointer Worker supports click, double-click, right-click and scroll; "
                f"received '{operation or 'missing operation'}'."
            ),
            "candidate_count": 0,
        }

    target = " ".join(
        str(action.get("target_phrase") or action.get("target") or "").split()
    )
    if not target:
        return {
            "status": "blocked",
            "reason": "The proposed mouse action has no target label.",
            "candidate_count": 0,
        }

    # The supervisor is not allowed to change the object named by the user.
    # Validate its proposed label against the original instruction before
    # resolving any coordinates. This prevents a real but unrelated OCR label
    # (for example Sheffield) from passing merely because it exists on screen.
    requested_target = _requested_pointer_target(user_instruction)
    normalized_proposal = re.sub(
        r"\s+(?:folder|directory|file|item)$", "", target, flags=re.IGNORECASE
    )
    normalized_proposal = " ".join(normalized_proposal.casefold().split())
    if requested_target and normalized_proposal != requested_target:
        return {
            "status": "blocked",
            "reason": (
                f"The user requested '{requested_target}', but the supervisor proposed "
                f"'{target}'. No target substitution is allowed."
            ),
            "candidate_count": 0,
        }

    explicit_double = bool(_DOUBLE_CLICK_INTENT.search(user_instruction))
    open_folder = bool(_OPEN_FOLDER_INTENT.search(user_instruction)) or (
        str(action.get("target_kind") or "").casefold() in {"folder", "directory"}
        and _OPEN_INTENT.search(user_instruction)
    )
    desktop_open = (
        operation in {"click", "double_click"}
        and bool(_OPEN_INTENT.search(user_instruction))
        and _is_desktop(screen_model)
    )
    if open_folder and operation == "click":
        operation = "double_click"

    if operation == "double_click" and not (explicit_double or open_folder or desktop_open):
        return {
            "status": "blocked",
            "reason": (
                "Double-click was proposed without explicit double-click intent or a "
                "desktop folder/application open request."
            ),
            "candidate_count": 0,
        }

    if operation == "right_click" and not _RIGHT_CLICK_INTENT.search(user_instruction):
        return {
            "status": "blocked",
            "reason": "Right-click is allowed only when explicitly requested by the user.",
            "candidate_count": 0,
        }

    if desktop_open and not (explicit_double or open_folder):
        operation = "double_click"

    outcome = _resolve_target(operation, target, screen_model)
    if outcome.get("status") != "resolved":
        return outcome

    if desktop_open and outcome.get("target_element_type") not in _DESKTOP_ITEM_TYPES:
        return {
            "status": "blocked",
            "reason": (
                "The desktop target is not identified as a folder, directory, shortcut, "
                "application or shell list item. WAVE will not infer a double-click."
            ),
            "candidate_count": outcome["candidate_count"],
        }

    normalized = {
        **action,
        "operation": operation,
        "verb": {
            "click": "click",
            "double_click": "double click",
            "right_click": "right click",
        }[operation],
        "required_role": "any" if operation == "click" else "interactive_control",
        "target": outcome["target_label"],
        "target_phrase": outcome["target_label"],
    }
    return {**outcome, "action": normalized}



def _typing_label_candidates(screen_model: dict[str, Any], label: str) -> list[dict[str, Any]]:
    """Return directly observed input candidates matching a form label.

    A label such as Email is commonly a separate StaticText/label element.
    Resolve it to a nearby editable control using UIA relationships and
    geometry, never by clicking the label or treating it as the input itself.
    """
    wanted = " ".join(str(label or "").casefold().split())
    if not wanted:
        return []
    elements = []
    for element in (screen_model.get("elements") or []):
        if element.get("role") != "input" or element.get("actionable") is not True:
            continue
        kind = str(element.get("element_type") or element.get("control_type") or "").casefold()
        # UIA frequently reports visually editable surfaces as Pane, Custom,
        # Group or an unnamed container. For label-to-field association, accept
        # those non-button UIA/DOM surfaces too; semantic type alone is not a
        # reliable indicator of editability. The later geometry + label match
        # and click-to-focus workflow supplies the stronger grounding.
        if kind in {"button", "hyperlink", "menuitem", "tab", "listitem", "treeitem", "checkbox", "radiobutton"}:
            continue
        bounds = element.get("bounds") or {}
        if not all(type(bounds.get(key)) is int for key in ("x", "y", "width", "height")):
            continue
        if bounds.get("width", 0) <= 0 or bounds.get("height", 0) <= 0:
            continue
        sources = {
            str(item.get("source") or "").casefold()
            for item in (element.get("evidence") or [])
            if isinstance(item, dict)
        }
        sources.update(str(source).casefold() for source in (element.get("sources") or []))
        # Screen-model normalization can merge OCR/UIA evidence. Trust the
        # original source list rather than requiring one evidence item only.
        if not sources.intersection({"uia", "dom"}):
            continue
        elements.append(element)
    labels = [
        element for element in (screen_model.get("elements") or [])
        if " ".join(str(element.get("text") or "").casefold().split()) == wanted
        and element.get("role") in {"text", "ui_control", "interactive_control"}
        and (
            bool(set(str(source).casefold() for source in (element.get("sources") or []))
                .intersection({"uia", "dom"}))
            or any(
                str(item.get("source") or "").casefold() in {"uia", "dom"}
                for item in (element.get("evidence") or [])
                if isinstance(item, dict)
            )
        )
    ]
    if not elements or not labels:
        return []

    scored: list[tuple[float, dict[str, Any]]] = []
    for field in elements:
        fb = field["bounds"]
        fx, fy = fb["x"] + fb["width"] / 2, fb["y"] + fb["height"] / 2
        for label_element in labels:
            lb = label_element["bounds"]
            lx, ly = lb["x"] + lb["width"] / 2, lb["y"] + lb["height"] / 2
            horizontal_overlap = max(
                0, min(fb["x"] + fb["width"], lb["x"] + lb["width"])
                - max(fb["x"], lb["x"])
            )
            vertical_gap = min(
                abs(fb["y"] - (lb["y"] + lb["height"])),
                abs(lb["y"] - (fb["y"] + fb["height"])),
            )
            horizontal_gap = min(
                abs(fb["x"] - (lb["x"] + lb["width"])),
                abs(lb["x"] - (fb["x"] + fb["width"])),
            )
            # Prefer the common form layout: label directly above a textbox
            # with aligned left edges or overlapping horizontal span.
            same_column = horizontal_overlap > 0 or abs(fb["x"] - lb["x"]) <= max(28, lb["width"] // 3)
            below_label = fb["y"] >= lb["y"] + lb["height"] - 4
            close = vertical_gap <= max(100, lb["height"] * 5) if same_column else horizontal_gap <= 90
            if not (same_column and below_label and close):
                continue
            distance = abs(fb["y"] - (lb["y"] + lb["height"])) + abs(fb["x"] - lb["x"]) * 0.25
            scored.append((distance, field))

    if not scored:
        return []
    scored.sort(key=lambda item: item[0])
    best_distance = scored[0][0]
    best = []
    seen_ids = set()
    for distance, field in scored:
        if distance > best_distance + 12:
            break
        field_id = str(field.get("id") or "")
        if field_id not in seen_ids:
            best.append(field)
            seen_ids.add(field_id)
    return best


def _typing_control_candidates(screen_model: dict[str, Any]) -> list[dict[str, Any]]:
    """Collect grounded edit controls from UIA/DOM, focused control, and app profiles."""
    candidates = []
    for element in screen_model.get("elements") or []:
        if element.get("role") != "input" or element.get("actionable") is not True:
            continue
        kind = str(element.get("element_type") or element.get("control_type") or "").casefold()
        bounds = element.get("bounds") or {}
        if not all(type(bounds.get(key)) is int for key in ("x", "y", "width", "height")):
            continue
        if bounds.get("width", 0) <= 0 or bounds.get("height", 0) <= 0:
            continue
        sources = {
            str(item.get("source") or "").casefold()
            for item in (element.get("evidence") or [])
            if isinstance(item, dict)
        }
        sources.update(str(source).casefold() for source in (element.get("sources") or []))
        focused = any(
            isinstance(item, dict)
            and str(item.get("id") or "") == "uia_focused_editable"
            and str(item.get("source") or "").casefold() == "uia"
            for item in (element.get("evidence") or [])
        )
        # Treat an observed UIA/DOM surface as a possible focus target even
        # when its provider gives it a non-editable type (Pane/Custom/Group).
        # Exclude controls that are plainly actions rather than text surfaces.
        non_text_controls = {
            "button", "hyperlink", "menuitem", "tab", "listitem", "treeitem",
            "checkbox", "radiobutton", "slider", "scrollbar", "toolbar",
        }
        directly_grounded = (
            ("uia" in sources and kind not in non_text_controls)
            or ("dom" in sources and kind not in non_text_controls)
            or ("app_profile" in sources and kind == "document_canvas" and notepad_foreground)
            or focused
        )
        if directly_grounded:
            candidates.append(element)
    return candidates


def _typing_target_matches(element: dict[str, Any], target: str) -> bool:
    """Match a requested app/field name to control metadata, not its label hitbox."""
    wanted = " ".join(str(target or "").casefold().split())
    if not wanted:
        return False
    metadata = [
        str(element.get("text") or ""),
        str(element.get("name") or ""),
        str(element.get("automation_id") or ""),
        str(element.get("element_type") or ""),
        str(element.get("control_type") or ""),
        str(element.get("placeholder") or ""),
        str(element.get("help_text") or ""),
    ]
    evidence = element.get("evidence") or []
    metadata.extend(
        str(item.get("text") or "") for item in evidence if isinstance(item, dict)
    )
    normalized = [" ".join(value.casefold().split()) for value in metadata if value]
    if wanted in normalized:
        return True
    # UIA commonly exposes names such as SearchBox, EmailInput or
    # MessageTextBox. Split camel-case and match semantic control tokens.
    tokenized = [
        " ".join(re.sub(r"([a-z])([A-Z])", r"\\1 \\2", value).casefold().split())
        for value in metadata if value
    ]
    if any(wanted in value.split() for value in tokenized):
        return True
    control_kind = " ".join(str(element.get("element_type") or "").casefold().split())
    aliases = {
        "search": {"searchbox", "search field", "search input"},
        "email": {"email input", "email textbox", "email field"},
        "message": {"message input", "message textbox", "message field"},
        "password": {"password input", "password textbox", "password field"},
        "username": {"username input", "username textbox", "username field"},
    }
    if wanted in aliases and control_kind in aliases[wanted]:
        return True
    # Generic destinations refer to the currently focused edit control.
    return wanted in {
        "text box", "textbox", "text field", "input field", "search box",
        "searchbox", "search field", "message box", "editor", "document",
        "document area", "text area", "editable area", "current field",
        "focused field", "focused input", "focused textbox",
    }


def resolve_text_entry_action(action: dict[str, Any], screen_model: dict[str, Any]) -> dict[str, Any]:
    """Resolve typing only against directly observed editable controls."""
    operation = str(action.get("operation") or "").strip().casefold()
    if operation not in {"type_text", "focus_input"}:
        return {"status": "blocked", "reason": f"Unsupported text-entry operation: {operation}", "candidate_count": 0}
    target = " ".join(str(action.get("target_phrase") or action.get("target") or "").split())
    value = action.get("text_value", action.get("value", ""))
    value = "" if value is None else str(value)
    if operation == "type_text" and not value:
        return {"status": "blocked", "reason": "The typing proposal has no exact text value.", "candidate_count": 0}
    if len(value) > 2000 or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return {"status": "blocked", "reason": "Text entry accepts up to 2,000 single-line characters.", "candidate_count": 0}

    # Build a unified list of grounded typing surfaces. OCR text alone is
    # deliberately excluded because it can be a nearby label, button or title.
    editable = _typing_control_candidates(screen_model)
    active_title_for_profile = " ".join(str(
        (screen_model.get("capture") or {}).get("active_window") or ""
    ).casefold().split())
    notepad_foreground = "notepad" in active_title_for_profile or any(
        item.get("foreground") is True
        and "notepad" in " ".join(str(item.get("title") or "").casefold().split())
        for item in ((screen_model.get("capture") or {}).get("application_windows") or [])
    )
    if not notepad_foreground:
        editable = [
            element for element in editable
            if not (
                str(element.get("element_type") or "").casefold() == "document_canvas"
                and (
                    "app_profile" in {
                        str(item.get("source") or "").casefold()
                        for item in (element.get("evidence") or []) if isinstance(item, dict)
                    }
                    or "app_profile" in {
                        str(source).casefold() for source in (element.get("sources") or [])
                    }
                )
            )
        ]
    focused_editable = [
        element for element in editable
        if any(
            isinstance(item, dict)
            and str(item.get("id") or "") == "uia_focused_editable"
            and str(item.get("source") or "").casefold() == "uia"
            for item in (element.get("evidence") or [])
        )
    ]
    generic_targets = {
        "", "editable text area", "focused text field", "current text field",
        "focused field", "current field", "text field", "input field",
    }
    # A form field is often named by a separate label above it (e.g. Email).
    # Map that label to the nearby real input; never click/type into the label.
    if target and target.casefold() not in generic_targets:
        label_candidates = _typing_label_candidates(screen_model, target)
        if len(label_candidates) == 1:
            field = label_candidates[0]
            evidence_ids = [
                str(item.get("id")) for item in (field.get("evidence") or [])
                if isinstance(item, dict) and item.get("id")
            ]
            bounds = dict(field.get("bounds") or {})
            field_label = str(field.get("text") or f"Visual input surface near: {target}")
            step = {
                "operation": operation,
                "target_element_id": str(field.get("id") or ""),
                "target_label": field_label,
                "target_bounds": bounds,
                "evidence_ids": evidence_ids,
                "text_value": value,
                "grounding_method": "label_to_nearby_input",
                "associated_label": target,
            }
            normalized = {
                **action,
                "operation": operation,
                "target": field_label,
                "target_phrase": field_label,
                "text_value": value,
                "value": value,
                "required_role": "input",
            }
            return {
                "status": "resolved",
                "reason": "",
                "candidate_count": 1,
                "target_element_id": step["target_element_id"],
                "target_label": field_label,
                "target_role": "input",
                "screen_model": {
                    **screen_model,
                    "elements": [field] + [
                        element for element in (screen_model.get("elements") or [])
                        if " ".join(str(element.get("text") or "").casefold().split())
                        == " ".join(target.casefold().split())
                    ],
                },
                "step": step,
                "action": normalized,
                "grounding_method": "label_to_nearby_input",
            }
        if len(label_candidates) > 1:
            return {
                "status": "blocked",
                "reason": f"Several editable fields appear near the label '{target}'. WAVE needs a clearer target.",
                "candidate_count": len(label_candidates),
            }
    active_title_for_focus = " ".join(str(
        (screen_model.get("capture") or {}).get("active_window") or ""
    ).casefold().split())
    target_is_foreground_app = bool(target) and target.casefold() in active_title_for_focus
    if len(focused_editable) == 1 and (
        target.casefold() in generic_targets or target_is_foreground_app
    ):
        field = focused_editable[0]
        bounds = dict(field.get("bounds") or {})
        evidence_ids = [
            str(item.get("id")) for item in (field.get("evidence") or [])
            if isinstance(item, dict) and item.get("id")
        ]
        label = str(field.get("text") or "Editable text area")
        step = {
            "operation": operation,
            "target_element_id": str(field.get("id") or ""),
            "target_label": label,
            "target_bounds": bounds,
            "evidence_ids": evidence_ids,
            "text_value": value,
        }
        normalized = {
            **action,
            "operation": operation,
            "target": label,
            "target_phrase": label,
            "text_value": value,
            "value": value,
            "required_role": "input",
        }
        return {
            "status": "resolved",
            "reason": "",
            "candidate_count": 1,
            "target_element_id": step["target_element_id"],
            "target_label": label,
            "target_role": "input",
            "screen_model": {**screen_model, "elements": [field]},
            "step": step,
            "action": normalized,
        }

    if not target:
        return {"status": "blocked", "reason": "The typing proposal has no editable-field target and no uniquely focused editable control was observed.", "candidate_count": 0}

    editable = []
    for element in screen_model.get("elements") or []:
        if element.get("role") != "input" or element.get("actionable") is not True:
            continue
        evidence = [item for item in (element.get("evidence") or []) if isinstance(item, dict)]
        sources = {str(item.get("source") or "").casefold() for item in evidence}
        sources.update(str(source).casefold() for source in (element.get("sources") or []))
        kind = str(element.get("element_type") or "").casefold()
        direct = (
            ("uia" in sources and kind in {"edit", "document", "document_canvas", "searchbox", "textbox", "text_box"})
            or ("dom" in sources and kind in {"input", "textarea", "textbox", "edit"})
            or ("app_profile" in sources and kind == "document_canvas")
        )
        bounds = element.get("bounds") or {}
        valid = all(type(bounds.get(k)) is int for k in ("x", "y", "width", "height"))
        if direct and valid and bounds["width"] > 0 and bounds["height"] > 0:
            editable.append(element)
    # Application-profile fallback: do not require UIA/OCR to expose an Edit
    # control. Use the measured client rectangle of a uniquely identified app
    # window and a stable, app-specific interaction zone. This is intentionally
    # a coordinate strategy (Ultron-style), not a fabricated editable control.
    app_windows = (screen_model.get("capture") or {}).get("application_windows") or []
    profile_name = ""
    profile_window = None
    normalized_target = target.casefold()
    if any(token in normalized_target for token in ("notepad", "text editor", "document")):
        profile_name = "notepad_canvas"
        matches = [
            item for item in app_windows
            if "notepad" in " ".join(str(item.get("title") or "").casefold().split())
            or str(item.get("process_name") or "").casefold() in {"notepad.exe", "notepad++.exe"}
        ]
    elif any(token in normalized_target for token in ("file explorer", "explorer", "folder window")):
        profile_name = "explorer_location"
        matches = [
            item for item in app_windows
            if str(item.get("process_name") or "").casefold() == "explorer.exe"
            or "file explorer" in " ".join(str(item.get("title") or "").casefold().split())
        ]
    elif any(token in normalized_target for token in ("chrome", "browser", "address bar", "search bar")):
        profile_name = "browser_address"
        matches = [
            item for item in app_windows
            if str(item.get("process_name") or "").casefold() in {"chrome.exe", "msedge.exe", "firefox.exe"}
            or any(browser in " ".join(str(item.get("title") or "").casefold().split()) for browser in ("chrome", "edge", "firefox"))
        ]
    else:
        matches = []
    if len(matches) == 1:
        profile_window = matches[0]
    if profile_window:
        client = profile_window.get("client_bounds") or profile_window.get("bounds") or {}
        if all(type(client.get(key)) is int for key in ("x", "y", "width", "height")) and client["width"] > 0 and client["height"] > 0:
            if profile_name == "notepad_canvas":
                zone = {"x": client["x"] + int(client["width"] * 0.50), "y": client["y"] + int(client["height"] * 0.45)}
                label = "Notepad document canvas"
            else:
                # Explorer and browsers: stable address/location bar region.
                zone = {"x": client["x"] + int(client["width"] * 0.50), "y": client["y"] + int(client["height"] * 0.065)}
                label = "Application location bar"
            synthetic = {
                "id": "app_profile_" + profile_name,
                "role": "input",
                "element_type": "document_canvas" if profile_name == "notepad_canvas" else "app_profile_input",
                "text": label,
                "name": label,
                "automation_id": profile_name,
                "bounds": {"x": zone["x"] - 8, "y": zone["y"] - 8, "width": 16, "height": 16},
                "actionable": True,
                "sources": ["app_profile"],
                "evidence": [{"id": "app_profile_" + profile_name, "source": "app_profile", "text": label}],
                "app_profile": profile_name,
                "window_title": str(profile_window.get("title") or ""),
            }
            step = {
                "operation": operation,
                "target_element_id": synthetic["id"],
                "target_label": label,
                "target_bounds": dict(synthetic["bounds"]),
                "evidence_ids": ["app_profile_" + profile_name],
                "text_value": value,
                "grounding_method": "app_profile_coordinates",
                "app_profile": profile_name,
                "target_window_title": str(profile_window.get("title") or ""),
            }
            normalized = {
                **action, "operation": operation, "target": label, "target_phrase": label,
                "text_value": value, "value": value, "required_role": "input",
                "app_profile": profile_name, "target_window_title": str(profile_window.get("title") or ""),
            }
            return {
                "status": "resolved", "reason": "", "candidate_count": 1,
                "target_element_id": synthetic["id"], "target_label": label,
                "target_role": "input", "screen_model": {**screen_model, "elements": [synthetic]},
                "step": step, "action": normalized, "grounding_method": "app_profile_coordinates",
            }

    if not editable:
        return {
            "status": "blocked",
            "reason": "No UIA input found; WAVE also tried its fixed app interaction zones but could not uniquely identify a target window.",
            "candidate_count": 0,
        }

    # If the user named a specific input by its UIA/DOM metadata (e.g.
    # Search, Email, Message), match that control directly before trying
    # label-to-nearby-field geometry. Never use a static label's own bounds.
    direct_named = [
        element for element in editable
        if target and _typing_target_matches(element, target)
    ]
    if len(direct_named) == 1:
        field = direct_named[0]
        evidence_ids = [
            str(item.get("id")) for item in (field.get("evidence") or [])
            if isinstance(item, dict) and item.get("id")
        ]
        bounds = dict(field.get("bounds") or {})
        field_label = str(field.get("text") or target)
        step = {
            "operation": operation,
            "target_element_id": str(field.get("id") or ""),
            "target_label": field_label,
            "target_bounds": bounds,
            "evidence_ids": evidence_ids,
            "text_value": value,
        }
        normalized = {
            **action,
            "operation": operation,
            "target": field_label,
            "target_phrase": field_label,
            "text_value": value,
            "value": value,
            "required_role": "input",
        }
        return {
            "status": "resolved",
            "reason": "",
            "candidate_count": 1,
            "target_element_id": step["target_element_id"],
            "target_label": field_label,
            "target_role": "input",
            "screen_model": {**screen_model, "elements": [field]},
            "step": step,
            "action": normalized,
            "grounding_method": "direct_input_metadata",
        }
    if len(direct_named) > 1:
        return {
            "status": "blocked",
            "reason": f"Several editable controls match '{target}'. WAVE will not guess which one to use.",
            "candidate_count": len(direct_named),
        }

    # A verified Notepad process gets a semantic document-canvas target even
    # when Windows UI Automation exposes no Edit/Document node. In that case,
    # the application profile is the grounding evidence: click inside the
    # measured client-area canvas, then send the exact requested text.
    notepad_canvas = [
        element for element in editable
        if str(element.get("element_type") or "").casefold() == "document_canvas"
        and (
            "app_profile" in {
                str(item.get("source") or "").casefold()
                for item in (element.get("evidence") or []) if isinstance(item, dict)
            }
            or "app_profile" in {
                str(source).casefold() for source in (element.get("sources") or [])
            }
        )
    ]
    active_title = " ".join(str(
        (screen_model.get("capture") or {}).get("active_window") or ""
    ).casefold().split())
    app_windows = (screen_model.get("capture") or {}).get("application_windows") or []
    notepad_is_foreground = (
        "notepad" in active_title
        or any(
            item.get("foreground") is True
            and "notepad" in " ".join(str(item.get("title") or "").casefold().split())
            for item in app_windows
        )
    )
    if not notepad_is_foreground:
        # A Notepad profile is valid only while Notepad is the foreground app.
        # Do not let the generic fuzzy planner reuse that canvas for a different
        # active application just because both labels contain a matching token.
        editable = [
            element for element in editable
            if not (
                str(element.get("element_type") or "").casefold() == "document_canvas"
                and (
                    any(
                        str(item.get("source") or "").casefold() == "app_profile"
                        for item in (element.get("evidence") or []) if isinstance(item, dict)
                    )
                    or "app_profile" in {
                        str(source).casefold() for source in (element.get("sources") or [])
                    }
                )
            )
        ]
        notepad_canvas = []
        if not editable:
            return {
                "status": "blocked",
                "reason": "The Notepad document canvas is not a valid target because Notepad is not the foreground application.",
                "candidate_count": 0,
            }
    if len(notepad_canvas) == 1 and notepad_is_foreground and (
        "notepad" in target.casefold()
        or target.casefold() == "notepad document canvas"
    ):
        canvas = notepad_canvas[0]
        evidence_ids = [
            str(item.get("id")) for item in (canvas.get("evidence") or [])
            if isinstance(item, dict) and item.get("id")
        ]
        bounds = dict(canvas.get("bounds") or {})
        step = {
            "operation": operation,
            "target_element_id": str(canvas.get("id") or ""),
            "target_label": str(canvas.get("text") or "Notepad document canvas"),
            "target_bounds": bounds,
            "evidence_ids": evidence_ids,
            "text_value": value,
            "grounding_method": "notepad_document_canvas",
        }
        normalized = {
            **action,
            "operation": operation,
            "target": step["target_label"],
            "target_phrase": step["target_label"],
            "text_value": value,
            "value": value,
            "required_role": "input",
        }
        return {
            "status": "resolved",
            "reason": "",
            "candidate_count": 1,
            "target_element_id": step["target_element_id"],
            "target_label": step["target_label"],
            "target_role": "input",
            "screen_model": {**screen_model, "elements": [canvas]},
            "step": step,
            "action": normalized,
            "grounding_method": "notepad_document_canvas",
        }

    projected = dict(screen_model)
    projected["elements"] = editable
    instruction = f"type into {target}" + (f" with {value}" if operation == "type_text" else "")
    plan = build_task_plan(instruction, projected)
    if plan.get("status") != "ready_for_approval" or not plan.get("steps"):
        blockers = plan.get("blockers") or ["The editable target could not be uniquely resolved."]
        return {
            "status": "blocked",
            "reason": " ".join(str(item) for item in blockers)[:700],
            "candidate_count": len(editable),
            "plan_status": plan.get("status", "blocked"),
        }

    step = dict(plan["steps"][0])
    step["operation"] = operation
    step["text_value"] = value
    normalized = {
        **action,
        "operation": operation,
        "target": step["target_label"],
        "target_phrase": step["target_label"],
        "text_value": value,
        "value": value,
        "required_role": "input",
    }
    return {
        "status": "resolved",
        "reason": "",
        "candidate_count": len(editable),
        "target_element_id": step["target_element_id"],
        "target_label": step["target_label"],
        "target_role": "input",
        "screen_model": projected,
        "step": step,
        "action": normalized,
    }



_KEY_COMMAND = re.compile(
    r"\b(?:press|hit|tap)\s+(?:the\s+)?([A-Za-z]+(?:\s*\+\s*[A-Za-z]+)*)\b",
    re.IGNORECASE,
)


def resolve_keyboard_action(
    action: dict[str, Any],
    instruction: str,
) -> dict[str, Any]:
    """Ground a key press in explicit user wording and the executor allowlist."""
    match = _KEY_COMMAND.search(" ".join(str(instruction or "").split()))
    if not match:
        return {
            "status": "blocked",
            "reason": "Keyboard input requires an explicit user command such as 'press Enter' or 'press Ctrl+L'.",
        }

    requested = "+".join(part.strip().upper() for part in match.group(1).split("+"))
    proposed = "+".join(
        part.strip().upper()
        for part in str(action.get("key") or requested).split("+")
    )
    if requested not in _ALLOWED_KEY_CHORDS:
        return {
            "status": "blocked",
            "reason": f"The requested key combination '{requested}' is not in WAVE's keyboard allowlist.",
        }
    if proposed != requested:
        return {
            "status": "blocked",
            "reason": (
                f"The user requested '{requested}', but the supervisor proposed '{proposed}'. "
                "WAVE will not substitute a different key combination."
            ),
        }

    normalized = {**action, "operation": "press_key", "key": requested}
    return {
        "status": "resolved",
        "reason": "",
        "action": normalized,
        "key": requested,
    }


def resolve_click_target(
    action: dict[str, Any],
    screen_model: dict[str, Any],
) -> dict[str, Any]:
    """Backward-compatible click-only resolver used by existing tests."""
    target = str(action.get("target_phrase") or action.get("target") or "")
    return resolve_pointer_action(action, f"click {target}", screen_model)
