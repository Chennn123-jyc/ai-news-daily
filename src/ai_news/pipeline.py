"""主流程编排：抓取 → 过滤 → 去重 → 分类 → 排序 → 渲染 → 落盘 → 更新指纹库。

异常处理原则：
- 单个源失败只记录并计入健康度，不中断整体；
- 健康度不达标、候选为空等「环境性失败」抛出 PipelineError，由 CLI 转成明确退出码；
- 写文件一律走临时文件 + 原子替换，避免产生半截简报。
"""

from __future__ import annotations

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from . import classify as clf
from . import state as state_mod
from .config import SETTINGS, SOURCES, Settings, Source
from .dedup import dedup_cross_day, dedup_same_day
from .models import Article, RawItem, SourceResult
from .net import FetchError, fetch_bytes
from .parsers import ParseError, parse_source
from .render import render_report
from .textutil import (
    canonical_url,
    clean_html,
    extract_numbers,
    normalize_title,
    strip_boilerplate,
    title_tokens,
)
from .timeutil import fmt_dt, get_tz, now_in, to_utc

LOGGER = logging.getLogger("ai_news.pipeline")


class PipelineError(RuntimeError):
    """流程级失败（健康度不足、候选为空等）。"""


class SkipRun(RuntimeError):
    """无需执行（当日简报已存在且未强制覆盖）。"""


# ---------------------------------------------------------------------------
# 抓取
# ---------------------------------------------------------------------------


def fetch_one(source: Source, settings: Settings) -> Tuple[SourceResult, List[RawItem]]:
    start = time.monotonic()
    attempts = settings.http_retries
    try:
        data = fetch_bytes(
            source.url,
            timeout=source.timeout,
            retries=settings.http_retries,
            backoff=settings.http_backoff,
        )
        items = parse_source(source.kind, data)[: source.max_items]
        elapsed = time.monotonic() - start
        LOGGER.info("源成功 %-26s 条目=%-3d 耗时=%.2fs", source.name, len(items), elapsed)
        return SourceResult(source.name, source.url, True, len(items), elapsed, attempts), items
    except (FetchError, ParseError) as exc:
        elapsed = time.monotonic() - start
        LOGGER.error("源失败 %-26s %s: %s", source.name, type(exc).__name__, exc)
        return SourceResult(source.name, source.url, False, 0, elapsed, attempts, str(exc)), []
    except Exception as exc:  # 兜底：任何未预期异常都不应让整个任务崩掉
        elapsed = time.monotonic() - start
        LOGGER.exception("源异常 %s", source.name)
        return (SourceResult(source.name, source.url, False, 0, elapsed, attempts,
                             f"{type(exc).__name__}: {exc}"), [])


def fetch_all(sources: Sequence[Source], settings: Settings) -> Tuple[List[SourceResult], List[Tuple[Source, RawItem]]]:
    results: List[SourceResult] = []
    pairs: List[Tuple[Source, RawItem]] = []
    with ThreadPoolExecutor(max_workers=settings.max_workers) as pool:
        future_map = {pool.submit(fetch_one, src, settings): src for src in sources}
        for future in as_completed(future_map):
            src = future_map[future]
            try:
                result, items = future.result()
            except Exception as exc:  # 理论上不会发生，防御性兜底
                LOGGER.exception("抓取任务异常 %s", src.name)
                results.append(SourceResult(src.name, src.url, False, 0, 0.0, 0, f"{type(exc).__name__}: {exc}"))
                continue
            results.append(result)
            pairs.extend((src, item) for item in items)
    return results, pairs


def check_health(results: Sequence[SourceResult], sources: Sequence[Source], settings: Settings) -> None:
    required = {s.name for s in sources if not s.optional}
    ok_required = [r for r in results if r.ok and r.name in required]
    ratio = len(ok_required) / max(1, len(required))
    LOGGER.info("健康度：必需源 %d/%d 成功（%.0f%%），阈值 %.0f%%",
                len(ok_required), len(required), ratio * 100, settings.min_healthy_ratio * 100)
    if ratio < settings.min_healthy_ratio:
        failed = [f"{r.name}({r.error})" for r in results if not r.ok and r.name in required]
        raise PipelineError(
            f"必需信息源成功率 {ratio:.0%} 低于阈值 {settings.min_healthy_ratio:.0%}，失败源：{'; '.join(failed)}"
        )


# ---------------------------------------------------------------------------
# 归一化与过滤
# ---------------------------------------------------------------------------


def build_articles(pairs: Sequence[Tuple[Source, RawItem]], now: datetime) -> Tuple[List[Article], dict]:
    stats = {"no_date": 0, "not_ai": 0, "bad_url": 0, "marketing": 0, "ok": 0}
    articles: List[Article] = []
    for source, raw in pairs:
        title = normalize_title(raw.title)
        if not title:
            continue
        url = (raw.url or "").strip()
        if not url.startswith(("http://", "https://")):
            stats["bad_url"] += 1
            continue
        published = to_utc(raw.published_at)
        if published is None:
            stats["no_date"] += 1
            LOGGER.debug("缺少发布时间，跳过: %s - %s", source.name, title)
            continue
        summary = strip_boilerplate(clean_html(raw.summary))
        # 部分源只给「点击查看原文」这类占位摘要，视为无摘要
        if len(summary) < 15 or "点击查看原文" in summary:
            summary = ""
        if source.ai_filter and not clf.is_ai_related(title, summary):
            stats["not_ai"] += 1
            continue
        # 榜单/大会/评选类营销软文：仅对中文源生效，避免误伤英文媒体的会议报道
        if source.lang == "zh" and clf.is_marketing(title):
            stats["marketing"] += 1
            LOGGER.debug("营销类标题剔除: %s - %s", source.name, title)
            continue
        articles.append(
            Article(
                title=title,
                url=url,
                canonical_url=canonical_url(url),
                source=source.name,
                source_weight=source.weight,
                lang=source.lang,
                published_at=published,
                summary=summary,
                tokens=title_tokens(title),
                numbers=extract_numbers(title),
                category=source.default_category,
                points=raw.points,
                comments=raw.comments,
            )
        )
        stats["ok"] += 1
    LOGGER.info("归一化完成：可用 %d 条，跳过无日期 %d、非 AI %d、营销软文 %d、链接异常 %d",
                stats["ok"], stats["no_date"], stats["not_ai"], stats["marketing"], stats["bad_url"])
    return articles, stats


def filter_by_window(articles: Sequence[Article], now: datetime, hours: int) -> List[Article]:
    keep = [a for a in articles if a.age_hours(now) <= hours]
    LOGGER.info("时间窗口过滤（近 %d 小时）：%d → %d", hours, len(articles), len(keep))
    return keep


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def run(
    *,
    output_dir: Path,
    state_path: Path,
    log_dir: Path,
    settings: Settings = SETTINGS,
    target_date: Optional[date] = None,
    force: bool = False,
    dry_run: bool = False,
    sources: Sequence[Source] = SOURCES,
) -> Path:
    tz = get_tz(settings.tz_name)
    now = now_in(tz)
    today = target_date or now.date()
    report_path = output_dir / f"{today.isoformat()}.md"

    LOGGER.info("=" * 78)
    LOGGER.info("任务启动 | 目标日期=%s | 时区=%s | 输出=%s", today.isoformat(), settings.tz_name, report_path)
    LOGGER.info("信息源 %d 个，其中必需 %d 个", len(sources), len([s for s in sources if not s.optional]))

    if report_path.exists() and not force and not dry_run:
        raise SkipRun(f"当日简报已存在且未指定 --force，跳过以保护历史：{report_path}")

    started = time.monotonic()

    # 1) 抓取
    results, pairs = fetch_all(sources, settings)
    check_health(results, sources, settings)

    # 2) 归一化 + 过滤
    articles, build_stats = build_articles(pairs, now)
    if not articles:
        raise PipelineError("所有信息源均未产出可用条目")

    windowed = filter_by_window(articles, now, settings.window_hours)
    used_fallback = False
    if len(windowed) < settings.min_items_for_no_fallback:
        LOGGER.info("窗口内候选仅 %d 条，触发回补至近 %d 小时", len(windowed), settings.fallback_hours)
        windowed = filter_by_window(articles, now, settings.fallback_hours)
        used_fallback = True

    if not windowed:
        raise PipelineError("时间窗口内没有任何候选资讯，疑似信息源集体异常")

    candidate_count = len(windowed)

    # 3) 去重
    windowed, removed_same_day = dedup_same_day(windowed, settings.same_day_threshold)
    LOGGER.info("当日去重：剔除 %d 条，剩余 %d 条", removed_same_day, len(windowed))

    history = state_mod.build_history(state_path, output_dir, today)
    windowed, removed_cross_day, progress_count = dedup_cross_day(
        windowed, history, settings.cross_day_threshold, settings.cross_day_hard_threshold
    )
    LOGGER.info("跨日去重：剔除 %d 条，标记新进展 %d 条，剩余 %d 条",
                removed_cross_day, progress_count, len(windowed))

    if not windowed:
        raise PipelineError("去重后没有可写入的新资讯（可能全部为本周已报道内容）")

    # 4) 分类 + 排序 + 限量
    clf.apply_categories(windowed)
    ranked = clf.rank(windowed, now, settings.window_hours)
    selected = clf.limit_selection(
        ranked, settings.max_per_category, settings.max_per_source, settings.max_total
    )
    highlights = clf.pick_highlights(selected, settings.highlights, settings.highlights_max_per_source)
    LOGGER.info("分类排序完成：入选 %d 条（每类上限 %d、单源上限 %d、总上限 %d）",
                len(selected), settings.max_per_category, settings.max_per_source, settings.max_total)

    # 5) 渲染
    report = render_report(
        articles=selected,
        highlights=highlights,
        today=today,
        tz=tz,
        fmt_dt=fmt_dt,
        window_hours=settings.window_hours,
        used_fallback=used_fallback,
        fallback_hours=settings.fallback_hours,
        source_results=results,
        removed_same_day=removed_same_day,
        removed_cross_day=removed_cross_day,
        progress_count=progress_count,
        candidate_count=candidate_count,
        generated_at=now,
    )

    # 6) 落盘（原子写）
    if dry_run:
        preview = log_dir / f"preview-{today.isoformat()}.md"
        preview.parent.mkdir(parents=True, exist_ok=True)
        preview.write_text(report, encoding="utf-8")
        LOGGER.info("dry-run 模式，简报仅写入预览文件：%s", preview)
        target = preview
    else:
        output_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = report_path.with_suffix(".md.tmp")
        tmp_path.write_text(report, encoding="utf-8")
        tmp_path.replace(report_path)
        LOGGER.info("简报已写入：%s（%d 字节）", report_path, report_path.stat().st_size)
        target = report_path

        # 7) 更新指纹库
        state_mod.save_state(state_path, selected, today, settings.state_retention_days)

    # 8) 运行摘要
    summary = {
        "date": today.isoformat(),
        "generated_at": now.isoformat(),
        "elapsed_sec": round(time.monotonic() - started, 2),
        "selected": len(selected),
        "candidates": candidate_count,
        "removed_same_day": removed_same_day,
        "removed_cross_day": removed_cross_day,
        "progress": progress_count,
        "used_fallback": used_fallback,
        "build_stats": build_stats,
        "output": str(target),
        "sources": [asdict(r) for r in results],
    }
    log_dir.mkdir(parents=True, exist_ok=True)
    summary_path = log_dir / "run-summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    LOGGER.info("运行摘要：%s", summary_path)
    LOGGER.info("任务完成 | 入选 %d 条 | 总耗时 %.2fs", len(selected), time.monotonic() - started)
    return target
