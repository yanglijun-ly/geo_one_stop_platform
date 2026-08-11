"""文章业务逻辑：AI 生成、二次改写、版本管理。"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.models.article import Article, ArticleVersion, PromptTemplate
from app.models.enums import PromptScene
from app.schemas.article import ArticleGenerateRequest, ArticlePolishRequest
from app.services.llm import build_client
from app.services.llm.builtin_prompts import POLISH_TEMPLATE_NAME
from app.services.llm.prompt_builder import render_prompt
from app.services.task_runner import KIND_WRITER, runner

# AI 有时会把整篇包在 ```markdown / ```html ``` 里，需要剥掉
FENCE_RE = re.compile(
    r"^\s*```(?:markdown|md|html|htm)?\s*\n(.*?)(?:\n```)\s*$", re.DOTALL
)
TITLE_RE = re.compile(r"^#\s+(.+?)\s*$", re.MULTILINE)
HTML_TITLE_RE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.IGNORECASE | re.DOTALL)
TAG_RE = re.compile(r"<[^>]+>")


def strip_code_fence(text: str) -> str:
    match = FENCE_RE.match(text or "")
    return match.group(1).strip() if match else (text or "").strip()


def looks_like_html(text: str) -> bool:
    sample = (text or "").lstrip()[:300].lower()
    if not sample.startswith("<"):
        return False
    return any(
        token in sample
        for token in ("<h1", "<h2", "<h3", "<p", "<div", "<article", "<ul", "<ol", "<table")
    )


def html_to_plain(text: str) -> str:
    plain = TAG_RE.sub(" ", text or "")
    plain = re.sub(r"\s+", " ", plain).strip()
    return plain


def extract_title(content: str, fallback: str = "未命名文章") -> str:
    if looks_like_html(content):
        match = HTML_TITLE_RE.search(content or "")
        if match:
            title = html_to_plain(match.group(1)).strip()
            if title:
                return title[:120]
    match = TITLE_RE.search(content or "")
    return match.group(1).strip() if match else fallback


def count_words(content: str) -> int:
    """中文按字算，英文按词算；HTML/Markdown 标记先去掉。"""
    text = html_to_plain(content) if looks_like_html(content) else (content or "")
    text = re.sub(r"[#*`>\-\[\]()!|]", "", text)
    chinese = len(re.findall(r"[\u4e00-\u9fff]", text))
    english = len(re.findall(r"\b[a-zA-Z]+\b", text))
    return chinese + english


def make_summary(content: str, limit: int = 120) -> str:
    if looks_like_html(content):
        plain = html_to_plain(re.sub(r"<h1[^>]*>.*?</h1>", " ", content or "", flags=re.I | re.S))
        return plain[:limit]
    for line in (content or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("```"):
            continue
        plain = re.sub(r"[*`>\[\]()]", "", stripped)
        return plain[:limit]
    return ""


def docx_bytes_to_html(data: bytes) -> str:
    """Word (.docx) → HTML，作为生文/编辑的统一正文格式。"""
    import io

    import mammoth

    result = mammoth.convert_to_html(io.BytesIO(data))
    return strip_code_fence(result.value or "")


def docx_bytes_to_markdown(data: bytes) -> str:
    """兼容旧调用：Word → Markdown。"""
    import io

    import mammoth

    result = mammoth.convert_to_markdown(io.BytesIO(data))
    return strip_code_fence(result.value or "")


def html_to_docx_bytes(html: str, *, title: str = "") -> bytes:
    """把 HTML 片段写成 .docx。"""
    import io
    from html.parser import HTMLParser
    from pathlib import Path

    from docx import Document
    from docx.shared import Inches, Pt

    from app.core.config import BACKEND_DIR

    upload_dir = BACKEND_DIR / "data" / "uploads"

    # 正文首行缩进约两字符（11pt × 2）
    first_line_indent = Pt(22)

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Microsoft YaHei"
    style.font.size = Pt(11)
    style.paragraph_format.space_before = Pt(0)
    style.paragraph_format.space_after = Pt(0)
    style.paragraph_format.first_line_indent = first_line_indent

    def _resolve_local_image(src: str) -> Path | None:
        src = (src or "").strip()
        if not src:
            return None
        if src.startswith("/uploads/"):
            path = upload_dir / Path(src).name
            return path if path.is_file() else None
        path = Path(src)
        return path if path.is_file() else None

    class _DocxBuilder(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=True)
            self._tag_stack: list[str] = []
            self._buf: list[str] = []
            self._list_style: str | None = None

        def _compact(self, paragraph, *, body: bool = False) -> None:
            paragraph.paragraph_format.space_before = Pt(0)
            paragraph.paragraph_format.space_after = Pt(0)
            if body:
                paragraph.paragraph_format.first_line_indent = first_line_indent
            else:
                paragraph.paragraph_format.first_line_indent = Pt(0)

        def _flush_para(self, *, heading: int | None = None, list_style: str | None = None) -> None:
            text = "".join(self._buf).strip()
            self._buf.clear()
            if not text and heading is None:
                return
            if heading is not None:
                para = doc.add_heading(text or title or "未命名", level=min(heading, 4))
                self._compact(para, body=False)
            elif list_style:
                para = doc.add_paragraph(text, style=list_style)
                self._compact(para, body=False)
            else:
                para = doc.add_paragraph(text)
                self._compact(para, body=True)

        def _add_image(self, src: str) -> None:
            self._flush_para()
            path = _resolve_local_image(src)
            if path is None:
                return
            para = doc.add_paragraph()
            run = para.add_run()
            try:
                run.add_picture(str(path), width=Inches(5.5))
            except Exception:
                return
            self._compact(para, body=False)

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            tag = tag.lower()
            self._tag_stack.append(tag)
            if tag == "img":
                attr_map = {k.lower(): (v or "") for k, v in attrs}
                self._add_image(attr_map.get("src", ""))
                return
            if tag in {"h1", "h2", "h3", "h4"}:
                self._flush_para()
            elif tag in {"p", "div", "li", "br"}:
                if tag == "br":
                    self._buf.append("\n")
                elif tag == "li":
                    parent = next(
                        (t for t in reversed(self._tag_stack[:-1]) if t in {"ul", "ol"}),
                        "ul",
                    )
                    self._list_style = "List Number" if parent == "ol" else "List Bullet"
                else:
                    self._flush_para()

        def handle_endtag(self, tag: str) -> None:
            tag = tag.lower()
            if self._tag_stack and self._tag_stack[-1] == tag:
                self._tag_stack.pop()
            if tag in {"h1", "h2", "h3", "h4"}:
                level = int(tag[1])
                self._flush_para(heading=level)
            elif tag == "li":
                self._flush_para(list_style=self._list_style or "List Bullet")
                self._list_style = None
            elif tag in {"p", "div"}:
                self._flush_para()

        def handle_data(self, data: str) -> None:
            if data:
                self._buf.append(data)

    builder = _DocxBuilder()
    builder.feed(html or "")
    builder.close()
    builder._flush_para()

    if title and not any(p.text.strip() for p in doc.paragraphs):
        doc.add_heading(title, level=1)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def content_to_docx_bytes(content: str, *, title: str = "") -> bytes:
    """按正文格式自动选择 HTML 或 Markdown → docx。"""
    cleaned = strip_code_fence(content or "")
    if looks_like_html(cleaned):
        return html_to_docx_bytes(cleaned, title=title)
    return markdown_to_docx_bytes(cleaned, title=title)


def markdown_to_docx_bytes(markdown: str, *, title: str = "") -> bytes:
    """把 Markdown 粗转成 .docx（标题/段落/列表够用）。"""
    import io
    import re as _re

    from docx import Document
    from docx.shared import Pt

    first_line_indent = Pt(22)
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Microsoft YaHei"
    style.font.size = Pt(11)
    style.paragraph_format.first_line_indent = first_line_indent

    lines = (markdown or "").replace("\r\n", "\n").split("\n")
    i = 0
    wrote = False
    while i < len(lines):
        line = lines[i].rstrip()
        if not line.strip():
            i += 1
            continue

        heading = _re.match(r"^(#{1,6})\s+(.+)$", line.strip())
        if heading:
            level = min(len(heading.group(1)), 4)
            para = doc.add_heading(heading.group(2).strip(), level=level)
            para.paragraph_format.first_line_indent = Pt(0)
            wrote = True
            i += 1
            continue

        bullet = _re.match(r"^[-*+]\s+(.+)$", line.strip())
        if bullet:
            para = doc.add_paragraph(bullet.group(1).strip(), style="List Bullet")
            para.paragraph_format.first_line_indent = Pt(0)
            wrote = True
            i += 1
            continue

        numbered = _re.match(r"^\d+[.)]\s+(.+)$", line.strip())
        if numbered:
            para = doc.add_paragraph(numbered.group(1).strip(), style="List Number")
            para.paragraph_format.first_line_indent = Pt(0)
            wrote = True
            i += 1
            continue

        para_lines = [line.strip()]
        i += 1
        while i < len(lines):
            nxt = lines[i].rstrip()
            if not nxt.strip():
                break
            if _re.match(r"^(#{1,6}|[-*+]|\d+[.)])\s+", nxt.strip()):
                break
            para_lines.append(nxt.strip())
            i += 1
        text = " ".join(para_lines)
        text = _re.sub(r"\*\*(.+?)\*\*", r"\1", text)
        text = _re.sub(r"`([^`]+)`", r"\1", text)
        para = doc.add_paragraph(text)
        para.paragraph_format.first_line_indent = first_line_indent
        wrote = True

    if title and not wrote:
        doc.add_heading(title, level=1)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def prompt_visible_filter(user_id: int):
    """用户可见模板：自己的 + 共享内置（user_id IS NULL）。"""
    return or_(
        PromptTemplate.user_id == user_id,
        (PromptTemplate.is_builtin.is_(True) & PromptTemplate.user_id.is_(None)),
    )


async def resolve_prompt(
    session: AsyncSession,
    *,
    scene: PromptScene,
    template_id: int | None,
    system_prompt: str | None,
    user_prompt: str | None,
    user_id: int,
) -> tuple[str, str, int | None]:
    """确定本次使用的提示词。

    优先用前端直接传的自定义提示词；其次用指定模板；最后用场景默认模板。
    """
    if system_prompt is not None or user_prompt is not None:
        return system_prompt or "", user_prompt or "", template_id

    template: PromptTemplate | None = None
    if template_id is not None:
        template = await session.get(PromptTemplate, template_id)
        if template is None or not (
            template.user_id == user_id
            or (template.is_builtin and template.user_id is None)
        ):
            raise NotFoundError(f"提示词模板 {template_id} 不存在")
    else:
        result = await session.execute(
            select(PromptTemplate)
            .where(
                prompt_visible_filter(user_id),
                PromptTemplate.scene == scene,
                PromptTemplate.is_default.is_(True),
            )
            .order_by(PromptTemplate.id)
            .limit(1)
        )
        template = result.scalar_one_or_none()

    if template is None:
        raise NotFoundError(f"未找到场景 {scene} 的默认提示词模板，请先在配置中心创建")
    return template.system_prompt, template.user_prompt, template.id


async def generate_article(
    session: AsyncSession, payload: ArticleGenerateRequest, *, user_id: int
) -> tuple[Article | None, dict[str, Any]]:
    """调用 LLM 生成文章。save=False 时只返回内容不入库，用于前端预览。"""
    system_prompt, user_prompt, template_id = await resolve_prompt(
        session,
        scene=PromptScene.ARTICLE,
        template_id=payload.prompt_template_id,
        system_prompt=payload.system_prompt,
        user_prompt=payload.user_prompt,
        user_id=user_id,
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

    client = await build_client(session, payload.llm_profile_id, user_id=user_id)
    try:
        async with runner.slot(KIND_WRITER):
            result = await client.chat(
                bundle.system_prompt,
                bundle.user_prompt,
                model=payload.model,
                temperature=payload.temperature,
                max_tokens=payload.max_tokens,
            )
    finally:
        await client.close()

    content = strip_code_fence(result.content)
    gen_meta = {
        "model": result.model,
        "llm_profile_id": payload.llm_profile_id,
        "temperature": payload.temperature,
        "max_tokens": payload.max_tokens,
        "prompt_tokens": result.prompt_tokens,
        "completion_tokens": result.completion_tokens,
        "reasoning_tokens": result.reasoning_tokens,
        "finish_reason": result.finish_reason,
        "truncated": result.truncated,
        "latency_ms": result.latency_ms,
        "topic": payload.topic,
        "keywords": payload.keywords,
        "variables": variables,
        "missing_variables": bundle.missing_variables,
        "system_prompt": bundle.system_prompt,
        "user_prompt": bundle.user_prompt,
    }

    if not payload.save:
        return None, {"content": content, "gen_meta": gen_meta}

    article = Article(
        user_id=user_id,
        title=extract_title(content, payload.topic or "未命名文章"),
        content=content,
        summary=make_summary(content),
        tags=payload.keywords,
        prompt_template_id=template_id,
        gen_meta=gen_meta,
        word_count=count_words(content),
    )
    session.add(article)
    await session.flush()
    await add_version(session, article, change_source="ai_generate", note="AI 首次生成")
    await session.commit()
    await session.refresh(article)
    return article, {"content": content, "gen_meta": gen_meta}


async def polish_article(
    session: AsyncSession,
    article_id: int,
    payload: ArticlePolishRequest,
    *,
    user_id: int,
) -> dict[str, Any]:
    """AI 改写。只返回结果不落库，由前端确认后再保存。"""
    article = await session.get(Article, article_id)
    if article is None or article.user_id != user_id:
        raise NotFoundError(f"文章 {article_id} 不存在")

    result_tpl = await session.execute(
        select(PromptTemplate).where(
            PromptTemplate.name == POLISH_TEMPLATE_NAME,
            PromptTemplate.is_builtin.is_(True),
        )
    )
    template = result_tpl.scalar_one_or_none()
    system_prompt = template.system_prompt if template else ""
    user_prompt = (
        template.user_prompt
        if template
        else "修改要求：{instruction}\n\n原文如下：\n---\n{content}\n---"
    )

    source_text = payload.selection or article.content
    bundle = render_prompt(
        system_prompt,
        user_prompt,
        {"instruction": payload.instruction, "content": source_text},
    )

    client = await build_client(session, payload.llm_profile_id, user_id=user_id)
    try:
        async with runner.slot(KIND_WRITER):
            result = await client.chat(
                bundle.system_prompt,
                bundle.user_prompt,
                model=payload.model,
                temperature=payload.temperature,
            )
    finally:
        await client.close()

    return {
        "original": source_text,
        "revised": strip_code_fence(result.content),
        "is_selection": payload.selection is not None,
        "model": result.model,
        "latency_ms": result.latency_ms,
    }


async def add_version(
    session: AsyncSession,
    article: Article,
    *,
    change_source: str = "manual",
    note: str = "",
) -> ArticleVersion:
    result = await session.execute(
        select(func.coalesce(func.max(ArticleVersion.version), 0)).where(
            ArticleVersion.article_id == article.id
        )
    )
    next_version = int(result.scalar_one()) + 1
    version = ArticleVersion(
        article_id=article.id,
        version=next_version,
        title=article.title,
        content=article.content,
        change_source=change_source,
        note=note,
    )
    session.add(version)
    await session.flush()
    return version


async def get_owned_article(
    session: AsyncSession, article_id: int, *, user_id: int
) -> Article:
    article = await session.get(Article, article_id)
    if article is None or article.user_id != user_id:
        raise NotFoundError(f"文章 {article_id} 不存在")
    return article
