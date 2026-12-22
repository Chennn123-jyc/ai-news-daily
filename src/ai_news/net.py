"""HTTP 抓取：超时、指数退避重试、大小上限、压缩解压、编码兜底。

只用标准库（urllib + gzip + zlib），避免任何第三方依赖。
"""

from __future__ import annotations

import gzip
import logging
import random
import socket
import time
import urllib.error
import urllib.request
import zlib
from typing import Dict, Optional

LOGGER = logging.getLogger("ai_news.net")

DEFAULT_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36 ai-news-daily/1.0 (+https://github.com)"
)

RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}
MAX_BYTES = 16 * 1024 * 1024  # 单个 feed 响应上限 16MB，防止异常大响应打爆内存


class FetchError(RuntimeError):
    """抓取失败（重试耗尽后抛出）。"""


def _decompress(raw: bytes, encoding: str) -> bytes:
    encoding = (encoding or "").lower().strip()
    if not encoding:
        return raw
    try:
        if encoding == "gzip":
            return gzip.decompress(raw)
        if encoding == "deflate":
            try:
                return zlib.decompress(raw)
            except zlib.error:
                return zlib.decompress(raw, -zlib.MAX_WBITS)
    except (OSError, zlib.error) as exc:  # pragma: no cover - 兜底分支
        LOGGER.warning("解压失败(%s)，按原始字节处理: %s", encoding, exc)
    return raw


def fetch_bytes(
    url: str,
    *,
    timeout: int = 25,
    retries: int = 3,
    backoff: float = 1.6,
    headers: Optional[Dict[str, str]] = None,
    max_bytes: int = MAX_BYTES,
) -> bytes:
    """抓取 URL，返回解压后的字节。

    重试策略：网络错误与 408/425/429/5xx 重试，间隔按 backoff**n 指数增长并带随机抖动；
    4xx（除重试状态码外）视为不可恢复，立即失败。
    """
    req_headers = {
        "User-Agent": DEFAULT_UA,
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, "
                  "application/json;q=0.9, */*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip, deflate",
        "Connection": "close",
    }
    if headers:
        req_headers.update(headers)

    last_error: Optional[BaseException] = None
    for attempt in range(1, retries + 1):
        try:
            request = urllib.request.Request(url, headers=req_headers)
            with urllib.request.urlopen(request, timeout=timeout) as resp:
                raw = resp.read(max_bytes + 1)
                if len(raw) > max_bytes:
                    raise FetchError(f"响应超过大小上限 {max_bytes} 字节")
                data = _decompress(raw, resp.headers.get("Content-Encoding", ""))
                LOGGER.debug("抓取成功 %s (attempt=%d, bytes=%d)", url, attempt, len(data))
                return data
        except urllib.error.HTTPError as exc:
            last_error = exc
            retryable = exc.code in RETRY_STATUS
            LOGGER.warning("HTTP %s %s (attempt=%d/%d) %s", exc.code, exc.reason, attempt, retries, url)
            if not retryable:
                raise FetchError(f"HTTP {exc.code} {exc.reason}") from exc
        except FetchError:
            raise
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as exc:
            last_error = exc
            LOGGER.warning("网络异常 %s: %s (attempt=%d/%d) %s",
                           type(exc).__name__, exc, attempt, retries, url)

        if attempt < retries:
            delay = (backoff ** (attempt - 1)) * (1.0 + random.random() * 0.25)
            time.sleep(min(delay, 15.0))

    raise FetchError(f"重试 {retries} 次后仍失败: {last_error}")


def decode_text(data: bytes, declared: Optional[str] = None) -> str:
    """按声明编码 → UTF-8 → GB18030 → latin-1 的顺序兜底解码。"""
    candidates = [declared, "utf-8", "utf-8-sig", "gb18030", "latin-1"]
    for enc in candidates:
        if not enc:
            continue
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")
