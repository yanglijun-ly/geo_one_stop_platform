"""全局枚举。前后端共用的字面量集中放这里，避免散落魔法字符串。"""

from __future__ import annotations

from enum import StrEnum


class ArticleStatus(StrEnum):
    DRAFT = "draft"  # 草稿（含 AI 刚生成、用户编辑中）
    READY = "ready"  # 定稿，可发布
    PUBLISHED = "published"  # 至少成功发布过一个平台
    ARCHIVED = "archived"


class TaskStatus(StrEnum):
    PENDING = "pending"  # 已入队，等待执行
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    CANCELLED = "cancelled"


class PublishPlatform(StrEnum):
    TAPTAP = "taptap"
    BAIJIAHAO = "baijiahao"
    ZHIHU = "zhihu"
    BILIBILI = "bilibili"
    TOUTIAO = "toutiao"
    NETEASE = "netease"  # 网易号
    SOHU = "sohu"  # 搜狐号
    YIDIAN = "yidian"  # 一点号


class GeoChannel(StrEnum):
    """GEO 观测目标 AI 平台（国内常见联网搜索模型）。"""

    DEEPSEEK = "deepseek"
    DOUBAO = "doubao"
    KIMI = "kimi"
    YUANBAO = "yuanbao"
    TONGYI = "tongyi"


class PromptScene(StrEnum):
    """提示词模板适用场景。"""

    ARTICLE = "article"  # AI 生文
    GEO_ANALYZE = "geo_analyze"  # GEO 结果分析总结


class MediaKind(StrEnum):
    """图库类型。"""

    ILLUSTRATION = "illustration"  # 正文配图库
    COVER = "cover"  # 封面图库


class Sentiment(StrEnum):
    POSITIVE = "positive"
    NEUTRAL = "neutral"
    NEGATIVE = "negative"
    ABSENT = "absent"  # 回答中完全没提到该品牌
