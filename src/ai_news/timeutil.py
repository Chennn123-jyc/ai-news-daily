"""时区与时间格式工具。

Asia/Shanghai 优先用 zoneinfo；Windows 等缺少 tzdata 的环境自动退化为固定 UTC+8。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Optional

LOGGER = logging.getLogger("ai_news.timeutil")

_FIXED_CN = timezone(timedelta(hours=8), name="CST")


def get_tz(name: str) -> tzinfo:
    if name in ("Asia/Shanghai", "Asia/Chongqing", "CST"):
        try:
            from zoneinfo import ZoneInfo

            return ZoneInfo(name)
        except Exception as exc:  # 缺少 tzdata 时降级
            LOGGER.warning("时区 %s 不可用(%s)，退化为固定 UTC+8", name, exc)
            return _FIXED_CN
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:
        LOGGER.warning("时区 %s 不可用，退化为 UTC", name)
        return timezone.utc


def now_in(tz: tzinfo) -> datetime:
    return datetime.now(timezone.utc).astimezone(tz)


def fmt_dt(dt: datetime, tz: tzinfo, pattern: str = "%Y-%m-%d %H:%M") -> str:
    return dt.astimezone(tz).strftime(pattern)


def to_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)
