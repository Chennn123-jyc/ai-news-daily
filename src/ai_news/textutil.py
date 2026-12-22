"""文本工具：HTML 清洗、标题归一化、URL 规范化、相似度计算。

跨日/当日去重的核心思路：
1. URL 规范化后做精确去重；
2. 标题转成 token 集合（英文按词、中文按二元字组），用 Jaccard 相似度判重；
3. 数字/版本号 token 单独提取，用于识别"同一事件的新进展"。
"""

from __future__ import annotations

import html
import re
from functools import lru_cache
from typing import FrozenSet, Iterable, Set
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# ---------------------------------------------------------------------------
# HTML / 文本清洗
# ---------------------------------------------------------------------------

_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_RE = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_WS_RE = re.compile(r"\s+")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")

EN_STOPWORDS: FrozenSet[str] = frozenset({
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "is", "are", "was", "were",
    "at", "by", "from", "as", "it", "its", "this", "that", "these", "those", "be", "been", "will",
    "has", "have", "had", "new", "how", "why", "what", "you", "your", "we", "our", "can", "may",
    "into", "over", "after", "before", "more", "most", "than", "then", "about", "out", "up", "down",
    "says", "say", "said", "report", "reports", "via", "amp", "quot", "nbsp",
})

ZH_STOPWORDS: FrozenSet[str] = frozenset({
    "的", "了", "和", "与", "在", "是", "有", "及", "等", "将", "为", "对", "上", "中", "下",
    "个", "种", "次", "已", "被", "从", "到", "更", "最", "不", "也", "都", "还", "就", "并",
})

# 标题末尾的「 - 来源名」后缀（Google News 等聚合源）
_TRAILING_SOURCE_RE = re.compile(r"\s+[-–—|]\s+[^\-–—|]{2,40}$")

# 摘要开头的媒体套话，如「IT之家 12 月 22 日消息，」「快科技 12月22日消息：」
_BOILERPLATE_RE = re.compile(
    r"^\s*[^\s，。,：:]{0,12}?\s*\d{1,2}\s*月\s*\d{1,2}\s*日\s*(上午|下午|晚间|凌晨)?\s*(消息|讯|报道|快讯)\s*[，,：:]\s*"
)


def clean_html(text: str) -> str:
    """去掉标签、脚本样式、实体与多余空白。"""
    if not text:
        return ""
    text = _SCRIPT_RE.sub(" ", text)
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text)
    text = text.replace("\u00a0", " ").replace("\u200b", "")
    return _WS_RE.sub(" ", text).strip()


def strip_boilerplate(text: str) -> str:
    """去掉摘要开头的媒体套话，让摘要是正文而不是「XX 12 月 22 日消息，」。"""
    if not text:
        return ""
    return _BOILERPLATE_RE.sub("", text, count=1).strip()


def truncate(text: str, limit: int = 160) -> str:
    """按句子边界截断，避免把词切断。"""
    text = clean_html(text)
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for sep in ("。", "；", ". ", "! ", "? ", "；", "; ", "，", ", "):
        idx = cut.rfind(sep)
        if idx > limit * 0.5:
            return cut[: idx + len(sep)].strip().rstrip("，,;；") + "…"
    return cut.strip() + "…"


# ---------------------------------------------------------------------------
# 标题归一化与 token
# ---------------------------------------------------------------------------

_PUNCT_RE = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)
_NUMBER_RE = re.compile(r"\bv?\d+(?:\.\d+)*\b", re.IGNORECASE)


def normalize_title(title: str) -> str:
    text = clean_html(title)
    text = _TRAILING_SOURCE_RE.sub("", text)
    return text.strip()


def title_tokens(title: str) -> FrozenSet[str]:
    """英文取词（去停用词、长度>=2），中文取连续汉字的二元字组。"""
    text = normalize_title(title).lower()
    tokens: Set[str] = set()

    for word in _PUNCT_RE.split(text):
        if not word:
            continue
        if _CJK_RE.search(word):
            han = "".join(ch for ch in word if _CJK_RE.match(ch))
            if len(han) == 1:
                if han not in ZH_STOPWORDS:
                    tokens.add(han)
            else:
                for i in range(len(han) - 1):
                    gram = han[i: i + 2]
                    if gram not in ZH_STOPWORDS:
                        tokens.add(gram)
        elif len(word) >= 2 and word not in EN_STOPWORDS:
            tokens.add(word)
    return frozenset(tokens)


def extract_numbers(title: str) -> FrozenSet[str]:
    """提取版本号/数字 token，用于判断是否为「同一事件的新进展」。"""
    text = normalize_title(title).lower()
    return frozenset(m.lstrip("v") for m in _NUMBER_RE.findall(text))


def jaccard(a: FrozenSet[str], b: FrozenSet[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    return inter / len(a | b)


def overlap_coefficient(a: FrozenSet[str], b: FrozenSet[str]) -> float:
    """重叠系数：对长短不一的标题更稳健（短标题被长标题包含时也能判重）。"""
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def similarity(a: FrozenSet[str], b: FrozenSet[str]) -> float:
    """综合相似度：Jaccard 与重叠系数取较大者，但重叠系数要求两边都有足够 token。"""
    j = jaccard(a, b)
    if min(len(a), len(b)) < 3:
        return j
    return max(j, overlap_coefficient(a, b) * 0.85)


# ---------------------------------------------------------------------------
# URL 规范化
# ---------------------------------------------------------------------------

_TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id",
    "spm", "from", "ref", "referer", "referrer", "source", "src", "fbclid", "gclid",
    "mc_cid", "mc_eid", "igshid", "share_token", "ncid", "cmpid", "ocid", "wt_mc",
    "_hsenc", "_hsmi", "guccounter", "guce_referrer", "guce_referrer_sig",
}


def canonical_url(url: str) -> str:
    """去 tracking 参数、去 fragment、统一大小写与末尾斜杠，作为去重键。"""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return url.strip()
    if not parts.scheme or not parts.netloc:
        return url.strip()

    netloc = parts.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    path = parts.path.rstrip("/") or "/"
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=False)
                       if k.lower() not in _TRACKING_PARAMS])
    return urlunsplit((parts.scheme.lower(), netloc, path, query, ""))


_ASCII_KW_RE = re.compile(r"^[\x20-\x7e]+$")


@lru_cache(maxsize=4096)
def _kw_pattern(keyword: str) -> "re.Pattern[str]":
    """ASCII 关键词按词边界匹配，避免 app/api/ban 之类的子串误命中。"""
    body = keyword.strip()
    left = r"(?<![a-z0-9])"
    right = "" if body.endswith("-") else r"(?![a-z0-9])"
    return re.compile(left + re.escape(body) + right)


def contains_any(text: str, keywords: Iterable[str]) -> bool:
    """判断文本是否命中任一关键词。ASCII 关键词走词边界，中文关键词走子串。"""
    lowered = text.lower()
    for keyword in keywords:
        kw = keyword.lower()
        if not kw.strip():
            continue
        if _ASCII_KW_RE.match(kw):
            if _kw_pattern(kw).search(lowered):
                return True
        elif kw in lowered:
            return True
    return False
