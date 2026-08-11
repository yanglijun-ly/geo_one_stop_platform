"""提示词模板管理。"""

from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select, update

from app.api.deps import CurrentUser, SessionDep
from app.core.exceptions import AppError, NotFoundError
from app.models.article import PromptTemplate
from app.models.enums import PromptScene
from app.schemas.article import (
    PromptTemplateCreate,
    PromptTemplateOut,
    PromptTemplateUpdate,
)
from app.schemas.common import OkResponse
from app.services.article_service import prompt_visible_filter
from app.services.llm.prompt_builder import extract_variables

router = APIRouter(prefix="/prompts", tags=["提示词"])


async def _get_visible(
    session: SessionDep, prompt_id: int, user_id: int
) -> PromptTemplate:
    template = await session.get(PromptTemplate, prompt_id)
    if template is None:
        raise NotFoundError(f"提示词模板 {prompt_id} 不存在")
    if template.user_id == user_id:
        return template
    if template.is_builtin and template.user_id is None:
        return template
    raise NotFoundError(f"提示词模板 {prompt_id} 不存在")


async def _get_owned(
    session: SessionDep, prompt_id: int, user_id: int
) -> PromptTemplate:
    """仅用户自己的模板可改/删（内置只读）。"""
    template = await session.get(PromptTemplate, prompt_id)
    if template is None or template.user_id != user_id:
        raise NotFoundError(f"提示词模板 {prompt_id} 不存在")
    return template


async def _clear_other_defaults(
    session: SessionDep, scene: str, keep_id: int | None, *, user_id: int
) -> None:
    """同一场景下，用户自己的默认模板只保留一个。"""
    stmt = (
        update(PromptTemplate)
        .where(
            PromptTemplate.user_id == user_id,
            PromptTemplate.scene == scene,
            PromptTemplate.is_default.is_(True),
        )
        .values(is_default=False)
    )
    if keep_id is not None:
        stmt = stmt.where(PromptTemplate.id != keep_id)
    await session.execute(stmt)


@router.get("", response_model=list[PromptTemplateOut])
async def list_prompts(
    session: SessionDep, user: CurrentUser, scene: PromptScene | None = None
) -> list[PromptTemplate]:
    stmt = (
        select(PromptTemplate)
        .where(prompt_visible_filter(user.id))
        .order_by(
            PromptTemplate.scene, PromptTemplate.is_default.desc(), PromptTemplate.id
        )
    )
    if scene:
        stmt = stmt.where(PromptTemplate.scene == scene)
    result = await session.execute(stmt)
    return list(result.scalars().all())


@router.get("/{prompt_id}", response_model=PromptTemplateOut)
async def get_prompt(
    session: SessionDep, user: CurrentUser, prompt_id: int
) -> PromptTemplate:
    return await _get_visible(session, prompt_id, user.id)


@router.post("", response_model=PromptTemplateOut, status_code=201)
async def create_prompt(
    session: SessionDep, user: CurrentUser, payload: PromptTemplateCreate
) -> PromptTemplate:
    variables = payload.variables or extract_variables(
        payload.system_prompt + "\n" + payload.user_prompt
    )
    template = PromptTemplate(
        user_id=user.id,
        **payload.model_dump(exclude={"variables"}),
        variables=variables,
        is_builtin=False,
    )
    session.add(template)
    await session.flush()
    if template.is_default:
        await _clear_other_defaults(
            session, template.scene, template.id, user_id=user.id
        )
    await session.commit()
    await session.refresh(template)
    return template


@router.patch("/{prompt_id}", response_model=PromptTemplateOut)
async def update_prompt(
    session: SessionDep,
    user: CurrentUser,
    prompt_id: int,
    payload: PromptTemplateUpdate,
) -> PromptTemplate:
    template = await _get_owned(session, prompt_id, user.id)
    if template.is_builtin:
        raise AppError("内置模板不可直接修改，可复制后修改副本")

    data = payload.model_dump(exclude_unset=True)
    for key, value in data.items():
        setattr(template, key, value)

    if "system_prompt" in data or "user_prompt" in data:
        template.variables = extract_variables(
            f"{template.system_prompt}\n{template.user_prompt}"
        )
    if data.get("is_default"):
        await _clear_other_defaults(
            session, template.scene, template.id, user_id=user.id
        )

    await session.commit()
    await session.refresh(template)
    return template


@router.post("/{prompt_id}/duplicate", response_model=PromptTemplateOut, status_code=201)
async def duplicate_prompt(
    session: SessionDep, user: CurrentUser, prompt_id: int
) -> PromptTemplate:
    """复制一份可自由编辑的副本，内置模板靠这个来「改」。"""
    source = await _get_visible(session, prompt_id, user.id)

    copy = PromptTemplate(
        user_id=user.id,
        name=f"{source.name} - 副本",
        scene=source.scene,
        system_prompt=source.system_prompt,
        user_prompt=source.user_prompt,
        description=source.description,
        variables=list(source.variables or []),
        is_builtin=False,
        is_default=False,
    )
    session.add(copy)
    await session.commit()
    await session.refresh(copy)
    return copy


@router.delete("/{prompt_id}", response_model=OkResponse)
async def delete_prompt(
    session: SessionDep, user: CurrentUser, prompt_id: int
) -> OkResponse:
    template = await session.get(PromptTemplate, prompt_id)
    if template is None:
        raise NotFoundError(f"提示词模板 {prompt_id} 不存在")
    if template.is_builtin and template.user_id is None:
        raise AppError("内置模板不可删除，可复制后修改副本")
    if template.user_id != user.id:
        raise NotFoundError(f"提示词模板 {prompt_id} 不存在")
    await session.delete(template)
    await session.commit()
    return OkResponse(message="已删除")
