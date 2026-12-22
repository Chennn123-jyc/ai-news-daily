#!/usr/bin/env python3
"""AI 资讯日报 —— 入口脚本。

用法：
    python run_daily.py                 # 生成今日简报到 output/YYYY-MM-DD.md
    python run_daily.py --dry-run       # 不落盘，仅写预览
    python run_daily.py --list-sources  # 查看信息源配置

只依赖 Python 3.9+ 标准库，无需 pip install。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from ai_news.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
