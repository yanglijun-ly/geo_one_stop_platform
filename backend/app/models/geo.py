"""GEO 观测：任务、单通道回答、分析结果。

数据流：
    GeoTask（一次观测：N 个问题 × M 个 AI 平台）
      └─ GeoAnswer（某平台对某问题的原始回答）
           └─ GeoBrandMention（从该回答里抽出的品牌提及：排名 / 情感 / 引用来源）
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, IdMixin, TimestampMixin, UTCDateTime
from app.models.enums import Sentiment, TaskStatus


class GeoTask(Base, IdMixin, TimestampMixin):
    __tablename__ = "geo_tasks"

    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    # 要向 AI 提的问题列表
    questions: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    # 要观测的 AI 平台 code 列表
    channels: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    # 重点关注的目标品牌/公司，第一个默认为"我方"
    target_brands: Mapped[list[str]] = mapped_column(
        JSON, default=list, nullable=False
    )

    status: Mapped[str] = mapped_column(
        String(32), default=TaskStatus.PENDING, nullable=False, index=True
    )
    progress: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # 0-100
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)

    # 汇总报告：各品牌平均排名、提及率、情感分布，由 analyzer 写入
    report: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class GeoAnswer(Base, IdMixin, TimestampMixin):
    __tablename__ = "geo_answers"

    task_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)

    status: Mapped[str] = mapped_column(
        String(32), default=TaskStatus.PENDING, nullable=False
    )
    answer_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # 联网回答里 AI 引用的网页来源：[{url, title, source_platform}]
    citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False
    )
    error_message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # 抓取失败时留存的截图路径，便于排查选择器失效
    screenshot_path: Mapped[str] = mapped_column(
        String(1024), default="", nullable=False
    )
    # 本次提问前是否成功开启新对话；False 时结果可能受旧会话影响
    new_chat_ok: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class GeoBrandMention(Base, IdMixin, TimestampMixin):
    """从单条回答里解析出的品牌表现，是所有报表的最小统计单元。"""

    __tablename__ = "geo_brand_mentions"

    task_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    answer_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    question: Mapped[str] = mapped_column(Text, default="", nullable=False)

    brand: Mapped[str] = mapped_column(String(256), nullable=False, index=True)
    # 是否属于本次观测的目标品牌（false 表示 AI 主动提到的竞品）
    is_target: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # 在回答推荐列表中的名次，未上榜为 None
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sentiment: Mapped[str] = mapped_column(
        String(32), default=Sentiment.ABSENT, nullable=False
    )
    # -1.0 ~ 1.0
    sentiment_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    evaluation: Mapped[str] = mapped_column(Text, default="", nullable=False)
    evidence: Mapped[str] = mapped_column(Text, default="", nullable=False)


class GeoTaskRun(Base, IdMixin, TimestampMixin):
    """单次观测运行快照：重跑不丢历史，供看板折线使用。"""

    __tablename__ = "geo_task_runs"

    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    task_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    run_no: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    name: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    questions: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    channels: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    target_brands: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default=TaskStatus.SUCCESS, nullable=False)
    report: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    # 看板用预聚合
    primary_brand: Mapped[str] = mapped_column(String(256), default="", nullable=False)
    mention_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    positive_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 历史字段名 avg_rank，现存储平均得分（0-10，越高越好）
    avg_rank: Mapped[float | None] = mapped_column(Float, nullable=True)
    # {brand: {mention_rate, positive_ratio, avg_score, question_scores}}
    brand_metrics: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    # {question: avg_score}
    question_avg_ranks: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
