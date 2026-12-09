"""Opt-in development override for Screen Model age checks.

This never disables screen evidence, target grounding, foreground verification,
or per-action approval. It only skips timestamp-age rejection while testing.
"""
from __future__ import annotations

import os


def screen_freshness_checks_skipped() -> bool:
    value = os.getenv("WAVE_SKIP_SCREEN_FRESHNESS_CHECKS", "").strip().casefold()
    return value in {"1", "true", "yes", "on"}
