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
  │     └── right-side control panel
  └── PerceptionWorker (QThread)
        └── PerceptionEngine
              ├── MSS desktop capture
              ├── OpenCV change measurement
              ├── pywinauto UI Automation (optional, Windows)
              ├── Tesseract OCR (native + enhanced image passes)
              └── ScreenSnapshot / ScreenElement
                         └── overlay update

User question -> GeminiInterpreter -> Gemini vision API (optional)
User goal -> local screen summary + exact-label inventory -> one-step Goal Supervisor -> local target grounding -> per-action approval -> ActionExecutor -> fresh screen -> Goal Supervisor
```

## Responsibilities

- `config.py`: environment parsing and safe configuration summary. API keys are never logged.
- `perception.py`: capture, local change detection, OCR and Windows UI inspection.
- `screen_graph.py`: raw, typed and serializable OCR/UIA observations.
- `screen_model.py`: deterministic normalization, duplicate-evidence consolidation, normalized coordinates, actionable control classification, concise screen interpretation and explicitly marked spatial inferences.
- `overlay.py`: visual-only rendering, tray controls and question dialog.
- `gemini_client.py`: explicit, opt-in screen Q&A.
- `task_interpreter.py`: optional Gemini vision supervisor that proposes one semantic next action from the current screen and exact visible-label inventory; no model-supplied coordinates or element IDs.
- `gemini_http.py`: shared Gemini request construction, explicit User-Agent and bounded 429 retry/defer handling.
- `control_panel.py`: persistent right-side desktop controls, task submission, action approval, cancellation, immediate scan, pause/resume, screen questions, local diagnostics and quit.
- `logging_setup.py`: console and rotating-file logs.

## Threading

Screen capture/OCR/UI Automation run in a QThread, separate from the Qt rendering loop. UI Automation supplements OCR by enumerating visible top-level windows across the captured desktop; minimized and off-screen windows are excluded, and duplicate physical controls are consolidated. Gemini requests run in a daemon worker thread so the overlay remains responsive. Worker-to-GUI updates use Qt signals.

## Safety boundary

Screen contents are untrusted input. Gemini is opt-in and only invoked after a user starts a task or asks a screen question. Cloud models receive task-relevant decoded text, UI roles, actionable flags and exact bounds only; screenshots and image payloads are never sent to Gemini or Groq. The controlled executor supports one explicitly approved click, double-click, right-click, verified-field text entry, allowlisted key chord, or bounded scroll at a time.

## Known constraints

- MSS captures the virtual desktop; coordinates are desktop coordinates.
- Tesseract is a separate system installation and is not installed by pip.
- UI Automation is Windows-only and does not expose every custom-rendered interface.
- Windows capture exclusion is best-effort and depends on OS support.
- The right-side control panel is a separate non-activating tool window. Windows capture exclusion is applied to both the visual overlay and the panel.


## Read-only Task Planner v1.1

The planner parses an instruction into ordered action phrases, then matches each action against actionable elements in the current Screen Model v1.1. Explicit click requests can target directly observed OCR text or non-actionable UI Automation text nodes without a fixed OCR confidence cutoff; these targets are flagged as not semantically verified clickable. Generic UI descriptors are ignored during matching, including common near-miss spellings. If multiple same-label occurrences remain plausible, the UI asks the user to choose one. Each step contains the operation, target element ID, target label, evidence IDs, copied bounds, and a dependency on the previous step. Candidate matches are retained for review. An unresolved or ambiguous action stops planning; any earlier grounded steps remain visible as an incomplete prefix. Explicit positional qualifiers such as `top`, `bottom`, `left` and `right` can disambiguate otherwise equivalent labels using their observed bounding-box positions. The output contract is `schemas/task_plan.schema.json`.

Planning is deterministic local Python with no network dependency. It cannot grant approval or execute actions. The GUI exposes the planner through Ctrl+I and the system tray; each plan is saved to `diagnostics/latest_task_plan.json`.

The planner is deliberately single-step and current-screen grounded. It does not predict future screens. The workflow manager retains the original instruction and replans each next action from a fresh Screen Model after the user performs or explicitly approves the current step.


## Screen Transition Manager v1.0

`workflow_manager.py` retains the original instruction, parses its ordered action phrases once, and plans only the next action against the latest Screen Model. After the user manually performs and confirms a step, or WAVE reports one successfully approved click, the manager advances on the next completed scan event without comparing capture timestamps. It fingerprints the semantic screen evidence to record whether a screen change was detected, then replans the next action from the new model. Missing targets can be retried after another scan; ambiguous targets remain blocked until the user chooses one of the visible candidates or cancels.

The overlay starts a workflow on the next completed scan event after the user submits the instruction; timestamp ordering is not checked. It hides the focusable control panel before requesting that capture, then restores the panel with show-without-activation. A missing target triggers up to two bounded automatic fresh scans before the workflow becomes blocked and asks the user to retry or cancel. The manager is a state machine (`awaiting_user_action`, `awaiting_fresh_scan`, `blocked`, `completed`, `cancelled`). It persists `diagnostics/latest_workflow.json` and the current step to `diagnostics/latest_task_plan.json`. The manager itself performs no desktop I/O. It records whether each step was completed manually or by the separate, narrowly scoped action executor.


## Controlled Action Executor v1.0

`action_executor.py` is a narrow desktop I/O boundary. It accepts a single workflow step and its current Screen Model, but refuses to act unless the GUI has supplied explicit approval. It validates the schema version, target role, direct label evidence, original screen position and screen bounds. Foreground-window identity is diagnostic context and does not gate desktop-wide coordinate actions. UI Automation IDs and evidence IDs can be regenerated when traversal order changes; the executor therefore re-identifies a control using its exact observed label and proximity to its planned position. Label-only fallback is prohibited, and ambiguous revalidation fails closed. The text-target path accepts exact direct OCR/UIA evidence without a fixed confidence cutoff and does not claim the text is a hyperlink. Multiple matches must be resolved by an explicit user selection. Only then does it send the approved click gesture, verified-input text, allowlisted key chord or bounded scroll through pynput.

The executor has no planner, language model, or workflow loop. It can type an exact supplied value into a directly observed, actionable Screen Model input, send allowlisted key chords, perform bounded scrolling and send a double-click when the plan identifies a directly observed actionable item. Text entry is single-line, capped at 2,000 characters, inserts at the current caret and does not clear existing field contents. The executor validates the target, value and approval before moving the pointer; it clicks the input once, waits briefly for focus to settle, and dispatches Unicode through the Windows SendInput API (test-injected keyboard controllers remain supported). It reports that focus was requested, not verified. Windows accepting keyboard events is not proof that the application committed the value. It cannot submit forms or execute unattended batches. The workflow manager records that text was sent and records its character count, not its contents. Workflow and task-plan diagnostic JSON redact typed values. The manager advances when the next scan event arrives, without timestamp comparison. Failed validation requests a fresh capture and replans the same action without marking it complete.

## Approved-click handoff and matching safeguards

The control panel can receive keyboard focus while the user enters instructions or approves a step. Before executing, WAVE hides the panel, requests another scan, and invokes the executor against the resulting Screen Model. Capture timestamp ordering is not checked. After the capture, the panel is restored without activating it. The executor verifies the exact label, role, original position, evidence and screen bounds. A failed check sends no input and returns the same step for revalidation.

Target matching gives priority to an exact normalized target-label match over broader labels containing extra qualifiers. For example, Click on Sign In selects an exact Sign In label ahead of Sign In using Google. Candidate deduplication also recognizes an OCR text region and a UI Automation control as one physical target when their normalized labels match and their hitboxes substantially overlap. The actionable semantic control is preferred. Separate same-label controls at distinct positions remain ambiguous.

Workflow completion reports the recorded execution provenance: approved clicks sent by WAVE versus steps the user confirmed manually. A successful mouse-send result does not establish that the application accepted the click or completed the requested business operation.


## OCR coverage and explicit click gestures

The perception worker runs two bounded Tesseract passes per frame: native-resolution sparse-text OCR and a 1.5x enlarged CLAHE-enhanced pass. Word boxes are mapped back to desktop coordinates, line regions are grouped, duplicate lines are merged by normalized text and geometric overlap, and the highest-confidence regions are retained up to the configured limit. This trades additional CPU time for better coverage of small and low-contrast text. It cannot guarantee recognition of text rendered outside standard accessibility/OCR paths.

F9 uses a thread-safe event rather than a shared boolean. A request made during an active scan remains pending; the worker starts the next scan immediately instead of waiting for the ordinary capture interval.

The planner maps `double-click`, `click NAME twice`, `click twice on NAME`, and `click two times on NAME` to a `double_click` operation. `open folder NAME` is interpreted as a double-click request against a directly observed actionable UI Automation item named NAME. The workflow manager preserves this operation while rebuilding each step from a fresh screen. The executor still requires per-action approval and revalidates the target after the panel is hidden.


## Screen-aware one-step supervision

`task_interpreter.py` optionally calls Gemini's text-only `generateContent` endpoint in a background thread. Each request includes the original goal, completed-step history, a compact Screen Model summary and a bounded inventory of directly observed labels with exact bounds. The system prompt treats screen content as untrusted data and requests exactly one next action using a fixed vocabulary.

The workflow is now a repeated observe-decide-ground-approve-act-observe loop. It does not depend on a precomputed future action list. After every manually confirmed or successfully executed action, WAVE waits for a fresh capture and asks the supervisor to reassess the original goal against the current screen. If a target is missing after bounded rescans, WAVE can ask for one replacement action against that screen. If the model says the goal is complete, the UI reports this as a screen-based assessment for the user to verify. The executor remains separate from the supervisor and cannot act without per-action approval.

The local deterministic parser remains an offline fallback for explicit action phrases and preserves their parsed sequence. It is not equivalent to broad natural-language understanding. `gemini_http.py` respects Gemini's Retry-After and token/request reset headers, retries short 429 windows at most twice and defers longer windows rather than blocking the desktop worker.

## LangGraph direction

A LangGraph migration is a sensible next architectural step if WAVE's state transitions, retry paths and outcome verification continue to grow. The intended graph should keep observation and target grounding local, use one supervisor node to choose the next action, and delegate narrowly scoped skills (navigation, form interaction, file operations) as worker nodes or tools. Every worker should return a proposal; only the existing validated executor should send input after user approval. The graph should run on meaningful workflow events, not every 1.2-second background scan, to avoid unnecessary model calls and 429s. The current explicit state manager keeps the dependency footprint small while this one-step contract is validated.

The executor supports:
- `type_text`: click and type an exact supplied value into a freshly revalidated input element
- `press_key`: send a key or chord from a strict allowlist
- `scroll`: bounded scrolling in the foreground application
- existing `select_control`, `double_click` and `click_text` actions

Every action requires explicit approval. Foreground-window identity is checked for all actions; capture timestamp age is not checked. Targeted actions additionally require exact direct evidence, role, label and position. A `type_text` action must resolve to an input role, never merely a button or other interactive control. It clicks that verified input once before typing. Single-click and double-click actions use the centre of the revalidated hitbox and report the actual number of mouse clicks sent. Key-only and scroll actions do not invent a screen target; they are still gated by a valid Screen Model and explicit approval. The executor reports that input was sent, not that the application accepted it.

 
## Application context versus screen controls

The Screen Model now carries two separate representations: (1) the foreground window's observed UIA/OCR elements, which may be grounded as interaction targets, and (2) a bounded inventory of visible top-level application windows, which provides context only. Window records contain title, process ID, visibility, minimized state and foreground status. They do not expose HWND values to the supervisor and are never valid click targets.

Perception retains empty UI Automation Edit controls and keyboard-focusable Document controls. This matters for blank documents: a new Notepad editing surface may have no OCR text, but UI Automation can still expose an editable control and its bounds. The supervisor prompt and local action normalizer explicitly reject attempts to use an application title as a control label.

Application activation is a separate approved operation. The supervisor can propose activate_window only for an exact title in the observed application inventory. The executor resolves a unique visible top-level window, restores it if minimized, requests foreground focus and verifies the actual foreground title. It sends no text or click. The workflow then requires a fresh capture before any control is selected. If Windows refuses foreground activation or duplicate titles make the target ambiguous, the operation fails closed.

A blank UIA Edit control is represented as an Editable text area target based on its directly observed control type, not OCR text or a guessed spatial label. The executor accepts this semantic target only for an actionable Edit-role element with UIA evidence and valid bounds.


## LangGraph supervisor and worker orchestration

Task reasoning is coordinated by `wave_app/agent_graph.py`, a LangGraph StateGraph. Each invocation receives the original user goal, the latest Screen Model, completed-step history and any prior proposal. The graph runs these nodes:

1. `observe`: reject missing or malformed screen observations before asking a model to reason.
2. `supervisor`: call the existing Gemini vision supervisor or deterministic local fallback for exactly one next semantic action.
3. `ground`: preflight click, double-click and typing targets against the same Screen Model using the deterministic task planner.
4. `recovery_supervisor`: when a Gemini proposal cannot be grounded, send the exact local grounding failure back to the supervisor once and request a replacement.
5. `finalize`: attach a bounded node trace and grounding status to the result.

Conditional edges prevent invalid observations from reaching the supervisor and prevent a failed grounding check from being treated as an executable action. Rate-limited and deferred results are preserved; they are not interpreted as task completion. The graph is invoked only at task start and workflow decision points, not on every background screen scan.

LangGraph coordinates reasoning but does not own desktop I/O. `ScreenTransitionManager` remains the authoritative workflow state machine for approval handoffs, completed steps, scan sequencing, retries and cancellation. The overlay invokes the graph in a background thread and passes the result into that state machine. `ActionExecutor` remains the only Windows input boundary. Every action still requires explicit approval and fresh local validation.

The graph's latest trace is attached to workflow diagnostics as `agent_graph`. It records node names, outcomes, grounding attempts and whether the proposed action passed preflight. It does not store screenshots or typed values. LangGraph state is currently per invocation; durable workflow progress continues to be maintained by the existing workflow manager and diagnostic persistence rather than a separate graph checkpointer.


## Gemini supervisor request-size controls

The supervisor request is bounded before it reaches Gemini. Screen context is de-duplicated: the concise summary contains a capped exact-label inventory, while the Screen Analyst report contributes only a small number of semantic examples, application-window names and uncertainties. Completed-step history and other prompt sections have explicit character limits.

Gemini supervision is text-only. The request contains the original goal, relevant decoded labels, roles, actionable flags, exact x/y/width/height bounds and bounded workflow context. There is no screenshot encoding, image attachment or image retry path.

## Semantic application regions and document-canvas targeting

Top-level application inventory now includes the process executable name, window bounds and client-area bounds. These are obtained from Windows window APIs and are kept separate from OCR/UIA controls. The supervisor receives this metadata as context, not as a clickable title.

The Screen Model can add an application-profile region when the foreground process is the verified `notepad.exe` executable and UI Automation did not expose an editable Edit/Document control. The region is labelled `Notepad document canvas`, uses the foreground window's client geometry, and excludes a conservative top inset for tabs/command chrome and the window edges. It is represented as an actionable input region with `app_profile` evidence. A directly observed UIA editor takes precedence; the profile does not create a duplicate canvas when UIA already supplied an editor.

This is intentionally a narrow application adapter. WAVE does not label arbitrary blank rectangles as text editors. The local command parser selects the UIA `Editable text area` when available, otherwise the verified Notepad canvas region. The planner and executor treat either as an input target, revalidate its identity, label and original bounds, then click its centre before typing. Application titles remain invalid input targets.

The workflow manager also stops a supervisor from repeating the same unresolved operation and target on an unchanged semantic screen. The existing bounded rescan limit still applies; a repeated proposal is surfaced as a blocker rather than retried indefinitely.

This is the first semantic-region adapter, not a general-purpose visual object detector. CNN-based detection or segmentation remains a later perception provider: it should propose region labels and masks, while application metadata, UI Automation and local validation establish whether a region is safe to interact with. The current implementation does not claim that a CNN has been trained or that arbitrary application canvases are understood.

OCR-only text detected inside the foreground window's title-bar strip is retained as `chrome_text` for diagnostics but excluded from the supervisor's actionable target inventory. This prevents a caption such as `Untitled` from being mistaken for document content or a control. UIA observations are not demoted by this heuristic.

## Gemini supervisor provider

Gemini is the primary model provider for task supervision. `GeminiTaskDecomposer` builds a bounded text-only `generateContent` request with a system instruction, task-relevant current-screen context and JSON response mode. It parses only the returned candidate text, then runs the same `_normalise_actions` validation used by the rest of WAVE. The supervisor still proposes one action only.

All supervisor requests are text-only. No screenshot or image payload is sent.

Configuration is read from `.env`: `WAVE_ENABLE_GEMINI`, `GEMINI_API_KEY`, `GEMINI_MODEL` and `GEMINI_TIMEOUT_SECONDS`. Gemini takes priority when configured. The legacy Groq environment fields remain in configuration for migration compatibility, but the task interpreter and screen Q&A now use Gemini. With no Gemini key, the explicit local parser remains available.

The provider switch does not change LangGraph, local grounding, user approval, foreground checks or ActionExecutor. Gemini cannot send mouse or keyboard input and cannot bypass local target validation.



## Incremental click specialist

The first specialist-worker phase is limited to one action class: clicking a visible, semantically clickable target.

The graph sequence is Observe, Screen Analyst, Supervisor, Click Target Worker, Ground, optional Recovery Supervisor, and Finalize. The Supervisor interprets the user's goal and proposes one action. The Click Target Worker accepts only click proposals and resolves the requested label against a filtered Screen Model. The Ground node independently checks the resolved target with the deterministic task planner.

The worker accepts labelled, actionable buttons, links and text elements only when they have direct UI Automation or DOM evidence. OCR-only text is not proof of clickability. Input fields, window titles, unlabelled regions and inferred targets are excluded.

The worker performs no desktop I/O and does not bypass the existing approval, freshness or ActionExecutor checks. Typing, double-clicking, keyboard actions, scrolling, selection, submission and multi-action execution are deferred until the click workflow is validated on real Windows applications.


## Pointer Worker: bounded mouse actions

The initial Click Target Worker has been extended into a Pointer Worker. It still reasons over one proposed action at a time and never sends desktop input itself.

Supported operations in this phase:

- `click`: one left-click on a uniquely resolved actionable control or directly evidenced clickable text.
- `double_click`: accepted when the user explicitly requests a double-click, asks to open a folder/directory, or asks to open an identified shell item from the desktop. An ordinary `open` request on an application page remains a single click.
- `right_click`: accepted only when the user's instruction explicitly requests a right-click. The target must be a labelled, actionable UI Automation/DOM control or an exact directly observed OCR text region.
- `scroll`: requires an explicit direction (up/down/left/right), has a bounded wheel amount of 1-8, and does not require a target label.

Desktop open detection uses the Screen Model's desktop classification or a known Windows desktop foreground title. Implicit desktop double-clicks are limited to directly observed shell item types such as ListItem and TreeItem. If the target is not identified as a shell item, the worker refuses to infer a double-click.

The scroll executor sends the wheel event at the current mouse pointer location so the user can select the intended pane by positioning the pointer. If the pointer cannot be read or is outside the captured screen, it falls back to the screen centre.

All operations continue through the existing approval prompt and ActionExecutor. The executor independently revalidates the Screen Model, target role, exact label, evidence, original position and screen bounds. The worker cannot execute actions or bypass approval.


## Right-side control panel

The persistent control panel replaces global hotkeys and modal action-approval dialogs. It is a slightly transparent, right-aligned Qt tool window that accepts keyboard focus while the user types. WAVE hides it before target-screen captures and approved input, then restores it with show-without-activation so the inspected application remains foreground. It exposes task instructions, screen questions, one-step approval, manual completion, workflow cancellation, retry/rescan, pause/resume, local capture diagnostics and quit. It is excluded from Windows screen capture alongside the visual overlay so its own controls do not contaminate the observed application screen. The approval state is split into a displayed proposal and a separately approved pending action: only clicking **Approve** arms the post-approval fresh-capture handoff. This prevents an unapproved proposal from being mistaken for an approved action.


## Right-side control panel



## Screen timestamp policy

WAVE does not reject a Screen Model because its capture timestamp is old, missing, or in the future. Capture timestamps are diagnostic metadata only. The planner and LangGraph observer accept the supplied Screen Model without a timestamp-age check. Planning and execution still use the model's observed elements, target evidence, bounds, foreground validation, and explicit per-action approval. This policy does not make an old screen accurate; it means WAVE uses the supplied observations without imposing a time limit.


## Text Entry Worker and reliable double-click dispatch

LangGraph routes `type_text` proposals to a dedicated Text Entry Worker rather than the Pointer Worker. The Text Entry Worker filters the Screen Model to actionable input-role elements with direct UI Automation/DOM evidence or the verified Notepad document-canvas profile. It grounds the requested field and exact text value with the deterministic task planner, while preserving the value for the approval card and ActionExecutor. It never types directly. The executor still requires approval, foreground-window validation, exact target revalidation and the existing single-line/2,000-character limits.

Double-click execution sends two distinct mouse click calls at the same revalidated target position, separated by 100 ms. This avoids relying on a backend's `click(count=2)` implementation, which may not produce a Windows-recognized double-click interval. The executor reports two clicks sent; it does not claim the target application opened successfully.


## Desktop-wide perception rebuild (Phase 1)

The perception pipeline is now desktop-oriented rather than foreground-window-oriented. A single desktop capture provides the coordinate space. Windows UI Automation enumerates visible top-level windows, prioritizes the foreground window while preserving the remaining enumeration order, skips minimized or off-screen windows, and gathers directly observed descendants from each intersecting window. The current limits are 30 top-level windows, 500 controls per window, and 1,500 UIA controls per scan. Controls are clipped to captured desktop bounds. Each UIA observation records its parent window title and process executable so the unified Screen Model retains provenance.

Tesseract remains the local OCR engine and its default observation cap is now 500 text regions. OCR text is not described as a semantic button or link. It is a coordinate-bearing text observation. The planner and Pointer Worker may resolve an explicitly named OCR text region for click, double-click or right-click, and ActionExecutor sends the requested mouse event to that region's centre after checking the label, evidence, geometry and screen bounds.

Foreground-window identity is no longer a global ActionExecutor gate. The captured foreground title is context, not a prerequisite for a desktop coordinate action. Application activation remains a separate operation. Timestamp ordering remains disabled as previously documented.

Not yet implemented in this phase: browser DOM/CDP attachment, screenshot-based visual object recognition, and generic arbitrary-region typing without an observed editable control or explicitly grounded position. Those require separate adapters and tests rather than being implied by OCR.


## Keyboard Worker and pointer-position scrolling

The LangGraph supervisor routes explicit keyboard commands to a dedicated Keyboard Worker. The worker requires a key command in the original user instruction, validates the chord against the same allowlist used by ActionExecutor, and rejects any disagreement between the user's requested key and the supervisor's proposed key. The local fallback parser also recognizes direct commands such as Press Enter and Press Ctrl+L. The worker only returns a normalized proposal; it never sends keyboard input.

The ActionExecutor sends a scroll event at the current pointer location. This makes the scroll target controllable without inventing a target region from OCR. The pointer is not moved when it is already within the captured desktop bounds; an unavailable or out-of-bounds pointer falls back to the screen centre. Wheel amounts remain bounded to 1-8 units.

The Text Entry Worker remains restricted to actionable input-role elements with direct UI Automation/DOM evidence or the verified Notepad document-canvas profile. A blank Notepad canvas is assigned its explicit semantic label during executor revalidation so the approved typing action can complete. OCR-only text is never treated as proof of an editable field.


## Explicit multi-line action sequences

A user instruction containing two or more non-empty lines is treated as an explicit ordered action list when every line parses as exactly one supported desktop action. This initial mode is deterministic and bypasses the one-action Gemini supervisor during initial decomposition.

Each line retains its requested target label and is planned separately against the current Screen Model. Exact-label mode compares the normalized full visible label, including punctuation, rather than token similarity. Direct OCR text is a valid coordinate target when the observed label matches exactly; a partial label, inferred label or semantically similar substitute is not.

After each approved action, WAVE captures a fresh Screen Model before planning the next listed line. The next action is not grounded against the previous capture. Each step requires a separate user approval. If a target is absent, WAVE retries the fresh scan within the existing retry limit and then blocks; it does not replace the target with a Gemini-generated alternative. Adaptive replanning remains available for ordinary single-line instructions, but is disabled for explicit multi-line sequences in this first stage.


## Regional visual attention and predefined task registry

WAVE no longer renders the decorative moving whirlpool/ray animation. The transparent desktop overlay is visually quiet and reports status only. Local OCR is divided into four overlapping regions in reading order. Each region receives native and contrast-enhanced Tesseract passes, and the detected bounds are offset back into the original desktop coordinate space before merging. The Screen Model continues to represent the whole desktop; this regional scan is a local perception strategy, not a claim of human vision or object recognition.

Hardcoded task routines live in `wave_app/predefined_tasks.py`. The registry contains stable routine IDs, exact normalized trigger phrases, human-readable names, and ordered local keyboard steps. The interpreter checks this registry before calling the semantic supervisor. A matched routine becomes one `run_predefined` workflow action, auto-starts without an extra approval prompt, and is executed by ActionExecutor only after a post-submit local screen capture. Executor accepts only a registered task ID; it does not run model-generated or user-supplied arbitrary step arrays. After execution, WAVE requests a fresh capture to inspect the resulting screen. New routines should use bounded primitives and explicit waits, and should be added with unit tests.


### Website URL field in predefined tasks (2026-12-21)

Predefined browser routines may now store a separate `browser` and `url` field. A `{"kind": "type_url"}` step resolves and types the task's configured HTTP(S) URL at execution time. The Open YouTube routine uses this field for `https://www.youtube.com`, rather than embedding the URL as literal step text. Unit coverage asserts that the task URL is registered and the URL step resolves to the configured value.

## Screen Graph v1.0 and expanded Screen Model v1.2

The canonical Screen Model includes a separate directed graph with window nodes and element nodes. Edges from observed UIA parent/window metadata are evidence-backed; geometric containment and nearby label associations are marked as inferred with confidence and basis fields. The graph does not elevate OCR text to clickable status. Model v1.2 adds the graph while LangGraph accepts both 1.1 and 1.2 for compatibility.

## Bounded full UI Automation and optional browser DOM

The scanner now calls the existing full-window UIA enumeration every configured N scans (default 4) while retaining the focused editable-control probe every scan. UIA observations are limited to 30 visible top-level windows, 500 descendants per window and 1,500 controls total. OCR remains local and continues to be merged into the same desktop coordinate model.

The optional CDP adapter is opt-in through WAVE_BROWSER_CDP_PORT. It requests the local Chrome DevTools target list and uses Runtime.evaluate on a matching page target to return visible DOM controls, accessible text, roles, input semantics and bounds. Browser coordinates are mapped to desktop pixels using Chrome viewport and device-pixel-ratio metadata. CDP is disabled by default and requires a Chrome process launched with remote debugging enabled. Failure is non-fatal and leaves OCR/UIA active. No screenshots or DOM content are sent to Gemini/Groq by this adapter.

## File Explorer Agent and Windows Tools Layer

File Explorer task routing is deterministic and limited to explicit command patterns. Supported task forms include opening known Windows folders, listing directory contents, searching filenames, creating a named folder, copying/moving a file and opening a path. Unrecognized natural-language requests continue through the existing supervisor rather than being guessed by the deterministic agent.

The ActionExecutor accepts a new windows_tool operation only when the tool ID exists in the local registry. Inputs are structured arguments, validated as paths/names, and passed to native functions. No arbitrary shell or generated code execution is permitted. All tool operations are approval-gated and require a fresh capture afterward. Create/copy/move refuse overwrite; deletion is intentionally not in this first registry.

## Local task memory

TaskMemory uses SQLite in the local data directory. It stores a bounded goal and sanitized strategy description (operation, tool ID, target phrase and action description), not screenshots, text-entry payloads or arbitrary tool arguments. On new tasks, token-overlap retrieval supplies up to two prior successful strategies as advisory supervisor context. The supervisor must revalidate against current screen evidence; memory is never an execution shortcut. A completed workflow adds its strategy after success.

## Current limitations and validation

- Browser CDP is optional and requires explicit Chrome remote-debugging setup. Regular Chrome remains supported without it through OCR/UIA.
- CDP viewport-to-desktop mapping is approximate across unusual multi-monitor, display-scaling or browser chrome configurations; UIA/OCR remain the fallback.
- The deterministic Explorer parser intentionally handles a bounded set of command templates; broader file-task language remains a future supervisor capability.
- UIA quality depends on the target application's accessibility provider. The Screen Graph records evidence and inferred relationships separately.
- Unit coverage was added for the Explorer agent, allowlisted tools, task memory, Screen Graph relationships and approved tool execution. Live Windows GUI integration must still be run locally.
