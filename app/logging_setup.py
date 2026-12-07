"""Логи работ сервиса: файлы с отметками времени в STORAGE_DIR/logs.

Записи ведёт модуль logging «anon»: операции (скан, применение, восстанов-
ление, правки, БД), их длительность и ошибки. Файл ротируется, каталог
storage/ исключён из git.
"""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from .config import STORAGE_DIR

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
MAX_BYTES = 2 * 1024 * 1024
BACKUPS = 3


def setup_logging() -> logging.Logger:
    """Логгер работ сервиса: файл service.log с временем каждой записи."""
    logger = logging.getLogger("anon")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    log_dir = STORAGE_DIR / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(log_dir / "service.log", maxBytes=MAX_BYTES,
                                  backupCount=BACKUPS, encoding="utf-8")
    handler.setFormatter(logging.Formatter(LOG_FORMAT, DATE_FORMAT))
    logger.addHandler(handler)
    return logger
