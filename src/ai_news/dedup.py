"""去重：当日去重 + 本周跨日去重。

当日去重：同一事件当天只保留权重最高、发布最新的一条。
跨日去重：与本周已生成的简报历史比对，剔除重复；仅当标题相似但出现了新的
数字/版本号（实质性新进展的强信号）时才保留，并标注「本周已报道过……」。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Dict, FrozenSet, List, Tuple

from .models import Article
from .textutil import similarity

LOGGER = logging.getLogger("ai_news.dedup")


@dataclass
class HistoryItem:
    """历史简报中已报道过的条目。"""

    title: str
    canonical_url: str
    tokens: FrozenSet[str]
    numbers: FrozenSet[str]
    date: str  # YYYY-MM-DD


def dedup_same_day(articles: List[Article], threshold: float) -> Tuple[List[Article], int]:
    """返回 (保留列表, 被剔除条数)。"""
    ordered = sorted(
        articles,
        key=lambda a: (a.source_weight, a.published_at, len(a.tokens)),
        reverse=True,
    )
    kept: List[Article] = []
    seen_urls: Dict[str, Article] = {}
    removed = 0

    for art in ordered:
        if art.canonical_url in seen_urls:
            removed += 1
            LOGGER.debug("当日 URL 重复剔除: %s", art.title)
            continue

        dup_of = None
        for other in kept:
            if similarity(art.tokens, other.tokens) >= threshold:
                dup_of = other
                break
        if dup_of is not None:
            removed += 1
            LOGGER.debug("当日相似剔除: %s ~ %s", art.title, dup_of.title)
            continue

        seen_urls[art.canonical_url] = art
        kept.append(art)

    return kept, removed


def dedup_cross_day(
    articles: List[Article],
    history: List[HistoryItem],
    threshold: float,
    hard_threshold: float,
) -> Tuple[List[Article], int, int]:
    """返回 (保留列表, 剔除条数, 标记为新进展的条数)。"""
    if not history:
        return articles, 0, 0

    history_urls = {h.canonical_url for h in history if h.canonical_url}
    kept: List[Article] = []
    removed = 0
    progressed = 0

    for art in articles:
        if art.canonical_url in history_urls:
            removed += 1
            LOGGER.debug("跨日 URL 重复剔除: %s", art.title)
            continue

        best_sim = 0.0
        best_item: HistoryItem = None  # type: ignore[assignment]
        for item in history:
            sim = similarity(art.tokens, item.tokens)
            if sim > best_sim:
                best_sim = sim
                best_item = item

        if best_item is None or best_sim < threshold:
            kept.append(art)
            continue

        # 标题高度相似 → 重点看是否出现新的数字/版本号：
        # 有新数字视为「同一事件的新进展」保留；否则一律剔除。
        # （版本号变化时 token 集合往往完全一致，所以数字判断必须优先于相似度硬阈值）
        near_identical = best_sim >= hard_threshold
        new_numbers = art.numbers - best_item.numbers
        if new_numbers:
            art.is_progress = True
            art.progress_note = (
                f"本周 {best_item.date} 已报道过相关事件（{best_item.title}），"
                f"本次新进展：标题出现新的版本/数据标记 {', '.join(sorted(new_numbers)[:3])}"
            )
            progressed += 1
            kept.append(art)
            LOGGER.debug("跨日保留为新进展(%.2f, near_identical=%s): %s", best_sim, near_identical, art.title)
        else:
            removed += 1
            LOGGER.debug("跨日相似剔除(%.2f, near_identical=%s): %s", best_sim, near_identical, art.title)

    return kept, removed, progressed
