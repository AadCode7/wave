"""Local desktop capture, OCR and Windows UI Automation."""
from __future__ import annotations

import ctypes
import logging
import platform
import time
from urllib.parse import urlsplit, urlunsplit
from threading import Event, Lock
from queue import Empty, Queue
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



def _pharmarag_address_value(control_type: str, control_name: str, value: str) -> str:
    """Return only a directly observed PharmaRAG URL from a browser address control."""
    if str(control_type).casefold() != "edit":
        return ""
    name = str(control_name or "").casefold()
    if not any(term in name for term in ("address and search bar", "address bar", "omnibox")):
        return ""
    candidate = " ".join(str(value or "").split()).strip()
    if "pharmarag.vercel.app" not in candidate.casefold():
        return ""
    if not candidate.casefold().startswith(("http://", "https://")):
        candidate = "https://" + candidate
    try:
        parts = urlsplit(candidate)
        host = parts.hostname or ""
        if parts.port:
            host += f":{parts.port}"
        candidate = urlunsplit((parts.scheme, host, parts.path, "", ""))
    except ValueError:
        return ""
    return candidate[:500]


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
    if platform.system() == "Windows":
        try:
            import dxcam
            checks.append(Check("Screen capture", f"DXcam/DXGI available ({getattr(dxcam, '__version__', 'installed')})"))
        except Exception as exc:
            checks.append(Check("Screen capture", f"DXcam/DXGI unavailable: {exc}"))
    else:
        checks.append(Check("Screen capture", f"MSS available ({mss.__version__})"))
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
        self.browser_adapter = None
        # Windows uses DXcam's DXGI Desktop Duplication backend. This avoids
        # the MSS/GDI capture path implicated in native access violations on
        # some Windows desktop configurations. Other platforms retain MSS.
        self._grabber = None
        self._capture_backend: str | None = None
        self._capture_lock = Lock()

    def capture(self) -> tuple[np.ndarray, int, int]:
        with self._capture_lock:
            if platform.system() == "Windows":
                if self._grabber is None:
                    import dxcam

                    self._grabber = dxcam.create(
                        output_idx=0,
                        output_color="BGR",
                        backend="dxgi",
                        processor_backend="cv2",
                    )
                    if self._grabber is None:
                        raise RuntimeError("DXcam could not initialize the primary display.")
                    self._capture_backend = "DXcam/DXGI"
                    logger.info("Screen capture backend initialized: %s", self._capture_backend)

                # WAVE captures on demand. Request the latest frame even when
                # the display has not rendered a new frame since the prior scan.
                captured = self._grabber.grab(new_frame_only=False)
                if captured is None:
                    raise RuntimeError("DXcam returned no frame for the primary display.")
                frame = np.array(captured, copy=True)
                if frame.ndim != 3 or frame.shape[2] != 3:
                    raise RuntimeError(
                        f"DXcam returned an unexpected frame shape: {frame.shape!r}"
                    )
            else:
                # MSS remains the cross-platform fallback. Keep its GDI context
                # scoped to a single capture instead of retaining native handles.
                with mss.mss() as grabber:
                    screenshot = grabber.grab(grabber.monitors[0])
                    shot = np.array(screenshot, copy=True)
                frame = cv2.cvtColor(shot, cv2.COLOR_BGRA2BGR)
                self._capture_backend = "MSS"

            height, width = frame.shape[:2]
            return frame, width, height

    def close(self) -> None:
        """Release native capture resources after the perception worker stops."""
        with self._capture_lock:
            grabber, self._grabber = self._grabber, None
            if grabber is not None:
                try:
                    grabber.release()
                except Exception:
                    logger.exception("Could not release the DXcam capture backend")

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

            for pass_name, image, scale in passes:
                try:
                    data = pytesseract.image_to_data(
                        image,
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
                        x = round(int(data["left"][index]) / scale)
                        y = round(int(data["top"][index]) / scale)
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
                    pass_errors.append(f"{pass_name}: {exc}")
                    logger.warning("OCR %s pass failed: %s", pass_name, exc)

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
        if not self.config.enable_windows_ui or platform.system() != "Windows":
            return
        try:
            from pywinauto import Desktop

            desktop = Desktop(backend="uia")
            snapshot.application_windows = _enumerate_application_windows()
            active = _get_active_window(desktop)
            if active is not None:
                try:
                    snapshot.active_window = active.window_text() or "Untitled window"
                except Exception:
                    snapshot.active_window = "Unknown window"

            # The screenshot is a view of the desktop, but UI Automation
            # targets must belong to the foreground window. Scanning background
            # windows creates false duplicates (for example, Sign in controls
            # from another browser window that is not currently on screen).
            ordered_windows = [active] if active is not None else []
            if active is None:
                logger.warning(
                    "Windows UI Automation skipped: no foreground window handle was available"
                )

            added = 0
            for window in ordered_windows:
                try:
                    if hasattr(window, "is_visible") and not window.is_visible():
                        continue
                    descendants = window.descendants()
                except Exception:
                    continue

                for control in descendants:
                    if added >= getattr(self.config, "max_uia_items", 1500):
                        break
                    try:
                        text = (control.window_text() or "").strip()
                        rect = control.rectangle()
                        width, height = rect.right - rect.left, rect.bottom - rect.top
                        control_type = control.element_info.control_type or "control"
                        control_name = getattr(control.element_info, "name", "") or ""
                        # Read the active browser's address control through Windows UIA.
                        # This is local accessibility data, not a Chrome extension or CDP.
                        if control_type == "Edit" and any(
                            term in str(control_name).casefold()
                            for term in ("address and search bar", "address bar", "omnibox")
                        ):
                            try:
                                address_value = control.get_value()
                            except Exception:
                                address_value = text
                            observed_url = _pharmarag_address_value(control_type, control_name, address_value)
                            if observed_url:
                                snapshot.add_element(ScreenElement(
                                    element_id=f"uia_browser_url_{added:03d}",
                                    element_type="text",
                                    text=observed_url,
                                    bounds=(rect.left, rect.top, width, height),
                                    confidence=1.0,
                                    source="uia",
                                    clickable=False,
                                ))
                            # Never expose the browser omnibox as a generic task input.
                            continue
                        # Empty Edit controls and non-browser focusable Document
                        # surfaces can be editable; Chrome's page Document is not.
                        if (not text and control_type not in {"Edit", "Document"}) or width <= 0 or height <= 0:
                            continue
                        if not text and control_type == "Document":
                            try:
                                if not control.is_keyboard_focusable():
                                    continue
                            except Exception:
                                continue
                        foreground_is_chrome = (
                            "chrome" in str(snapshot.active_window or "").casefold()
                            or any(
                                item.get("foreground")
                                and str(item.get("process_name") or "").casefold().startswith("chrome")
                                for item in (snapshot.application_windows or [])
                            )
                        )
                        if control_type == "Document":
                            try:
                                keyboard_focusable = bool(control.is_keyboard_focusable())
                            except Exception:
                                keyboard_focusable = False
                            element_type = (
                                "document" if foreground_is_chrome
                                else "edit" if keyboard_focusable
                                else "document"
                            )
                        else:
                            element_type = control_type.casefold()

                        clickable = control_type in {
                            "Button", "Hyperlink", "TabItem", "MenuItem",
                            "CheckBox", "RadioButton", "ToggleButton", "SplitButton",
                            "ListItem", "TreeItem", "Slider", "Spinner", "ScrollBar",
                        }
                        snapshot.add_element(ScreenElement(
                            element_id=f"uia_{added:03d}",
                            element_type=element_type,
                            text=text[:300],
                            bounds=(rect.left, rect.top, width, height),
                            confidence=1.0,
                            source="uia",
                            clickable=clickable,
                        ))
                        added += 1
                    except Exception:
                        continue
                if added >= getattr(self.config, "max_uia_items", 1500):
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
        capture_started_at = datetime.now(timezone.utc).isoformat()
        frame, width, height = self.capture()
        snapshot = ScreenSnapshot.create(width, height)
        snapshot.captured_at = capture_started_at
        snapshot.changed_percent = self._change_percent(frame)
        self._windows_ui(snapshot)
        self._ocr(frame, snapshot)
        if self.browser_adapter is not None:
            try:
                self.browser_adapter.observe(snapshot)
            except Exception as exc:
                snapshot.notes.append(f"Browser DOM perception unavailable: {exc}")
                logger.warning("Browser DOM perception failed: %s", exc)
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
    browser_status_changed = Signal(str)
    browser_action_ready = Signal(object)

    def __init__(self, config: AppConfig) -> None:
        super().__init__()
        self.config = config
        self.engine = PerceptionEngine(config)
        self._running = True
        self._paused = False
        self._scan_requested = Event()
        self._browser_connect_requested = Event()
        self._browser_disconnect_requested = Event()
        self._browser_actions: Queue = Queue()
        self.browser_adapter = None

    def set_paused(self, paused: bool) -> None:
        self._paused = paused
        self.status_changed.emit("Paused" if paused else "Ready for on-demand scan")
        if not paused:
            self._scan_requested.set()

    def request_scan(self) -> None:
        self._scan_requested.set()
        self.status_changed.emit("Immediate scan requested")

    @property
    def browser_connected(self) -> bool:
        return self.browser_adapter is not None and self.browser_adapter.connected

    def connect_browser(self) -> None:
        self._browser_connect_requested.set()
        self._scan_requested.set()

    def disconnect_browser(self) -> None:
        self._browser_disconnect_requested.set()
        self._scan_requested.set()

    def request_browser_action(self, step: dict, screen_model: dict) -> None:
        self._browser_actions.put((step, screen_model))
        self._scan_requested.set()

    def cancel_pending_browser_actions(self) -> int:
        cancelled = 0
        while True:
            try:
                self._browser_actions.get_nowait()
                cancelled += 1
            except Empty:
                break
        return cancelled

    def stop(self) -> None:
        self._running = False
        self._scan_requested.set()

    def run(self) -> None:
        logger.info("Perception worker started")
        self.status_changed.emit("Ready for on-demand scan")
        initial_scan = True
        while self._running:
            if self._browser_disconnect_requested.is_set():
                self._browser_disconnect_requested.clear()
                if self.browser_adapter is not None:
                    self.browser_adapter.disconnect()
                    self.browser_adapter = None
                    self.engine.browser_adapter = None
                self.browser_status_changed.emit("Disconnected from Chrome; Chrome remains open")
            if self._browser_connect_requested.is_set():
                self._browser_connect_requested.clear()
                try:
                    from wave_app.browser_adapter import ChromeCdpAdapter
                    adapter = ChromeCdpAdapter()
                    tabs = adapter.connect()
                    self.browser_adapter = adapter
                    self.engine.browser_adapter = adapter
                    self.browser_status_changed.emit(f"Connected to existing Chrome ({len(tabs)} tab(s))")
                except Exception as exc:
                    self.browser_status_changed.emit(f"Chrome connection failed: {exc}")
                    logger.exception("Could not attach browser adapter")
            while True:
                try:
                    step, model = self._browser_actions.get_nowait()
                except Empty:
                    break
                if self.browser_adapter is None:
                    self.browser_action_ready.emit({"success": False, "error": "The Chrome browser adapter is not connected."})
                    continue
                try:
                    from wave_app.action_executor import get_foreground_window_title
                    foreground = get_foreground_window_title()
                    expected = str((model.get("capture") or {}).get("active_window") or "")
                    if foreground.casefold() != expected.casefold():
                        raise RuntimeError("The foreground application changed after approval. No browser action was sent.")
                    result = self.browser_adapter.execute_approved_step(step, model, approved=True, foreground_title=foreground)
                    self.browser_action_ready.emit({"success": True, "result": result})
                except Exception as exc:
                    logger.exception("Approved browser action failed")
                    self.browser_action_ready.emit({"success": False, "error": str(exc)})
            requested = self._scan_requested.is_set()
            if not initial_scan and not requested:
                # Event-driven perception: after the startup capture, do not
                # repeatedly OCR/UIA-scan an unchanged desktop. F9, task
                # transitions and explicit refresh requests wake this worker.
                self._scan_requested.wait()
                if not self._running:
                    break
                requested = self._scan_requested.is_set()
            if self._paused and not requested and not initial_scan:
                continue
            if requested:
                self._scan_requested.clear()
            initial_scan = False
            try:
                snapshot, frame = self.engine.scan_once()
                self.snapshot_ready.emit(snapshot, frame)
            except Exception as exc:
                logger.exception("Screen scan failed")
                self.scan_failed.emit(str(exc))
        if self.browser_adapter is not None:
            try:
                self.browser_adapter.disconnect()
            except Exception:
                logger.exception("Could not disconnect browser adapter during shutdown")
            self.browser_adapter = None
            self.engine.browser_adapter = None
        self.engine.close()
        logger.info("Perception worker stopped")