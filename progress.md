# Development Progress

## 2026-12-07 - Phase 1 and perception refinements

### Implemented
- Transparent click-through desktop overlay, MSS capture, OpenCV change measurement, Tesseract OCR and Windows UI Automation.
- Structured Screen Graph with labels, coordinates, confidence and detection source.
- Optional Groq screen Q&A, disabled unless explicitly configured.
- Startup diagnostics, console/file logging, global hotkeys and unit tests.
- Replaced invalid pywinauto active-window lookup with the Windows foreground HWND API.

### Refinements from desktop testing
- Log file now truncates itself at approximately 2 MB; no backup files accumulate.
- Tesseract configuration normalizes the common double-quoted Windows `\\t` escape issue and validates the configured executable path during startup. Single quotes or forward slashes are recommended in `.env`.
- Replaced the horizontal left-to-right line with a roaming whirlpool visualization. The focal point visits clickable UI Automation elements first, then other UIA controls and OCR text. Fine spiral filaments and rays link the focus to nearby detected elements.
- Added F10 on-demand capture audit. It saves the latest screenshot and matching Screen Graph to `diagnostics/latest_capture.png` and `diagnostics/latest_screen_graph.json`. These files can contain sensitive screen data and are local-only.
- Added regression tests for Tesseract path normalization.

### Verification status
- Changes committed to main; new Windows CI run must complete before marking the updated tests passed.
- User desktop test confirms screen capture returns 1920x1080 frames and UI Automation can enumerate 100 controls in File Explorer.
- OCR was still blocked by a malformed Tesseract path in the user's .env; this update addresses the likely dotenv backslash-tab issue.
- Capture accuracy must be validated using F10 image/graph pair and comparison with visible UI labels and coordinates.
- No mouse/keyboard action capability is included in Phase 1.

### Next validation
1. Pull main and replace the Tesseract .env entry with the single-quoted path shown in README.
2. Restart Wave; confirm startup reports Tesseract available and `OCR complete: N text regions detected`.
3. Press F10 and inspect both diagnostic files locally.
4. Test File Explorer, Notepad, a browser and Settings; compare graph labels/coordinates with the visible interface.
5. Send the Tesseract startup check, OCR counts, UIA counts and any misidentified elements before proceeding.


## 2026-12-07 - Screen Model foundation

### Implemented
- Added a deterministic, local Screen Model layer with schema name `wave.screen_model` and version `1.0`.
- Kept the original Screen Graph unchanged as the raw observation/evidence layer.
- Canonicalized matching OCR text inside UIA control bounds, retaining both source records as evidence.
- Added semantic role mapping, absolute and normalized coordinates, screen-level counts and warnings.
- Added cautious candidate label-to-input relationships. Each relationship is marked as inferred, includes confidence and identifies its spatial heuristic basis.
- F10 now writes `latest_screen_model.json` alongside the screenshot and raw graph.
- Optional Groq screen Q&A receives the compact normalized model summary instead of the flat raw element listing.
- Added unit tests for schema metadata, duplicate evidence, inferred relationships and normalized coordinates.

### Design boundary
- No LLM is required for normalization.
- No raw observation is deleted.
- A spatial relationship is not treated as ground truth.
- No click or typing capability is introduced.
- This is a first schema contract; schema changes should be versioned and tested before downstream consumers depend on it.

### Verification
- CI must pass before this implementation is considered validated on Windows.


## 2026-12-07 - Screen interpretation refinement (schema 1.1)

### Implemented
- Added a concise interpretation object with screen kind, short description, primary actionable controls, visible text and uncertainty notes.
- Improved control-role classification for checkboxes, radio buttons, toggle buttons, split buttons, list/tree items, sliders and other actionable UIA types.
- Distinguished observed clickability from inferred actionability so editable fields and selection controls can be surfaced without pretending UIA marked them clickable.
- Made OCR/UIA duplicate consolidation independent of the order observations arrive in.
- Tightened label-to-input spatial matching; distant text is no longer attached just because it is the nearest candidate.
- Reduced the default text briefing to the screen description, key controls, a short text sample and caveats. The complete evidence remains available in the full JSON model.
- Bumped the model contract to version 1.1 and updated its JSON Schema.
- Expanded unit tests for role mapping, concise interpretation, duplicate consolidation and conservative relationships.

### Design boundary
- Screen classification is heuristic and intentionally coarse.
- The concise interpretation is a projection of local evidence, not an LLM-generated understanding.
- No action execution has been added.



## 2026-12-07 - Read-only Task Planner v1.0

### Implemented
- Added a deterministic offline planner consuming a user instruction and Screen Model v1.1.
- Added a versioned `wave.task_plan` v1.0 JSON Schema.
- Added capture freshness checks, role-constrained target matching, candidate scores, evidence IDs and ambiguity/blocker reporting.
- Plan targets and bounds are copied from existing Screen Model elements; stale/unknown model versions are rejected.
- Added Ctrl+Shift+P and a system-tray action to review a proposal; saves `diagnostics/latest_task_plan.json`.
- Added tests for grounded targets, exact bounds, input/control role matching, ambiguity, missing targets, stale captures, unsupported model versions, inferred labels and empty instructions.

### Safety boundary
- Planning is not execution. Approval is always required and never marked granted by the planner.
- No mouse/keyboard executor, browser automation or application interaction has been added.
- v1.0 proposes at most one target on the current screen; multi-screen task decomposition is not supported.


## 2026-12-07 - Multi-step Task Planner (schema 1.1)

### Implemented
- Upgraded the read-only planner to parse ordered action phrases such as `type into Email and then click Continue`.
- Matched each action against the correct role class (input versus interactive control).
- Added step dependencies, per-action target candidates, copied evidence IDs and target labels.
- Added requested-versus-planned action counts and a current-screen-only scope marker.
- If an action is ambiguous, inferred or missing, planning stops at that point. Earlier grounded steps are retained as an incomplete prefix with an explicit blocker.
- Requested input values are not copied into target labels or plan candidates.
- Updated the task plan schema to version 1.1 and expanded regression coverage.
- Updated the task-plan dialog and documentation.

### Safety and scope
- All steps still require explicit approval; no executor has been introduced.
- The planner only references controls present in the supplied Screen Model.
- It does not predict future screens. After a visible UI transition, capture a fresh model and replan.


## 2026-12-07 - Screen Transition Manager (workflow session v1.0)

### Implemented
- Added a stateful manager that retains the original multi-action instruction across screen changes.
- Plans one action at a time against the current Screen Model, then waits for the user to perform and confirm that step manually.
- Requests a fresh capture after confirmation and verifies its timestamp is newer before continuing.
- Replans the next action against the newly captured Screen Model; it does not reuse old coordinates or infer future-page controls.
- Fingerprints active-window and canonical element evidence to record whether the semantic screen changed.
- Adds retry-scan handling when the next target is not yet visible, plus workflow cancellation and completion states.
- Persists session state in `diagnostics/latest_workflow.json` and the current proposal in `diagnostics/latest_task_plan.json`.
- Added unit tests for fresh-screen continuation, stale capture rejection, missing-target retry, completion and cancellation.

### Safety boundary
- WAVE still does not click, type, submit or otherwise interact with desktop applications.
- The user performs each proposed action and confirms it before WAVE captures and plans the next action.
- Every next-step target must be present in the fresh Screen Model.


## 2026-12-07 - Controlled Action Executor v1.0

### Implemented
- Added a Windows-only executor for one left-click at the centre of a directly observed target.
- Added an explicit per-step approval dialog, with a separate manual-completion path and cancellation.
- Revalidates Screen Model v1.1, capture age (maximum five seconds), foreground-window title, target ID, directly observed label, evidence IDs, actionable role and screen bounds immediately before sending the click.
- Refuses inferred labels, missing evidence, stale captures, changed foreground applications, unsupported operations and out-of-screen coordinates.
- Records execution metadata in the workflow session and requests a fresh capture before planning the next action.
- Failed validation does not advance the workflow; it requests a fresh capture and replans the same action.
- Added unit tests for approved clicks and key refusal conditions.

### Current execution boundary
- Supported: click a visible control; click an input to focus it.
- Not supported: typing text, keyboard shortcuts, scrolling, drag-and-drop, form submission, browser automation or batch execution.
- Every click requires its own explicit approval. Manual execution remains available.
- A click can trigger an application-side effect; users must inspect the target and foreground application before approval.

### Verification
- GitHub Actions is the required integration check for this commit. Desktop click behavior still needs a local Windows test with a harmless target such as a Notepad menu item.


## 2026-12-07 - Target matching precision fix

### Problem observed
- A request to click the visible Sign in button was blocked as ambiguous despite one apparent target.
- The prior matcher rewarded target-token overlap without sufficiently penalizing unrelated words in longer labels. It also treated multiple actionable UIA records at the same physical location as separate candidates.

### Changes
- Replaced target-only overlap scoring with Jaccard similarity so exact labels outrank broader labels such as Sign in with Google.
- Preserved the word "in" during target matching because it is semantically meaningful in labels such as Sign in.
- Added geometry-aware duplicate consolidation for candidates with the same role and normalized label whose hitboxes substantially overlap and whose centres are close.
- Keeps separate controls at different screen positions ambiguous; no arbitrary first-match selection is introduced.
- Added regression tests for exact-versus-qualified labels, duplicate records at one physical control, and genuinely separate same-label controls.


## 2026-12-07 - Ctrl+I instruction shortcut and OCR text clicks

### Implemented
- Changed the global workflow/instruction shortcut from Ctrl+Shift+P to Ctrl+I; retained Ctrl+Shift+Space for screen questions and all other hotkeys.
- Updated workflow documentation and architecture references to use Ctrl+I.
- Changed OCR extraction from isolated word boxes to line-level text regions so multi-word browser labels can be matched and clicked as one target.
- Extended click planning to consider high-confidence OCR text regions (minimum confidence 0.65) when the user explicitly requests a click.
- Added a distinct `click_text` operation. The executor requires exact direct OCR evidence and confidence >= 0.65, while retaining capture freshness, foreground-window, target identity, evidence and screen-bound checks.
- Added an explicit approval warning that OCR can locate visible text but cannot verify that it is a hyperlink or clickable element.
- Added planner and executor regression tests for OCR text targets and low-confidence rejection.

### Limitations
- Semantic UI Automation hyperlinks and controls remain preferred because their control role is observable.
- OCR-only text clicks are coordinate clicks on the visible text region. Some browser text is not interactive; WAVE cannot infer link semantics from pixels alone.
- The user must inspect the target and approve each click individually.


## 2026-12-07 - Foreground-only target discovery and stable revalidation

### Problems addressed
- UI Automation was enumerating the foreground window and then other visible top-level windows. Duplicate Sign In labels from background browser windows could therefore make a foreground target appear ambiguous.
- The planner treated words such as "top" as label text rather than spatial qualifiers.
- The executor rebuilt the Screen Model immediately before clicking and trusted the generated element ID. UIA traversal order can change between scans, so an ID can refer to another control even when the visible screen has not changed.

### Changes
- UI Automation now enumerates only the current foreground window. If no foreground window handle can be wrapped, UIA target discovery is skipped rather than searching background windows.
- Added positional qualifiers: top/upper, bottom/lower, left/leftmost and right/rightmost. These select among equally strong semantic label matches based on observed bounding-box centres. If the qualifier does not distinguish candidates, WAVE still asks for clarification.
- The executor now checks the planned label, role and original position. If the generated ID disappeared, points to another element or moved away from the planned position, it searches for an exact-label, same-role target close to the original bounds.
- Revalidation does not use label-only matching. It requires a nearby original position and direct UIA/OCR evidence. If the match is absent or not unique, no click is sent.
- Execution results report the resolved current element ID separately from the originally planned ID.
- Added regression tests for foreground-only UIA enumeration, top-position disambiguation, UIA ID reordering, and rejection of same-label controls far from the planned position.

### Validation
- GitHub Actions must pass before the change is considered validated. The real browser sign-in scenario still needs a local Windows test.


## 2026-12-07 - Flexible visible-text click targeting

### Problem addressed
- Instructions such as `click top 'Sign In' buttton` could fail because a misspelled generic descriptor was treated as part of the target label.
- Click planning excluded ordinary visible text unless it was high-confidence OCR or marked actionable by UI Automation.
- Multiple same-label occurrences were reported as ambiguous without a direct way for the user to choose one.

### Changes
- Generic UI descriptors are removed from target matching, including common near-miss spellings such as `buttton`.
- Click matching now considers directly observed text nodes from OCR and UI Automation, including non-actionable UIA text nodes.
- Removed the fixed OCR confidence cutoff for explicit text clicks. Direct evidence, valid bounds, fresh capture, foreground-window identity and explicit approval are still required.
- When multiple matches remain, WAVE presents a list with each candidate's label, screen position, role and element ID. The user's selection becomes the proposed target.
- The approval dialog remains mandatory; this change does not make clicks automatic.
- Added regression coverage for misspelled descriptors, low-confidence OCR text, UIA text nodes and explicit selection among duplicate controls.

### Limitations
- Clicking a text region does not prove that it is interactive. The click may have no effect if the text is not a link or control.
- OCR can misread text. The approval step remains important, especially for low-confidence detections.
- If the intended text is not detected at all, WAVE cannot safely invent its coordinates.


## 2026-12-07 - Fresh instruction capture handoff and automatic target retries

### Problems addressed
- The background scanner continued running while the Ctrl+I instruction dialog was open. A scan could therefore record the dialog text and dialog window as the active screen.
- The workflow planner used the most recently stored snapshot immediately after the dialog closed, even if that snapshot had been captured while the dialog was open.
- Intermittent OCR/UI Automation misses required the user to manually press Scan again and retry.

### Changes
- Workflow instructions are now held pending until a capture starts after the instruction dialog has closed.
- Captures timestamp their start before screen acquisition, rather than after it, so an in-flight scan from the dialog cannot pass the freshness check.
- The workflow planner starts from that post-dialog capture, not from the previously cached snapshot.
- If a requested target is absent, WAVE automatically requests up to two subsequent fresh captures and replans. If the target remains missing, the existing retry/cancel prompt is shown.
- Automatic retries reset when the workflow advances to a new action.
- Added tests for capture timestamp ordering, rejecting pre-dialog captures, successful automatic target recovery, and the retry limit.

### Validation
- Pending GitHub Actions result.


## 2026-12-07 - Approved click handoff and target matching correction

### Problems addressed
- The modal approval dialog can become the foreground window. Executing immediately after the user clicks Approve can therefore fail foreground-window validation against the original application capture.
- The completion dialog incorrectly claimed WAVE never executed mouse or keyboard actions, even when the workflow had recorded a successful approved click.
- The same physical button can be observed as both a UI Automation control and an OCR text region. Role-sensitive deduplication could treat those records as separate targets.
- A broad label such as Sign In using Google should not compete with an exact Sign In label when the user requests Click on Sign In.

### Changes
- Approval now closes the modal dialog, timestamps the handoff and waits for a capture that began afterward. WAVE then revalidates the target and foreground application before sending one click.
- If fresh capture or execution validation fails, no click is sent and the same action is replanned.
- Completion reporting distinguishes approved clicks sent by WAVE from steps the user confirmed manually. It explicitly avoids claiming that a sent click proves the application action succeeded.
- Exact normalized target labels take precedence over longer qualified labels.
- Cross-source duplicate consolidation recognizes exact-labelled OCR/UIA observations of the same physical hitbox and prefers an actionable semantic control.
- Added regression tests for exact Sign In versus Sign In using Google, OCR/UIA duplicates, and execution provenance in workflow state.

### Verification
- GitHub Actions Run #85 passed: Python compilation succeeded and all 61 unit tests passed.


## 2026-12-07 - OCR coverage and controlled double-click actions

### Problems addressed
- A single Tesseract sparse-text pass could miss small or low-contrast labels. F9 requests could also be delayed if a scan was already running.
- The planner treated double-click language as an ordinary click and interpreted `open folder DSP` as a single selection.
- The workflow manager rebuilt each action instruction, so gesture intent needed to survive that reconstruction.
- Approval text and completion diagnostics described only single clicks.

### Changes
- Added a native-resolution OCR pass and a second 1.5x enlarged CLAHE contrast-enhanced pass. Both are grouped into line regions, mapped back to desktop coordinates, deduplicated by text and geometry, and ranked by confidence.
- Lowered the OCR word-confidence floor from 0.30 to 0.20 and raised the default retained text-region limit from 80 to 160.
- Replaced the worker's shared scan-request boolean with a thread-safe Event. F9/tray scan requests made during an active capture remain queued and bypass the normal polling delay after that capture. F9 is now logged explicitly.
- Added explicit `double_click` intent for `double-click NAME`, `click NAME twice`, `click two times on NAME`, and `open folder NAME`.
- Folder-open requests can only target directly observed actionable UI Automation controls. OCR-only text cannot be used to infer a folder.
- The executor sends two mouse clicks for an approved double-click, retaining the existing fresh-capture, foreground-window, exact-label, position, evidence and bounds validation.
- The workflow manager preserves the gesture while replanning. The approval dialog names the exact operation, and completion reporting counts physical mouse clicks accurately.
- Updated task-plan schema, README, architecture and environment example. Default `WAVE_MAX_OCR_ITEMS` is now 160.
- Added tests for enhanced OCR deduplication/coordinate scaling, thread-safe scan requests, double-click phrase parsing, folder-open planning, workflow intent retention and two-click execution.

### Current capability boundary
- Supported WAVE actions now include single click, double-click, and input focus. It still does not type text, press keyboard shortcuts, scroll, drag, or submit forms.
- Two-pass OCR costs more CPU time. On the user's i3 laptop, capture intervals may stretch while OCR is processing; the worker does not run scans concurrently.
- OCR and UI Automation still cannot guarantee access to every custom-rendered, protected, or inaccessible interface. F10 diagnostics remain the best way to identify whether a miss is in capture, OCR, UIA, matching, or execution.

### Verification
- GitHub Actions Run #108 passed on Windows: Python compilation succeeded and all 68 unit tests passed. Run: https://github.com/AadCode7/wave/actions/runs/47829511991


### Follow-up CI correction
- The first Windows Actions run compiled successfully and ran 68 tests; 67 passed. The only failure was a test assertion that assumed pynput's left-button value was the string `"left"`, while Windows correctly supplied its `Button.left` enum.
- Updated the test to assert the click count independently of the platform-specific button representation. No production-code change was needed for this failure.
- GitHub Actions Run #108 verified the corrected test commit successfully: all 68 unit tests passed.


## 2026-12-07 - Goal-level task decomposition and adaptive desktop actions

### Goal
Move WAVE beyond phrase-to-click matching. The system should understand a user's desired outcome, propose a sequence of smaller actions, ground each action in current screen evidence, and revise the remaining plan when the interface changes.

### Implemented
- Added `wave_app/task_interpreter.py`: optional Groq vision task decomposition using the user's goal, a screenshot and a bounded Screen Model summary. It returns a validated semantic action outline, never coordinates or element IDs.
- The initial plan is built in a background thread, reviewed as a numbered action outline, and persisted with its source and any fallback warning.
- Added semantic operations: `click`, `double_click`, `type_text`, `press_key`, and `scroll`.
- The executor supports exact user-supplied text entry into a directly observed input, a strict allowlist of navigation keys/chords, and scrolling capped at eight units. Each action has an independent approval dialog and fresh-capture/foreground-window checks.
- Added an adaptive replan after every confirmed step when Groq is configured. The interpreter receives completed steps, the previous unfinished outline and the new screen, then returns only remaining actions or an explicit goal-complete result. The workflow manager replaces only unfinished actions and retains the completed prefix.
- Added task-plan schema v1.2, action execution tests, semantic action normalization tests and workflow replan tests.
- The local parser remains available without Groq, but it is intentionally limited to explicit commands and does not provide full natural-language task understanding.

### Configuration
- Set `WAVE_ENABLE_GROQ=true`, `GROQ_API_KEY`, and `GROQ_MODEL` to a vision-capable Groq model that supports JSON response formatting. Without these settings, WAVE uses the local fallback.
- Screenshots are uploaded only for user-initiated task decomposition/replanning or screen Q&A, not ordinary background monitoring.
- Typing actions preview the text in the approval dialog. Do not include passwords or secrets in task instructions.

### Safety and current boundaries
- The model proposes semantic actions only. It cannot supply coordinates, element IDs, arbitrary code, shell commands or unapproved key combinations.
- The local planner binds only the current action to the latest Screen Model. Future targets are re-detected after each fresh capture.
- Each action requires approval. There is no unattended batch execution, drag-and-drop, arbitrary scripts, form submission or direct deletion operation.
- A successful input send does not prove that the application accepted it. The fresh screen is supplied to the next planning pass, but a dedicated outcome-verification classifier remains a future improvement.

### Verification
- GitHub Actions Run #157 passed on Windows: Python compilation succeeded and all 88 unit tests passed. Run: https://github.com/AadCode7/wave/actions/runs/47836899504


## 2026-12-08 - Fix Cloudflare 1010 responses from Groq

- Root cause identified from user diagnostics: Groq requests were sent through Python urllib without an explicit User-Agent, so urllib supplied its default Python-urllib signature. Cloudflare error 1010 identifies a browser/client-signature block.
- Added shared Groq HTTP request construction with the descriptive `WAVE-Desktop-Agent/1.0` User-Agent.
- Applied it to both task decomposition and screen-question requests, keeping the existing endpoint, bearer authentication, JSON payload, timeout and response handling unchanged.
- Added unit tests for the User-Agent, authorization header, JSON body and HTTP method.
- Verified by GitHub Actions Run #47999295946: Python compilation succeeded and all 101 unit tests passed. Run: https://github.com/AadCode7/wave/actions/runs/47999295946


## 2026-12-08 - One-step screen supervisor, exact-label grounding and Groq 429 handling

### Implemented
- Centralized Groq HTTP calls through groq_http.py, retaining the explicit WAVE User-Agent and adding bounded 429 retries.
- Reads Retry-After; when absent, checks Groq token/request reset headers. Short waits are retried up to two times. Longer reset windows are surfaced to the workflow instead of sleeping indefinitely.
- Applied the same 429 handling to task supervision and screen Q&A. Added a clear rate-limit response to screen questions.
- Reworked the Groq task interpreter to request exactly one next action rather than a multi-step outline. The offline local parser still preserves ordered explicit action sequences, so the no-Groq fallback retains its previous multi-step behaviour.
- Added a compact current-screen summary and a visible-target inventory containing directly observed text, role, actionability and coarse screen position.
- Reduced screenshot dimensions to a maximum width of 1280, JPEG quality to 60 and response budget to 650 tokens to lower per-step request size.
- Added conservative local reconciliation for small target-label paraphrases. The example Screen & Sleep is mapped to the observed Screen, sleep, & hibernate label before local target grounding.
- After each confirmed action and fresh capture, the supervisor receives the original goal and completed-step history, then proposes only the next action. Captures that predate the user's confirmation are discarded before they can trigger a supervisor call.
- After a missing target remains absent across the bounded scan retries, WAVE can ask for one replacement action using the latest screen.
- If the supervisor is rate-limited or returns no next action, WAVE does not mark the workflow complete or silently continue with an old outline.
- Added tests for 429 headers/retries/long quota resets, exact-label reconciliation, one-action fallback and blocked-step replacement.

### Architecture decision
- The existing ScreenTransitionManager remains the deterministic workflow state machine for now.
- LangGraph is a suitable next layer if workflow complexity warrants graph routing and checkpointing. The proposed shape is a local Observe node, one Supervisor node, local Ground/Validate, Approval interrupt, ActionExecutor, and fresh-screen Outcome Verification. Worker skills should propose actions only; the existing executor remains the sole input boundary.
- Groq calls remain event-driven at task start and after meaningful workflow transitions, not on ordinary background scans.

### Verification
- GitHub Actions Run #47999295946 passed: Python compilation succeeded and all 101 unit tests passed. Run: https://github.com/AadCode7/wave/actions/runs/47999295946

## 2026-12-08 - Hardened approved text entry and click verification

### Text-entry path
- The repository already had a basic type_text executor path. This update makes its input contract and reporting explicit and adds end-to-end coverage from Groq action normalization through ScreenTransitionManager to the Windows executor.
- A type_text action must resolve to a directly observed, actionable Screen Model input role. Interactive controls and buttons are not accepted as typing targets.
- The executor validates approval, capture age, foreground-window identity, target role, exact label, evidence, bounds and the text value before moving the mouse.
- Typing clicks the verified input once and types the exact approved single-line text at the current caret. It does not clear or replace existing field contents automatically.
- Text entry is capped at 2,000 characters. Newline, carriage-return, tab and other control characters are rejected; Enter and Tab remain separate explicitly approved key actions.
- Execution results record that the field was focused, one mouse click was sent, text was sent and the character count. The typed value itself is never added to the execution result.
- Workflow and task-plan diagnostic JSON recursively redact type_text value fields. The actual value remains in memory only while the approved action is pending.
- Approval copy now previews the exact value and explains the caret insertion, single-line limit and non-clearing behavior.
- Workflow completion reporting now counts the focus click and separately reports text-entry actions.

### Click verification
- Confirmed single-click execution still uses the centre of the currently revalidated target hitbox and sends exactly one left-click.
- Double-click still sends one controller call with count=2 and reports two physical clicks.
- Added regression coverage for click count and coordinates, UIA ID reordering, stale/changed/far-away targets, duplicate nearby matches and no input on validation failures.
- Added an end-to-end typing workflow test plus tests that typing cannot target a button and that diagnostic output never stores typed values.

### Verification
- GitHub Actions Run #48022279131 passed: Python compilation succeeded and all 114 unit tests passed. Run: https://github.com/AadCode7/wave/actions/runs/48022279131

## 2026-12-08 - Automatic foreground refresh and Unicode typing

### Changes
- When the foreground application changes during the approval-to-execution handoff, WAVE now treats it as a transient context change: it requests a fresh scan, revalidates the pending step against the new screen, and does not interrupt the user with the generic execution-error dialog.
- The pending action is not marked complete and is never automatically sent to a different foreground application. The refreshed step still requires approval.
- Production text entry now uses the Windows SendInput Unicode path, which is independent of the active keyboard layout and supports non-ASCII characters. A short focus-settle delay follows the input click.
- Renamed the result field from input_focus_verified to input_focus_requested. WAVE cannot infer that a field truly accepted focus merely because a click was sent.
- Added regression coverage for the production Unicode dispatch path.

### Limitations
- The existing scroll operation is already available to the supervisor and executor. It currently sends a bounded wheel event at the centre of the screen; selecting a specific scrollable pane is a separate enhancement.
- Automated tests use fake desktop controllers. A live Windows application test is still required to establish that a particular control accepts text.

 
## 2026-12-08 - Separate application context from screen controls

### Changes
- Screen capture now records a bounded inventory of visible top-level Windows application windows, including title, process ID, minimized state and foreground status. This inventory is contextual metadata, not a set of clickable controls.
- Windows UI Automation retains blank Edit controls and keyboard-focusable Document controls. These are important observations for empty editors such as a new Notepad document, where OCR has no text to detect.
- The Screen Model exposes application-window context separately from visible screen elements, and its concise summary distinguishes foreground and background applications.
- The Groq supervisor prompt explicitly distinguishes application titles from interactive controls. It must not propose clicking or typing into a window title. The local normalizer also rejects a window title used as an action target.
- Added regression tests for blank editable surfaces, application context preservation and rejecting window titles as control targets.

### Current boundary
- Added an explicitly approved activate_window operation. It can only target an exact title in the latest application-window inventory; the executor resolves that title to one unique visible top-level window, restores it if minimized, requests foreground activation and verifies the resulting foreground title. It sends no text or click as part of activation.
- The workflow requires a fresh capture after activation. The supervisor must then select a control from the newly observed foreground screen.
- Blank UIA Edit controls are represented to the planner as an Editable text area semantic target. The executor accepts this label only when the target is an actionable Edit-role element with direct UIA evidence and verified bounds.

 
### Activation and blank-editor regression coverage
- Added tests for exact observed application-title activation, rejection of unobserved window titles, fresh-capture requirement, blank-edit planning and approved typing into a blank UIA Edit control.


## 2026-12-08 - LangGraph supervisor and grounding recovery

### Implemented
- Added LangGraph as the orchestration framework and introduced `wave_app/agent_graph.py`.
- The graph has explicit Observe, Screen Analyst, Supervisor, Ground, Recovery Supervisor and Finalize nodes with conditional routing.
- Observe rejects missing, malformed or unsupported Screen Models before reasoning.
- Screen Analyst acts as a specialist worker that extracts the foreground app, screen kind, visible/actionable target inventory, application-window context and uncertainties into a compact report.
- Supervisor consumes that report and reuses the existing Groq vision model and local fallback, retaining the one-next-action contract.
- Ground preflights click, double-click and type-text proposals against the exact current Screen Model through the deterministic task planner.
- If a Groq proposal cannot be grounded, the graph sends the concrete local validation failure back to the supervisor once and requests a replacement. A second failed proposal is returned as ungrounded and is not silently accepted by the executor.
- Rate-limit/deferred responses remain deferred and are never interpreted as task completion.
- The overlay now invokes the graph for initial task understanding and every screen-aware replan, in its existing background worker thread.
- The graph trace is logged and persisted in workflow diagnostics under `agent_graph`.
- The ScreenTransitionManager remains authoritative for action sequencing, approval, fresh captures, retry limits and cancellation. The ActionExecutor remains the only desktop input boundary.
- Added regression tests for successful grounding, recovery after a rejected target, invalid screen observations, deferred supervisor results and trace persistence.

### Architecture boundary
- LangGraph currently coordinates each reasoning decision. It does not replace the deterministic workflow manager or perform desktop I/O.
- Graph state is per invocation. Workflow progress continues to be persisted by the existing manager/diagnostics; a separate durable LangGraph checkpointer is intentionally not introduced yet.
- Workers propose semantic actions only. The executor still requires explicit approval and repeats local target, foreground, freshness and bounds validation before sending input.

### Verification
- Pending Windows GitHub Actions validation.


## 2026-12-08 - Groq 413 request-size recovery

### Implemented
- Reduced duplicated screen context sent to Groq. The concise screen summary carries the bounded exact-label inventory; the Screen Analyst report now contributes only a small set of additional semantic examples and uncertainties.
- Capped the prompt sections and completed-step history so long-running workflows cannot grow the request without bound.
- Reduced screenshot encoding to a maximum 1024-pixel width and a bounded JPEG byte budget.
- Added one controlled retry for HTTP 413 responses: resend the same grounded text context without the screenshot. If that request also fails, WAVE returns to its existing local fallback rather than claiming an action was planned.
- Added a regression test proving that a 413 response triggers exactly one text-only retry and that the successful response is still normalized and grounded normally.

## 2026-12-09 - Semantic Notepad canvas region and bounded target recovery

### Implemented
- Windows application-window inventory now includes the process executable name, top-level bounds and client-area bounds. HWND values remain private to local perception/execution.
- Added a narrowly scoped Notepad application profile. When the foreground executable is `notepad.exe` and UI Automation did not expose an Edit/Document surface, Screen Model construction adds a semantic `Notepad document canvas` input region based on the observed client rectangle.
- The region excludes a conservative top inset and window edges to avoid clicking title/tab/command chrome. A directly observed UIA editor always takes precedence.
- Local fallback typing now targets the semantic Notepad canvas when no UIA Edit control exists. The target is included in the supervisor's visible-target inventory and is grounded by the same deterministic planner and executor checks as other input regions.
- Added tests for app-profile region construction, UIA precedence, planner typing, fallback selection and executor target revalidation.
- The workflow manager now blocks a repeated identical operation/target proposal when the semantic screen has not changed, instead of entering another recovery cycle.
- Updated the Screen Model JSON Schema and architecture documentation.

### Design boundary
- This is a verified app-specific region adapter, not a CNN or a claim of generic screen understanding. The next visual-perception phase should add pluggable object/region proposals and fuse them with app identity, UI Automation and observed geometry.
- The profile region is only generated for a foreground `notepad.exe` process with valid client bounds. Other applications still require direct UIA input evidence or a future explicit app profile.
- Automated tests use mocked Windows metadata and controllers. A live Notepad test on Windows is still required.

### Verification
- GitHub Actions run [48242169805](https://github.com/AadCode7/wave/actions/runs/48242169805) passed: Python compilation succeeded and all 136 unit tests passed.

- OCR-only text inside the foreground title-bar strip is now retained as non-actionable `chrome_text`. This prevents caption words such as `Untitled` from becoming click/type targets; UIA evidence is unaffected.
- Added regression coverage for title-bar OCR filtering.

## 2026-12-09 - Switch task supervision from Groq to Gemini

### Implemented
- Added a dedicated Gemini Developer API transport using the stable `generateContent` endpoint. The API key is sent in the `x-goog-api-key` header and is never embedded in the URL.
- Changed task supervision to use Gemini vision by default when configured. The default model is `gemini-3.8-flash`.
- Preserved the existing one-action JSON contract, bounded screenshot encoding, current Screen Model context, label normalisation, LangGraph grounding and approval/execution boundaries.
- Added one text-only retry if a Gemini request with a screenshot returns HTTP 413.
- Added bounded HTTP 429 retry handling. Short retry waits are honoured; long quota resets are returned as deferred work so the workflow does not loop or execute an ungrounded action.
- Retained legacy Groq environment fields for migration compatibility, but Gemini takes priority. If Gemini is not configured, WAVE uses the existing explicit local command parser.
- Added tests for Gemini request construction, configuration, image payload recovery and quota deferral.

### Setup required
- Create a Gemini API key in Google AI Studio and set `GEMINI_API_KEY` in the local, untracked `.env` file.
- Set `WAVE_ENABLE_GEMINI=true`. The sample configuration uses `gemini-3.8-flash`.
- No additional Python SDK dependency is required because the provider uses Python's standard-library HTTPS client.

### Verification
- GitHub Actions run [48252118423](https://github.com/AadCode7/wave/actions/runs/48252118423) passed after the Gemini supervisor, screen Q&A and overlay migration: Python compilation succeeded and all 144 unit tests passed.
- Documentation and final setup-message commits were pushed afterwards; their corresponding Actions runs are still processing.

- Migrated Ctrl+Shift+Space screen Q&A to the same Gemini transport and model configuration. Overlay task replanning gates, retry countdown and user-facing rate-limit messages now refer to Gemini; Groq is no longer required for either cloud feature.
- Added tests for Gemini screenshot Q&A response parsing and missing-key messaging.


## 2026-12-11 - First specialist worker: click targets only

### Implemented
- Added a Click Target Worker between the existing Supervisor and deterministic Ground nodes.
- Restricted this first worker phase to one semantic operation: click.
- The worker resolves a target only from labelled, actionable controls with direct UI Automation or DOM evidence. This includes buttons, links and semantically clickable text.
- OCR-only text, ordinary text, input fields, window titles, unlabelled regions and inferred targets are excluded.
- The worker reuses the deterministic task planner for exact-label matching, duplicate consolidation and ambiguity handling. It does not generate coordinates or interact with the desktop.
- Ground repeats the local plan against the worker's filtered Screen Model. A rejected Gemini proposal receives one recovery attempt; unresolved proposals are returned without an executable action.
- Existing approval, freshness checks and ActionExecutor validation remain the only path to desktop input.
- Added tests for button targeting, clickable text, OCR-only rejection, input exclusion, ambiguous labels, unsupported operations and graph routing.

### Deliberate scope
- Typing, double-clicking, keyboard input, scrolling, dropdown selection, submission and multi-action execution are not enabled through this specialist graph phase.
- A resolved target means WAVE found a unique, directly evidenced clickable element. It does not mean the click was executed or that the application completed the user's goal.
- GitHub Actions run [48727616634](https://github.com/AadCode7/wave/actions/runs/48727616634) passed: Python compilation succeeded and all 152 unit tests passed.
- Live Windows testing is still required before extending the worker's responsibilities.


## 2026-12-11 - Reset main to the smaller stable foundation

- Reset `main` to the exact starting commit of the existing `local` branch: `a9e8a9d19e28274840b9c1a090b6ed773e8ff4b0`.
- Left `local` and `checkpoint_no_worker` untouched.
- Preserved the original pre-reset main on `backup_main_before_reset_20261211`.
- Preserved the interim worker implementation based on the larger checkpoint on `backup_click_worker_on_checkpoint_20261211`.
- This foundation uses the earlier MSS capture backend rather than DXcam and keeps the core Screen Model, Gemini supervisor, task planner, workflow manager, approval policy and ActionExecutor.
- Later browser CDP and PharmaRAG-specific additions were intentionally left out so they can be reintroduced only when needed and tested incrementally.


## 2026-12-11 - Extend Click Target Worker to pointer actions

### Implemented
- Extended the specialist worker to handle single-click, double-click, right-click and scroll proposals.
- Explicit `double click` / `double-click` / `click twice` language forces a double-click.
- `open [name] folder` and `open folder [name]` are parsed as double-click intent. The worker also promotes `open [name]` to double-click when the foreground is the Windows desktop and the resolved target is a directly evidenced shell item (ListItem, TreeItem, shortcut, application, folder or directory).
- An ordinary `open` instruction on an application page remains a single click. A supervisor-proposed double-click without explicit intent or desktop/folder context is rejected.
- Right-click is enabled only for explicit user requests and only on labelled actionable UIA/DOM controls.
- Scroll is target-free, requires an explicit direction, and is bounded to 1-8 wheel units. The current executor scrolls at the centre of the captured screen.
- Added local fallback parsing, supervisor normalization, deterministic planning, LangGraph routing, task-plan schema support and approved Windows execution for right-click.
- Existing approval, screen freshness, foreground validation and ActionExecutor boundaries remain unchanged.

### Verification scope
- Added tests for double-click intent, desktop app shortcut opening, folder suffix parsing, single-click preservation for ordinary `open`, right-click intent, bounded scroll, local fallback parsing, graph routing and right-button dispatch.
- GitHub Actions run [48749844728](https://github.com/AadCode7/wave/actions/runs/48749844728) passed: Python compilation succeeded and all 174 unit tests passed.
- Live Windows testing is still required. In particular, confirm that the desktop exposes folder/app icons as UIA ListItem or TreeItem elements on this machine.
- Scroll currently targets the screen centre; scrollable-pane targeting is a later improvement.

## 2026-12-11: Text-only supervision and persistent control panel

- Removed screenshot/JPEG attachment from Gemini task supervision, Gemini screen questions and the optional Groq screen-question client. The providers receive structured text only.
- Updated the supervisor context to include task-relevant decoded labels, UI roles, actionable flags, and exact element bounds (x, y, width, height). The inventory is relevance-ranked against the user's current task and bounded to 30 targets for supervision / 24 for screen questions.
- Removed screenshot encoding and the HTTP 413 image-retry path from task supervision. Screen capture remains local for OCR, perception and explicitly requested local diagnostics.
- Added wave_app/control_panel.py, a slightly transparent right-side panel with task entry, screen questions, one-step action approval, manual completion, cancellation, retry/rescan, pause/resume, local diagnostics and quit.
- Replaced global hotkey registration with control-panel signals. The system-tray menu remains as a secondary access path.
- Made the panel focusable so users can type into its instruction and question fields. WAVE hides it before target-screen captures and approved input, then restores it with show-without-activation. Applied Windows capture exclusion to the panel as well as the visual overlay.
- Replaced modal per-step approval dialogs with a persistent panel action card. Separated the displayed proposal from the approved pending action so an unapproved proposal cannot trigger the execution handoff.
- Added repeated explicit double-click regression cases for double click, double-click on, click twice and click twice on instructions.
- Updated README and architecture documentation to describe text-only model requests and the right-side panel.
- Automated validation after the final focus-handoff code: Python compilation passed and all 175 unit tests passed in GitHub Actions run 48771340027. The workflow used a Windows runner. Live desktop interaction still needs confirmation: repeated double-clicks, panel typing, approval/cancellation and rescan.


## 2026-12-11: Capture timestamp freshness enforcement disabled

- Disabled the ActionExecutor five-second capture-age rejection and removed its timestamp parsing dependency.
- Disabled overlay timestamp ordering gates for instruction submission, approval handoff, screen questions, panel restoration and supervisor replanning.
- Changed ScreenTransitionManager to advance on the next completed scan event without comparing capture timestamps. Capture timestamps remain diagnostic metadata only.
- Preserved explicit per-action approval, foreground-window identity checks, Screen Model schema validation, exact target label/role/evidence/position checks, bounds validation and ambiguity rejection.
- Updated regression tests so an old timestamp does not block an approved action and a scan event with an unchanged timestamp can advance the workflow.
- Validation pending: Python compilation, complete unit suite and GitHub Actions.


## 2026-12-11: Remove remaining Screen Model freshness gates

- Removed the task planner's 30-second age limit and its missing/future timestamp rejection.
- Removed the LangGraph observer's requirement for a capture timestamp.
- Added regression tests proving a one-year-old timestamp and a missing timestamp do not block planning or graph supervision.
- Capture timestamps remain diagnostic metadata; target evidence, bounds, foreground validation and explicit approval remain enforced.
- CI validation pending.


## 2026-12-11: Repair double-click dispatch and enable Text Entry Worker

- Added a dedicated Text Entry Worker to the LangGraph path. It accepts `type_text` proposals only when a target is an actionable input with direct UIA/DOM evidence or a verified Notepad document-canvas profile.
- The worker preserves the exact user-supplied text, enforces the existing 2,000-character single-line limit, and grounds the target before the approval step.
- LangGraph now routes `type_text` proposals to Text Entry Worker rather than the Pointer Worker, which previously rejected all typing proposals.
- Updated the Gemini supervisor contract to distinguish pointer actions from text entry.
- Changed double-click dispatch from a single `click(count=2)` call to two separate left-button press/release cycles with a 100 ms interval. Approval and local target/foreground validation remain unchanged.
- Added worker, graph-routing and executor regression tests. CI validation pending.


## 2026-12-12: Desktop-wide perception rebuild, Phase 1

- Replaced foreground-only UIA enumeration with visible-window enumeration across the captured desktop.
- Skips minimized and off-screen windows; clips partially visible controls to desktop bounds; caps scanning at 30 windows, 500 controls per window and 1,500 controls total.
- Preserves each UIA observation's source window title and process name in the Screen Model.
- Increased the default Tesseract text-region budget from 160 to 500.
- OCR observations can now ground coordinate-based click, double-click and right-click actions. They remain labelled as OCR evidence, not semantic controls.
- Removed foreground-window identity as a global prerequisite for desktop coordinate actions. Application activation remains a distinct operation.
- Added tests for multiple visible windows, minimized/off-screen filtering, OCR target resolution, OCR double-click execution and provenance metadata.
- Browser DOM access and arbitrary blank-region typing are explicitly deferred to subsequent phases; image-based control recognition is deferred as requested.


## 2026-12-12: Enable keyboard worker and improve text-entry/scroll execution

### Implemented
- Added a dedicated Keyboard Worker to LangGraph. It accepts key presses only when the original user instruction explicitly requests the key, and verifies that the supervisor proposed the same key chord.
- Added local fallback parsing for explicit commands such as Press Enter and Press Ctrl+L, so keyboard input does not depend on Gemini being configured.
- Reused the ActionExecutor keyboard allowlist as the worker's source of truth. Unsupported key combinations and supervisor key substitutions are rejected before the approval card.
- Kept the Text Entry Worker restricted to directly observed editable inputs and the verified Notepad document-canvas profile. Fixed semantic canvas label revalidation so approved typing into a blank Notepad document can pass the executor's exact-label check.
- Changed scroll dispatch to use the current mouse pointer location, allowing the user to place the pointer over the intended pane. The screen centre is only a fallback when the pointer cannot be read or is outside the captured screen.
- Preserved one-action-at-a-time execution, explicit approval, text-only model context and the ActionExecutor as the sole Windows input boundary.

### Regression coverage
- Added tests for explicit keyboard worker validation, key substitution rejection, allowlist rejection, LangGraph keyboard routing, local key-command parsing, approved Enter dispatch, pointer-position scrolling and blank Notepad canvas typing.
- GitHub Actions run [48937527545](https://github.com/AadCode7/wave/actions/runs/48937527545) passed: Python compilation succeeded and all 197 unit tests passed. Live Windows testing is still required; automated tests cannot prove that every target application accepts the simulated keyboard input or scroll event.


## 2026-12-19: First-stage explicit multi-line workflows

### Implemented
- Preserved line breaks submitted through the WAVE control panel instead of flattening the entire instruction into one sentence.
- Added a deterministic multi-line parser: each non-empty line must contain exactly one supported desktop action. The parser retains each target label and its original order.
- Explicit multi-line sequences bypass Gemini's one-action supervisor for initial decomposition. This prevents the model from merging, shortening or substituting the user's listed targets.
- Each step is planned independently against the latest Screen Model. After approval and execution, WAVE captures a new screen before planning the next listed action.
- Exact-label mode accepts OCR text regions as coordinate targets, but rejects partial-label matches and inferred substitutions.
- Explicit sequences retain the user-provided action list; adaptive semantic replanning is disabled for that sequence. A missing target is retried against fresh captures and then blocked rather than silently replaced.
- Every action still requires its own approval. Batch execution remains disabled.

### Regression coverage
- Added tests for ordered parsing of two separate click lines.
- Added tests that reject malformed multi-line commands, accept exact OCR labels, reject partial-label substitutions, and advance to the second action using a fresh Screen Model.


## Visual attention scanning and predefined routines (2026-12-21)

The decorative full-screen whirlpool, rays, roaming focal point and animation timer have been removed. The transparent overlay now draws only a small WAVE status line; the right-side control panel remains the user-facing window. Decoration is not treated as perception.

OCR now scans four overlapping desktop regions in reading order (top-left, top-right, bottom-left, bottom-right), running native and contrast-enhanced Tesseract passes locally on each region. OCR coordinates are translated back into full-desktop coordinates and duplicate detections are merged. This gives the perception pipeline an explicit regional attention strategy while retaining the full desktop as the coordinate reference. No screenshot is sent to Gemini or Groq.

A new `wave_app/predefined_tasks.py` registry maps exact trigger phrases to code-defined routines. The `open_youtube` routine launches directly through the Windows Run dialog: Win+R, type `chrome https://www.youtube.com`, Enter. It no longer opens Chrome first, waits for startup, or uses Ctrl+L. It is deterministic and bypasses model-generated action planning. Registered routines are auto-started and execute through the existing local ActionExecutor, followed by a fresh screen scan. To add another routine, add its ID, trigger phrases, and fixed keyboard step list to `PREDEFINED_TASKS`; extend the executor only if the routine needs a new primitive.

Tests cover trigger resolution, routine step dispatch, and regional scan coverage. This is an initial local attention scan, not a trained human-vision model: screen semantics still come from OCR and UI Automation observations.


### Direct website launch shortcut (2026-12-21)

The Open YouTube routine now uses the Windows Run dialog (`Win+R`) to type `chrome https://www.youtube.com` and press Enter. This launches Chrome directly at the requested URL, avoids opening Chrome to a blank/new tab first, removes the fixed startup delay, and does not require Ctrl+L. The browser and destination remain explicitly configured in the predefined task registry. Tests assert the three-step shortcut and its combined browser-plus-URL command.

## Screen Graph, File Explorer Agent, Windows tools and local strategy memory

A checkpoint branch named `checkpoint_2` was created from the existing main branch before implementation work.

The main branch now includes:
- Screen Model v1.2 with a graph of application windows, controls, evidence-backed window membership and explicitly inferred spatial containment.
- Full UIA tree crawling on a configurable interval (default every 4 captures), with the focused editable field probe retained on every capture. Existing UIA bounds remain capped at 30 windows, 500 controls per window and 1,500 total.
- Optional local Chrome CDP DOM adapter, disabled by default. It reads visible page controls, roles, labels and input semantics from a locally enabled DevTools endpoint; it does not upload screenshots or DOM to Gemini/Groq.
- Deterministic File Explorer Agent routes explicit folder/file commands to structured local tools.
- Allowlisted Windows tools for directory listing, filename search, folder creation, file copy/move, opening paths and visible-window inventory. ActionExecutor and workflow manager route each operation through existing approval and fresh-screen behavior. No shell execution or arbitrary generated Python is introduced.
- Local SQLite task memory records successful goals and sanitized strategy descriptors, then retrieves similar workflows as advisory supervisor context. It excludes screenshots, typed payloads and raw tool arguments.
- Regression tests added for file-agent routing, Windows tools, local memory, Screen Graph and approval-gated tool execution.

Configuration:
- `WAVE_FULL_UIA_EVERY_N_SCANS=4`
- `WAVE_BROWSER_CDP_PORT=0` (disabled by default; set to 9222 only with a locally launched Chrome DevTools endpoint)

The current changes preserve the existing OCR, supervisor, worker, approval, workflow, predefined-task and ActionExecutor paths. Static review has been performed through the repository connector. A local clone and automated test run could not be completed in this environment because GitHub host resolution is unavailable to the shell; CI and live Windows integration remain unverified. OmniParser is deliberately not added.
