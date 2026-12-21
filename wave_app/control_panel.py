"""Right-side interactive control panel for WAVE."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal, QEvent
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication,
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QTextEdit, QLineEdit,
    QPushButton, QFrame, QScrollArea,
)


class WaveControlPanel(QWidget):
    instruction_submitted = Signal(str)
    question_submitted = Signal(str)
    approve_requested = Signal()
    manual_requested = Signal()
    cancel_requested = Signal()
    retry_requested = Signal()
    scan_requested = Signal()
    pause_requested = Signal()
    diagnostics_requested = Signal()
    quit_requested = Signal()
    minimize_requested = Signal()
    restored = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("WAVE")
        icon_path = Path(__file__).resolve().parent / "assets" / "wave.svg"
        if icon_path.is_file():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.setWindowFlags(
            Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.FramelessWindowHint
        )
        # Keep the panel fully opaque. A translucent window can wash out its
        # surface and reduce contrast when it sits over bright application pages.
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowOpacity(1.0)
        self.setAutoFillBackground(True)
        self.setStyleSheet("QWidget { background-color: #101722; color: #f3f6fc; }")
        self.setMinimumWidth(330)
        self.setMaximumWidth(390)
        self.resize(360, 700)
        self._build_ui()
        # Make every action visibly behave like a button, including controls
        # that are added later as part of the panel layout.
        for button in self.findChildren(QPushButton):
            button.setMinimumHeight(38)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.set_status("Starting WAVE")

    def _build_ui(self) -> None:
        self.setStyleSheet("""
            QWidget { color: #f3f6fc; background-color: #101722; }
            QWidget#panelRoot {
                background: #151d2b;
                color: #f3f6fc;
                border: 1px solid #52647d;
                border-radius: 14px;
            }
            QLabel { color: #f3f6fc; background: transparent; }
            QLabel#muted { color: #c2cede; }
            QLabel#section {
                color: #70d8ee;
                font-weight: 700;
                letter-spacing: 0.6px;
                margin-top: 8px;
            }
            QTextEdit, QLineEdit {
                background: #202c3d;
                color: #ffffff;
                selection-background-color: #167c9b;
                selection-color: #ffffff;
                border: 1px solid #60738d;
                border-radius: 8px;
                padding: 9px;
            }
            QTextEdit:focus, QLineEdit:focus { border: 1px solid #55c8e3; }
            QTextEdit QScrollBar:vertical {
                background: #202c3d; width: 9px; margin: 2px;
            }
            QPushButton {
                background: #34465f;
                color: #ffffff;
                border: 1px solid #7186a2;
                border-radius: 9px;
                padding: 10px 12px;
                min-height: 22px;
                font-weight: 600;
            }
            QPushButton:hover { background: #405a78; border-color: #9bb4d2; }
            QPushButton:pressed { background: #26374d; padding-top: 11px; padding-bottom: 9px; }
            QPushButton:focus { border: 2px solid #70d8ee; }
            QPushButton:disabled {
                color: #a1adbd;
                background: #293342;
                border-color: #465366;
            }
            QPushButton#primary {
                background: #087f9b;
                color: #ffffff;
                border: 1px solid #39bad5;
                font-weight: 700;
            }
            QPushButton#primary:hover { background: #0b96b5; }
            QPushButton#primary:pressed { background: #06647a; }
            QPushButton#danger {
                background: #8e303d;
                color: #ffffff;
                border: 1px solid #d46b78;
            }
            QPushButton#danger:hover { background: #aa3c4b; }
            QPushButton#danger:pressed { background: #702631; }
            QFrame#separator { background: #46566c; max-height: 1px; }
        """)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        body = QWidget()
        body.setObjectName("panelRoot")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(14, 14, 14, 14)
        body_layout.setSpacing(9)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("background: transparent; border: none;")
        body.setMinimumHeight(820)
        body.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        scroll.setStyleSheet(
            "QScrollArea { background: #151d2b; border: 1px solid #52647d; "
            "border-radius: 14px; } "
            "QScrollArea QWidget#qt_scrollarea_viewport { background: #151d2b; }"
        )
        scroll.viewport().setAutoFillBackground(True)
        scroll.viewport().setStyleSheet("background-color: #151d2b;")
        scroll.setWidget(body)
        root.addWidget(scroll)

        header = QHBoxLayout()
        title = QLabel("WAVE")
        title.setStyleSheet("font-size: 20px; font-weight: 700; letter-spacing: 2px;")
        self.minimise_button = QPushButton("—")
        self.minimise_button.setFixedWidth(34)
        self.minimise_button.clicked.connect(self._minimize_wave)
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self.minimise_button)
        body_layout.addLayout(header)

        self.status_label = QLabel("Starting")
        self.status_label.setObjectName("muted")
        self.status_label.setWordWrap(True)
        body_layout.addWidget(self.status_label)

        body_layout.addWidget(self._separator())
        body_layout.addWidget(self._section("TASK INSTRUCTION"))
        self.instruction = QTextEdit()
        self.instruction.setPlaceholderText("Tell WAVE what you want it to do...")
        self.instruction.setFixedHeight(92)
        body_layout.addWidget(self.instruction)
        self.run_button = QPushButton("Understand task")
        self.run_button.setObjectName("primary")
        self.run_button.clicked.connect(self._submit_instruction)
        body_layout.addWidget(self.run_button)

        body_layout.addWidget(self._section("CURRENT ACTION"))
        self.step_label = QLabel("No action awaiting approval.")
        self.step_label.setWordWrap(True)
        self.step_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body_layout.addWidget(self.step_label)
        self.approve_button = QPushButton("Approve action")
        self.approve_button.setObjectName("primary")
        self.approve_button.clicked.connect(self.approve_requested.emit)
        self.manual_button = QPushButton("I'll do this step manually")
        self.manual_button.clicked.connect(self.manual_requested.emit)
        self.retry_button = QPushButton("Rescan and retry")
        self.retry_button.clicked.connect(self.retry_requested.emit)
        self.cancel_button = QPushButton("Cancel workflow")
        self.cancel_button.setObjectName("danger")
        self.cancel_button.clicked.connect(self.cancel_requested.emit)
        for button in (self.approve_button, self.manual_button, self.retry_button, self.cancel_button):
            body_layout.addWidget(button)
        self.set_step(None)

        body_layout.addWidget(self._separator())
        body_layout.addWidget(self._section("SCREEN QUESTION"))
        self.question = QLineEdit()
        self.question.setPlaceholderText("Ask about the current screen...")
        body_layout.addWidget(self.question)
        ask_button = QPushButton("Ask WAVE")
        ask_button.clicked.connect(self._submit_question)
        body_layout.addWidget(ask_button)
        self.answer_label = QLabel("")
        self.answer_label.setObjectName("muted")
        self.answer_label.setWordWrap(True)
        self.answer_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body_layout.addWidget(self.answer_label)

        body_layout.addWidget(self._separator())
        controls = QHBoxLayout()
        self.scan_button = QPushButton("Rescan now")
        self.scan_button.clicked.connect(self.scan_requested.emit)
        self.pause_button = QPushButton("Pause")
        self.pause_button.clicked.connect(self.pause_requested.emit)
        controls.addWidget(self.scan_button)
        controls.addWidget(self.pause_button)
        body_layout.addLayout(controls)
        self.diagnostics_button = QPushButton("Save local diagnostics")
        self.diagnostics_button.clicked.connect(self.diagnostics_requested.emit)
        body_layout.addWidget(self.diagnostics_button)
        self.quit_button = QPushButton("Quit WAVE")
        self.quit_button.clicked.connect(self.quit_requested.emit)
        body_layout.addWidget(self.quit_button)
        body_layout.addStretch(1)

    @staticmethod
    def _separator() -> QFrame:
        frame = QFrame()
        frame.setObjectName("separator")
        frame.setFrameShape(QFrame.Shape.HLine)
        return frame

    @staticmethod
    def _section(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("section")
        return label

    def _submit_instruction(self) -> None:
        value = self.instruction.toPlainText().strip()
        if value:
            self.instruction_submitted.emit(value)

    def _submit_question(self) -> None:
        value = self.question.text().strip()
        if value:
            self.question_submitted.emit(value)
            self.question.clear()

    def set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def set_message(self, text: str) -> None:
        self.answer_label.setText(str(text))
        self.answer_label.setWordWrap(True)

    def set_step(self, step: dict | None, goal: str = "") -> None:
        if not step:
            self.step_label.setText("No action awaiting approval.")
            self.approve_button.setEnabled(False)
            self.manual_button.setEnabled(False)
            self.cancel_button.setEnabled(False)
            self.retry_button.setEnabled(False)
            return
        operation = str(step.get("operation") or "action").replace("_", " ")
        target = step.get("target_label") or "foreground application"
        bounds = step.get("target_bounds") or {}
        detail = ""
        if step.get("operation") in {"type_text", "app_profile_type"}:
            value = str(step.get("text_value") or "")
            preview = value if len(value) <= 160 else value[:157] + "..."
            detail = f"\nText to type: {preview!r}"
        elif step.get("operation") == "press_key":
            detail = f"\nKey: {step.get('key', '')}"
        elif step.get("operation") == "scroll":
            detail = f"\nDirection: {step.get('direction', '')}; amount: {step.get('amount', 3)}"
        has_position = all(
            type(bounds.get(key)) is int for key in ("x", "y", "width", "height")
        ) and bounds.get("width", 0) > 0 and bounds.get("height", 0) > 0
        if has_position:
            position_text = (
                f"Position: x={bounds['x']}, y={bounds['y']}, "
                f"width={bounds['width']}, height={bounds['height']}"
            )
        elif step.get("operation") == "app_profile_type":
            position_text = "Position: calculated inside the existing application client area"
        else:
            position_text = "Position: not applicable"
        self.step_label.setText(
            f"Goal: {goal}\n\nStep {step.get('step', '?')}: {step.get('description') or operation}\n"
            f"Operation: {operation}\nTarget: {target}\n"
            f"{position_text}"
            f"{detail}\nExpected: {step.get('expected_outcome') or 'Review the screen after execution'}"
        )
        label = {
            "double_click": "Approve double-click",
            "right_click": "Approve right-click",
            "type_text": "Approve typing",
            "scroll": "Approve scroll",
            "press_key": "Approve key press",
        }.get(step.get("operation"), "Approve click")
        self.approve_button.setText(label)
        self.approve_button.setEnabled(True)
        self.manual_button.setEnabled(True)
        self.cancel_button.setEnabled(True)
        self.retry_button.setEnabled(False)

    def set_approval_pending(self) -> None:
        self.approve_button.setEnabled(False)
        self.manual_button.setEnabled(False)
        self.cancel_button.setEnabled(True)

    def set_blocker(self, message: str) -> None:
        self.step_label.setText("WAVE needs help before continuing:\n\n" + message)
        self.approve_button.setEnabled(False)
        self.manual_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.retry_button.setEnabled(True)

    def set_idle(self, *, cancel_enabled: bool = False) -> None:
        self.set_step(None)
        self.retry_button.setEnabled(False)
        self.cancel_button.setEnabled(cancel_enabled)

    def set_paused(self, paused: bool) -> None:
        self.pause_button.setText("Resume" if paused else "Pause")

    def place_on_right(self) -> None:
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        self.move(area.right() - self.width() - 14, area.top() + 8)

    def _minimize_wave(self) -> None:
        self.minimize_requested.emit()
        self.showMinimized()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            if not (self.windowState() & Qt.WindowState.WindowMinimized):
                self.restored.emit()

    def show_panel(self) -> None:
        self.place_on_right()
        self.showNormal()
        self.show()
        self.raise_()
