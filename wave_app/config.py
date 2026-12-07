"""Environment-backed application configuration."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _normalize_tesseract_path(value: str | None) -> str:
    """Normalize common Windows .env path escaping mistakes.

    python-dotenv interprets \\t inside double-quoted values as a tab. Recover
    the common accidental tab before 'esseract.exe'; single quotes or forward
    slashes in .env are still the recommended configuration.
    """
    path = (value or "").strip()
    if len(path) >= 2 and path[0] == path[-1] and path[0] in {"'", '"'}:
        path = path[1:-1]
    path = re.sub(r"\t(?=esseract\.exe$)", r"\\t", path, flags=re.IGNORECASE)
    return os.path.expandvars(os.path.expanduser(path))


@dataclass(frozen=True)
class AppConfig:
    capture_interval_ms: int = 1200
    overlay_fps: int = 45
    enable_ocr: bool = True
    enable_windows_ui: bool = True
    enable_groq: bool = False
    groq_api_key: str = ""
    groq_model: str = ""
    groq_timeout_seconds: int = 25
    ocr_language: str = "eng"
    tesseract_cmd: str = ""
    log_level: str = "INFO"
    log_file: str = "logs/wave.log"
    max_ocr_items: int = 160
    change_threshold: float = 3.0

    @classmethod
    def from_environment(cls) -> "AppConfig":
        try:
            from dotenv import load_dotenv
            load_dotenv(override=False)
        except ImportError:
            pass

        return cls(
            capture_interval_ms=max(500, int(os.getenv("WAVE_CAPTURE_INTERVAL_MS", "1200"))),
            overlay_fps=min(60, max(15, int(os.getenv("WAVE_OVERLAY_FPS", "45")))),
            enable_ocr=_as_bool(os.getenv("WAVE_ENABLE_OCR"), True),
            enable_windows_ui=_as_bool(os.getenv("WAVE_ENABLE_WINDOWS_UI"), True),
            enable_groq=_as_bool(os.getenv("WAVE_ENABLE_GROQ"), False),
            groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
            groq_model=os.getenv("GROQ_MODEL", "").strip(),
            groq_timeout_seconds=max(5, int(os.getenv("GROQ_TIMEOUT_SECONDS", "25"))),
            ocr_language=os.getenv("WAVE_OCR_LANGUAGE", "eng").strip() or "eng",
            tesseract_cmd=_normalize_tesseract_path(os.getenv("TESSERACT_CMD")),
            log_level=os.getenv("WAVE_LOG_LEVEL", "INFO").upper(),
            log_file=os.getenv("WAVE_LOG_FILE", "logs/wave.log"),
            max_ocr_items=max(20, int(os.getenv("WAVE_MAX_OCR_ITEMS", "160")) ),
            change_threshold=max(0.5, float(os.getenv("WAVE_CHANGE_THRESHOLD", "3.0"))),
        )

    @property
    def groq_ready(self) -> bool:
        return bool(self.enable_groq and self.groq_api_key and self.groq_model)

    def safe_summary(self) -> dict[str, object]:
        return {
            "capture_interval_ms": self.capture_interval_ms,
            "ocr": self.enable_ocr,
            "windows_ui": self.enable_windows_ui,
            "groq_enabled": self.enable_groq,
            "groq_configured": self.groq_ready,
            "ocr_language": self.ocr_language,
            "log_level": self.log_level,
        }
