"""Named-window coordinate profiles for permissive, local desktop interaction.

Profiles use the existing window rectangle and never reposition a window. The
coordinates are normalized within that rectangle so they work across display
resolutions. OCR/UIA remain useful for named buttons, but are not a prerequisite
for direct typing into an explicitly named application.
"""
from __future__ import annotations

from typing import Any


# Click points are fractions of the existing window rectangle (0..1).
# Notepad's document surface fills most of the client area. Generic desktop apps
# use a central content point; callers can override this with an explicit point.
APP_PROFILES: dict[str, dict[str, Any]] = {
    "notepad": {"aliases": ("notepad", "notepad.exe"), "type_point": (0.50, 0.50)},
    "file explorer": {"aliases": ("file explorer", "explorer.exe", "explorer"), "type_point": (0.55, 0.50)},
    "chrome": {"aliases": ("chrome", "google chrome", "chrome.exe"), "type_point": (0.50, 0.09)},
    "edge": {"aliases": ("edge", "microsoft edge", "msedge.exe"), "type_point": (0.50, 0.50)},
    "firefox": {"aliases": ("firefox", "firefox.exe"), "type_point": (0.50, 0.50)},
    "generic": {"aliases": (), "type_point": (0.50, 0.50)},
}


def profile_for_app(value: str) -> dict[str, Any]:
    """Return the most specific profile for an app name or window title."""
    normalized = " ".join(str(value or "").casefold().split())
    for name, profile in APP_PROFILES.items():
        if name == "generic":
            continue
        if any(alias in normalized for alias in profile["aliases"]):
            return {"name": name, **profile}
    return {"name": "generic", **APP_PROFILES["generic"]}


def window_bounds(window: dict[str, Any]) -> dict[str, int] | None:
    """Read screen-space window bounds from WAVE's app-window inventory."""
    keys = ("x", "y", "width", "height")
    # Prefer client bounds: they exclude the title bar and borders and are
    # the correct coordinate space for typing into application content.
    for bounds in (window.get("client_bounds"), window.get("bounds"), window.get("rect")):
        bounds = bounds or {}
        if all(type(bounds.get(key)) is int for key in keys):
            if bounds["width"] > 0 and bounds["height"] > 0:
                return {key: bounds[key] for key in keys}
    # Some capture providers expose the four values directly.
    if all(type(window.get(key)) is int for key in keys):
        if window["width"] > 0 and window["height"] > 0:
            return {key: window[key] for key in keys}
    return None


def profile_point(window: dict[str, Any], app_name: str) -> tuple[int, int]:
    """Compute a stable click point inside the window without moving it."""
    bounds = window_bounds(window)
    if bounds is None:
        raise ValueError("The application window has no usable screen bounds.")
    profile = profile_for_app(app_name)
    x_ratio, y_ratio = profile["type_point"]
    x = bounds["x"] + round(bounds["width"] * x_ratio)
    y = bounds["y"] + round(bounds["height"] * y_ratio)
    return x, y
