"""Transparent desktop overlay with a roaming whirlpool scan visualization."""
from __future__ import annotations

import ctypes
import json
import logging
import math
import platform
from pathlib import Path

import cv2
from PySide6.QtCore import Qt, QTimer, QPointF, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPainterPath
from PySide6.QtWidgets import QWidget, QApplication, QInputDialog, QMessageBox, QSystemTrayIcon, QMenu

from wave_app.config import AppConfig
from wave_app.groq_client import GroqInterpreter
from wave_app.hotkeys import HotkeyBridge
from wave_app.screen_graph import ScreenSnapshot
from wave_app.screen_model import build_screen_model
from wave_app.task_planner import build_task_plan

logger = logging.getLogger(__name__)


def _element_priority(element) -> tuple[int, int, int]:
    """Higher-value interactive and labelled elements are visited first."""
    clickable_rank = 0 if element.clickable else 1
    source_rank = 0 if element.source == "uia" else 1
    text_rank = 0 if element.text.strip() else 1
    return clickable_rank, source_rank, text_rank


class WaveOverlay(QWidget):
    _answer_ready = Signal(str)

    def __init__(self, config: AppConfig, worker, diagnostics: list) -> None:
        super().__init__()
        self.config = config
        self.worker = worker
        self.diagnostics = diagnostics
        self.interpreter = GroqInterpreter(config)
        self.snapshot: ScreenSnapshot | None = None
        self.scan_phase = 0.0
        self.paused = False
        self.status = "Starting"
        self.element_points: list[tuple[int, int, str, bool]] = []
        self._last_frame = None
        self.hotkeys = HotkeyBridge()
        self._setup_window()
        self._setup_tray()
        self._setup_timers()
        self._connect_signals()
        self.hotkeys.start()

    def _setup_window(self) -> None:
        self.setWindowTitle("Wave Screen Crawler")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        screen = QApplication.primaryScreen()
        if screen is None:
            raise RuntimeError("No desktop screen was detected. Wave requires an interactive desktop.")
        virtual = screen.virtualGeometry()
        self.setGeometry(virtual)
        self.setWindowOpacity(0.94)
        self._exclude_from_capture()
        logger.info("Overlay configured: geometry=%s, mouse-transparent=True", virtual)

    def _exclude_from_capture(self) -> None:
        if platform.system() != "Windows":
            return
        try:
            result = ctypes.windll.user32.SetWindowDisplayAffinity(int(self.winId()), 0x00000011)
            if result:
                logger.info("Overlay excluded from screen capture (WDA_EXCLUDEFROMCAPTURE)")
            else:
                logger.warning("Windows could not exclude overlay from screen capture")
        except Exception:
            logger.exception("Could not configure capture exclusion; wave may appear in screenshots")

    def _setup_tray(self) -> None:
        self.tray = QSystemTrayIcon(self)
        self.tray.setToolTip("Wave Screen Crawler")
        menu = QMenu()
        menu.addAction("Scan now", self.worker.request_scan)
        menu.addAction("Save capture diagnostics (F10)", self.save_capture_diagnostics)
        menu.addAction("Plan a task (read-only)", self.plan_task)
        menu.addAction("Ask about screen", self.ask_about_screen)
        menu.addAction("Pause / Resume", self.toggle_pause)
        menu.addSeparator()
        menu.addAction("Quit", QApplication.quit)
        self.tray.setContextMenu(menu)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()
            logger.info("System tray icon active")
        else:
            logger.warning("System tray unavailable; use global quit hotkey")

    def _setup_timers(self) -> None:
        self.animation_timer = QTimer(self)
        self.animation_timer.timeout.connect(self._advance_animation)
        self.animation_timer.start(max(16, round(1000 / self.config.overlay_fps)))
        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self.update)
        self.status_timer.start(1000)

    def _connect_signals(self) -> None:
        self.worker.snapshot_ready.connect(self._on_snapshot)
        self.worker.status_changed.connect(self._on_status)
        self.worker.scan_failed.connect(self._on_scan_failed)
        self.hotkeys.pause_toggle.connect(self.toggle_pause)
        self.hotkeys.scan_now.connect(self.worker.request_scan)
        self.hotkeys.ask.connect(self.ask_about_screen)
        self.hotkeys.plan_task.connect(self.plan_task)
        self.hotkeys.save_diagnostics.connect(self.save_capture_diagnostics)
        self.hotkeys.quit_requested.connect(QApplication.quit)
        self._answer_ready.connect(self._show_answer)

    def show_overlay(self) -> None:
        self.show()
        self.raise_()
        logger.info("Transparent whirlpool overlay shown")

    def _advance_animation(self) -> None:
        if not self.paused:
            self.scan_phase = (self.scan_phase + 0.0028) % 1.0
            self.update()

    def _on_snapshot(self, snapshot: ScreenSnapshot, frame) -> None:
        self.snapshot = snapshot
        self._last_frame = frame.copy()
        ordered = sorted(snapshot.elements, key=_element_priority)
        self.element_points = [
            (x + width // 2, y + height // 2, element.text[:34], element.clickable)
            for element in ordered
            for x, y, width, height in [element.bounds]
            if width > 0 and height > 0
        ]
        logger.info(
            "Overlay updated: %d elements | %d interactive | active=%s",
            len(self.element_points),
            sum(1 for item in self.element_points if item[3]),
            snapshot.active_window,
        )
        self.update()

    def save_capture_diagnostics(self) -> None:
        """Save the latest captured frame and matching semantic graph on explicit request."""
        if self.snapshot is None:
            QMessageBox.information(None, "Wave diagnostics", "No completed screen scan is available yet.")
            return
        try:
            folder = Path("diagnostics")
            folder.mkdir(parents=True, exist_ok=True)
            frame_path = folder / "latest_capture.png"
            graph_path = folder / "latest_screen_graph.json"
            model_path = folder / "latest_screen_model.json"
            # The frame is supplied with the most recent snapshot through _last_frame.
            if not hasattr(self, "_last_frame") or self._last_frame is None:
                raise RuntimeError("The latest captured image is not available.")
            if not cv2.imwrite(str(frame_path), self._last_frame):
                raise OSError("OpenCV could not write the diagnostic screenshot.")
            graph_path.write_text(
                json.dumps(self.snapshot.to_dict(), indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            model = build_screen_model(self.snapshot)
            model_path.write_text(
                json.dumps(model, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            logger.info("Capture diagnostics saved: %s, %s and %s", frame_path, graph_path, model_path)
            QMessageBox.information(
                None, "Wave diagnostics saved",
                "Saved the latest screen image, raw Screen Graph and normalized Screen Model to the diagnostics folder. "
                "These files may contain private on-screen information; review them before sharing.",
            )
        except Exception as exc:
            logger.exception("Could not save capture diagnostics")
            QMessageBox.warning(None, "Wave diagnostics", f"Could not save diagnostics: {exc}")


    def plan_task(self) -> None:
        """Show a locally generated task proposal; this method never interacts with the desktop."""
        instruction, accepted = QInputDialog.getText(
            None, "Plan a task", "What would you like Wave to plan on the current screen?"
        )
        if not accepted or not instruction.strip():
            return
        if self.snapshot is None:
            QMessageBox.information(None, "Wave", "The first screen scan has not completed yet.")
            return
        try:
            model = build_screen_model(self.snapshot)
            plan = build_task_plan(instruction, model)
            folder = Path("diagnostics")
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / "latest_task_plan.json"
            path.write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")
            lines = [
                f"Status: {plan['status']}",
                f"Window: {plan['context']['active_window']}",
                f"Goal: {plan['goal']}",
            ]
            if plan["steps"]:
                for step in plan["steps"]:
                    dependency = (
                        f" (depends on step {step['depends_on'][0]})"
                        if step["depends_on"] else ""
                    )
                    lines.append(
                        f"Step {step['step']}: {step['action_verb']} "
                        f"{step['target_label']} [{step['operation']}]"
                        f"{dependency} at {step['target_bounds']}"
                    )
            lines.append(
                f"Planned actions: {plan['planned_action_count']} / "
                f"{plan['requested_action_count']} (current screen only)"
            )
            if plan["blockers"]:
                lines.append("Blockers / caveats:")
                lines.extend(f"• {item}" for item in plan["blockers"])
            lines.extend([
                "",
                "Approval required: yes",
                "Execution performed: no",
                f"Full plan saved to: {path}",
            ])
            logger.info(
                "Task plan generated: status=%s candidates=%d steps=%d",
                plan["status"], len(plan["target_candidates"]), len(plan["steps"]),
            )
            QMessageBox.information(None, "Wave task plan (read-only)", "\n".join(lines))
        except Exception as exc:
            logger.exception("Could not generate task plan")
            QMessageBox.warning(None, "Wave task planner", f"Could not generate plan: {exc}")

    def _on_status(self, status: str) -> None:
        self.status = status
        self.update()

    def _on_scan_failed(self, message: str) -> None:
        self.status = "Scan error"
        logger.error("Perception status: %s", message)

    def toggle_pause(self) -> None:
        self.paused = not self.paused
        self.worker.set_paused(self.paused)
        self.status = "Paused" if self.paused else "Monitoring"
        logger.info("Monitoring %s", self.status.lower())
        self.update()

    def ask_about_screen(self) -> None:
        question, accepted = QInputDialog.getText(None, "Ask Wave", "What would you like to know about the current screen?")
        if not accepted or not question.strip():
            return
        if self.snapshot is None:
            QMessageBox.information(None, "Wave", "The first screen scan has not completed yet.")
            return
        if not self.config.groq_ready:
            QMessageBox.information(None, "Groq not configured", "Local OCR and screen detection are running. Configure WAVE_ENABLE_GROQ=true, GROQ_API_KEY and GROQ_MODEL in .env, then restart.")
            logger.warning("Screen question skipped: Groq is not configured")
            return
        self.status = "AI thinking"
        self.update()
        self.worker.request_scan()
        QTimer.singleShot(100, lambda: self._answer_question(question))

    def _answer_question(self, question: str) -> None:
        from threading import Thread
        snapshot = self.snapshot
        if snapshot is None:
            return
        try:
            import mss
            import numpy as np
            with mss.mss() as grabber:
                shot = np.asarray(grabber.grab(grabber.monitors[0]))
            frame = cv2.cvtColor(shot, cv2.COLOR_BGRA2BGR)
        except Exception as exc:
            logger.exception("Could not capture a frame for Groq")
            QMessageBox.warning(None, "Wave", f"Could not capture screen: {exc}")
            return

        def work() -> None:
            self._answer_ready.emit(self.interpreter.interpret(question, snapshot, frame))

        Thread(target=work, daemon=True, name="GroqQuestion").start()

    def _show_answer(self, answer: str) -> None:
        self.status = "Monitoring"
        logger.info("AI answer received")
        QMessageBox.information(None, "Wave screen analysis", answer)
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width, height = self.width(), self.height()
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)

        # The focal point visits important controls first, then labelled text and
        # remaining controls. With no elements, it follows a slow expanding spiral.
        if self.element_points:
            index = min(len(self.element_points) - 1, int(self.scan_phase * len(self.element_points)))
            fx, fy, _, _ = self.element_points[index]
            next_index = (index + 1) % len(self.element_points)
            nx, ny, _, _ = self.element_points[next_index]
            blend = (self.scan_phase * len(self.element_points)) % 1.0
            fx = fx + (nx - fx) * blend
            fy = fy + (ny - fy) * blend
        else:
            angle = self.scan_phase * math.tau * 3
            radius = min(width, height) * (0.08 + 0.38 * self.scan_phase)
            fx = width / 2 + math.cos(angle) * radius
            fy = height / 2 + math.sin(angle) * radius

        # Fine spiral filaments around a moving focal point create the whirlpool.
        for arm in range(3):
            spiral = QPainterPath()
            for step in range(150):
                t = step / 149
                theta = t * math.tau * 2.6 + self.scan_phase * math.tau * 2 + arm * math.tau / 3
                radius = 5 + t * 112
                px = fx + math.cos(theta) * radius
                py = fy + math.sin(theta) * radius * 0.72
                if step == 0:
                    spiral.moveTo(px, py)
                else:
                    spiral.lineTo(px, py)
            painter.setPen(QPen(QColor(45, 220, 245, 22), 5))
            painter.drawPath(spiral)
            painter.setPen(QPen(QColor(105, 235, 255, 105), 0.75))
            painter.drawPath(spiral)

        # Thin rays connect the whirlpool centre to nearby recognized objects.
        for px, py, label, clickable in self.element_points:
            distance = math.hypot(px - fx, py - fy)
            if distance < 520:
                alpha = int(95 * (1 - distance / 520))
                painter.setPen(QPen(QColor(90, 225, 255, alpha), 0.65 if not clickable else 1.15))
                painter.drawLine(QPointF(fx, fy), QPointF(px, py))
                painter.setBrush(QColor(105, 235, 255, min(170, alpha + 25)))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(QPointF(px, py), 2.5 if clickable else 1.6, 2.5 if clickable else 1.6)

        painter.setBrush(QColor(130, 245, 255, 175))
        painter.setPen(QPen(QColor(130, 245, 255, 190), 1))
        painter.drawEllipse(QPointF(fx, fy), 4.0, 4.0)
        painter.setPen(QColor(160, 225, 235, 190))
        painter.setFont(QFont("Segoe UI", 9))
        painter.drawText(18, 28, f"WAVE  |  {self.status.upper()}  |  ELEMENTS {len(self.element_points)}")
        painter.end()

    def closeEvent(self, event) -> None:
        self.hotkeys.stop()
        self.tray.hide()
        event.accept()
