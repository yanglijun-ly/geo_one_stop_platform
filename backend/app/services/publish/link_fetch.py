"""已发布文章链接抓取的公共过滤与合并工具。"""

from __future__ import annotations

import re
from typing import Iterable
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

# 明显不是「已发布外链」的 URL 片段（编辑页、预览、草稿箱、创作者后台等）
EXCLUDED_URL_PARTS: tuple[str, ...] = (
    "/edit",
    "/draft",
    "preview_article",
    "addarticle",
    "articleeditor",
    "read-editor",
    "/write",
    "/login",
    "article/publish",
    "upload-manager",
    "builder/rc/edit",
    "/signout",
    "/static/",
    "#/home",
    "#/writing",
    "#/articlemanual",
)

# 创作者后台域名前缀：公开阅读链接不应落在 mp.* 上
_CREATOR_BACKEND_PREFIXES: tuple[str, ...] = (
    "mp.yidianzixun.com",
    "mp.toutiao.com",
    "mp.baidu.com",
    "mp.sohu.com",
    "mp.163.com",
)

_EXCLUDED_RE = re.compile(
    "|".join(re.escape(part) for part in EXCLUDED_URL_PARTS),
    flags=re.IGNORECASE,
)


def normalize_public_url(url: str) -> str:
    value = (url or "").strip()
    if not value:
        return ""
    if value.startswith("//"):
        value = f"https:{value}"
    value = value.replace("http://", "https://")
    parsed = urlparse(value.split("#")[0])
    host = (parsed.hostname or parsed.netloc or "").lower()
    path = parsed.path.rstrip("/") or ""
    kept: list[tuple[str, str]] = []
    for key, values in parse_qs(parsed.query, keep_blank_values=False).items():
        if key.lower() in {"id", "sid", "pgc_id", "item_id", "group_id"} and values:
            kept.append((key, values[0]))
    kept.sort(key=lambda item: item[0])
    query = urlencode(kept)
    return urlunparse(("https", host, path, "", query, ""))


def is_excluded_article_url(url: str) -> bool:
    value = (url or "").strip()
    if not value:
        return True
    lower = value.lower()
    if bool(_EXCLUDED_RE.search(lower)):
        return True
    parsed = urlparse(value.split("#")[0] if "#" in value else value)
    host = (parsed.hostname or parsed.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if any(host == prefix or host.endswith(f".{prefix}") for prefix in _CREATOR_BACKEND_PREFIXES):
        return True
    if "#/" in lower:
        return True
    norm = normalize_public_url(value)
    if norm.startswith("https://") and urlparse(norm).path in ("", "/"):
        return True
    return False


def matches_published_patterns(url: str, patterns: Iterable[str]) -> bool:
    value = normalize_public_url(url)
    if not value:
        return False
    for pattern in patterns:
        if pattern and re.search(pattern, value, flags=re.IGNORECASE):
            return True
    return False


def is_public_article_url(url: str, patterns: Iterable[str]) -> bool:
    value = normalize_public_url(url)
    if not value.startswith("https://"):
        return False
    if is_excluded_article_url(value):
        return False
    return matches_published_patterns(value, patterns)


def append_public_link(
    collected: list[dict[str, str]],
    seen: set[str],
    *,
    url: str,
    title: str = "",
    patterns: Iterable[str] = (),
) -> bool:
    norm = normalize_public_url(url)
    if not norm or norm in seen:
        return False
    if patterns and not is_public_article_url(norm, patterns):
        return False
    if not patterns and is_excluded_article_url(norm):
        return False
    seen.add(norm)
    collected.append({"url": norm, "title": (title or "").strip()})
    return True


def filter_public_links(
    items: Iterable[dict[str, str]],
    patterns: Iterable[str],
) -> list[dict[str, str]]:
    collected: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items:
        append_public_link(
            collected,
            seen,
            url=str(item.get("url") or ""),
            title=str(item.get("title") or ""),
            patterns=patterns,
        )
    return collected
