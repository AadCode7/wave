"""Transparent desktop overlay for screen perception and task control."""
from __future__ import annotations

import ctypes
import json
import logging
import platform
import time
from threading import Thread
from datetime import datetime, timezone
from pathlib import Path

import cv2
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QWidget, QApplication, QInputDialog, QMessageBox, QSystemTrayIcon, QMenu

from wave_app.config import AppConfig
from wave_app.diagnostics import redact_typed_values
from wave_app.gemini_client import GeminiInterpreter
from wave_app.agent_graph import run_agent_graph
from wave_app.control_panel import WaveControlPanel
from wave_app.screen_graph import ScreenSnapshot
from wave_app.screen_model import build_screen_model
from wave_app.workflow_manager import ScreenTransitionManager
from wave_app.task_interpreter import explicit_multiline_actions
from wave_app.predefined_tasks import resolve_predefined_task
from wave_app.file_explorer_agent import resolve_file_explorer_task
from wave_app.task_memory import TaskMemory
from wave_app.action_executor import ActionExecutionError, execute_approved_step

logger = logging.getLogger(__name__)


def _capture_is_newer_than(snapshot: ScreenSnapshot, threshold: datetime) -> bool:
    """Timestamp freshness enforcement is disabled; accept the completed scan."""
    return True


def _capture_is_newer_than_value(snapshot: ScreenSnapshot, threshold_value: str | datetime | None) -> bool:
    """Timestamp freshness enforcement is disabled for workflow replanning."""
    return True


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
    predefined_count = sum(
        1 for item in executed
        if (item.get("execution_result") or {}).get("operation") == "run_predefined"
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
    if predefined_count:
        details.append(f"WAVE ran {predefined_count} registered predefined routine(s).")
    tool_summaries = []
    for item in executed:
        execution = item.get("execution_result") or {}
        tool_result = execution.get("tool_result") or {}
        if not tool_result:
            continue
        if isinstance(tool_result.get("entries"), list):
            names = [str(entry.get("name") or "") for entry in tool_result["entries"][:12]]
            tool_summaries.append(f"Directory entries ({len(tool_result['entries'])}): " + ", ".join(names))
        elif isinstance(tool_result.get("results"), list):
            tool_summaries.append(f"Search results ({len(tool_result['results'])}): " + "; ".join(str(path) for path in tool_result["results"][:8]))
        elif tool_result.get("path"):
            tool_summaries.append(f"Path: {tool_result['path']}")
        elif tool_result.get("created"):
            tool_summaries.append(f"Created folder: {tool_result.get('path', '')}")
        elif tool_result.get("copied") or tool_result.get("moved"):
            tool_summaries.append(f"File operation: {tool_result.get('source', '')} → {tool_result.get('destination', '')}")
    if tool_summaries:
        details.append("Native tool output: " + " | ".join(tool_summaries)[:900])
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
        self.paused = False
        self.status = "Starting"
        self.element_points: list[tuple[int, int, str, bool]] = []
        self._last_frame = None
        self.workflow_manager = ScreenTransitionManager()
        self._pending_instruction: str | None = None
        self._pending_instruction_after: datetime | None = None
        self._pending_question: str | None = None
        self._pending_question_after: datetime | None = None
        self._panel_restore_after: datetime | None = None
        self._pending_approved_step: dict | None = None
        self._displayed_step: dict | None = None
        self._pending_approved_after: datetime | None = None
        self._planning_request_id = 0
        self._task_planning_active = False
        self._gemini_retry_not_before = 0.0
        self._semantic_replan_attempted_action_index: int | None = None
        self.control_panel = WaveControlPanel()
        self._setup_window()
        self._setup_tray()
        self._setup_timers()
        self._connect_signals()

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
            panel_result = ctypes.windll.user32.SetWindowDisplayAffinity(int(self.control_panel.winId()), 0x00000011)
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
        menu.addAction("Scan now", self.request_immediate_scan)
        menu.addAction("Save local diagnostics", self.save_capture_diagnostics)
        menu.addAction("Show WAVE controls", self.control_panel.show_panel)
        menu.addAction("Pause / Resume", self.toggle_pause)
        menu.addSeparator()
        menu.addAction("Quit", QApplication.quit)
        self.tray.setContextMenu(menu)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()
            logger.info("System tray icon active")
        else:
            logger.warning("System tray unavailable; use the WAVE control panel to quit")

    def _setup_timers(self) -> None:
        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self.update)
        self.status_timer.start(1000)

    def _connect_signals(self) -> None:
        self.worker.snapshot_ready.connect(self._on_snapshot)
        self.worker.status_changed.connect(self._on_status)
        self.worker.scan_failed.connect(self._on_scan_failed)
        self.control_panel.instruction_submitted.connect(self.plan_task)
        self.control_panel.question_submitted.connect(self.ask_about_screen)
        self.control_panel.approve_requested.connect(self.approve_pending_step)
        self.control_panel.manual_requested.connect(self.confirm_step_manually)
        self.control_panel.cancel_requested.connect(self.cancel_workflow)
        self.control_panel.retry_requested.connect(self.retry_workflow)
        self.control_panel.scan_requested.connect(self.request_immediate_scan)
        self.control_panel.pause_requested.connect(self.toggle_pause)
        self.control_panel.diagnostics_requested.connect(self.save_capture_diagnostics)
        self.control_panel.quit_requested.connect(QApplication.quit)
        self.control_panel.minimize_requested.connect(self.hide)
        self.control_panel.restored.connect(self._restore_from_minimized)
        self._answer_ready.connect(self._show_answer)
        self._task_plan_ready.connect(self._on_task_plan_ready)

    def _restore_from_minimized(self) -> None:
        """Restore the transparent desktop overlay with the taskbar window."""
        self.show()
        self.raise_()

    def show_overlay(self) -> None:
        self.show()
        self.raise_()
        self.control_panel.show_panel()
        logger.info("Transparent scan overlay and right-side control panel shown")

    def request_immediate_scan(self) -> None:
        self.control_panel.hide()
        self._panel_restore_after = datetime.now(timezone.utc)
        self.status = "Rescanning the foreground application"
        self.worker.request_scan()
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

        # The control panel is hidden before approval handoff. Execute on the next
        # available scan event; timestamp freshness enforcement is disabled.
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
            self._displayed_step = None
            self.control_panel.show_panel()
            self.control_panel.set_idle(cancel_enabled=True)
            self.control_panel.set_status("Approved action executed; waiting for the next screen.")
            try:
                model = build_screen_model(snapshot)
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

        # Start planning on the next available scan event. The panel is hidden
        # before scanning so its own controls do not become task context.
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
            self.control_panel.show_panel()
            self._gemini_retry_not_before = 0.0
            self._semantic_replan_attempted_action_index = None
            model = build_screen_model(snapshot)
            self._planning_request_id += 1
            request_id = self._planning_request_id
            self._task_planning_active = True
            self.status = "Understanding goal and decomposing task"
            self.update()

            def plan_in_background() -> None:
                try:
                    predefined_task = resolve_predefined_task(instruction)
                    explorer_task = resolve_file_explorer_task(instruction)
                    instruction_lines = [
                        line.strip() for line in instruction.splitlines() if line.strip()
                    ]
                    if predefined_task:
                        result = {
                            "source": "predefined_task",
                            "goal_summary": predefined_task["name"],
                            "actions": [predefined_task["action"]],
                            "warning": "This is a code-defined local routine. WAVE will execute its fixed steps without model-generated actions.",
                            "explicit_sequence": True,
                        }
                    elif explorer_task:
                        result = explorer_task
                    elif len(instruction_lines) >= 2:
                        explicit_actions = explicit_multiline_actions(instruction, model)
                        if explicit_actions:
                            result = {
                                "source": "explicit_multiline",
                                "goal_summary": f"Execute {len(explicit_actions)} user-listed steps in order",
                                "actions": explicit_actions,
                                "warning": (
                                    "Each line is a separate action. WAVE will require approval "
                                    "for each action and capture a fresh screen between actions."
                                ),
                                "explicit_sequence": True,
                            }
                        else:
                            result = {
                                "source": "explicit_multiline",
                                "goal_summary": "Multi-line action sequence",
                                "actions": [],
                                "warning": (
                                    "Multi-line mode requires exactly one supported action per non-empty line. "
                                    "Use commands such as 'Click on Pipeline Trace' on separate lines. "
                                    "No action was executed."
                                ),
                                "explicit_sequence": True,
                            }
                    else:
                        memory_context = ""
                        try:
                            prior_tasks = TaskMemory().find_similar(instruction, limit=2)
                            if prior_tasks:
                                memory_context = (
                                    "Local memory has prior successful strategies for similar tasks. "
                                    "Treat them as suggestions only, verify every target against the current screen, "
                                    "and do not assume prior coordinates remain valid. Prior records: "
                                    + json.dumps([{"goal": item["goal"], "strategy": item["strategy"], "score": item["score"]} for item in prior_tasks], ensure_ascii=False)[:1500]
                                )
                        except Exception as memory_error:
                            logger.debug("Task memory lookup unavailable: %s", memory_error)
                        result = run_agent_graph(self.config, instruction, model, None, mode="initial", memory_context=memory_context)
                        if memory_context:
                            result["memory_hint_used"] = True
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

        if self._pending_question is not None:
            threshold = self._pending_question_after
            if threshold is None or not _capture_is_newer_than(snapshot, threshold):
                self.worker.request_scan()
                return
            question = self._pending_question
            self._pending_question = None
            self._pending_question_after = None
            self.control_panel.show_panel()
            self._answer_question(question)
            return

        if self._panel_restore_after is not None:
            if _capture_is_newer_than(snapshot, self._panel_restore_after):
                self._panel_restore_after = None
                self.control_panel.show_panel()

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
                        and self.workflow_manager.replan_after_each_step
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
                    None,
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
            self.status = f"Gemini rate limited or unavailable; retrying in about {delay:.0f}s"
            logger.warning(
                "Supervisor request deferred: mode=%s delay_seconds=%.1f warning=%s",
                mode, delay, result.get("warning", ""),
            )
            self.update()
            if mode == "initial":
                QMessageBox.warning(
                    None, "WAVE task planning deferred",
                    f"{result.get('warning') or 'Gemini is temporarily unavailable.'}\n\n"
                    "No desktop action was proposed. Press Ctrl+I to retry after the rate-limit window.",
                )
            elif mode == "replan_current":
                QMessageBox.warning(
                    None, "WAVE needs another screen-aware proposal",
                    f"{result.get('warning') or 'Gemini is temporarily unavailable.'}\n\n"
                    "The current step was not executed. You can scan again and retry after the rate-limit window.",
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
                replan_after_each_step=not bool(result.get("explicit_sequence")),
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


    def plan_task(self, instruction: str) -> None:
        """Start planning from a capture made after the user submits the panel instruction."""
        if not str(instruction or "").strip():
            return
        if self.workflow_manager.to_dict().get("status") not in {"idle", "completed", "cancelled"}:
            self.cancel_workflow()
        self._pending_instruction = "\n".join(
            line.strip() for line in str(instruction).splitlines() if line.strip()
        )
        self.control_panel.hide()
        self._pending_instruction_after = datetime.now(timezone.utc)
        self.status = "Waiting for an application scan"
        self.control_panel.cancel_button.setEnabled(True)
        self.control_panel.set_status("Instruction received. Reading the current screen and planning the first action.")
        logger.info(
            "Workflow instruction accepted; waiting for next scan event",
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
        """Present the next action in the persistent panel; never block with a modal dialog."""
        state = self.workflow_manager.to_dict()
        plan = state.get("current_plan") or {}
        steps = plan.get("steps") or []
        if not steps:
            self._show_workflow_blocker()
            return
        step = steps[0]
        self._displayed_step = json.loads(json.dumps(step))
        self._pending_approved_step = None
        self._pending_approved_after = None
        if step.get("operation") == "run_predefined" and step.get("auto_approve") is True:
            logger.info(
                "Auto-running registered predefined task: %s",
                step.get("predefined_task_id", "unknown"),
            )
            self.control_panel.set_status("Running registered local task routine.")
            self.approve_pending_step()
            return
        self.control_panel.set_step(step, state.get("goal_summary") or state.get("instruction", ""))
        self.control_panel.set_status("Review the proposed action and approve it when ready.")
        self.status = "Awaiting approval"
        self.control_panel.show_panel()
        self.update()

    def approve_pending_step(self) -> None:
        """Approve the displayed action, then revalidate it against a post-panel capture."""
        if self._displayed_step is None:
            self.control_panel.set_status("There is no action awaiting approval.")
            return
        self._pending_approved_step = json.loads(json.dumps(self._displayed_step))
        self.control_panel.hide()
        self._pending_approved_after = datetime.now(timezone.utc)
        self.control_panel.set_approval_pending()
        self.status = "Approval received; revalidating target"
        self.control_panel.set_status(self.status)
        logger.info(
            "User approved %s; waiting for post-approval capture: step=%s target=%s",
            self._pending_approved_step.get("operation"),
            self._pending_approved_step.get("step"),
            self._pending_approved_step.get("target_element_id"),
        )
        self.worker.request_scan()
        self.update()

    def confirm_step_manually(self) -> None:
        if self._displayed_step is None:
            return
        self._displayed_step = None
        self._pending_approved_step = None
        self._pending_approved_after = None
        self.control_panel.hide()
        self._panel_restore_after = datetime.now(timezone.utc)
        try:
            self.workflow_manager.confirm_step_completed()
            self._persist_workflow_state()
            self.status = "Waiting for fresh screen"
            self.control_panel.set_idle(cancel_enabled=True)
            self.control_panel.set_status("Step marked as completed manually. Waiting for a fresh screen.")
            self.worker.request_scan()
        except Exception as exc:
            logger.exception("Could not advance workflow after manual confirmation")
            self.control_panel.show_panel()
            self.control_panel.set_status(f"Could not advance workflow: {exc}")
        self.update()

    def cancel_workflow(self) -> None:
        self._planning_request_id += 1
        self._task_planning_active = False
        self._pending_instruction = None
        self._pending_instruction_after = None
        self._pending_approved_step = None
        self._pending_approved_after = None
        self._displayed_step = None
        try:
            self.workflow_manager.cancel()
            self._persist_workflow_state()
        except Exception:
            logger.exception("Could not persist cancelled workflow")
        self.status = "Workflow cancelled"
        self.control_panel.set_idle()
        self.control_panel.set_status(self.status)
        self.update()

    def retry_workflow(self) -> None:
        try:
            self._semantic_replan_attempted_action_index = None
            self.workflow_manager.request_retry_scan()
            self._persist_workflow_state()
            self.status = "Waiting for fresh screen"
            self.control_panel.set_idle(cancel_enabled=True)
            self.control_panel.set_status("Rescanning and retrying the blocked step.")
            self.control_panel.hide()
            self._panel_restore_after = datetime.now(timezone.utc)
            self.worker.request_scan()
        except Exception as exc:
            logger.exception("Could not retry workflow scan")
            self.control_panel.set_status(f"Could not retry: {exc}")
        self.update()

    def _show_workflow_blocker(self) -> None:
        """Show planning blockers in the panel and expose a non-modal retry control."""
        state = self.workflow_manager.to_dict()
        blockers = state.get("blockers") or ["The next action could not be planned."]
        candidates = (state.get("current_plan") or {}).get("target_candidates") or []
        if len(candidates) > 1 and any("ambiguous" in item.casefold() for item in blockers):
            choices = [
                f"{item['label']} | x={item['bounds']['x']}, y={item['bounds']['y']} "
                f"| {item['role']} | {item['element_id']}"
                for item in candidates
            ]
            selected, accepted = QInputDialog.getItem(
                None,
                "Choose the target",
                "WAVE found multiple visible matches. Select the exact occurrence:",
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
                    self.control_panel.set_status(f"Target selection failed: {exc}")
                return
        message = "\n".join(f"• {item}" for item in blockers)
        if len(candidates) > 1:
            message += "\n\nMultiple targets were found. WAVE needs an unambiguous target before it can act."
        self.control_panel.set_blocker(message)
        self.control_panel.set_status("WAVE is waiting for a clearer target or a retry.")
        self.status = "Needs attention"
        self.control_panel.show_panel()
        self.update()

    def _show_workflow_completed(self) -> None:
        state = self.workflow_manager.to_dict()
        try:
            TaskMemory().record_success(self.workflow_manager.instruction, self.workflow_manager.actions)
        except Exception as exc:
            logger.warning("Could not update local task memory; workflow still completed: %s", exc)
        self._persist_workflow_state()
        self.status = "Workflow planning completed"
        click_count, manual_count, execution_summary = _workflow_completion_summary(state)
        logger.info(
            "Workflow completed: %d steps; WAVE sent %d approved click(s); %d step(s) were manual",
            state["completed_action_count"], click_count, manual_count,
        )
        self._pending_approved_step = None
        self._pending_approved_after = None
        self._displayed_step = None
        self.control_panel.set_idle()
        self.control_panel.set_status(
            "Goal appears complete.\n"
            f"Recorded steps: {state['completed_action_count']}.\n"
            f"{execution_summary}\nSession: diagnostics/latest_workflow.json"
        )
        self.update()

    def _on_status(self, status: str) -> None:
        self.status = status
        if not self._task_planning_active and self._pending_approved_step is None:
            self.control_panel.set_status(status)
        self.update()

    def _on_scan_failed(self, message: str) -> None:
        self.status = "Scan error"
        self.control_panel.show_panel()
        self.control_panel.set_status(f"Scan error: {message}")
        logger.error("Perception status: %s", message)

    def toggle_pause(self) -> None:
        self.paused = not self.paused
        self.worker.set_paused(self.paused)
        self.status = "Paused" if self.paused else "Monitoring"
        self.control_panel.set_paused(self.paused)
        self.control_panel.set_status(self.status)
        logger.info("Monitoring %s", self.status.lower())
        self.update()

    def ask_about_screen(self, question: str) -> None:
        """Answer from decoded screen text after temporarily hiding the control panel."""
        question = " ".join(str(question or "").split())
        if not question:
            return
        if self.snapshot is None:
            self.control_panel.set_status("The first screen scan has not completed yet.")
            return
        if not self.config.gemini_ready:
            self.control_panel.set_status(
                "Screen questions require Gemini. Configure GEMINI_API_KEY and WAVE_ENABLE_GEMINI=true."
            )
            return
        self._pending_question = question
        self.control_panel.hide()
        self._pending_question_after = datetime.now(timezone.utc)
        self.status = "Analysing decoded screen text"
        self.worker.request_scan()
        self.update()

    def _answer_question(self, question: str) -> None:
        from threading import Thread
        snapshot = self.snapshot
        if snapshot is None:
            return
        model = build_screen_model(snapshot)

        def work() -> None:
            self._answer_ready.emit(self.interpreter.interpret(question, snapshot))

        Thread(target=work, daemon=True, name="GeminiTextQuestion").start()

    def _show_answer(self, answer: str) -> None:
        self.status = "Monitoring"
        self.control_panel.set_message(answer)
        self.control_panel.set_status("Screen analysis complete.")
        logger.info("Text-only screen interpretation completed")
        self.update()

    def paintEvent(self, event) -> None:
        """Keep the desktop overlay visually quiet; the control panel is the UI."""
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        # No roaming spiral, rays, or whole-screen animation. Perception and OCR
        # run in the worker; drawing a decorative effect does not improve them.
        painter.setPen(QColor(160, 225, 235, 150))
        painter.setFont(QFont("Segoe UI", 9))
        painter.drawText(18, 28, f"WAVE  |  {self.status.upper()}  |  ELEMENTS {len(self.element_points)}")
        painter.end()

    def closeEvent(self, event) -> None:
        self.control_panel.close()
        self.tray.hide()
        event.accept()
