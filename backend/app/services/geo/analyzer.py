"""把 AI 的原始回答解析成结构化的品牌表现，并汇总成报告。

两级分析：
  1. analyze_answer —— 逐条回答调 LLM 抽取品牌排名 / 情感 / 评价
  2. build_report   —— 纯计算汇总，再调一次 LLM 写结论和建议
"""

from __future__ import annotations

import json
import re
from statistics import mean
from typing import Any

from app.services.geo.metrics import compute_brand_metrics, observation_cell_count

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import logger
from app.models.article import PromptTemplate
from app.models.enums import Sentiment
from app.schemas.geo import (
    GeoBrandChannelCell,
    GeoBrandMatrixRow,
    GeoBrandSummary,
    GeoCitation,
    GeoReport,
)
from app.services.geo.citations import enrich_citations
from app.services.llm import build_client
from app.services.llm.builtin_prompts import (
    ANALYZE_TEMPLATE_NAME,
    GEO_ANALYZE_SYSTEM,
    GEO_ANALYZE_USER,
    GEO_REPORT_SYSTEM,
    GEO_REPORT_USER,
    REPORT_TEMPLATE_NAME,
)
from app.services.llm.client import LLMClient
from app.services.llm.prompt_builder import render_prompt

JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)


def parse_json_loose(text: str) -> dict[str, Any]:
    """LLM 常常在 JSON 外面裹一层说明文字或代码块，这里尽量抠出来。"""
    if not text:
        return {}
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    match = JSON_BLOCK_RE.search(cleaned)
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            pass
    logger.warning(f"无法解析 LLM 返回的 JSON：{text[:200]}")
    return {}


async def _get_template(
    session: AsyncSession, name: str, fallback: tuple[str, str]
) -> tuple[str, str]:
    result = await session.execute(
        select(PromptTemplate).where(
            PromptTemplate.name == name, PromptTemplate.is_builtin.is_(True)
        )
    )
    template = result.scalar_one_or_none()
    if template is None:
        result = await session.execute(
            select(PromptTemplate).where(PromptTemplate.name == name)
        )
        template = result.scalar_one_or_none()
    if template is None:
        return fallback
    return template.system_prompt, template.user_prompt


JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)

# 从全称剥后缀，生成「螃蟹游戏账号交易网」→「螃蟹游戏」这类简称
_BRAND_SUFFIXES = (
    "游戏账号交易平台",
    "游戏账号交易网",
    "账号交易平台",
    "账号交易网",
    "交易平台",
    "交易网",
    "官方网站",
    "官网",
    "平台",
)


def brand_aliases(brand: str) -> list[str]:
    """生成品牌全称及其常见简称，用于文本匹配与模型回填对齐。"""
    name = (brand or "").strip()
    if not name:
        return []
    aliases: list[str] = [name]
    for suffix in _BRAND_SUFFIXES:
        if name.endswith(suffix) and len(name) > len(suffix) + 1:
            core = name[: -len(suffix)].strip(" -_·、，,")
            if core and core not in aliases:
                aliases.append(core)
    # 去重，长的优先（匹配时更精确）
    uniq: list[str] = []
    seen: set[str] = set()
    for item in sorted(aliases, key=len, reverse=True):
        key = item.lower()
        if key in seen:
            continue
        seen.add(key)
        uniq.append(item)
    return uniq


def brand_mentioned_in_text(text: str, brand: str, *, min_alias_len: int = 4) -> bool:
    """回答文本是否出现品牌全称或足够长的简称（默认简称至少 4 字，降低误伤）。"""
    if not text or not brand:
        return False
    for alias in brand_aliases(brand):
        # 全称始终可用；简称需达到最小长度
        if alias == brand.strip() or len(alias) >= min_alias_len:
            if alias in text:
                return True
    return False


def match_target_brand(name: str, target_brands: list[str]) -> str | None:
    """把模型返回的品牌名对齐到配置中的目标品牌全称。"""
    raw = (name or "").strip()
    if not raw:
        return None
    raw_l = raw.lower()
    for target in target_brands:
        if raw_l == target.lower():
            return target
        aliases = [a.lower() for a in brand_aliases(target)]
        if raw_l in aliases:
            return target
        # 模型写了更短/略长的变体：双向包含，但要求简称至少 4 字，降低误伤
        for alias in aliases:
            if len(alias) < 4:
                continue
            if alias in raw_l or raw_l in alias:
                return target
    return None


def fallback_scan(
    answer: str, target_brands: list[str]
) -> list[dict[str, Any]]:
    """LLM 不可用时的降级方案：按品牌全称/简称在文本中的出现顺序估算排名。"""
    mentions: list[dict[str, Any]] = []
    positions: list[tuple[int, str]] = []
    for brand in target_brands:
        best = -1
        for alias in brand_aliases(brand):
            if len(alias) < 2:
                continue
            idx = answer.find(alias)
            if idx >= 0 and (best < 0 or idx < best):
                best = idx
        if best >= 0:
            positions.append((best, brand))
    positions.sort()
    ranked = {brand: i + 1 for i, (_, brand) in enumerate(positions)}

    for brand in target_brands:
        hit = brand in ranked
        mentions.append(
            {
                "brand": brand,
                "is_target": True,
                "rank": ranked.get(brand),
                "sentiment": Sentiment.NEUTRAL if hit else Sentiment.ABSENT,
                "sentiment_score": 0.0,
                "evaluation": "文本匹配降级结果，未做语义分析" if hit else "回答中未提及",
                "evidence": "",
            }
        )
    return mentions


async def analyze_answer(
    session: AsyncSession,
    client: LLMClient,
    *,
    channel: str,
    question: str,
    answer: str,
    target_brands: list[str],
) -> tuple[list[dict[str, Any]], str]:
    """分析单条回答，返回（品牌提及列表，回答概要）。"""
    if not answer.strip():
        return fallback_scan("", target_brands), ""

    system_prompt, user_prompt = await _get_template(
        session, ANALYZE_TEMPLATE_NAME, (GEO_ANALYZE_SYSTEM, GEO_ANALYZE_USER)
    )
    bundle = render_prompt(
        system_prompt,
        user_prompt,
        {
            "target_brands": target_brands,
            "question": question,
            "channel": channel,
            # 回答过长会撑爆上下文，截断尾部影响不大
            "answer": answer[:12000],
        },
    )

    try:
        result = await client.chat(
            bundle.system_prompt, bundle.user_prompt, temperature=0.1
        )
        data = parse_json_loose(result.content)
    except Exception as exc:  # noqa: BLE001 分析失败不该让整个观测任务挂掉
        logger.warning(f"[{channel}] 回答分析失败，回落到文本匹配: {exc}")
        return fallback_scan(answer, target_brands), ""

    raw_brands = data.get("brands")
    if not isinstance(raw_brands, list) or not raw_brands:
        return fallback_scan(answer, target_brands), data.get("answer_summary", "")

    # 先把模型返回的简称对齐到目标品牌全称，再合并去重
    by_brand: dict[str, dict[str, Any]] = {}
    for item in raw_brands:
        if not isinstance(item, dict) or not item.get("brand"):
            continue
        brand = str(item["brand"]).strip()
        mapped = match_target_brand(brand, target_brands)
        canonical = mapped or brand
        is_target = mapped is not None
        rank = item.get("rank")
        sentiment = str(item.get("sentiment") or Sentiment.NEUTRAL)
        # 简称命中却被标 absent 时，纠正为至少中性提及
        if is_target and sentiment == Sentiment.ABSENT:
            if brand_mentioned_in_text(answer, canonical):
                sentiment = Sentiment.NEUTRAL
        record = {
            "brand": canonical,
            "is_target": is_target,
            "rank": int(rank) if isinstance(rank, (int, float)) else None,
            "sentiment": sentiment,
            "sentiment_score": float(item.get("sentiment_score") or 0.0),
            "evaluation": str(item.get("evaluation") or "").strip(),
            "evidence": str(item.get("evidence") or "").strip(),
        }
        if record["evaluation"] in ("回答中未提及",) and is_target:
            if brand_mentioned_in_text(answer, canonical):
                record["evaluation"] = (
                    f"回答中出现「{brand}」等指向「{canonical}」的表述"
                )
        prev = by_brand.get(canonical)
        if prev is None:
            by_brand[canonical] = record
        else:
            # 同品牌多条时，优先保留非 absent、有评价的一条
            prev_absent = prev.get("sentiment") == Sentiment.ABSENT
            cur_absent = record.get("sentiment") == Sentiment.ABSENT
            if prev_absent and not cur_absent:
                by_brand[canonical] = record
            elif not prev.get("evaluation") and record.get("evaluation"):
                by_brand[canonical] = record

    mentions: list[dict[str, Any]] = list(by_brand.values())

    # 模型漏标目标品牌时：文本里有简称则补录，否则才标未提及
    covered = {m["brand"].lower() for m in mentions if m.get("is_target")}
    for brand in target_brands:
        if brand.lower() in covered:
            continue
        if brand_mentioned_in_text(answer, brand):
            mentions.append(
                {
                    "brand": brand,
                    "is_target": True,
                    "rank": None,
                    "sentiment": Sentiment.NEUTRAL,
                    "sentiment_score": 0.0,
                    "evaluation": (
                        f"回答中出现「{brand_aliases(brand)[-1] if brand_aliases(brand) else brand}」"
                        f"等指向「{brand}」的表述，已按简称匹配补录"
                    ),
                    "evidence": "",
                }
            )
        else:
            mentions.append(
                {
                    "brand": brand,
                    "is_target": True,
                    "rank": None,
                    "sentiment": Sentiment.ABSENT,
                    "sentiment_score": 0.0,
                    "evaluation": "回答中未提及",
                    "evidence": "",
                }
            )

    return mentions, str(data.get("answer_summary") or "")

def aggregate(
    mentions: list[dict[str, Any]],
    *,
    target_brands: list[str],
    questions: list[str],
    channels: list[str],
    total_answers: int | None = None,
) -> list[GeoBrandSummary]:
    """把所有提及记录汇总成每个品牌的表现。"""
    by_brand: dict[str, list[dict[str, Any]]] = {}
    for item in mentions:
        by_brand.setdefault(item["brand"], []).append(item)

    total_cells = observation_cell_count(questions=questions, channels=channels)
    if total_cells <= 0 and total_answers:
        total_cells = total_answers

    target_lower = {b.lower() for b in target_brands}
    summaries: list[GeoBrandSummary] = []

    brand_names = list(dict.fromkeys([*target_brands, *by_brand.keys()]))

    for brand in brand_names:
        items = by_brand.get(brand, [])
        metrics = compute_brand_metrics(
            items,
            questions=questions,
            channels=channels,
            brand=brand,
        )
        hits = [i for i in items if i.get("sentiment") != Sentiment.ABSENT]
        ranks = [i["rank"] for i in items if isinstance(i.get("rank"), int)]

        sentiment_dist: dict[str, int] = {}
        for item in items:
            key = str(item.get("sentiment") or Sentiment.NEUTRAL)
            sentiment_dist[key] = sentiment_dist.get(key, 0) + 1

        rank_by_channel: dict[str, float | None] = {}
        channel_ranks: dict[str, list[int]] = {}
        for item in items:
            if isinstance(item.get("rank"), int):
                channel_ranks.setdefault(item["channel"], []).append(item["rank"])
        for ch, values in channel_ranks.items():
            rank_by_channel[ch] = round(mean(values), 2)

        scores = [float(i.get("sentiment_score") or 0.0) for i in hits]
        highlights = [
            i["evaluation"] for i in hits if i.get("evaluation")
        ][:5]

        summaries.append(
            GeoBrandSummary(
                brand=brand,
                is_target=brand.lower() in target_lower,
                mention_count=len(hits),
                total_answers=total_cells,
                mention_rate=float(metrics.get("mention_rate") or 0.0),
                best_rank=min(ranks) if ranks else None,
                avg_rank=round(mean(ranks), 2) if ranks else None,
                avg_score=metrics.get("avg_score"),
                sentiment_dist=sentiment_dist,
                avg_sentiment_score=round(mean(scores), 3) if scores else 0.0,
                rank_by_channel=rank_by_channel,
                highlights=highlights,
            )
        )

    summaries.sort(
        key=lambda s: (
            not s.is_target,
            -s.mention_count,
            -(s.avg_score or 0),
        )
    )
    return summaries


def build_brand_matrix(
    *,
    mentions: list[dict[str, Any]],
    answers: list[Any],
    target_brands: list[str],
    channels: list[str],
) -> list[GeoBrandMatrixRow]:
    """按「目标品牌 × AI 平台」汇总：排名、评价全文、引用链接。

    仅包含目标品牌；竞品只出现在品牌汇总里。
    """
    answer_by_id = {a.id: a for a in answers}
    target_lower = {b.lower() for b in target_brands}

    # brand -> channel -> cells data
    buckets: dict[str, dict[str, dict[str, Any]]] = {}
    brand_order: list[str] = []

    for mention in mentions:
        brand = str(mention.get("brand") or "").strip()
        channel = str(mention.get("channel") or "").strip()
        if not brand or not channel:
            continue
        # 矩阵只保留目标品牌
        if brand.lower() not in target_lower:
            continue
        if brand not in buckets:
            buckets[brand] = {}
            brand_order.append(brand)
        cell = buckets[brand].setdefault(
            channel,
            {
                "ranks": [],
                "evaluations": [],
                "answer_ids": [],
                "new_chat_flags": [],
            },
        )
        if isinstance(mention.get("rank"), int):
            cell["ranks"].append(mention["rank"])
        evaluation = str(mention.get("evaluation") or "").strip()
        if evaluation and evaluation not in cell["evaluations"]:
            cell["evaluations"].append(evaluation)

        answer_id = mention.get("answer_id")
        if isinstance(answer_id, int):
            cell["answer_ids"].append(answer_id)
            answer = answer_by_id.get(answer_id)
            if answer is not None:
                cell["new_chat_flags"].append(bool(getattr(answer, "new_chat_ok", True)))

    # 目标品牌即使没被提到也出一行
    for brand in target_brands:
        if brand not in buckets:
            buckets[brand] = {}
            if brand not in brand_order:
                brand_order.insert(0, brand)

    rows: list[GeoBrandMatrixRow] = []
    for brand in brand_order:
        by_channel: dict[str, GeoBrandChannelCell] = {}
        for channel in channels:
            data = buckets.get(brand, {}).get(channel)
            if not data:
                by_channel[channel] = GeoBrandChannelCell(channel=channel)
                continue

            answer_ids = sorted(set(data["answer_ids"]))
            citations: list[GeoCitation] = []
            seen_urls: set[str] = set()
            new_chat_ok = True
            for answer_id in answer_ids:
                answer = answer_by_id.get(answer_id)
                if answer is None:
                    continue
                if not getattr(answer, "new_chat_ok", True):
                    new_chat_ok = False
                for item in enrich_citations(getattr(answer, "citations", None)):
                    if item["url"] in seen_urls:
                        continue
                    seen_urls.add(item["url"])
                    citations.append(GeoCitation(**item))

            ranks = data["ranks"]
            evaluations = data["evaluations"]
            # 多问多次时保留全部评价全文，用空行拼接
            evaluation_full = "\n\n".join(evaluations) if evaluations else ""
            by_channel[channel] = GeoBrandChannelCell(
                channel=channel,
                rank=min(ranks) if ranks else None,
                evaluation=evaluation_full,
                evaluations=evaluations,
                citations=citations,
                new_chat_ok=new_chat_ok,
                answer_ids=answer_ids,
            )

        rows.append(
            GeoBrandMatrixRow(
                brand=brand,
                is_target=True,
                by_channel=by_channel,
            )
        )

    # 按目标品牌原始顺序
    order = {b.lower(): i for i, b in enumerate(target_brands)}
    rows.sort(key=lambda r: order.get(r.brand.lower(), 999))
    return rows


async def build_report(
    session: AsyncSession,
    *,
    task_id: int,
    mentions: list[dict[str, Any]],
    target_brands: list[str],
    channels: list[str],
    questions: list[str],
    total_answers: int,
    answers: list[Any] | None = None,
    llm_profile_id: int | None = None,
    user_id: int | None = None,
) -> GeoReport:
    summaries = aggregate(
        mentions,
        target_brands=target_brands,
        questions=questions,
        channels=channels,
        total_answers=total_answers,
    )
    answer_list = answers or []
    brand_matrix = build_brand_matrix(
        mentions=mentions,
        answers=answer_list,
        target_brands=target_brands,
        channels=channels,
    )
    new_chat_warnings = sum(
        1 for a in answer_list if not bool(getattr(a, "new_chat_ok", True))
    )

    channel_stats: dict[str, Any] = {}
    primary = target_brands[0] if target_brands else ""
    for ch in channels:
        ch_items = [
            m for m in mentions if m.get("channel") == ch and m["brand"] == primary
        ]
        ranks = [i["rank"] for i in ch_items if isinstance(i.get("rank"), int)]
        channel_stats[ch] = {
            "answers": len([m for m in mentions if m.get("channel") == ch]),
            "primary_mentioned": len(
                [i for i in ch_items if i.get("sentiment") != Sentiment.ABSENT]
            ),
            "primary_best_rank": min(ranks) if ranks else None,
            "primary_avg_rank": round(mean(ranks), 2) if ranks else None,
        }

    report = GeoReport(
        task_id=task_id,
        brands=summaries,
        brand_matrix=brand_matrix,
        channel_stats=channel_stats,
        new_chat_warnings=new_chat_warnings,
    )

    system_prompt, user_prompt = await _get_template(
        session, REPORT_TEMPLATE_NAME, (GEO_REPORT_SYSTEM, GEO_REPORT_USER)
    )
    stats_payload = {
        "brands": [s.model_dump() for s in summaries],
        "channel_stats": channel_stats,
    }
    bundle = render_prompt(
        system_prompt,
        user_prompt,
        {
            "target_brands": target_brands,
            "primary_brand": primary,
            "channels": channels,
            "questions": "\n".join(f"- {q}" for q in questions),
            "stats": json.dumps(stats_payload, ensure_ascii=False)[:12000],
        },
    )

    try:
        if user_id is None:
            raise ValueError("build_report 需要 user_id 以解析 LLM 配置")
        client = await build_client(session, llm_profile_id, user_id=user_id)
        try:
            result = await client.chat(
                bundle.system_prompt, bundle.user_prompt, temperature=0.3
            )
        finally:
            await client.close()
        data = parse_json_loose(result.content)
        report.conclusion = str(data.get("conclusion") or "")
        suggestions = data.get("suggestions")
        if isinstance(suggestions, list):
            report.suggestions = [str(s) for s in suggestions if s]
    except Exception as exc:  # noqa: BLE001 结论生成失败不影响统计数据
        logger.warning(f"GEO 报告结论生成失败: {exc}")
        report.conclusion = f"统计数据已生成，但结论撰写失败：{exc}"

    return report
