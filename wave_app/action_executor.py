"""Approved desktop actions and trusted code-defined local routines."""
from __future__ import annotations

import platform
import time
from datetime import datetime, timezone
from typing import Any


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
        observed = " ".join(buffer.value.split()).casefold()
        # "Notepad" should match a live title such as "Untitled - Notepad".
        if observed == wanted or (wanted and wanted in observed):
            matches.append(handle)
        return True

    callback = callback_type(visit)
    user32.EnumWindows(callback, 0)
    if not matches:
        raise ActionExecutionError("The requested application window is no longer available.")
    if len(matches) > 1:
        foreground = int(user32.GetForegroundWindow() or 0)
        if foreground in matches:
            matches = [foreground]
        else:
            raise ActionExecutionError(
                "Several windows match that app name. Keep the intended one foregrounded "
                "or use its full title."
            )
    handle = matches[0]
    if user32.IsIconic(handle):
        user32.ShowWindow(handle, 9)  # SW_RESTORE
    user32.BringWindowToTop(handle)
    user32.SetForegroundWindow(handle)
    time.sleep(0.15)
    actual = get_foreground_window_title()
    actual_normalized = " ".join(actual.casefold().split())
    if actual_normalized != wanted and wanted not in actual_normalized:
        raise ActionExecutionError(
            "Windows did not grant foreground focus to the requested application. "
            "No typing or clicking was attempted."
        )
    return actual


def _window_rect_for_title(title: str) -> dict[str, int]:
    """Return the live screen-space rectangle for one exact visible window title."""
    if platform.system() != "Windows":
        raise ActionExecutionError("Window coordinate lookup is supported only on Windows.")
    import ctypes
    user32 = ctypes.windll.user32
    wanted = " ".join(str(title or "").split()).casefold()
    matches: list[dict[str, int]] = []
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    def visit(hwnd, _lparam):
        handle = int(hwnd)
        if not user32.IsWindowVisible(handle):
            return True
        length = int(user32.GetWindowTextLengthW(handle))
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(handle, buffer, length + 1)
        observed = " ".join(buffer.value.split()).casefold()
        if observed != wanted and not (wanted and wanted in observed):
            return True
        rect = RECT()
        if user32.GetWindowRect(handle, ctypes.byref(rect)):
            matches.append({
                "x": int(rect.left), "y": int(rect.top),
                "width": int(rect.right - rect.left), "height": int(rect.bottom - rect.top),
            })
        return True

    callback = callback_type(visit)
    user32.EnumWindows(callback, 0)
    if len(matches) != 1:
        raise ActionExecutionError(
            "WAVE needs one uniquely titled open window to use its coordinate profile; "
            "no window was moved and no text was sent."
        )
    return matches[0]



def _window_client_rect_for_title(title: str) -> dict[str, int]:
    """Return a window's client-area bounds in desktop coordinates."""
    if platform.system() != "Windows":
        raise ActionExecutionError("Client-area coordinate lookup is supported only on Windows.")
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    rect_type = ctypes.POINTER(wintypes.RECT)
    point_type = ctypes.POINTER(wintypes.POINT)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClientRect.argtypes = [wintypes.HWND, rect_type]
    user32.GetClientRect.restype = wintypes.BOOL
    user32.ClientToScreen.argtypes = [wintypes.HWND, point_type]
    user32.ClientToScreen.restype = wintypes.BOOL
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    wanted = " ".join(str(title or "").split()).casefold()
    matches: list[dict[str, int]] = []

    def visit(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = int(user32.GetWindowTextLengthW(hwnd))
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        observed = " ".join(buffer.value.split()).casefold()
        if observed != wanted and not (wanted and wanted in observed):
            return True

        client = wintypes.RECT()
        if not user32.GetClientRect(hwnd, ctypes.byref(client)):
            return True
        top_left = wintypes.POINT(client.left, client.top)
        bottom_right = wintypes.POINT(client.right, client.bottom)
        if not user32.ClientToScreen(hwnd, ctypes.byref(top_left)):
            return True
        if not user32.ClientToScreen(hwnd, ctypes.byref(bottom_right)):
            return True
        bounds = {
            "x": int(top_left.x),
            "y": int(top_left.y),
            "width": int(bottom_right.x - top_left.x),
            "height": int(bottom_right.y - top_left.y),
        }
        if bounds["width"] > 0 and bounds["height"] > 0:
            matches.append(bounds)
        return True

    callback = callback_type(visit)
    user32.EnumWindows(callback, 0)
    if len(matches) != 1:
        raise ActionExecutionError(
            "WAVE needs one uniquely titled window with a measurable client area; "
            "it will not click a zero-size or guessed coordinate."
        )
    return matches[0]


def _resolve_target(step: dict[str, Any], screen_model: dict[str, Any]) -> dict[str, Any]:
    if screen_model.get("schema", {}).get("name") != "wave.screen_model":
        raise ActionExecutionError("The current capture is not a recognized WAVE Screen Model.")
    if screen_model.get("schema", {}).get("version") not in {"1.1", "1.2"}:
        raise ActionExecutionError(
            "Only Screen Model versions 1.1 and 1.2 can be used for execution."
        )

    target_id = str(step.get("target_element_id") or "")
    elements = screen_model.get("elements") or []
    matches = [item for item in elements if str(item.get("id") or "") == target_id]
    operation = step.get("operation")
    expected_roles = {
        "focus_input": {"input"},
        "type_text": {"input"},
        # OCR-only text hitboxes are valid coordinate targets for a single
        # click when the Pointer Worker matched the exact visible label. They
        # are not promoted to semantic UIA controls.
        "select_control": {"interactive_control", "text"},
        "double_click": {"interactive_control", "text"},
        "right_click": {"interactive_control", "text"},
        # A user-selected text hit can originate from OCR or a non-actionable
        # UIA node. The click is still a coordinate click on directly observed
        # text, not a claim that the text is a semantic hyperlink.
        "click_text": {"text", "ui_control"},
    }.get(operation)
    if expected_roles is None:
        raise ActionExecutionError(
            "This executor supports focusing an input, selecting a UI control, "
            "double-clicking or right-clicking a UI control, or clicking explicitly named visible text."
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

    visual_surface_target = (
        operation in {"focus_input", "type_text"}
        and step.get("grounding_method") == "label_to_nearby_input"
        and bool(str(step.get("associated_label") or "").strip())
        and proposed_label.casefold().startswith("visual input surface near:")
    )

    def visual_surface_is_grounded(item: dict[str, Any]) -> bool:
        if not visual_surface_target or item.get("role") != "input" or not item.get("actionable"):
            return False
        bounds = item.get("bounds") or {}
        label_text = " ".join(str(step.get("associated_label") or "").casefold().split())
        if not all(type(bounds.get(key)) is int for key in ("x", "y", "width", "height")):
            return False
        labels = []
        for candidate in elements:
            observed = " ".join(str(candidate.get("text") or "").casefold().split())
            if observed != label_text or candidate.get("role") not in {"text", "ui_control", "interactive_control"}:
                continue
            sources = {str(source).casefold() for source in (candidate.get("sources") or [])}
            sources.update(
                str(entry.get("source") or "").casefold()
                for entry in (candidate.get("evidence") or []) if isinstance(entry, dict)
            )
            if not sources.intersection({"uia", "dom", "ocr"}):
                continue
            label_bounds = candidate.get("bounds") or {}
            if not all(type(label_bounds.get(key)) is int for key in ("x", "y", "width", "height")):
                continue
            overlap = max(
                0, min(bounds["x"] + bounds["width"], label_bounds["x"] + label_bounds["width"])
                - max(bounds["x"], label_bounds["x"])
            )
            gap = abs(bounds["y"] - (label_bounds["y"] + label_bounds["height"]))
            same_column = overlap > 0 or abs(bounds["x"] - label_bounds["x"]) <= max(28, label_bounds["width"] // 3)
            if same_column and bounds["y"] >= label_bounds["y"] + label_bounds["height"] - 4 and gap <= max(100, label_bounds["height"] * 5):
                labels.append(candidate)
        return len(labels) == 1

    def label_matches(item: dict[str, Any]) -> bool:
        observed = " ".join(str(item.get("text") or "").split())
        if visual_surface_is_grounded(item):
            return True
        if (
            not observed
            and operation in {"focus_input", "type_text"}
            and proposed_label.casefold() == "editable text area"
            and item.get("role") == "input"
            and str(item.get("element_type") or "").casefold() == "edit"
            and any(entry.get("source") == "uia" for entry in item.get("evidence") or [])
        ):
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
            if operation in {"click_text", "double_click", "right_click"}:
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
    semantic_app_profile_target = (
        operation in {"focus_input", "type_text"}
        and proposed_label.casefold() in {"notepad document canvas", "application location bar"}
        and target.get("role") == "input"
        and str(target.get("element_type") or "").casefold() in {"document_canvas", "app_profile_input"}
        and any(entry.get("source") == "app_profile" for entry in target.get("evidence") or [])
    )
    if semantic_edit_target:
        actual_label = "Editable text area"
    if semantic_document_target:
        actual_label = "Notepad document canvas"
    if semantic_app_profile_target:
        actual_label = proposed_label
    if visual_surface_is_grounded(target):
        actual_label = proposed_label
    ocr_coordinate_target = (
        operation == "select_control"
        and target.get("role") == "text"
        and any(
            item.get("source") == "ocr"
            and " ".join(str(item.get("text") or "").split()).casefold()
                == actual_label.casefold()
            for item in target.get("evidence") or []
        )
    )
    if operation in {"click_text", "double_click", "right_click", "select_control"} and target.get("role") in {"text", "ui_control"}:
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
    elif not target.get("actionable") and not ocr_coordinate_target:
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
        direct_sources = {"ocr", "uia"} if operation in {"click_text", "double_click", "right_click"} else {"uia"}
        direct_match = semantic_edit_target or semantic_document_target or semantic_app_profile_target or visual_surface_is_grounded(target) or any(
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


def _get_focused_control_handle(user32) -> int:
    """Return the HWND currently holding keyboard focus in the foreground thread."""
    import ctypes
    from ctypes import wintypes

    foreground = int(user32.GetForegroundWindow() or 0)
    if not foreground:
        return 0

    class RECT(ctypes.Structure):
        _fields_ = [
            ("left", wintypes.LONG), ("top", wintypes.LONG),
            ("right", wintypes.LONG), ("bottom", wintypes.LONG),
        ]

    class GUITHREADINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("hwndActive", wintypes.HWND),
            ("hwndFocus", wintypes.HWND),
            ("hwndCapture", wintypes.HWND),
            ("hwndMenuOwner", wintypes.HWND),
            ("hwndMoveSize", wintypes.HWND),
            ("hwndCaret", wintypes.HWND),
            ("rcCaret", RECT),
        ]

    # ctypes otherwise assumes a 32-bit int return value for pointer-sized
    # HWNDs. Explicit prototypes prevent truncation in 64-bit Windows.
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND, ctypes.POINTER(wintypes.DWORD)
    ]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetGUIThreadInfo.argtypes = [
        wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)
    ]
    user32.GetGUIThreadInfo.restype = wintypes.BOOL

    process_id = wintypes.DWORD()
    thread_id = user32.GetWindowThreadProcessId(foreground, ctypes.byref(process_id))
    if thread_id:
        info = GUITHREADINFO()
        info.cbSize = ctypes.sizeof(GUITHREADINFO)
        if user32.GetGUIThreadInfo(thread_id, ctypes.byref(info)) and info.hwndFocus:
            return int(info.hwndFocus)
    return foreground


def _paste_unicode_text_via_clipboard(text_value: str) -> str:
    """Paste arbitrary Unicode through CF_UNICODETEXT when keyboard injection is blocked.

    The previous Unicode clipboard text is restored after the synchronous WM_PASTE
    completes. This path handles supplementary-plane characters such as emoji and
    multiline text without converting them to the active keyboard layout.
    """
    if platform.system() != "Windows":
        raise ActionExecutionError("Unicode clipboard paste is currently supported only on Windows.")

    import ctypes
    from ctypes import wintypes

    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    WM_PASTE = 0x0302
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.restype = wintypes.LRESULT

    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL

    def open_clipboard() -> None:
        for _ in range(20):
            if user32.OpenClipboard(None):
                return
            time.sleep(0.01)
        error_code = ctypes.get_last_error()
        raise ActionExecutionError(
            f"Windows clipboard is busy (error {error_code}); Unicode paste could not continue."
        )

    def read_previous_unicode_text() -> str | None:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return None
        try:
            return ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(handle)

    def set_unicode_text(value: str) -> None:
        encoded = value.encode("utf-16-le", errors="surrogatepass") + bytes((0, 0))
        memory = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
        if not memory:
            raise ActionExecutionError("Windows could not allocate memory for Unicode clipboard text.")
        pointer = kernel32.GlobalLock(memory)
        if not pointer:
            kernel32.GlobalFree(memory)
            raise ActionExecutionError("Windows could not lock memory for Unicode clipboard text.")
        try:
            ctypes.memmove(pointer, encoded, len(encoded))
        finally:
            kernel32.GlobalUnlock(memory)
        if not user32.SetClipboardData(CF_UNICODETEXT, memory):
            kernel32.GlobalFree(memory)
            raise ActionExecutionError("Windows rejected Unicode text on the clipboard.")

    previous_text = None
    open_clipboard()
    try:
        previous_text = read_previous_unicode_text()
        if not user32.EmptyClipboard():
            raise ActionExecutionError("Windows could not clear the clipboard for Unicode paste.")
        set_unicode_text(text_value)
    finally:
        user32.CloseClipboard()

    try:
        target_hwnd = _get_focused_control_handle(user32)
        if not target_hwnd:
            raise ActionExecutionError("Windows did not expose a focused control to receive Unicode paste.")
        user32.SendMessageW(target_hwnd, WM_PASTE, 0, 0)
        time.sleep(0.08)
    finally:
        # Restore the previous text clipboard content so WAVE does not leave
        # the user's clipboard containing the task text.
        open_clipboard()
        try:
            if user32.EmptyClipboard() and previous_text is not None:
                set_unicode_text(previous_text)
        finally:
            user32.CloseClipboard()

    return "clipboard_paste"


def _send_unicode_text(text_value: str) -> str:
    """Type all Unicode text, including punctuation, symbols, emoji and newlines.

    The primary path sends correctly sized UTF-16 Unicode keyboard events.
    If Windows rejects the input batch entirely, WAVE falls back to a Unicode
    clipboard paste, which avoids keyboard-layout translation altogether.
    """
    if platform.system() != "Windows":
        raise ActionExecutionError("Unicode desktop typing is currently supported only on Windows.")
    if not isinstance(text_value, str):
        raise ActionExecutionError("Unicode typing requires a string value.")
    if "\x00" in text_value:
        raise ActionExecutionError("Text cannot contain a NUL character.")

    # Clipboard paste is the correct representation for line breaks and tabs.
    if any(character in text_value for character in ("\r", "\n", "\t")):
        return _paste_unicode_text_via_clipboard(text_value)

    import ctypes
    from ctypes import wintypes

    INPUT_KEYBOARD = 1
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004
    ULONG_PTR = ctypes.c_size_t

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    # INPUT contains a union of MOUSEINPUT, KEYBDINPUT and HARDWAREINPUT.
    # Declaring only KEYBDINPUT makes the 64-bit INPUT structure 32 bytes,
    # but the Windows API expects 40 bytes because MOUSEINPUT is 32 bytes.
    class INPUT_UNION(ctypes.Union):
        _fields_ = [
            ("mi", MOUSEINPUT),
            ("ki", KEYBDINPUT),
            ("hi", HARDWAREINPUT),
        ]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("union",)
        _fields_ = [("type", wintypes.DWORD), ("union", INPUT_UNION)]

    # Encode once as UTF-16LE. A supplementary-plane character (for example,
    # an emoji) becomes the required high/low surrogate pair automatically.
    encoded = text_value.encode("utf-16-le", errors="surrogatepass")
    code_units = [
        encoded[index] | (encoded[index + 1] << 8)
        for index in range(0, len(encoded), 2)
    ]
    if not code_units:
        return "sendinput"

    events = (INPUT * (len(code_units) * 2))()
    for index, unit in enumerate(code_units):
        events[index * 2].type = INPUT_KEYBOARD
        events[index * 2].ki = KEYBDINPUT(0, unit, KEYEVENTF_UNICODE, 0, 0)
        events[index * 2 + 1].type = INPUT_KEYBOARD
        events[index * 2 + 1].ki = KEYBDINPUT(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    send_input = user32.SendInput
    send_input.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    send_input.restype = wintypes.UINT
    expected_events = len(events)
    sent = int(send_input(expected_events, events, ctypes.sizeof(INPUT)))
    if sent == expected_events:
        return "sendinput"
    if sent == 0:
        # The API rejected the complete batch. No character was inserted, so
        # the clipboard path can safely retry without duplicating partial text.
        try:
            return _paste_unicode_text_via_clipboard(text_value)
        except Exception as paste_error:
            error_code = ctypes.get_last_error()
            raise ActionExecutionError(
                f"Windows rejected Unicode keyboard input (0 of {expected_events} events; "
                f"error {error_code}) and clipboard paste also failed: {paste_error}"
            ) from paste_error

    error_code = ctypes.get_last_error()
    raise ActionExecutionError(
        f"Windows accepted only {sent} of {expected_events} Unicode keyboard events "
        f"(error {error_code}); input may be partial, so WAVE did not retry."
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
    """Execute one approved action using the supplied screen model without timestamp freshness gating."""
    if not approved:
        raise ActionExecutionError("Explicit user approval is required before execution.")
    if platform.system() != "Windows":
        raise ActionExecutionError("Desktop execution is currently supported only on Windows.")

    operation = str(step.get("operation") or "")
    supported = {
        "focus_input", "select_control", "double_click", "right_click", "click_text",
        "type_text", "app_profile_type", "press_key", "scroll", "activate_window", "run_predefined", "windows_tool",
    }
    if operation not in supported:
        raise ActionExecutionError(f"Unsupported desktop operation: {operation}")

    requested_at = now or datetime.now(timezone.utc)
    if requested_at.tzinfo is None:
        requested_at = requested_at.replace(tzinfo=timezone.utc)
    requested_at = requested_at.astimezone(timezone.utc)
    capture = screen_model.get("capture") or {}
    # The screen is desktop-wide. Foreground-window identity is diagnostic only;
    # it must not gate a coordinate action against a visible desktop target.
    current_window = (foreground_title or "").strip()

    if operation == "windows_tool":
        tool_id = str(step.get("tool_id") or "").strip()
        tool_args = step.get("tool_args") or {}
        if not isinstance(tool_args, dict):
            raise ActionExecutionError("Windows tool arguments must be a structured object.")
        try:
            from wave_app.windows_tools import run_tool
            tool_result = run_tool(tool_id, tool_args)
        except Exception as exc:
            raise ActionExecutionError(f"Windows tool '{tool_id}' failed: {exc}") from exc
        return {"executed": True, "operation": operation, "tool_id": tool_id,
            "tool_result": tool_result, "foreground_window": get_foreground_window_title(),
            "screen_captured_at": capture.get("captured_at"), "executed_at": requested_at.isoformat(),
            "input_text_sent": False, "batch_execution": False, "requires_fresh_capture": True}

    if operation == "run_predefined":
        from wave_app.predefined_tasks import execute_predefined_task
        task_id = str(step.get("predefined_task_id") or "").strip()
        if not task_id:
            raise ActionExecutionError("The predefined routine has no registered task ID.")
        routine_result = execute_predefined_task(task_id, keyboard_controller=keyboard_controller)
        return {
            "executed": True,
            "operation": operation,
            "predefined_task_id": task_id,
            "routine_steps_sent": routine_result["steps_sent"],
            "foreground_window": get_foreground_window_title(),
            "screen_captured_at": capture.get("captured_at"),
            "executed_at": requested_at.isoformat(),
            "input_text_sent": False,
            "batch_execution": True,
            "requires_fresh_capture": True,
        }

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
    if operation in {"focus_input", "select_control", "double_click", "right_click", "click_text", "type_text"}:
        target = _resolve_target(step, screen_model)

    text_value = ""
    if operation in {"type_text", "app_profile_type"}:
        raw_text = step.get("text_value")
        text_value = "" if raw_text is None else str(raw_text)
        if not text_value:
            raise ActionExecutionError("No text value was supplied for the approved typing action.")
        if len(text_value) > 2000:
            raise ActionExecutionError("The requested text exceeds the 2000-character safety limit.")
        if "\\x00" in text_value:
            raise ActionExecutionError("Typing cannot contain a NUL character.")

    if operation == "app_profile_type":
        requested_window = " ".join(str(step.get("target_window_title") or step.get("target_label") or "").split())
        if not requested_window:
            raise ActionExecutionError(
                "Coordinate typing needs an application name or title from the instruction."
            )
        # Resolve directly against live Windows top-level windows. Screen Model
        # inventory and editable-field/OCR/UIA evidence are intentionally not
        # required for this coordinate-only typing action.
        _activate_application_window(requested_window)
        from wave_app.app_coordinate_profiles import profile_point
        # Use the client area, not the outer window rectangle. This excludes
        # the title bar and borders; the Notepad profile's centre then lands in
        # the document surface below its tabs and command controls.
        try:
            live_bounds = _window_client_rect_for_title(requested_window)
        except ActionExecutionError:
            # Retain a validated whole-window fallback for apps whose provider
            # does not expose client geometry. profile_point still rejects
            # missing or zero-size rectangles.
            live_bounds = _window_rect_for_title(requested_window)
        try:
            target_x, target_y = profile_point(live_bounds, requested_window)
        except ValueError as exc:
            raise ActionExecutionError(str(exc)) from exc
        target = {"x": target_x, "y": target_y, "label": requested_window, "element_id": ""}
        operation = "type_text"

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
        # Scroll over the user's current pointer location. This lets the user
        # choose the pane (for example, a browser results list or Explorer file
        # list) without WAVE guessing which region should receive the wheel.
        try:
            pointer_x, pointer_y = mouse_controller.position
            pointer_x, pointer_y = int(pointer_x), int(pointer_y)
        except Exception:
            pointer_x, pointer_y = width // 2, height // 2
        if not (0 <= pointer_x < width and 0 <= pointer_y < height):
            pointer_x, pointer_y = width // 2, height // 2
        # When pointer metadata is unavailable, move to the documented centre fallback.
        mouse_controller.position = (pointer_x, pointer_y)
        dx = amount if direction == "right" else -amount if direction == "left" else 0
        dy = amount if direction == "up" else -amount if direction == "down" else 0
        mouse_controller.scroll(dx, dy)
        return {
            "executed": True, "operation": operation, "direction": direction,
            "amount": amount, "scroll_position": {"x": pointer_x, "y": pointer_y},
            "foreground_window": current_window,
            "screen_captured_at": capture.get("captured_at"),
            "executed_at": requested_at.isoformat(), "input_text_sent": False,
            "batch_execution": False,
        }

    if mouse_controller is None:
        try:
            from pynput.mouse import Button, Controller
            button = Button.right if operation == "right_click" else Button.left
            mouse_controller = Controller()
        except Exception as exc:
            raise ActionExecutionError(f"Mouse control is unavailable: {exc}") from exc
    else:
        try:
            from pynput.mouse import Button
            button = Button.right if operation == "right_click" else Button.left
        except Exception:
            button = "right" if operation == "right_click" else "left"

    if operation == "type_text":
        # The target coordinates already identify the input point. App-profile
        # typing activated its named window before calculating that point;
        # semantic typing focuses its observed input by clicking its bounds.
        # Do not try to activate a textbox label as if it were a window title.
        mouse_controller.position = (target["x"], target["y"])
        mouse_controller.click(button, 1)
        # Allow the target application to process the focus click before
        # dispatching Unicode input. Use an injectable pynput controller in
        # tests; production Windows uses SendInput with Unicode scan codes.
        time.sleep(0.08)
        if keyboard_controller is not None:
            keyboard_controller.type(text_value)
            typing_method = "injected_keyboard_controller"
        else:
            typing_method = _send_unicode_text(text_value)
        return {
            "executed": True,
            "operation": operation,
            "target_element_id": target["element_id"],
            "target_label": target["label"],
            "click_position": {"x": target["x"], "y": target["y"]},
            "mouse_click_count": 1,
            "input_focus_requested": True,
            "input_text_sent": True,
            "input_character_count": len(text_value),
            "typing_method": typing_method,
            "foreground_window": current_window,
            "screen_captured_at": capture.get("captured_at"),
            "executed_at": requested_at.isoformat(),
            "batch_execution": False,
        }

    mouse_controller.position = (target["x"], target["y"])
    click_count = 2 if operation == "double_click" else 1
    if operation == "double_click":
        # Use two distinct press/release cycles. Some controller backends
        # emit count=2 without a reliable Windows double-click interval.
        mouse_controller.click(button, 1)
        time.sleep(0.10)
        mouse_controller.click(button, 1)
    else:
        mouse_controller.click(button, 1)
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
