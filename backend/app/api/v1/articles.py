"""文章：AI 生成、编辑、版本、Word 导入导出。"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, File, Query, UploadFile
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import func, or_, select

from app.api.deps import CurrentUser, SessionDep
from app.core.exceptions import AppError, NotFoundError
from app.models.article import Article, ArticleVersion
from app.models.enums import ArticleStatus, PromptScene
from app.schemas.article import (
    ArticleBrief,
    ArticleCreate,
    ArticleGenerateRequest,
    ArticleOut,
    ArticlePolishRequest,
    ArticleUpdate,
    ArticleVersionOut,
)
from app.schemas.common import OkResponse, PageResult
from app.services import article_service
from app.services.llm import build_client
from app.services.llm.prompt_builder import render_prompt
from app.services.task_runner import KIND_WRITER, runner

router = APIRouter(prefix="/articles", tags=["文章"])


@router.post("/generate")
async def generate(
    session: SessionDep, user: CurrentUser, payload: ArticleGenerateRequest
) -> dict:
    """一次性生成（非流式）。save=true 时直接入库并返回文章。"""
    article, extra = await article_service.generate_article(
        session, payload, user_id=user.id
    )
    return {
        "article": ArticleOut.model_validate(article) if article else None,
        "content": extra["content"],
        "gen_meta": extra["gen_meta"],
    }


@router.post("/generate/stream")
async def generate_stream(
    session: SessionDep, user: CurrentUser, payload: ArticleGenerateRequest
) -> StreamingResponse:
    """SSE 流式生成，前端可以边生成边显示。

    流式模式不落库，用户满意后再调 POST /articles 保存。
    """
    system_prompt, user_prompt, _ = await article_service.resolve_prompt(
        session,
        scene=PromptScene.ARTICLE,
        template_id=payload.prompt_template_id,
        system_prompt=payload.system_prompt,
        user_prompt=payload.user_prompt,
        user_id=user.id,
    )
    variables: dict[str, Any] = {
        "topic": payload.topic,
        "keywords": payload.keywords,
        "audience": "对该领域有基础了解的潜在客户",
        "word_count": 1500,
        "style": "专业、客观、信息密度高",
        "extra_requirements": "无",
        **payload.variables,
    }
    bundle = render_prompt(system_prompt, user_prompt, variables)
    client = await build_client(session, payload.llm_profile_id, user_id=user.id)

    async def event_stream() -> AsyncIterator[str]:
        def event(payload_obj: dict[str, Any]) -> str:
            return f"data: {json.dumps(payload_obj, ensure_ascii=False)}\n\n"

        has_content = False
        try:
            async with runner.slot(KIND_WRITER):
                async for chunk in client.stream(
                    bundle.system_prompt,
                    bundle.user_prompt,
                    model=payload.model,
                    temperature=payload.temperature,
                    max_tokens=payload.max_tokens,
                ):
                    if chunk.kind == "reasoning":
                        # 推理模型的思维链，前端单独展示，不写进文章正文
                        yield event({"reasoning": chunk.text})
                    else:
                        has_content = True
                        yield event({"delta": chunk.text})

            if not has_content:
                yield event(
                    {
                        "error": "模型只输出了思维链没有正文，"
                        "通常是「最大生成长度」给小了，调大后重试。"
                    }
                )
            else:
                yield event({"done": True})
        except Exception as exc:  # noqa: BLE001 流已开始，只能把错误发进流里
            yield event({"error": str(exc)})
        finally:
            await client.close()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/{article_id}/polish")
async def polish(
    session: SessionDep,
    user: CurrentUser,
    article_id: int,
    payload: ArticlePolishRequest,
) -> dict:
    """AI 改写。结果只返回不落库，由前端确认后再保存。"""
    return await article_service.polish_article(
        session, article_id, payload, user_id=user.id
    )


@router.get("", response_model=PageResult[ArticleBrief])
async def list_articles(
    session: SessionDep,
    user: CurrentUser,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    keyword: str = "",
    status: ArticleStatus | None = None,
) -> PageResult[ArticleBrief]:
    stmt = select(Article).where(Article.user_id == user.id)
    count_stmt = (
        select(func.count()).select_from(Article).where(Article.user_id == user.id)
    )

    if keyword:
        pattern = f"%{keyword}%"
        condition = or_(Article.title.like(pattern), Article.content.like(pattern))
        stmt = stmt.where(condition)
        count_stmt = count_stmt.where(condition)
    if status:
        stmt = stmt.where(Article.status == status)
        count_stmt = count_stmt.where(Article.status == status)

    total = int((await session.execute(count_stmt)).scalar_one())
    result = await session.execute(
        stmt.order_by(Article.updated_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return PageResult[ArticleBrief](
        items=[ArticleBrief.model_validate(a) for a in result.scalars().all()],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/{article_id}", response_model=ArticleOut)
async def get_article(
    session: SessionDep, user: CurrentUser, article_id: int
) -> Article:
    return await article_service.get_owned_article(
        session, article_id, user_id=user.id
    )


@router.post("", response_model=ArticleOut, status_code=201)
async def create_article(
    session: SessionDep, user: CurrentUser, payload: ArticleCreate
) -> Article:
    content = payload.content
    article = Article(
        user_id=user.id,
        **payload.model_dump(exclude={"title", "summary"}),
        title=payload.title or article_service.extract_title(content),
        summary=payload.summary or article_service.make_summary(content),
        word_count=article_service.count_words(content),
    )
    session.add(article)
    await session.flush()
    await article_service.add_version(
        session, article, change_source="manual", note="手动创建"
    )
    await session.commit()
    await session.refresh(article)
    return article


@router.post("/render-docx")
async def render_docx(
    user: CurrentUser,
    payload: dict[str, Any],
) -> Response:
    """把正文（HTML/Markdown）即时渲染为 Word，供生文页未入库前下载。"""
    content = str(payload.get("content") or "")
    title = str(payload.get("title") or "")
    if not content.strip():
        raise AppError("正文为空，无法导出 Word")
    data = article_service.content_to_docx_bytes(content, title=title)
    safe_name = re.sub(r'[\\/:*?"<>|]+', "_", title or "article")
    encoded = quote(f"{safe_name}.docx")
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded}",
        },
    )


@router.post("/import-docx", response_model=ArticleOut, status_code=201)
async def import_docx(
    session: SessionDep,
    user: CurrentUser,
    file: UploadFile = File(...),
) -> Article:
    """上传 Word (.docx)，转成 Markdown 后入库。"""
    filename = (file.filename or "").strip()
    lower = filename.lower()
    if not lower.endswith(".docx"):
        raise AppError("仅支持 .docx Word 文件")
    data = await file.read()
    if not data:
        raise AppError("文件为空")
    try:
        content = article_service.docx_bytes_to_html(data)
    except Exception as exc:  # noqa: BLE001
        raise AppError(f"解析 Word 失败：{exc}") from exc
    if not content.strip():
        raise AppError("Word 内容为空，或未能识别出正文")

    fallback_title = re.sub(r"\.docx$", "", filename, flags=re.IGNORECASE).strip() or "未命名文章"
    article = Article(
        user_id=user.id,
        title=article_service.extract_title(content, fallback=fallback_title),
        content=content,
        summary=article_service.make_summary(content),
        tags=["上传", "Word"],
        status=ArticleStatus.DRAFT,
        word_count=article_service.count_words(content),
    )
    session.add(article)
    await session.flush()
    await article_service.add_version(
        session, article, change_source="manual", note=f"导入 Word：{filename}"
    )
    await session.commit()
    await session.refresh(article)
    return article


@router.get("/{article_id}/export-docx")
async def export_docx(
    session: SessionDep, user: CurrentUser, article_id: int
) -> Response:
    """把文章导出为 Word (.docx)。"""
    article = await article_service.get_owned_article(
        session, article_id, user_id=user.id
    )
    payload = article_service.content_to_docx_bytes(
        article.content, title=article.title
    )
    safe_name = re.sub(r'[\\/:*?"<>|]+', "_", article.title or f"article_{article_id}")
    encoded = quote(f"{safe_name}.docx")
    return Response(
        content=payload,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded}",
        },
    )


@router.patch("/{article_id}", response_model=ArticleOut)
async def update_article(
    session: SessionDep,
    user: CurrentUser,
    article_id: int,
    payload: ArticleUpdate,
) -> Article:
    article = await article_service.get_owned_article(
        session, article_id, user_id=user.id
    )

    data = payload.model_dump(exclude_unset=True, exclude={"save_version", "version_note"})
    for key, value in data.items():
        setattr(article, key, value)
    if "content" in data:
        article.word_count = article_service.count_words(article.content)
        if not payload.summary:
            article.summary = article_service.make_summary(article.content)

    if payload.save_version:
        await article_service.add_version(
            session, article, change_source="manual", note=payload.version_note
        )
    await session.commit()
    await session.refresh(article)
    return article


@router.delete("/{article_id}", response_model=OkResponse)
async def delete_article(
    session: SessionDep, user: CurrentUser, article_id: int
) -> OkResponse:
    article = await article_service.get_owned_article(
        session, article_id, user_id=user.id
    )

    result = await session.execute(
        select(ArticleVersion).where(ArticleVersion.article_id == article_id)
    )
    for version in result.scalars().all():
        await session.delete(version)
    await session.delete(article)
    await session.commit()
    return OkResponse(message="已删除")


@router.get("/{article_id}/versions", response_model=list[ArticleVersionOut])
async def list_versions(
    session: SessionDep, user: CurrentUser, article_id: int
) -> list[ArticleVersion]:
    await article_service.get_owned_article(session, article_id, user_id=user.id)
    result = await session.execute(
        select(ArticleVersion)
        .where(ArticleVersion.article_id == article_id)
        .order_by(ArticleVersion.version.desc())
    )
    return list(result.scalars().all())


@router.post("/{article_id}/versions/{version_id}/restore", response_model=ArticleOut)
async def restore_version(
    session: SessionDep, user: CurrentUser, article_id: int, version_id: int
) -> Article:
    article = await article_service.get_owned_article(
        session, article_id, user_id=user.id
    )
    version = await session.get(ArticleVersion, version_id)
    if version is None or version.article_id != article_id:
        raise NotFoundError("文章或版本不存在")

    # 先把当前内容存一版，避免回滚把现状冲掉
    await article_service.add_version(
        session, article, change_source="manual", note="回滚前自动存档"
    )
    article.title = version.title
    article.content = version.content
    article.word_count = article_service.count_words(version.content)
    article.summary = article_service.make_summary(version.content)
    await session.commit()
    await session.refresh(article)
    return article
