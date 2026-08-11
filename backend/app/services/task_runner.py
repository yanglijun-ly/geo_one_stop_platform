"""进程内异步任务运行器。

发文、GEO 观测、AI 生文各自独立限流：默认最高并发 10，超出后在信号量上排队，
依次拿到空闲槽位再执行。提交后立刻返回任务 ID（发文/GEO），前端轮询数据库状态。

单机够用；将来要多进程/分布式，把 submit 换成 Celery.delay 即可。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.core.config import settings
from app.core.logging import logger

KIND_PUBLISH = "publish"
KIND_GEO = "geo"
KIND_WRITER = "writer"


@dataclass
class TaskHandle:
    key: str
    kind: str
    task: asyncio.Task[Any]
    submitted_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class TaskRunner:
    def __init__(
        self,
        *,
        publish_concurrency: int,
        geo_concurrency: int,
        writer_concurrency: int,
        timeout: int,
    ) -> None:
        self._timeout = timeout
        self._limits = {
            KIND_PUBLISH: max(1, publish_concurrency),
            KIND_GEO: max(1, geo_concurrency),
            KIND_WRITER: max(1, writer_concurrency),
        }
        self._semaphores = {
            kind: asyncio.Semaphore(limit) for kind, limit in self._limits.items()
        }
        self._handles: dict[str, TaskHandle] = {}
        self._lock = asyncio.Lock()
        # 已提交、正在等槽或执行中的数量（按 kind）
        self._inflight: dict[str, int] = {k: 0 for k in self._limits}

    def _sem_for(self, kind: str) -> asyncio.Semaphore:
        if kind not in self._semaphores:
            # 未知类型归入发文池，避免失控开并发
            return self._semaphores[KIND_PUBLISH]
        return self._semaphores[kind]

    def limit_of(self, kind: str) -> int:
        return self._limits.get(kind, self._limits[KIND_PUBLISH])

    async def submit(
        self,
        key: str,
        kind: str,
        coro_factory: Callable[[], Awaitable[Any]],
        *,
        timeout: int | None = None,
    ) -> bool:
        """提交任务。同 key 的任务正在跑时直接跳过，避免重复投递。

        超过该 kind 并发上限时，任务仍会创建并进入排队，等信号量空闲后执行。
        """
        pool = kind if kind in self._semaphores else KIND_PUBLISH
        async with self._lock:
            existing = self._handles.get(key)
            if existing and not existing.task.done():
                logger.warning(f"任务 {key} 已在运行，忽略重复提交")
                return False

            async def _wrapper() -> None:
                sem = self._sem_for(pool)
                try:
                    if self._inflight.get(pool, 0) > self._limits[pool]:
                        logger.info(
                            f"任务排队等待空闲槽 key={key} kind={pool} "
                            f"inflight={self._inflight[pool]}/{self._limits[pool]}"
                        )
                    async with sem:
                        logger.info(f"任务开始执行 key={key} kind={pool}")
                        try:
                            await asyncio.wait_for(
                                coro_factory(), timeout=timeout or self._timeout
                            )
                        except asyncio.TimeoutError:
                            logger.error(f"任务 {key} 执行超时")
                        except asyncio.CancelledError:
                            logger.warning(f"任务 {key} 被取消")
                            raise
                        except Exception as exc:  # noqa: BLE001
                            logger.exception(f"任务 {key} 异常退出: {exc}")
                finally:
                    async with self._lock:
                        self._handles.pop(key, None)
                        self._inflight[pool] = max(
                            0, self._inflight.get(pool, 1) - 1
                        )

            self._inflight[pool] = self._inflight.get(pool, 0) + 1
            task = asyncio.create_task(_wrapper(), name=key)
            self._handles[key] = TaskHandle(key=key, kind=pool, task=task)
            logger.info(
                f"任务已入队 key={key} kind={pool} "
                f"inflight={self._inflight[pool]}/{self._limits[pool]}"
            )
            return True

    @asynccontextmanager
    async def slot(self, kind: str) -> AsyncIterator[None]:
        """给同步 HTTP 业务（如 AI 生文）占用一个并发槽；满员时在此排队。"""
        pool = kind if kind in self._semaphores else KIND_WRITER
        async with self._lock:
            self._inflight[pool] = self._inflight.get(pool, 0) + 1
            queued = self._inflight[pool] > self._limits[pool]
        if queued:
            logger.info(
                f"业务排队等待空闲槽 kind={pool} "
                f"inflight={self._inflight[pool]}/{self._limits[pool]}"
            )
        try:
            async with self._sem_for(pool):
                logger.info(f"业务占用执行槽 kind={pool}")
                yield
        finally:
            async with self._lock:
                self._inflight[pool] = max(0, self._inflight.get(pool, 1) - 1)

    def is_running(self, key: str) -> bool:
        handle = self._handles.get(key)
        return bool(handle and not handle.task.done())

    def cancel(self, key: str) -> bool:
        handle = self._handles.get(key)
        if handle and not handle.task.done():
            handle.task.cancel()
            return True
        return False

    def running_keys(self) -> list[str]:
        return [k for k, h in self._handles.items() if not h.task.done()]

    def stats(self) -> dict[str, Any]:
        running_by_kind: dict[str, int] = {k: 0 for k in self._limits}
        for handle in self._handles.values():
            if not handle.task.done():
                running_by_kind[handle.kind] = running_by_kind.get(handle.kind, 0) + 1
        return {
            "limits": dict(self._limits),
            "inflight": dict(self._inflight),
            "queued_or_running": running_by_kind,
            "running_keys": self.running_keys(),
        }

    async def shutdown(self) -> None:
        handles = list(self._handles.values())
        for handle in handles:
            handle.task.cancel()
        if handles:
            await asyncio.gather(
                *(h.task for h in handles), return_exceptions=True
            )
        self._handles.clear()
        self._inflight = {k: 0 for k in self._limits}


runner = TaskRunner(
    publish_concurrency=settings.max_concurrent_publish,
    geo_concurrency=settings.max_concurrent_geo,
    writer_concurrency=settings.max_concurrent_writer,
    timeout=settings.task_timeout,
)
