# Wave - AI Screen Crawler

Wave is a Windows-first desktop perception prototype. Phase 1 observes the desktop, draws a transparent scanning overlay, extracts visible text, inspects accessible Windows controls, and builds a structured Screen Graph. It does **not** click or type.

## Phase 1 capabilities

- Transparent, borderless, click-through overlay with a moving whirlpool scan visualization.
- Desktop capture using MSS and local image-change measurement using OpenCV.
- Optional OCR using Tesseract through pytesseract.
- Optional Windows UI Automation through pywinauto, prioritising the foreground application.
- Raw Screen Graph plus a versioned normalized Screen Model with canonical elements, source evidence, normalized coordinates, role summaries and explicitly marked spatial inferences.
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
| Ctrl + Shift + Q | Quit |

The F10 audit writes `diagnostics/latest_capture.png`, `diagnostics/latest_screen_graph.json` (raw observations) and `diagnostics/latest_screen_model.json` (normalized interpretation), replacing the previous files. These may contain private on-screen content. Inspect them locally and do not share them unless you are comfortable exposing the contents.

## Understanding capture and recognition

There are three separate stages:

1. **Capture:** MSS obtains a desktop image. Successful `SCAN #...` entries with dimensions and elapsed time confirm that the capture call returned an image.
2. **Recognition:** Windows UI Automation and OCR turn the image/window into elements with text and bounding boxes. Look for `Windows UI Automation: N controls detected` and `OCR complete: N text regions detected`.
3. **Visual verification:** Press F10. Open the saved PNG and JSON. The PNG should match the desktop (excluding the overlay where Windows capture exclusion works). The raw graph contains extracted observations. The screen model adds canonical elements, evidence links, normalized coordinates, role counts and cautious label-to-input relationships marked as inferred. Compare a few coordinates with visible buttons or text. A high element count alone does not prove accuracy.

The normalized Screen Model is deterministic and local. Its concise `interpretation` section classifies the screen, lists the most relevant actionable controls, summarizes visible text and records uncertainties. Full evidence remains in `elements`. Its formal JSON Schema is maintained at `schemas/screen_model.schema.json`. It does not call an LLM. OCR/UIA evidence is retained, likely OCR/UIA duplicates are combined into one canonical element with both evidence records, and spatial label relationships are marked as inferred. The model schema is versioned (`wave.screen_model`, version `1.1`).\n\nThe overlay whirlpool is a visual representation of traversal priority, not a separate sensor and not proof that a region has been semantically understood. The current ordering prioritises clickable UIA controls, then other UIA controls and OCR text. It is a prioritised visual sweep, not a learned estimate of actual user frequency.

## Logging

`logs/wave.log` is capped at approximately 2 MB. When it reaches the limit, the active file is overwritten and logging starts again. No numbered backup logs are retained. Console output continues independently.

## Optional Groq vision

Configure `WAVE_ENABLE_GROQ=true`, `GROQ_API_KEY`, and `GROQ_MODEL` in `.env`. Choose a vision model currently available to your Groq account. Groq is called only when you ask a screen question. Screenshots sent for a question leave the computer; do not use this feature on confidential screens unless you intend to share that content with the provider.

## Tests

```powershell
python -m compileall -q run.py wave_app tests
python -m unittest discover -s tests -v
```

## Scope and limitations

Phase 1 is observation-only. It does not click, type, launch applications, dismiss dialogs, or execute tasks. OCR accuracy depends on Tesseract installation, language data, display scaling and screen content. UI Automation cannot inspect every custom-rendered or protected interface. Windows may restrict capture of secure desktop surfaces. The overlay uses Windows capture exclusion where supported; if that API is unavailable, the overlay may appear in captured frames.
