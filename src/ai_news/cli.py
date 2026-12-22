"""命令行入口。

退出码：
  0  成功（或当日简报已存在被安全跳过）
  1  未预期异常（已记录完整堆栈）
  2  流程级失败（信息源健康度不足 / 候选为空）
  3  参数错误
"""

from __future__ import annotations

import argparse
import logging
import sys
import traceback
from datetime import date
from pathlib import Path
from typing import List, Optional

from . import __version__
from .config import SETTINGS, SOURCES, Settings
from .logsetup import setup_logging
from .pipeline import PipelineError, SkipRun, run

EXIT_OK = 0
EXIT_UNEXPECTED = 1
EXIT_PIPELINE = 2
EXIT_USAGE = 3

LOGGER = logging.getLogger("ai_news.cli")


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def build_parser() -> argparse.ArgumentParser:
    root = _repo_root()
    parser = argparse.ArgumentParser(
        prog="ai-news-daily",
        description="AI 资讯日报采集脚本（纯标准库，无模型调用）",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--output-dir", type=Path, default=root / "output", help="简报输出目录")
    parser.add_argument("--state", type=Path, default=root / "state" / "seen.json", help="跨日去重指纹库")
    parser.add_argument("--log-dir", type=Path, default=root / "logs", help="日志与运行摘要目录")
    parser.add_argument("--date", type=str, default=None, help="指定简报日期 YYYY-MM-DD（默认今天）")
    parser.add_argument("--window-hours", type=int, default=SETTINGS.window_hours, help="主时间窗口（小时）")
    parser.add_argument("--fallback-hours", type=int, default=SETTINGS.fallback_hours, help="候选不足时的回补窗口（小时）")
    parser.add_argument("--min-healthy-ratio", type=float, default=SETTINGS.min_healthy_ratio,
                        help="必需信息源最低成功率，低于则判定失败")
    parser.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    parser.add_argument("--force", action="store_true", help="覆盖已存在的当日简报")
    parser.add_argument("--dry-run", action="store_true", help="不写正式简报，仅输出预览到日志目录")
    parser.add_argument("--list-sources", action="store_true", help="列出信息源配置后退出")
    return parser


def _parse_date(value: Optional[str]) -> Optional[date]:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise SystemExit(f"日期格式错误（应为 YYYY-MM-DD）: {value}") from exc


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list_sources:
        for src in SOURCES:
            flag = "可选" if src.optional else "必需"
            print(f"[{flag}] {src.name:<28} {src.kind:<4} w={src.weight:<4} {src.lang}  {src.url}")
        return EXIT_OK

    log_file = setup_logging(args.log_dir, args.log_level)
    LOGGER.info("ai-news-daily v%s 启动，日志文件：%s", __version__, log_file)

    settings = Settings(
        window_hours=args.window_hours,
        fallback_hours=args.fallback_hours,
        min_healthy_ratio=args.min_healthy_ratio,
    )

    try:
        target = _parse_date(args.date)
        output = run(
            output_dir=args.output_dir,
            state_path=args.state,
            log_dir=args.log_dir,
            settings=settings,
            target_date=target,
            force=args.force,
            dry_run=args.dry_run,
        )
        LOGGER.info("成功产出：%s", output)
        return EXIT_OK
    except SkipRun as exc:
        LOGGER.warning("跳过本次运行：%s", exc)
        print(f"::notice::{exc}")
        return EXIT_OK
    except PipelineError as exc:
        LOGGER.error("流程失败：%s", exc)
        print(f"::error::{exc}")
        return EXIT_PIPELINE
    except KeyboardInterrupt:
        LOGGER.warning("收到中断信号，退出")
        return EXIT_UNEXPECTED
    except Exception as exc:  # 未预期异常：记录完整堆栈后以非零码退出，让 CI 标红
        LOGGER.error("未预期异常：%s\n%s", exc, traceback.format_exc())
        print(f"::error::未预期异常 {type(exc).__name__}: {exc}")
        return EXIT_UNEXPECTED


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
