"""图库与正文配图 API。"""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, UploadFile

from app.api.deps import CurrentUser, SessionDep
from app.api.v1.uploads import ALLOWED_EXT, MAX_BYTES, UPLOAD_DIR
from app.core.exceptions import AppError
from app.models.enums import MediaKind
from app.schemas.common import OkResponse
from app.schemas.media import (
    IllustrateRequest,
    IllustrateResponse,
    MediaAssetCreate,
    MediaAssetOut,
    MediaAssetUpdate,
)
from app.services import media_service

router = APIRouter(prefix="/media", tags=["图库"])


@router.get("", response_model=list[MediaAssetOut])
async def list_media(
    session: SessionDep,
    user: CurrentUser,
    kind: MediaKind | None = None,
) -> list[MediaAssetOut]:
    assets = await media_service.list_assets(session, user_id=user.id, kind=kind)
    return [MediaAssetOut.model_validate(a) for a in assets]


@router.post("", response_model=MediaAssetOut, status_code=201)
async def create_media(
    session: SessionDep, user: CurrentUser, payload: MediaAssetCreate
) -> MediaAssetOut:
    asset = await media_service.create_asset(session, payload, user_id=user.id)
    return MediaAssetOut.model_validate(asset)


@router.post("/upload", response_model=MediaAssetOut, status_code=201)
async def upload_media(
    session: SessionDep,
    user: CurrentUser,
    kind: MediaKind = Form(...),
    name: str = Form(""),
    remark: str = Form(""),
    file: UploadFile = File(...),
) -> MediaAssetOut:
    if not file.filename:
        raise AppError("请选择图片文件")
    suffix = Path(file.filename).suffix.lower()
    if suffix not in ALLOWED_EXT:
        raise AppError(f"不支持的图片格式：{suffix or '无扩展名'}，请用 jpg/png/webp")

    content = await file.read()
    if not content:
        raise AppError("上传的文件是空的")
    if len(content) > MAX_BYTES:
        raise AppError("图片不能超过 10MB")

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}{suffix}"
    path = UPLOAD_DIR / filename
    path.write_bytes(content)
    url = f"/uploads/{filename}"

    asset = await media_service.create_asset(
        session,
        MediaAssetCreate(
            kind=kind,
            url=url,
            filename=filename,
            name=name or Path(file.filename).stem,
            remark=remark,
        ),
        user_id=user.id,
    )
    return MediaAssetOut.model_validate(asset)


@router.patch("/{asset_id}", response_model=MediaAssetOut)
async def update_media(
    session: SessionDep,
    user: CurrentUser,
    asset_id: int,
    payload: MediaAssetUpdate,
) -> MediaAssetOut:
    asset = await media_service.update_asset(
        session, asset_id, payload, user_id=user.id
    )
    return MediaAssetOut.model_validate(asset)


@router.delete("/{asset_id}", response_model=OkResponse)
async def delete_media(
    session: SessionDep, user: CurrentUser, asset_id: int
) -> OkResponse:
    await media_service.delete_asset(
        session, asset_id, user_id=user.id, delete_file=True
    )
    return OkResponse(message="已删除")


@router.post("/illustrate", response_model=IllustrateResponse)
async def illustrate(
    session: SessionDep, user: CurrentUser, payload: IllustrateRequest
) -> IllustrateResponse:
    if payload.count <= 0:
        content = (
            media_service.strip_illustrations(payload.content)
            if payload.replace_existing
            else payload.content
        )
        return IllustrateResponse(content=content, inserted=0)
    content, inserted = await media_service.illustrate_content(
        session,
        payload.content,
        payload.count,
        user_id=user.id,
        asset_ids=payload.asset_ids or None,
        replace_existing=payload.replace_existing,
    )
    return IllustrateResponse(content=content, inserted=inserted)
