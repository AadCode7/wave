"""Launch the Wave desktop perception overlay."""
from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from wave_app.config import AppConfig
from wave_app.logging_setup import configure_logging, get_logger
from wave_app.overlay import WaveOverlay
from wave_app.perception import PerceptionWorker, run_startup_diagnostics


def main() -> int:
    config = AppConfig.from_environment()
    configure_logging(config.log_level, config.log_file)
    logger = get_logger(__name__)

    logger.info("=" * 72)
    logger.info("WAVE SCREEN CRAWLER - PHASE 1")
    logger.info("Starting application")
    logger.info("Python: %s", sys.version.split()[0])
    logger.info("Platform: %s", sys.platform)
    logger.info("Configuration: %s", config.safe_summary())

    if sys.platform != "win32":
        logger.warning("This release targets Windows. Some features may be unavailable.")

    diagnostics = run_startup_diagnostics(config)
    for item in diagnostics:
        logger.info("[CHECK] %s: %s", item.name, item.message)

    app = QApplication(sys.argv)
    app.setApplicationName("Wave Screen Crawler")
    app.setOrganizationName("AadCode7")
    app.setQuitOnLastWindowClosed(False)

    worker = PerceptionWorker(config)
    overlay = WaveOverlay(config, worker, diagnostics)
    worker.start()
    overlay.show_overlay()

    logger.info("Application initialized. Hotkeys: F8 pause/resume, F9 scan, Ctrl+Shift+Space ask, Ctrl+Shift+Q quit.")
    logger.info("Initial capture will run once; later captures are on demand (F9 or workflow transitions). Press Ctrl+Shift+Q to exit.")
    exit_code = app.exec()

    logger.info("Application event loop stopped with exit code %s", exit_code)
    worker.stop()
    worker.wait(3000)
    logger.info("Shutdown complete")
    return exit_code


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        import logging
        logging.getLogger("wave_app").exception("Fatal application error")
        raise
