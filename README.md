# Wave - AI Screen Crawler

Wave is a Windows-first desktop perception prototype. Phase 1 observes the desktop, draws a transparent scanning overlay, extracts visible text, inspects accessible Windows controls, and builds a structured Screen Graph. It does **not** click or type.

## Capabilities

- Transparent, borderless, click-through overlay with a moving whirlpool scan visualization.
- Desktop capture using MSS and local image-change measurement using OpenCV.
- Optional OCR using Tesseract through pytesseract.
- Optional Windows UI Automation through pywinauto, prioritising the foreground application.
- Raw Screen Graph plus a versioned normalized Screen Model (`wave.screen_model` v1.1).
- Grounded task planning (`wave.task_plan` v1.1): maps a user instruction to existing screen elements, surfaces ambiguity and saves a structured proposal.
- Optional Groq vision questions, enabled only when explicitly configured.
- Console and rotating-file diagnostics.
- Global hotkeys and a system-tray menu.
- On-demand capture audit: save the latest captured image and matching Screen Graph using F10.

## Requirements

- Windows 10/11 recommended.
- Python 3.10 or newer (64-bit recommended).
- Tesseract OCR installed separately for OCR. Download: https://github.com/UB-Mannheim/tesseract/wiki
- A Groq API key is optional.

## Setup

```powershell
git clone https://github.com/AadCode7/wave.git
cd wave
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
```

## Tesseract configuration

In `.env`, use **single quotes** around a Windows path, or use forward slashes. Do not use double quotes with unescaped backslashes: python-dotenv can interpret `\\t` as a tab character.

Recommended:
```dotenv
TESSERACT_CMD='C:\\Program Files\\Tesseract-OCR\\tesseract.exe'
```

Also valid:
```dotenv
TESSERACT_CMD=C:/Program Files/Tesseract-OCR/tesseract.exe
```

Wave now checks that the configured file exists before starting OCR and reports a specific startup diagnostic if it does not. Restart Wave after editing `.env`.

## Run

```powershell
python run.py
```

## Hotkeys

| Shortcut | Action |
|---|---|
| F8 | Pause / resume monitoring |
| F9 | Request an immediate scan |
| F10 | Save latest screenshot and Screen Graph to `diagnostics/` |
| Ctrl + Shift + Space | Ask a question about the screen (Groq required) |
| Ctrl + Shift + P | Start a multi-screen workflow (local, read-only) |
| Ctrl + Shift + Q | Quit |

The F10 audit writes `diagnostics/latest_capture.png`, `diagnostics/latest_screen_graph.json` (raw observations) and `diagnostics/latest_screen_model.json` (normalized interpretation), replacing the previous files. The task planner writes `diagnostics/latest_task_plan.json`. These may contain private on-screen content. Inspect them locally and do not share them unless you are comfortable exposing the contents.

## Understanding capture and recognition

There are three separate stages:

1. **Capture:** MSS obtains a desktop image. Successful `SCAN #...` entries with dimensions and elapsed time confirm that the capture call returned an image.
2. **Recognition:** Windows UI Automation and OCR turn the image/window into elements with text and bounding boxes. Look for `Windows UI Automation: N controls detected` and `OCR complete: N text regions detected`.
3. **Visual verification:** Press F10. Open the saved PNG and JSON. The PNG should match the desktop (excluding the overlay where Windows capture exclusion works). The raw graph contains extracted observations. The screen model adds canonical elements, evidence links, normalized coordinates, role counts and cautious label-to-input relationships marked as inferred. Compare a few coordinates with visible buttons or text. A high element count alone does not prove accuracy.

The normalized Screen Model is deterministic and local. Its concise `interpretation` section classifies the screen, lists the most relevant actionable controls, summarizes visible text and records uncertainties. Full evidence remains in `elements`. Its formal JSON Schema is maintained at `schemas/screen_model.schema.json`. It does not call an LLM. OCR/UIA evidence is retained, likely OCR/UIA duplicates are combined into one canonical element with both evidence records, and spatial label relationships are marked as inferred. The model schema is versioned (`wave.screen_model`, version `1.1`).

The overlay whirlpool is a visual representation of traversal priority, not a separate sensor and not proof that a region has been semantically understood. The current ordering prioritises clickable UIA controls, then other UIA controls and OCR text. It is a prioritised visual sweep, not a learned estimate of actual user frequency.

## Logging

`logs/wave.log` is capped at approximately 2 MB. When it reaches the limit, the active file is overwritten and logging starts again. No numbered backup logs are retained. Console output continues independently.


## Read-only task planning

Press Ctrl+Shift+P or choose **Plan a task (read-only)** from the system tray. Enter an instruction such as `click Continue` or `type into Email`.

The planner checks Screen Model v1.1 and capture freshness, parses ordered action phrases (for example, `type into Email and then click Continue`), and matches each target only against actionable elements already in the current model. Each proposed step includes its target element ID, evidence IDs, bounds copied from the model, and dependencies on earlier steps. Ambiguous, inferred or missing targets stop planning at that point; already matched steps are retained as a clearly incomplete prefix.

The planner is deterministic and offline. It does not call Groq, invent controls or coordinates, or decide what text should be entered. Each proposed step now has two choices: perform it manually, or explicitly approve one WAVE left-click. Before clicking, the executor rechecks capture freshness, foreground-window identity, target ID, directly observed label, evidence IDs, role and bounds. A successful click is followed by a fresh capture and replanning. If validation fails, no click is sent and the same step is replanned from a fresh screen. The JSON contract is `schemas/task_plan.schema.json`, version 1.1; the workflow session contract is version 1.1. Planning is limited to controls visible in one capture. If an action changes the visible UI, capture a fresh Screen Model and create a new plan; WAVE does not guess controls on future screens.

## Optional Groq vision

Configure `WAVE_ENABLE_GROQ=true`, `GROQ_API_KEY`, and `GROQ_MODEL` in `.env`. Choose a vision model currently available to your Groq account. Groq is called only when you ask a screen question. Screenshots sent for a question leave the computer; do not use this feature on confidential screens unless you intend to share that content with the provider.

## Tests

```powershell
python -m compileall -q run.py wave_app tests
python -m unittest discover -s tests -v
```

## Scope and limitations

WAVE remains observation-only. The task planner proposes actions but does not execute them. It does not click, type, launch applications, dismiss dialogs, or execute tasks. OCR accuracy depends on Tesseract installation, language data, display scaling and screen content. UI Automation cannot inspect every custom-rendered or protected interface. Windows may restrict capture of secure desktop surfaces. The overlay uses Windows capture exclusion where supported; if that API is unavailable, the overlay may appear in captured frames.


## Multi-screen workflow planning

Press Ctrl+Shift+P or choose **Plan a task (read-only)** from the tray. Enter the complete instruction, including the order of actions. WAVE plans the first action against the current Screen Model. It then asks you to perform that action manually. After you confirm that the screen has settled, WAVE requests a new capture and plans the next action against the fresh Screen Model, while retaining the original instruction and workflow progress.

This continues across application pages, dialogs and other visible UI transitions as long as the next target appears in the newly captured Screen Model. The manager records whether the semantic screen fingerprint changed, but still requires a newer capture even if the screen appears unchanged (for example, after typing into a field). If the next target is not yet visible, you can request another scan or cancel the workflow. Ambiguous targets remain blocked for safety.

The session state is saved to `diagnostics/latest_workflow.json`; the current step proposal is saved to `diagnostics/latest_task_plan.json`. Both can contain private on-screen text and task instructions. Review them before sharing.

**Important:** this is a planning and observation loop, not an action executor. WAVE does not click, type, submit forms or otherwise interact with applications. You perform each proposed action yourself and explicitly confirm it before WAVE captures and replans. Each subsequent step is grounded only in evidence from the fresh capture; WAVE does not assume what a future page will contain.


## Controlled action execution v1

WAVE's first executor supports only a single left-click at the centre of a directly observed, actionable target. This covers selecting a visible control and focusing a visible input. It does **not** type text, press keys, scroll, submit forms, or execute a batch.

For every step, WAVE displays the proposed target and offers **Approve and execute this click**, **I'll perform it manually**, or **Cancel workflow**. Approval applies only to that one click. Before sending it, WAVE checks that the capture is no more than five seconds old, the foreground window still matches the captured application, the target ID and label still match, the evidence IDs are present, the role matches the operation, and the click point is inside the captured screen. Inferred labels are not executable. After a successful click, WAVE records the result and requires a fresh capture before planning the next step.

This is deliberately a narrow first executor. Review each target and the application before approving. A click can still have consequences inside the target application; approval is not a guarantee that the application itself will behave as expected.
