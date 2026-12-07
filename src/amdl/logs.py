"""日志：写到 ~/.honeycrisp/logs/honeycrisp.log（滚动，最多 5 × 2 MB），出了问题能翻。"""
from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

from amdl.appdirs import DATA_DIR, LOG_NAME

LOG_DIR = DATA_DIR / "logs"
_done = False


def setup(level: int = logging.INFO) -> Path:
    global _done
    path = LOG_DIR / LOG_NAME
    if _done:
        return path
    _done = True
    logger = logging.getLogger("honeycrisp")
    logger.setLevel(level)
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(path, maxBytes=2 * 1024 * 1024, backupCount=5, encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s"))
        logger.addHandler(fh)
    except OSError:
        pass
    return path
