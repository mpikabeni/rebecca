"""Journalisation : console + fichier tournant. Le token Telegram est masqué."""
from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path


class RedactFilter(logging.Filter):
    """Masque tout ce qui ressemble à un token de bot Telegram dans les logs."""

    PATTERN = re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{30,}\b")

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001
            return True
        if self.PATTERN.search(message):
            record.msg = self.PATTERN.sub("[TOKEN_MASQUÉ]", message)
            record.args = ()
        return True


def setup_logging(level: str, log_dir: Path) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s | %(levelname)-8s | %(name)s | %(message)s", "%Y-%m-%d %H:%M:%S")
    redact = RedactFilter()

    console = logging.StreamHandler()
    console.setFormatter(fmt)
    console.addFilter(redact)

    file_handler = RotatingFileHandler(
        log_dir / "bot.log", maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    file_handler.addFilter(redact)

    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(getattr(logging, level, logging.INFO))
    root.addHandler(console)
    root.addHandler(file_handler)

    for noisy in ("httpx", "httpcore", "apscheduler.executors.default", "aiogram.event"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
