"""加载 channels.yaml，并与数据库里的用户覆盖值合并。"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

CONFIG_PATH = Path(__file__).with_name("channels.yaml")


@dataclass
class ChannelSpec:
    """单个 AI 平台的抓取规则。"""

    channel: str
    name: str
    entry_url: str
    requires_login: bool = True
    logged_in_marker: str = ""
    login_marker: str = ""
    input: str = ""
    send_button: str = ""
    web_search_toggle: str = ""
    answer_blocks: str = ""
    generating_marker: str = ""
    citation_links: str = ""
    new_chat: str = ""
    ready_timeout_ms: int = 30000
    extra: dict[str, Any] = field(default_factory=dict)

    def merged(self, overrides: dict[str, Any] | None) -> ChannelSpec:
        """套用用户在配置中心填的覆盖值。空字符串视为"不覆盖"。"""
        if not overrides:
            return self
        data = {**self.__dict__}
        for key, value in overrides.items():
            if key in data and value not in (None, ""):
                data[key] = value
        return ChannelSpec(**data)


@lru_cache
def load_specs() -> dict[str, ChannelSpec]:
    if not CONFIG_PATH.exists():
        return {}
    raw = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}
    specs: dict[str, ChannelSpec] = {}
    known = set(ChannelSpec.__dataclass_fields__.keys())
    for channel, cfg in raw.items():
        cfg = cfg or {}
        specs[channel] = ChannelSpec(
            channel=channel,
            **{k: v for k, v in cfg.items() if k in known and k != "channel"},
            extra={k: v for k, v in cfg.items() if k not in known},
        )
    return specs


def get_spec(channel: str) -> ChannelSpec | None:
    return load_specs().get(channel)


def reload_specs() -> None:
    """改完 YAML 后热重载，不用重启服务。"""
    load_specs.cache_clear()
