"""Local desktop capture, OCR and Windows UI Automation."""
from __future__ import annotations

import ctypes
import logging
import platform
import time
from pathlib import Path
from typing import Any

import cv2
import mss
import numpy as np
from PySide6.QtCore import QThread, Signal

from wave_app.config import AppConfig
from wave_app.screen_graph import ScreenElement, ScreenSnapshot

logger = logging.getLogger(__name__)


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
        if not self.config.enable_ocr:
            return
        try:
            import pytesseract
            if self.config.tesseract_cmd:
                pytesseract.pytesseract.tesseract_cmd = self.config.tesseract_cmd
            data = pytesseract.image_to_data(
                frame,
                lang=self.config.ocr_language,
                output_type=pytesseract.Output.DICT,
                config="--psm 11",
            )
            # Group OCR words into line-sized targets so multi-word browser labels
            # can be matched and clicked as one visible text region.
            lines: dict[tuple[int, int, int], list[dict[str, Any]]] = {}
            for index, raw_text in enumerate(data["text"]):
                text = " ".join(str(raw_text).split())
                if not text:
                    continue
                try:
                    confidence = max(0.0, min(1.0, float(data["conf"][index]) / 100.0))
                except (ValueError, TypeError):
                    confidence = 0.0
                if confidence < 0.30:
                    continue
                x, y = int(data["left"][index]), int(data["top"][index])
                word_width, word_height = int(data["width"][index]), int(data["height"][index])
                if word_width <= 0 or word_height <= 0:
                    continue
                line_key = (
                    int(data.get("block_num", [0] * len(data["text"]))[index]),
                    int(data.get("par_num", [0] * len(data["text"]))[index]),
                    int(data.get("line_num", [index] * len(data["text"]))[index]),
                )
                lines.setdefault(line_key, []).append({
                    "text": text, "confidence": confidence, "x": x, "y": y,
                    "right": x + word_width, "bottom": y + word_height,
                })

            found = 0
            ordered_lines = sorted(
                lines.values(),
                key=lambda words: (min(word["y"] for word in words), min(word["x"] for word in words)),
            )
            for words in ordered_lines:
                words.sort(key=lambda word: word["x"])
                line_text = " ".join(word["text"] for word in words).strip()
                if not line_text:
                    continue
                x = min(word["x"] for word in words)
                y = min(word["y"] for word in words)
                right = max(word["right"] for word in words)
                bottom = max(word["bottom"] for word in words)
                confidence = sum(word["confidence"] for word in words) / len(words)
                snapshot.add_element(ScreenElement(
                    element_id=f"ocr_{found:03d}", element_type="text",
                    text=line_text[:300], bounds=(x, y, right - x, bottom - y),
                    confidence=confidence, source="ocr",
                ))
                found += 1
                if found >= self.config.max_ocr_items:
                    break
            logger.info("OCR complete: %d text regions detected", found)
        except Exception as exc:
            snapshot.notes.append(f"OCR unavailable: {exc}")
            logger.warning("OCR failed (screen capture continues): %s", exc)

    def _windows_ui(self, snapshot: ScreenSnapshot) -> None:
        if not self.config.enable_windows_ui or platform.system() != "Windows":
            return
        try:
            from pywinauto import Desktop

            desktop = Desktop(backend="uia")
            active = _get_active_window(desktop)
            if active is not None:
                try:
                    snapshot.active_window = active.window_text() or "Untitled window"
                except Exception:
                    snapshot.active_window = "Unknown window"

            # Inspect the foreground window first, then other top-level windows.
            # This makes the active application useful even if the desktop has
            # many background windows, while retaining cross-application coverage.
            windows = desktop.windows()
            if active is not None:
                active_handle = getattr(getattr(active, "element_info", None), "handle", None)
                ordered_windows = []
                if active_handle is not None:
                    ordered_windows.append(active)
                ordered_windows.extend(
                    window for window in windows
                    if getattr(getattr(window, "element_info", None), "handle", None) != active_handle
                )
            else:
                ordered_windows = windows

            added = 0
            for window in ordered_windows:
                try:
                    if hasattr(window, "is_visible") and not window.is_visible():
                        continue
                    descendants = window.descendants()
                except Exception:
                    continue

                for control in descendants:
                    if added >= 100:
                        break
                    try:
                        text = (control.window_text() or "").strip()
                        rect = control.rectangle()
                        width, height = rect.right - rect.left, rect.bottom - rect.top
                        if not text or width <= 0 or height <= 0:
                            continue
                        control_type = control.element_info.control_type or "control"
                        clickable = control_type in {
                            "Button", "Hyperlink", "TabItem", "MenuItem",
                            "CheckBox", "RadioButton", "ToggleButton", "SplitButton",
                            "ListItem", "TreeItem", "Slider", "Spinner", "ScrollBar",
                        }
                        snapshot.add_element(ScreenElement(
                            element_id=f"uia_{added:03d}",
                            element_type=control_type.lower(),
                            text=text[:300],
                            bounds=(rect.left, rect.top, width, height),
                            confidence=1.0,
                            source="uia",
                            clickable=clickable,
                        ))
                        added += 1
                    except Exception:
                        continue
                if added >= 100:
                    break

            now = time.monotonic()
            if now - self._last_uia_log >= 10:
                logger.info(
                    "Windows UI Automation: %d controls detected; active window=%s",
                    added, snapshot.active_window,
                )
                self._last_uia_log = now
        except Exception as exc:
            snapshot.notes.append(f"Windows UI Automation unavailable: {exc}")
            now = time.monotonic()
            if now - self._last_uia_warning >= 15:
                logger.warning("Windows UI Automation failed: %s", exc)
                self._last_uia_warning = now

    def scan_once(self) -> tuple[ScreenSnapshot, np.ndarray]:
        started = time.perf_counter()
        frame, width, height = self.capture()
        snapshot = ScreenSnapshot.create(width, height)
        snapshot.changed_percent = self._change_percent(frame)
        self._windows_ui(snapshot)
        self._ocr(frame, snapshot)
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
        self._scan_requested = False

    def set_paused(self, paused: bool) -> None:
        self._paused = paused
        self.status_changed.emit("Paused" if paused else "Monitoring")

    def request_scan(self) -> None:
        self._scan_requested = True

    def stop(self) -> None:
        self._running = False

    def run(self) -> None:
        logger.info("Perception worker started")
        self.status_changed.emit("Monitoring")
        while self._running:
            if self._paused and not self._scan_requested:
                self.msleep(100)
                continue
            self._scan_requested = False
            try:
                snapshot, frame = self.engine.scan_once()
                self.snapshot_ready.emit(snapshot, frame)
            except Exception as exc:
                logger.exception("Screen scan failed")
                self.scan_failed.emit(str(exc))
            self.msleep(self.config.capture_interval_ms)
        logger.info("Perception worker stopped")
