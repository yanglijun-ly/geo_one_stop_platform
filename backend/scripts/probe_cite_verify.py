"""Verify citation extraction after fix."""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.geo.config import reload_specs
from app.services.geo.registry import build_channel

QUESTION = "游戏账号交易平台有哪些？请列举并引用来源。"


async def one(channel: str) -> None:
    reload_specs()
    ch = build_channel(channel, profile_key=f"u_5_{channel}")
    result = await ch.ask(QUESTION, headless=True, timeout_s=120, idle_settle_ms=4000)
    print(f"\n=== {channel} success={result.success} cites={len(result.citations)} ===")
    for c in result.citations[:8]:
        print(c)


async def main() -> None:
    for ch in ("doubao", "yuanbao", "tongyi"):
        await one(ch)


if __name__ == "__main__":
    asyncio.run(main())
