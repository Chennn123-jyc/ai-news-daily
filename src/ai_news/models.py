"""数据模型定义。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, Optional


@dataclass
class RawItem:
    """从信息源解析出来、尚未归一化的原始条目。"""

    title: str
    url: str
    published_at: Optional[datetime]  # 必须为 tz-aware（UTC）
    summary: str = ""
    points: int = 0
    comments: int = 0
    extra: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Article:
    """归一化后的资讯条目。"""

    title: str
    url: str
    canonical_url: str
    source: str
    source_weight: float
    lang: str
    published_at: datetime
    summary: str
    tokens: frozenset
    numbers: frozenset
    category: str = "行业动态"
    category_reason: str = ""
    score: float = 0.0
    points: int = 0
    comments: int = 0
    is_progress: bool = False  # 是否为「本周已报道事件的新进展」
    progress_note: str = ""

    def age_hours(self, now: datetime) -> float:
        return max(0.0, (now - self.published_at).total_seconds() / 3600.0)


@dataclass
class SourceResult:
    """单个信息源的抓取结果，用于日志与健康度判断。"""

    name: str
    url: str
    ok: bool
    items: int = 0
    elapsed: float = 0.0
    attempts: int = 0
    error: str = ""
