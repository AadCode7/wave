# Architecture

## Phase 1 data flow

```text
run.py
  ├── AppConfig / startup diagnostics
  ├── QApplication
  ├── WaveOverlay (Qt GUI thread)
  │     ├── transparent animated wave
  │     ├── screen-element markers and connecting lines
  │     ├── system tray
  │     └── global hotkey bridge
  └── PerceptionWorker (QThread)
        └── PerceptionEngine
              ├── MSS desktop capture
              ├── OpenCV change measurement
              ├── pywinauto UI Automation (optional, Windows)
              ├── Tesseract OCR (optional)
              └── ScreenSnapshot / ScreenElement
                         └── overlay update

User question -> normalized Screen Model + screenshot -> GroqInterpreter -> Groq vision API (optional)
```

## Responsibilities

- `config.py`: environment parsing and safe configuration summary. API keys are never logged.
- `perception.py`: capture, local change detection, OCR and Windows UI inspection.
- `screen_graph.py`: raw, typed and serializable OCR/UIA observations.\n- `screen_model.py`: deterministic normalization, duplicate-evidence consolidation, normalized coordinates, actionable control classification, concise screen interpretation and explicitly marked spatial inferences.
- `overlay.py`: visual-only rendering, tray controls and question dialog.
- `groq_client.py`: explicit, opt-in cloud interpretation.
- `hotkeys.py`: global hotkey listener and Qt signal bridge.
- `logging_setup.py`: console and rotating-file logs.

## Threading

Screen capture/OCR/UI Automation run in a QThread, separate from the Qt rendering loop. Groq requests run in a daemon worker thread so the overlay remains responsive. Worker-to-GUI updates use Qt signals.

## Safety boundary

Phase 1 is read-only. No mouse or keyboard action executor exists. Screen contents are untrusted input. Groq is opt-in and only invoked after a user question. No screenshots are uploaded during ordinary monitoring.

## Known constraints

- MSS captures the virtual desktop; coordinates are desktop coordinates.
- Tesseract is a separate system installation and is not installed by pip.
- UI Automation is Windows-only and does not expose every custom-rendered interface.
- Windows capture exclusion is best-effort and depends on OS support.
- Global hotkeys depend on pynput and may be blocked by system policy.


## Read-only Task Planner v1.1

The planner parses an instruction into ordered action phrases, then matches each action against actionable elements in the current Screen Model v1.1. Each step contains the operation, target element ID, target label, evidence IDs, copied bounds, and a dependency on the previous step. Candidate matches are retained for review. An unresolved or ambiguous action stops planning; any earlier grounded steps remain visible as an incomplete prefix. The output contract is `schemas/task_plan.schema.json`.

Planning is deterministic local Python with no network dependency. It cannot grant approval or execute actions. The GUI exposes the planner through Ctrl+Shift+P and the system tray; each plan is saved to `diagnostics/latest_task_plan.json`.

The planner is deliberately single-capture. It does not predict future screens. After an action changes the visible UI, a fresh Screen Model must be captured and a new plan generated.
