"""Console logging with a bounded, self-overwriting log file."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


def configure_logging(level: str = "INFO", log_file: str = "logs/wave.log") -> None:
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    if root.handlers:
        return

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    root.addHandler(console)

    try:
        path = Path(log_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Once the active log reaches 2 MB, truncate and start a fresh log.
        # backupCount=0 deliberately prevents an ever-growing archive.
        file_handler = RotatingFileHandler(
            path, maxBytes=2_000_000, backupCount=0, encoding="utf-8"
        )
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
    except OSError:
        root.exception("Could not create log file; console logging remains enabled")


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
