"""本地图片上传，供发文封面等配置使用。

图片存到 backend/data/uploads/，通过 /uploads/<filename> 访问。
发文时如果封面是本地路径，发布器会再把它传到对应平台的图床。
"""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, File, UploadFile
from fastapi.responses import JSONResponse

from app.api.deps import CurrentUser
from app.core.config import BACKEND_DIR
from app.core.exceptions import AppError

router = APIRouter(prefix="/uploads", tags=["上传"])

UPLOAD_DIR = BACKEND_DIR / "data" / "uploads"
ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
MAX_BYTES = 10 * 1024 * 1024


@router.post("/image")
async def upload_image(
    user: CurrentUser, file: UploadFile = File(...)
) -> JSONResponse:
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
    name = f"{uuid.uuid4().hex}{suffix}"
    path = UPLOAD_DIR / name
    path.write_bytes(content)

    url = f"/uploads/{name}"
    return JSONResponse({"url": url, "filename": name, "size": len(content)})
