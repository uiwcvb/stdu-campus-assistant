from __future__ import annotations

from collections.abc import Callable
from time import monotonic
from typing import TypeVar


T = TypeVar("T")

DEFAULT_FRESH_TTL_SECONDS = 10 * 60
DEFAULT_STALE_TTL_SECONDS = 24 * 60 * 60
_CACHE: dict[str, tuple[float, str]] = {}


def get_fresh(key: str, ttl_seconds: int = DEFAULT_FRESH_TTL_SECONDS) -> str:
    cached = _CACHE.get(key)
    if not cached:
        return ""
    cached_at, value = cached
    if monotonic() - cached_at <= ttl_seconds:
        return value
    return ""


def get_stale(key: str, ttl_seconds: int = DEFAULT_STALE_TTL_SECONDS) -> str:
    cached = _CACHE.get(key)
    if not cached:
        return ""
    cached_at, value = cached
    if monotonic() - cached_at <= ttl_seconds:
        return value
    _CACHE.pop(key, None)
    return ""


def set_cached(key: str, value: str) -> str:
    if value:
        _CACHE[key] = (monotonic(), value)
    return value


def stale_prefix(value: str) -> str:
    return "当前查询链路暂时较慢，先给你最近一次成功查询结果：\n\n" + value


def cached_text(
    key: str,
    fetch: Callable[[], T],
    render: Callable[[T], str],
    fresh_ttl_seconds: int = DEFAULT_FRESH_TTL_SECONDS,
    stale_ttl_seconds: int = DEFAULT_STALE_TTL_SECONDS,
) -> str:
    fresh = get_fresh(key, fresh_ttl_seconds)
    if fresh:
        return fresh

    try:
        text = render(fetch())
    except Exception:
        stale = get_stale(key, stale_ttl_seconds)
        if stale:
            return stale_prefix(stale)
        raise

    return set_cached(key, text)
