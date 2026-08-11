"""提示词渲染。

模板里用 {变量名} 做占位符。用 string.Formatter 的安全变体渲染，
遇到模板没提供的变量原样保留，避免 Markdown 里的花括号或漏填变量直接抛异常。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


@dataclass
class PromptBundle:
    system_prompt: str
    user_prompt: str
    used_variables: dict[str, Any]
    missing_variables: list[str]


def extract_variables(text: str) -> list[str]:
    """列出模板里用到的占位符，前端可据此提示用户填值。"""
    seen: list[str] = []
    for name in PLACEHOLDER_RE.findall(text or ""):
        if name not in seen:
            seen.append(name)
    return seen


def _fill(text: str, variables: dict[str, Any]) -> tuple[str, list[str]]:
    missing: list[str] = []

    def repl(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in variables:
            missing.append(name)
            return match.group(0)
        value = variables[name]
        if isinstance(value, (list, tuple, set)):
            return "、".join(str(v) for v in value)
        return "" if value is None else str(value)

    return PLACEHOLDER_RE.sub(repl, text or ""), missing


def render_prompt(
    system_prompt: str, user_prompt: str, variables: dict[str, Any] | None = None
) -> PromptBundle:
    variables = variables or {}
    rendered_system, missing_a = _fill(system_prompt, variables)
    rendered_user, missing_b = _fill(user_prompt, variables)
    return PromptBundle(
        system_prompt=rendered_system,
        user_prompt=rendered_user,
        used_variables=variables,
        missing_variables=sorted(set(missing_a + missing_b)),
    )
