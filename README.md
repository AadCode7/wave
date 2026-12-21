# Wave - AI Screen Crawler

Wave is a Windows-first desktop perception prototype. Phase 1 observes the desktop, draws a transparent scanning overlay, extracts visible text, inspects accessible Windows controls, and builds a structured Screen Graph. It can perform individually approved clicks, double-clicks, verified-field typing, allowlisted keyboard shortcuts and bounded scrolling.

## Capabilities

- Transparent, borderless, click-through overlay with a moving whirlpool scan visualization.
- Desktop capture using MSS and local image-change measurement using OpenCV.
- Two-pass local OCR using Tesseract: native-resolution sparse-text detection plus a 1.5x contrast-enhanced pass, with duplicate-line merging and up to 160 retained text regions.
- Optional Windows UI Automation through pywinauto, restricted to the foreground window to avoid background-window false targets.
- Raw Screen Graph plus a versioned normalized Screen Model (`wave.screen_model` v1.1).
- Goal-level task supervision: optional Gemini text reasoning selects one next action from task-relevant decoded screen labels, exact bounds and UI roles. No screenshot or image payload is sent to Gemini or Groq. WAVE grounds and approves each action locally before observing again.
- Optional text-only Gemini screen questions, enabled only when explicitly configured.
- Console and rotating-file diagnostics.
- A slightly transparent, right-side control panel for instructions, action approval, cancellation, rescan, pause/resume, screen questions, diagnostics and quit; a system-tray menu remains available.
- On-demand local capture audit: save the latest captured image and matching Screen Graph from the control panel. Images remain on the computer.

## Requirements

- Windows 10/11 recommended.
- Python 3.10 or newer (64-bit recommended).
- Tesseract OCR installed separately for OCR. Download: https://github.com/UB-Mannheim/tesseract/wiki
- A Gemini API key is optional.

## Setup

```powershell
git clone https://github.com/AadCode7/wave.git
cd wave

py -3.11 -m venv .venv
.venv\Scripts\activate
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

## Control panel

WAVE opens a slightly transparent panel on the right side of the desktop. Enter a task and choose **Understand task**. Each proposed action appears in the panel with its operation, target and screen position. Choose **Approve** to execute one action, **I'll do this step manually** to advance after performing it yourself, or **Cancel workflow** to stop. **Rescan now**, **Pause/Resume**, **Ask WAVE**, **Save local diagnostics** and **Quit WAVE** replace the previous global hotkeys. The panel accepts keyboard input when you use it. WAVE temporarily hides it before a screen capture or approved action, then restores it without activating it, so the target application remains the foreground context.

The local diagnostic audit writes `diagnostics/latest_capture.png`, `diagnostics/latest_screen_graph.json` and `diagnostics/latest_screen_model.json`. These files may contain private on-screen content and stay local unless you choose to share them.

## Understanding capture and recognition

There are three separate stages:

1. **Capture:** MSS obtains a desktop image. Successful `SCAN #...` entries with dimensions and elapsed time confirm that the capture call returned an image.
2. **Recognition:** Windows UI Automation and OCR turn the image/window into elements with text and bounding boxes. Look for `Windows UI Automation: N controls detected` and `OCR complete: N text regions detected`.
3. **Visual verification:** Use **Save local diagnostics** in the control panel. Open the saved PNG and JSON. The PNG should match the desktop (excluding the overlay where Windows capture exclusion works). The raw graph contains extracted observations. The screen model adds canonical elements, evidence links, normalized coordinates, role counts and cautious label-to-input relationships marked as inferred. Compare a few coordinates with visible buttons or text. A high element count alone does not prove accuracy.

The normalized Screen Model is deterministic and local. Its concise `interpretation` section classifies the screen, lists the most relevant actionable controls, summarizes visible text and records uncertainties. Full evidence remains in `elements`. Its formal JSON Schema is maintained at `schemas/screen_model.schema.json`. It does not call an LLM. OCR/UIA evidence is retained, likely OCR/UIA duplicates are combined into one canonical element with both evidence records, and spatial label relationships are marked as inferred. The model schema is versioned (`wave.screen_model`, version `1.1`).

The overlay whirlpool is a visual representation of traversal priority, not a separate sensor and not proof that a region has been semantically understood. The current ordering prioritises clickable UIA controls, then other UIA controls and OCR text. It is a prioritised visual sweep, not a learned estimate of actual user frequency.

## Logging

`logs/wave.log` is capped at approximately 2 MB. When it reaches the limit, the active file is overwritten and logging starts again. No numbered backup logs are retained. Console output continues independently.


## Task planning and controlled execution

Enter a goal in the right-side control panel and choose **Understand task**. Describe the outcome you want; you do not need to specify every click in advance. The configured supervisor proposes exactly one next action from task-relevant decoded screen text, UI roles and exact element bounds. No screenshot is attached. WAVE maps the proposed wording to labels actually observed on screen, grounds the target locally against Screen Model v1.1, and asks for approval. After the action, WAVE captures a new screen and asks the supervisor what to do next. It does not build a long, fixed action list or predict future coordinates.

After you submit the instruction in the panel, WAVE waits for a screen capture that started afterwards before planning. Captures that began before the instruction was submitted are discarded, so the panel does not become the target application's screen context. If a requested target is not detected, WAVE automatically takes up to two additional fresh scans. When Gemini is configured, it can then request one replacement action using the latest screen rather than repeatedly trying the same wording. Ambiguous or inferred targets still require user review.

Each proposed step appears in the control panel with an operation-specific approval button. Approval applies to one action only. Capture timestamp freshness checks are currently disabled. The executor does not require the target application to be the foreground window; it works from the desktop-wide capture. Targeted actions still require the semantic role, directly observed label, original screen position and screen bounds to match. UI Automation element IDs may change between scans, so WAVE can re-identify the same control by exact label and nearby original position; it never uses label-only matching. Inferred labels are not executable. If validation fails, no new input is sent; WAVE captures again and replans the same step.

A click can target a visible UI Automation control, OCR text, or a non-actionable UI Automation text node. The matcher tolerates generic descriptor typos such as `buttton`. It does not require OCR confidence to cross a fixed threshold; instead, it requires directly observed text, valid coordinates and explicit approval. If multiple occurrences match, WAVE displays their labels, positions and roles so you can choose the intended occurrence. Text clicks are coordinate clicks, not proof that the text is a hyperlink. Focusing an input only places the cursor. WAVE can type exact user-supplied, single-line text into a directly observed input using the Windows Unicode keyboard-input API, send explicitly requested allowlisted keyboard shortcuts and perform bounded scrolling at the current mouse pointer location. Production typing uses Unicode scan-code events rather than depending on the active keyboard layout; the input click is followed by a short focus-settle delay. A successful SendInput call confirms that Windows accepted the keyboard events, not that the application committed the value. If typing still fails in a particular app, inspect the post-action screen and `logs/wave.log`. Typing is limited to 2,000 characters, inserts at the current caret, and does not clear existing field contents. Newlines and tabs must be sent as separate, explicitly approved key actions. It does not drag, submit forms or run unattended batches. Double-click is supported only for directly observed actionable controls, including folder/list items. Each action requires separate approval and is followed by another screen scan.

The semantic goal supervisor optionally calls Gemini text reasoning to choose one next action. It receives a compact screen summary, a bounded inventory of directly observed labels, the original goal and the completed-step history. WAVE reconciles paraphrased targets to the closest unambiguous visible label, then the deterministic local planner grounds the target against the current Screen Model; model-supplied coordinates and element IDs are never accepted. The local fallback is deterministic and offline. The task-plan contract is `schemas/task_plan.schema.json` v1.2; the workflow-session contract is `schemas/workflow_session.schema.json` v1.2. Workflow progress and execution results are saved to `diagnostics/latest_workflow.json`; the current step is saved to `diagnostics/latest_task_plan.json`. These files may contain private on-screen text and task instructions. Text values proposed for typing are redacted from workflow and task-plan diagnostic JSON; they remain in memory only until the approved action is executed.



## Goal-level task understanding

WAVE is designed around a goal, not a fixed list of mouse commands. When you submit a task through the control panel, WAVE captures the foreground screen and starts a one-step supervisor request in a background thread so the overlay remains responsive.

If Gemini is configured, WAVE sends the user's goal and a compact text-only Screen Model summary containing task-relevant labels, UI roles, actionable flags and exact x/y/width/height bounds. It never sends screenshots or other image data. It asks for one semantic action only: click, double-click, type text, press an allowlisted key/chord, or scroll. For text or control targets, the model must copy a label from the visible inventory. If it paraphrases a label, WAVE attempts a conservative local reconciliation to an observed label; the deterministic planner still decides whether that label maps to a unique, directly observed target. It never accepts model coordinates or element IDs. After every confirmed or manually completed step, WAVE scans the screen again and the supervisor reassesses the original goal and completed history. Capture timestamp freshness is not enforced. If the UI changed unexpectedly or a target is missing, WAVE can propose a different current-screen action rather than following an old outline.

Without Gemini configuration, WAVE falls back to the local deterministic parser. That fallback understands a smaller set of explicit commands and is not equivalent to natural-language task decomposition.

### Enable text-based task decomposition

In your local `.env`, set:
```dotenv
WAVE_ENABLE_GEMINI=true
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL=gemini-3.8-flash
GEMINI_TIMEOUT_SECONDS=35
```
Use a Gemini model that supports text input and JSON response formatting. WAVE sends only task-relevant decoded labels, UI roles, actionable flags and exact element bounds. No screenshot, JPEG, PNG or other image data is sent. Ordinary background monitoring remains local.

### Current approved action vocabulary

| Operation | What WAVE does |
|---|---|
| `click` | Clicks a directly observed control or visible text target |
| `double_click` | Sends two clicks to a directly observed actionable control |
| `type_text` | Revalidates a visible input, clicks it and types the exact supplied value |
| `press_key` | Sends an allowlisted navigation key or shortcut |
| `scroll` | Scrolls a bounded number of units under the current mouse pointer |

Keyboard shortcuts are restricted to a small allowlist (for example Enter, Tab, Escape, Ctrl+L, Ctrl+A, Ctrl+C, Ctrl+V and Ctrl+Shift+N). Arbitrary shell commands, scripts, key combinations, file deletion, unattended batch execution and form submission are not supported. Every action needs its own approval. Typing previews are shown in the control panel. WAVE types only into an input role verified by the current Screen Model, clicks it once to place the caret, and types the exact previewed value. Existing text is not selected or replaced automatically. Typed values are not written to diagnostic JSON. Avoid entering passwords or other secrets into WAVE instructions.

The action executor validates the supplied screen model and foreground window before sending input; timestamp freshness is disabled. For target-based actions it also revalidates the exact visible label, role, evidence and original position. A successful input send does not prove that the application accepted it; check the resulting screen before approving the next step.

### Better text detection and supported click language

The OCR engine now checks the desktop image twice: once at native resolution and once after 1.5x enlargement and local contrast enhancement. It merges repeated line detections, lowers the minimum word-confidence cutoff, and retains up to 160 text regions. This improves the chance of finding small or faint labels, but OCR still cannot reliably read every custom-drawn, animated, tiny or protected interface.

The default `.env.example` uses:
```dotenv
WAVE_ENABLE_OCR=true
WAVE_ENABLE_WINDOWS_UI=true
WAVE_MAX_OCR_ITEMS=160
WAVE_OCR_LANGUAGE=eng
```
Keep Tesseract installed and make sure `TESSERACT_CMD` points to its executable. The panel's **Rescan now** button requests a scan immediately; if a scan is in progress, the request remains queued and the next scan starts without the normal polling delay. Check `logs/wave.log` for the panel rescan request, both OCR passes, detected text-region count and UI Automation count.

The planner understands `double-click DSP`, `click DSP twice`, `click twice on DSP`, `click two times on DSP`, and `open folder DSP`. Folder-open intent is planned as a double-click on a directly observed exact OCR text region or actionable UI Automation item. OCR supplies a coordinate hitbox, not proof that the text is semantically a folder. WAVE asks for approval, re-captures after the control panel closes, verifies the same label and position, then sends two clicks.

## Optional Gemini text reasoning

Groq screen interpretation, if enabled, also receives decoded screen text and positions only. Neither provider receives screenshot or image payloads.

Gemini HTTP 429 responses are retried up to two times using Retry-After or the provider's token/request reset headers. If the reset window is long, WAVE defers the request instead of blocking the desktop. A rate-limited response does not advance or mark a workflow step complete.

## Tests

```powershell
python -m compileall -q run.py wave_app tests
python -m unittest discover -s tests -v
```

## Scope and limitations

WAVE executes one explicitly approved action at a time: click, double-click, verified-input typing, allowlisted key press or bounded scroll. OCR text is not semantically verified as clickable. It does not drag-and-drop, submit forms or run unattended batches. A click can still trigger a consequential action inside the target application, so inspect the target and foreground app before approving. OCR accuracy depends on Tesseract installation, language data, display scaling and screen content. UI Automation cannot inspect every custom-rendered or protected interface. Windows may restrict capture of secure desktop surfaces. The overlay uses Windows capture exclusion where supported; if that API is unavailable, the overlay may appear in captured frames.

## Controlled action execution

WAVE's executor supports one explicitly approved left-click or double-click at the centre of a directly observed target. This can select a semantic UI control, click explicitly named visible text, or focus a visible input. When multiple same-label occurrences are present, WAVE asks you to select one before showing the control panel. OCR text is not guaranteed to be interactive; the control panel calls this out. It supports verified-input typing, allowlisted key presses and bounded scrolling. It does **not** submit forms or execute unattended batches. Double-clicks are supported for actionable controls.

For every step, WAVE displays the target and requires explicit approval. Capture timestamp freshness is disabled. Before sending input, WAVE checks that the foreground window still matches the captured application, the target's directly observed label, role and original position still identify the same control, and the click point is inside the captured screen. If UI Automation generated a different element ID, WAVE re-identifies the target by exact label and position rather than trusting the ID alone. Inferred labels are not executable. After a successful click, WAVE records the result and requires a fresh capture before planning the next step.

A click can have consequences inside the target application. Review the target and foreground application before approving.

### Approved-click handoff and target matching

After you approve an action, WAVE closes the control panel and requests another scan before executing. This matters because the control panel does not take foreground focus; validating the old capture while that dialog is active would incorrectly identify WAVE rather than the target application as foreground. The resulting screen model is revalidated for foreground application; target-based actions are also checked for label, role, original position and screen bounds. If any check fails, WAVE sends no new input and replans the same step.

When the requested label exactly matches a visible target, exact matches take precedence over longer labels such as Sign In using Google. OCR and UI Automation records for the same exact-labelled, overlapping physical target are consolidated, with the semantic actionable control preferred. Separate controls at different positions remain ambiguous and require your selection.

The completion dialog reports how many approved mouse clicks WAVE actually sent and how many steps you completed manually. A sent click is not proof that the application accepted it or completed the intended operation.


### Gemini text reasoning and task supervision

Gemini is WAVE's primary cloud supervisor. It receives the current task, compact Screen Model and completed-action context as text only. It does not receive screenshots or image data. It returns one JSON action at a time. The local planner still reconciles labels against observed targets, the LangGraph grounding node checks the proposal, and the existing approval and ActionExecutor boundaries remain unchanged.

To configure Gemini:

1. Create a Gemini API key in [Google AI Studio](https://aistudio.google.com/apikey).
2. Copy `.env.example` to `.env`.
3. Set `GEMINI_API_KEY` to your key and keep the file private.
4. Leave `WAVE_ENABLE_GEMINI=true` and use `GEMINI_MODEL=gemini-3.8-flash` initially.
5. Install/update dependencies and restart WAVE.

The Gemini Developer API is called directly over HTTPS using the stable `generateContent` endpoint. This avoids adding a large client SDK dependency. The API key is sent in the `x-goog-api-key` header, not in the URL. Requests contain structured text only; no screenshots are encoded or uploaded. Short 429 waits are retried according to provider metadata; longer quota resets defer the workflow without sending an ungrounded action.

The old Groq environment variables remain in the sample configuration for migration compatibility. WAVE no longer uses Groq for task supervision or screen questions; if Gemini is not configured, task planning uses the local explicit-command parser.

### LangGraph task orchestration

WAVE uses LangGraph to coordinate each task-reasoning cycle. Its graph observes the current Screen Model, asks the Gemini supervisor (or local fallback) for one next action, grounds that proposal against the current screen, and gives the supervisor one recovery opportunity if the proposed target is not present. The graph emits a node trace that is retained in workflow diagnostics.

LangGraph does not click or type. The existing workflow manager still controls action sequencing, fresh-screen handoffs and cancellation. Every proposed action passes through local target validation and explicit approval before the sole ActionExecutor can send input. Install the updated dependencies with:

```powershell
python -m pip install -r requirements.txt
```

See [architecture.md](architecture.md) for the graph nodes, routing and safety boundaries.

### Semantic document regions

WAVE distinguishes application-window metadata from controls inside that window. On Windows, the application inventory includes the process executable and the window/client-area geometry. For a foreground process verified as `notepad.exe`, WAVE can label a `Notepad document canvas` when UI Automation does not expose a blank Edit/Document control. The region is derived from the Notepad client area with a top inset to avoid the command/tab area; an actual UIA editor takes precedence.

For `Type ... into Notepad`, WAVE does not activate or foreground Notepad. It targets a directly observed UIA `Editable text area` or the verified semantic `Notepad document canvas` when available in the current desktop capture. It asks for approval before the focus click and typing. A window title such as `Untitled - Notepad` is application context, never the typing target. If the same unresolved target is proposed again on an unchanged screen, WAVE stops rather than repeating the recovery cycle.

This app profile is intentionally limited to Notepad. It does not infer that an arbitrary blank rectangle in another application is editable. General visual region detection and segmentation are future work; they will still need to be grounded against application context and local validation.



## Screen timestamp policy

WAVE does not reject a Screen Model because its capture timestamp is old, missing, or in the future. Capture timestamps are diagnostic metadata only. The planner and LangGraph observer accept the supplied Screen Model without a timestamp-age check. Planning and execution still use the model's observed elements, target evidence, bounds, foreground validation, and explicit per-action approval. This policy does not make an old screen accurate; it means WAVE uses the supplied observations without imposing a time limit.


## Text entry and double-click execution

Typing now has its own LangGraph Text Entry Worker. It accepts only directly evidenced editable inputs and passes the exact text to the existing approval-controlled executor. Double-clicks are dispatched as two distinct clicks with a 100 ms interval rather than one backend-specific count=2 call.


## Desktop-wide perception foundation

WAVE now reads UI Automation controls from all visible top-level Windows windows that intersect the captured desktop, rather than limiting UIA to the foreground window. Minimized and off-screen windows are skipped, controls are clipped to desktop bounds, and each UIA observation retains its source window title and process name. The foreground title remains context metadata, not a prerequisite for pointer or typing actions.

Tesseract remains the local text-position reader. The default OCR observation budget is increased to 500 text regions. OCR text is now a valid coordinate target for click, double-click and right-click requests when the requested label uniquely resolves. This does not claim that OCR text is semantically clickable; it means WAVE can click the observed text location.

This phase adds optional local browser DOM access through CDP; image-based visual control recognition is still deferred. Without CDP configured, the browser path continues to use Windows UI Automation and OCR.


## Keyboard worker and pointer-position scrolling

Explicit key commands such as Press Enter, Press Ctrl+L and Press Ctrl+A are routed through a dedicated Keyboard Worker. The worker compares the requested chord with the supervisor proposal and the ActionExecutor allowlist. It rejects implicit key presses and key substitutions. The workflow manager still presents one action for approval before the executor sends the key.

Scrolling now occurs at the current mouse pointer location instead of moving the pointer to the centre of the screen. Move the pointer over the pane you want to scroll, then ask WAVE to scroll up, down, left or right. Scroll amounts remain bounded to 1-8 wheel units. If the pointer is outside the captured screen or cannot be read, WAVE uses the screen centre as a fallback.

Typing remains restricted to directly observed editable controls and the verified Notepad canvas profile. It is not inferred from OCR text alone. Each typing action still requires approval, uses the exact text supplied by the user, and is followed by a new screen observation.

## Screen Graph, Explorer Agent, Windows tools and local task memory

WAVE's Screen Model now emits a separate `screen_graph` (schema 1.0) with application-window nodes, observed UI control nodes, source-window edges, OCR/UIA evidence and spatial containment edges. Spatial relationships are marked as inferred and must not be treated as proof of clickability. The main Screen Model schema is now 1.2; the supervisor accepts both 1.1 and 1.2 during migration.

The full Windows UI Automation tree is enabled on Windows and throttled by `WAVE_FULL_UIA_EVERY_N_SCANS` (default 4) to limit scan overhead. The foreground editable-control probe continues every scan. This reads controls from visible windows and provides a richer hierarchy than OCR alone, but UIA provider quality varies by application. It is bounded to the existing 30-window / 500-controls-per-window / 1,500-controls-per-scan limits.

A deterministic File Explorer Agent handles a narrow set of explicit file commands before model supervision: open known folders, list directory contents, search names, create folders, copy files and move files. Its actions are routed through the regular WAVE approval card and ActionExecutor. Native filesystem operations avoid coordinate guessing. Copy/move/create refuse to overwrite existing destinations; deletion and arbitrary shell execution are not exposed.

The native Windows tools live in `wave_app/windows_tools.py` and dispatch only registered IDs. They never accept shell strings or model-generated Python code. Tool results are structured and followed by a screen capture. The current registry includes directory listing, filename search, folder creation, file copy/move, open path and visible-window listing.

An optional local Chrome DevTools Protocol adapter in `wave_app/browser_access.py` reads visible DOM labels, roles, input semantics and bounding rectangles from a locally enabled Chrome endpoint. It is disabled by default (`WAVE_BROWSER_CDP_PORT=0`) and does not send page data or screenshots to cloud APIs. To enable it, launch Chrome with `--remote-debugging-port=9222` and set the port in `.env`. This may require a separate Chrome launch/profile depending on Chrome's security settings; ordinary Chrome continues to work through OCR and Windows UI Automation without CDP.

Local task memory stores successful goals and sanitized strategy metadata in `data/task_memory.sqlite3`. It intentionally omits typed text, screenshots and raw tool arguments. Similar prior strategies are supplied to the supervisor as advisory context only; all targets must be grounded against the current screen. Memory is local, and task completion remains controlled by the current workflow.

Install dependencies with `pip install -r requirements.txt`. Run regression tests with `python -m unittest discover -s tests -v`. Windows-specific live UI behavior still needs a manual run on Windows; unit tests use mocks/temp directories where possible.
