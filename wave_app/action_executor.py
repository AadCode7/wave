"""Explicitly approved, single-step desktop mouse actions."""
from __future__ import annotations

import platform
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
        "select_control": {"interactive_control"},
        # A user-selected text hit can originate from OCR or a non-actionable
        # UIA node. The click is still a coordinate click on directly observed
        # text, not a claim that the text is a semantic hyperlink.
        "click_text": {"text", "ui_control"},
    }.get(operation)
    if expected_roles is None:
        raise ActionExecutionError(
            "This executor supports focusing an input, selecting a UI control, "
            "or clicking explicitly named OCR-detected text."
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

    if operation == "click_text":
        ocr_evidence = [
            item for item in target.get("evidence") or []
            if item.get("source") == "ocr"
            and " ".join(str(item.get("text") or "").split()).casefold()
                == " ".join(str(target.get("text") or "").split()).casefold()
        ]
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

    actual_label = " ".join(str(target.get("text") or "").split())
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
        direct_match = any(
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


def execute_approved_step(
    step: dict[str, Any],
    screen_model: dict[str, Any],
    *,
    approved: bool = False,
    now: datetime | None = None,
    foreground_title: str | None = None,
    mouse_controller: Any = None,
) -> dict[str, Any]:
    """Execute one approved left-click after revalidating fresh screen evidence.

    Text entry, keyboard shortcuts, scrolling, submission and batch execution are
    deliberately outside this first executor version.
    """
    if not approved:
        raise ActionExecutionError("Explicit user approval is required before execution.")
    if platform.system() != "Windows":
        raise ActionExecutionError("Desktop execution is currently supported only on Windows.")

    requested_at = now or datetime.now(timezone.utc)
    if requested_at.tzinfo is None:
        requested_at = requested_at.replace(tzinfo=timezone.utc)
    requested_at = requested_at.astimezone(timezone.utc)
    captured_at = _parse_capture_time((screen_model.get("capture") or {}).get("captured_at"))
    if captured_at is None:
        raise ActionExecutionError("The latest screen capture has no valid timestamp.")
    age = (requested_at - captured_at).total_seconds()
    if age < -2 or age > 5:
        raise ActionExecutionError("The screen capture is not fresh enough. Scan again before approving.")

    target = _resolve_target(step, screen_model)
    expected_window = str((screen_model.get("capture") or {}).get("active_window") or "").strip()
    if not expected_window:
        raise ActionExecutionError("The captured foreground application is unknown.")
    current_window = (foreground_title if foreground_title is not None else get_foreground_window_title()).strip()
    if current_window.casefold() != expected_window.casefold():
        raise ActionExecutionError(
            "The foreground application changed after capture. No click was sent; scan the intended app again."
        )

    if mouse_controller is None:
        try:
            from pynput.mouse import Button, Controller
        except Exception as exc:
            raise ActionExecutionError(f"Mouse control is unavailable: {exc}") from exc
        mouse_controller = Controller()
        button = Button.left
    else:
        # A lightweight injection point for deterministic unit tests.
        try:
            from pynput.mouse import Button
            button = Button.left
        except Exception:
            button = "left"

    mouse_controller.position = (target["x"], target["y"])
    mouse_controller.click(button, 1)
    return {
        "executed": True,
        "operation": step["operation"],
        "target_element_id": target["element_id"],
        "planned_target_element_id": step["target_element_id"],
        "target_label": target["label"],
        "click_position": {"x": target["x"], "y": target["y"]},
        "foreground_window": current_window,
        "screen_captured_at": (screen_model.get("capture") or {}).get("captured_at"),
        "executed_at": requested_at.isoformat(),
        "input_text_sent": False,
        "clickability_verified": step["operation"] != "click_text",
        "batch_execution": False,
    }
