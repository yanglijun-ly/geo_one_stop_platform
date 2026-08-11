"""首次启动的数据初始化：同步内置提示词，并为已有用户补齐预置发布账号。

GEO 通道与 LLM 配置在用户注册时由 tenant.provision_user 按用户开通；
已有 user_id IS NULL 的孤儿行留给首个注册用户 backfill。
"""

from __future__ import annotations

from sqlalchemy import delete, select

from app.core.database import session_scope
from app.core.logging import logger
from app.models.article import PromptTemplate
from app.models.setting import GeoChannelAccount
from app.models.user import User
from app.services.llm.builtin_prompts import BUILTIN_PROMPTS
from app.services.tenant import seed_publish_accounts, sync_preset_publish_usernames


# 已下线的境外 GEO 通道，启动时清理账号记录
_REMOVED_GEO_CHANNELS = ("chatgpt", "perplexity", "wenxin")


async def seed_prompts() -> None:
    """写入/同步内置提示词。内置模板 user_id=NULL，随代码更新覆盖文案。"""
    async with session_scope() as session:
        for item in BUILTIN_PROMPTS:
            result = await session.execute(
                select(PromptTemplate).where(
                    PromptTemplate.name == item["name"],
                    PromptTemplate.is_builtin.is_(True),
                )
            )
            existing = result.scalar_one_or_none()
            if existing is None:
                session.add(PromptTemplate(is_builtin=True, user_id=None, **item))
                logger.info(f"写入内置提示词模板：{item['name']}")
                continue
            changed = False
            for field in ("system_prompt", "user_prompt", "description", "variables"):
                new_val = item.get(field)
                if new_val is not None and getattr(existing, field) != new_val:
                    setattr(existing, field, new_val)
                    changed = True
            if existing.user_id is not None:
                existing.user_id = None
                changed = True
            if changed:
                logger.info(f"已同步内置提示词模板：{item['name']}")


async def seed_default_publish_accounts() -> None:
    """给库里已有用户补预置发文账号，并同步预置账号用户名。"""
    async with session_scope() as session:
        users = (
            await session.execute(select(User.id).where(User.is_active.is_(True)))
        ).scalars().all()
        total_created = 0
        total_synced = 0
        for user_id in users:
            total_created += await seed_publish_accounts(session, user_id=user_id)
            total_synced += await sync_preset_publish_usernames(session, user_id=user_id)
        if total_created:
            logger.info(f"已为现有用户补齐预置发布账号 {total_created} 条")
        if total_synced:
            logger.info(f"已同步预置发布账号用户名 {total_synced} 条")


async def cleanup_removed_geo_channels() -> None:
    """删除已下线 GEO 通道的账号配置。"""
    async with session_scope() as session:
        result = await session.execute(
            delete(GeoChannelAccount).where(
                GeoChannelAccount.channel.in_(_REMOVED_GEO_CHANNELS)
            )
        )
        removed = result.rowcount or 0
        if removed:
            logger.info(f"已清理下线 GEO 通道账号 {removed} 条：{_REMOVED_GEO_CHANNELS}")


async def run_bootstrap() -> None:
    await seed_prompts()
    await seed_default_publish_accounts()
    await cleanup_removed_geo_channels()
