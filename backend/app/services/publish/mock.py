"""Mock 投递。

各平台真实实现补齐前，统一走这里：模拟耗时、产出可点击的假链接、
把最终会提交的内容写进日志，方便先把前端流程和任务状态跑通。
"""

from __future__ import annotations

import asyncio
import random
from datetime import datetime, timezone

from app.services.publish.base import PublishContext, PublishResult


async def mock_publish(
    platform: str, name: str, ctx: PublishContext, *, min_delay: float = 1.0
) -> PublishResult:
    delay = min_delay + random.random() * 1.5
    await asyncio.sleep(delay)

    title = ctx.payload.get("title", ctx.title)
    content = ctx.payload.get("content", ctx.content)
    fake_id = f"{int(datetime.now(timezone.utc).timestamp())}{random.randint(100, 999)}"

    return PublishResult(
        success=True,
        url=f"https://example.com/{platform}/post/{fake_id}",
        detail={
            "mock": True,
            "platform": platform,
            "post_id": fake_id,
            "title": title,
            "content_length": len(content),
            "options": ctx.options,
            "payload_keys": sorted(ctx.payload.keys()),
        },
        message=f"[模拟发布] 已模拟投递到{name}，真实对接逻辑待补充",
        logs=[
            {"level": "info", "message": f"模拟耗时 {delay:.1f}s"},
            {"level": "info", "message": f"标题：{title}"},
            {"level": "info", "message": f"正文长度：{len(content)} 字符"},
            {
                "level": "warning",
                "message": f"{name} 尚未接入真实发布逻辑，本次为模拟结果",
            },
        ],
    )
