"""Transparent desktop overlay and lightweight screen-question dialog."""
from __future__ import annotations

import ctypes
import logging
import platform
import math

from PySide6.QtCore import Qt, QTimer, QPointF, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPainterPath
from PySide6.QtWidgets import QWidget, QApplication, QInputDialog, QMessageBox, QSystemTrayIcon, QMenu

from wave_app.config import AppConfig
from wave_app.groq_client import GroqInterpreter
from wave_app.hotkeys import HotkeyBridge
from wave_app.screen_graph import ScreenSnapshot

logger = logging.getLogger(__name__)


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
        self.element_points: list[tuple[int, int, str]] = []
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
        self.hotkeys.quit_requested.connect(QApplication.quit)
        self._answer_ready.connect(self._show_answer)

    def show_overlay(self) -> None:
        self.show()
        self.raise_()
        logger.info("Transparent wave overlay shown")

    def _advance_animation(self) -> None:
        if not self.paused:
            self.scan_phase = (self.scan_phase + 0.0045) % 1.0
            self.update()

    def _on_snapshot(self, snapshot: ScreenSnapshot, frame) -> None:
        self.snapshot = snapshot
        self.element_points = [
            (x + width // 2, y + height // 2, element.text[:34])
            for element in snapshot.elements
            for x, y, width, height in [element.bounds]
        ]
        logger.info("Overlay updated with %d detected screen elements", len(self.element_points))
        self.update()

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
            import cv2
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
        x = self.scan_phase * width
        path = QPainterPath()
        for step in range(121):
            y = step / 120 * height
            wave_x = x + math.sin(y / max(1, height) * math.tau * 1.5 + self.scan_phase * 8) * 34
            wave_x += math.sin(y / max(1, height) * math.tau * 4 - self.scan_phase * 5) * 8
            if step == 0:
                path.moveTo(wave_x, y)
            else:
                path.lineTo(wave_x, y)
        painter.setPen(QPen(QColor(30, 210, 235, 32), 13))
        painter.drawPath(path)
        painter.setPen(QPen(QColor(105, 235, 255, 115), 1.2))
        painter.drawPath(path)
        for px, py, label in self.element_points:
            distance = abs(px - x)
            if distance < 210:
                alpha = int(105 * (1 - distance / 210))
                painter.setPen(QPen(QColor(95, 225, 255, alpha), 0.8))
                painter.drawLine(QPointF(x, py), QPointF(px, py))
                painter.setBrush(QColor(100, 230, 255, min(150, alpha + 20)))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(QPointF(px, py), 2.2, 2.2)
        painter.setPen(QColor(160, 225, 235, 155))
        painter.setFont(QFont("Segoe UI", 9))
        painter.drawText(18, 28, f"WAVE  |  {self.status.upper()}  |  ELEMENTS {len(self.element_points)}")
        painter.end()

    def closeEvent(self, event) -> None:
        self.hotkeys.stop()
        self.tray.hide()
        event.accept()
