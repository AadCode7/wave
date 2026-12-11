"""Explicitly approved, single-step desktop mouse actions."""
from __future__ import annotations

import platform
import time
from datetime import datetime, timezone
from typing import Any

from wave_app.freshness import screen_freshness_checks_skipped


class ActionExecutionError(RuntimeError):
    """Raised when a proposed desktop action cannot be safely executed."""


def get_foreground_window_title() -> str:
    """Return the current Windows foreground-window title."""
    if platform.system() != "Windows":
        raise ActionExecutionError("Desktop execution is currently supported only on Windows.")
    import ctypes

    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    length = user32.GetWindowTextLengthW(hwnd)
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value.strip()



def _activate_application_window(title: str) -> str:
    """Restore and foreground one uniquely titled, visible top-level window."""
    if platform.system() != "Windows":
        raise ActionExecutionError("Application activation is supported only on Windows.")
    import ctypes

    user32 = ctypes.windll.user32
    matches: list[int] = []
    wanted = " ".join(str(title or "").split()).casefold()
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def visit(hwnd, _lparam):
        handle = int(hwnd)
        if not user32.IsWindowVisible(handle):
            return True
        length = int(user32.GetWindowTextLengthW(handle))
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(handle, buffer, length + 1)
        if " ".join(buffer.value.split()).casefold() == wanted:
            matches.append(handle)
        return True

    callback = callback_type(visit)
    user32.EnumWindows(callback, 0)
    if not matches:
        raise ActionExecutionError("The requested application window is no longer available.")
    if len(matches) != 1:
        raise ActionExecutionError(
            "More than one open window has that exact title. WAVE cannot safely choose between them."
        )
    handle = matches[0]
    if user32.IsIconic(handle):
        user32.ShowWindow(handle, 9)  # SW_RESTORE
    user32.BringWindowToTop(handle)
    user32.SetForegroundWindow(handle)
    time.sleep(0.15)
    actual = get_foreground_window_title()
    if actual.casefold() != wanted:
        raise ActionExecutionError(
            "Windows did not grant foreground focus to the requested application. "
            "No typing or clicking was attempted."
        )
    return actual


def _parse_capture_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _resolve_target(step: dict[str, Any], screen_model: dict[str, Any]) -> dict[str, Any]:
    if screen_model.get("schema", {}).get("name") != "wave.screen_model":
        raise ActionExecutionError("The current capture is not a recognized WAVE Screen Model.")
    if screen_model.get("schema", {}).get("version") != "1.1":
        raise ActionExecutionError("Only Screen Model version 1.1 can be used for execution.")

    target_id = str(step.get("target_element_id") or "")
    elements = screen_model.get("elements") or []
    matches = [item for item in elements if str(item.get("id") or "") == target_id]
    operation = step.get("operation")
    expected_roles = {
        "focus_input": {"input"},
        "type_text": {"input"},
        "select_control": {"interactive_control", "input"},
        "double_click": {"interactive_control"},
        # A user-selected text hit can originate from OCR or a non-actionable
        # UIA node. The click is still a coordinate click on directly observed
        # text, not a claim that the text is a semantic hyperlink.
        "click_text": {"text", "ui_control"},
    }.get(operation)
    if expected_roles is None:
        raise ActionExecutionError(
            "This executor supports focusing an input, selecting a UI control, "
            "double-clicking a UI control, or clicking explicitly named visible text."
        )
    proposed_label = " ".join(str(step.get("target_label") or "").split())
    planned_bounds = step.get("target_bounds") or {}
    target = matches[0] if len(matches) == 1 else None
    has_planned_bounds = all(
        type(planned_bounds.get(key)) is int
        for key in ("x", "y", "width", "height")
    )
    planned_center = (
        planned_bounds["x"] + planned_bounds["width"] / 2,
        planned_bounds["y"] + planned_bounds["height"] / 2,
    ) if has_planned_bounds else None
    screen = (screen_model.get("capture") or {}).get("screen") or {}
    screen_width, screen_height = screen.get("width", 0), screen.get("height", 0)
    max_distance = max(20.0, min(screen_width, screen_height) * 0.015)

    def label_matches(item: dict[str, Any]) -> bool:
        observed = " ".join(str(item.get("text") or "").split())
        if not observed and operation in {"focus_input", "type_text"} and item.get("role") == "input":
            kind = str(item.get("element_type") or "").casefold()
            sources = {str(entry.get("source") or "").casefold() for entry in item.get("evidence") or []}
            state = item.get("state") or {}
            placeholder = str(state.get("placeholder") or state.get("aria_label") or "").strip()
            semantic_labels = {
                "edit": "editable text area" if "uia" in sources else "",
                "document_canvas": "notepad document canvas" if "app_profile" in sources else "",
                "textarea": "unlabelled text area",
                "text_area": "unlabelled text area",
                "document": "unlabelled text area",
                "input": "unlabelled input field",
                "textbox": "unlabelled input field",
                "text": "unlabelled input field",
            }
            semantic = placeholder.casefold() if placeholder else semantic_labels.get(kind, "")
            if semantic and semantic == proposed_label.casefold():
                return True
        return bool(observed) and observed.casefold() == proposed_label.casefold()

    def position_distance(item: dict[str, Any]) -> float:
        bounds = item.get("bounds") or {}
        if planned_center is None or not all(
            type(bounds.get(key)) is int for key in ("x", "y", "width", "height")
        ):
            return float("inf")
        center = (
            bounds["x"] + bounds["width"] / 2,
            bounds["y"] + bounds["height"] / 2,
        )
        return (
            (center[0] - planned_center[0]) ** 2
            + (center[1] - planned_center[1]) ** 2
        ) ** 0.5

    # UIA traversal order can change between scans. Re-identify by exact
    # observed label + role + original position if the ID moved or changed.
    target_needs_revalidation = (
        target is None
        or target.get("role") not in expected_roles
        or not label_matches(target)
        or (has_planned_bounds and position_distance(target) > max_distance)
    )
    if target_needs_revalidation:
        if not has_planned_bounds:
            raise ActionExecutionError(
                "The target ID changed and the plan has no valid original position for revalidation."
            )
        revalidated = []
        for item in elements:
            if item.get("role") not in expected_roles or not label_matches(item):
                continue
            if operation == "click_text":
                direct_evidence = any(
                    entry.get("source") in {"ocr", "uia"}
                    and " ".join(str(entry.get("text") or "").split()).casefold()
                        == proposed_label.casefold()
                    for entry in item.get("evidence") or []
                )
                if not direct_evidence:
                    continue
            elif not item.get("actionable"):
                continue
            distance = position_distance(item)
            if distance <= max_distance:
                revalidated.append((distance, item))
        revalidated.sort(key=lambda pair: pair[0])
        if not revalidated:
            raise ActionExecutionError(
                "The planned control could not be re-identified by its exact label and original position. "
                "No click was sent; scan again and review the target."
            )
        if len(revalidated) > 1 and revalidated[1][0] - revalidated[0][0] < 4.0:
            raise ActionExecutionError(
                "More than one control matches the planned label and position. No click was sent."
            )
        target = revalidated[0][1]

    if target.get("role") not in expected_roles:
        raise ActionExecutionError("The target role no longer matches the proposed operation.")

    actual_label = " ".join(str(target.get("text") or "").split())
    semantic_edit_target = (
        not actual_label
        and operation in {"focus_input", "type_text"}
        and proposed_label.casefold() == "editable text area"
        and target.get("role") == "input"
        and str(target.get("element_type") or "").casefold() == "edit"
        and any(entry.get("source") == "uia" for entry in target.get("evidence") or [])
    )
    semantic_document_target = (
        operation in {"focus_input", "type_text"}
        and proposed_label.casefold() == "notepad document canvas"
        and target.get("role") == "input"
        and str(target.get("element_type") or "").casefold() == "document_canvas"
        and any(entry.get("source") == "app_profile" for entry in target.get("evidence") or [])
    )
    semantic_unlabelled_input = (
        operation in {"focus_input", "type_text"}
        and target.get("role") == "input"
        and not actual_label
        and proposed_label.casefold() in {"unlabelled text area", "unlabelled input field"}
        and str(target.get("element_type") or "").casefold() in {
            "textarea", "text_area", "document", "input", "textbox", "text"
        }
        and bool({str(entry.get("source") or "").casefold() for entry in target.get("evidence") or []}
                 .intersection({"uia", "dom"}))
    )
    if semantic_edit_target:
        actual_label = "Editable text area"
    if semantic_document_target:
        actual_label = "Notepad document canvas"
    if semantic_unlabelled_input:
        actual_label = proposed_label
    if operation == "click_text":
        direct_text_evidence = [
            item for item in target.get("evidence") or []
            if item.get("source") in {"ocr", "uia"}
            and " ".join(str(item.get("text") or "").split()).casefold()
                == actual_label.casefold()
        ]
        if not direct_text_evidence:
            raise ActionExecutionError(
                "Text clicks require direct OCR or UI Automation evidence for the exact visible text."
            )
    elif not target.get("actionable"):
        raise ActionExecutionError("The target is not marked actionable in the latest screen model.")

    relationships = target.get("relationships") or []
    if any(
        relation.get("type") == "candidate_label" and relation.get("status") == "inferred"
        for relation in relationships
    ) and not str(target.get("text") or "").strip():
        raise ActionExecutionError("The target label is inferred. WAVE will not execute inferred targets.")

    if not actual_label or actual_label.casefold() != proposed_label.casefold():
        raise ActionExecutionError("The target label changed or is no longer directly observed.")

    evidence_ids = {
        str(item.get("id"))
        for item in target.get("evidence") or []
        if item.get("id")
    }
    proposed_evidence = {str(value) for value in step.get("evidence_ids") or []}
    if not proposed_evidence or not proposed_evidence.issubset(evidence_ids):
        # UIA may assign new evidence IDs when traversal order changes. In the
        # semantic + positional fallback path, require new direct evidence of
        # the exact label instead of comparing volatile generated IDs.
        direct_sources = {"ocr", "uia"} if operation == "click_text" else {"uia"}
        direct_match = semantic_edit_target or semantic_document_target or any(
            item.get("source") in direct_sources
            and " ".join(str(item.get("text") or "").split()).casefold()
                == proposed_label.casefold()
            for item in target.get("evidence") or []
        )
        if not direct_match:
            raise ActionExecutionError("The proposed evidence no longer matches the target.")

    bounds = target.get("bounds") or {}
    if not all(type(bounds.get(key)) is int for key in ("x", "y", "width", "height")):
        raise ActionExecutionError("The target has invalid or missing screen coordinates.")
    if bounds["width"] <= 0 or bounds["height"] <= 0:
        raise ActionExecutionError("The target has an empty or invalid bounding box.")

    capture = screen_model.get("capture") or {}
    screen = capture.get("screen") or {}
    width, height = screen.get("width"), screen.get("height")
    if type(width) is not int or type(height) is not int or width <= 0 or height <= 0:
        raise ActionExecutionError("The latest capture has no valid screen dimensions.")
    center_x = bounds["x"] + bounds["width"] // 2
    center_y = bounds["y"] + bounds["height"] // 2
    if not (0 <= center_x < width and 0 <= center_y < height):
        raise ActionExecutionError("The target center lies outside the captured screen.")
    return {
        "x": center_x,
        "y": center_y,
        "label": actual_label,
        "element_id": str(target.get("id") or step.get("target_element_id") or ""),
    }


_ALLOWED_KEY_CHORDS = {
    "ENTER": ("ENTER",),
    "TAB": ("TAB",),
    "SHIFT+TAB": ("SHIFT", "TAB"),
    "ESC": ("ESC",),
    "SPACE": ("SPACE",),
    "BACKSPACE": ("BACKSPACE",),
    "DELETE": ("DELETE",),
    "HOME": ("HOME",),
    "END": ("END",),
    "PAGEUP": ("PAGEUP",),
    "PAGEDOWN": ("PAGEDOWN",),
    "UP": ("UP",),
    "DOWN": ("DOWN",),
    "LEFT": ("LEFT",),
    "RIGHT": ("RIGHT",),
    "F5": ("F5",),
    "CTRL+L": ("CTRL", "L"),
    "CTRL+A": ("CTRL", "A"),
    "CTRL+C": ("CTRL", "C"),
    "CTRL+V": ("CTRL", "V"),
    "CTRL+X": ("CTRL", "X"),
    "CTRL+F": ("CTRL", "F"),
    "CTRL+SHIFT+N": ("CTRL", "SHIFT", "N"),
    "ALT+LEFT": ("ALT", "LEFT"),
    "ALT+RIGHT": ("ALT", "RIGHT"),
}


def _send_unicode_text(text_value: str) -> None:
    """Type Unicode through the Windows keyboard input API.

    pynput's Controller.type is retained for injected test controllers. The
    native path uses KEYEVENTF_UNICODE so non-ASCII characters do not depend
    on the active keyboard layout.
    """
    if platform.system() != "Windows":
        raise ActionExecutionError("Unicode desktop typing is currently supported only on Windows.")
    import ctypes
    from ctypes import wintypes

    INPUT_KEYBOARD = 1
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG)),
        ]

    class INPUT_UNION(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT)]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("union",)
        _fields_ = [("type", wintypes.DWORD), ("union", INPUT_UNION)]

    user32 = ctypes.windll.user32
    for character in text_value:
        codepoint = ord(character)
        units = (
            [0xD800 + ((codepoint - 0x10000) >> 10), 0xDC00 + ((codepoint - 0x10000) & 0x3FF)]
            if codepoint > 0xFFFF else [codepoint]
        )
        for unit in units:
            events = (INPUT * 2)()
            events[0].type = INPUT_KEYBOARD
            events[0].ki = KEYBDINPUT(0, unit, KEYEVENTF_UNICODE, 0, None)
            events[1].type = INPUT_KEYBOARD
            events[1].ki = KEYBDINPUT(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, None)
            sent = user32.SendInput(2, ctypes.byref(events), ctypes.sizeof(INPUT))
            if sent != 2:
                raise ActionExecutionError(
                    f"Windows accepted only {sent} of 2 keyboard events while typing; "
                    "the field may contain partial text."
                )


def _send_key_chord(keyboard_controller: Any, chord: str) -> None:
    """Send only a small explicit allowlist of ordinary navigation shortcuts."""
    from pynput.keyboard import Key, KeyCode

    canonical = "+".join(part.strip().upper() for part in str(chord).split("+"))
    parts = _ALLOWED_KEY_CHORDS.get(canonical)
    if parts is None:
        raise ActionExecutionError(
            f"Key combination '{chord}' is not in WAVE's approved navigation-key allowlist."
        )
    special = {
        "CTRL": Key.ctrl, "SHIFT": Key.shift, "ALT": Key.alt,
        "ENTER": Key.enter, "TAB": Key.tab, "ESC": Key.esc,
        "SPACE": Key.space, "BACKSPACE": Key.backspace, "DELETE": Key.delete,
        "HOME": Key.home, "END": Key.end, "PAGEUP": Key.page_up,
        "PAGEDOWN": Key.page_down, "UP": Key.up, "DOWN": Key.down,
        "LEFT": Key.left, "RIGHT": Key.right, "F5": Key.f5,
    }
    pressed = []
    try:
        for part in parts:
            key = special[part] if part in special else KeyCode.from_char(part.lower())
            keyboard_controller.press(key)
            pressed.append(key)
    finally:
        for key in reversed(pressed):
            keyboard_controller.release(key)


def execute_approved_step(
    step: dict[str, Any],
    screen_model: dict[str, Any],
    *,
    approved: bool = False,
    now: datetime | None = None,
    foreground_title: str | None = None,
    mouse_controller: Any = None,
    keyboard_controller: Any = None,
) -> dict[str, Any]:
    """Execute exactly one approved action after validating a fresh foreground capture."""
    if not approved:
        raise ActionExecutionError("Explicit user approval is required before execution.")
    app_context = screen_model.get("app_context") or {}
    page_state = str(app_context.get("page_state") or "unknown").casefold()
    operation = str(step.get("operation") or "")
    if str(app_context.get("application") or "").casefold() == "pharmarag":
        if page_state in {"logged_out", "access_denied", "loading"}:
            raise ActionExecutionError(
                f"PharmaRAG is in the '{page_state}' state; desktop actions are blocked."
            )
        if page_state == "selects_not_populated" and operation == "select_option":
            raise ActionExecutionError("PharmaRAG strategy options are not populated; rescan before selecting.")
    if platform.system() != "Windows":
        raise ActionExecutionError("Desktop execution is currently supported only on Windows.")

    operation = str(step.get("operation") or "")
    supported = {
        "focus_input", "select_control", "double_click", "click_text",
        "type_text", "press_key", "scroll", "activate_window",
    }
    if operation not in supported:
        raise ActionExecutionError(f"Unsupported desktop operation: {operation}")

    requested_at = now or datetime.now(timezone.utc)
    if requested_at.tzinfo is None:
        requested_at = requested_at.replace(tzinfo=timezone.utc)
    requested_at = requested_at.astimezone(timezone.utc)
    capture = screen_model.get("capture") or {}
    captured_at = _parse_capture_time(capture.get("captured_at"))
    if captured_at is None:
        raise ActionExecutionError("The latest screen capture has no valid timestamp.")
    age = (requested_at - captured_at).total_seconds()
    if not screen_freshness_checks_skipped() and (age < -2 or age > 5):
        raise ActionExecutionError("The screen capture is not fresh enough. Scan again before approving.")

    expected_window = str(capture.get("active_window") or "").strip()
    if not expected_window:
        raise ActionExecutionError("The captured foreground application is unknown.")
    current_window = (
        foreground_title if foreground_title is not None else get_foreground_window_title()
    ).strip()
    if current_window.casefold() != expected_window.casefold():
        raise ActionExecutionError(
            "The foreground application changed after capture. No input was sent; scan the intended app again."
        )

    if operation == "activate_window":
        target_title = " ".join(str(step.get("target_label") or "").split())
        known_titles = {
            " ".join(str(item.get("title") or "").split()).casefold()
            for item in capture.get("application_windows") or []
            if item.get("title")
        }
        if not target_title or target_title.casefold() not in known_titles:
            raise ActionExecutionError(
                "The requested application is not present in the latest application-window inventory."
            )
        activated_title = _activate_application_window(target_title)
        return {
            "executed": True,
            "operation": operation,
            "target_window": target_title,
            "foreground_window": activated_title,
            "screen_captured_at": capture.get("captured_at"),
            "executed_at": requested_at.isoformat(),
            "input_text_sent": False,
            "batch_execution": False,
            "requires_fresh_capture": True,
        }

    target = None
    if operation in {"focus_input", "select_control", "double_click", "click_text", "type_text"}:
        target = _resolve_target(step, screen_model)

    text_value = ""
    if operation == "type_text":
        raw_text = step.get("text_value")
        text_value = "" if raw_text is None else str(raw_text)
        if not text_value:
            raise ActionExecutionError("No text value was supplied for the approved typing action.")
        if len(text_value) > 2000:
            raise ActionExecutionError("The requested text exceeds the 2000-character safety limit.")
        if any(ord(character) < 32 or ord(character) == 127 for character in text_value):
            raise ActionExecutionError(
                "Typing accepts single-line text only. Use a separately approved Enter or Tab action."
            )

    if operation == "press_key":
        if keyboard_controller is None:
            try:
                from pynput.keyboard import Controller
                keyboard_controller = Controller()
            except Exception as exc:
                raise ActionExecutionError(f"Keyboard control is unavailable: {exc}") from exc
        chord = str(step.get("key") or "").strip()
        _send_key_chord(keyboard_controller, chord)
        return {
            "executed": True, "operation": operation, "key_sent": chord.upper(),
            "foreground_window": current_window,
            "screen_captured_at": capture.get("captured_at"),
            "executed_at": requested_at.isoformat(), "input_text_sent": False,
            "batch_execution": False,
        }

    if operation == "scroll":
        direction = str(step.get("direction") or "").casefold()
        if direction not in {"up", "down", "left", "right"}:
            raise ActionExecutionError("Scroll direction must be up, down, left or right.")
        try:
            amount = min(8, max(1, int(step.get("amount") or 3)))
        except (TypeError, ValueError):
            amount = 3
        if mouse_controller is None:
            try:
                from pynput.mouse import Controller
                mouse_controller = Controller()
            except Exception as exc:
                raise ActionExecutionError(f"Mouse control is unavailable: {exc}") from exc
        screen = capture.get("screen") or {}
        width, height = screen.get("width"), screen.get("height")
        if type(width) is not int or type(height) is not int or width <= 0 or height <= 0:
            raise ActionExecutionError("The latest capture has no valid screen dimensions.")
        mouse_controller.position = (width // 2, height // 2)
        dx = amount if direction == "right" else -amount if direction == "left" else 0
        dy = amount if direction == "up" else -amount if direction == "down" else 0
        mouse_controller.scroll(dx, dy)
        return {
            "executed": True, "operation": operation, "direction": direction,
            "amount": amount, "scroll_position": {"x": width // 2, "y": height // 2},
            "foreground_window": current_window,
            "screen_captured_at": capture.get("captured_at"),
            "executed_at": requested_at.isoformat(), "input_text_sent": False,
            "batch_execution": False,
        }

    if mouse_controller is None:
        try:
            from pynput.mouse import Button, Controller
            button = Button.left
            mouse_controller = Controller()
        except Exception as exc:
            raise ActionExecutionError(f"Mouse control is unavailable: {exc}") from exc
    else:
        try:
            from pynput.mouse import Button
            button = Button.left
        except Exception:
            button = "left"

    if operation == "type_text":
        mouse_controller.position = (target["x"], target["y"])
        mouse_controller.click(button, 1)
        # Allow the target application to process the focus click before
        # dispatching Unicode input. Use an injectable pynput controller in
        # tests; production Windows uses SendInput with Unicode scan codes.
        time.sleep(0.08)
        # Text Entry replaces the field contents by default. This prevents
        # stale text or a previous value from being silently concatenated.
        # The clear is part of the same explicitly approved type_text action.
        injected_keyboard = keyboard_controller is not None
        if keyboard_controller is None:
            try:
                from pynput.keyboard import Controller
                keyboard_controller = Controller()
            except Exception as exc:
                raise ActionExecutionError(f"Keyboard control is unavailable: {exc}") from exc
        if step.get("clear_before_type", True) is not False:
            _send_key_chord(keyboard_controller, "CTRL+A")
            _send_key_chord(keyboard_controller, "BACKSPACE")
        if injected_keyboard:
            keyboard_controller.type(text_value)
        else:
            _send_unicode_text(text_value)
        return {
            "executed": True,
            "operation": operation,
            "target_element_id": target["element_id"],
            "target_label": target["label"],
            "click_position": {"x": target["x"], "y": target["y"]},
            "mouse_click_count": 1,
            "input_focus_requested": True,
            "input_cleared": step.get("clear_before_type", True) is not False,
            "input_text_sent": True,
            "input_character_count": len(text_value),
            "foreground_window": current_window,
            "screen_captured_at": capture.get("captured_at"),
            "executed_at": requested_at.isoformat(),
            "batch_execution": False,
        }

    mouse_controller.position = (target["x"], target["y"])
    click_count = 2 if operation == "double_click" else 1
    mouse_controller.click(button, click_count)
    return {
        "executed": True,
        "operation": operation,
        "target_element_id": target["element_id"],
        "planned_target_element_id": step.get("target_element_id"),
        "target_label": target["label"],
        "click_position": {"x": target["x"], "y": target["y"]},
        "mouse_click_count": click_count,
        "foreground_window": current_window,
        "screen_captured_at": capture.get("captured_at"),
        "executed_at": requested_at.isoformat(),
        "input_text_sent": False,
        "clickability_verified": operation != "click_text",
        "batch_execution": False,
    }
