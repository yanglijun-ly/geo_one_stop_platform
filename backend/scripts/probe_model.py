"""临时探针：验证某个 OpenAI 兼容端点与模型是否可用。

用法：
    python scripts/probe_model.py [模型名 ...]

不传模型名时读 .env 里的默认模型。跑通说明配置中心里那套配置能正常出文。
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from openai import AsyncOpenAI  # noqa: E402

from app.core.config import settings  # noqa: E402


async def probe(model: str) -> bool:
    client = AsyncOpenAI(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key or "sk-placeholder",
        timeout=60,
        max_retries=0,
    )
    try:
        resp = await client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": "只回复两个字：正常"}],
            max_tokens=1024,
        )
        msg = resp.choices[0].message
        reasoning = getattr(msg, "reasoning_content", None)
        print(f"[OK]   {model}")
        print(f"       finish_reason = {resp.choices[0].finish_reason}")
        print(f"       content       = {msg.content!r}")
        print(f"       reasoning     = {(reasoning or '')[:120]!r}")
        print(f"       usage         = {resp.usage}")
        return True
    except Exception as exc:  # noqa: BLE001 探针就是要把原始错误打出来
        print(f"[FAIL] {model} -> {type(exc).__name__}: {str(exc)[:300]}")
        return False
    finally:
        await client.close()


async def main() -> None:
    models = sys.argv[1:] or [settings.llm_model]
    print(f"base_url = {settings.llm_base_url}")
    print(f"api_key  = {settings.llm_api_key[:8]}...{settings.llm_api_key[-4:]}")
    for model in models:
        await probe(model)


if __name__ == "__main__":
    asyncio.run(main())
