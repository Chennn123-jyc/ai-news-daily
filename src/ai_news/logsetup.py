"""日志配置：控制台 + 轮转文件双通道。"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

_CONSOLE_FMT = "%(asctime)s | %(levelname)-7s | %(name)-18s | %(message)s"
_FILE_FMT = "%(asctime)s | %(levelname)-7s | %(name)-18s | %(filename)s:%(lineno)d | %(message)s"
_DATE_FMT = "%Y-%m-%d %H:%M:%S"


def setup_logging(log_dir: Path, level: str = "INFO") -> Path:
    """初始化日志，返回日志文件路径。重复调用不会叠加 handler。"""
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "ai-news.log"

    root = logging.getLogger()
    if getattr(root, "_ai_news_configured", False):
        return log_file

    root.setLevel(logging.DEBUG)
    root.handlers.clear()

    console = logging.StreamHandler(stream=sys.stdout)
    console.setLevel(getattr(logging, level.upper(), logging.INFO))
    console.setFormatter(logging.Formatter(_CONSOLE_FMT, _DATE_FMT))

    file_handler = RotatingFileHandler(log_file, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(_FILE_FMT, _DATE_FMT))

    root.addHandler(console)
    root.addHandler(file_handler)
    root._ai_news_configured = True  # type: ignore[attr-defined]

    # 降低第三方噪声（本项目无第三方依赖，仅为稳妥）
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    return log_file
