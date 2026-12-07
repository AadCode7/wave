# Wave - AI Screen Crawler

Wave is a Windows-first desktop perception prototype. Phase 1 observes the desktop, draws a transparent scanning-wave overlay, extracts visible text, inspects accessible Windows controls, and builds a structured Screen Graph. It does **not** click or type.

## Phase 1 capabilities

- Transparent, borderless, click-through overlay with an animated scanning wave.
- Desktop capture using MSS.
- Local image-change measurement using OpenCV.
- Optional OCR using Tesseract through pytesseract.
- Optional Windows UI Automation through pywinauto, with the foreground window detected through the Windows API.
- Structured screen observations with element bounds and detection source.
- Optional Groq vision questions, enabled only when explicitly configured.
- Console and rotating-file diagnostics.
- Global hotkeys and a system-tray menu.

## Requirements

- Windows 10/11 recommended.
- Python 3.10 or newer (64-bit recommended).
- Tesseract OCR installed separately for OCR. Download it from the official UB Mannheim Windows builds: https://github.com/UB-Mannheim/tesseract/wiki
- A Groq API key is optional. Local screen capture and detection work without it.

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

If PowerShell blocks activation, run the environment's Python directly:
```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py
```

### Tesseract configuration

Install Tesseract for Windows, then set its executable path in the local `.env` file. Example:

```dotenv
TESSERACT_CMD=C:\\Program Files\\Tesseract-OCR\\tesseract.exe
```

Use the actual path on your machine. Keep `.env` local; it is excluded from Git. On startup, Wave runs a Tesseract version check and reports whether the configured executable can be launched. If the check fails, verify that the file exists at that exact path and restart Wave.

## Run

```powershell
python run.py
```

The overlay is designed not to take mouse input. A tray icon is shown when Windows provides a system tray.

### Hotkeys

| Shortcut | Action |
|---|---|
| F8 | Pause / resume monitoring |
| F9 | Request an immediate scan |
| Ctrl + Shift + Space | Ask a question about the current screen (Groq required) |
| Ctrl + Shift + Q | Quit |

Right-click the Wave tray icon for the same basic controls.

## Optional Groq vision

1. Create an API key in the Groq console: https://console.groq.com/keys
2. Add the key to the local `.env` file.
3. Set `WAVE_ENABLE_GROQ=true`.
4. Set `GROQ_MODEL` to a vision model currently available to your Groq account.

The model is deliberately not hard-coded because provider model availability and free-tier limits can change. Groq is called only when you ask a screen question; it is not called for every capture. Screenshots sent for a question leave the computer, so do not use this feature on confidential screens unless you intend to share that content with the provider.

## Monitoring and diagnostics

Startup checks and runtime events are printed to the terminal and written to `logs/wave.log`. Look for:

- `[CHECK]` lines for dependency/configuration status.
- `Perception worker started` when the background scanner starts.
- `SCAN #...` for each successful capture and analysis cycle.
- `OCR complete` for detected text regions.
- `Windows UI Automation` for accessible desktop controls and the active foreground window.
- `Overlay updated` when the visual layer receives a new Screen Graph.
- Warnings identify optional components that are unavailable without stopping screen capture. UI Automation warnings are rate-limited so a persistent issue does not flood the log.

## Tests

Run the unit tests:
```powershell
python -m unittest discover -s tests -v
```

Run a syntax compilation check:
```powershell
python -m compileall -q run.py wave_app tests
```

## Scope and limitations

Phase 1 is observation-only. It does not click, type, launch applications, dismiss dialogs, or execute tasks. OCR accuracy depends on Tesseract installation, language data, display scaling and screen content. UI Automation cannot inspect every custom-rendered or protected interface. Windows may restrict capture of secure desktop surfaces. The overlay uses Windows capture exclusion where supported; if that API is unavailable, the overlay may be visible in captured frames.

## Privacy and safety

Screen capture is processed locally. The optional Groq feature sends the screenshot and extracted screen map to Groq only after a user question. API keys belong in `.env`, which is excluded from Git. Treat all on-screen text as untrusted content.

## Roadmap

- Phase 1: Screen perception and visual overlay.
- Phase 2: Safe mouse/keyboard interaction and browser/native control adapters.
- Phase 3: Task planning, verification and recovery.
- Phase 4: Multi-application workflows and persistent task state.
