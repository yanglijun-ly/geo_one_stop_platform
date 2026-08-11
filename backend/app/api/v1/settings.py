"""配置中心：模型配置、GEO 运行参数。"""

from __future__ import annotations

import time
from datetime import datetime, timezone

from fastapi import APIRouter

from app.api.deps import CurrentUser, SessionDep
from app.schemas.common import OkResponse
from app.schemas.setting import (
    GeoRuntimeConfig,
    LLMConfig,
    LLMProfileCreate,
    LLMProfileOut,
    LLMProfileUpdate,
    LLMTestRequest,
    LLMTestResult,
    SettingsBundle,
    WriterStylesConfig,
)
from app.services import setting_service
from app.services.llm.client import LLMClient

router = APIRouter(prefix="/settings", tags=["配置中心"])


@router.get("", response_model=SettingsBundle)
async def get_settings(session: SessionDep, user: CurrentUser) -> SettingsBundle:
    profiles = await setting_service.list_profiles(session, user_id=user.id)
    default = next((p for p in profiles if p.is_default), None)
    return SettingsBundle(
        llm_profiles=[setting_service.to_out(p) for p in profiles],
        default_profile_id=default.id if default else None,
        geo_runtime=await setting_service.get_geo_runtime(session, user_id=user.id),
    )


# ---------------- 模型配置 ----------------
@router.get("/llm-profiles", response_model=list[LLMProfileOut])
async def list_profiles(session: SessionDep, user: CurrentUser) -> list[LLMProfileOut]:
    return [
        setting_service.to_out(p)
        for p in await setting_service.list_profiles(session, user_id=user.id)
    ]


@router.post("/llm-profiles", response_model=LLMProfileOut, status_code=201)
async def create_profile(
    session: SessionDep, user: CurrentUser, payload: LLMProfileCreate
) -> LLMProfileOut:
    return setting_service.to_out(
        await setting_service.create_profile(session, payload, user_id=user.id)
    )


@router.patch("/llm-profiles/{profile_id}", response_model=LLMProfileOut)
async def update_profile(
    session: SessionDep,
    user: CurrentUser,
    profile_id: int,
    payload: LLMProfileUpdate,
) -> LLMProfileOut:
    profile = await setting_service.update_profile(
        session, profile_id, payload, user_id=user.id
    )
    return setting_service.to_out(profile)


@router.post("/llm-profiles/{profile_id}/default", response_model=LLMProfileOut)
async def set_default(
    session: SessionDep, user: CurrentUser, profile_id: int
) -> LLMProfileOut:
    return setting_service.to_out(
        await setting_service.set_default_profile(
            session, profile_id, user_id=user.id
        )
    )


@router.delete("/llm-profiles/{profile_id}", response_model=OkResponse)
async def delete_profile(
    session: SessionDep, user: CurrentUser, profile_id: int
) -> OkResponse:
    await setting_service.delete_profile(session, profile_id, user_id=user.id)
    return OkResponse(message="已删除")


@router.get("/llm-profiles/{profile_id}/reveal", response_model=LLMConfig)
async def reveal_profile(
    session: SessionDep, user: CurrentUser, profile_id: int
) -> LLMConfig:
    """返回明文 API Key，供配置页的「显示」按钮使用。"""
    config = await setting_service.resolve_llm_config(
        session, profile_id, user_id=user.id, reveal=True
    )
    return config


@router.post("/llm-profiles/test", response_model=LLMTestResult)
async def test_profile(
    session: SessionDep, user: CurrentUser, payload: LLMTestRequest
) -> LLMTestResult:
    """试连。传 profile_id 用已存配置，否则用请求里的临时参数。

    api_key 为空或是脱敏值时，回落到该配置已保存的密钥，
    这样用户不用为了测一下就重新粘一遍 Key。
    """
    if payload.profile_id is not None:
        saved = await setting_service.resolve_llm_config(
            session, payload.profile_id, user_id=user.id, reveal=True
        )
        base_url = payload.base_url or saved.base_url
        model = payload.model or saved.model
        api_key = saved.api_key
        if payload.api_key and not payload.api_key.startswith("*"):
            api_key = payload.api_key
    else:
        base_url, model, api_key = payload.base_url, payload.model, payload.api_key

    started = time.perf_counter()
    try:
        client = LLMClient(
            LLMConfig(
                base_url=base_url,
                api_key=api_key,
                model=model,
                timeout=payload.timeout,
                max_retries=0,
            )
        )
        try:
            # 给足配额：推理模型的思维链也算在 max_tokens 里，
            # 给小了会出现"连得上但正文为空"，看起来像连接失败
            result = await client.chat(
                "你是一个测试助手，只回复用户要求的内容。",
                "请只回复两个字：正常",
                max_tokens=1024,
            )
        finally:
            await client.close()
    except Exception as exc:  # noqa: BLE001 测试接口要把错误原样给用户看
        message = str(exc)
        if payload.profile_id is not None:
            profile = await setting_service.get_profile(
                session, payload.profile_id, user_id=user.id
            )
            profile.last_checked_at = datetime.now(timezone.utc)
            profile.last_check_result = "invalid"
            profile.last_check_message = message[:500]
            await session.commit()
        return LLMTestResult(
            ok=False,
            message=message,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

    # 推理模型会额外产出思维链，提示用户把最大生成长度留够
    note = (
        f"连接成功（推理模型，本次思考消耗 {result.reasoning_tokens} tokens，"
        "生文时请把「最大生成长度」留足）"
        if result.reasoning_tokens
        else "连接成功"
    )

    if payload.profile_id is not None:
        profile = await setting_service.get_profile(
            session, payload.profile_id, user_id=user.id
        )
        profile.last_checked_at = datetime.now(timezone.utc)
        profile.last_check_result = "valid"
        profile.last_check_message = f"{note}，耗时 {result.latency_ms}ms"
        await session.commit()

    return LLMTestResult(
        ok=True,
        message=note,
        latency_ms=result.latency_ms,
        reply=result.content[:200],
    )


# ---------------- GEO 运行参数 ----------------
@router.put("/geo-runtime", response_model=GeoRuntimeConfig)
async def save_geo_runtime(
    session: SessionDep, user: CurrentUser, payload: GeoRuntimeConfig
) -> GeoRuntimeConfig:
    config = await setting_service.save_geo_runtime(
        session, payload, user_id=user.id
    )
    await session.commit()
    return config


# ---------------- 生文风格 ----------------
@router.get("/writer-styles", response_model=WriterStylesConfig)
async def get_writer_styles(
    session: SessionDep, user: CurrentUser
) -> WriterStylesConfig:
    return await setting_service.get_writer_styles(session, user_id=user.id)


@router.put("/writer-styles", response_model=WriterStylesConfig)
async def save_writer_styles(
    session: SessionDep, user: CurrentUser, payload: WriterStylesConfig
) -> WriterStylesConfig:
    config = await setting_service.save_writer_styles(
        session, payload, user_id=user.id
    )
    await session.commit()
    return config
