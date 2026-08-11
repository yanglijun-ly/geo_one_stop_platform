"""键值配置表 + GEO 通道账号。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin, UTCDateTime


class LLMProfile(Base, IdMixin, TimestampMixin):
    """一套可用的模型配置。

    支持配多套（不同服务商、不同模型、不同参数），生文时按需选择；
    不指定就用标记为默认的那一套。所有服务商统一走 OpenAI 兼容协议。
    is_default 按用户隔离：每个用户各自有且仅有一套默认。
    """

    __tablename__ = "llm_profiles"

    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    provider: Mapped[str] = mapped_column(
        String(64), default="custom", nullable=False, comment="服务商预设标识，仅用于前端展示"
    )
    base_url: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    api_key: Mapped[str] = mapped_column(Text, default="", nullable=False)  # 密文
    model: Mapped[str] = mapped_column(String(128), default="", nullable=False)

    timeout: Mapped[int] = mapped_column(Integer, default=180, nullable=False)
    max_retries: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    temperature: Mapped[float] = mapped_column(Float, default=0.7, nullable=False)
    max_tokens: Mapped[int] = mapped_column(Integer, default=8192, nullable=False)
    extra_headers: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )

    # 有且仅有一套是默认；不指定模型配置时用它（按 user_id 隔离）
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    remark: Mapped[str] = mapped_column(String(512), default="", nullable=False)

    last_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    # unknown / valid / invalid
    last_check_result: Mapped[str] = mapped_column(
        String(32), default="unknown", nullable=False
    )
    last_check_message: Mapped[str] = mapped_column(Text, default="", nullable=False)


class AppSetting(Base, IdMixin, TimestampMixin):
    """通用配置项。value 统一用 JSON 存，读写时按 key 约定解释。

    目前使用的 key：
      - llm.default   LLM 默认连接配置
      - geo.runtime   GEO 抓取运行参数（超时、并发、是否有头）
    同一 key 按用户隔离。
    """

    __tablename__ = "app_settings"
    __table_args__ = (UniqueConstraint("user_id", "key", name="ux_app_settings_user_key"),)

    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    description: Mapped[str] = mapped_column(String(512), default="", nullable=False)


class GeoChannelAccount(Base, IdMixin, TimestampMixin):
    """GEO 观测通道的登录态。

    走 Playwright 抓网页版，登录态靠 persistent context 落在
    browser_profile_dir/<profile_key>/ 目录里，这张表只记录元信息和开关。
    同一 channel 按用户隔离。
    """

    __tablename__ = "geo_channel_accounts"
    __table_args__ = (
        UniqueConstraint("user_id", "channel", name="ux_geo_channel_user_channel"),
    )

    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    channel: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # 覆盖 YAML 默认值：入口 URL、选择器、等待时长
    overrides: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    profile_dir: Mapped[str] = mapped_column(String(1024), default="", nullable=False)

    logged_in: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
