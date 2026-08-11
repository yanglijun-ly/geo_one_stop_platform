"""多租户开通与孤儿数据回填。"""

from __future__ import annotations

from pathlib import Path

import yaml
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import logger
from app.core.security import encrypt
from app.models.article import Article, PromptTemplate
from app.models.geo import GeoTask
from app.models.publish import PublishAccount, PublishTask
from app.models.setting import AppSetting, GeoChannelAccount, LLMProfile
from app.services.setting_service import (
    DEFAULT_PROFILE_NAME,
    KEY_GEO_RUNTIME,
    KEY_LLM_LEGACY,
)
from app.schemas.setting import GeoRuntimeConfig

_CHANNELS_YAML = Path(__file__).resolve().parent / "geo" / "channels.yaml"


def _load_channel_specs() -> dict[str, dict]:
    """直接读 channels.yaml，避免经 geo 包初始化拉起 Playwright。"""
    raw = yaml.safe_load(_CHANNELS_YAML.read_text(encoding="utf-8")) or {}
    # 文件顶层即 channel -> spec
    return {
        str(k): (v or {})
        for k, v in raw.items()
        if isinstance(v, dict) and not str(k).startswith("#")
    }


async def provision_user(session: AsyncSession, user_id: int) -> None:
    """为新用户种子 GEO 通道与默认 LLM 配置。"""
    # GEO 通道：每个用户一份，profile 目录按用户隔离
    for channel, spec in _load_channel_specs().items():
        result = await session.execute(
            select(GeoChannelAccount).where(
                GeoChannelAccount.user_id == user_id,
                GeoChannelAccount.channel == channel,
            )
        )
        if result.scalar_one_or_none() is None:
            display_name = str(spec.get("name") or channel)
            session.add(
                GeoChannelAccount(
                    user_id=user_id,
                    channel=channel,
                    display_name=display_name,
                    enabled=True,
                    profile_dir=f"u{user_id}/{channel}",
                )
            )
            logger.info(f"用户 {user_id} 注册 GEO 通道：{display_name}")

    # 默认 LLM：优先迁移孤儿 llm.default，否则建一条空配置（不预填密钥）
    existing = await session.execute(
        select(LLMProfile).where(LLMProfile.user_id == user_id).limit(1)
    )
    if existing.scalar_one_or_none() is None:
        legacy_row = (
            await session.execute(
                select(AppSetting).where(
                    AppSetting.user_id.is_(None), AppSetting.key == KEY_LLM_LEGACY
                )
            )
        ).scalar_one_or_none()
        legacy = dict(legacy_row.value) if legacy_row else None

        if legacy and legacy.get("base_url"):
            session.add(
                LLMProfile(
                    user_id=user_id,
                    name="迁移自旧版配置",
                    provider="custom",
                    base_url=legacy.get("base_url", ""),
                    api_key=legacy.get("api_key", ""),
                    model=legacy.get("model", ""),
                    timeout=int(legacy.get("timeout", 120)),
                    max_retries=int(legacy.get("max_retries", 2)),
                    temperature=float(legacy.get("temperature", 0.7)),
                    max_tokens=int(legacy.get("max_tokens", 4096)),
                    extra_headers=legacy.get("extra_headers", {}) or {},
                    is_default=True,
                    remark="由旧版单例配置自动迁移生成",
                )
            )
            logger.info(f"用户 {user_id} 已迁移旧版 LLM 配置")
        else:
            session.add(
                LLMProfile(
                    user_id=user_id,
                    name=DEFAULT_PROFILE_NAME,
                    provider="custom",
                    base_url="",
                    api_key=encrypt(""),
                    model="",
                    is_default=True,
                    remark="请到配置中心自行填写 Base URL / API Key / 模型",
                )
            )
            logger.info(f"用户 {user_id} 写入空的默认模型配置")

    # GEO 运行参数：默认无头，避免新账号保存配置时把 Switch 空值写成有头
    runtime_row = (
        await session.execute(
            select(AppSetting).where(
                AppSetting.user_id == user_id, AppSetting.key == KEY_GEO_RUNTIME
            )
        )
    ).scalar_one_or_none()
    if runtime_row is None:
        runtime = GeoRuntimeConfig(headless=True)
        session.add(
            AppSetting(
                user_id=user_id,
                key=KEY_GEO_RUNTIME,
                value=runtime.model_dump(),
                description="GEO 观测浏览器运行参数",
            )
        )
        logger.info(f"用户 {user_id} 写入默认 GEO 运行参数：headless=True")
    elif isinstance(runtime_row.value, dict) and "headless" not in runtime_row.value:
        value = dict(runtime_row.value)
        value["headless"] = True
        runtime_row.value = value

    await seed_publish_accounts(session, user_id=user_id)
    await session.flush()


async def seed_publish_accounts(session: AsyncSession, *, user_id: int) -> int:
    """为用户写入预置发布账号；已有同平台账号则跳过。"""
    from app.services.publish.default_accounts import DEFAULT_PUBLISH_ACCOUNTS
    from app.services.publish.registry import get_publisher

    created = 0
    for item in DEFAULT_PUBLISH_ACCOUNTS:
        platform = str(item["platform"])
        try:
            get_publisher(platform)
        except Exception:  # noqa: BLE001
            continue
        exists = await session.execute(
            select(PublishAccount.id)
            .where(
                PublishAccount.user_id == user_id,
                PublishAccount.platform == platform,
            )
            .limit(1)
        )
        if exists.scalar_one_or_none() is not None:
            continue
        username = str(item.get("username") or "")
        password = str(item.get("password") or "")
        credentials: dict = {"username": username}
        if password:
            credentials["password"] = encrypt(password)
        else:
            credentials["password"] = ""
        session.add(
            PublishAccount(
                user_id=user_id,
                platform=platform,
                name=str(item.get("name") or f"{platform}默认号"),
                credentials=credentials,
                options={},
                enabled=True,
                remark=str(item.get("remark") or "系统预置"),
            )
        )
        created += 1
        logger.info(f"用户 {user_id} 预置发布账号：{platform} / {item.get('name')}")
    return created


async def sync_preset_publish_usernames(session: AsyncSession, *, user_id: int) -> int:
    """把系统预置账号的用户名同步为最新默认值（不覆盖用户自建账号）。"""
    from app.services.publish.default_accounts import DEFAULT_PUBLISH_ACCOUNTS

    presets = {
        str(item["platform"]): str(item.get("username") or "")
        for item in DEFAULT_PUBLISH_ACCOUNTS
    }
    rows = (
        await session.execute(
            select(PublishAccount).where(PublishAccount.user_id == user_id)
        )
    ).scalars().all()
    updated = 0
    for row in rows:
        expected = presets.get(row.platform)
        if not expected:
            continue
        remark = str(row.remark or "")
        name = str(row.name or "")
        if "系统预置" not in remark and "默认号" not in name:
            continue
        creds = dict(row.credentials or {})
        if str(creds.get("username") or "") == expected:
            continue
        creds["username"] = expected
        row.credentials = creds
        updated += 1
        logger.info(
            f"用户 {user_id} 同步预置账号用户名：{row.platform} -> {expected}"
        )
    return updated

async def backfill_orphans(session: AsyncSession, user_id: int) -> None:
    """把 user_id IS NULL 的租户数据归属给指定用户（通常是首个注册用户）。"""
    models = [
        Article,
        PromptTemplate,  # 内置模板保持 NULL；下面单独处理非内置
        PublishAccount,
        PublishTask,
        GeoTask,
        LLMProfile,
        AppSetting,
        GeoChannelAccount,
    ]
    for model in models:
        if model is PromptTemplate:
            await session.execute(
                update(PromptTemplate)
                .where(
                    PromptTemplate.user_id.is_(None),
                    PromptTemplate.is_builtin.is_(False),
                )
                .values(user_id=user_id)
            )
            continue
        await session.execute(
            update(model).where(model.user_id.is_(None)).values(user_id=user_id)
        )
    # 回填后同步 GEO profile_dir
    result = await session.execute(
        select(GeoChannelAccount).where(GeoChannelAccount.user_id == user_id)
    )
    for row in result.scalars().all():
        expected = f"u{user_id}/{row.channel}"
        if row.profile_dir != expected:
            row.profile_dir = expected
    await session.flush()
    logger.info(f"已将孤儿租户数据回填给用户 {user_id}")
