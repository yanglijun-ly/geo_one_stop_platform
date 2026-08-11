"""GEO 看板指标：提及率、正向比例、排名得分。"""

from __future__ import annotations

from collections import defaultdict
from statistics import mean
from typing import Any

from app.models.enums import Sentiment


def rank_to_score(rank: int | None) -> float:
    """排名转得分：第1名10分，依次递减；>10名按第10名1分；未提及0分。"""
    if rank is None or rank <= 0:
        return 0.0
    if rank >= 10:
        return 1.0
    return float(11 - rank)


def observation_cell_count(*, questions: list[str], channels: list[str]) -> int:
    return len(questions) * len(channels)


def _match_brand(name: str, brand: str) -> bool:
    return (name or "").strip().lower() == (brand or "").strip().lower()


def _mention_field(record: Any, key: str, default: Any = None) -> Any:
    if isinstance(record, dict):
        return record.get(key, default)
    return getattr(record, key, default)


def compute_brand_metrics(
    mentions: list[Any],
    *,
    questions: list[str],
    channels: list[str],
    brand: str,
) -> dict[str, Any]:
    """按「问题 × 平台」全格子口径计算单品牌看板指标。"""
    total_cells = observation_cell_count(questions=questions, channels=channels)
    empty = {
        "mention_rate": None,
        "positive_ratio": None,
        "avg_score": None,
        "question_scores": {},
    }
    if total_cells <= 0 or not brand:
        return empty

    cell_map: dict[tuple[str, str], Any] = {}
    for mention in mentions:
        if not _match_brand(_mention_field(mention, "brand", ""), brand):
            continue
        question = _mention_field(mention, "question", "") or ""
        channel = _mention_field(mention, "channel", "") or ""
        cell_map[(question, channel)] = mention

    mention_count = 0
    positive_count = 0
    scores: list[float] = []
    question_score_buckets: dict[str, list[float]] = defaultdict(list)

    for question in questions:
        for channel in channels:
            record = cell_map.get((question, channel))
            sentiment = _mention_field(record, "sentiment") if record is not None else None
            rank = _mention_field(record, "rank") if record is not None else None

            if sentiment is not None and str(sentiment) != Sentiment.ABSENT:
                mention_count += 1
                if str(sentiment) == Sentiment.POSITIVE:
                    positive_count += 1
                score = rank_to_score(rank if isinstance(rank, int) else None)
            else:
                score = 0.0
            scores.append(score)
            question_score_buckets[question].append(score)

    return {
        "mention_rate": round(mention_count / total_cells, 4),
        "positive_ratio": round(positive_count / total_cells, 4),
        "avg_score": round(mean(scores), 2),
        "question_scores": {
            q: round(mean(vals), 2)
            for q, vals in question_score_buckets.items()
            if vals
        },
    }


def estimate_avg_score(mention_rate: float | None, avg_rank: float | None) -> float | None:
    """旧快照缺少逐格得分时，用提及率 × 排名得分粗估。"""
    if mention_rate is None:
        return None
    if mention_rate <= 0:
        return 0.0
    if avg_rank is None:
        return round(mention_rate * 10, 2)
    mentioned_score = rank_to_score(max(1, round(avg_rank)))
    return round(mention_rate * mentioned_score, 2)


def rescale_ratio_from_voiced(
    ratio: float | None, mention_rate: float | None, total_cells: int, voiced: int
) -> float | None:
    """旧正向比例为 positive/voiced 时，换算为 positive/total_cells。"""
    if ratio is None or mention_rate is None or total_cells <= 0 or voiced <= 0:
        return ratio
    positive = ratio * voiced
    return round(positive / total_cells, 4)
