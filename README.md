# Wave - AI Screen Crawler

Wave is a Windows-first desktop perception prototype. Phase 1 observes the desktop, draws a transparent scanning overlay, extracts visible text, inspects accessible Windows controls, and builds a structured Screen Graph. It can perform individually approved clicks, double-clicks, verified-field typing, allowlisted keyboard shortcuts and bounded scrolling.

## Capabilities

- Transparent, borderless, click-through overlay with a moving whirlpool scan visualization.
- Desktop capture using MSS and local image-change measurement using OpenCV.
- Two-pass local OCR using Tesseract: native-resolution sparse-text detection plus a 1.5x contrast-enhanced pass, with duplicate-line merging and up to 160 retained text regions.
- Optional Windows UI Automation through pywinauto, restricted to the foreground window to avoid background-window false targets.
- Raw Screen Graph plus a versioned normalized Screen Model (`wave.screen_model` v1.1).
- Goal-level task supervision: optional Gemini vision selects one next action from a fresh screen summary and exact visible-label inventory; WAVE grounds and approves that action locally before observing again. Local deterministic planning remains available for explicit commands.
- Optional Gemini vision questions, enabled only when explicitly configured.
- Console and rotating-file diagnostics.
- Global hotkeys and a system-tray menu.
- On-demand capture audit: save the latest captured image and matching Screen Graph using F10.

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

## Hotkeys

| Shortcut | Action |
|---|---|
| F8 | Pause / resume perception requests |
| F9 | Request an immediate scan (queued safely even if a scan is already running) |\n| Ctrl+Alt+F6 | Approve the pending action without switching focus to WAVE |\n| Ctrl+Alt+F7 | Mark the pending action as completed manually |\n| Ctrl+Shift+X | Stop the current workflow and cancel pending approval |
| F10 | Save latest screenshot and Screen Graph to `diagnostics/` |
| Ctrl + Shift + Space | Ask a question about the screen (Gemini required) |
| Ctrl + I | Run an instruction as a multi-screen workflow (PharmaRAG low-risk allowlist plus approval for other actions) |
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


## Task planning and controlled execution

Press Ctrl+I or choose **Plan a task / execute approved steps** from the system tray. Describe the outcome you want; you do not need to specify every click in advance. The configured supervisor proposes exactly one next action from the current screen summary and screenshot. WAVE maps the proposed wording to labels actually observed on screen, grounds the target locally against Screen Model v1.1, and asks for approval. After the action, WAVE captures a new screen and asks the supervisor what to do next. It does not build a long, fixed action list or predict future coordinates.

After the instruction dialog closes, WAVE waits for a screen capture that started afterwards before planning. Captures that began while the dialog was open are discarded, so the typed instruction and dialog do not become the target application's screen context. If a requested target is not detected, WAVE automatically takes up to two additional fresh scans. When Gemini is configured, it can then request one replacement action using the latest screen rather than repeatedly trying the same wording. Ambiguous or inferred targets still require user review.

Each proposed step has an operation-specific approval prompt. The prompt is non-modal and does not accept keyboard focus; Ctrl+Alt+F6 approves, Ctrl+Alt+F7 records manual completion and Ctrl+Shift+X stops the workflow. Escape is passed through to Chrome. Approval applies to one action only. The executor revalidates the capture age (maximum five seconds) and foreground-window title before sending input. Targeted actions also require the semantic role, directly observed label, original screen position and screen bounds to match. UI Automation element IDs may change between scans, so WAVE can re-identify the same control by exact label and nearby original position; it never uses label-only matching. Inferred labels are not executable. If validation fails, no new input is sent; WAVE captures again and replans the same step.

A click can target a visible UI Automation control, OCR text, or a non-actionable UI Automation text node. The matcher tolerates generic descriptor typos such as `buttton`. It does not require OCR confidence to cross a fixed threshold; instead, it requires directly observed text, valid coordinates and explicit approval. If multiple occurrences match, WAVE displays their labels, positions and roles so you can choose the intended occurrence. Text clicks are coordinate clicks, not proof that the text is a hyperlink. Focusing an input only places the cursor. WAVE can type exact user-supplied, single-line text into a directly observed input using the Windows Unicode keyboard-input API, send allowlisted keyboard shortcuts and perform bounded scrolling. Production typing uses Unicode scan-code events rather than depending on the active keyboard layout; the input click is followed by a short focus-settle delay. A successful SendInput call confirms that Windows accepted the keyboard events, not that the application committed the value. If typing still fails in a particular app, inspect the post-action screen and `logs/wave.log`. Typing is limited to 2,000 characters, inserts at the current caret, and does not clear existing field contents. Newlines and tabs must be sent as separate, explicitly approved key actions. It does not drag, submit forms or run unattended batches. Double-click is supported only for directly observed actionable controls, including folder/list items. Each action requires separate authorization, either through the narrow PharmaRAG policy or explicit approval, and is followed by a fresh screen capture.

The semantic goal supervisor optionally calls Gemini vision to choose one next action. It receives a compact screen summary, a bounded inventory of directly observed labels, the original goal and the completed-step history. WAVE reconciles paraphrased targets to the closest unambiguous visible label, then the deterministic local planner grounds the target against the current Screen Model; model-supplied coordinates and element IDs are never accepted. The local fallback is deterministic and offline. The task-plan contract is `schemas/task_plan.schema.json` v1.2; the workflow-session contract is `schemas/workflow_session.schema.json` v1.2. Workflow progress and execution results are saved to `diagnostics/latest_workflow.json`; the current step is saved to `diagnostics/latest_task_plan.json`. These files may contain private on-screen text and task instructions. Text values proposed for typing are redacted from workflow and task-plan diagnostic JSON; they remain in memory only until the approved action is executed.



## Goal-level task understanding

WAVE is designed around a goal, not a fixed list of mouse commands. When you submit a task with Ctrl+I, it captures the foreground screen and starts a one-step supervisor request in a background thread so the overlay remains responsive.

If Gemini is configured with a vision-capable model, WAVE sends the user's goal, the current screenshot, a compact Screen Model summary and an exact-label inventory to the supervisor. It asks for one semantic action only: click, double-click, type text, press an allowlisted key/chord, or scroll. For text or control targets, the model must copy a label from the visible inventory. If it paraphrases a label, WAVE attempts a conservative local reconciliation to an observed label; the deterministic planner still decides whether that label maps to a unique, directly observed target. It never accepts model coordinates or element IDs. After every confirmed or manually completed step, a fresh screen is captured and the supervisor reassesses the original goal and completed history. If the UI changed unexpectedly or a target is missing, WAVE can propose a different current-screen action rather than following an old outline.

Without Gemini configuration, WAVE falls back to the local deterministic parser. That fallback understands a smaller set of explicit commands and is not equivalent to natural-language task decomposition.

### Enable vision-based task decomposition

In your local `.env`, set:
```dotenv
WAVE_ENABLE_GEMINI=true
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL=gemini-3.8-flash
GEMINI_TIMEOUT_SECONDS=35
```
Use a Gemini model that supports image input and JSON response formatting in your account. WAVE does not choose or silently substitute a model. The same configuration also enables the existing screen-question feature. Screenshots and visible text are sent to Gemini only for user-initiated task supervision/replanning or screen questions; passive idle time does not trigger repeated screen scans; the worker captures once at startup and then waits for F9 or workflow-driven scan requests. Replanning occurs at workflow decision points, not on every background scan.

### Current approved action vocabulary

| Operation | What WAVE does |
|---|---|
| `click` | Clicks a directly observed control or visible text target |
| `double_click` | Sends two clicks to a directly observed actionable control |
| `type_text` | Revalidates a visible input, clicks it and types the exact supplied value |
| `press_key` | Sends an allowlisted navigation key or shortcut |
| `scroll` | Scrolls a bounded number of units in the foreground application |

Keyboard shortcuts are restricted to a small allowlist (for example Enter, Tab, Escape, Ctrl+L, Ctrl+A, Ctrl+C, Ctrl+V and Ctrl+Shift+N). Arbitrary shell commands, scripts, key combinations, file deletion, unattended batch execution and unapproved form submission are not supported. Actions outside the narrowly scoped PharmaRAG allowlist need explicit approval. Typing previews are shown in the approval prompt. The desktop provider types only into an input role verified by the current Screen Model, clicks it once to place the caret, and inserts the exact previewed value without clearing existing text. The CDP provider uses Playwright `fill`, which replaces the current field value; it is restricted to a grounded visible text input and the PharmaRAG question-field policy or explicit approval. Typed values are not written to diagnostic JSON, but avoid sending passwords or other secrets to Gemini because task screenshots and prompts are sent to the provider.

The action executor validates the fresh capture and foreground window before sending input. For target-based actions it also revalidates the exact visible label, role, evidence and original position. A successful input send does not prove that the application accepted it; check the resulting screen before approving the next step.

### Better text detection and supported click language

The OCR engine now checks the desktop image twice: once at native resolution and once after 1.5x enlargement and local contrast enhancement. It merges repeated line detections, lowers the minimum word-confidence cutoff, and retains up to 160 text regions. This improves the chance of finding small or faint labels, but OCR still cannot reliably read every custom-drawn, animated, tiny or protected interface.

The default `.env.example` uses:
```dotenv
WAVE_ENABLE_OCR=true
WAVE_ENABLE_WINDOWS_UI=true
WAVE_MAX_OCR_ITEMS=160
WAVE_OCR_LANGUAGE=eng
```
Keep Tesseract installed and make sure `TESSERACT_CMD` points to its executable. F9 requests a scan immediately; if a scan is in progress, the request remains queued and the next scan starts without the normal polling delay. Check `logs/wave.log` for the F9 request, both OCR passes, detected text-region count and UI Automation count. After the startup capture, perception is event-driven rather than polling every 1.2 seconds.

The planner understands `double-click DSP`, `click DSP twice`, `click two times on DSP`, and `open folder DSP`. Folder-open intent is planned as a double-click on an actionable, directly observed UI Automation item. WAVE asks for approval, re-captures after the approval dialog closes, verifies the same label and position, then sends two clicks. It does not infer a folder from OCR text alone.

## Optional Gemini vision

Configure `WAVE_ENABLE_GROQ=true`, `GROQ_API_KEY`, and `GROQ_MODEL` in `.env`. Choose a vision model currently available to your Gemini account. Gemini is called only for user-initiated screen questions or task supervision/replanning. Screenshots and visible screen text leave the computer for those requests; do not use this feature on confidential screens unless you intend to share that content with the provider.

Gemini HTTP 429 responses are retried up to two times using Retry-After or the provider's token/request reset headers. If the reset window is long, WAVE defers the request instead of blocking the desktop. A rate-limited response does not advance or mark a workflow step complete.

## Tests

```powershell
python -m compileall -q run.py wave_app tests
python -m unittest discover -s tests -v
```

## Scope and limitations

WAVE executes one explicitly approved action at a time: click, double-click, verified-input typing, allowlisted key press or bounded scroll. OCR text is not semantically verified as clickable. It does not drag-and-drop, submit forms or run unattended batches. A click can still trigger a consequential action inside the target application, so inspect the target and foreground app before approving. OCR accuracy depends on Tesseract installation, language data, display scaling and screen content. UI Automation cannot inspect every custom-rendered or protected interface. Windows may restrict capture of secure desktop surfaces. The overlay uses Windows capture exclusion where supported; if that API is unavailable, the overlay may appear in captured frames.

## Controlled action execution

WAVE's executor supports one explicitly approved left-click or double-click at the centre of a directly observed target. This can select a semantic UI control, click explicitly named visible text, or focus a visible input. When multiple same-label occurrences are present, WAVE asks you to select one before showing the approval dialog. OCR text is not guaranteed to be interactive; the approval dialog calls this out. It supports verified-input typing, allowlisted key presses and bounded scrolling. It does **not** submit forms or execute unattended batches. Double-clicks are supported for actionable controls.

For every step outside the low-risk PharmaRAG allowlist, WAVE displays the target and requires explicit approval. Before sending it, WAVE checks that the capture is no more than five seconds old, the foreground window still matches the captured application, the target's directly observed label, role and original position still identify the same control, and the click point is inside the captured screen. If UI Automation generated a different element ID, WAVE re-identifies the target by exact label and position rather than trusting the ID alone. Inferred labels are not executable. After a successful click, WAVE records the result and requires a fresh capture before planning the next step.

A click can have consequences inside the target application. Review the target and foreground application before approving.

### Approved-click handoff and target matching

After you approve an action, WAVE closes the approval dialog and waits for a new capture before executing. This matters because the modal approval dialog temporarily becomes the foreground window; validating the old capture while that dialog is active would incorrectly identify WAVE rather than the target application as foreground. The fresh capture is revalidated for capture age and foreground application; target-based actions are also checked for label, role, original position and screen bounds. If any check fails, WAVE sends no new input and replans the same step.

When the requested label exactly matches a visible target, exact matches take precedence over longer labels such as Sign In using Google. OCR and UI Automation records for the same exact-labelled, overlapping physical target are consolidated, with the semantic actionable control preferred. Separate controls at different positions remain ambiguous and require your selection.

The completion dialog reports how many approved mouse clicks WAVE actually sent and how many steps you completed manually. A sent click is not proof that the application accepted it or completed the intended operation.


### Gemini vision and task reasoning

Gemini is WAVE's primary cloud supervisor. It receives the current task, compact Screen Model, completed-action context and (when available) a resized JPEG screenshot. It returns one JSON action at a time. The local planner still reconciles labels against observed targets, the LangGraph grounding node checks the proposal, and the existing approval and ActionExecutor boundaries remain unchanged.

To configure Gemini:

1. Create a Gemini API key in [Google AI Studio](https://aistudio.google.com/apikey).
2. Copy `.env.example` to `.env`.
3. Set `GEMINI_API_KEY` to your key and keep the file private.
4. Leave `WAVE_ENABLE_GEMINI=true` and use `GEMINI_MODEL=gemini-3.8-flash` initially.
5. Install/update dependencies and restart WAVE.

The Gemini Developer API is called directly over HTTPS using the stable `generateContent` endpoint. This avoids adding a large client SDK dependency. The API key is sent in the `x-goog-api-key` header, not in the URL. Screenshots are bounded before upload. If a provider payload-size error occurs, WAVE retries once without the image while retaining the structured Screen Model. Short 429 waits are retried according to provider metadata; longer quota resets defer the workflow without sending an ungrounded action. No action is executed when supervision is rate-limited.

The old Groq environment variables remain in the sample configuration for migration compatibility. WAVE no longer uses Groq for task supervision or screen questions; if Gemini is not configured, task planning uses the local explicit-command parser.

### LangGraph task orchestration

WAVE uses LangGraph to coordinate each task-reasoning cycle. Its graph observes the current Screen Model, asks the Gemini supervisor (or local fallback) for one next action, grounds that proposal against the current screen, and gives the supervisor one recovery opportunity if the proposed target is not present. The graph emits a node trace that is retained in workflow diagnostics.

LangGraph does not click or type. The existing workflow manager still controls action sequencing, fresh-screen handoffs and cancellation. Every proposed action passes through local target validation and either the narrow local policy or explicit approval. The desktop ActionExecutor and browser provider are separate input boundaries. Install the updated dependencies with:

```powershell
python -m pip install -r requirements.txt
```

See [architecture.md](architecture.md) for the graph nodes, routing and safety boundaries.

### PharmaRAG in the existing Chrome window

WAVE can recognize PharmaRAG in the ordinary foreground Chrome window without an extension or second browser profile. When CDP is disconnected, the perception worker reads the Chrome address control through Windows UI Automation and understands the page through UIA, OCR and screenshots. When the user explicitly connects CDP, the browser provider adds visible DOM/accessibility observations and browser-native execution.

When PharmaRAG is recognized, the Screen Model includes a bounded application profile with query, source-review and knowledge-base upload guidance. The profile records known frontend HTML IDs for reference. The supervisor never receives executable selectors; the local browser adapter uses known IDs only inside its PharmaRAG skills. Every action must target a visible control, pass local grounding and be followed by a fresh capture. The narrow low-risk policy can authorize navigation, strategy selection, question-field entry and the bounded read-only `ask` skill when both the question and submit controls are visible. Generic submit clicks and all knowledge-base mutations still require explicit approval. The profile also reminds the supervisor that the admin page is manager-restricted, URL ingestion is separate from file/text ingestion, and publishing changes require explicit approval.

No PharmaRAG code or backend API is modified or called by this integration. Desktop fallback actions use Windows input; when CDP is connected, visible browser actions use Playwright against the existing Chrome session.

#### Temporary freshness override for testing

If a test run is blocked only because the Screen Model timestamp is older than the configured age limit, set this in your local, untracked `.env`:

```env
WAVE_SKIP_SCREEN_FRESHNESS_CHECKS=true
```

Restart WAVE after changing the setting. This skips only the planner/executor timestamp-age checks (including the future-timestamp check). It does **not** permit a missing or invalid capture timestamp, invent targets, bypass foreground-window verification, skip explicit action approval, or remove the fresh screen scan and re-grounding cycle after each action. Keep this override set to `false` or remove it after testing. A stale screen can still point to a control that has moved or disappeared, so use it only while deliberately testing a stable page.

### Semantic document regions

WAVE distinguishes application-window metadata from controls inside that window. On Windows, the application inventory includes the process executable and the window/client-area geometry. For a foreground process verified as `notepad.exe`, WAVE can label a `Notepad document canvas` when UI Automation does not expose a blank Edit/Document control. The region is derived from the Notepad client area with a top inset to avoid the command/tab area; an actual UIA editor takes precedence.

For `Type ... into Notepad`, WAVE activates Notepad first if needed, captures it again, then targets either the UIA `Editable text area` or the semantic `Notepad document canvas`. It asks for approval before the focus click and typing. A window title such as `Untitled - Notepad` is application context, never the typing target. If the same unresolved target is proposed again on an unchanged screen, WAVE stops rather than repeating the recovery cycle.

This app profile is intentionally limited to Notepad. It does not infer that an arbitrary blank rectangle in another application is editable. General visual region detection and segmentation are future work; they will still need to be grounded against application context and local validation.



## Event-driven scanning and PharmaRAG approval policy

WAVE performs one startup capture, then waits for explicit scan requests. F9 remains the manual refresh key. Task start, approval handoff, post-action verification, target recovery and screen-aware replanning request their own captures. OCR and UI Automation are not run continuously while the desktop is idle.

Chrome's page-level UIA `Document` node is retained as document text, not converted into an editable input. Only directly observed UIA `Edit` controls and the narrowly scoped Notepad canvas profile can become desktop typing targets. The default UIA traversal ceiling is now 1,500 elements and can be adjusted with `WAVE_MAX_UIA_ITEMS`.

PharmaRAG low-risk auto-approval is enabled by default but tightly scoped to the observed `pharmarag.vercel.app` host. It covers navigation to the Query/Knowledge Base sections, visible retrieval/reranking strategy controls and typing into the question field. Generic query-submit clicks, publishing, deletion, re-embedding, sign-out and all actions outside this exact allowlist still require explicit approval. The high-level read-only `ask` skill is eligible only when its question input and submit control are both grounded. Set `WAVE_AUTO_APPROVE_PHARMARAG_LOW_RISK=false` to disable the policy.


## Connect WAVE to your existing Chrome session

WAVE includes an opt-in Playwright/CDP browser provider. It attaches to the Chrome instance you already use; it does not launch a second browser, create a user-data directory or copy your Supabase session into another profile.

1. Update the repository with `git pull origin main`, then install dependencies with `pip install -r requirements.txt`.
2. In Chrome 144 or later, open `chrome://inspect/#remote-debugging` in your normal browser.
3. Enable **Allow remote debugging for this browser instance**.
4. With WAVE stopped, run `python -m wave_app.browser_probe` from the repository directory and approve Chrome's connection prompt. The probe prints tab titles and redacted URLs, then disconnects without closing Chrome.
5. Start WAVE and choose **Connect existing Chrome (CDP)** from its system-tray menu. Approve the connection prompt if Chrome asks again.
6. Press F9 while the PharmaRAG tab is foreground to capture its DOM and desktop observations together.

Remote debugging grants WAVE broad access to the connected browser session, including authenticated pages. Connect only when you intend to automate, and use **Disconnect Chrome (leave Chrome open)** when finished. Disconnecting stops WAVE's Playwright client without closing Chrome.

The browser provider adds visible DOM controls to the same Screen Model with `source=dom`, accessible names, roles, state and bounding boxes. It connects with Playwright's `no_defaults=True` option so it does not apply Playwright's default context overrides to your everyday Chrome session. Its XPath locators stay in the local adapter and are never sent to Gemini. Browser actions recheck the foreground window, current tab URL, unique visible label/role and enabled state immediately before execution. `fill` and native `select_option` verify the resulting input/selected option. Generic clicks report dispatch separately from a verified URL/DOM change. PharmaRAG query submission waits for the query result to become visible and the request trace ID to change before reporting completion.

Chrome's CDP connection grants powerful access to the authenticated browser session, including page contents and session state. Connect only from a trusted local WAVE process and disconnect when browser automation is finished. The desktop OCR/UIA provider remains available when CDP is disconnected or the foreground application is not Chrome.


## Workflow stop and hard step limit

Every workflow is capped at 30 actions, including actions introduced during screen-aware replanning. The overlay always displays `Ctrl+Shift+X STOP`; the same shortcut is registered globally. It cancels future workflow actions, closes the pending approval prompt and discards browser actions that have not yet been dispatched. An input event already being sent by Windows or Chrome cannot be interrupted mid-call. Start a new task after the cap or stop is reached.


Workflow diagnostics now retain a bounded, privacy-conscious trace of observations, decisions, authorizations and results in `diagnostics/latest_workflow.json`. The trace records screen timestamps, active window, element counts, roles, sources, selected target labels, operation outcomes and whether a postcondition was verified. It does not store typed field values.


The supervisor can request high-level `pharmarag_skill` actions for `go_to`, `set_strategies` and `ask` when the required DOM controls are visible. These resolve known PharmaRAG controls locally, verify exact implemented options and results, and do not bypass the manager-only Knowledge Base route. Navigation and strategy skills may use the narrow allowlist; `ask` is a read-only query and may use the narrow allowlist only when the visible question input and submit control are both grounded. The adapter also exposes `read_answer()` for read-only answer/source retrieval; the normal supervisor path reads those regions directly from the current Screen Model.
