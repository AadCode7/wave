"""Code-defined desktop routines with exact trigger phrases and fixed steps.

Add a routine here to create a deterministic local workflow. Routines intentionally
do not ask a language model to invent their execution sequence.
"""
from __future__ import annotations

import time
import webbrowser
from typing import Any


PREDEFINED_TASKS: dict[str, dict[str, Any]] = {
    "open_youtube": {
        "name": "Open YouTube in Chrome",
        "triggers": ("open youtube", "launch youtube", "go to youtube", "youtube"),
        "browser": "default",
        "url": "https://www.youtube.com",
        "steps": ({"kind": "open_url"},),
    },
    "open_google": {
            "name": "Open Google",
            "triggers": ("open google", "launch google", "go to google"),
            "browser": "default",
            "url": "https://www.google.com",
            "steps": ({"kind": "open_url"},),
    },
    "open_pharma": {
        "name": "Open Pharma",
        "triggers": ("open pharma", "launch pharma", "go to pharma"),
        "browser": "default",
        "url": "https://pharmarag.vercel.app/login",
        "steps": ({"kind": "open_url"},),
    },
    
}


def _normalise_instruction(instruction: str) -> str:
    return " ".join(str(instruction or "").strip().casefold().rstrip(".!?").split())


def resolve_predefined_task(instruction: str) -> dict[str, Any] | None:
    """Return a WAVE action for a registered exact trigger or None."""
    normalized = _normalise_instruction(instruction)
    if not normalized:
        return None
    for task_id, task in PREDEFINED_TASKS.items():
        triggers = {_normalise_instruction(item) for item in task.get("triggers", ())}
        if normalized in triggers:
            return {
                "task_id": task_id,
                "name": str(task.get("name") or task_id),
                "action": {
                    "operation": "run_predefined", "target": "", "target_phrase": "",
                    "value": "", "text_value": "", "key": "", "direction": "", "amount": 0,
                    "description": str(task.get("name") or task_id),
                    "expected_outcome": "The registered local routine is run in its defined order.",
                    "verb": "run", "required_role": "any", "position_hint": "",
                    "target_kind": "predefined_task", "predefined_task_id": task_id,
                    "auto_approve": True,
                },
            }
    return None


def execute_predefined_task(
    task_id: str,
    *,
    keyboard_controller: Any = None,
    sleep_fn=time.sleep,
    url_opener=webbrowser.open,
) -> dict[str, Any]:
    """Execute a trusted code-defined routine using local OS/browser actions.

    Only registered routine IDs are accepted; arbitrary model-generated steps
    cannot be passed here. open_url delegates to Windows' registered browser
    handler, so no Run dialog or simulated Ctrl+L navigation is needed.
    """
    task = PREDEFINED_TASKS.get(str(task_id or "").strip())
    if task is None:
        raise ValueError(f"Unknown predefined WAVE task: {task_id!r}")

    steps = task["steps"]
    needs_keyboard = any(step.get("kind") in {"press", "type", "type_url"} for step in steps)
    if needs_keyboard and keyboard_controller is None:
        from pynput.keyboard import Controller
        keyboard_controller = Controller()

    if needs_keyboard:
        from pynput.keyboard import Key, KeyCode
        key_map = {"WIN": Key.cmd, "ENTER": Key.enter, "CTRL": Key.ctrl, "L": KeyCode.from_char("l")}

        def press_key(name: str) -> None:
            canonical = str(name).strip().upper()
            if canonical in {"CTRL+L", "WIN+R"}:
                modifier = Key.ctrl if canonical == "CTRL+L" else Key.cmd
                letter = "l" if canonical == "CTRL+L" else "r"
                character_key = KeyCode.from_char(letter)
                keyboard_controller.press(modifier)
                try:
                    keyboard_controller.press(character_key)
                    keyboard_controller.release(character_key)
                finally:
                    keyboard_controller.release(modifier)
                return
            key = key_map.get(canonical)
            if key is None:
                raise ValueError(f"Unsupported key in predefined routine: {canonical}")
            keyboard_controller.press(key)
            keyboard_controller.release(key)

    sent = 0
    text_sent = False
    for step in steps:
        kind = step.get("kind")
        if kind == "open_url":
            value = str(task.get("url") or "").strip()
            if not value.startswith(("https://", "http://")) or len(value) > 2000 or "\\x00" in value:
                raise ValueError(f"Predefined task {task_id!r} must define a valid HTTP(S) URL.")
            if not url_opener(value, new=2):
                raise RuntimeError(f"The system browser could not be opened for URL: {value}")
            sent += 1
        elif kind == "press":
            press_key(str(step.get("key") or ""))
            sent += 1
        elif kind in {"type", "type_url"}:
            if kind == "type_url":
                value = str(task.get("url") or "").strip()
                if not value.startswith(("https://", "http://")):
                    raise ValueError(f"Predefined task {task_id!r} must define an HTTP(S) URL.")
            else:
                value = str(step.get("text") or "")
            if not value or len(value) > 2000 or "\\x00" in value:
                raise ValueError("Predefined routine contains invalid or oversized text.")
            keyboard_controller.type(value)
            sent += 1
            text_sent = True
        elif kind == "wait":
            seconds = float(step.get("seconds") or 0)
            if not 0 <= seconds <= 5:
                raise ValueError("Predefined routine wait must be between 0 and 5 seconds.")
            sleep_fn(seconds)
        else:
            raise ValueError(f"Unsupported predefined routine step: {kind!r}")

    return {"steps_sent": sent, "text_sent": text_sent}
