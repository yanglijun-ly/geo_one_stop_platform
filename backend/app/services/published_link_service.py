"""已发布文章链接库：发文落库 + GEO 引用匹配。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qs, urlparse, urlunparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError, NotFoundError
from app.core.logging import logger
from app.models.article import Article
from app.models.enums import TaskStatus
from app.models.publish import PublishAccount, PublishTask, PublishedArticleLink
from app.services.browser import has_profile
from app.services.publish import get_publisher
from app.services.publish.base import PublishContext
from app.services.publish.link_fetch import is_excluded_article_url, is_public_article_url


def normalize_article_url(url: str) -> str:
    """归一化 URL，便于跨平台/带参链接比对。"""
    value = (url or "").strip()
    if not value:
        return ""
    if not value.startswith(("http://", "https://")):
        value = f"https://{value}"
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = parsed.path.rstrip("/") or ""
    scheme = (parsed.scheme or "https").lower()
    port = parsed.port
    netloc = host
    if port and port not in (80, 443):
        netloc = f"{host}:{port}"
    query_pairs: list[tuple[str, str]] = []
    for key, values in parse_qs(parsed.query, keep_blank_values=False).items():
        if key.lower().startswith("utm_"):
            continue
        if key.lower() in {"from", "share", "spm", "source", "fr"}:
            continue
        if values:
            query_pairs.append((key, values[0]))
    query_pairs.sort(key=lambda item: item[0])
    query = "&".join(f"{k}={v}" for k, v in query_pairs)
    return urlunparse((scheme, netloc, path, "", query, ""))


def _url_hostname(url: str) -> str:
    parsed = urlparse(url if "://" in url else f"https://{url}")
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def _canonical_site_host(url: str) -> str:
    """m.example.com 与 example.com 视为同一站点。"""
    host = _url_hostname(url)
    if host.startswith("m."):
        return host[2:]
    return host


def _normalized_path(url: str) -> str:
    norm = normalize_article_url(url)
    if not norm:
        return ""
    return urlparse(norm).path.rstrip("/").lower()


# (域名后缀, 路径正则) — 仅在同 host 下比对文章 ID
_PLATFORM_ARTICLE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("zhihu.com", re.compile(r"/p/(\d+)", re.I)),
    ("sohu.com", re.compile(r"/a/(\d+)", re.I)),
    ("toutiao.com", re.compile(r"/article/(\d+)", re.I)),
    ("bilibili.com", re.compile(r"/read/cv(\d+)", re.I)),
    ("yidianzixun.com", re.compile(r"/article/([^/?#]+)", re.I)),
    ("163.com", re.compile(r"/(?:article|dy)/([^/?#]+)", re.I)),
    ("taptap.cn", re.compile(r"/moment/(\d+)", re.I)),
)


def _platform_article_fingerprint(url: str) -> tuple[str, str] | None:
    """返回 (site_host, article_id)，仅用于同平台文章精确匹配。"""
    host = _canonical_site_host(url)
    if not host:
        return None
    parsed = urlparse(url if "://" in url else f"https://{url}")
    path = parsed.path or ""

    for domain_suffix, pattern in _PLATFORM_ARTICLE_PATTERNS:
        if domain_suffix in host:
            match = pattern.search(path)
            if match:
                return host, match.group(1).lower()

    if "baidu.com" in host or "baijiahao" in host:
        query = parse_qs(parsed.query, keep_blank_values=False)
        for key in ("id", "article_id", "pgc_id"):
            values = query.get(key)
            if values and values[0].strip():
                return host, values[0].strip().lower()

    tail = path.rstrip("/").split("/")[-1]
    if tail.isdigit() and len(tail) >= 10:
        return host, tail

    return None


def _is_generic_article_path(path: str) -> bool:
    """路径过于通用时不能仅凭 path 判定同一篇文章（如百家号 /s）。"""
    value = (path or "").rstrip("/").lower()
    return value in {"", "/s", "/a", "/article"}


@dataclass
class PublishedLinkIndex:
    links: list[PublishedArticleLink] = field(default_factory=list)

    def match(self, citation_url: str) -> PublishedArticleLink | None:
        cite_norm = normalize_article_url(citation_url).lower()
        if not cite_norm:
            return None

        cite_site = _canonical_site_host(citation_url)
        cite_path = _normalized_path(citation_url)
        cite_fp = _platform_article_fingerprint(citation_url)

        for link in self.links:
            for candidate in (link.url, link.normalized_url):
                if not candidate:
                    continue
                if cite_norm == normalize_article_url(candidate).lower():
                    return link

            link_site = _canonical_site_host(link.url)
            if cite_site and cite_site == link_site:
                link_fp = _platform_article_fingerprint(link.url)
                if cite_fp or link_fp:
                    if cite_fp and link_fp and cite_fp == link_fp:
                        return link
                    continue
                link_path = _normalized_path(link.url)
                if (
                    cite_path
                    and cite_path == link_path
                    and not _is_generic_article_path(cite_path)
                ):
                    return link

        return None


async def purge_non_public_links(session: AsyncSession, *, user_id: int) -> int:
    """清理库中的草稿/编辑页链接。"""
    rows = list(
        (
            await session.execute(
                select(PublishedArticleLink).where(
                    PublishedArticleLink.user_id == user_id
                )
            )
        )
        .scalars()
        .all()
    )
    removed = 0
    for row in rows:
        if is_excluded_article_url(row.url):
            await session.delete(row)
            removed += 1
    if removed:
        logger.info(f"[发文链接] 清理非公开链接 user={user_id} count={removed}")
    return removed


async def upsert_published_link(
    session: AsyncSession,
    *,
    user_id: int,
    url: str,
    title: str = "",
    platform: str = "",
    account_id: int | None = None,
    article_id: int = 0,
    publish_task_id: int | None = None,
    source: str = "publish",
    published_at: datetime | None = None,
) -> PublishedArticleLink | None:
    if is_excluded_article_url(url):
        logger.debug(f"[发文链接] 跳过非公开链接: {(url or '')[:120]}")
        return None
    norm = normalize_article_url(url)
    if not norm:
        return None

    existing = (
        await session.execute(
            select(PublishedArticleLink).where(
                PublishedArticleLink.user_id == user_id,
                PublishedArticleLink.normalized_url == norm,
            )
        )
    ).scalar_one_or_none()

    when = published_at or datetime.now(timezone.utc)
    if existing is not None:
        existing.url = url.strip()
        existing.normalized_url = norm
        if title:
            existing.title = title
        if platform:
            existing.platform = platform
        if account_id is not None:
            existing.account_id = account_id
        if article_id:
            existing.article_id = article_id
        if publish_task_id is not None:
            existing.publish_task_id = publish_task_id
        existing.source = source
        existing.published_at = when
        return existing

    row = PublishedArticleLink(
        user_id=user_id,
        account_id=account_id,
        platform=platform,
        article_id=article_id,
        publish_task_id=publish_task_id,
        source=source,
        title=title,
        url=url.strip(),
        normalized_url=norm,
        published_at=when,
    )
    session.add(row)
    await session.flush()
    return row


async def upsert_from_publish_task(
    session: AsyncSession, task: PublishTask
) -> PublishedArticleLink | None:
    url = (task.result_url or "").strip()
    if not url or task.status != TaskStatus.SUCCESS or task.user_id is None:
        return None

    detail = task.result_detail if isinstance(task.result_detail, dict) else {}
    if detail.get("mode") == "draft" or detail.get("draft"):
        logger.debug(f"[发文链接] 跳过草稿任务 task={task.id} url={url[:80]}")
        return None
    if is_excluded_article_url(url):
        logger.debug(f"[发文链接] 跳过编辑页链接 task={task.id} url={url[:80]}")
        return None

    title = ""
    article = await session.get(Article, task.article_id)
    if article is not None:
        title = article.title or ""

    row = await upsert_published_link(
        session,
        user_id=task.user_id,
        url=url,
        title=title,
        platform=task.platform,
        account_id=task.account_id,
        article_id=task.article_id,
        publish_task_id=task.id,
        source="publish",
        published_at=task.finished_at,
    )
    if row is not None:
        logger.info(
            f"[发文链接] 自动记录 user={task.user_id} platform={task.platform} url={url[:80]}"
        )
    return row


async def add_manual_link(
    session: AsyncSession,
    *,
    user_id: int,
    url: str,
    title: str = "",
    platform: str = "",
    account_id: int | None = None,
) -> PublishedArticleLink:
    row = await upsert_published_link(
        session,
        user_id=user_id,
        url=url,
        title=title,
        platform=platform,
        account_id=account_id,
        article_id=0,
        publish_task_id=None,
        source="manual",
    )
    if row is None:
        raise ValueError("链接无效或为草稿/编辑页，仅支持已发布文章链接")
    return row


async def delete_owned_link(
    session: AsyncSession, link_id: int, *, user_id: int
) -> None:
    row = await session.get(PublishedArticleLink, link_id)
    if row is None or row.user_id != user_id:
        raise ValueError("链接不存在")
    await session.delete(row)


async def delete_owned_links_batch(
    session: AsyncSession, link_ids: list[int], *, user_id: int
) -> tuple[int, int]:
    """批量删除当前用户的链接，返回 (成功数, 失败数)。"""
    unique_ids = list(dict.fromkeys(int(i) for i in link_ids if int(i) > 0))
    if not unique_ids:
        return 0, 0

    rows = list(
        (
            await session.execute(
                select(PublishedArticleLink).where(
                    PublishedArticleLink.user_id == user_id,
                    PublishedArticleLink.id.in_(unique_ids),
                )
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        await session.delete(row)
    ok = len(rows)
    failed = len(unique_ids) - ok
    return ok, failed


async def refresh_from_logged_in_accounts(
    session: AsyncSession,
    *,
    user_id: int,
    decrypt_credentials,
) -> dict[str, Any]:
    """一键更新：遍历已登录的发文账号，从各平台内容管理页抓取已发链接。"""
    await purge_non_public_links(session, user_id=user_id)

    accounts = list(
        (
            await session.execute(
                select(PublishAccount).where(
                    PublishAccount.user_id == user_id,
                    PublishAccount.enabled.is_(True),
                )
            )
        )
        .scalars()
        .all()
    )

    checked_accounts = 0
    fetched_total = 0
    upserted_total = 0
    skipped: list[str] = []
    errors: list[str] = []

    for account in accounts:
        publisher = get_publisher(account.platform)
        profile_key = publisher.profile_key(account.id)
        if not has_profile(profile_key):
            skipped.append(f"{account.name}（{publisher.name}，未登录）")
            continue

        checked_accounts += 1
        ctx = PublishContext(
            article_id=0,
            title="",
            content="",
            account_id=account.id,
            credentials=decrypt_credentials(account.credentials, account.platform),
            options=dict(account.options or {}),
        )
        try:
            items = await publisher.fetch_published_links(ctx)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[发文链接] 账号 {account.id} 抓取失败: {exc}")
            errors.append(f"{account.name}：{exc}")
            continue

        fetched_total += len(items)
        fetched_norms: set[str] = set()
        for item in items:
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            patterns = getattr(publisher, "published_link_patterns", ()) or ()
            if patterns and not is_public_article_url(url, patterns):
                continue
            title = str(item.get("title") or "").strip()
            row = await upsert_published_link(
                session,
                user_id=user_id,
                url=url,
                title=title,
                platform=account.platform,
                account_id=account.id,
                article_id=0,
                publish_task_id=None,
                source="account_sync",
            )
            if row is not None:
                upserted_total += 1
                fetched_norms.add(row.normalized_url)

        if fetched_norms:
            stale = list(
                (
                    await session.execute(
                        select(PublishedArticleLink).where(
                            PublishedArticleLink.user_id == user_id,
                            PublishedArticleLink.account_id == account.id,
                            PublishedArticleLink.source == "account_sync",
                        )
                    )
                )
                .scalars()
                .all()
            )
            for row in stale:
                if row.normalized_url not in fetched_norms:
                    await session.delete(row)

    message = (
        f"已检查 {checked_accounts} 个已登录账号，抓取 {fetched_total} 条链接，"
        f"入库 {upserted_total} 条"
    )
    if skipped:
        message += f"；跳过 {len(skipped)} 个未登录账号"
    if errors:
        message += f"；{len(errors)} 个账号抓取失败"

    return {
        "account_count": checked_accounts,
        "fetched": fetched_total,
        "upserted": upserted_total,
        "skipped_accounts": skipped,
        "errors": errors,
        "message": message,
    }


async def load_user_link_index(
    session: AsyncSession, *, user_id: int
) -> PublishedLinkIndex:
    """仅读取链接库，不在 GEO 任务中触发账号/任务同步。"""
    rows = list(
        (
            await session.execute(
                select(PublishedArticleLink)
                .where(PublishedArticleLink.user_id == user_id)
                .order_by(PublishedArticleLink.published_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return PublishedLinkIndex(links=rows)


_MATCHED_CITATION_KEYS = (
    "matched_article_id",
    "matched_publish_task_id",
    "matched_account_id",
    "matched_platform",
    "matched_title",
    "matched_url",
)


def enrich_citations_with_published_links(
    citations: list[dict[str, Any]] | None,
    index: PublishedLinkIndex,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """为引用打上是否命中已发文章，并汇总统计。"""
    enriched: list[dict[str, Any]] = []
    total = 0
    matched = 0
    by_article: dict[int, dict[str, Any]] = {}
    by_channel: dict[str, int] = {}

    for raw in citations or []:
        item = dict(raw)
        cite_url = str(item.get("url") or "").strip()
        if not cite_url:
            continue
        total += 1
        link = index.match(cite_url)
        item["is_own"] = link is not None
        if link is not None:
            matched += 1
            item["matched_article_id"] = link.article_id or None
            item["matched_publish_task_id"] = link.publish_task_id
            item["matched_account_id"] = link.account_id
            item["matched_platform"] = link.platform
            item["matched_title"] = link.title
            item["matched_url"] = link.url
            key = link.article_id or link.id
            stat = by_article.setdefault(
                key,
                {
                    "article_id": link.article_id or 0,
                    "title": link.title,
                    "url": link.url,
                    "platform": link.platform,
                    "account_id": link.account_id,
                    "citation_count": 0,
                    "cited_channels": set(),
                },
            )
            stat["citation_count"] += 1
            channel = str(item.get("channel") or "")
            if channel:
                stat["cited_channels"].add(channel)
                by_channel[channel] = by_channel.get(channel, 0) + 1
        else:
            for key in _MATCHED_CITATION_KEYS:
                item.pop(key, None)
        enriched.append(item)

    by_article_list = []
    for stat in by_article.values():
        stat["cited_channels"] = sorted(stat["cited_channels"])
        by_article_list.append(stat)
    by_article_list.sort(key=lambda x: (-x["citation_count"], x["title"]))

    summary = {
        "tracked_link_count": len(index.links),
        "total_citations": total,
        "matched_citation_count": matched,
        "matched_article_count": len(by_article),
        "match_rate": round(matched / total, 4) if total else 0.0,
        "by_article": by_article_list,
        "by_channel": by_channel,
    }
    return enriched, summary


def merge_citation_summaries(parts: list[dict[str, Any]]) -> dict[str, Any]:
    """合并多条回答的引用统计。"""
    by_article: dict[int, dict[str, Any]] = {}
    by_channel: dict[str, int] = {}
    total = matched = 0
    tracked = 0
    for part in parts:
        tracked = max(tracked, int(part.get("tracked_link_count") or 0))
        total += int(part.get("total_citations") or 0)
        matched += int(part.get("matched_citation_count") or 0)
        for item in part.get("by_article") or []:
            aid = int(item.get("article_id") or 0)
            key = aid if aid else str(item.get("url") or "")
            stat = by_article.setdefault(
                key,
                {
                    "article_id": int(item.get("article_id") or 0),
                    "title": item.get("title") or "",
                    "url": item.get("url") or "",
                    "platform": item.get("platform") or "",
                    "account_id": item.get("account_id"),
                    "citation_count": 0,
                    "cited_channels": set(),
                },
            )
            stat["citation_count"] += int(item.get("citation_count") or 0)
            for ch in item.get("cited_channels") or []:
                stat["cited_channels"].add(ch)
        for ch, cnt in (part.get("by_channel") or {}).items():
            by_channel[ch] = by_channel.get(ch, 0) + int(cnt)

    by_article_list = []
    for stat in by_article.values():
        stat["cited_channels"] = sorted(stat["cited_channels"])
        by_article_list.append(stat)
    by_article_list.sort(key=lambda x: (-x["citation_count"], x["title"]))

    return {
        "tracked_link_count": tracked,
        "total_citations": total,
        "matched_citation_count": matched,
        "matched_article_count": len(by_article),
        "match_rate": round(matched / total, 4) if total else 0.0,
        "by_article": by_article_list,
        "by_channel": by_channel,
    }


async def _resolve_publish_account(
    session: AsyncSession,
    *,
    user_id: int,
    account_id: int | None,
    platform: str,
) -> PublishAccount:
    if account_id:
        account = await session.get(PublishAccount, account_id)
        if account is not None and account.user_id == user_id:
            return account

    plat = (platform or "").strip()
    if plat:
        rows = (
            await session.execute(
                select(PublishAccount)
                .where(
                    PublishAccount.user_id == user_id,
                    PublishAccount.platform == plat,
                    PublishAccount.enabled.is_(True),
                )
                .order_by(PublishAccount.id.desc())
            )
        ).scalars().all()
        for account in rows:
            publisher = get_publisher(account.platform)
            if has_profile(publisher.profile_key(account.id)):
                return account

    raise AppError(
        "找不到已登录的发文账号，请先在「配置中心 → 发布平台账号」登录对应平台"
    )


async def open_in_publish_browser(
    session: AsyncSession,
    *,
    user_id: int,
    url: str,
    account_id: int | None = None,
    platform: str = "",
) -> str:
    """用发文账号的登录浏览器（有头）打开链接，与日常浏览器隔离。"""
    import asyncio

    from app.services.browser import persistent_page

    target = (url or "").strip()
    if not target.startswith(("http://", "https://")):
        raise AppError("无效的文章链接")

    account = await _resolve_publish_account(
        session,
        user_id=user_id,
        account_id=account_id,
        platform=platform,
    )
    publisher = get_publisher(account.platform)
    key = publisher.profile_key(account.id)
    if not has_profile(key):
        raise AppError(
            f"账号「{account.name}」尚未登录，请先到「配置中心 → 发布平台账号」点登录"
        )

    async def _hold() -> None:
        try:
            async with persistent_page(key, headless=False) as (context, page):
                await page.goto(target, wait_until="domcontentloaded", timeout=60_000)
                closed = asyncio.Event()

                def _on_close() -> None:
                    closed.set()

                context.on("close", lambda _=None: _on_close())
                try:
                    await asyncio.wait_for(closed.wait(), timeout=7200)
                except TimeoutError:
                    logger.info(f"[{key}] 链接浏览窗口已达最长等待，自动关闭")
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"[{key}] 打开发文链接失败 url={target}: {exc}")

    asyncio.create_task(_hold())
    return (
        f"已在「{account.name}」的发文登录浏览器中打开，"
        "请查看弹出的窗口（与日常浏览器账号相互独立）"
    )


async def open_published_link(
    session: AsyncSession, link_id: int, *, user_id: int
) -> str:
    row = await session.get(PublishedArticleLink, link_id)
    if row is None or row.user_id != user_id:
        raise NotFoundError(f"链接 {link_id} 不存在")

    account_id = row.account_id
    platform = row.platform
    if account_id is None and row.publish_task_id:
        task = await session.get(PublishTask, row.publish_task_id)
        if task is not None and task.user_id == user_id:
            account_id = task.account_id
            platform = platform or task.platform

    return await open_in_publish_browser(
        session,
        user_id=user_id,
        url=row.url,
        account_id=account_id,
        platform=platform,
    )
