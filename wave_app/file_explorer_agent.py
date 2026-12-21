"""Deterministic File Explorer and file-management task routing."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from wave_app.windows_tools import run_tool


def _known_folder(name: str) -> Path:
    home = Path.home()
    aliases = {
        "desktop": home / "Desktop", "downloads": home / "Downloads",
        "documents": home / "Documents", "document": home / "Documents",
        "pictures": home / "Pictures", "images": home / "Pictures",
        "music": home / "Music", "videos": home / "Videos",
        "home": home,
    }
    key = " ".join(name.casefold().split())
    return aliases.get(key, Path(name).expanduser())


def _clarification(message: str) -> dict[str, Any]:
    """Return a user-facing clarification instead of letting the supervisor invent steps."""
    return {
        "source": "file_explorer_agent",
        "goal_summary": "File Explorer task needs clarification",
        "actions": [],
        "warning": message,
        "goal_complete": False,
        "explicit_sequence": True,
    }


def resolve_file_explorer_task(instruction: str) -> dict[str, Any] | None:
    """Recognize narrow file tasks and keep incomplete Explorer intents out of UI guessing."""
    text = " ".join(str(instruction or "").strip().split())
    if not text:
        return None

    if re.fullmatch(r"(?:create|make) (?:a )?new folder", text, re.I):
        return _clarification(
            "I can create the folder through the native filesystem tool, without keyboard automation. "
            "Which folder name should I use, and where should it be created? "
            "If you mean the currently open File Explorer location, specify that."
        )

    match = re.fullmatch(r"(?:search for|find) (?:the )?(.+?) folder", text, re.I)
    if match:
        folder_name = match.group(1).strip()
        if folder_name:
            return _action(
                "search_files",
                {"path": str(Path.home()), "pattern": folder_name, "max_results": 100},
                f"Search your home directory for folder {folder_name}",
                "Search folder and file names locally within a bounded directory scan; report matching paths.",
            )

    match = re.fullmatch(r"(?:open|show|list) (?:the )?(desktop|downloads|documents|document|pictures|images|music|videos)(?: folder)?", text, re.I)
    if match:
        folder = _known_folder(match.group(1))
        return _action("open_path", {"path": str(folder)}, f"Open {match.group(1)} folder", "Open the selected known folder in Explorer.")
    match = re.fullmatch(r"(?:list|show) (?:files|contents|items) (?:in|inside|of) (.+)", text, re.I)
    if match:
        folder = _known_folder(match.group(1))
        return _action("list_directory", {"path": str(folder)}, f"List files in {folder}", "Read directory entries locally; no file content is opened.")
    match = re.fullmatch(r"(?:find|search for) (.+?) (?:in|inside) (.+)", text, re.I)
    if match:
        return _action("search_files", {"path": str(_known_folder(match.group(2))), "pattern": match.group(1)},
                       f"Search {match.group(2)} for {match.group(1)}", "Search names in the selected folder tree.")
    match = re.fullmatch(r"(?:create|make) (?:a )?folder (?:called|named) (.+?) (?:in|inside) (.+)", text, re.I)
    if match:
        return _action("create_folder", {"path": str(_known_folder(match.group(2))), "name": match.group(1)},
                       f"Create folder {match.group(1)} in {match.group(2)}", "Create one new folder; existing names are never overwritten.")
    match = re.fullmatch(r"(?:copy|duplicate) file (.+?) to (.+)", text, re.I)
    if match:
        return _action("copy_file", {"source": match.group(1), "destination": match.group(2)},
                       f"Copy {match.group(1)} to {match.group(2)}", "Copy a file without overwriting an existing destination.")
    match = re.fullmatch(r"move file (.+?) to (.+)", text, re.I)
    if match:
        return _action("move_file", {"source": match.group(1), "destination": match.group(2)},
                       f"Move {match.group(1)} to {match.group(2)}", "Move a file without overwriting an existing destination.")
    match = re.fullmatch(r"(?:open|go to) (?:folder|directory) (.+)", text, re.I)
    if match:
        return _action("open_path", {"path": str(_known_folder(match.group(1)))},
                       f"Open folder {match.group(1)}", "Open the named path in the Windows shell.")
    return None


def _action(tool_id: str, args: dict[str, Any], name: str, outcome: str) -> dict[str, Any]:
    return {
        "source": "file_explorer_agent", "goal_summary": name,
        "actions": [{
            "operation": "windows_tool", "tool_id": tool_id, "tool_args": args,
            "verb": tool_id, "target": "", "target_phrase": "", "value": "",
            "text_value": "", "key": "", "direction": "", "amount": 0,
            "description": name, "expected_outcome": outcome,
            "required_role": "any", "position_hint": "", "auto_approve": False,
        }],
        "warning": "File Explorer Agent matched a fixed, allowlisted local operation. WAVE still requires the normal user approval.",
        "explicit_sequence": True,
    }


def execute_file_explorer_action(tool_id: str, args: dict[str, Any]) -> dict[str, Any]:
    return run_tool(tool_id, args)
