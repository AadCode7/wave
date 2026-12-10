"""Optional global hotkeys powered by pynput."""
from __future__ import annotations

import logging
import platform

from PySide6.QtCore import QObject, Signal

logger = logging.getLogger(__name__)


class HotkeyBridge(QObject):
    pause_toggle = Signal()
    scan_now = Signal()
    ask = Signal()
    plan_task = Signal()
    save_diagnostics = Signal()
    quit_requested = Signal()
    approve_action = Signal()
    manual_action = Signal()
    cancel_approval = Signal()
    stop_workflow = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.listener = None

    def _request_scan(self) -> None:
        logger.info("Global hotkey F9 received; requesting an immediate screen scan")
        self.scan_now.emit()

    def start(self) -> None:
        if platform.system() != "Windows":
            logger.warning("Global hotkeys are only enabled on Windows in this release")
            return
        try:
            from pynput import keyboard
            hotkeys = {
                "<f8>": self.pause_toggle.emit,
                "<f9>": self._request_scan,
                "<f10>": self.save_diagnostics.emit,
                "<ctrl>+<shift>+<space>": self.ask.emit,
                "<ctrl>+i": self.plan_task.emit,
                "<f6>": self.approve_action.emit,
                "<f7>": self.manual_action.emit,
                "<esc>": self.cancel_approval.emit,
                "<ctrl>+<shift>+x": self.stop_workflow.emit,
                "<ctrl>+<shift>+q": self.quit_requested.emit,
            }
            self.listener = keyboard.GlobalHotKeys(hotkeys)
            self.listener.start()
            logger.info("Global hotkeys registered (F6 approve, F7 manual, Esc cancel approval, Ctrl+Shift+X stop workflow, F8/F9/F10/Ctrl+I/Ctrl+Shift+Q)")
        except Exception as exc:
            logger.warning("Global hotkeys unavailable: %s", exc)

    def stop(self) -> None:
        if self.listener is not None:
            self.listener.stop()
            logger.info("Global hotkey listener stopped")
