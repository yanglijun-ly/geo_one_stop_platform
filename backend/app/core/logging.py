"""日志初始化。"""

from __future__ import annotations

import sys
from pathlib import Path

from loguru import logger

from app.core.config import BACKEND_DIR

LOG_DIR = BACKEND_DIR / "logs"


def setup_logging(debug: bool = True) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger.remove()
    logger.add(
        sys.stderr,
        level="DEBUG" if debug else "INFO",
        format=(
            "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
            "<level>{level: <8}</level> | "
            "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - "
            "<level>{message}</level>"
        ),
    )
    logger.add(
        Path(LOG_DIR) / "app_{time:YYYY-MM-DD}.log",
        rotation="00:00",
        retention="14 days",
        encoding="utf-8",
        level="INFO",
    )


__all__ = ["logger", "setup_logging"]
