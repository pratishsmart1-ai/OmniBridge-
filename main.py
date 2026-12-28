"""DroidDesk application entry point."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from config import APP_NAME, APP_VERSION, load_config
from interface.main_window import MainWindow
from utils.logging_setup import configure_logging


def _load_stylesheet() -> str:
    style_path = Path(__file__).resolve().parent / "assets" / "styles.qss"
    if style_path.is_file():
        return style_path.read_text(encoding="utf-8")
    return ""


def main() -> int:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    config = load_config()
    log_path = configure_logging(config.log_level)
    logger = logging.getLogger(__name__)
    logger.info("Starting %s v%s (log: %s)", APP_NAME, APP_VERSION, log_path)

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)

    qss = _load_stylesheet()
    if qss:
        app.setStyleSheet(qss)

    window = MainWindow(config)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
