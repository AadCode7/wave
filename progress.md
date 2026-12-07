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
