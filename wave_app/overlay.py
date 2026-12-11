"""Transparent desktop overlay with a roaming whirlpool scan visualization."""
from __future__ import annotations

import ctypes
import json
import logging
import math
import platform
import time
from threading import Thread
from datetime import datetime, timezone
from pathlib import Path

import cv2
from PySide6.QtCore import Qt, QTimer, QPointF, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPainterPath
from PySide6.QtWidgets import QWidget, QApplication, QInputDialog, QMessageBox, QSystemTrayIcon, QMenu

from wave_app.config import AppConfig
from wave_app.diagnostics import redact_typed_values
from wave_app.gemini_client import GeminiInterpreter
from wave_app.agent_graph import run_agent_graph
from wave_app.hotkeys import HotkeyBridge
from wave_app.screen_graph import ScreenSnapshot
from wave_app.screen_model import build_screen_model
from wave_app.workflow_manager import ScreenTransitionManager
from wave_app.action_executor import ActionExecutionError, execute_approved_step
from wave_app.approval_policy import should_auto_approve_pharmarag_step

logger = logging.getLogger(__name__)


def _capture_is_newer_than(snapshot: ScreenSnapshot, threshold: datetime) -> bool:
    """Reject captures that began before the instruction dialog was closed."""
    try:
        captured_at = datetime.fromisoformat(snapshot.captured_at.replace("Z", "+00:00"))
        if captured_at.tzinfo is None:
            captured_at = captured_at.replace(tzinfo=timezone.utc)
        return captured_at.astimezone(timezone.utc) > threshold.astimezone(timezone.utc)
    except (AttributeError, TypeError, ValueError):
        return False


def _capture_is_newer_than_value(snapshot: ScreenSnapshot, threshold_value: str | datetime | None) -> bool:
    """Compare a capture timestamp with an ISO timestamp held in workflow state."""
    try:
        if isinstance(threshold_value, datetime):
            threshold = threshold_value
        else:
            if not threshold_value:
                return False
            threshold = datetime.fromisoformat(str(threshold_value).replace("Z", "+00:00"))
        if threshold.tzinfo is None:
            threshold = threshold.replace(tzinfo=timezone.utc)
        return _capture_is_newer_than(snapshot, threshold)
    except (TypeError, ValueError):
        return False


def _workflow_completion_summary(state: dict) -> tuple[int, int, str]:
    """Report click, typing and other input separately from manual confirmations."""
    completed = state.get("completed_steps") or []
    executed = [
        item for item in completed
        if item.get("execution_by_wave") is True
        and (item.get("execution_result") or {}).get("executed") is True
    ]
    manual = [item for item in completed if item.get("execution_by_wave") is False]
    click_count = sum(
        int((item.get("execution_result") or {}).get("mouse_click_count") or 0)
        for item in executed
    )
    typed_count = sum(
        1 for item in executed
        if (item.get("execution_result") or {}).get("input_text_sent") is True
    )
    other_input_count = sum(
        1 for item in executed
        if (item.get("execution_result") or {}).get("operation") in {"press_key", "scroll"}
    )

    details = []
    if click_count:
        details.append(f"WAVE sent {click_count} approved mouse click(s).")
    if typed_count:
        details.append(
            f"WAVE typed text into {typed_count} verified input field(s). "
            "Typed values are omitted from diagnostic files."
        )
    if other_input_count:
        details.append(f"WAVE executed {other_input_count} approved keyboard or scroll action(s).")
    summary = " ".join(details) if details else "WAVE did not send any mouse clicks or other input."
    if manual:
        summary += f"\nYou confirmed {len(manual)} step(s) as completed manually."
    return click_count, len(manual), summary


def _element_priority(element) -> tuple[int, int, int]:
    """Higher-value interactive and labelled elements are visited first."""
    clickable_rank = 0 if element.clickable else 1
    source_rank = 0 if element.source == "uia" else 1
    text_rank = 0 if element.text.strip() else 1
    return clickable_rank, source_rank, text_rank


class WaveOverlay(QWidget):
    _answer_ready = Signal(str)
    _task_plan_ready = Signal(object)

    def __init__(self, config: AppConfig, worker, diagnostics: list) -> None:
        super().__init__()
        self.config = config
        self.worker = worker
        self.diagnostics = diagnostics
        self.interpreter = GeminiInterpreter(config)
        self.snapshot: ScreenSnapshot | None = None
        self.scan_phase = 0.0
        self.paused = False
        self.status = "Starting"
        self.element_points: list[tuple[int, int, str, bool]] = []
        self._last_frame = None
        self.workflow_manager = ScreenTransitionManager()
        self._pending_instruction: str | None = None
        self._pending_instruction_after: datetime | None = None
        self._pending_approved_step: dict | None = None
        self._pending_approved_after: datetime | None = None
        self._approval_dialog = None
        self._approval_buttons: dict[object, str] = {}
        self._planning_request_id = 0
        self._task_planning_active = False
        self._gemini_retry_not_before = 0.0
        self._semantic_replan_attempted_action_index: int | None = None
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
        menu.addAction("Connect existing Chrome (CDP)", self.worker.connect_browser)
        menu.addAction("Disconnect Chrome (leave Chrome open)", self.worker.disconnect_browser)
        menu.addAction("Save capture diagnostics (F10)", self.save_capture_diagnostics)
        menu.addAction("Plan a task / execute approved steps", self.plan_task)
        menu.addAction("Stop current workflow (Ctrl+Shift+X)", self.stop_workflow)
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
        self.worker.browser_status_changed.connect(self._on_browser_status)
        self.worker.browser_action_ready.connect(self._on_browser_action_ready)
        self.hotkeys.pause_toggle.connect(self.toggle_pause)
        self.hotkeys.scan_now.connect(self.worker.request_scan)
        self.hotkeys.ask.connect(self.ask_about_screen)
        self.hotkeys.plan_task.connect(self.plan_task)
        self.hotkeys.save_diagnostics.connect(self.save_capture_diagnostics)
        self.hotkeys.quit_requested.connect(QApplication.quit)
        self.hotkeys.approve_action.connect(lambda: self._resolve_approval("approve"))
        self.hotkeys.manual_action.connect(lambda: self._resolve_approval("manual"))
        self.hotkeys.stop_workflow.connect(self.stop_workflow)
        self._answer_ready.connect(self._show_answer)
        self._task_plan_ready.connect(self._on_task_plan_ready)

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

        # Approval handoff always requests a new capture. The non-focus-stealing
        # prompt should leave Chrome foreground, but local validation remains mandatory.
        if self._pending_approved_step is not None:
            threshold = self._pending_approved_after
            if threshold is None or not _capture_is_newer_than(snapshot, threshold):
                logger.info(
                    "Ignoring capture for approved action: capture=%s threshold=%s",
                    snapshot.captured_at, threshold,
                )
                self.worker.request_scan()
                return
            step = self._pending_approved_step
            self._pending_approved_step = None
            self._pending_approved_after = None
            try:
                model = build_screen_model(snapshot)
                target = next((
                    item for item in model.get("elements", [])
                    if str(item.get("id")) == str(step.get("target_element_id") or "")
                ), None)
                has_dom_evidence = bool(target) and any(
                    evidence.get("source") == "dom"
                    for evidence in target.get("evidence", [])
                )
                if has_dom_evidence and self.worker.browser_connected:
                    self.worker.request_browser_action(step, model)
                    self.status = "Executing approved action through Chrome"
                    self.update()
                    return
                result = execute_approved_step(step, model, approved=True)
                self.workflow_manager.record_step_executed(result)
                self._persist_workflow_state()
                self.status = "Action executed; waiting for fresh screen"
                self.worker.request_scan()
                logger.info(
                    "Approved action executed: step=%d operation=%s target=%s position=%s",
                    step["step"], result.get("operation"),
                    result.get("target_label", "foreground application"),
                    result.get("click_position", result.get("scroll_position")),
                )
            except Exception as exc:
                logger.exception("Approved action was not executed")
                foreground_changed = "foreground application changed after capture" in str(exc).casefold()
                try:
                    self.workflow_manager.request_replan_scan(str(exc))
                    self._persist_workflow_state()
                    self.status = (
                        "Foreground changed; refreshing screen and revalidating"
                        if foreground_changed else "Revalidating target; no action recorded"
                    )
                    self.worker.request_scan()
                except Exception:
                    logger.exception("Could not request a fresh revalidation scan")
                if foreground_changed:
                    # A user or Windows may switch applications between the
                    # post-dialog capture and input dispatch. Treat this as a
                    # transient context change: silently capture again and
                    # rebuild the pending step from the new foreground screen.
                    logger.info("Foreground changed during approval handoff; refreshing without interrupting the user")
                else:
                    QMessageBox.warning(
                        None, "WAVE did not execute the action",
                        f"{exc}\n\nWAVE could not record this action as completed. "
                        "Inspect the application before retrying because a partial input may have reached it.",
                    )
            self.update()
            return

        # Start planning only from a capture that began after the modal
        # instruction dialog closed. Captures taken while typing into that
        # dialog must never become the workflow's foreground-screen context.
        if self._pending_instruction is not None:
            threshold = self._pending_instruction_after
            if threshold is None or not _capture_is_newer_than(snapshot, threshold):
                logger.info(
                    "Ignoring capture for workflow start: capture=%s threshold=%s",
                    snapshot.captured_at, threshold,
                )
                self.worker.request_scan()
                return
            instruction = self._pending_instruction
            self._pending_instruction = None
            self._pending_instruction_after = None
            self._gemini_retry_not_before = 0.0
            self._semantic_replan_attempted_action_index = None
            model = build_screen_model(snapshot)
            frame_copy = frame.copy()
            self._planning_request_id += 1
            request_id = self._planning_request_id
            self._task_planning_active = True
            self.status = "Understanding goal and decomposing task"
            self.update()

            def plan_in_background() -> None:
                try:
                    result = run_agent_graph(self.config, instruction, model, frame_copy, mode="initial")
                except Exception as exc:
                    logger.exception("Task decomposition worker failed")
                    result = {
                        "source": "local_fallback",
                        "goal_summary": instruction,
                        "actions": [],
                        "warning": str(exc),
                    }
                self._task_plan_ready.emit({
                    "request_id": request_id,
                    "instruction": instruction,
                    "screen_model": model,
                    "result": result,
                })

            Thread(
                target=plan_in_background,
                name="WaveTaskPlanner",
                daemon=True,
            ).start()
            logger.info(
                "Task decomposition started: request=%d active=%s captured_at=%s",
                request_id, snapshot.active_window, snapshot.captured_at,
            )
            return

        # The supervisor is called only at workflow decision points, never on every
        # background scan. It chooses one next action from the latest screen.
        if self._task_planning_active:
            return

        if self.workflow_manager.should_replan_after_fresh_capture and self.config.gemini_ready:
            if not _capture_is_newer_than_value(
                snapshot, self.workflow_manager.expected_capture_at
            ):
                logger.info(
                    "Ignoring pre-confirmation capture for supervisor replan: capture=%s threshold=%s",
                    snapshot.captured_at, self.workflow_manager.expected_capture_at,
                )
                self.worker.request_scan()
                return
            if time.monotonic() < self._gemini_retry_not_before:
                self.status = "Waiting for Gemini's rate-limit window before replanning"
                self.update()
                return
            self._start_goal_replan(snapshot, frame, mode="replan")
            return

        # Continue the same user instruction only after a newer scan arrives.
        if self.workflow_manager.awaiting_fresh_scan:
            try:
                state = self.workflow_manager.on_fresh_screen(build_screen_model(snapshot))
                self._persist_workflow_state()
                if state["status"] == "awaiting_user_action":
                    QTimer.singleShot(0, self._show_workflow_step)
                elif state["status"] == "awaiting_fresh_scan":
                    self.status = "Target not detected yet; automatically rescanning"
                    self.worker.request_scan()
                elif state["status"] == "blocked":
                    blockers = state.get("blockers") or []
                    missing_target = any(
                        "was not found as visible text or a control" in item
                        for item in blockers
                    )
                    action_index = state.get("current_action_index", 0)
                    if (
                        self.config.gemini_ready
                        and missing_target
                        and self._semantic_replan_attempted_action_index != action_index
                    ):
                        self._semantic_replan_attempted_action_index = action_index
                        self._start_goal_replan(snapshot, frame, mode="replan_current")
                    else:
                        QTimer.singleShot(0, self._show_workflow_blocker)
                elif state["status"] == "completed":
                    QTimer.singleShot(0, self._show_workflow_completed)
                logger.info(
                    "Workflow updated after fresh scan: status=%s action=%d/%d changed=%s",
                    state["status"], state["current_action_index"] + 1,
                    state["action_count"], state["screen_change_detected"],
                )
            except Exception:
                logger.exception("Could not continue workflow from fresh screen")

    def _start_goal_replan(self, snapshot: ScreenSnapshot, frame, *, mode: str) -> None:
        """Ask the supervisor for one next action using this exact fresh capture."""
        state = self.workflow_manager.to_dict()
        model = build_screen_model(snapshot)
        frame_copy = frame.copy()
        self._planning_request_id += 1
        request_id = self._planning_request_id
        self._task_planning_active = True
        self.status = (
            "Finding a new action for the current screen"
            if mode == "replan_current"
            else "Reassessing the goal from the new screen"
        )
        self.update()

        previous_action = state.get("current_action")
        previous_context = [previous_action] if previous_action else []

        def replan_in_background() -> None:
            try:
                result = run_agent_graph(
                    self.config,
                    state["instruction"],
                    model,
                    frame_copy,
                    completed_steps=state["completed_steps"],
                    remaining_actions=previous_context,
                    fallback_actions=[],
                    is_replan=True,
                    mode=mode,
                )
            except Exception as exc:
                logger.exception("Screen-aware task replanning failed")
                result = {
                    "source": "unavailable",
                    "goal_summary": state.get("goal_summary") or state["instruction"],
                    "actions": [],
                    "warning": str(exc),
                    "goal_complete": False,
                    "deferred": True,
                    "retry_after_seconds": 10,
                }
            self._task_plan_ready.emit({
                "mode": mode,
                "request_id": request_id,
                "instruction": state["instruction"],
                "screen_model": model,
                "result": result,
            })

        Thread(
            target=replan_in_background,
            name="WaveScreenSupervisor",
            daemon=True,
        ).start()
        logger.info(
            "Screen supervisor request started: mode=%s completed=%d window=%s capture=%s",
            mode, len(state["completed_steps"]), snapshot.active_window, snapshot.captured_at,
        )

    def _on_task_plan_ready(self, payload: dict) -> None:
        """Accept a background semantic plan and begin fresh-screen-grounded execution."""
        if payload.get("request_id") != self._planning_request_id:
            logger.info("Ignoring stale task-plan response request=%s", payload.get("request_id"))
            return
        self._task_planning_active = False
        result = payload.get("result") or {}
        self.workflow_manager.set_agent_graph_trace(result.get("agent_graph") or {})
        logger.info(
            "LangGraph orchestration completed: trace=%s",
            json.dumps(result.get("agent_graph") or {}, ensure_ascii=False)[:1600],
        )
        mode = payload.get("mode", "initial")

        if result.get("deferred") is True:
            try:
                delay = max(1.0, min(604800.0, float(result.get("retry_after_seconds") or 10.0)))
            except (TypeError, ValueError):
                delay = 10.0
            self._gemini_retry_not_before = time.monotonic() + delay
            self.status = f"Gemini rate limited or unavailable; retry available in about {delay:.0f}s"
            logger.warning(
                "Supervisor request deferred: mode=%s delay_seconds=%.1f warning=%s",
                mode, delay, result.get("warning", ""),
            )
            self.update()
            if mode == "initial":
                QMessageBox.warning(
                    None, "WAVE task planning deferred",
                    f"{result.get('warning') or 'Gemini is temporarily unavailable.'}\n\n"
                    "No desktop action was proposed. Press Ctrl+I to retry after the cooldown.",
                )
            elif mode == "replan_current":
                QMessageBox.warning(
                    None, "WAVE needs another screen-aware proposal",
                    f"{result.get('warning') or 'Gemini is temporarily unavailable.'}\n\n"
                    "The current step was not executed. You can scan again and retry after the cooldown.",
                )
                QTimer.singleShot(0, self._show_workflow_blocker)
            return

        if mode == "replan":
            actions = result.get("actions") or []
            if result.get("goal_complete") is not True and not actions:
                delay = 12.0
                self._gemini_retry_not_before = time.monotonic() + delay
                self.status = "Supervisor did not produce a next action; retrying after a short pause"
                logger.warning(
                    "Supervisor returned no next action after a completed step: %s",
                    result.get("warning", ""),
                )
                self.update()
                return
            try:
                self.workflow_manager.replace_remaining_actions(
                    actions[:1],
                    goal_summary=result.get("goal_summary", payload["instruction"]),
                    plan_source=result.get("source", "local_fallback"),
                    plan_warning=result.get("warning", ""),
                )
                state = self.workflow_manager.on_fresh_screen(payload["screen_model"])
                self._persist_workflow_state()
                if state["status"] == "awaiting_user_action":
                    QTimer.singleShot(0, self._show_workflow_step)
                elif state["status"] == "awaiting_fresh_scan":
                    self.status = "Target not detected yet; automatically rescanning"
                    self.worker.request_scan()
                elif state["status"] == "blocked":
                    QTimer.singleShot(0, self._show_workflow_blocker)
                elif state["status"] == "completed":
                    QTimer.singleShot(0, self._show_workflow_completed)
                logger.info(
                    "Supervisor next action applied: source=%s action=%s complete=%s status=%s",
                    result.get("source"),
                    (actions[0].get("operation") if actions else "none"),
                    result.get("goal_complete"),
                    state["status"],
                )
            except Exception:
                logger.exception("Could not apply adaptive task replan")
                QMessageBox.warning(
                    None, "WAVE replanning",
                    "Could not update the next action. Check logs/wave.log.",
                )
            return

        if mode == "replan_current":
            actions = result.get("actions") or []
            try:
                state = self.workflow_manager.replace_current_action(
                    actions[:1],
                    payload["screen_model"],
                    goal_summary=result.get("goal_summary", payload["instruction"]),
                    plan_source=result.get("source", "local_fallback"),
                    plan_warning=result.get("warning", ""),
                    goal_complete=result.get("goal_complete") is True,
                )
                self._persist_workflow_state()
                if state["status"] == "awaiting_user_action":
                    QTimer.singleShot(0, self._show_workflow_step)
                elif state["status"] == "awaiting_fresh_scan":
                    self.status = "Checking the newly proposed target"
                    self.worker.request_scan()
                elif state["status"] == "blocked":
                    QTimer.singleShot(0, self._show_workflow_blocker)
                elif state["status"] == "completed":
                    QTimer.singleShot(0, self._show_workflow_completed)
                logger.info(
                    "Blocked action replanned from current screen: source=%s actions=%d status=%s",
                    result.get("source"), len(actions), state["status"],
                )
            except Exception:
                logger.exception("Could not replace blocked action")
                QMessageBox.warning(
                    None, "WAVE replanning",
                    "Could not replace the blocked action. Check logs/wave.log.",
                )
            return

        actions = result.get("actions") or []
        if not actions and result.get("reader_report"):
            self.status = "Screen reading complete" if result.get("goal_complete") else "Screen reading blocked"
            QMessageBox.information(
                None,
                "WAVE screen reading" if result.get("goal_complete") else "WAVE screen reading unavailable",
                str(result.get("reader_report") or result.get("warning") or "The Reader returned no report."),
            )
            return
        if not actions and result.get("goal_complete") is True:
            self.status = "Goal appears complete"
            QMessageBox.information(
                None, "WAVE task assessment",
                "WAVE's screen-aware planner believes the requested goal is already complete "
                "on the current screen. Review the application state to confirm.",
            )
            return
        if not actions:
            self.status = "Task planning blocked"
            QMessageBox.warning(
                None, "WAVE could not plan this task",
                str(result.get("warning") or "No valid actions were returned. Please rephrase the goal."),
            )
            return

        try:
            state = self.workflow_manager.start(
                payload["instruction"],
                payload["screen_model"],
                actions=actions,
                goal_summary=result.get("goal_summary", payload["instruction"]),
                plan_source=result.get("source", "local_fallback"),
                plan_warning=result.get("warning", ""),
            )
            self._persist_workflow_state()
            next_action = actions[0]
            summary = (
                f"Goal: {result.get('goal_summary') or payload['instruction']}\n\n"
                "Next action only:\n"
                f"{next_action.get('description') or next_action.get('verb') or next_action.get('operation')}"
            )
            if result.get("warning"):
                summary += f"\n\nPlanning note: {result['warning']}"
            summary += (
                "\n\nWAVE will capture the screen again after this action, reassess the original goal, "
                "and propose only the next action. Each action requires separate approval."
            )
            QMessageBox.information(None, "WAVE task plan", summary)
            if state["status"] == "awaiting_user_action":
                QTimer.singleShot(0, self._show_workflow_step)
            elif state["status"] == "awaiting_fresh_scan":
                self.status = "Target not found yet; rescanning"
                self.worker.request_scan()
            else:
                QTimer.singleShot(0, self._show_workflow_blocker)
            logger.info(
                "Task plan accepted: source=%s actions=%d status=%s",
                result.get("source"), len(actions), state["status"],
            )
        except Exception:
            logger.exception("Could not initialize decomposed workflow")
            QMessageBox.warning(
                None, "WAVE workflow",
                "Could not initialize the task plan. Check logs/wave.log.",
            )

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
        """Collect an instruction, then plan from a capture made after the dialog closes."""
        instruction, accepted = QInputDialog.getText(
            None, "Plan a workflow",
            "What task should Wave continue planning across screen changes?"
        )
        if not accepted or not instruction.strip():
            return

        # The perception thread may have captured the modal instruction dialog
        # while the user was typing. Never plan against self.snapshot here.
        self._pending_instruction = " ".join(instruction.split())
        self._pending_instruction_after = datetime.now(timezone.utc)
        self.status = "Waiting for a fresh application capture"
        logger.info(
            "Workflow instruction accepted; waiting for capture newer than %s",
            self._pending_instruction_after.isoformat(),
        )
        self.worker.request_scan()
        self.update()

    def _persist_workflow_state(self) -> None:
        folder = Path("diagnostics")
        folder.mkdir(parents=True, exist_ok=True)
        # The executor keeps exact text values in memory until approval and
        # execution. Diagnostic files are inspection artifacts, not a resume
        # store, so never write typed payloads to disk.
        state = redact_typed_values(self.workflow_manager.to_dict())
        (folder / "latest_workflow.json").write_text(
            json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        if self.workflow_manager.current_plan is not None:
            plan = redact_typed_values(self.workflow_manager.current_plan)
            (folder / "latest_task_plan.json").write_text(
                json.dumps(plan, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )

    def _show_workflow_step(self) -> None:
        state = self.workflow_manager.to_dict()
        plan = state.get("current_plan") or {}
        steps = plan.get("steps") or []
        if not steps:
            self._show_workflow_blocker()
            return
        step = steps[0]
        operation = step["operation"]
        if operation == "double_click":
            execution_note = "WAVE will send two left-clicks to this verified target."
            approval_label = "Approve double-click"
        elif operation == "type_text":
            value = str(step.get("text_value") or "")
            preview = value if len(value) <= 160 else value[:157] + "..."
            execution_note = (
                f"WAVE will focus '{step['target_label']}', replace its existing contents, and type: "
                f"{preview!r}\n"
                "Text entry clears the field with Ctrl+A/Backspace before typing. It is single-line and limited to 2,000 characters."
            )
            approval_label = "Approve typing"
        elif operation == "select_option":
            execution_note = (
                f"WAVE will set the verified native select '{step['target_label']}' "
                f"to the visible option '{step.get('option_label', '')}'."
            )
            approval_label = "Approve option selection"
        elif operation == "pharmarag_skill":
            skill = str(step.get("skill") or "")
            arguments = step.get("arguments") or {}
            if skill == "go_to":
                execution_note = (
                    f"WAVE will navigate to '{arguments.get('section', step['target_label'])}' "
                    "using the currently visible same-origin navigation control."
                )
                approval_label = "Approve navigation"
            elif skill == "set_strategies":
                execution_note = (
                    "WAVE will set the visible PharmaRAG strategies to "
                    f"retrieval={arguments.get('retrieval', '')!r}, "
                    f"reranking={arguments.get('reranking', '')!r}, then verify both selected values."
                )
                approval_label = "Approve strategy settings"
            elif skill == "ask":
                question = str(arguments.get("question") or "")
                preview = question if len(question) <= 160 else question[:157] + "..."
                execution_note = (
                    f"WAVE will fill the question field and submit this PharmaRAG query: {preview!r}. "
                    "This sends a request and requires explicit approval."
                )
                approval_label = "Approve PharmaRAG query"
            else:
                execution_note = "WAVE will execute a locally validated PharmaRAG browser skill."
                approval_label = "Approve browser skill"
        elif operation == "press_key":
            execution_note = f"WAVE will send the keyboard shortcut: {step.get('key', '')}"
            approval_label = "Approve key press"
        elif operation == "scroll":
            execution_note = (
                f"WAVE will scroll {step.get('direction', '')} "
                f"({step.get('amount', 3)} units) in the foreground application."
            )
            approval_label = "Approve scroll"
        elif operation == "focus_input":
            execution_note = f"WAVE will click the input '{step['target_label']}' to focus it."
            approval_label = "Approve focus"
        else:
            execution_note = f"WAVE will send one left-click to '{step['target_label']}'."
            approval_label = "Approve click"
        message = (
            f"Next workflow action: step {step['step']}\n\n"
            f"Goal: {state.get('goal_summary') or state['instruction']}\n"
            f"Action: {step.get('description') or step['action_verb']}\n"
            f"Operation: {operation}\n"
            f"Target: {step.get('target_label', 'Current foreground application')}\n"
            f"Bounds: {step.get('target_bounds', {})}\n"
            f"Expected outcome: {step.get('expected_outcome') or 'Review the resulting screen'}\n\n"
            f"{execution_note}\n\n"
            "WAVE will wait for a fresh screen before planning the next action. "
            "Actions outside the narrow PharmaRAG low-risk allowlist require explicit approval."
        )
        if step["operation"] == "click_text":
            message += (
                "\n\nIMPORTANT: This target was detected as visible text by OCR. "
                "WAVE cannot verify that it is a hyperlink or clickable element. "
                "Approve only if this exact text is where you intend to click."
            )
        # PharmaRAG's narrowly scoped policy can skip the prompt for safe
        # navigation, strategy selection and question-field entry. The action
        # still waits for a new capture and is re-grounded by the executor.
        if self.config.auto_approve_pharmarag_low_risk and self.snapshot is not None:
            current_model = build_screen_model(self.snapshot)
            if should_auto_approve_pharmarag_step(
                step, current_model, enabled=self.config.auto_approve_pharmarag_low_risk
            ):
                self._queue_approved_step(step, "PharmaRAG low-risk policy", authorization_source="policy")
                return

        dialog = QMessageBox(QMessageBox.Icon.Warning, "Approve one WAVE action", message)
        dialog.setWindowModality(Qt.WindowModality.NonModal)
        dialog.setWindowFlags(
            dialog.windowFlags()
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        dialog.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        execute_button = dialog.addButton(
            approval_label, QMessageBox.ButtonRole.AcceptRole
        )
        manual_button = dialog.addButton(
            "I'll perform it manually (Ctrl+Alt+F7)", QMessageBox.ButtonRole.ActionRole
        )
        cancel_button = dialog.addButton(
            "Cancel workflow (Ctrl+Shift+X)", QMessageBox.ButtonRole.RejectRole
        )
        for button in (execute_button, manual_button, cancel_button):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._approval_dialog = dialog
        self._approval_buttons = {
            execute_button: "approve",
            manual_button: "manual",
            cancel_button: "cancel",
        }
        dialog.buttonClicked.connect(self._on_approval_button_clicked)
        dialog.setText(
            message + "\n\nHotkeys: Ctrl+Alt+F6 approve | Ctrl+Alt+F7 mark manually completed | Ctrl+Shift+X stop"
        )
        self.status = "Waiting for approval (Ctrl+Alt+F6) without switching away from the application"
        dialog.open()
        self.update()

    def _on_approval_button_clicked(self, button) -> None:
        choice = self._approval_buttons.get(button)
        if choice:
            self._resolve_approval(choice)

    def _queue_approved_step(
        self, step: dict, reason: str, *, authorization_source: str
    ) -> None:
        self.workflow_manager.authorize_current_step(authorization_source)
        self._pending_approved_step = json.loads(json.dumps(step))
        self._pending_approved_after = datetime.now(timezone.utc)
        self.status = "Approval received; revalidating target"
        logger.info(
            "Action approved (%s); waiting for post-approval capture: step=%d target=%s",
            reason, step["step"], step.get("target_element_id", ""),
        )
        self.worker.request_scan()
        self.update()

    def _resolve_approval(self, choice: str) -> None:
        """Resolve the visible non-modal approval prompt or its global hotkey."""
        dialog = self._approval_dialog
        if dialog is None:
            return
        self._approval_dialog = None
        self._approval_buttons = {}
        dialog.close()

        state = self.workflow_manager.to_dict()
        plan = state.get("current_plan") or {}
        steps = plan.get("steps") or []
        step = steps[0] if steps else None
        if choice == "approve" and step is not None:
            self._queue_approved_step(step, "explicit user approval", authorization_source="user")
        elif choice == "manual":
            try:
                self.workflow_manager.confirm_step_completed()
                self._persist_workflow_state()
                self.status = "Waiting for fresh screen"
                self.worker.request_scan()
                logger.info("User performed workflow step manually; requesting a fresh capture")
                self.update()
            except Exception as exc:
                logger.exception("Could not advance workflow")
                QMessageBox.warning(None, "WAVE workflow", str(exc))
        elif choice == "cancel":
            self.stop_workflow()

    def _show_workflow_blocker(self) -> None:
        state = self.workflow_manager.to_dict()
        plan = state.get("current_plan") or {}
        candidates = plan.get("target_candidates") or []
        if len(candidates) > 1 and any("ambiguous" in item.casefold() for item in state.get("blockers", [])):
            choices = [
                f"{item['label']}  |  x={item['bounds']['x']}, y={item['bounds']['y']}  "
                f"|  {item['role']}  |  {item['element_id']}"
                for item in candidates
            ]
            selected, accepted = QInputDialog.getItem(
                None,
                "Choose the target to click",
                "WAVE found multiple visible matches. Select the exact occurrence you mean:",
                choices,
                0,
                False,
            )
            if accepted and selected in choices:
                try:
                    self.workflow_manager.select_candidate(choices.index(selected))
                    self._persist_workflow_state()
                    self._show_workflow_step()
                except Exception as exc:
                    logger.exception("Could not apply the user's target selection")
                    QMessageBox.warning(None, "WAVE target selection", str(exc))
                return
        blockers = state.get("blockers") or ["The next action could not be planned."]
        completed = state.get("completed_steps") or []
        prior_clicks = sum(
            1 for item in completed
            if item.get("execution_by_wave") is True
            and (item.get("execution_result") or {}).get("executed") is True
            and (item.get("execution_result") or {}).get("mouse_click_count", 0) > 0
        )
        message = (
            f"Workflow status: {state['status']}\n"
            f"Action {min(state['current_action_index'] + 1, max(1, state['action_count']))} "
            f"of {state['action_count']}\n\n"
            + "\n".join(f"• {item}" for item in blockers)
            + "\n\nThe current action has not been executed."
        )
        if prior_clicks:
            message += f" WAVE previously sent {prior_clicks} approved click(s) in this workflow."
        dialog = QMessageBox(QMessageBox.Icon.Warning, "WAVE needs a fresh screen", message)
        retry_button = dialog.addButton(
            "Scan again and retry", QMessageBox.ButtonRole.AcceptRole
        )
        cancel_button = dialog.addButton(
            "Cancel workflow", QMessageBox.ButtonRole.RejectRole
        )
        dialog.exec()
        if dialog.clickedButton() is retry_button:
            try:
                # An explicit user retry permits one new screen-aware proposal
                # for the currently blocked step.
                self._semantic_replan_attempted_action_index = None
                self.workflow_manager.request_retry_scan()
                self._persist_workflow_state()
                self.status = "Waiting for fresh screen"
                self.worker.request_scan()
                self.update()
            except Exception as exc:
                logger.exception("Could not retry workflow scan")
                QMessageBox.warning(None, "WAVE workflow", str(exc))
        elif dialog.clickedButton() is cancel_button:
            self.workflow_manager.cancel()
            self._persist_workflow_state()
            self.status = "Workflow cancelled"
            self.update()

    def _show_workflow_completed(self) -> None:
        state = self.workflow_manager.to_dict()
        self._persist_workflow_state()
        self.status = "Workflow planning completed"
        click_count, manual_count, execution_summary = _workflow_completion_summary(state)
        logger.info(
            "Workflow completed: %d steps; WAVE sent %d approved click(s); %d step(s) were manual",
            state["completed_action_count"], click_count, manual_count,
        )
        QMessageBox.information(
            None, "WAVE workflow completed",
            "The screen-aware supervisor believes the requested goal is complete.\n"
            f"Recorded completed steps: {state['completed_action_count']}.\n"
            f"{execution_summary}\n\n"
            "Session details: diagnostics/latest_workflow.json",
        )
        self.update()

    def _on_browser_status(self, status: str) -> None:
        self.status = status
        logger.info("Browser provider: %s", status)
        self.update()

    def _on_browser_action_ready(self, payload: dict) -> None:
        if payload.get("success"):
            result = payload.get("result") or {}
            try:
                self.workflow_manager.record_step_executed(result)
                self._persist_workflow_state()
                self.status = "Browser action executed; verifying the updated page"
                logger.info(
                    "Browser action executed: operation=%s target=%s verified=%s",
                    result.get("operation"), result.get("target_label"), result.get("verified"),
                )
            except Exception:
                logger.exception("Could not record browser action result")
                self.status = "Browser action ran but workflow recording failed"
        else:
            error = str(payload.get("error") or "Browser action failed.")
            logger.error("Browser action failed: %s", error)
            try:
                self.workflow_manager.request_replan_scan(error)
                self._persist_workflow_state()
            except Exception:
                logger.exception("Could not request browser action revalidation")
            self.status = "Browser action failed; refreshing before replanning"
        self.worker.request_scan()
        self.update()

    def _on_status(self, status: str) -> None:
        self.status = status
        self.update()

    def _on_scan_failed(self, message: str) -> None:
        self.status = "Scan error"
        logger.error("Perception status: %s", message)

    def stop_workflow(self) -> None:
        """Stop future workflow actions and discard actions not yet dispatched."""
        self._pending_instruction = None
        self._pending_instruction_after = None
        self._pending_approved_step = None
        self._pending_approved_after = None
        self._planning_request_id += 1
        self._task_planning_active = False
        if self._approval_dialog is not None:
            dialog, self._approval_dialog = self._approval_dialog, None
            self._approval_buttons = {}
            dialog.close()
        cancelled = self.worker.cancel_pending_browser_actions()
        try:
            self.workflow_manager.cancel()
            self._persist_workflow_state()
        except Exception:
            logger.exception("Could not persist workflow stop")
        self.status = "Workflow stopped by user"
        logger.warning("Workflow stop requested; discarded %d queued browser action(s)", cancelled)
        self.update()

    def toggle_pause(self) -> None:
        self.paused = not self.paused
        self.worker.set_paused(self.paused)
        self.status = "Paused" if self.paused else "Ready for on-demand scan"
        logger.info("Monitoring %s", self.status.lower())
        self.update()

    def ask_about_screen(self) -> None:
        question, accepted = QInputDialog.getText(None, "Ask Wave", "What would you like to know about the current screen?")
        if not accepted or not question.strip():
            return
        if self.snapshot is None:
            QMessageBox.information(None, "Wave", "The first screen scan has not completed yet.")
            return
        if not self.config.gemini_ready:
            QMessageBox.information(None, "Gemini not configured", "Local OCR and screen detection are running. Configure WAVE_ENABLE_GEMINI=true and GEMINI_API_KEY in .env, then restart.")
            logger.warning("Screen question skipped: Gemini is not configured")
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
            logger.exception("Could not capture a frame for Gemini")
            QMessageBox.warning(None, "Wave", f"Could not capture screen: {exc}")
            return

        def work() -> None:
            self._answer_ready.emit(self.interpreter.interpret(question, snapshot, frame))

        Thread(target=work, daemon=True, name="GeminiQuestion").start()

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
        painter.drawText(18, 28, f"WAVE  |  {self.status.upper()}  |  ELEMENTS {len(self.element_points)}  |  F9 SCAN  |  CTRL+SHIFT+X STOP")
        painter.end()

    def closeEvent(self, event) -> None:
        self.hotkeys.stop()
        self.tray.hide()
        event.accept()
