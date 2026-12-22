"""信息源解析：RSS 2.0 / Atom / RDF，以及 HN Algolia、HF Daily Papers 两种 JSON 接口。

所有解析器都做了容错：单条条目解析失败只跳过该条并记日志，不影响整个源。
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, Iterable, List, Optional
from xml.etree import ElementTree as ET

from .models import RawItem

LOGGER = logging.getLogger("ai_news.parsers")


class ParseError(RuntimeError):
    """整个源的结构无法解析。"""


# ---------------------------------------------------------------------------
# 时间解析
# ---------------------------------------------------------------------------

_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")


def parse_datetime(value: Optional[str]) -> Optional[datetime]:
    """把各种常见 feed 时间格式统一成 tz-aware UTC datetime。解析失败返回 None。"""
    if not value:
        return None
    text = value.strip()
    if not text:
        return None

    # RFC 822 / RFC 2822（RSS pubDate）
    try:
        dt = parsedate_to_datetime(text)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
    except (TypeError, ValueError, IndexError):
        pass

    # ISO 8601（Atom updated/published、JSON 接口）
    iso = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass

    # 常见自定义格式兜底
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d"):
        try:
            return datetime.strptime(text[:len(fmt) + 6], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue

    LOGGER.debug("无法解析时间: %r", value)
    return None


# ---------------------------------------------------------------------------
# XML（RSS / Atom / RDF）解析
# ---------------------------------------------------------------------------


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()


def _child_text(elem: ET.Element, names: Iterable[str]) -> str:
    wanted = {n.lower() for n in names}
    for child in elem:
        if _local(child.tag) in wanted:
            text = "".join(child.itertext()).strip()
            if text:
                return text
    return ""


def _extract_link(entry: ET.Element) -> str:
    """RSS 取 <link> 文本；Atom 优先 rel=alternate 的 href。"""
    fallback = ""
    for child in entry:
        if _local(child.tag) != "link":
            continue
        href = (child.get("href") or "").strip()
        text = (child.text or "").strip()
        if href:
            rel = (child.get("rel") or "alternate").lower()
            if rel == "alternate":
                return href
            fallback = fallback or href
        elif text:
            return text
    if fallback:
        return fallback
    # arXiv Atom 的 id 字段即文章链接
    ident = _child_text(entry, ("id", "guid"))
    return ident


def _parse_xml(data: bytes) -> List[RawItem]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        # 少数源声明编码与实际不符，尝试容错解码后再解析
        try:
            root = ET.fromstring(data.decode("utf-8", errors="replace").encode("utf-8"))
        except ET.ParseError:
            raise ParseError(f"XML 解析失败: {exc}") from exc

    root_name = _local(root.tag)
    if root_name == "feed":
        entries = [e for e in root.iter() if _local(e.tag) == "entry"]
    else:  # rss / rdf
        entries = [e for e in root.iter() if _local(e.tag) == "item"]

    if not entries:
        raise ParseError("未找到任何 item/entry 节点")

    items: List[RawItem] = []
    for entry in entries:
        try:
            title = _child_text(entry, ("title",))
            url = _extract_link(entry)
            if not title or not url:
                continue
            published = parse_datetime(
                _child_text(entry, ("pubdate", "published", "updated", "date", "created", "issued"))
            )
            summary = _child_text(entry, ("description", "summary", "encoded", "content", "abstract"))
            items.append(RawItem(title=title, url=url, published_at=published, summary=summary))
        except Exception as exc:  # 单条失败不影响整体
            LOGGER.warning("跳过无法解析的条目: %s", exc)
            continue

    return items


# ---------------------------------------------------------------------------
# JSON 源解析
# ---------------------------------------------------------------------------


def _parse_hn(data: bytes) -> List[RawItem]:
    try:
        payload: Dict[str, Any] = json.loads(data.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ParseError(f"HN JSON 解析失败: {exc}") from exc

    hits = payload.get("hits") or []
    items: List[RawItem] = []
    for hit in hits:
        try:
            title = (hit.get("title") or hit.get("story_title") or "").strip()
            if not title:
                continue
            object_id = hit.get("objectID")
            url = (hit.get("url") or "").strip() or f"https://news.ycombinator.com/item?id={object_id}"
            created = hit.get("created_at_i")
            published = datetime.fromtimestamp(int(created), tz=timezone.utc) if created else None
            items.append(
                RawItem(
                    title=title,
                    url=url,
                    published_at=published,
                    summary=(hit.get("story_text") or "")[:600],
                    points=int(hit.get("points") or 0),
                    comments=int(hit.get("num_comments") or 0),
                )
            )
        except Exception as exc:
            LOGGER.warning("跳过无法解析的 HN 条目: %s", exc)
    if not items:
        raise ParseError("HN 返回结果为空")
    return items


def _parse_hf(data: bytes) -> List[RawItem]:
    try:
        payload = json.loads(data.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ParseError(f"HF JSON 解析失败: {exc}") from exc

    if isinstance(payload, dict):
        payload = payload.get("papers") or payload.get("items") or []
    if not isinstance(payload, list):
        raise ParseError("HF 返回结构不符合预期")

    items: List[RawItem] = []
    for entry in payload:
        try:
            paper = entry.get("paper") if isinstance(entry, dict) else None
            paper = paper if isinstance(paper, dict) else {}
            title = (entry.get("title") or paper.get("title") or "").strip()
            if not title:
                continue
            paper_id = paper.get("id") or entry.get("id")
            url = f"https://huggingface.co/papers/{paper_id}" if paper_id else ""
            if not url:
                continue
            published = parse_datetime(entry.get("publishedAt") or paper.get("publishedAt"))
            items.append(
                RawItem(
                    title=title,
                    url=url,
                    published_at=published,
                    summary=(paper.get("summary") or "")[:1200],
                    points=int(entry.get("upvotes") or 0),
                    comments=int(entry.get("numComments") or 0),
                )
            )
        except Exception as exc:
            LOGGER.warning("跳过无法解析的 HF 条目: %s", exc)
    if not items:
        raise ParseError("HF 返回结果为空")
    return items


# ---------------------------------------------------------------------------
# 统一入口
# ---------------------------------------------------------------------------

_PARSERS = {"rss": _parse_xml, "hn": _parse_hn, "hf": _parse_hf}


def parse_source(kind: str, data: bytes) -> List[RawItem]:
    parser = _PARSERS.get(kind)
    if parser is None:
        raise ParseError(f"未知的源类型: {kind}")
    return parser(data)
