"""发布任务编排：建任务 → 入队 → 执行 → 回写状态。"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import session_scope
from app.core.exceptions import NotFoundError
from app.core.logging import logger
from app.core.security import decrypt
from app.models.article import Article
from app.models.enums import ArticleStatus, TaskStatus
from app.models.publish import PublishAccount, PublishTask
from app.schemas.publish import PublishDispatchRequest, PublishPreview
from app.services.publish import PublishContext, get_publisher
from app.services.task_runner import runner


def _decrypt_credentials(raw: dict[str, Any], platform: str) -> dict[str, Any]:
    publisher = get_publisher(platform)
    secret_keys = {f.key for f in publisher.credential_fields() if f.secret}
    return {
        k: (decrypt(v) if k in secret_keys and isinstance(v, str) else v)
        for k, v in (raw or {}).items()
    }


async def _owned_article(
    session: AsyncSession, article_id: int, *, user_id: int
) -> Article:
    article = await session.get(Article, article_id)
    if article is None or article.user_id != user_id:
        raise NotFoundError(f"文章 {article_id} 不存在")
    return article


async def _owned_account(
    session: AsyncSession, account_id: int, *, user_id: int
) -> PublishAccount:
    account = await session.get(PublishAccount, account_id)
    if account is None or account.user_id != user_id:
        raise NotFoundError(f"发布账号 {account_id} 不存在")
    return account


async def _owned_task(
    session: AsyncSession, task_id: int, *, user_id: int
) -> PublishTask:
    task = await session.get(PublishTask, task_id)
    if task is None or task.user_id != user_id:
        raise NotFoundError(f"发布任务 {task_id} 不存在")
    return task


async def _build_context(
    session: AsyncSession, task: PublishTask
) -> PublishContext:
    article = await session.get(Article, task.article_id)
    if article is None:
        raise NotFoundError(f"文章 {task.article_id} 不存在")

    credentials: dict[str, Any] = {}
    options: dict[str, Any] = {}
    if task.account_id is not None:
        account = await session.get(PublishAccount, task.account_id)
        if account is None:
            raise NotFoundError(f"发布账号 {task.account_id} 不存在")
        credentials = _decrypt_credentials(account.credentials, task.platform)
        options = dict(account.options or {})

    return PublishContext(
        article_id=article.id,
        title=article.title,
        content=article.content,
        summary=article.summary,
        tags=list(article.tags or []),
        cover_url=article.cover_url,
        account_id=task.account_id,
        credentials=credentials,
        options=options,
        payload=dict(task.payload or {}),
    )


async def preview(
    session: AsyncSession,
    article_id: int,
    platform: str,
    payload: dict[str, Any],
    *,
    user_id: int,
) -> PublishPreview:
    """发送前预览：告诉用户内容在目标平台会被怎么改。"""
    article = await _owned_article(session, article_id, user_id=user_id)

    publisher = get_publisher(platform)
    ctx = PublishContext(
        article_id=article.id,
        title=article.title,
        content=article.content,
        summary=article.summary,
        tags=list(article.tags or []),
        cover_url=article.cover_url,
        payload=payload or {},
    )
    adapted = publisher.adapt(ctx)
    return PublishPreview(
        platform=platform,
        title=adapted.title,
        content=adapted.content,
        warnings=adapted.warnings,
    )


async def dispatch(
    session: AsyncSession, payload: PublishDispatchRequest, *, user_id: int
) -> list[PublishTask]:
    """「去发送」入口：一篇文章 → 多个平台，逐个建任务并入队。"""
    article = await _owned_article(session, payload.article_id, user_id=user_id)

    tasks: list[PublishTask] = []
    for target in payload.targets:
        get_publisher(target.platform)  # 平台不存在时提前报错
        if target.account_id is not None:
            await _owned_account(session, target.account_id, user_id=user_id)
        task = PublishTask(
            user_id=user_id,
            article_id=article.id,
            platform=target.platform,
            account_id=target.account_id,
            status=TaskStatus.PENDING,
            payload=target.payload,
            scheduled_at=payload.scheduled_at,
        )
        session.add(task)
        tasks.append(task)

    await session.commit()
    for task in tasks:
        await session.refresh(task)
        await runner.submit(
            key=f"publish:{task.id}",
            kind="publish",
            coro_factory=lambda tid=task.id: execute_task(tid),
        )
    return tasks


async def execute_task(task_id: int) -> None:
    """后台执行单条发布任务。自带独立会话，不依赖请求生命周期。"""
    async with session_scope() as session:
        task = await session.get(PublishTask, task_id)
        if task is None:
            logger.error(f"发布任务 {task_id} 不存在")
            return
        task.status = TaskStatus.RUNNING
        task.started_at = datetime.now(timezone.utc)
        task.error_message = ""
        task.finished_at = None
        await session.commit()

        try:
            ctx = await _build_context(session, task)
            publisher = get_publisher(task.platform)
            result = await publisher.publish(ctx)
        except asyncio.CancelledError:
            logger.warning(f"发布任务 {task_id} 被取消或超时")
            task.status = TaskStatus.FAILED
            task.error_message = "任务执行超时或被中断，请重试"
            task.finished_at = datetime.now(timezone.utc)
            await session.commit()
            raise
        except Exception as exc:  # noqa: BLE001 失败要落库而不是冒泡
            logger.exception(f"发布任务 {task_id} 执行失败: {exc}")
            task.status = TaskStatus.FAILED
            task.error_message = str(exc)
            task.finished_at = datetime.now(timezone.utc)
            await session.commit()
            return

        task.status = TaskStatus.SUCCESS if result.success else TaskStatus.FAILED
        task.result_url = result.url
        task.result_detail = result.detail
        task.error_message = "" if result.success else result.message
        task.logs = result.logs
        task.finished_at = datetime.now(timezone.utc)

        if result.success:
            article = await session.get(Article, task.article_id)
            if article and article.status != ArticleStatus.PUBLISHED:
                article.status = ArticleStatus.PUBLISHED
            from app.services.published_link_service import upsert_from_publish_task

            await upsert_from_publish_task(session, task)
        await session.commit()
        logger.info(f"发布任务 {task_id} 完成 status={task.status}")


async def retry_task(
    session: AsyncSession, task_id: int, *, user_id: int
) -> PublishTask:
    task = await _owned_task(session, task_id, user_id=user_id)
    task.status = TaskStatus.PENDING
    task.retry_count += 1
    task.error_message = ""
    task.logs = []
    task.finished_at = None
    task.result_url = ""
    await session.commit()
    await session.refresh(task)
    await runner.submit(
        key=f"publish:{task.id}",
        kind="publish",
        coro_factory=lambda tid=task.id: execute_task(tid),
    )
    return task


async def check_account(
    session: AsyncSession, account_id: int, *, user_id: int
) -> tuple[bool, str]:
    account = await _owned_account(session, account_id, user_id=user_id)

    publisher = get_publisher(account.platform)
    ctx = PublishContext(
        article_id=0,
        title="",
        content="",
        account_id=account.id,
        credentials=_decrypt_credentials(account.credentials, account.platform),
        options=dict(account.options or {}),
    )
    ok, message = await publisher.check_credentials(ctx)
    account.last_checked_at = datetime.now(timezone.utc)
    account.last_check_result = "valid" if ok else "invalid"
    await session.commit()
    return ok, message


async def login_account(
    session: AsyncSession, account_id: int, *, user_id: int
) -> tuple[bool, str]:
    """弹出有头浏览器，自动填账密后等用户过验证码，成功即保存登录态。"""
    account = await _owned_account(session, account_id, user_id=user_id)

    publisher = get_publisher(account.platform)
    credentials = _decrypt_credentials(account.credentials, account.platform)
    # 合并账号 options（如网易号 wemediaId），供登录后跳转新版首页
    if isinstance(account.options, dict):
        for key, value in account.options.items():
            if key not in credentials and value not in (None, ""):
                credentials[key] = value
    state = await publisher.login(account.id, credentials, wait_seconds=300)

    account.last_checked_at = datetime.now(timezone.utc)
    account.last_check_result = "valid" if state.logged_in else "invalid"
    await session.commit()
    return state.logged_in, state.message


async def logout_account(
    session: AsyncSession, account_id: int, *, user_id: int
) -> None:
    """清掉本地登录态，下次需要重新登录。"""
    account = await _owned_account(session, account_id, user_id=user_id)

    await get_publisher(account.platform).logout(account.id)
    account.last_check_result = "unknown"
    account.last_checked_at = None
    await session.commit()


async def open_task_result(
    session: AsyncSession, task_id: int, *, user_id: int
) -> str:
    """用该任务账号的发文登录浏览器（有头）打开结果链接。

    与日常 Chrome 隔离，保证看到的是投递时同一套登录态。
    浏览器在后台保持打开，直到用户手动关掉窗口。
    """
    import asyncio

    from app.core.exceptions import AppError
    from app.services.browser import has_profile, persistent_page

    task = await session.get(PublishTask, task_id)
    if task is None or task.user_id != user_id:
        raise NotFoundError(f"发布任务 {task_id} 不存在")
    url = (task.result_url or "").strip()
    if not url.startswith(("http://", "https://")):
        raise AppError("该任务没有可打开的结果链接")
    if not task.account_id:
        raise AppError("该任务没有关联发布账号，无法用登录浏览器打开")

    publisher = get_publisher(task.platform)
    key = publisher.profile_key(task.account_id)
    if not has_profile(key):
        raise AppError("该账号尚未登录，请先到「配置中心 → 发布平台账号」点登录")

    async def _hold() -> None:
        try:
            async with persistent_page(key, headless=False) as (context, page):
                await page.goto(url, wait_until="domcontentloaded", timeout=60_000)
                closed = asyncio.Event()

                def _on_close() -> None:
                    closed.set()

                context.on("close", lambda _=None: _on_close())
                # 用户关掉窗口前一直挂起；最长 2 小时防僵尸
                try:
                    await asyncio.wait_for(closed.wait(), timeout=7200)
                except TimeoutError:
                    logger.info(f"[{key}] 结果页浏览器已达最长等待，自动关闭")
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"[{key}] 打开结果链接失败 url={url}: {exc}")

    asyncio.create_task(_hold())
    return "已在发文登录浏览器中打开，请查看弹出的窗口（与日常浏览器账号相互独立）"


async def list_accounts_by_platform(
    session: AsyncSession, platform: str | None = None, *, user_id: int
) -> list[PublishAccount]:
    stmt = (
        select(PublishAccount)
        .where(PublishAccount.user_id == user_id)
        .order_by(PublishAccount.id.desc())
    )
    if platform:
        stmt = stmt.where(PublishAccount.platform == platform)
    result = await session.execute(stmt)
    return list(result.scalars().all())
