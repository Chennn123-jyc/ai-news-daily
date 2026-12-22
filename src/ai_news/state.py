"""历史指纹库：用于跨日去重。

两条来源互相兜底：
1. ``state/seen.json`` —— 脚本自己维护的结构化指纹（主）；
2. ``output/*.md`` —— 解析已生成的简报（兜底，兼容迁移前由模型生成的简报）。
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

from .dedup import HistoryItem
from .models import Article
from .textutil import canonical_url, extract_numbers, title_tokens

LOGGER = logging.getLogger("ai_news.state")

STATE_VERSION = 1
_MD_TITLE_RE = re.compile(r"^###\s+(.+?)\s*$")
_MD_LINK_RE = re.compile(r"\[原文链接\]\((https?://[^)\s]+)\)")
_MD_DATE_RE = re.compile(r"^#\s+AI 资讯日报\s+(\d{4}-\d{2}-\d{2})")


def week_monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def week_dates(today: date) -> List[date]:
    """本周一至昨天（今天不参与历史比对）。"""
    monday = week_monday(today)
    return [monday + timedelta(days=i) for i in range((today - monday).days)]


# ---------------------------------------------------------------------------
# state/seen.json
# ---------------------------------------------------------------------------


def load_state(path: Path) -> List[HistoryItem]:
    if not path.exists():
        LOGGER.info("状态文件不存在，跳过: %s", path)
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        raw_items = payload.get("items", [])
        items: List[HistoryItem] = []
        for raw in raw_items:
            items.append(
                HistoryItem(
                    title=raw.get("title", ""),
                    canonical_url=raw.get("url", ""),
                    tokens=frozenset(raw.get("tokens", [])),
                    numbers=frozenset(raw.get("numbers", [])),
                    date=raw.get("date", ""),
                )
            )
        LOGGER.info("从状态文件载入 %d 条历史指纹: %s", len(items), path)
        return items
    except (OSError, ValueError, TypeError) as exc:
        LOGGER.warning("状态文件损坏或无法读取，忽略(%s): %s", exc, path)
        return []


def save_state(path: Path, articles: Iterable[Article], today: date, retention_days: int) -> int:
    """把本次报道的条目并入状态文件，并清理过期记录。"""
    existing: List[dict] = []
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8")).get("items", [])
        except (OSError, ValueError):
            LOGGER.warning("状态文件损坏，将重建: %s", path)
            existing = []

    cutoff = (today - timedelta(days=retention_days)).isoformat()
    kept = [item for item in existing if str(item.get("date", "")) >= cutoff]

    known = {item.get("url") for item in kept}
    for art in articles:
        if art.canonical_url in known:
            continue
        kept.append(
            {
                "date": today.isoformat(),
                "title": art.title,
                "url": art.canonical_url,
                "tokens": sorted(art.tokens),
                "numbers": sorted(art.numbers),
                "category": art.category,
                "source": art.source,
            }
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(
        json.dumps({"version": STATE_VERSION, "items": kept}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    tmp.replace(path)  # 原子替换，避免写一半被读到
    LOGGER.info("状态文件已更新: %s（保留 %d 条，清理过期 %d 条）",
                path, len(kept), len(existing) - len([i for i in existing if str(i.get("date", "")) >= cutoff]))
    return len(kept)


# ---------------------------------------------------------------------------
# output/*.md 兜底解析
# ---------------------------------------------------------------------------


def parse_markdown_history(md_path: Path) -> List[HistoryItem]:
    try:
        text = md_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        LOGGER.warning("无法读取历史简报 %s: %s", md_path, exc)
        return []

    file_date = ""
    match = _MD_DATE_RE.search(text)
    if match:
        file_date = match.group(1)
    else:
        match = re.match(r"(\d{4}-\d{2}-\d{2})", md_path.stem)
        file_date = match.group(1) if match else ""

    items: List[HistoryItem] = []
    title: Optional[str] = None
    for line in text.splitlines():
        t_match = _MD_TITLE_RE.match(line)
        if t_match:
            title = t_match.group(1).strip()
            continue
        if title:
            l_match = _MD_LINK_RE.search(line)
            if l_match:
                url = l_match.group(1)
                items.append(
                    HistoryItem(
                        title=title,
                        canonical_url=canonical_url(url),
                        tokens=title_tokens(title),
                        numbers=extract_numbers(title),
                        date=file_date,
                    )
                )
                title = None
    return items


def load_markdown_history(output_dir: Path, dates: Sequence[date]) -> List[HistoryItem]:
    items: List[HistoryItem] = []
    for d in dates:
        md_path = output_dir / f"{d.isoformat()}.md"
        if md_path.exists():
            parsed = parse_markdown_history(md_path)
            LOGGER.info("从历史简报 %s 载入 %d 条", md_path.name, len(parsed))
            items.extend(parsed)
    return items


def build_history(state_path: Path, output_dir: Path, today: date) -> List[HistoryItem]:
    """合并状态文件与本周历史简报，按 URL 去重。"""
    dates = week_dates(today)
    from_state = [h for h in load_state(state_path) if h.date in {d.isoformat() for d in dates}]
    from_md = load_markdown_history(output_dir, dates)

    merged: List[HistoryItem] = []
    seen = set()
    for item in from_state + from_md:
        key = item.canonical_url or item.title
        if key in seen:
            continue
        seen.add(key)
        merged.append(item)

    LOGGER.info("跨日去重基准：%d 条（本周 %s ~ %s）",
                len(merged), dates[0].isoformat() if dates else "-",
                dates[-1].isoformat() if dates else "-")
    return merged
