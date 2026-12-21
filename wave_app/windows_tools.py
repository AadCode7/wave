"""Allowlisted native Windows utilities. All filesystem mutations are explicit and validated."""
from __future__ import annotations

import os
import shutil
import platform
import subprocess
from pathlib import Path
from typing import Any


class WindowsToolError(RuntimeError):
    """Raised when a native Windows tool cannot safely complete."""


def _require_windows() -> None:
    if platform.system() != "Windows":
        raise WindowsToolError("Native desktop tools are available only on Windows.")


def _path(value: str, *, must_exist: bool = False) -> Path:
    raw = str(value or "").strip().strip('"')
    if not raw or "\x00" in raw:
        raise WindowsToolError("A non-empty valid filesystem path is required.")
    path = Path(os.path.expandvars(os.path.expanduser(raw))).resolve()
    if must_exist and not path.exists():
        raise WindowsToolError(f"Path does not exist: {path}")
    return path


def list_directory(path: str = "") -> dict[str, Any]:
    _require_windows()
    target = _path(path or str(Path.home()), must_exist=True)
    if not target.is_dir():
        raise WindowsToolError(f"Not a directory: {target}")
    entries = []
    for item in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold()))[:500]:
        try:
            entries.append({"name": item.name, "type": "folder" if item.is_dir() else "file",
                            "path": str(item), "size": item.stat().st_size if item.is_file() else None})
        except OSError:
            continue
    return {"path": str(target), "entries": entries, "truncated": len(entries) >= 500}


def search_files(path: str, pattern: str, *, max_results: int = 100) -> dict[str, Any]:
    _require_windows()
    root = _path(path, must_exist=True)
    if not root.is_dir():
        raise WindowsToolError(f"Search root is not a directory: {root}")
    pattern = str(pattern or "").strip()
    if not pattern or len(pattern) > 180 or "\x00" in pattern:
        raise WindowsToolError("Search pattern must contain 1 to 180 characters.")
    limit = max(1, min(int(max_results), 100))
    results = []
    visited_directories = 0
    for current, dirs, files in os.walk(root):
        visited_directories += 1
        if visited_directories > 5000:
            return {"root": str(root), "pattern": pattern, "results": results, "truncated": True,
                    "directory_scan_limit_reached": True}
        dirs[:] = dirs[:200]
        for name in dirs + files:
            if pattern.casefold() in name.casefold():
                results.append(str(Path(current) / name))
                if len(results) >= limit:
                    return {"root": str(root), "pattern": pattern, "results": results, "truncated": True}
    return {"root": str(root), "pattern": pattern, "results": results, "truncated": False}


def create_folder(path: str, name: str) -> dict[str, Any]:
    _require_windows()
    parent = _path(path, must_exist=True)
    if not parent.is_dir():
        raise WindowsToolError(f"Parent path is not a directory: {parent}")
    folder_name = str(name or "").strip()
    if not folder_name or folder_name in {".", ".."} or any(ch in folder_name for ch in '<>:"/\\|?*') or folder_name.endswith((".", " ")):
        raise WindowsToolError("Folder name contains invalid Windows path characters.")
    target = (parent / folder_name).resolve()
    if target.parent != parent:
        raise WindowsToolError("Folder creation must remain inside the selected parent directory.")
    target.mkdir(exist_ok=False)
    return {"created": True, "path": str(target)}


def copy_file(source: str, destination: str) -> dict[str, Any]:
    _require_windows()
    src = _path(source, must_exist=True)
    dst = _path(destination)
    if not src.is_file():
        raise WindowsToolError("Copy source must be a file.")
    if dst.exists() and dst.is_dir():
        dst = dst / src.name
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        raise WindowsToolError(f"Destination already exists; refusing to overwrite: {dst}")
    shutil.copy2(src, dst)
    return {"copied": True, "source": str(src), "destination": str(dst)}


def move_file(source: str, destination: str) -> dict[str, Any]:
    _require_windows()
    src = _path(source, must_exist=True)
    dst = _path(destination)
    if not src.is_file():
        raise WindowsToolError("Move source must be a file; directory moves are not enabled in this tool.")
    if dst.exists() and dst.is_dir():
        dst = dst / src.name
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        raise WindowsToolError(f"Destination already exists; refusing to overwrite: {dst}")
    shutil.move(str(src), str(dst))
    return {"moved": True, "source": str(src), "destination": str(dst)}


def open_path(path: str) -> dict[str, Any]:
    _require_windows()
    target = _path(path, must_exist=True)
    os.startfile(str(target))  # noqa: S606 - opens a validated path through Windows shell association
    return {"opened": True, "path": str(target)}


def list_windows() -> dict[str, Any]:
    _require_windows()
    import ctypes
    user32 = ctypes.windll.user32
    windows = []
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def visit(hwnd, _):
        handle = int(hwnd)
        if not user32.IsWindowVisible(handle):
            return True
        length = user32.GetWindowTextLengthW(handle)
        if not length:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(handle, buffer, length + 1)
        title = buffer.value.strip()
        if title:
            windows.append({"title": title[:200], "minimized": bool(user32.IsIconic(handle)),
                            "foreground": handle == int(user32.GetForegroundWindow() or 0)})
        return True
    callback = callback_type(visit)
    user32.EnumWindows(callback, 0)
    return {"windows": windows[:80]}


def run_tool(tool_id: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Dispatch only registered tool IDs; no shell strings or generated code are accepted."""
    args = dict(args or {})
    registry = {
        "list_directory": lambda: list_directory(str(args.get("path") or "")),
        "search_files": lambda: search_files(str(args.get("path") or ""), str(args.get("pattern") or ""),
                                            max_results=args.get("max_results", 100)),
        "create_folder": lambda: create_folder(str(args.get("path") or ""), str(args.get("name") or "")),
        "copy_file": lambda: copy_file(str(args.get("source") or ""), str(args.get("destination") or "")),
        "move_file": lambda: move_file(str(args.get("source") or ""), str(args.get("destination") or "")),
        "open_path": lambda: open_path(str(args.get("path") or "")),
        "list_windows": list_windows,
    }
    action = registry.get(str(tool_id or ""))
    if action is None:
        raise WindowsToolError(f"Unknown or disallowed Windows tool: {tool_id!r}")
    return action()
