"""发文：平台清单、账号配置、任务投递与追踪。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from app.api.deps import CurrentUser, SessionDep
from app.core.exceptions import NotFoundError
from app.core.security import encrypt, is_mask, mask
from app.models.publish import PublishAccount, PublishTask
from app.schemas.common import OkResponse, PageResult
from app.schemas.publish import (
    PlatformInfo,
    PublishAccountCreate,
    PublishAccountOut,
    PublishAccountUpdate,
    PublishDispatchRequest,
    PublishPreview,
    PublishTaskOut,
)
from app.services import publish_service
from app.services.publish import all_publishers, get_publisher

router = APIRouter(prefix="/publish", tags=["自动发文"])


def _secret_keys(platform: str) -> set[str]:
    return {f.key for f in get_publisher(platform).credential_fields() if f.secret}


def _encrypt_credentials(
    platform: str, incoming: dict[str, Any], existing: dict[str, Any] | None = None
) -> dict[str, Any]:
    """敏感字段加密存储；前端回传脱敏占位符时保留原值。"""
    secrets = _secret_keys(platform)
    existing = existing or {}
    stored: dict[str, Any] = {}
    for key, value in (incoming or {}).items():
        if key not in secrets or not isinstance(value, str):
            stored[key] = value
        elif is_mask(value) or not value:
            stored[key] = existing.get(key, "")
        else:
            stored[key] = encrypt(value)
    return stored


def _to_out(account: PublishAccount) -> PublishAccountOut:
    secrets = _secret_keys(account.platform)
    safe = {
        k: (mask(v) if k in secrets and isinstance(v, str) else v)
        for k, v in (account.credentials or {}).items()
    }
    data = PublishAccountOut.model_validate(account)
    data.credentials = safe
    return data


# ---------------- 平台 ----------------
@router.get("/platforms", response_model=list[PlatformInfo])
async def list_platforms(user: CurrentUser) -> list[PlatformInfo]:
    """平台能力清单。前端据此渲染配置表单和发送选项。"""
    return [p.info() for p in all_publishers()]


# ---------------- 账号 ----------------
@router.get("/accounts", response_model=list[PublishAccountOut])
async def list_accounts(
    session: SessionDep, user: CurrentUser, platform: str | None = None
) -> list[PublishAccountOut]:
    accounts = await publish_service.list_accounts_by_platform(
        session, platform, user_id=user.id
    )
    return [_to_out(a) for a in accounts]


@router.post("/accounts", response_model=PublishAccountOut, status_code=201)
async def create_account(
    session: SessionDep, user: CurrentUser, payload: PublishAccountCreate
) -> PublishAccountOut:
    get_publisher(payload.platform)
    account = PublishAccount(
        user_id=user.id,
        platform=payload.platform,
        name=payload.name,
        credentials=_encrypt_credentials(payload.platform, payload.credentials),
        options=payload.options,
        enabled=payload.enabled,
        remark=payload.remark,
    )
    session.add(account)
    await session.commit()
    await session.refresh(account)
    return _to_out(account)


@router.patch("/accounts/{account_id}", response_model=PublishAccountOut)
async def update_account(
    session: SessionDep,
    user: CurrentUser,
    account_id: int,
    payload: PublishAccountUpdate,
) -> PublishAccountOut:
    account = await session.get(PublishAccount, account_id)
    if account is None or account.user_id != user.id:
        raise NotFoundError(f"发布账号 {account_id} 不存在")

    data = payload.model_dump(exclude_unset=True)
    if "credentials" in data:
        account.credentials = _encrypt_credentials(
            account.platform, data.pop("credentials"), account.credentials
        )
    for key, value in data.items():
        setattr(account, key, value)

    await session.commit()
    await session.refresh(account)
    return _to_out(account)


@router.delete("/accounts/{account_id}", response_model=OkResponse)
async def delete_account(
    session: SessionDep, user: CurrentUser, account_id: int
) -> OkResponse:
    account = await session.get(PublishAccount, account_id)
    if account is None or account.user_id != user.id:
        raise NotFoundError(f"发布账号 {account_id} 不存在")
    await session.delete(account)
    await session.commit()
    return OkResponse(message="已删除")


@router.post("/accounts/{account_id}/check", response_model=OkResponse)
async def check_account(
    session: SessionDep, user: CurrentUser, account_id: int
) -> OkResponse:
    """无头检测登录态是否还有效。"""
    ok, message = await publish_service.check_account(
        session, account_id, user_id=user.id
    )
    return OkResponse(ok=ok, message=message)


@router.post("/accounts/{account_id}/login", response_model=OkResponse)
async def login_account(
    session: SessionDep, user: CurrentUser, account_id: int
) -> OkResponse:
    """弹出浏览器登录：自动填好账号密码，滑块和验证码由用户手动过。

    会一直阻塞到登录成功或超时（最长 5 分钟），前端要用长超时调用。
    """
    ok, message = await publish_service.login_account(
        session, account_id, user_id=user.id
    )
    return OkResponse(ok=ok, message=message)


@router.post("/accounts/{account_id}/logout", response_model=OkResponse)
async def logout_account(
    session: SessionDep, user: CurrentUser, account_id: int
) -> OkResponse:
    """清除本地登录态，用于换号或登录态出问题时重来。"""
    await publish_service.logout_account(session, account_id, user_id=user.id)
    return OkResponse(message="已清除登录态，下次发文前需要重新登录")


# ---------------- 发送 ----------------
@router.post("/preview", response_model=PublishPreview)
async def preview(
    session: SessionDep,
    user: CurrentUser,
    article_id: int,
    platform: str,
    payload: dict[str, Any] | None = None,
) -> PublishPreview:
    """预览内容在目标平台会被怎么适配（截断、降级、忽略标签）。"""
    return await publish_service.preview(
        session, article_id, platform, payload or {}, user_id=user.id
    )


@router.post("/dispatch", response_model=list[PublishTaskOut], status_code=201)
async def dispatch(
    session: SessionDep, user: CurrentUser, payload: PublishDispatchRequest
) -> list[PublishTask]:
    """「去发送」：一篇文章一次性投递到多个平台，立即返回任务列表。"""
    return await publish_service.dispatch(session, payload, user_id=user.id)


# ---------------- 任务 ----------------
@router.get("/tasks", response_model=PageResult[PublishTaskOut])
async def list_tasks(
    session: SessionDep,
    user: CurrentUser,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    article_id: int | None = None,
    platform: str | None = None,
    status: str | None = None,
) -> PageResult[PublishTaskOut]:
    stmt = select(PublishTask).where(PublishTask.user_id == user.id)
    count_stmt = (
        select(func.count())
        .select_from(PublishTask)
        .where(PublishTask.user_id == user.id)
    )
    for column, value in (
        (PublishTask.article_id, article_id),
        (PublishTask.platform, platform),
        (PublishTask.status, status),
    ):
        if value is not None:
            stmt = stmt.where(column == value)
            count_stmt = count_stmt.where(column == value)

    total = int((await session.execute(count_stmt)).scalar_one())
    result = await session.execute(
        stmt.order_by(PublishTask.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return PageResult[PublishTaskOut](
        items=[PublishTaskOut.model_validate(t) for t in result.scalars().all()],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/tasks/{task_id}", response_model=PublishTaskOut)
async def get_task(
    session: SessionDep, user: CurrentUser, task_id: int
) -> PublishTask:
    task = await session.get(PublishTask, task_id)
    if task is None or task.user_id != user.id:
        raise NotFoundError(f"发布任务 {task_id} 不存在")
    return task


@router.post("/tasks/{task_id}/retry", response_model=PublishTaskOut)
async def retry_task(
    session: SessionDep, user: CurrentUser, task_id: int
) -> PublishTask:
    return await publish_service.retry_task(session, task_id, user_id=user.id)


@router.post("/tasks/{task_id}/open-result", response_model=OkResponse)
async def open_task_result(
    session: SessionDep, user: CurrentUser, task_id: int
) -> OkResponse:
    """用该任务发布账号的登录浏览器（有头）打开结果链接。

    与日常 Chrome 不是同一套 Cookie，避免点开后因账号不同提示草稿失效。
    """
    message = await publish_service.open_task_result(
        session, task_id, user_id=user.id
    )
    return OkResponse(message=message)


@router.delete("/tasks/{task_id}", response_model=OkResponse)
async def delete_task(
    session: SessionDep, user: CurrentUser, task_id: int
) -> OkResponse:
    task = await session.get(PublishTask, task_id)
    if task is None or task.user_id != user.id:
        raise NotFoundError(f"发布任务 {task_id} 不存在")
    await session.delete(task)
    await session.commit()
    return OkResponse(message="已删除")
