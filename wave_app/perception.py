"""Local desktop capture, OCR and Windows UI Automation."""
from __future__ import annotations

import ctypes
import logging
import os
import platform
import time
from threading import Event
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cv2
import mss
import numpy as np
from PySide6.QtCore import QThread, Signal

from wave_app.config import AppConfig
from wave_app.screen_graph import ScreenElement, ScreenSnapshot

logger = logging.getLogger(__name__)


def _attention_scan_regions(width: int, height: int, *, overlap: int = 24) -> list[tuple[int, int, int, int]]:
    """Return overlapping screen tiles in human-like top-left to bottom-right reading order."""
    width, height = int(width), int(height)
    if width <= 0 or height <= 0:
        return []
    mid_x, mid_y = width // 2, height // 2
    overlap = max(0, min(int(overlap), min(width, height) // 8))
    regions = []
    for row in range(2):
        for column in range(2):
            left = max(0, column * mid_x - (overlap if column else 0))
            top = max(0, row * mid_y - (overlap if row else 0))
            right = min(width, (column + 1) * mid_x + (overlap if column == 0 else 0))
            bottom = min(height, (row + 1) * mid_y + (overlap if row == 0 else 0))
            if right > left and bottom > top:
                regions.append((left, top, right - left, bottom - top))
    return regions


def _get_active_window(desktop, user32=None):
    """Return the foreground window as a pywinauto UIA specification.

    pywinauto's Desktop object has no get_active() method. Windows exposes the
    foreground HWND through GetForegroundWindow(); pywinauto can then wrap it.
    The user32 parameter is injectable so this behaviour can be unit-tested
    without a live Windows desktop.
    """
    if user32 is None:
        user32 = ctypes.windll.user32

    hwnd = int(user32.GetForegroundWindow())
    if not hwnd:
        return None

    try:
        return desktop.window(handle=hwnd)
    except Exception as exc:
        logger.debug("Could not wrap foreground window handle %s: %s", hwnd, exc)
        return None



def _enumerate_application_windows(user32=None) -> list[dict[str, Any]]:
    """Return visible top-level windows as context, never as click targets."""
    if platform.system() != "Windows":
        return []
    if user32 is None:
        user32 = ctypes.windll.user32
    windows: list[dict[str, Any]] = []
    foreground = int(user32.GetForegroundWindow() or 0)
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def visit(hwnd, _lparam):
        try:
            handle = int(hwnd)
            if not user32.IsWindowVisible(handle):
                return True
            length = int(user32.GetWindowTextLengthW(handle))
            if length <= 0:
                return True
            title_buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(handle, title_buffer, length + 1)
            title = title_buffer.value.strip()
            if not title:
                return True
            process_id = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(handle, ctypes.byref(process_id))
            process_name = ""
            process_handle = None
            try:
                process_handle = user32.OpenProcess(0x1000, False, process_id.value)
                if process_handle:
                    image_buffer = ctypes.create_unicode_buffer(1024)
                    image_size = ctypes.c_ulong(len(image_buffer))
                    if user32.QueryFullProcessImageNameW(process_handle, 0, image_buffer, ctypes.byref(image_size)):
                        process_name = image_buffer.value.replace("/", "\\").rsplit("\\", 1)[-1].casefold()
            except Exception:
                logger.debug("Could not resolve process name for window %s", title)
            finally:
                if process_handle:
                    try:
                        user32.CloseHandle(process_handle)
                    except Exception:
                        pass

            window_bounds = None
            client_bounds = None
            try:
                from ctypes import wintypes
                rect = wintypes.RECT()
                if user32.GetWindowRect(handle, ctypes.byref(rect)):
                    window_bounds = {
                        "x": int(rect.left), "y": int(rect.top),
                        "width": int(rect.right - rect.left),
                        "height": int(rect.bottom - rect.top),
                    }
                client = wintypes.RECT()
                if user32.GetClientRect(handle, ctypes.byref(client)):
                    top_left = wintypes.POINT(client.left, client.top)
                    bottom_right = wintypes.POINT(client.right, client.bottom)
                    if user32.ClientToScreen(handle, ctypes.byref(top_left)) and user32.ClientToScreen(handle, ctypes.byref(bottom_right)):
                        client_bounds = {
                            "x": int(top_left.x), "y": int(top_left.y),
                            "width": int(bottom_right.x - top_left.x),
                            "height": int(bottom_right.y - top_left.y),
                        }
            except Exception:
                logger.debug("Could not resolve geometry for window %s", title)

            windows.append({
                "title": title[:200],
                "process_id": int(process_id.value),
                "process_name": process_name,
                "bounds": window_bounds,
                "client_bounds": client_bounds,
                "visible": True,
                "minimized": bool(user32.IsIconic(handle)),
                "foreground": handle == foreground,
                "z_order": len(windows),
            })
        except Exception:
            logger.debug("Could not inspect a top-level application window", exc_info=True)
        return True

    callback = callback_type(visit)
    user32.EnumWindows(callback, 0)
    return windows[:40]


def run_startup_diagnostics(config: AppConfig) -> list[Any]:
    from dataclasses import dataclass

    @dataclass
    class Check:
        name: str
        message: str

    checks: list[Check] = []
    checks.append(Check("Python", platform.python_version()))
    checks.append(Check("MSS", f"available ({mss.__version__})"))
    checks.append(Check("OpenCV", f"available ({cv2.__version__})"))
    checks.append(Check("NumPy", f"available ({np.__version__})"))

    try:
        import PySide6
        checks.append(Check("PySide6", f"available ({PySide6.__version__})"))
    except Exception as exc:
        checks.append(Check("PySide6", f"ERROR: {exc}"))

    if config.enable_ocr:
        try:
            import pytesseract
            if config.tesseract_cmd:
                if not Path(config.tesseract_cmd).is_file():
                    raise FileNotFoundError(
                        f"TESSERACT_CMD points to a file that does not exist: {config.tesseract_cmd!r}. "
                        "Use single quotes or forward slashes in .env."
                    )
                pytesseract.pytesseract.tesseract_cmd = config.tesseract_cmd
            version = str(pytesseract.get_tesseract_version())
            checks.append(Check("Tesseract OCR", f"available ({version.splitlines()[0]})"))
        except Exception as exc:
            checks.append(Check("Tesseract OCR", f"unavailable: {exc}"))
    else:
        checks.append(Check("Tesseract OCR", "disabled by configuration"))

    if config.enable_windows_ui and platform.system() == "Windows":
        try:
            import pywinauto  # noqa: F401
            checks.append(Check("Windows UI Automation", "pywinauto available"))
        except Exception as exc:
            checks.append(Check("Windows UI Automation", f"unavailable: {exc}"))
    else:
        checks.append(Check("Windows UI Automation", "disabled or non-Windows platform"))

    if config.groq_ready:
        checks.append(Check("Groq", f"configured; model={config.groq_model}"))
    elif config.enable_groq:
        checks.append(Check("Groq", "enabled but missing API key or model; cloud interpretation disabled"))
    else:
        checks.append(Check("Groq", "disabled; local perception remains active"))

    return checks


class PerceptionEngine:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self._previous_gray: np.ndarray | None = None
        self._capture_count = 0
        self._last_uia_log = 0.0
        self._last_uia_warning = 0.0
        self.browser_cdp_port = max(0, int(os.getenv("WAVE_BROWSER_CDP_PORT", "0")))
        self.full_uia_every_n_scans = max(1, int(getattr(config, "full_uia_every_n_scans", os.getenv("WAVE_FULL_UIA_EVERY_N_SCANS", "4"))))

    def capture(self) -> tuple[np.ndarray, int, int]:
        with mss.mss() as grabber:
            monitor = grabber.monitors[0]
            shot = np.asarray(grabber.grab(monitor))
        frame = cv2.cvtColor(shot, cv2.COLOR_BGRA2BGR)
        height, width = frame.shape[:2]
        return frame, width, height

    def _change_percent(self, frame: np.ndarray) -> float:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        small = cv2.resize(gray, (320, 180), interpolation=cv2.INTER_AREA)
        if self._previous_gray is None:
            self._previous_gray = small
            return 100.0
        difference = cv2.absdiff(self._previous_gray, small)
        changed = float(np.count_nonzero(difference > 18)) / difference.size * 100.0
        self._previous_gray = small
        return changed

    def _ocr(self, frame: np.ndarray, snapshot: ScreenSnapshot) -> None:
        """Run native and contrast-enhanced OCR passes, then merge duplicate lines."""
        if not self.config.enable_ocr:
            return
        try:
            import pytesseract
            if self.config.tesseract_cmd:
                pytesseract.pytesseract.tesseract_cmd = self.config.tesseract_cmd

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            enlarged = cv2.resize(
                gray, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC
            )
            enhanced = cv2.createCLAHE(
                clipLimit=2.0, tileGridSize=(8, 8)
            ).apply(enlarged)
            passes = [
                ("native", frame, 1.0),
                ("enhanced", enhanced, 1.5),
            ]
            observations: list[dict[str, Any]] = []
            pass_errors: list[str] = []
            attention_regions = _attention_scan_regions(frame.shape[1], frame.shape[0])
            logger.info(
                "OCR attention scan: %d overlapping regions in reading order (top-left to bottom-right)",
                len(attention_regions),
            )

            for pass_name, image, scale in passes:
                for region_index, (region_x, region_y, region_width, region_height) in enumerate(attention_regions, start=1):
                    crop_left = int(round(region_x * scale))
                    crop_top = int(round(region_y * scale))
                    crop_right = int(round((region_x + region_width) * scale))
                    crop_bottom = int(round((region_y + region_height) * scale))
                    region_image = image[crop_top:crop_bottom, crop_left:crop_right]
                    if region_image.size == 0:
                        pass_errors.append(f"{pass_name} region {region_index}: empty crop")
                        continue
                    logger.debug("OCR attention region %d/%d: %s", region_index, len(attention_regions), (region_x, region_y, region_width, region_height))
                    try:
                        data = pytesseract.image_to_data(
                            region_image,
                            lang=self.config.ocr_language,
                            output_type=pytesseract.Output.DICT,
                            config="--oem 3 --psm 11",
                        )
                        lines: dict[tuple[int, int, int], list[dict[str, Any]]] = {}
                        for index, raw_text in enumerate(data["text"]):
                            word = " ".join(str(raw_text).split())
                            if not word:
                                continue
                            try:
                                confidence = max(
                                    0.0, min(1.0, float(data["conf"][index]) / 100.0)
                                )
                            except (ValueError, TypeError):
                                confidence = 0.0
                            if confidence < 0.20:
                                continue
                            x = region_x + round(int(data["left"][index]) / scale)
                            y = region_y + round(int(data["top"][index]) / scale)
                            word_width = round(int(data["width"][index]) / scale)
                            word_height = round(int(data["height"][index]) / scale)
                            if word_width <= 0 or word_height <= 0:
                                continue
                            line_key = (
                                int(data.get("block_num", [0] * len(data["text"]))[index]),
                                int(data.get("par_num", [0] * len(data["text"]))[index]),
                                int(data.get("line_num", [index] * len(data["text"]))[index]),
                            )
                            lines.setdefault(line_key, []).append({
                                "text": word,
                                "confidence": confidence,
                                "x": x,
                                "y": y,
                                "right": x + word_width,
                                "bottom": y + word_height,
                            })

                        for words in lines.values():
                            words.sort(key=lambda word: word["x"])
                            line_text = " ".join(word["text"] for word in words).strip()
                            if not line_text:
                                continue
                            x = min(word["x"] for word in words)
                            y = min(word["y"] for word in words)
                            right = max(word["right"] for word in words)
                            bottom = max(word["bottom"] for word in words)
                            observations.append({
                                "text": line_text[:300],
                                "bounds": (x, y, right - x, bottom - y),
                                "confidence": sum(word["confidence"] for word in words) / len(words),
                                "pass": pass_name,
                            })
                    except Exception as exc:
                        pass_errors.append(f"{pass_name} region {region_index}: {exc}")
                        logger.warning("OCR %s attention region %d/%d failed: %s", pass_name, region_index, len(attention_regions), exc)

            # Merge repeated detections of the same line from the two image passes.
            merged: list[dict[str, Any]] = []
            for item in observations:
                text_key = " ".join(item["text"].casefold().split())
                x, y, width, height = item["bounds"]
                duplicate_index = None
                for index, existing in enumerate(merged):
                    if " ".join(existing["text"].casefold().split()) != text_key:
                        continue
                    ex, ey, ew, eh = existing["bounds"]
                    ix = max(0, min(x + width, ex + ew) - max(x, ex))
                    iy = max(0, min(y + height, ey + eh) - max(y, ey))
                    intersection = ix * iy
                    union = width * height + ew * eh - intersection
                    iou = intersection / union if union > 0 else 0.0
                    center_distance = (
                        ((x + width / 2) - (ex + ew / 2)) ** 2
                        + ((y + height / 2) - (ey + eh / 2)) ** 2
                    ) ** 0.5
                    if iou >= 0.35 or center_distance <= max(14, min(height, eh) * 0.8):
                        duplicate_index = index
                        break
                if duplicate_index is None:
                    merged.append(item)
                elif item["confidence"] > merged[duplicate_index]["confidence"]:
                    merged[duplicate_index] = item

            selected = sorted(
                merged, key=lambda item: item["confidence"], reverse=True
            )[:self.config.max_ocr_items]
            selected.sort(key=lambda item: (item["bounds"][1], item["bounds"][0]))
            for found, item in enumerate(selected):
                snapshot.add_element(ScreenElement(
                    element_id=f"ocr_{found:03d}",
                    element_type="text",
                    text=item["text"],
                    bounds=item["bounds"],
                    confidence=item["confidence"],
                    source="ocr",
                ))

            logger.info(
                "OCR complete: %d unique text regions detected from %d observations "
                "(native/enhanced passes)",
                len(selected), len(observations),
            )
            if not observations and pass_errors:
                snapshot.notes.append("OCR unavailable: " + " | ".join(pass_errors))
        except Exception as exc:
            snapshot.notes.append(f"OCR unavailable: {exc}")
            logger.warning("OCR failed (screen capture continues): %s", exc)

    def _windows_ui(self, snapshot: ScreenSnapshot) -> None:
        """Read controls from every visible on-screen top-level window.

        The screenshot is the source of truth for what occupies the desktop.
        UI Automation is supplemental structured metadata: it is no longer
        restricted to the foreground window. Controls outside the captured
        desktop, minimized windows and empty non-editable nodes are discarded.
        """
        if not getattr(self.config, "enable_windows_ui", False) or platform.system() != "Windows":
            return
        try:
            from pywinauto import Desktop

            desktop = Desktop(backend="uia")
            snapshot.application_windows = _enumerate_application_windows()
            foreground = _get_active_window(desktop)
            if foreground is not None:
                try:
                    snapshot.active_window = foreground.window_text() or "Unknown window"
                except Exception:
                    snapshot.active_window = "Unknown window"

            windows_by_title = {
                str(item.get("title") or "").strip().casefold(): item
                for item in snapshot.application_windows
            }
            try:
                visible_windows = desktop.windows(visible_only=True)
            except TypeError:
                visible_windows = desktop.windows()
            except Exception:
                visible_windows = []

            def window_priority(window):
                try:
                    title = (window.window_text() or "").strip().casefold()
                except Exception:
                    title = ""
                metadata = windows_by_title.get(title, {})
                return 0 if metadata.get("foreground") else 1

            visible_windows = sorted(list(visible_windows or []), key=window_priority)
            screen_left, screen_top = 0, 0
            screen_right = int(snapshot.screen_width)
            screen_bottom = int(snapshot.screen_height)
            added = 0
            visited = set()
            skipped_windows = 0

            for window in visible_windows[:30]:
                if added >= 1500:
                    break
                try:
                    if hasattr(window, "is_visible") and not window.is_visible():
                        continue
                    title = (window.window_text() or "").strip()[:200] or "Untitled window"
                    metadata = windows_by_title.get(title.casefold(), {})
                    if metadata.get("minimized"):
                        continue
                    if metadata.get("process_id") == os.getpid():
                        # WAVE's own overlay/control panel is excluded from the
                        # captured application surface and must not become a target.
                        continue
                    current_z_order = metadata.get("z_order", 10_000)
                    window_rect = window.rectangle()
                    wx1, wy1 = int(window_rect.left), int(window_rect.top)
                    wx2, wy2 = int(window_rect.right), int(window_rect.bottom)
                    if wx2 <= screen_left or wy2 <= screen_top or wx1 >= screen_right or wy1 >= screen_bottom:
                        continue
                    descendants = window.descendants()
                except Exception as exc:
                    skipped_windows += 1
                    logger.debug("Could not enumerate visible UIA window: %s", exc)
                    continue

                window_added = 0
                for control in descendants:
                    if added >= 1500 or window_added >= 500:
                        break
                    try:
                        rect = control.rectangle()
                        x1, y1 = int(rect.left), int(rect.top)
                        x2, y2 = int(rect.right), int(rect.bottom)
                        if x2 <= screen_left or y2 <= screen_top or x1 >= screen_right or y1 >= screen_bottom:
                            continue
                        # Clip partially visible controls to the captured desktop.
                        x1, y1 = max(screen_left, x1), max(screen_top, y1)
                        x2, y2 = min(screen_right, x2), min(screen_bottom, y2)
                        width, height = x2 - x1, y2 - y1
                        if width <= 0 or height <= 0:
                            continue

                        center_x, center_y = x1 + width / 2, y1 + height / 2
                        occluded = False
                        for other in snapshot.application_windows:
                            other_z = other.get("z_order")
                            other_bounds = other.get("bounds") or {}
                            if (
                                other.get("title", "").casefold() == title.casefold()
                                or type(other_z) is not int
                                or type(current_z_order) is not int
                                or other_z >= current_z_order
                            ):
                                continue
                            if not all(type(other_bounds.get(key)) is int for key in ("x", "y", "width", "height")):
                                continue
                            if (
                                other_bounds["x"] <= center_x <= other_bounds["x"] + other_bounds["width"]
                                and other_bounds["y"] <= center_y <= other_bounds["y"] + other_bounds["height"]
                            ):
                                occluded = True
                                break
                        if occluded:
                            continue

                        text = (control.window_text() or "").strip()
                        control_type = control.element_info.control_type or "control"
                        if not text and control_type not in {"Edit", "Document"}:
                            continue
                        if not text and control_type == "Document":
                            try:
                                if not control.is_keyboard_focusable():
                                    continue
                            except Exception:
                                continue

                        signature = (
                            control_type.casefold(), " ".join(text.casefold().split()),
                            x1, y1, width, height,
                        )
                        if signature in visited:
                            continue
                        visited.add(signature)
                        clickable = control_type in {
                            "Button", "Hyperlink", "TabItem", "MenuItem",
                            "CheckBox", "RadioButton", "ToggleButton", "SplitButton",
                            "ListItem", "TreeItem", "Slider", "Spinner", "ScrollBar",
                        }
                        snapshot.add_element(ScreenElement(
                            element_id=f"uia_{added:04d}",
                            element_type=("edit" if control_type == "Document" else control_type.lower()),
                            text=text[:300],
                            bounds=(x1, y1, width, height),
                            confidence=1.0,
                            source="uia",
                            clickable=clickable,
                            parent=title,
                            window_title=title,
                            process_name=str(metadata.get("process_name") or ""),
                        ))
                        added += 1
                        window_added += 1
                    except Exception:
                        continue

            now = time.monotonic()
            if now - self._last_uia_log >= 10:
                logger.info(
                    "Windows UI Automation: %d controls across %d visible windows "
                    "(%d skipped); foreground=%s",
                    added, min(len(visible_windows), 30), skipped_windows,
                    snapshot.active_window,
                )
                self._last_uia_log = now
            if not visible_windows:
                snapshot.notes.append("Windows UI Automation found no visible top-level windows.")
        except Exception as exc:
            snapshot.notes.append(f"Windows UI Automation unavailable: {exc}")
            now = time.monotonic()
            if now - self._last_uia_warning >= 15:
                logger.warning("Windows UI Automation failed: %s", exc)
                self._last_uia_warning = now

    def _browser_dom(self, snapshot: ScreenSnapshot) -> None:
        """Add optional local Chrome DOM observations when CDP was explicitly enabled."""
        try:
            foreground = next((item for item in snapshot.application_windows if item.get("foreground")), {})
            if str(foreground.get("process_name") or "").casefold() not in {"chrome.exe", "msedge.exe"}:
                return
            from wave_app.browser_access import read_browser_elements
            elements = read_browser_elements(self.browser_cdp_port, active_title=str(foreground.get("title") or ""), max_elements=350)
            client = foreground.get("client_bounds") or foreground.get("bounds") or {}
            if not all(type(client.get(key)) is int for key in ("x", "y", "width", "height")):
                snapshot.notes.append("Browser DOM access enabled, but the foreground browser has no usable window bounds.")
                return
            if not elements:
                return
            viewport_width = max(1, int(elements[0].get("viewport_width") or client["width"]))
            viewport_height = max(1, int(elements[0].get("viewport_height") or client["height"]))
            scale = max(1.0, float(elements[0].get("device_pixel_ratio") or 1.0))
            content_left = float(elements[0].get("screen_x") or 0) + max(0, int(elements[0].get("outer_width") or viewport_width) - viewport_width) / 2
            content_top = float(elements[0].get("screen_y") or 0) + max(0, int(elements[0].get("outer_height") or viewport_height) - viewport_height)
            for item in elements[:350]:
                text = " ".join(str(item.get("text") or "").split())[:220]
                x = round((content_left + int(item.get("x", 0))) * scale)
                y = round((content_top + int(item.get("y", 0))) * scale)
                width = max(1, round(int(item.get("width", 1)) * scale))
                height = max(1, round(int(item.get("height", 1)) * scale))
                if not text and not item.get("input"):
                    continue
                control_type = "edit" if item.get("input") else "hyperlink" if item.get("role") == "link" else str(item.get("role") or item.get("tag") or "control").casefold()
                snapshot.add_element(ScreenElement(element_id=str(item.get("id") or f"dom_{len(snapshot.elements):04d}"),
                    element_type=control_type, text=text, bounds=(x, y, width, height), confidence=0.98,
                    source="dom", clickable=bool(item.get("clickable")), parent=str(foreground.get("title") or ""),
                    window_title=str(foreground.get("title") or ""), process_name=str(foreground.get("process_name") or "")))
            logger.info("Local Chrome DOM adapter added %d visible element observations", len(elements))
        except Exception as exc:
            snapshot.notes.append(f"Browser DOM adapter unavailable: {exc}")
            logger.debug("Browser DOM adapter failed; OCR/UIA remain available: %s", exc)

    def _foreground_editable_context(self, snapshot: ScreenSnapshot) -> None:
        """Add only the foreground app's focused editable control to the OCR model.

        Full UIA tree crawling is intentionally not used by the active scanner.
        This narrow probe supplies the missing semantic evidence for a text field
        the user has already focused, while OCR remains responsible for the
        rest of the desktop.
        """
        if not getattr(self.config, "enable_windows_ui", False) or platform.system() != "Windows":
            return
        try:
            # WAVE's own control panel must never be mistaken for the
            # user's active text field.
            windows = _enumerate_application_windows()
            snapshot.application_windows = [
                item for item in windows
                if item.get("process_id") != os.getpid()
            ]
            foreground_metadata = next(
                (item for item in windows if item.get("foreground")),
                {},
            )
            if foreground_metadata.get("process_id") == os.getpid():
                return

            from pywinauto import Desktop

            desktop = Desktop(backend="uia")
            foreground = _get_active_window(desktop)
            if foreground is None:
                return
            try:
                snapshot.active_window = foreground.window_text() or snapshot.active_window
            except Exception:
                pass

            focused = None
            # Ask Windows which child HWND owns the keyboard focus. This is
            # more reliable than assuming the foreground top-level window is
            # itself the editable control.
            try:
                from ctypes import wintypes

                user32 = ctypes.windll.user32
                foreground_hwnd = int(user32.GetForegroundWindow() or 0)
                process_id = wintypes.DWORD()
                thread_id = int(user32.GetWindowThreadProcessId(
                    foreground_hwnd, ctypes.byref(process_id)
                )) if foreground_hwnd else 0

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
                        ("rcCaret", wintypes.RECT),
                    ]

                if thread_id:
                    focus_info = GUITHREADINFO()
                    focus_info.cbSize = ctypes.sizeof(GUITHREADINFO)
                    if user32.GetGUIThreadInfo(thread_id, ctypes.byref(focus_info)):
                        focus_hwnd = int(focus_info.hwndFocus or 0)
                        if focus_hwnd:
                            focused = desktop.window(handle=focus_hwnd).wrapper_object()
            except Exception as exc:
                logger.debug("Win32 focused-control lookup failed: %s", exc)

            if focused is None:
                # Fallback for pywinauto backends that expose a focus wrapper.
                try:
                    focused = foreground.get_focus()
                except Exception as exc:
                    logger.debug("Could not inspect foreground focused control: %s", exc)
            if focused is None:
                return

            try:
                control_type = str(focused.element_info.control_type or "").casefold()
                if control_type not in {"edit", "document"}:
                    return
                rect = focused.rectangle()
                x1, y1 = int(rect.left), int(rect.top)
                x2, y2 = int(rect.right), int(rect.bottom)
                x1, y1 = max(0, x1), max(0, y1)
                x2 = min(int(snapshot.screen_width), x2)
                y2 = min(int(snapshot.screen_height), y2)
                if x2 <= x1 or y2 <= y1:
                    return
                try:
                    text = (focused.window_text() or "").strip()[:300]
                except Exception:
                    text = ""
                title = str(snapshot.active_window or "")
                metadata = next(
                    (
                        item for item in snapshot.application_windows
                        if item.get("foreground")
                    ),
                    {},
                )
                snapshot.add_element(ScreenElement(
                    element_id="uia_focused_editable",
                    element_type="edit",
                    text=text,
                    bounds=(x1, y1, x2 - x1, y2 - y1),
                    confidence=1.0,
                    source="uia",
                    clickable=False,
                    parent=title,
                    window_title=title,
                    process_name=str(metadata.get("process_name") or ""),
                ))
                logger.debug(
                    "Focused editable control observed: type=%s bounds=(%d,%d,%d,%d)",
                    control_type, x1, y1, x2 - x1, y2 - y1,
                )
            except Exception as exc:
                logger.debug("Focused control was not a usable editable field: %s", exc)
        except Exception as exc:
            # OCR still provides a complete visual scan if the accessibility
            # provider is unavailable or the application does not expose focus.
            logger.debug("Focused editable-control probe unavailable: %s", exc)

    def scan_once(self) -> tuple[ScreenSnapshot, np.ndarray]:
        started = time.perf_counter()
        capture_started_at = datetime.now(timezone.utc).isoformat()
        frame, width, height = self.capture()
        snapshot = ScreenSnapshot.create(width, height)
        snapshot.captured_at = capture_started_at
        snapshot.changed_percent = self._change_percent(frame)
        # OCR remains the full-desktop perception source. A narrow UIA probe
        # adds only the foreground app's currently focused editable field (and
        # window metadata needed for verified app profiles such as Notepad).
        self._ocr(frame, snapshot)
        if self.config.enable_windows_ui and self._capture_count % self.full_uia_every_n_scans == 0:
            self._windows_ui(snapshot)
        self._foreground_editable_context(snapshot)
        if self.browser_cdp_port and platform.system() == "Windows" and self._capture_count % self.full_uia_every_n_scans == 0:
            self._browser_dom(snapshot)
        self._capture_count += 1
        logger.info(
            "SCAN #%d | %dx%d | changed=%.2f%% | elements=%d | elapsed=%.0fms",
            self._capture_count, width, height, snapshot.changed_percent,
            len(snapshot.elements), (time.perf_counter() - started) * 1000,
        )
        return snapshot, frame


class PerceptionWorker(QThread):
    snapshot_ready = Signal(object, object)
    status_changed = Signal(str)
    scan_failed = Signal(str)

    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self.config = config
        self.engine = PerceptionEngine(config)
        self._running = True
        self._paused = False
        self._scan_requested = Event()

    def set_paused(self, paused: bool) -> None:
        self._paused = paused
        self.status_changed.emit("Paused" if paused else "Monitoring")

    def request_scan(self) -> None:
        self._scan_requested.set()
        self.status_changed.emit("Immediate scan requested")

    def stop(self) -> None:
        self._running = False

    def run(self) -> None:
        logger.info("Perception worker started")
        self.status_changed.emit("Monitoring")
        while self._running:
            requested = self._scan_requested.is_set()
            if self._paused and not requested:
                self.msleep(100)
                continue
            if requested:
                self._scan_requested.clear()
            try:
                snapshot, frame = self.engine.scan_once()
                self.snapshot_ready.emit(snapshot, frame)
            except Exception as exc:
                logger.exception("Screen scan failed")
                self.scan_failed.emit(str(exc))
            # Do not add the normal polling delay when F9/tray requested a
            # scan while the current capture was still running.
            if self._scan_requested.is_set():
                continue
            self.msleep(self.config.capture_interval_ms)
        logger.info("Perception worker stopped")