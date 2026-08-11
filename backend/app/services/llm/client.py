"""OpenAI 兼容协议的统一 LLM 客户端。

所有走 /v1/chat/completions 的服务商（百炼、DeepSeek、Kimi、通义、豆包方舟、
智谱、硅基流动、本地 Ollama / vLLM）都用这一个实现，
换厂商只改配置中心里的 base_url / api_key / model。

对推理模型（deepseek-v4-pro、deepseek-r1、QwQ 等）做了额外处理：
这类模型会先吐一段思维链 reasoning_content，再吐正文 content。
思维链同样消耗 max_tokens，配额给小了会出现"正文为空"的怪现象，
所以这里把两路内容分开返回，并在被截断时给出可操作的报错。
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal

from openai import APIError, AsyncOpenAI, AuthenticationError, RateLimitError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConfigError, LLMError
from app.core.logging import logger
from app.schemas.setting import LLMConfig
from app.services import setting_service


@dataclass
class ChatResult:
    content: str
    model: str
    reasoning: str = ""
    finish_reason: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    latency_ms: int = 0

    @property
    def truncated(self) -> bool:
        return self.finish_reason == "length"


@dataclass
class StreamChunk:
    """流式输出的一小段。kind 用来区分思维链和正文。"""

    kind: Literal["reasoning", "content"]
    text: str


class LLMClient:
    def __init__(self, config: LLMConfig) -> None:
        if not config.base_url:
            raise ConfigError("尚未配置模型的 base_url，请先到「配置中心 → 模型配置」填写")
        if not config.model:
            raise ConfigError("尚未指定模型名称，请先到「配置中心 → 模型配置」填写")
        self.config = config
        self._client = AsyncOpenAI(
            base_url=config.base_url.rstrip("/"),
            # 部分本地网关不校验 key，但 SDK 要求非空
            api_key=config.api_key or "sk-placeholder",
            timeout=config.timeout,
            max_retries=config.max_retries,
            default_headers=config.extra_headers or None,
        )

    @staticmethod
    def _messages(system_prompt: str, user_prompt: str) -> list[dict[str, str]]:
        messages: list[dict[str, str]] = []
        if system_prompt.strip():
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": user_prompt})
        return messages

    def _wrap_error(self, exc: Exception) -> LLMError:
        if isinstance(exc, AuthenticationError):
            return LLMError("LLM 鉴权失败，请检查 API Key", str(exc))
        if isinstance(exc, RateLimitError):
            return LLMError("LLM 触发限流，请稍后重试或降低并发", str(exc))
        if isinstance(exc, APIError):
            return LLMError(f"LLM 接口返回错误：{exc.message}", str(exc))
        return LLMError(f"LLM 调用失败：{exc}", str(exc))

    async def chat(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: dict[str, Any] | None = None,
    ) -> ChatResult:
        started = time.perf_counter()
        target_model = model or self.config.model
        try:
            kwargs: dict[str, Any] = {
                "model": target_model,
                "messages": self._messages(system_prompt, user_prompt),
                "temperature": (
                    self.config.temperature if temperature is None else temperature
                ),
                "max_tokens": max_tokens or self.config.max_tokens,
            }
            if response_format:
                kwargs["response_format"] = response_format
            resp = await self._client.chat.completions.create(**kwargs)
        except Exception as exc:  # noqa: BLE001 统一转成业务异常
            logger.error(f"LLM chat 失败 model={target_model}: {exc}")
            raise self._wrap_error(exc) from exc

        choice = resp.choices[0]
        usage = resp.usage
        details = getattr(usage, "completion_tokens_details", None)

        result = ChatResult(
            content=(choice.message.content or "").strip(),
            model=target_model,
            reasoning=(getattr(choice.message, "reasoning_content", "") or "").strip(),
            finish_reason=choice.finish_reason or "",
            prompt_tokens=getattr(usage, "prompt_tokens", 0) or 0,
            completion_tokens=getattr(usage, "completion_tokens", 0) or 0,
            reasoning_tokens=getattr(details, "reasoning_tokens", 0) or 0,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

        if not result.content:
            if result.reasoning:
                raise LLMError(
                    f"模型 {target_model} 只输出了思维链没有正文，"
                    f"通常是 max_tokens 太小（本次思考就用掉 {result.reasoning_tokens} tokens）。"
                    "请调大「最大生成长度」后重试。",
                    result.reasoning[:500],
                )
            raise LLMError(f"模型 {target_model} 返回了空内容", result.finish_reason)

        if result.truncated:
            logger.warning(
                f"模型 {target_model} 输出被 max_tokens 截断，"
                f"completion_tokens={result.completion_tokens}"
            )
        return result

    async def stream(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> AsyncIterator[StreamChunk]:
        """逐 token 产出，供 SSE 边生成边显示。

        推理模型会先流式吐思维链再吐正文，两者分开标记，
        前端可以把思考过程单独展示，避免思考阶段界面看起来像卡死。
        """
        target_model = model or self.config.model
        try:
            stream = await self._client.chat.completions.create(
                model=target_model,
                messages=self._messages(system_prompt, user_prompt),
                temperature=(
                    self.config.temperature if temperature is None else temperature
                ),
                max_tokens=max_tokens or self.config.max_tokens,
                stream=True,
            )
            async for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if not delta:
                    continue
                reasoning = getattr(delta, "reasoning_content", None)
                if reasoning:
                    yield StreamChunk("reasoning", reasoning)
                if delta.content:
                    yield StreamChunk("content", delta.content)
        except Exception as exc:  # noqa: BLE001
            logger.error(f"LLM stream 失败 model={target_model}: {exc}")
            raise self._wrap_error(exc) from exc

    async def close(self) -> None:
        await self._client.close()


async def build_client(
    session: AsyncSession,
    profile_id: int | None = None,
    *,
    user_id: int,
) -> LLMClient:
    """构造客户端。profile_id 为空时用该用户的默认模型配置。"""
    config = await setting_service.resolve_llm_config(
        session, profile_id, user_id=user_id, reveal=True
    )
    return LLMClient(config)
