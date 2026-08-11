"""GEO 观测：通道管理、任务创建与结果查询。"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from app.api.deps import CurrentUser, SessionDep
from app.core.exceptions import NotFoundError
from app.models.geo import GeoAnswer, GeoBrandMention, GeoTask, GeoTaskRun
from app.models.publish import PublishedArticleLink
from app.models.setting import GeoChannelAccount
from app.schemas.common import OkResponse, PageResult
from app.schemas.geo import (
    GeoAnswerOut,
    GeoBoardOverview,
    GeoBrandMentionOut,
    GeoChannelInfo,
    GeoChannelUpdate,
    GeoCitation,
    GeoTaskBatchRequest,
    GeoTaskBatchResult,
    GeoTaskCreate,
    GeoTaskDetail,
    GeoTaskOut,
    GeoTaskRunOut,
    PublishedArticleLinkCreate,
    PublishedArticleLinkOut,
    PublishedLinkBatchRequest,
    PublishedLinkOpenRequest,
    PublishedLinkRefreshResult,
)
from app.services import geo_service
from app.services.browser import safe_key
from app.services.geo import all_specs, build_channel, reload_specs
from app.services.geo.analyzer import build_brand_matrix
from app.services.geo.browser import clear_profile, profile_dir
from app.services.geo.citations import enrich_citations
from app.services.published_link_service import (
    add_manual_link,
    delete_owned_link,
    delete_owned_links_batch,
    enrich_citations_with_published_links,
    load_user_link_index,
    merge_citation_summaries,
    open_in_publish_browser,
    open_published_link,
    purge_non_public_links,
    refresh_from_logged_in_accounts,
)
from app.services.geo_analytics import build_board
from app.services.publish_service import _decrypt_credentials

from app.services.task_runner import runner

router = APIRouter(prefix="/geo", tags=["GEO 观测"])


def _channel_profile_key(user_id: int, channel: str) -> str:
    return safe_key("u", user_id, channel)


# ---------------- 通道 ----------------
@router.get("/channels", response_model=list[GeoChannelInfo])
async def list_channels(session: SessionDep, user: CurrentUser) -> list[GeoChannelInfo]:
    result = await session.execute(
        select(GeoChannelAccount).where(GeoChannelAccount.user_id == user.id)
    )
    accounts = {row.channel: row for row in result.scalars().all()}

    infos: list[GeoChannelInfo] = []
    for spec in all_specs():
        account = accounts.get(spec.channel)
        infos.append(
            GeoChannelInfo(
                channel=spec.channel,
                name=spec.name,
                entry_url=spec.entry_url,
                implemented=bool(spec.input and spec.answer_blocks),
                requires_login=spec.requires_login,
                logged_in=bool(account and account.logged_in),
                enabled=bool(account.enabled) if account else True,
                last_checked_at=account.last_checked_at if account else None,
                last_error=account.last_error if account else "",
                overrides=dict(account.overrides or {}) if account else {},
            )
        )
    return infos


@router.patch("/channels/{channel}", response_model=OkResponse)
async def update_channel(
    session: SessionDep, user: CurrentUser, channel: str, payload: GeoChannelUpdate
) -> OkResponse:
    result = await session.execute(
        select(GeoChannelAccount).where(
            GeoChannelAccount.user_id == user.id,
            GeoChannelAccount.channel == channel,
        )
    )
    account = result.scalar_one_or_none()
    if account is None:
        raise NotFoundError(f"GEO 通道 {channel} 不存在")

    if payload.enabled is not None:
        account.enabled = payload.enabled
    if payload.overrides is not None:
        account.overrides = payload.overrides
    await session.commit()
    return OkResponse(message="已更新")


async def _get_or_create_account(
    session: SessionDep, channel: str, *, user_id: int
) -> GeoChannelAccount:
    """取通道账号记录；yaml 里有但库里没时补建，避免检测结果写不回去。"""
    specs = {s.channel: s for s in all_specs()}
    if channel not in specs:
        raise NotFoundError(f"GEO 通道 {channel} 不存在")

    result = await session.execute(
        select(GeoChannelAccount).where(
            GeoChannelAccount.user_id == user_id,
            GeoChannelAccount.channel == channel,
        )
    )
    account = result.scalar_one_or_none()
    if account is None:
        pkey = _channel_profile_key(user_id, channel)
        account = GeoChannelAccount(
            user_id=user_id,
            channel=channel,
            display_name=specs[channel].name,
            enabled=True,
            profile_dir=f"u{user_id}/{channel}",
        )
        session.add(account)
        await session.flush()
        # 确保目录存在
        profile_dir(pkey)
    return account


@router.post("/channels/{channel}/login", response_model=OkResponse)
async def open_login(
    session: SessionDep, user: CurrentUser, channel: str
) -> OkResponse:
    """弹出有头浏览器让用户扫码登录，登录态会持久化到本地 profile 目录。

    会阻塞到登录成功或超时（最长 5 分钟），前端需要用长超时调用。
    """
    account = await _get_or_create_account(session, channel, user_id=user.id)
    pkey = _channel_profile_key(user.id, channel)
    reload_specs()
    worker = build_channel(channel, account.overrides, profile_key=pkey)
    state = await worker.open_for_login(wait_seconds=300)
    account.logged_in = state.logged_in
    account.last_checked_at = datetime.now(timezone.utc)
    account.last_error = "" if state.logged_in else state.message
    await session.commit()
    return OkResponse(ok=state.logged_in, message=state.message)


@router.post("/channels/{channel}/check", response_model=OkResponse)
async def check_channel(
    session: SessionDep, user: CurrentUser, channel: str
) -> OkResponse:
    account = await _get_or_create_account(session, channel, user_id=user.id)
    pkey = _channel_profile_key(user.id, channel)
    reload_specs()
    worker = build_channel(channel, account.overrides, profile_key=pkey)

    state = await worker.check_login(headless=True)
    account.logged_in = state.logged_in
    account.last_checked_at = datetime.now(timezone.utc)
    account.last_error = "" if state.logged_in else state.message
    await session.commit()
    return OkResponse(ok=state.logged_in, message=state.message)


@router.post("/channels/{channel}/logout", response_model=OkResponse)
async def logout_channel(
    session: SessionDep, user: CurrentUser, channel: str
) -> OkResponse:
    pkey = _channel_profile_key(user.id, channel)
    await clear_profile(pkey)
    result = await session.execute(
        select(GeoChannelAccount).where(
            GeoChannelAccount.user_id == user.id,
            GeoChannelAccount.channel == channel,
        )
    )
    account = result.scalar_one_or_none()
    if account:
        account.logged_in = False
        account.last_error = ""
        await session.commit()
    return OkResponse(message="已清除登录态")


@router.post("/channels/reload", response_model=OkResponse)
async def reload_channel_config(user: CurrentUser) -> OkResponse:
    """改完 channels.yaml 后热重载选择器，不用重启服务。"""
    reload_specs()
    return OkResponse(message="选择器配置已重新加载")


@router.get("/published-links", response_model=list[PublishedArticleLinkOut])
async def list_published_links(
    session: SessionDep, user: CurrentUser
) -> list[PublishedArticleLinkOut]:
    """当前用户已发文章链接库（只读列表，不触发账号抓取）。"""
    await purge_non_public_links(session, user_id=user.id)
    await session.commit()
    rows = (
        await session.execute(
            select(PublishedArticleLink)
            .where(PublishedArticleLink.user_id == user.id)
            .order_by(PublishedArticleLink.published_at.desc())
        )
    ).scalars().all()
    return [PublishedArticleLinkOut.model_validate(row) for row in rows]


@router.post("/published-links", response_model=PublishedArticleLinkOut, status_code=201)
async def create_published_link(
    session: SessionDep, user: CurrentUser, payload: PublishedArticleLinkCreate
) -> PublishedArticleLinkOut:
    """手动添加已发文章链接。"""
    row = await add_manual_link(
        session,
        user_id=user.id,
        url=payload.url,
        title=payload.title,
        platform=payload.platform,
        account_id=payload.account_id,
    )
    await session.commit()
    await session.refresh(row)
    return PublishedArticleLinkOut.model_validate(row)


@router.delete("/published-links/{link_id}", response_model=OkResponse)
async def remove_published_link(
    session: SessionDep, user: CurrentUser, link_id: int
) -> OkResponse:
    try:
        await delete_owned_link(session, link_id, user_id=user.id)
    except ValueError as exc:
        raise NotFoundError(str(exc)) from exc
    await session.commit()
    return OkResponse(message="已删除")


@router.post("/published-links/batch-delete", response_model=GeoTaskBatchResult)
async def batch_remove_published_links(
    session: SessionDep, user: CurrentUser, payload: PublishedLinkBatchRequest
) -> GeoTaskBatchResult:
    ok, failed = await delete_owned_links_batch(
        session, payload.link_ids, user_id=user.id
    )
    await session.commit()
    return GeoTaskBatchResult(
        ok=ok, failed=failed, message=f"已删除 {ok} 条，失败 {failed} 条"
    )


@router.post("/published-links/{link_id}/open", response_model=OkResponse)
async def open_published_link_endpoint(
    session: SessionDep, user: CurrentUser, link_id: int
) -> OkResponse:
    """用关联发文账号的登录浏览器打开该链接。"""
    message = await open_published_link(session, link_id, user_id=user.id)
    return OkResponse(message=message)


@router.post("/published-links/open", response_model=OkResponse)
async def open_published_link_url(
    session: SessionDep, user: CurrentUser, payload: PublishedLinkOpenRequest
) -> OkResponse:
    """用发文登录浏览器打开指定 URL（用于观测详情中的己方引用等）。"""
    message = await open_in_publish_browser(
        session,
        user_id=user.id,
        url=payload.url,
        account_id=payload.account_id,
        platform=payload.platform,
    )
    return OkResponse(message=message)


@router.post("/published-links/refresh", response_model=PublishedLinkRefreshResult)
async def refresh_published_links(
    session: SessionDep, user: CurrentUser
) -> PublishedLinkRefreshResult:
    """一键更新：检查所有已登录发文账号，抓取各平台已发布文章链接。"""
    result = await refresh_from_logged_in_accounts(
        session,
        user_id=user.id,
        decrypt_credentials=_decrypt_credentials,
    )
    await session.commit()
    return PublishedLinkRefreshResult.model_validate(result)


# ---------------- 任务 ----------------
@router.post("/tasks", response_model=GeoTaskOut, status_code=201)
async def create_task(
    session: SessionDep, user: CurrentUser, payload: GeoTaskCreate
) -> GeoTask:
    return await geo_service.create_task(session, payload, user_id=user.id)


@router.get("/tasks", response_model=PageResult[GeoTaskOut])
async def list_tasks(
    session: SessionDep,
    user: CurrentUser,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    status: str | None = None,
) -> PageResult[GeoTaskOut]:
    stmt = select(GeoTask).where(GeoTask.user_id == user.id)
    count_stmt = (
        select(func.count()).select_from(GeoTask).where(GeoTask.user_id == user.id)
    )
    if status:
        stmt = stmt.where(GeoTask.status == status)
        count_stmt = count_stmt.where(GeoTask.status == status)

    total = int((await session.execute(count_stmt)).scalar_one())
    result = await session.execute(
        stmt.order_by(GeoTask.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return PageResult[GeoTaskOut](
        items=[GeoTaskOut.model_validate(t) for t in result.scalars().all()],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/tasks/{task_id}", response_model=GeoTaskDetail)
async def get_task(
    session: SessionDep, user: CurrentUser, task_id: int
) -> GeoTaskDetail:
    task = await geo_service.get_owned_task(session, task_id, user_id=user.id)

    answers = list(
        (
            await session.execute(
                select(GeoAnswer)
                .where(GeoAnswer.task_id == task_id)
                .order_by(GeoAnswer.id)
            )
        )
        .scalars()
        .all()
    )
    mentions = list(
        (
            await session.execute(
                select(GeoBrandMention)
                .where(GeoBrandMention.task_id == task_id)
                .order_by(GeoBrandMention.id)
            )
        )
        .scalars()
        .all()
    )

    # 旧数据可能没有 source_platform / new_chat_ok，读出时用当前链接库重新匹配己方
    link_index = await load_user_link_index(session, user_id=user.id)
    answer_outs: list[GeoAnswerOut] = []
    citation_summaries: list[dict] = []
    for answer in answers:
        out = GeoAnswerOut.model_validate(answer)
        matched_cites, cite_summary = enrich_citations_with_published_links(
            answer.citations,
            link_index,
        )
        citation_summaries.append(cite_summary)
        for item in matched_cites:
            item.setdefault("channel", answer.channel)
        out.citations = [
            GeoCitation(**item) for item in enrich_citations(matched_cites)
        ]
        answer_outs.append(out)

    detail = GeoTaskDetail.model_validate(task)
    detail.answers = answer_outs
    detail.mentions = [GeoBrandMentionOut.model_validate(m) for m in mentions]
    if citation_summaries:
        report = dict(detail.report or {})
        report["own_citation_summary"] = merge_citation_summaries(
            citation_summaries
        )
        detail.report = report

    # 始终按最新规则现场重建：仅目标品牌 + 评价全文 + 引用挂矩阵
    detail.brand_matrix = build_brand_matrix(
        mentions=[
            {
                "brand": m.brand,
                "channel": m.channel,
                "rank": m.rank,
                "evaluation": m.evaluation,
                "sentiment": m.sentiment,
                "answer_id": m.answer_id,
                "is_target": m.is_target,
            }
            for m in mentions
        ],
        answers=answers,
        target_brands=list(task.target_brands or []),
        channels=list(task.channels or []),
    )
    return detail


@router.post("/answers/{answer_id}/open", response_model=OkResponse)
async def open_geo_answer(
    session: SessionDep, user: CurrentUser, answer_id: int
) -> OkResponse:
    """用 GEO 通道登录浏览器打开对应 AI 平台聊天页。"""
    message = await geo_service.open_answer_in_browser(
        session, answer_id, user_id=user.id
    )
    return OkResponse(message=message)


@router.post("/tasks/batch-rerun", response_model=GeoTaskBatchResult)
async def batch_rerun_tasks(
    session: SessionDep, user: CurrentUser, payload: GeoTaskBatchRequest
) -> GeoTaskBatchResult:
    return await geo_service.batch_rerun_tasks(
        session, payload.task_ids, user_id=user.id
    )


@router.post("/tasks/batch-delete", response_model=GeoTaskBatchResult)
async def batch_delete_tasks(
    session: SessionDep, user: CurrentUser, payload: GeoTaskBatchRequest
) -> GeoTaskBatchResult:
    return await geo_service.batch_delete_tasks(
        session, payload.task_ids, user_id=user.id
    )


@router.get("/board", response_model=GeoBoardOverview)
async def geo_board(
    session: SessionDep,
    user: CurrentUser,
    brand: str | None = Query(None, description="按目标品牌筛选看板数据"),
) -> GeoBoardOverview:
    return await build_board(session, user_id=user.id, brand=brand)


@router.get("/tasks/{task_id}/runs", response_model=list[GeoTaskRunOut])
async def list_task_runs(
    session: SessionDep, user: CurrentUser, task_id: int
) -> list[GeoTaskRunOut]:
    await geo_service.get_owned_task(session, task_id, user_id=user.id)
    rows = (
        await session.execute(
            select(GeoTaskRun)
            .where(GeoTaskRun.task_id == task_id, GeoTaskRun.user_id == user.id)
            .order_by(GeoTaskRun.run_no.desc())
        )
    ).scalars().all()
    return [GeoTaskRunOut.model_validate(r) for r in rows]


@router.post("/tasks/{task_id}/rerun", response_model=GeoTaskOut)
async def rerun_task(
    session: SessionDep, user: CurrentUser, task_id: int
) -> GeoTask:
    return await geo_service.rerun_task(session, task_id, user_id=user.id)


@router.post("/tasks/{task_id}/cancel", response_model=OkResponse)
async def cancel_task(
    session: SessionDep, user: CurrentUser, task_id: int
) -> OkResponse:
    await geo_service.get_owned_task(session, task_id, user_id=user.id)
    cancelled = runner.cancel(f"geo:{task_id}")
    return OkResponse(
        ok=cancelled, message="已取消" if cancelled else "任务未在运行中"
    )


@router.delete("/tasks/{task_id}", response_model=OkResponse)
async def delete_task(
    session: SessionDep, user: CurrentUser, task_id: int
) -> OkResponse:
    await geo_service.delete_task(session, task_id, user_id=user.id)
    return OkResponse(message="已删除")
