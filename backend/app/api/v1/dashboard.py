"""首页概览统计。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from sqlalchemy import func, select

from app.api.deps import CurrentUser, SessionDep
from app.models.article import Article
from app.models.enums import TaskStatus
from app.models.geo import GeoTask
from app.models.publish import PublishAccount, PublishTask
from app.services.task_runner import runner

router = APIRouter(prefix="/dashboard", tags=["概览"])


async def _count(session: SessionDep, model: Any, *conditions: Any) -> int:
    stmt = select(func.count()).select_from(model)
    for condition in conditions:
        stmt = stmt.where(condition)
    return int((await session.execute(stmt)).scalar_one())


@router.get("/stats")
async def stats(session: SessionDep, user: CurrentUser) -> dict[str, Any]:
    uid = user.id
    return {
        "articles": {
            "total": await _count(session, Article, Article.user_id == uid),
            "published": await _count(
                session,
                Article,
                Article.user_id == uid,
                Article.status == "published",
            ),
        },
        "publish": {
            "accounts": await _count(
                session, PublishAccount, PublishAccount.user_id == uid
            ),
            "tasks": await _count(
                session, PublishTask, PublishTask.user_id == uid
            ),
            "success": await _count(
                session,
                PublishTask,
                PublishTask.user_id == uid,
                PublishTask.status == TaskStatus.SUCCESS,
            ),
            "failed": await _count(
                session,
                PublishTask,
                PublishTask.user_id == uid,
                PublishTask.status == TaskStatus.FAILED,
            ),
        },
        "geo": {
            "tasks": await _count(session, GeoTask, GeoTask.user_id == uid),
            "running": await _count(
                session,
                GeoTask,
                GeoTask.user_id == uid,
                GeoTask.status == TaskStatus.RUNNING,
            ),
        },
        "runner": runner.stats(),
    }
