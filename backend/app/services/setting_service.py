"""配置读写。

约定：api_key 在数据库里是密文，返回给前端时脱敏成 ********xxxx，
内部业务代码通过 resolve_llm_config() 拿明文去构造客户端。
所有读写按 user_id 隔离。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings as env_settings
from app.core.exceptions import ConfigError, NotFoundError
from app.core.security import decrypt, encrypt, is_mask, mask
from app.models.setting import AppSetting, LLMProfile
from app.schemas.setting import (
    GeoRuntimeConfig,
    LLMConfig,
    LLMProfileCreate,
    LLMProfileOut,
    LLMProfileUpdate,
    WriterStylesConfig,
)

KEY_LLM_LEGACY = "llm.default"
KEY_GEO_RUNTIME = "geo.runtime"
KEY_WRITER_STYLES = "writer.styles"

DEFAULT_PROFILE_NAME = "默认模型"


# ---------------- 通用键值 ----------------
async def get_raw(
    session: AsyncSession, key: str, *, user_id: int
) -> dict[str, Any] | None:
    result = await session.execute(
        select(AppSetting).where(AppSetting.user_id == user_id, AppSetting.key == key)
    )
    row = result.scalar_one_or_none()
    return dict(row.value) if row else None


async def set_raw(
    session: AsyncSession,
    key: str,
    value: dict[str, Any],
    description: str = "",
    *,
    user_id: int,
) -> None:
    result = await session.execute(
        select(AppSetting).where(AppSetting.user_id == user_id, AppSetting.key == key)
    )
    row = result.scalar_one_or_none()
    if row is None:
        session.add(
            AppSetting(
                user_id=user_id, key=key, value=value, description=description
            )
        )
    else:
        row.value = value
        if description:
            row.description = description
    await session.flush()


# ---------------- 模型配置 ----------------
def to_out(profile: LLMProfile) -> LLMProfileOut:
    data = LLMProfileOut.model_validate(profile)
    data.api_key = mask(profile.api_key)
    return data


async def list_profiles(session: AsyncSession, *, user_id: int) -> list[LLMProfile]:
    result = await session.execute(
        select(LLMProfile)
        .where(LLMProfile.user_id == user_id)
        .order_by(LLMProfile.is_default.desc(), LLMProfile.id)
    )
    return list(result.scalars().all())


async def get_profile(
    session: AsyncSession, profile_id: int, *, user_id: int
) -> LLMProfile:
    profile = await session.get(LLMProfile, profile_id)
    if profile is None or profile.user_id != user_id:
        raise NotFoundError(f"模型配置 {profile_id} 不存在")
    return profile


async def get_default_profile(
    session: AsyncSession, *, user_id: int
) -> LLMProfile | None:
    result = await session.execute(
        select(LLMProfile)
        .where(
            LLMProfile.user_id == user_id,
            LLMProfile.is_default.is_(True),
            LLMProfile.enabled.is_(True),
        )
        .order_by(LLMProfile.id)
        .limit(1)
    )
    profile = result.scalar_one_or_none()
    if profile is not None:
        return profile

    # 没标默认就退而取第一个可用的，避免因为误操作导致全站不能生成
    result = await session.execute(
        select(LLMProfile)
        .where(LLMProfile.user_id == user_id, LLMProfile.enabled.is_(True))
        .order_by(LLMProfile.id)
        .limit(1)
    )
    return result.scalar_one_or_none()


async def _clear_other_defaults(
    session: AsyncSession, keep_id: int | None, *, user_id: int
) -> None:
    stmt = (
        update(LLMProfile)
        .where(LLMProfile.user_id == user_id, LLMProfile.is_default.is_(True))
        .values(is_default=False)
    )
    if keep_id is not None:
        stmt = stmt.where(LLMProfile.id != keep_id)
    await session.execute(stmt)


async def create_profile(
    session: AsyncSession, payload: LLMProfileCreate, *, user_id: int
) -> LLMProfile:
    profile = LLMProfile(
        user_id=user_id,
        **payload.model_dump(exclude={"api_key", "is_default"}),
        api_key=encrypt(payload.api_key),
        is_default=payload.is_default,
    )
    session.add(profile)
    await session.flush()

    # 第一套配置自动成为默认，省去用户再点一次
    has_default = await get_default_profile(session, user_id=user_id)
    if payload.is_default or has_default is None or has_default.id == profile.id:
        await _clear_other_defaults(session, profile.id, user_id=user_id)
        profile.is_default = True

    await session.commit()
    await session.refresh(profile)
    return profile


async def update_profile(
    session: AsyncSession,
    profile_id: int,
    payload: LLMProfileUpdate,
    *,
    user_id: int,
) -> LLMProfile:
    profile = await get_profile(session, profile_id, user_id=user_id)
    data = payload.model_dump(exclude_unset=True)

    if "api_key" in data:
        incoming = data.pop("api_key")
        # 前端回传脱敏占位符或空值 = 该字段没改，保留原密文
        if incoming and not is_mask(incoming):
            profile.api_key = encrypt(incoming)

    for key, value in data.items():
        setattr(profile, key, value)

    if data.get("is_default"):
        await _clear_other_defaults(session, profile.id, user_id=user_id)

    await session.commit()
    await session.refresh(profile)
    return profile


async def set_default_profile(
    session: AsyncSession, profile_id: int, *, user_id: int
) -> LLMProfile:
    profile = await get_profile(session, profile_id, user_id=user_id)
    await _clear_other_defaults(session, profile.id, user_id=user_id)
    profile.is_default = True
    profile.enabled = True
    await session.commit()
    await session.refresh(profile)
    return profile


async def delete_profile(
    session: AsyncSession, profile_id: int, *, user_id: int
) -> None:
    profile = await get_profile(session, profile_id, user_id=user_id)
    remaining = [
        p for p in await list_profiles(session, user_id=user_id) if p.id != profile_id
    ]
    if not remaining:
        raise ConfigError("至少要保留一套模型配置")

    was_default = profile.is_default
    await session.delete(profile)
    await session.flush()
    if was_default:
        remaining[0].is_default = True
    await session.commit()


async def resolve_llm_config(
    session: AsyncSession,
    profile_id: int | None = None,
    *,
    user_id: int,
    reveal: bool = True,
) -> LLMConfig:
    """确定本次调用用哪套模型配置。

    指定了 profile_id 就用它；否则用默认配置；数据库一套都没有时回落到 .env。
    """
    profile: LLMProfile | None
    if profile_id is not None:
        profile = await get_profile(session, profile_id, user_id=user_id)
        if not profile.enabled:
            raise ConfigError(f"模型配置「{profile.name}」已停用")
    else:
        profile = await get_default_profile(session, user_id=user_id)

    if profile is None:
        return LLMConfig(
            base_url=env_settings.llm_base_url,
            api_key=env_settings.llm_api_key,
            model=env_settings.llm_model,
        )

    return LLMConfig(
        base_url=profile.base_url,
        api_key=decrypt(profile.api_key) if reveal else mask(profile.api_key),
        model=profile.model,
        timeout=profile.timeout,
        max_retries=profile.max_retries,
        temperature=profile.temperature,
        max_tokens=profile.max_tokens,
        extra_headers=dict(profile.extra_headers or {}),
    )


# ---------------- GEO 运行参数 ----------------
async def get_geo_runtime(
    session: AsyncSession, *, user_id: int
) -> GeoRuntimeConfig:
    raw = await get_raw(session, KEY_GEO_RUNTIME, user_id=user_id)
    if raw is None:
        return GeoRuntimeConfig(headless=True)
    # 兼容旧数据缺字段：缺 headless 时按无头
    data = dict(raw)
    if "headless" not in data:
        data["headless"] = True
    return GeoRuntimeConfig(**data)


async def save_geo_runtime(
    session: AsyncSession, payload: GeoRuntimeConfig, *, user_id: int
) -> GeoRuntimeConfig:
    await set_raw(
        session,
        KEY_GEO_RUNTIME,
        payload.model_dump(),
        "GEO 观测浏览器运行参数",
        user_id=user_id,
    )
    return payload


# ---------------- 生文风格常用列表 ----------------
def _normalize_styles(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for raw in items:
        text = (raw or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
        if len(result) >= 50:
            break
    return result


async def get_writer_styles(
    session: AsyncSession, *, user_id: int
) -> WriterStylesConfig:
    raw = await get_raw(session, KEY_WRITER_STYLES, user_id=user_id)
    if raw is None:
        return WriterStylesConfig()
    custom = raw.get("custom") if isinstance(raw, dict) else None
    if not isinstance(custom, list):
        return WriterStylesConfig()
    return WriterStylesConfig(custom=_normalize_styles([str(x) for x in custom]))


async def save_writer_styles(
    session: AsyncSession, payload: WriterStylesConfig, *, user_id: int
) -> WriterStylesConfig:
    cleaned = WriterStylesConfig(custom=_normalize_styles(payload.custom))
    await set_raw(
        session,
        KEY_WRITER_STYLES,
        cleaned.model_dump(),
        "AI 生文自定义风格",
        user_id=user_id,
    )
    return cleaned
