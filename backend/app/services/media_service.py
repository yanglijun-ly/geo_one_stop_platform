"""图库 CRUD 与正文随机配图。"""

from __future__ import annotations

import random
import re
from html.parser import HTMLParser
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import BACKEND_DIR
from app.core.exceptions import AppError, NotFoundError
from app.models.enums import MediaKind
from app.models.media import MediaAsset
from app.schemas.media import MediaAssetCreate, MediaAssetUpdate

UPLOAD_DIR = BACKEND_DIR / "data" / "uploads"

# 可作为「段落后」插入点的块级标签
_PARAGRAPH_TAGS = {"p"}
_BLOCK_TAGS = {
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "p",
    "div",
    "ul",
    "ol",
    "table",
    "blockquote",
    "pre",
    "section",
    "article",
    "figure",
    "hr",
}


class _TopLevelSplitter(HTMLParser):
    """把 HTML 拆成顶层块级元素（保留原标签文本）。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.blocks: list[str] = []
        self._depth = 0
        self._buf: list[str] = []
        self._leading: list[str] = []

    def _flush_leading(self) -> None:
        text = "".join(self._leading).strip()
        self._leading.clear()
        if text:
            # 顶层裸文本包成段落，便于后续按块处理
            self.blocks.append(f"<p>{text}</p>")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_str = "".join(
            f' {k}' if v is None else f' {k}="{v}"' for k, v in attrs
        )
        if self._depth == 0:
            self._flush_leading()
            if tag_l in _BLOCK_TAGS or tag_l == "img":
                self._buf = [f"<{tag}{attr_str}>"]
                self._depth = 1
                if tag_l in {"hr", "img", "br"}:
                    # 自闭合块
                    self.blocks.append("".join(self._buf))
                    self._buf.clear()
                    self._depth = 0
                return
            self._leading.append(f"<{tag}{attr_str}>")
            return
        self._buf.append(f"<{tag}{attr_str}>")
        self._depth += 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_str = "".join(
            f' {k}' if v is None else f' {k}="{v}"' for k, v in attrs
        )
        snippet = f"<{tag}{attr_str} />"
        if self._depth == 0:
            self._flush_leading()
            if tag_l in _BLOCK_TAGS or tag_l == "img":
                self.blocks.append(snippet)
            else:
                self._leading.append(snippet)
            return
        self._buf.append(snippet)

    def handle_endtag(self, tag: str) -> None:
        if self._depth == 0:
            self._leading.append(f"</{tag}>")
            return
        self._buf.append(f"</{tag}>")
        self._depth -= 1
        if self._depth == 0:
            self.blocks.append("".join(self._buf))
            self._buf.clear()

    def handle_data(self, data: str) -> None:
        if self._depth == 0:
            self._leading.append(data)
        else:
            self._buf.append(data)

    def handle_entityref(self, name: str) -> None:
        text = f"&{name};"
        if self._depth == 0:
            self._leading.append(text)
        else:
            self._buf.append(text)

    def handle_charref(self, name: str) -> None:
        text = f"&#{name};"
        if self._depth == 0:
            self._leading.append(text)
        else:
            self._buf.append(text)

    def close(self) -> None:
        super().close()
        if self._buf:
            self.blocks.append("".join(self._buf))
            self._buf.clear()
        self._flush_leading()


def _block_tag(block: str) -> str:
    match = re.match(r"<\s*([a-zA-Z0-9]+)", block or "")
    return (match.group(1) if match else "").lower()


def _is_image_block(block: str) -> bool:
    tag = _block_tag(block)
    if tag == "img":
        return True
    if tag == "p" and re.search(r"<img\b", block, flags=re.I):
        # 仅含图片、几乎无文字的段落视作图片块
        text = re.sub(r"<[^>]+>", "", block).strip()
        return not text
    if tag == "figure" and re.search(r"<img\b", block, flags=re.I):
        return True
    return False


def _is_paragraph_block(block: str) -> bool:
    return _block_tag(block) in _PARAGRAPH_TAGS and not _is_image_block(block)


def insert_illustrations(html: str, image_urls: list[str]) -> tuple[str, int]:
    """把图片随机插到段落后。

    规则：
    - 只出现在段落后（顶层 <p> 之后）
    - 不出现在全文最前、最后
    - 不插入段落内部
    - 图片之间不可连续，中间必须有文字块隔开
    """
    urls = [u.strip() for u in image_urls if isinstance(u, str) and u.strip()]
    if not urls or not (html or "").strip():
        return html or "", 0

    splitter = _TopLevelSplitter()
    try:
        splitter.feed(html)
        splitter.close()
    except Exception:
        return html, 0

    blocks = splitter.blocks
    if len(blocks) < 3:
        return html, 0

    # 候选槽位：插在 blocks[i] 之后（即 index i+1），要求 blocks[i] 是文字段落
    # 且插入后前后都仍有非图片内容；同时槽位之间至少隔一个文字块
    candidates: list[int] = []
    for i in range(len(blocks) - 1):  # 不能插在最后一个块之后 → 避免落在文末
        if i < 0:
            continue
        # 不能插在第一个块之前：我们只在段落后插入，天然不在最前
        if not _is_paragraph_block(blocks[i]):
            continue
        # 后面至少还有一个非图片块，保证图片不会变成全文最后一块
        if all(_is_image_block(b) for b in blocks[i + 1 :]):
            continue
        candidates.append(i)

    if not candidates:
        return html, 0

    # 槽位互不邻接：选了 i 就不能再选 i±1，保证两图之间至少隔一个文字块
    order = candidates[:]
    random.shuffle(order)
    chosen: list[int] = []
    taken: set[int] = set()
    for slot in order:
        if any(abs(slot - t) < 2 for t in taken):
            continue
        taken.add(slot)
        chosen.append(slot)
        if len(chosen) >= len(urls):
            break
    chosen.sort()
    if not chosen:
        return html, 0

    picked = random.sample(urls, k=min(len(urls), len(chosen)))
    result = list(blocks)
    for slot, url in zip(reversed(chosen[: len(picked)]), reversed(picked)):
        img_block = f'<p><img src="{url}" alt="配图" /></p>'
        result.insert(slot + 1, img_block)

    return "".join(result), len(picked)


async def list_assets(
    session: AsyncSession, *, user_id: int, kind: MediaKind | None = None
) -> list[MediaAsset]:
    stmt = select(MediaAsset).where(MediaAsset.user_id == user_id)
    if kind is not None:
        stmt = stmt.where(MediaAsset.kind == kind)
    stmt = stmt.order_by(MediaAsset.id.desc())
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def create_asset(
    session: AsyncSession, payload: MediaAssetCreate, *, user_id: int
) -> MediaAsset:
    url = payload.url.strip()
    if not url:
        raise AppError("图片地址不能为空")
    asset = MediaAsset(
        user_id=user_id,
        kind=payload.kind,
        url=url,
        filename=payload.filename or Path(url).name,
        name=payload.name.strip(),
        remark=payload.remark.strip(),
    )
    session.add(asset)
    await session.commit()
    await session.refresh(asset)
    return asset


async def update_asset(
    session: AsyncSession,
    asset_id: int,
    payload: MediaAssetUpdate,
    *,
    user_id: int,
) -> MediaAsset:
    asset = await _owned(session, asset_id, user_id=user_id)
    data = payload.model_dump(exclude_unset=True)
    for key, value in data.items():
        if isinstance(value, str):
            value = value.strip()
        setattr(asset, key, value)
    await session.commit()
    await session.refresh(asset)
    return asset


async def delete_asset(
    session: AsyncSession, asset_id: int, *, user_id: int, delete_file: bool = False
) -> None:
    asset = await _owned(session, asset_id, user_id=user_id)
    url = asset.url
    await session.delete(asset)
    await session.commit()
    if delete_file and url.startswith("/uploads/"):
        path = UPLOAD_DIR / Path(url).name
        if path.is_file():
            try:
                path.unlink()
            except OSError:
                pass


def strip_illustrations(html: str) -> str:
    """去掉仅含配图的块，便于重新随机。"""
    if not (html or "").strip():
        return html or ""
    splitter = _TopLevelSplitter()
    try:
        splitter.feed(html)
        splitter.close()
    except Exception:
        return html
    kept = [b for b in splitter.blocks if not _is_image_block(b)]
    return "".join(kept) if kept else html


async def pick_illustration_urls(
    session: AsyncSession,
    *,
    user_id: int,
    count: int,
    asset_ids: list[int] | None = None,
) -> list[str]:
    if count <= 0:
        return []
    assets = await list_assets(session, user_id=user_id, kind=MediaKind.ILLUSTRATION)
    if asset_ids:
        allowed = set(asset_ids)
        assets = [a for a in assets if a.id in allowed]
    urls = [a.url for a in assets if a.url]
    if not urls:
        return []
    if count >= len(urls):
        random.shuffle(urls)
        return urls
    return random.sample(urls, count)


async def illustrate_content(
    session: AsyncSession,
    content: str,
    count: int,
    *,
    user_id: int,
    asset_ids: list[int] | None = None,
    replace_existing: bool = True,
) -> tuple[str, int]:
    base = strip_illustrations(content) if replace_existing else content
    urls = await pick_illustration_urls(
        session, user_id=user_id, count=count, asset_ids=asset_ids
    )
    if not urls:
        return base, 0
    return insert_illustrations(base, urls)


async def _owned(
    session: AsyncSession, asset_id: int, *, user_id: int
) -> MediaAsset:
    asset = await session.get(MediaAsset, asset_id)
    if asset is None or asset.user_id != user_id:
        raise NotFoundError(f"图片 {asset_id} 不存在")
    return asset
