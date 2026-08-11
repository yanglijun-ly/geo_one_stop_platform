"""GEO 观测相关 schema。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import GeoChannel


class GeoChannelInfo(BaseModel):
    """可观测的 AI 平台信息。"""

    channel: str
    name: str
    entry_url: str = ""
    implemented: bool = False
    requires_login: bool = True
    logged_in: bool = False
    enabled: bool = True
    last_checked_at: datetime | None = None
    last_error: str = ""
    overrides: dict[str, Any] = Field(default_factory=dict)


class GeoChannelUpdate(BaseModel):
    enabled: bool | None = None
    overrides: dict[str, Any] | None = None


class GeoTaskCreate(BaseModel):
    name: str = ""
    questions: list[str] = Field(min_length=1, description="要向 AI 咨询的问题")
    channels: list[GeoChannel] = Field(min_length=1)
    target_brands: list[str] = Field(
        min_length=1, description="关注的品牌/公司，第一个视为我方"
    )
    run_now: bool = True


class GeoCitation(BaseModel):
    """AI 回答引用的来源文章。"""

    url: str
    title: str = ""
    source_platform: str = ""
    is_own: bool = False
    matched_article_id: int | None = None
    matched_publish_task_id: int | None = None
    matched_account_id: int | None = None
    matched_platform: str = ""
    matched_title: str = ""
    matched_url: str = ""
    channel: str = ""


class GeoOwnCitationArticleStat(BaseModel):
    article_id: int
    title: str = ""
    url: str = ""
    platform: str = ""
    account_id: int | None = None
    citation_count: int = 0
    cited_channels: list[str] = Field(default_factory=list)


class GeoOwnCitationSummary(BaseModel):
    tracked_link_count: int = 0
    total_citations: int = 0
    matched_citation_count: int = 0
    matched_article_count: int = 0
    match_rate: float = 0.0
    by_article: list[GeoOwnCitationArticleStat] = Field(default_factory=list)
    by_channel: dict[str, int] = Field(default_factory=dict)


class PublishedArticleLinkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    account_id: int | None
    platform: str
    article_id: int
    publish_task_id: int | None
    source: str
    title: str
    url: str
    normalized_url: str
    published_at: datetime | None
    created_at: datetime


class PublishedArticleLinkCreate(BaseModel):
    url: str = Field(min_length=8)
    title: str = ""
    platform: str = ""
    account_id: int | None = None


class PublishedLinkOpenRequest(BaseModel):
    url: str = Field(min_length=8)
    account_id: int | None = None
    platform: str = ""


class PublishedLinkRefreshResult(BaseModel):
    account_count: int = 0
    fetched: int = 0
    upserted: int = 0
    skipped_accounts: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    message: str = ""


class PublishedLinkBatchRequest(BaseModel):
    link_ids: list[int] = Field(min_length=1)


class GeoBrandMentionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    answer_id: int
    channel: str
    question: str
    brand: str
    is_target: bool
    rank: int | None
    sentiment: str
    sentiment_score: float
    evaluation: str
    evidence: str


class GeoAnswerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    task_id: int
    channel: str
    question: str
    status: str
    answer_text: str
    citations: list[GeoCitation] = Field(default_factory=list)
    error_message: str
    latency_ms: int
    new_chat_ok: bool = True
    created_at: datetime


class GeoBrandChannelCell(BaseModel):
    """某个品牌在某个 AI 平台上的表现。"""

    channel: str
    rank: int | None = None
    evaluation: str = ""
    evaluations: list[str] = Field(default_factory=list)
    citations: list[GeoCitation] = Field(default_factory=list)
    new_chat_ok: bool = True
    answer_ids: list[int] = Field(default_factory=list)


class GeoBrandMatrixRow(BaseModel):
    """品牌 × AI 平台矩阵的一行。"""

    brand: str
    is_target: bool
    by_channel: dict[str, GeoBrandChannelCell] = Field(default_factory=dict)


class GeoBrandSummary(BaseModel):
    """单个品牌在整次观测中的汇总表现。"""

    brand: str
    is_target: bool
    mention_count: int = 0
    total_answers: int = 0
    mention_rate: float = 0.0
    best_rank: int | None = None
    avg_rank: float | None = None
    avg_score: float | None = None
    sentiment_dist: dict[str, int] = Field(default_factory=dict)
    avg_sentiment_score: float = 0.0
    # 各平台上的平均排名，用于对比不同 AI 的差异
    rank_by_channel: dict[str, float | None] = Field(default_factory=dict)
    highlights: list[str] = Field(default_factory=list)


class GeoReport(BaseModel):
    task_id: int
    generated_at: datetime | None = None
    brands: list[GeoBrandSummary] = Field(default_factory=list)
    # 品牌 × AI 平台：排名、短评、来源文章
    brand_matrix: list[GeoBrandMatrixRow] = Field(default_factory=list)
    channel_stats: dict[str, Any] = Field(default_factory=dict)
    conclusion: str = ""
    suggestions: list[str] = Field(default_factory=list)
    # 有多少次提问未能开启新对话
    new_chat_warnings: int = 0
    # 已发文章被 AI 引用统计
    own_citation_summary: GeoOwnCitationSummary | None = None


class GeoTaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    questions: list[str]
    channels: list[str]
    target_brands: list[str]
    status: str
    progress: int
    error_message: str
    report: dict[str, Any]
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class GeoTaskDetail(GeoTaskOut):
    answers: list[GeoAnswerOut] = Field(default_factory=list)
    mentions: list[GeoBrandMentionOut] = Field(default_factory=list)
    brand_matrix: list[GeoBrandMatrixRow] = Field(default_factory=list)


class GeoTaskBatchRequest(BaseModel):
    task_ids: list[int] = Field(min_length=1)


class GeoTaskBatchResult(BaseModel):
    ok: int = 0
    failed: int = 0
    message: str = ""


class GeoTaskRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    task_id: int
    run_no: int
    name: str
    questions: list[str]
    channels: list[str]
    target_brands: list[str]
    status: str
    primary_brand: str
    mention_rate: float | None
    positive_ratio: float | None
    avg_rank: float | None
    question_avg_ranks: dict[str, Any] = Field(default_factory=dict)
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class GeoQuestionRankSeries(BaseModel):
    question: str
    points: list[dict[str, Any]] = Field(default_factory=list)
    # [{run_id, task_id, run_no, finished_at, avg_rank, task_name}]


class GeoBoardOverview(BaseModel):
    """GEO 看板总览。"""

    run_count: int = 0
    task_count: int = 0
    target_brands: list[str] = Field(default_factory=list)
    selected_brand: str = ""
    mention_rate: float | None = None
    positive_ratio: float | None = None
    # 平均得分（0-10，第1名10分；未提及0分）。字段名保留 avg_rank 兼容前端序列化。
    avg_rank: float | None = None
    mention_rate_series: list[dict[str, Any]] = Field(default_factory=list)
    positive_ratio_series: list[dict[str, Any]] = Field(default_factory=list)
    avg_rank_series: list[dict[str, Any]] = Field(default_factory=list)
    question_rank_series: list[GeoQuestionRankSeries] = Field(default_factory=list)
    recent_runs: list[GeoTaskRunOut] = Field(default_factory=list)
