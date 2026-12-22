"""Markdown 简报渲染。

输出结构与原模型版简报保持一致（今日要点 / 分类资讯 / 趋势观察），
并额外附带「采集与去重说明」便于排查。条目格式固定为：

    ### 标题
    - 来源：xxx ｜ 时间 ｜ [原文链接](url)

这样 state.parse_markdown_history 可以稳定回读历史，用于跨日去重。
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, tzinfo
from typing import Dict, List, Sequence

from .config import AI_STRONG_KEYWORDS, AI_WEAK_KEYWORDS, HOT_KEYWORDS, SECTION_ORDER
from .models import Article, SourceResult
from .textutil import contains_any, truncate


def _highlight_line(art: Article, tz: tzinfo, fmt_dt) -> str:
    digest = truncate(art.summary, 70) or "（无摘要）"
    tag = "（新进展）" if art.is_progress else ""
    return f"**{art.title}**{tag}（{art.source}，{fmt_dt(art.published_at, tz, '%m-%d %H:%M')}）— {digest}"


def _trend_lines(articles: Sequence[Article]) -> List[str]:
    """完全由当日数据统计得出的趋势描述，不做任何主观推断。"""
    if not articles:
        return ["今日未采集到符合条件的资讯，无法给出趋势观察。"]

    total = len(articles)
    lines: List[str] = []

    cat_counter = Counter(a.category for a in articles)
    top_cats = cat_counter.most_common(3)
    cat_text = "、".join(f"{name} {count} 条（{count / total:.0%}）" for name, count in top_cats)
    lines.append(f"**类别分布**：今日 {total} 条资讯中，{cat_text}。")

    src_counter = Counter(a.source for a in articles)
    top_srcs = src_counter.most_common(3)
    lines.append("**来源集中度**：条目最多的来源为 " + "、".join(f"{n}（{c} 条）" for n, c in top_srcs) + "。")

    keyword_counter: Counter = Counter()
    for art in articles:
        text = f"{art.title} {art.summary}"
        for kw in tuple(AI_STRONG_KEYWORDS) + tuple(AI_WEAK_KEYWORDS) + tuple(HOT_KEYWORDS):
            if contains_any(text, (kw,)):
                keyword_counter[kw.strip()] += 1
    hot = [(k, c) for k, c in keyword_counter.most_common(8) if c >= 2]
    if hot:
        lines.append("**高频主题词**：" + "、".join(f"{k}（{c}）" for k, c in hot[:6]) + "。")

    zh = sum(1 for a in articles if a.lang == "zh")
    en = total - zh
    lines.append(f"**语种构成**：中文 {zh} 条、英文 {en} 条。")

    progress = [a for a in articles if a.is_progress]
    if progress:
        lines.append(f"**延续性事件**：{len(progress)} 条为本周已报道事件的新进展。")

    return lines


def render_report(
    *,
    articles: Sequence[Article],
    highlights: Sequence[Article],
    today: date,
    tz: tzinfo,
    fmt_dt,
    window_hours: int,
    used_fallback: bool,
    fallback_hours: int,
    source_results: Sequence[SourceResult],
    removed_same_day: int,
    removed_cross_day: int,
    progress_count: int,
    candidate_count: int,
    generated_at: datetime,
) -> str:
    lines: List[str] = []
    lines.append(f"# AI 资讯日报 {today.isoformat()}")
    lines.append("")
    window_text = f"近 {window_hours} 小时"
    if used_fallback:
        window_text += f"（候选不足，已回补至近 {fallback_hours} 小时）"
    lines.append(
        f"> 生成时间：{fmt_dt(generated_at, tz, '%Y-%m-%d %H:%M:%S')}（{tz}）"
        f" ｜ 采集窗口：{window_text} ｜ 入选 {len(articles)} 条"
    )
    lines.append("")

    # 今日要点
    lines.append("## 今日要点")
    lines.append("")
    if highlights:
        for idx, art in enumerate(highlights, start=1):
            lines.append(f"{idx}. {_highlight_line(art, tz, fmt_dt)}")
    else:
        lines.append("- 今日未采集到符合条件的资讯。")
    lines.append("")

    # 分类资讯
    grouped: Dict[str, List[Article]] = {}
    for art in articles:
        grouped.setdefault(art.category, []).append(art)

    for category in SECTION_ORDER:
        items = grouped.get(category)
        if not items:
            continue
        lines.append(f"## {category}")
        lines.append("")
        for art in items:
            lines.append(f"### {art.title}")
            lines.append("")
            age_hours = art.age_hours(generated_at)
            time_note = fmt_dt(art.published_at, tz, "%Y-%m-%d %H:%M")
            if used_fallback and age_hours > window_hours:
                time_note += f"（近 {fallback_hours // 24} 日补充）"
            lines.append(f"- 来源：{art.source} ｜ {time_note} ｜ [原文链接]({art.url})")
            digest = truncate(art.summary, 200) or "（该源未提供摘要）"
            lines.append(f"- 摘要：{digest}")
            if art.is_progress:
                lines.append(f"- 新进展：{art.progress_note}")
            lines.append("")

    # 趋势观察
    lines.append("## 趋势观察")
    lines.append("")
    for line in _trend_lines(articles):
        lines.append(f"- {line}")
    lines.append("")

    # 采集与去重说明
    ok = [r for r in source_results if r.ok]
    failed = [r for r in source_results if not r.ok]
    lines.append("## 采集与去重说明")
    lines.append("")
    lines.append(
        f"- 信息源：共 {len(source_results)} 个，成功 {len(ok)} 个，失败 {len(failed)} 个；"
        f"原始候选 {candidate_count} 条。"
    )
    if failed:
        detail = "；".join(f"{r.name}（{r.error}）" for r in failed[:8])
        lines.append(f"- 失败源：{detail}")
    lines.append(f"- 当日去重剔除 {removed_same_day} 条。")
    lines.append(
        f"- 本周跨日去重剔除 {removed_cross_day} 条"
        + (f"，其中 {progress_count} 条因出现新进展而保留。" if progress_count else "。")
    )
    lines.append("- 本简报由脚本按固定规则生成：抓取 → 时间过滤 → 去重 → 分类 → 排序 → 落盘，未调用任何模型。")
    lines.append("")

    return "\n".join(lines)
