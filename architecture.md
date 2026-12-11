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
- `hotkeys.py`: global hotkey listener and Qt signal bridge.
- `logging_setup.py`: console and rotating-file logs.

## Threading

Screen capture/OCR/UI Automation run in a QThread, separate from the Qt rendering loop. UI Automation enumerates only the current foreground window; background windows are excluded from click-target discovery to avoid duplicate labels from other applications or browser windows. Gemini requests run in a daemon worker thread so the overlay remains responsive. Worker-to-GUI updates use Qt signals.

## Safety boundary

Screen contents are untrusted input. Gemini is opt-in and only invoked after a user starts a task or asks a screen question. No screenshots are uploaded during ordinary monitoring. The controlled executors support one grounded click, double-click, verified-field text entry, native select option, allowlisted key chord or bounded scroll at a time. A narrow PharmaRAG policy may auto-approve same-origin navigation, exact implemented strategy selection, question-field entry; query submission and all other actions require explicit approval. It validates capture freshness, foreground-window identity, target ID/label/role/evidence and screen bounds immediately before clicking. Text clicks accept directly observed OCR or UI Automation text nodes without a fixed OCR confidence cutoff; they are explicitly not verified as clickable. Ambiguous matches are presented to the user as a position-labelled candidate list. It does not execute arbitrary keyboard combinations, shell commands, scripts, arbitrary form submissions or unattended batches. The only application-specific submission is the bounded PharmaRAG ask skill, which requires explicit user approval. Typing is limited to a directly observed input, keyboard shortcuts are allowlisted, and scrolling is bounded. Each successful action requires a fresh capture before the workflow can continue.

## Known constraints

- MSS captures the virtual desktop; coordinates are desktop coordinates.
- Tesseract is a separate system installation and is not installed by pip.
- UI Automation is Windows-only and does not expose every custom-rendered interface.
- Windows capture exclusion is best-effort and depends on OS support.
- Global hotkeys depend on pynput and may be blocked by system policy.


## Read-only Task Planner v1.1

The planner parses an instruction into ordered action phrases, then matches each action against actionable elements in the current Screen Model v1.1. Explicit click requests can target directly observed OCR text or non-actionable UI Automation text nodes without a fixed OCR confidence cutoff; these targets are flagged as not semantically verified clickable. Generic UI descriptors are ignored during matching, including common near-miss spellings. If multiple same-label occurrences remain plausible, the UI asks the user to choose one. Each step contains the operation, target element ID, target label, evidence IDs, copied bounds, and a dependency on the previous step. Candidate matches are retained for review. An unresolved or ambiguous action stops planning; any earlier grounded steps remain visible as an incomplete prefix. Explicit positional qualifiers such as `top`, `bottom`, `left` and `right` can disambiguate otherwise equivalent labels using their observed bounding-box positions. The output contract is `schemas/task_plan.schema.json`.

Planning is deterministic local Python with no network dependency. It cannot grant approval or execute actions. The GUI exposes the planner through Ctrl+I and the system tray; each plan is saved to `diagnostics/latest_task_plan.json`.

The planner is deliberately single-step and current-screen grounded. It does not predict future screens. The workflow manager retains the original instruction and replans each next action from a fresh Screen Model after the user performs or explicitly approves the current step.


## Screen Transition Manager v1.0

`workflow_manager.py` retains the original instruction, parses its ordered action phrases once, and plans only the next action against the latest Screen Model. After the user manually performs and confirms a step, or WAVE reports one successfully approved click, the manager waits for a capture timestamp newer than the confirmation/execution time. It fingerprints the semantic screen evidence to record whether a screen change was detected, then replans the next action from the new model. Missing targets can be retried after another scan; ambiguous targets remain blocked until the user chooses one of the visible candidates or cancels.

The overlay starts a workflow only from a capture timestamped after the instruction dialog closes; in-flight captures from the modal dialog are discarded. A missing target triggers up to two bounded automatic fresh scans before the workflow becomes blocked and asks the user to retry or cancel. The manager is a state machine (`awaiting_user_action`, `awaiting_fresh_scan`, `blocked`, `completed`, `cancelled`). It persists `diagnostics/latest_workflow.json` and the current step to `diagnostics/latest_task_plan.json`. The manager itself performs no desktop I/O. It records whether each step was completed manually or by the separate, narrowly scoped action executor.


## Controlled Action Executor v1.0

`action_executor.py` is a narrow desktop I/O boundary. It accepts a single workflow step and its current Screen Model, but refuses to act unless the GUI has supplied explicit user or local-policy authorization. It validates the schema version, a maximum five-second capture age, foreground application title, target role, direct label evidence, original screen position and screen bounds. UI Automation IDs and evidence IDs can be regenerated when traversal order changes; the executor therefore re-identifies a control using its exact observed label and proximity to its planned position. Label-only fallback is prohibited, and ambiguous revalidation fails closed. The text-target path accepts exact direct OCR/UIA evidence without a fixed confidence cutoff and does not claim the text is a hyperlink. Multiple matches must be resolved by an explicit user selection. Only then does it send the approved click gesture, verified-input text, allowlisted key chord or bounded scroll through pynput.

The executor has no planner, language model, or workflow loop. It can type an exact supplied value into a directly observed, actionable Screen Model input, send allowlisted key chords, perform bounded scrolling and send a double-click when the plan identifies a directly observed actionable item. Text entry is single-line, capped at 2,000 characters, inserts at the current caret and does not clear existing field contents. The executor validates the target, value and approval before moving the pointer; it clicks the input once, waits briefly for focus to settle, and dispatches Unicode through the Windows SendInput API (test-injected keyboard controllers remain supported). It reports that focus was requested, not verified. Windows accepting keyboard events is not proof that the application committed the value. It cannot submit forms or execute unattended batches. The workflow manager records that text was sent and records its character count, not its contents. Workflow and task-plan diagnostic JSON redact typed values. The manager waits for a capture newer than the execution confirmation time. Failed validation requests a fresh capture and replans the same action without marking it complete.

## Approved-click handoff and matching safeguards

The approval surface is non-modal, marked as a Qt tool window that does not accept focus, and exposes Ctrl+Alt+F6/Ctrl+Alt+F7/Ctrl+Shift+X hotkeys. Escape is not intercepted. It does not intentionally change the foreground application. WAVE therefore does not execute against the snapshot used to display the dialog. After the user approves and the dialog closes, the overlay timestamps the approval handoff, requests a new capture, rejects any capture that began before the dialog closed, and then invokes the executor against that new Screen Model. The executor still verifies freshness, foreground application, exact label, role, original position, evidence and screen bounds. A failed check sends no click and returns the same step for revalidation.

Target matching gives priority to an exact normalized target-label match over broader labels containing extra qualifiers. For example, Click on Sign In selects an exact Sign In label ahead of Sign In using Google. Candidate deduplication also recognizes an OCR text region and a UI Automation control as one physical target when their normalized labels match and their hitboxes substantially overlap. The actionable semantic control is preferred. Separate same-label controls at distinct positions remain ambiguous.

Workflow completion reports the recorded execution provenance: approved clicks sent by WAVE versus steps the user confirmed manually. A successful mouse-send result does not establish that the application accepted the click or completed the requested business operation.


## OCR coverage and explicit click gestures

The perception worker runs two bounded Tesseract passes per frame: native-resolution sparse-text OCR and a 1.5x enlarged CLAHE-enhanced pass. Word boxes are mapped back to desktop coordinates, line regions are grouped, duplicate lines are merged by normalized text and geometric overlap, and the highest-confidence regions are retained up to the configured limit. This trades additional CPU time for better coverage of small and low-contrast text. It cannot guarantee recognition of text rendered outside standard accessibility/OCR paths.

Perception is event-driven. The worker performs one startup capture and then blocks on a thread-safe event; F9 and workflow transitions request additional scans. A request made during an active scan remains pending and starts the next capture immediately. The legacy capture-interval setting is retained for configuration compatibility but is no longer used for idle polling.

The planner maps `double-click`, `click twice`, and `click two times` to a `double_click` operation. `open folder NAME` is interpreted as a double-click request against a directly observed actionable UI Automation item named NAME. The workflow manager preserves this operation while rebuilding each step from a fresh screen. The executor still requires per-action approval and revalidates the target after the approval dialog closes.


## Screen-aware one-step supervision

`task_interpreter.py` optionally calls Gemini's vision-capable chat-completions endpoint in a background thread. Each request includes the original goal, completed-step history, a compact Screen Model summary, a bounded inventory of directly observed labels and a downscaled screenshot. The system prompt treats screen content as untrusted data and requests exactly one next action using a fixed vocabulary. A model paraphrase such as `Screen & Sleep` is locally reconciled to a close, unambiguous label such as `Screen, sleep, & hibernate`; the deterministic planner still verifies that the resulting label is present in the current Screen Model. The model cannot provide coordinates or element IDs.

The workflow is now a repeated observe-decide-ground-approve-or-policy-authorize-act-observe loop. It does not depend on a precomputed future action list. After every manually confirmed or successfully executed action, WAVE waits for a fresh capture and asks the supervisor to reassess the original goal against the current screen. If a target is missing after bounded rescans, WAVE can ask for one replacement action against that screen. If the model says the goal is complete, the UI reports this as a screen-based assessment for the user to verify. The executor remains separate from the supervisor and cannot act without per-action approval.

The local deterministic parser remains an offline fallback for explicit action phrases and preserves their parsed sequence. It is not equivalent to broad natural-language understanding. `gemini_http.py` respects Gemini's Retry-After and token/request reset headers, retries short 429 windows at most twice and defers longer windows rather than blocking the desktop worker.

## LangGraph direction

A LangGraph migration is a sensible next architectural step if WAVE's state transitions, retry paths and outcome verification continue to grow. The intended graph should keep observation and target grounding local, use one supervisor node to choose the next action, and delegate narrowly scoped skills (navigation, form interaction, file operations) as worker nodes or tools. Every worker should return a proposal; only the existing validated executor should send input after user approval. The graph should run on meaningful workflow events, not every 1.2-second background scan, to avoid unnecessary model calls and 429s. The current explicit state manager keeps the dependency footprint small while this one-step contract is validated.

The executor supports:
- `type_text`: click and type an exact supplied value into a freshly revalidated input element
- `press_key`: send a key or chord from a strict allowlist
- `scroll`: bounded scrolling in the foreground application
- existing `select_control`, `double_click` and `click_text` actions

Every action requires local authorization. Fresh capture age and foreground-window identity are checked for all actions. Targeted actions additionally require exact direct evidence, role, label and position. A `type_text` action must resolve to an input role, never merely a button or other interactive control. It clicks that verified input once before typing. Single-click and double-click actions use the centre of the revalidated hitbox and report the actual number of mouse clicks sent. Key-only and scroll actions do not invent a screen target; they are still gated by fresh capture, foreground identity and approval. The executor reports that input was sent, not that the application accepted it.

 
## Application context versus screen controls

The Screen Model now carries two separate representations: (1) the foreground window's observed UIA/OCR elements, which may be grounded as interaction targets, and (2) a bounded inventory of visible top-level application windows, which provides context only. Window records contain title, process ID, visibility, minimized state and foreground status. They do not expose HWND values to the supervisor and are never valid click targets.

Perception retains empty UI Automation Edit controls and keyboard-focusable Document controls. This matters for blank documents: a new Notepad editing surface may have no OCR text, but UI Automation can still expose an editable control and its bounds. The supervisor prompt and local action normalizer explicitly reject attempts to use an application title as a control label.

Application activation is a separate approved operation. The supervisor can propose activate_window only for an exact title in the observed application inventory. The executor resolves a unique visible top-level window, restores it if minimized, requests foreground focus and verifies the actual foreground title. It sends no text or click. The workflow then requires a fresh capture before any control is selected. If Windows refuses foreground activation or duplicate titles make the target ambiguous, the operation fails closed.

A blank UIA Edit control is represented as an Editable text area target based on its directly observed control type, not OCR text or a guessed spatial label. The executor accepts this semantic target only for an actionable Edit-role element with UIA evidence and valid bounds.


## LangGraph supervisor and worker orchestration

Task reasoning is coordinated by `wave_app/agent_graph.py`, a LangGraph StateGraph. Each invocation receives the original user goal, the latest Screen Model, the current screenshot, completed-step history and any prior proposal. The graph runs these nodes:

1. `observe`: reject missing or malformed screen observations before asking a model to reason.
2. `supervisor`: call the existing Gemini vision supervisor or deterministic local fallback for exactly one next semantic action.
3. `ground`: preflight click, double-click and typing targets against the same Screen Model using the deterministic task planner.
4. `recovery_supervisor`: when a Gemini proposal cannot be grounded, send the exact local grounding failure back to the supervisor once and request a replacement.
5. `finalize`: attach a bounded node trace and grounding status to the result.

Conditional edges prevent invalid observations from reaching the supervisor and prevent a failed grounding check from being treated as an executable action. Rate-limited and deferred results are preserved; they are not interpreted as task completion. The graph is invoked only at task start and workflow decision points, not on every background screen scan.

LangGraph coordinates reasoning but does not own desktop I/O. `ScreenTransitionManager` remains the authoritative workflow state machine for approval handoffs, completed steps, fresh-capture timestamps, retries and cancellation. The overlay invokes the graph in a background thread and passes the result into that state machine. `ActionExecutor` remains the only Windows input boundary. Every action requires local authorization and fresh validation; only the narrow PharmaRAG allowlist can be policy-authorized.

The graph's latest trace is attached to workflow diagnostics as `agent_graph`. It records node names, outcomes, grounding attempts and whether the proposed action passed preflight. It does not store screenshots or typed values. LangGraph state is currently per invocation; durable workflow progress continues to be maintained by the existing workflow manager and diagnostic persistence rather than a separate graph checkpointer.


## Gemini supervisor request-size controls

The supervisor request is bounded before it reaches Gemini. Screen context is de-duplicated: the concise summary contains a capped exact-label inventory, while the Screen Analyst report contributes only a small number of semantic examples, application-window names and uncertainties. Completed-step history and other prompt sections have explicit character limits.

Screenshots are resized to at most 1024 pixels wide and encoded under a fixed JPEG byte budget. If Gemini still returns HTTP 413, WAVE retries once with the screenshot omitted while retaining the structured screen summary and target inventory. If the text-only retry also fails, the existing local fallback is used. This recovery never bypasses target grounding, approval or the ActionExecutor.

## Semantic application regions and document-canvas targeting

Top-level application inventory now includes the process executable name, window bounds and client-area bounds. These are obtained from Windows window APIs and are kept separate from OCR/UIA controls. The supervisor receives this metadata as context, not as a clickable title.

The Screen Model can add an application-profile region when the foreground process is the verified `notepad.exe` executable and UI Automation did not expose an editable Edit/Document control. The region is labelled `Notepad document canvas`, uses the foreground window's client geometry, and excludes a conservative top inset for tabs/command chrome and the window edges. It is represented as an actionable input region with `app_profile` evidence. A directly observed UIA editor takes precedence; the profile does not create a duplicate canvas when UIA already supplied an editor.

This is intentionally a narrow application adapter. WAVE does not label arbitrary blank rectangles as text editors. The local command parser selects the UIA `Editable text area` when available, otherwise the verified Notepad canvas region. The planner and executor treat either as an input target, revalidate its identity, label and original bounds, then click its centre before typing. Application titles remain invalid input targets.

The workflow manager also stops a supervisor from repeating the same unresolved operation and target on an unchanged semantic screen. The existing bounded rescan limit still applies; a repeated proposal is surfaced as a blocker rather than retried indefinitely.

This is the first semantic-region adapter, not a general-purpose visual object detector. CNN-based detection or segmentation remains a later perception provider: it should propose region labels and masks, while application metadata, UI Automation and local validation establish whether a region is safe to interact with. The current implementation does not claim that a CNN has been trained or that arbitrary application canvases are understood.

OCR-only text detected inside the foreground window's title-bar strip is retained as `chrome_text` for diagnostics but excluded from the supervisor's actionable target inventory. This prevents a caption such as `Untitled` from being mistaken for document content or a control. UIA observations are not demoted by this heuristic.

## PharmaRAG desktop application profile

`wave_app/app_profiles/pharmarag.py` provides application-specific workflow guidance for PharmaRAG without adding a browser extension or a separate Chrome instance. The Windows perception worker checks the foreground Chrome UI Automation tree for the address/search control. If its directly exposed value contains `pharmarag.vercel.app`, WAVE adds that URL as non-actionable text evidence. This gives the Screen Model a reliable site identity even when the browser window title does not contain the site name.

`build_screen_model` attaches an `app_context` object when PharmaRAG is recognized. It includes the known query and knowledge-base workflow constraints and frontend HTML IDs gathered from the PharmaRAG repository. Those IDs are documentation references only for the supervisor. In desktop fallback mode, targets come from the current UIA/OCR inventory; when CDP is connected, the browser provider adds visible DOM evidence while keeping selectors local. The profile never creates click targets or coordinates.

The query workflow guides WAVE to enter the user-supplied question, optionally select only visible retrieval/reranking choices, submit through the bounded read-only ask skill after explicit user approval, and inspect the answer and sources after a fresh capture. The upload workflow distinguishes URL ingestion from file/pasted-text ingestion, checks visible department and strategy requirements, and treats publishing as a consequential action requiring explicit approval. Existing Supabase authentication and manager authorization remain in force.

When CDP is disconnected, this is the desktop fallback adapter. The optional browser provider may inspect visible DOM state but does not call PharmaRAG backend APIs, bypass authentication, read hidden application state, or modify the PharmaRAG repository. If Chrome's UIA provider does not expose its address value, recognition falls back to visible title/OCR evidence; WAVE must not assume the site is PharmaRAG when it cannot identify it.

## Gemini supervisor provider

Gemini is the primary model provider for task supervision. `GeminiTaskDecomposer` builds a bounded multimodal `generateContent` request with a system instruction, compact current-screen context, optional JPEG inline data and JSON response mode. It parses only the returned candidate text, then runs the same `_normalise_actions` validation used by the rest of WAVE. The supervisor still proposes one action only.

The HTTP transport is isolated in `wave_app/gemini_http.py`. It uses the stable Gemini Developer API endpoint, sends the API key through the `x-goog-api-key` header, applies bounded retry handling for short HTTP 429 waits, and returns long quota resets as a deferred result. A 413 with an attached screenshot triggers one text-only retry. No cloud call occurs during passive screen monitoring; the model is invoked for task reasoning.

Configuration is read from `.env`: `WAVE_ENABLE_GEMINI`, `GEMINI_API_KEY`, `GEMINI_MODEL` and `GEMINI_TIMEOUT_SECONDS`. Gemini takes priority when configured. The legacy Groq environment fields remain in configuration for migration compatibility, but the task interpreter and screen Q&A now use Gemini. With no Gemini key, the explicit local parser remains available.

The provider switch does not change LangGraph, local grounding, user approval, foreground checks or ActionExecutor. Gemini cannot send mouse or keyboard input and cannot bypass local target validation.



## Event-driven perception and browser-safe approval

The PerceptionWorker no longer polls the desktop at a fixed interval. It performs one initial capture, then waits for explicit scan requests from F9, task start, approval handoff, post-action verification or workflow recovery. This removes repeated OCR/UIA work while the user is idle.

Chrome UIA `Document` elements remain document/text observations and are not mapped to the `input` role. Empty UIA `Edit` controls remain eligible input targets. The UIA traversal limit is configurable through `WAVE_MAX_UIA_ITEMS` and defaults to 1,500, replacing the former hard 250-element ceiling.

The approval surface is a non-modal Qt tool window with `WindowDoesNotAcceptFocus` and `WA_ShowWithoutActivating`. Ctrl+Alt+F6 approves, Ctrl+Alt+F7 records manual completion and Ctrl+Shift+X stops the workflow. Escape is deliberately not intercepted, so Chrome dropdowns continue to receive it. The action still waits for a new capture and passes the same foreground and target validation before execution.

The PharmaRAG low-risk policy is a local allowlist, not a general unattended mode. It requires the current Screen Model to recognize PharmaRAG, direct UIA/DOM evidence for the target, and a visible `pharmarag.vercel.app` URL. It permits only Query/Knowledge Base navigation, visible implemented retrieval/reranking strategy controls, question-field entry; the ask skill, generic query-submit clicks and knowledge-base mutations remain approval-gated. The policy can be disabled with `WAVE_AUTO_APPROVE_PHARMARAG_LOW_RISK=false`.


## Browser perception and execution provider

`browser_adapter.py` is an opt-in Playwright/CDP provider. The user explicitly connects from the tray menu after enabling Chrome's per-instance remote-debugging permission. The adapter connects through the existing Chrome channel and does not launch a browser or create a profile. The connection lives on the perception worker thread; observation and approved actions are serialized through that worker.

When Chrome is foreground, the adapter contributes visible DOM observations to the same `ScreenSnapshot` used by OCR/UIA. DOM elements carry `source=dom`, semantic role, accessible name, visible/enabled/selected state, option labels and bounding boxes. Private XPath locators remain in the adapter's local map; the Screen Model contains only semantic labels and opaque evidence references. Browser URL evidence is redacted before entering the model or logs.

The browser execution path is selected only when the approved target has direct DOM evidence. It verifies the current foreground window, re-reads the active visible tab, requires the URL to match the observed URL, and resolves exactly one current visible element with the same accessible name and semantic role. It supports click, double-click, fill, native select-option and allowlisted key actions. Text fill and native option selection have explicit value postconditions; clicks are recorded as dispatched, while a fresh Screen Model and supervisor decision verify the resulting page state.

The tray offers explicit connect/disconnect actions. Disconnect stops the Playwright client and leaves Chrome open. If CDP is unavailable, the existing desktop OCR/UIA path remains in use. The standalone `python -m wave_app.browser_probe` command verifies attachment and lists only tab titles and redacted URLs. No PharmaRAG source files or APIs are modified.


## Workflow stop and step cap

The workflow manager enforces `MAX_WORKFLOW_STEPS = 30` across initial action lists and subsequent replans. `Ctrl+Shift+X` stops the active workflow, closes the approval prompt and discards queued browser actions that have not started. A desktop or browser input call already in progress is not interruptible; the stop applies to subsequent actions.


## Structured workflow trace

The workflow manager stores up to 200 structured events per task: task start, sanitized screen observations, supervisor decisions, user/policy authorization, action result, revalidation request and stop. Observations retain capture time, active window, screen kind, element count, actionable count, roles and sources; they do not copy visible page text or typed field values. The trace is persisted with `latest_workflow.json`. Task plans distinguish explicit user authorization from the narrow PharmaRAG policy authorization and record whether execution occurred.


## PharmaRAG skill actions

When CDP DOM evidence is present, the supervisor may propose one high-level `pharmarag_skill` action instead of a series of low-level clicks. `go_to` is grounded to a visible Query/Knowledge Base navigation control, `set_strategies` is grounded to both visible native selects and their implemented option lists, and `ask` is grounded to the visible question input plus the visible submit control. The local browser adapter resolves the known selectors and verifies each skill's postcondition. Navigation, strategy selection and question-field entry are eligible for the narrow allowlist; `ask` requires explicit approval before submission. Answer and source regions are included in the Screen Model for the supervisor to read after the fresh capture.


## Supervisor-worker orchestration

The LangGraph invocation now has explicit specialist dispatch after the supervisor decision:

- **Guard** checks the current application state and blocks known non-actionable PharmaRAG states, unsupported operations and empty text-entry requests.
- **Navigator** handles navigation, window activation, scrolling and safe screen movement. It cannot submit forms.
- **Text Entry** validates the exact user-provided value and resolves it against directly observed actionable input controls. It can map a stale caption target such as `Untitled` to a unique blank UIA Edit or an unlabelled DOM textarea. It refuses to guess when multiple plausible editable surfaces remain.
- **Option Selector** requires one unique observed option control and an exact currently available option value.
- **Submitter** requires one unique visible primary action control, or the validated PharmaRAG ask skill. Existing approval policy remains authoritative.
- **Reader** is read-only and uses Gemini with the current screenshot and Screen Model to extract requested visible information.

Each worker returns a structured report and proposed semantic action. The graph then runs the existing local grounding step. No worker sends mouse or keyboard input. The overlay/workflow manager still performs approval, execution, fresh capture and subsequent replanning; ActionExecutor remains the only desktop input boundary.

The supervisor prompt now explicitly distinguishes editable surfaces from nearby OCR and window-caption text. Blank and unlabelled input controls are represented in the visible-target inventory with semantic labels and control types. When more than one candidate remains and the evidence does not resolve the intended field, Text Entry blocks rather than selecting the first candidate.

This is a one-decision graph invocation. The workflow manager obtains a fresh screen after every executed action and invokes the supervisor-worker graph again. It is not a long-running graph loop over stale screen state.


### Specialist interaction details

- The Text Entry worker exposes semantic labels for blank editable surfaces. In the existing-Chrome CDP path, the browser adapter can re-identify one unique blank textarea or ordinary text input from a fresh DOM snapshot; password, file, hidden and other non-text inputs are excluded.
- Option Selector supports exact native DOM select values and visible checkbox/radio/list-item controls. A checkbox/radio click is permitted only when the current Screen Model explicitly reports it as unselected. Unknown or already-selected state is not toggled.
- The deterministic task planner and ActionExecutor accept checkbox/radio input controls for the existing `select_control` operation. The same local grounding, approval, foreground and freshness checks remain in force.

- Text Entry marks its action as `clear_before_type`. ActionExecutor focuses the grounded field, sends Ctrl+A and Backspace, then types the exact user value as one approved operation. This avoids appending to stale field contents; callers can explicitly set `clear_before_type=false` when append semantics are intended.
