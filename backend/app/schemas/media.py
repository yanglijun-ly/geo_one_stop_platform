"""图库与配图。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import MediaKind


class MediaAssetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    url: str
    filename: str
    name: str
    remark: str
    created_at: datetime
    updated_at: datetime


class MediaAssetCreate(BaseModel):
    """登记已上传图片到图库（url 一般为本地 /uploads/...）。"""

    kind: MediaKind
    url: str = Field(min_length=1, max_length=1024)
    filename: str = ""
    name: str = ""
    remark: str = ""


class MediaAssetUpdate(BaseModel):
    name: str | None = None
    remark: str | None = None


class IllustrateRequest(BaseModel):
    content: str
    count: int = Field(ge=0, le=20)
    # 限定从这些配图库图片中抽取；空则使用全部配图库
    asset_ids: list[int] = Field(default_factory=list)
    # 重新随机前先去掉正文里已有的配图块
    replace_existing: bool = True


class IllustrateResponse(BaseModel):
    content: str
    inserted: int = 0
