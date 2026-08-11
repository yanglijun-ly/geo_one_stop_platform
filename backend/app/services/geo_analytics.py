"""GEO 运行快照与看板聚合。"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timezone
from statistics import mean
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import Sentiment
from app.models.geo import GeoBrandMention, GeoTask, GeoTaskRun
from app.schemas.geo import (
    GeoBoardOverview,
    GeoQuestionRankSeries,
    GeoTaskRunOut,
)
from app.services.geo.metrics import (
    compute_brand_metrics,
    estimate_avg_score,
    observation_cell_count,
    rank_to_score,
    rescale_ratio_from_voiced,
)

BOARD_TZ = ZoneInfo("Asia/Shanghai")


def _pick_brand(target_brands: list[str], preferred: str | None = None) -> str:
    if preferred:
        for brand in target_brands:
            if brand.lower() == preferred.lower():
                return brand
    return target_brands[0] if target_brands else ""


def _metrics_from_report(
    report: dict[str, Any],
    *,
    questions: list[str],
    channels: list[str],
    brand: str,
) -> dict[str, Any]:
    """历史快照缺少 brand_metrics 时，从 report 粗估。"""
    total_cells = observation_cell_count(questions=questions, channels=channels)
    brands = list(report.get("brands") or [])
    summary = next(
        (item for item in brands if str(item.get("brand") or "").lower() == brand.lower()),
        None,
    )
    if summary is None or total_cells <= 0:
        return {
            "mention_rate": None,
            "positive_ratio": None,
            "avg_score": None,
            "question_scores": {},
        }

    dist = dict(summary.get("sentiment_dist") or {})
    pos = int(dist.get(Sentiment.POSITIVE, dist.get("positive", 0)) or 0)
    neu = int(dist.get(Sentiment.NEUTRAL, dist.get("neutral", 0)) or 0)
    neg = int(dist.get(Sentiment.NEGATIVE, dist.get("negative", 0)) or 0)
    voiced = pos + neu + neg

    mention_rate = summary.get("mention_rate")
    if mention_rate is None and voiced:
        mention_rate = round(voiced / total_cells, 4)
    positive_ratio = summary.get("positive_ratio")
    if positive_ratio is None:
        positive_ratio = round(pos / total_cells, 4) if total_cells else None
    else:
        positive_ratio = rescale_ratio_from_voiced(
            float(positive_ratio), float(mention_rate or 0), total_cells, voiced
        )

    avg_rank = summary.get("avg_rank")
    avg_score = summary.get("avg_score")
    if avg_score is None:
        avg_score = estimate_avg_score(
            float(mention_rate) if mention_rate is not None else None,
            float(avg_rank) if avg_rank is not None else None,
        )

    question_scores: dict[str, float] = {}
    legacy = dict(summary.get("question_scores") or {})
    legacy_ranks = dict(summary.get("question_avg_ranks") or {})
    for question in questions:
        if question in legacy:
            question_scores[question] = float(legacy[question])
        elif question in legacy_ranks:
            rank = legacy_ranks[question]
            question_scores[question] = rank_to_score(max(1, round(float(rank))))

    return {
        "mention_rate": float(mention_rate) if mention_rate is not None else None,
        "positive_ratio": float(positive_ratio) if positive_ratio is not None else None,
        "avg_score": float(avg_score) if avg_score is not None else None,
        "question_scores": question_scores,
    }


def _compute_run_brand_metrics(
    mentions: list[GeoBrandMention],
    *,
    questions: list[str],
    channels: list[str],
    target_brands: list[str],
) -> dict[str, dict[str, Any]]:
    metrics: dict[str, dict[str, Any]] = {}
    for brand in target_brands:
        if not brand:
            continue
        metrics[brand] = compute_brand_metrics(
            mentions,
            questions=questions,
            channels=channels,
            brand=brand,
        )
    return metrics


def _run_brand_snapshot(
    run: GeoTaskRun,
    brand: str,
    brand_metrics: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    stored = dict((brand_metrics or run.brand_metrics or {}).get(brand) or {})
    if not stored:
        stored = _metrics_from_report(
            dict(run.report or {}),
            questions=list(run.questions or []),
            channels=list(run.channels or []),
            brand=brand,
        )
    legacy_scores = dict(run.question_avg_ranks or {})
    if legacy_scores and not stored.get("question_scores"):
        primary = (run.primary_brand or "").strip()
        if not primary or primary.lower() == brand.lower():
            stored = {**stored, "question_scores": legacy_scores}
    return stored


async def next_run_no(session: AsyncSession, task_id: int) -> int:
    result = await session.execute(
        select(func.max(GeoTaskRun.run_no)).where(GeoTaskRun.task_id == task_id)
    )
    current = result.scalar_one_or_none() or 0
    return int(current) + 1


async def save_task_run(
    session: AsyncSession,
    task: GeoTask,
    *,
    mentions: list[GeoBrandMention] | None = None,
) -> GeoTaskRun | None:
    """任务完成后写入一次运行快照。"""
    report = dict(task.report or {})
    if not report and task.status not in {"success", "failed"}:
        return None

    if mentions is None:
        rows = await session.execute(
            select(GeoBrandMention).where(GeoBrandMention.task_id == task.id)
        )
        mentions = list(rows.scalars().all())

    questions = list(task.questions or [])
    channels = list(task.channels or [])
    target_brands = list(task.target_brands or [])
    brand_metrics = _compute_run_brand_metrics(
        mentions,
        questions=questions,
        channels=channels,
        target_brands=target_brands,
    )
    primary_brand = _pick_brand(target_brands)
    primary = brand_metrics.get(primary_brand) or {}

    run = GeoTaskRun(
        user_id=task.user_id,
        task_id=task.id,
        run_no=await next_run_no(session, task.id),
        name=task.name or f"观测 #{task.id}",
        questions=questions,
        channels=channels,
        target_brands=target_brands,
        status=task.status,
        report=report,
        primary_brand=primary_brand,
        mention_rate=primary.get("mention_rate"),
        positive_ratio=primary.get("positive_ratio"),
        avg_rank=primary.get("avg_score"),
        brand_metrics=brand_metrics,
        question_avg_ranks=primary.get("question_scores") or {},
        started_at=task.started_at,
        finished_at=task.finished_at,
    )
    session.add(run)
    return run


async def backfill_missing_runs(session: AsyncSession, *, user_id: int) -> int:
    """把已有成功任务但无快照的，补一条历史点。"""
    tasks = (
        await session.execute(select(GeoTask).where(GeoTask.user_id == user_id))
    ).scalars().all()
    created = 0
    for task in tasks:
        if not task.report:
            continue
        exists = await session.execute(
            select(GeoTaskRun.id).where(GeoTaskRun.task_id == task.id).limit(1)
        )
        if exists.scalar_one_or_none() is not None:
            continue
        await save_task_run(session, task)
        created += 1
    return created


def _collect_target_brands(runs: list[GeoTaskRun]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for run in runs:
        for brand in run.target_brands or []:
            key = brand.strip()
            if not key or key.lower() in seen:
                continue
            seen.add(key.lower())
            ordered.append(key)
    return ordered


def _run_timestamp(run: GeoTaskRun) -> datetime:
    value = run.finished_at or run.created_at
    if value is None:
        return datetime.min.replace(tzinfo=timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _run_local_day(run: GeoTaskRun) -> date:
    return _run_timestamp(run).astimezone(BOARD_TZ).date()


def _day_label_iso(day: date) -> str:
    noon = datetime.combine(day, time(hour=12), tzinfo=BOARD_TZ)
    return noon.isoformat()


def _dedupe_latest_runs_per_task_day(runs: list[GeoTaskRun]) -> list[GeoTaskRun]:
    """同一任务在同一自然日内多次重跑，仅保留最新一次。"""
    best: dict[tuple[int, date], GeoTaskRun] = {}
    for run in runs:
        key = (int(run.task_id), _run_local_day(run))
        prev = best.get(key)
        if prev is None or _run_timestamp(run) > _run_timestamp(prev):
            best[key] = run
        elif _run_timestamp(run) == _run_timestamp(prev) and run.id > prev.id:
            best[key] = run
    return sorted(best.values(), key=lambda item: (_run_timestamp(item), item.id))


def _aggregate_snapshots(
    snapshots: list[dict[str, Any]],
) -> dict[str, Any]:
    mention = [
        float(item["mention_rate"])
        for item in snapshots
        if item.get("mention_rate") is not None
    ]
    positive = [
        float(item["positive_ratio"])
        for item in snapshots
        if item.get("positive_ratio") is not None
    ]
    scores = [
        float(item["avg_score"])
        for item in snapshots
        if item.get("avg_score") is not None
    ]
    question_buckets: dict[str, list[float]] = defaultdict(list)
    for item in snapshots:
        for question, score in (item.get("question_scores") or {}).items():
            if score is None:
                continue
            question_buckets[str(question)].append(float(score))

    return {
        "mention_rate": round(mean(mention), 4) if mention else None,
        "positive_ratio": round(mean(positive), 4) if positive else None,
        "avg_score": round(mean(scores), 2) if scores else None,
        "question_scores": {
            question: round(mean(vals), 2)
            for question, vals in question_buckets.items()
            if vals
        },
    }


def _group_runs_by_day(runs: list[GeoTaskRun]) -> dict[date, list[GeoTaskRun]]:
    grouped: dict[date, list[GeoTaskRun]] = defaultdict(list)
    for run in runs:
        grouped[_run_local_day(run)].append(run)
    return grouped


def _day_point_base(day: date, runs_on_day: list[GeoTaskRun], brand_name: str) -> dict[str, Any]:
    latest = max(runs_on_day, key=lambda item: (_run_timestamp(item), item.id))
    task_names = sorted({str(run.name or f"观测 #{run.task_id}") for run in runs_on_day})
    label = "、".join(task_names[:2])
    if len(task_names) > 2:
        label = f"{label} 等{len(task_names)}个任务"
    return {
        "run_id": latest.id,
        "task_id": latest.task_id,
        "run_no": latest.run_no,
        "task_name": label or latest.name,
        "finished_at": _day_label_iso(day),
        "primary_brand": brand_name,
        "stat_day": day.isoformat(),
        "task_count": len({run.task_id for run in runs_on_day}),
    }


async def build_board(
    session: AsyncSession,
    *,
    user_id: int,
    brand: str | None = None,
) -> GeoBoardOverview:
    created = await backfill_missing_runs(session, user_id=user_id)
    if created:
        await session.commit()
    else:
        await session.flush()

    runs = (
        await session.execute(
            select(GeoTaskRun)
            .where(GeoTaskRun.user_id == user_id)
            .order_by(GeoTaskRun.id.asc())
        )
    ).scalars().all()

    task_count = (
        await session.execute(
            select(func.count()).select_from(GeoTask).where(GeoTask.user_id == user_id)
        )
    ).scalar_one()

    target_brands = _collect_target_brands(runs)
    selected_brand = _pick_brand(target_brands, brand)

    mention_series: list[dict[str, Any]] = []
    positive_series: list[dict[str, Any]] = []
    avg_score_series: list[dict[str, Any]] = []
    q_buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)

    mention_vals: list[float] = []
    positive_vals: list[float] = []
    avg_score_vals: list[float] = []

    filtered_runs: list[GeoTaskRun] = []
    for run in runs:
        run_brands = [str(b) for b in (run.target_brands or []) if str(b).strip()]
        if selected_brand and run_brands:
            if not any(b.lower() == selected_brand.lower() for b in run_brands):
                continue
        filtered_runs.append(run)

    deduped_runs = _dedupe_latest_runs_per_task_day(filtered_runs)
    runs_by_day = _group_runs_by_day(deduped_runs)
    sorted_days = sorted(runs_by_day)

    for day in sorted_days:
        runs_on_day = runs_by_day[day]
        brand_name = _pick_brand(
            list(runs_on_day[0].target_brands or []), selected_brand
        )
        if not brand_name:
            continue
        snapshots = [_run_brand_snapshot(run, brand_name) for run in runs_on_day]
        aggregated = _aggregate_snapshots(snapshots)
        point_base = _day_point_base(day, runs_on_day, brand_name)

        if aggregated.get("mention_rate") is not None:
            mention_series.append({**point_base, "value": aggregated["mention_rate"]})
            mention_vals.append(float(aggregated["mention_rate"]))
        if aggregated.get("positive_ratio") is not None:
            positive_series.append(
                {**point_base, "value": aggregated["positive_ratio"]}
            )
            positive_vals.append(float(aggregated["positive_ratio"]))
        if aggregated.get("avg_score") is not None:
            avg_score_series.append({**point_base, "value": aggregated["avg_score"]})
            avg_score_vals.append(float(aggregated["avg_score"]))
        for question, score in (aggregated.get("question_scores") or {}).items():
            q_buckets[question].append({**point_base, "avg_score": score})

    question_series = [
        GeoQuestionRankSeries(question=q, points=pts)
        for q, pts in q_buckets.items()
        if pts
    ]
    question_series.sort(key=lambda s: (-len(s.points), s.question))

    recent = list(reversed(deduped_runs[-20:]))
    recent_out: list[GeoTaskRunOut] = []
    for run in recent:
        out = GeoTaskRunOut.model_validate(run)
        brand_name = _pick_brand(list(run.target_brands or []), selected_brand)
        snapshot = _run_brand_snapshot(run, brand_name)
        out.primary_brand = brand_name
        out.mention_rate = snapshot.get("mention_rate")
        out.positive_ratio = snapshot.get("positive_ratio")
        out.avg_rank = snapshot.get("avg_score")
        out.question_avg_ranks = dict(snapshot.get("question_scores") or {})
        recent_out.append(out)

    return GeoBoardOverview(
        run_count=len(deduped_runs),
        task_count=int(task_count or 0),
        target_brands=target_brands,
        selected_brand=selected_brand,
        mention_rate=round(mean(mention_vals), 4) if mention_vals else None,
        positive_ratio=round(mean(positive_vals), 4) if positive_vals else None,
        avg_rank=round(mean(avg_score_vals), 2) if avg_score_vals else None,
        mention_rate_series=mention_series,
        positive_ratio_series=positive_series,
        avg_rank_series=avg_score_series,
        question_rank_series=question_series,
        recent_runs=recent_out,
    )
