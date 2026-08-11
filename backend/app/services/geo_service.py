"""GEO 观测任务编排。

一次任务 = len(questions) × len(channels) 次抓取。
同一通道的 profile 目录不能并发打开，所以按通道分组串行、通道之间并行。
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import session_scope
from app.core.exceptions import AppError, NotFoundError
from app.core.logging import logger
from app.models.enums import TaskStatus
from app.models.geo import GeoAnswer, GeoBrandMention, GeoTask, GeoTaskRun
from app.models.setting import GeoChannelAccount
from app.schemas.geo import GeoTaskBatchResult, GeoTaskCreate, GeoOwnCitationSummary
from app.services import setting_service
from app.services.browser import has_profile, persistent_page, safe_key
from app.services.geo import build_channel
from app.services.geo.analyzer import analyze_answer, build_report
from app.services.geo.config import get_spec
from app.services.geo_analytics import save_task_run
from app.services.geo.citations import enrich_citations, enrich_citations_with_llm
from app.services.llm import build_client
from app.services.published_link_service import (
    enrich_citations_with_published_links,
    load_user_link_index,
    merge_citation_summaries,
)
from app.services.task_runner import runner


async def _channel_overrides(
    session: AsyncSession, *, user_id: int
) -> dict[str, dict[str, Any]]:
    result = await session.execute(
        select(GeoChannelAccount).where(GeoChannelAccount.user_id == user_id)
    )
    return {row.channel: dict(row.overrides or {}) for row in result.scalars().all()}


def _profile_key(user_id: int, channel: str) -> str:
    return safe_key("u", user_id, channel)


async def create_task(
    session: AsyncSession, payload: GeoTaskCreate, *, user_id: int
) -> GeoTask:
    task = GeoTask(
        user_id=user_id,
        name=payload.name or f"观测-{datetime.now().strftime('%m%d %H:%M')}",
        questions=payload.questions,
        channels=[c.value for c in payload.channels],
        target_brands=payload.target_brands,
        status=TaskStatus.PENDING,
    )
    session.add(task)
    await session.commit()
    await session.refresh(task)

    if payload.run_now:
        await runner.submit(
            key=f"geo:{task.id}",
            kind="geo",
            coro_factory=lambda tid=task.id: execute_task(tid),
            # 抓取是分钟级的，给足超时：每个问题最多 5 分钟
            timeout=max(600, len(task.questions) * len(task.channels) * 300),
        )
    return task


async def _collect_one(
    channel: str,
    question: str,
    overrides: dict[str, Any],
    runtime: Any,
    *,
    profile_key: str,
) -> dict[str, Any]:
    """抓取单个「通道 × 问题」，返回可直接落库的字典。"""
    worker = build_channel(channel, overrides, profile_key=profile_key)
    result = await worker.ask(
        question,
        headless=runtime.headless,
        timeout_s=runtime.answer_timeout,
        idle_settle_ms=runtime.idle_settle_ms,
        enable_web_search=runtime.enable_web_search,
        screenshot_on_error=runtime.screenshot_on_error,
        slow_mo_ms=runtime.slow_mo_ms,
    )
    return {
        "channel": channel,
        "question": question,
        "status": TaskStatus.SUCCESS if result.success else TaskStatus.FAILED,
        "answer_text": result.answer,
        "citations": enrich_citations(result.citations),
        "error_message": result.error,
        "latency_ms": result.latency_ms,
        "screenshot_path": result.screenshot,
        "new_chat_ok": bool(result.new_chat_ok),
    }


async def execute_task(task_id: int) -> None:
    try:
        await _execute_task_body(task_id)
    except asyncio.CancelledError:
        logger.warning(f"GEO 任务 {task_id} 被取消")
        await _mark_task_cancelled(task_id)
        raise


async def _mark_task_cancelled(task_id: int) -> None:
    async with session_scope() as session:
        task = await session.get(GeoTask, task_id)
        if task is None or task.status != TaskStatus.RUNNING:
            return
        task.status = TaskStatus.CANCELLED
        task.error_message = "任务已取消"
        task.finished_at = datetime.now(timezone.utc)


async def _execute_task_body(task_id: int) -> None:
    async with session_scope() as session:
        task = await session.get(GeoTask, task_id)
        if task is None:
            logger.error(f"GEO 任务 {task_id} 不存在")
            return

        user_id = task.user_id
        if user_id is None:
            logger.error(f"GEO 任务 {task_id} 缺少 user_id，无法执行")
            task.status = TaskStatus.FAILED
            task.error_message = "任务缺少所属用户"
            await session.commit()
            return

        task.status = TaskStatus.RUNNING
        task.started_at = datetime.now(timezone.utc)
        task.progress = 0
        task.error_message = ""
        await session.commit()

        questions: list[str] = list(task.questions or [])
        channels: list[str] = list(task.channels or [])
        target_brands: list[str] = list(task.target_brands or [])
        total = max(len(questions) * len(channels), 1)

        runtime = await setting_service.get_geo_runtime(session, user_id=user_id)
        overrides_map = await _channel_overrides(session, user_id=user_id)
        semaphore = asyncio.Semaphore(runtime.concurrency)
        done = 0

        async def run_channel(channel: str) -> list[dict[str, Any]]:
            """同一通道的问题必须串行——共用一个浏览器 profile。"""
            nonlocal done
            collected: list[dict[str, Any]] = []
            pkey = _profile_key(user_id, channel)
            async with semaphore:
                for question in questions:
                    try:
                        collected.append(
                            await _collect_one(
                                channel,
                                question,
                                overrides_map.get(channel, {}),
                                runtime,
                                profile_key=pkey,
                            )
                        )
                    except Exception as exc:  # noqa: BLE001 单点失败不拖垮整批
                        logger.exception(f"[{channel}] 抓取异常: {exc}")
                        collected.append(
                            {
                                "channel": channel,
                                "question": question,
                                "status": TaskStatus.FAILED,
                                "answer_text": "",
                                "citations": [],
                                "error_message": str(exc),
                                "latency_ms": 0,
                                "screenshot_path": "",
                                "new_chat_ok": False,
                            }
                        )
                    done += 1
            return collected

        try:
            grouped = await asyncio.gather(*(run_channel(c) for c in channels))
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"GEO 任务 {task_id} 抓取阶段失败: {exc}")
            task.status = TaskStatus.FAILED
            task.error_message = str(exc)
            task.finished_at = datetime.now(timezone.utc)
            await session.commit()
            return

        records = [item for group in grouped for item in group]
        task.progress = 60
        await session.commit()

        if await session.get(GeoTask, task_id) is None:
            logger.info(f"GEO 任务 {task_id} 已删除，中止后续处理")
            return
        task = await session.get(GeoTask, task_id)
        if task is None:
            return

        link_index = await load_user_link_index(session, user_id=user_id)

        # ---- 落库原始回答 ----
        answers: list[GeoAnswer] = []
        for record in records:
            record = {**record, "citations": enrich_citations(record.get("citations"))}
            answer = GeoAnswer(task_id=task.id, **record)
            session.add(answer)
            answers.append(answer)
        await session.flush()

        # ---- 逐条分析 ----
        all_mentions: list[dict[str, Any]] = []
        success_answers = [a for a in answers if a.status == TaskStatus.SUCCESS]

        if success_answers:
            runtime = await setting_service.get_geo_runtime(session, user_id=user_id)
            llm_profile_id = runtime.llm_profile_id
            try:
                client = await build_client(
                    session, llm_profile_id, user_id=user_id
                )
            except Exception as exc:  # noqa: BLE001 没配 LLM 也要留下原始回答
                logger.warning(f"GEO 任务 {task_id} 无法构建 LLM 客户端: {exc}")
                client = None

            if client is not None:
                try:
                    # 全任务未知引用合并判断一次，再写回各回答
                    all_unknown: list[dict] = []
                    for answer in success_answers:
                        all_unknown.extend(answer.citations or [])
                    judged = await enrich_citations_with_llm(client, all_unknown)
                    by_url = {c["url"]: c.get("source_platform") or "未知" for c in judged}
                    for answer in success_answers:
                        enriched = enrich_citations(answer.citations)
                        for item in enriched:
                            if item.get("source_platform") == "未知":
                                item["source_platform"] = by_url.get(
                                    item["url"], "未知"
                                )
                        answer.citations = enriched

                    for answer in success_answers:
                        mentions, _ = await analyze_answer(
                            session,
                            client,
                            channel=answer.channel,
                            question=answer.question,
                            answer=answer.answer_text,
                            target_brands=target_brands,
                        )
                        for mention in mentions:
                            record = {
                                **mention,
                                "channel": answer.channel,
                                "question": answer.question,
                                "answer_id": answer.id,
                            }
                            all_mentions.append(record)
                            session.add(
                                GeoBrandMention(
                                    task_id=task.id,
                                    answer_id=answer.id,
                                    channel=answer.channel,
                                    question=answer.question,
                                    brand=mention["brand"],
                                    is_target=mention["is_target"],
                                    rank=mention.get("rank"),
                                    sentiment=mention.get("sentiment", "absent"),
                                    sentiment_score=mention.get("sentiment_score", 0.0),
                                    evaluation=mention.get("evaluation", ""),
                                    evidence=mention.get("evidence", ""),
                                )
                            )
                finally:
                    await client.close()

        # ---- 与已发文章链接匹配 ----
        citation_summaries: list[dict[str, Any]] = []
        for answer in answers:
            if answer.status != TaskStatus.SUCCESS:
                continue
            enriched_cites, cite_summary = enrich_citations_with_published_links(
                answer.citations,
                link_index,
            )
            for item in enriched_cites:
                item["channel"] = answer.channel
            answer.citations = enriched_cites
            citation_summaries.append(cite_summary)

        task.progress = 85
        await session.flush()

        # ---- 汇总报告 ----
        runtime = await setting_service.get_geo_runtime(session, user_id=user_id)
        report = await build_report(
            session,
            task_id=task.id,
            mentions=all_mentions,
            target_brands=target_brands,
            channels=channels,
            questions=questions,
            total_answers=len(success_answers),
            answers=answers,
            llm_profile_id=runtime.llm_profile_id,
            user_id=user_id,
        )
        report.generated_at = datetime.now(timezone.utc)
        own_citation_summary = merge_citation_summaries(citation_summaries)
        report.own_citation_summary = GeoOwnCitationSummary.model_validate(
            own_citation_summary
        )

        failed = [a for a in answers if a.status == TaskStatus.FAILED]
        new_chat_warn = [a for a in answers if not a.new_chat_ok]
        task.report = report.model_dump(mode="json")
        task.progress = 100
        task.finished_at = datetime.now(timezone.utc)
        task.status = (
            TaskStatus.FAILED if len(failed) == len(answers) else TaskStatus.SUCCESS
        )
        messages: list[str] = []
        if failed:
            messages.append(
                f"{len(failed)}/{len(answers)} 次抓取失败："
                + "；".join(f"{a.channel}-{a.error_message[:60]}" for a in failed[:3])
            )
        if new_chat_warn:
            messages.append(
                f"{len(new_chat_warn)} 次未能开启新对话，结果可能受旧会话影响"
                "（详情里已标红提示）"
            )
        task.error_message = "；".join(messages)
        # 写入本次运行快照，供看板历史折线使用
        mention_rows = (
            await session.execute(
                select(GeoBrandMention).where(GeoBrandMention.task_id == task.id)
            )
        ).scalars().all()
        await save_task_run(session, task, mentions=list(mention_rows))
        await session.commit()
        logger.info(f"GEO 任务 {task_id} 完成 status={task.status}")


async def get_owned_task(
    session: AsyncSession, task_id: int, *, user_id: int
) -> GeoTask:
    task = await session.get(GeoTask, task_id)
    if task is None or task.user_id != user_id:
        raise NotFoundError(f"GEO 任务 {task_id} 不存在")
    return task


async def delete_task(session: AsyncSession, task_id: int, *, user_id: int) -> None:
    task = await get_owned_task(session, task_id, user_id=user_id)
    runner.cancel(f"geo:{task_id}")
    for model in (GeoBrandMention, GeoAnswer, GeoTaskRun):
        await session.execute(delete(model).where(model.task_id == task_id))
    await session.delete(task)
    await session.commit()


async def rerun_task(
    session: AsyncSession, task_id: int, *, user_id: int
) -> GeoTask:
    task = await get_owned_task(session, task_id, user_id=user_id)

    # 重跑前清掉旧抓取数据，避免统计口径重复（历史快照已在 geo_task_runs）
    for model in (GeoBrandMention, GeoAnswer):
        result = await session.execute(select(model).where(model.task_id == task_id))
        for row in result.scalars().all():
            await session.delete(row)

    task.status = TaskStatus.PENDING
    task.progress = 0
    task.report = {}
    task.error_message = ""
    await session.commit()
    await session.refresh(task)

    await runner.submit(
        key=f"geo:{task.id}",
        kind="geo",
        coro_factory=lambda tid=task.id: execute_task(tid),
        timeout=max(600, len(task.questions) * len(task.channels) * 300),
    )
    return task


async def batch_rerun_tasks(
    session: AsyncSession, task_ids: list[int], *, user_id: int
) -> GeoTaskBatchResult:
    ok = 0
    failed = 0
    for task_id in task_ids:
        try:
            await rerun_task(session, task_id, user_id=user_id)
            ok += 1
        except Exception as exc:  # noqa: BLE001
            failed += 1
            logger.warning(f"批量重跑任务 {task_id} 失败: {exc}")
    return GeoTaskBatchResult(
        ok=ok, failed=failed, message=f"已重跑 {ok} 个，失败 {failed} 个"
    )


async def batch_delete_tasks(
    session: AsyncSession, task_ids: list[int], *, user_id: int
) -> GeoTaskBatchResult:
    ok = 0
    failed = 0
    for task_id in task_ids:
        try:
            await delete_task(session, task_id, user_id=user_id)
            ok += 1
        except Exception as exc:  # noqa: BLE001
            failed += 1
            logger.warning(f"批量删除任务 {task_id} 失败: {exc}")
    return GeoTaskBatchResult(
        ok=ok, failed=failed, message=f"已删除 {ok} 个，失败 {failed} 个"
    )


async def open_answer_in_browser(
    session: AsyncSession, answer_id: int, *, user_id: int
) -> str:
    """用 GEO 通道登录浏览器（有头）打开该平台聊天页，便于查看原始对话。"""
    answer = await session.get(GeoAnswer, answer_id)
    if answer is None:
        raise NotFoundError(f"回答 {answer_id} 不存在")
    task = await get_owned_task(session, answer.task_id, user_id=user_id)

    spec = get_spec(answer.channel)
    if spec is None:
        raise AppError(f"未知 GEO 通道：{answer.channel}")

    profile_key = _profile_key(user_id, answer.channel)
    if not has_profile(profile_key):
        raise AppError(
            f"「{spec.name}」尚未登录 GEO 浏览器，请先到「配置中心 → GEO 通道」完成登录"
        )

    entry_url = (spec.entry_url or "").strip()
    if not entry_url.startswith(("http://", "https://")):
        raise AppError(f"「{spec.name}」未配置有效的聊天页地址")

    async def _hold() -> None:
        try:
            async with persistent_page(profile_key, headless=False) as (context, page):
                await page.goto(entry_url, wait_until="domcontentloaded", timeout=60_000)
                closed = asyncio.Event()

                def _on_close() -> None:
                    closed.set()

                context.on("close", lambda _=None: _on_close())
                try:
                    await asyncio.wait_for(closed.wait(), timeout=7200)
                except TimeoutError:
                    logger.info(f"[{profile_key}] GEO 浏览窗口已达最长等待，自动关闭")
        except Exception as exc:  # noqa: BLE001
            logger.exception(
                f"[{profile_key}] 打开 GEO 平台页失败 task={task.id} answer={answer_id}: {exc}"
            )

    asyncio.create_task(_hold())
    question_hint = (answer.question or "").strip()
    if len(question_hint) > 40:
        question_hint = f"{question_hint[:40]}…"
    hint = f"（问题：{question_hint}）" if question_hint else ""
    return (
        f"已在「{spec.name}」的 GEO 登录浏览器中打开聊天页{hint}，"
        "请在历史对话中查找本次观测的回答"
    )