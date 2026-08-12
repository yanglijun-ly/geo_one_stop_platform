"""配置中心 schema。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class LLMConfig(BaseModel):
    """OpenAI 兼容协议的连接配置，LLMClient 的直接入参。

    DeepSeek / Kimi / 通义 / 百炼 / 豆包 / 智谱 / 硅基流动 都可以用这一套接。
    """

    base_url: str = Field(
        default="", description="形如 https://dashscope.aliyuncs.com/compatible-mode/v1"
    )
    api_key: str = Field(default="", description="回显时脱敏")
    model: str = ""
    timeout: int = Field(default=180, ge=10, le=1800)
    max_retries: int = Field(default=2, ge=0, le=5)
    temperature: float = Field(default=0.7, ge=0, le=2)
    max_tokens: int = Field(default=8192, ge=256, le=32768)
    # 自定义请求头，某些网关需要
    extra_headers: dict[str, str] = Field(default_factory=dict)


class LLMProfileBase(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    provider: str = "custom"
    # 允许空串：注册时会预置「待填写」的默认配置；列表/回显不能因此 500
    base_url: str = ""
    model: str = ""
    timeout: int = Field(default=180, ge=10, le=1800)
    max_retries: int = Field(default=2, ge=0, le=5)
    temperature: float = Field(default=0.7, ge=0, le=2)
    # 推理模型的思维链也占额度，默认给宽一些
    max_tokens: int = Field(default=8192, ge=256, le=32768)
    extra_headers: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    remark: str = ""


class LLMProfileCreate(LLMProfileBase):
    api_key: str = ""
    is_default: bool = False
    # 新建时仍要求填齐，避免存一套完全不可用的配置
    base_url: str = Field(min_length=1)
    model: str = Field(min_length=1)


class LLMProfileUpdate(BaseModel):
    name: str | None = None
    provider: str | None = None
    base_url: str | None = None
    api_key: str | None = Field(
        default=None, description="传脱敏占位符表示不修改，保留已存的密钥"
    )
    model: str | None = None
    timeout: int | None = Field(default=None, ge=10, le=1800)
    max_retries: int | None = Field(default=None, ge=0, le=5)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=256, le=32768)
    extra_headers: dict[str, str] | None = None
    enabled: bool | None = None
    remark: str | None = None
    is_default: bool | None = None


class LLMProfileOut(LLMProfileBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    api_key: str = ""  # 脱敏值
    is_default: bool
    last_checked_at: datetime | None = None
    last_check_result: str = "unknown"
    last_check_message: str = ""
    created_at: datetime
    updated_at: datetime


class LLMTestRequest(BaseModel):
    """试连。传 profile_id 用已保存的配置，否则用请求里带的临时参数。"""

    profile_id: int | None = None
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    timeout: int = Field(default=60, ge=10, le=600)


class LLMTestResult(BaseModel):
    ok: bool
    message: str = ""
    latency_ms: int = 0
    reply: str = ""


class GeoRuntimeConfig(BaseModel):
    """GEO 抓取的运行参数。"""

    headless: bool = Field(default=True, description="观测抓取默认无头；登录扫码仍用有头模式")
    concurrency: int = Field(default=2, ge=1, le=8)
    answer_timeout: int = Field(default=180, ge=30, le=900, description="等回答的秒数")
    idle_settle_ms: int = Field(
        default=2500, ge=500, le=15000, description="回答文本多久不变视为生成结束"
    )
    enable_web_search: bool = Field(default=True, description="尽量开启平台联网检索")
    screenshot_on_error: bool = True
    slow_mo_ms: int = Field(default=0, ge=0, le=2000)
    # 为空则用系统默认模型；分析结果与报告结论都走这套配置
    llm_profile_id: int | None = Field(
        default=None, description="GEO 观测分析/报告使用的模型配置 ID"
    )


class WriterStylesConfig(BaseModel):
    """用户自定义的生文风格常用列表。"""

    custom: list[str] = Field(default_factory=list, max_length=50)


class SettingsBundle(BaseModel):
    """配置页一次性拉取的全量配置。"""

    llm_profiles: list[LLMProfileOut] = Field(default_factory=list)
    default_profile_id: int | None = None
    geo_runtime: GeoRuntimeConfig
    raw: dict[str, Any] = Field(default_factory=dict)
