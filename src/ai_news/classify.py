"""AI 相关性过滤、分类打标与重要性排序（纯规则，不调用任何模型）。"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Dict, List, Tuple

from .config import (
    AI_STRONG_KEYWORDS,
    AI_WEAK_KEYWORDS,
    CATEGORY_ORDER,
    CATEGORY_RULES,
    CLICKBAIT_KEYWORDS,
    HIGHLIGHT_CATEGORIES,
    HIGHLIGHT_MIN_WEIGHT,
    HOT_KEYWORDS,
    MARKETING_KEYWORDS,
    Source,
)
from .models import Article
from .textutil import contains_any

LOGGER = logging.getLogger("ai_news.classify")


def is_ai_related(title: str, summary: str) -> bool:
    """综合类源（IT之家 / OSCHINA 等）的 AI 相关性判定。

    规则（宁严勿松，避免把「相机出货」「超市被黑」这类新闻放进来）：
    - 标题命中强关键词 → 相关；
    - 标题命中弱关键词 且 摘要命中强关键词 → 相关；
    - 摘要命中 ≥2 个不同的强关键词 → 相关。
    """
    if contains_any(title, AI_STRONG_KEYWORDS):
        return True
    strong_in_summary = sum(1 for kw in AI_STRONG_KEYWORDS if contains_any(summary, (kw,)))
    if contains_any(title, AI_WEAK_KEYWORDS) and strong_in_summary >= 1:
        return True
    return strong_in_summary >= 2


def is_marketing(title: str) -> bool:
    """榜单/大会/评选类营销软文判定。"""
    return contains_any(title, MARKETING_KEYWORDS)


def _match_category(text: str) -> Tuple[str, str]:
    for category in CATEGORY_ORDER:
        for kw in CATEGORY_RULES.get(category, ()):
            if contains_any(text, (kw,)):
                return category, kw
    return "", ""


def classify(article: Article) -> Tuple[str, str]:
    """按「标题优先、摘要兜底」返回 (分类, 命中原因)。均未命中则用源级默认分类。"""
    category, reason = _match_category(article.title)
    if category:
        return category, f"标题命中「{reason}」"
    category, reason = _match_category(article.summary[:300])
    if category:
        return category, f"摘要命中「{reason}」"
    return article.category, "源级默认分类"


def heat_score(article: Article) -> float:
    """热度：社区互动 + 热点词加权 + 摘要完整度，标题党降权。"""
    heat = 1.0
    if article.points:
        heat += min(article.points, 300) / 100.0
    if article.comments:
        heat += min(article.comments, 200) / 200.0
    hits = sum(1 for kw in HOT_KEYWORDS if contains_any(f"{article.title} {article.summary}", (kw,)))
    heat += min(hits, 3) * 0.15
    if article.summary:
        heat += 0.1
    if article.is_progress:
        heat += 0.1
    if contains_any(article.title, CLICKBAIT_KEYWORDS):
        heat -= 0.35
    return max(heat, 0.2)


def recency_score(article: Article, now: datetime, window_hours: int) -> float:
    """时效：窗口内接近 1.0，接近窗口末尾衰减到 0.35。"""
    age = article.age_hours(now)
    if age >= window_hours:
        return 0.35
    return 1.0 - 0.65 * (age / window_hours)


def rank(articles: List[Article], now: datetime, window_hours: int) -> List[Article]:
    """综合排序：来源权重 × 热度 × 时效。"""
    for art in articles:
        art.score = round(
            art.source_weight * heat_score(art) * recency_score(art, now, window_hours), 4
        )
    return sorted(articles, key=lambda a: (a.score, a.published_at), reverse=True)


def apply_categories(articles: List[Article]) -> None:
    for art in articles:
        category, reason = classify(art)
        art.category = category
        art.category_reason = reason


def limit_selection(
    articles: List[Article],
    max_per_category: int,
    max_per_source: int,
    max_total: int,
) -> List[Article]:
    """按分类与来源双重限量，避免单一类别/单一来源刷屏。"""
    cat_counts: Dict[str, int] = {}
    src_counts: Dict[str, int] = {}
    kept: List[Article] = []
    for art in articles:
        if len(kept) >= max_total:
            break
        if cat_counts.get(art.category, 0) >= max_per_category:
            continue
        if src_counts.get(art.source, 0) >= max_per_source:
            continue
        cat_counts[art.category] = cat_counts.get(art.category, 0) + 1
        src_counts[art.source] = src_counts.get(art.source, 0) + 1
        kept.append(art)
    return kept


def _highlight_eligible(art: Article) -> bool:
    """要点准入：AI 核心内容 + （重点分类 或 高权重官方源），排除标题党与泛行业动态。"""
    if contains_any(art.title, CLICKBAIT_KEYWORDS):
        return False
    if not contains_any(art.title, AI_STRONG_KEYWORDS):
        return False
    return art.category in HIGHLIGHT_CATEGORIES or art.source_weight >= HIGHLIGHT_MIN_WEIGHT


def pick_highlights(articles: List[Article], count: int, max_per_source: int) -> List[Article]:
    """今日要点：先按准入规则筛选，再按得分取前 N 条，限制单来源条数，优先有摘要的条目。"""
    ordered = sorted(
        articles,
        key=lambda a: (bool(a.summary), a.score, a.published_at),
        reverse=True,
    )
    eligible = [a for a in ordered if _highlight_eligible(a)]
    if len(eligible) < count:
        LOGGER.info("要点准入条目不足（%d 条），放宽为按得分选取", len(eligible))
        eligible = ordered

    picked: List[Article] = []
    src_counts: Dict[str, int] = {}
    for art in eligible:
        if len(picked) >= count:
            break
        if src_counts.get(art.source, 0) >= max_per_source:
            continue
        src_counts[art.source] = src_counts.get(art.source, 0) + 1
        picked.append(art)
    return sorted(picked, key=lambda a: a.score, reverse=True)


def source_default_category(source: Source) -> str:
    return source.default_category
