"""GEO 通道注册表。

默认所有通道都用 WebChatChannel + YAML 配置驱动。
某个平台的交互确实特殊时，写个子类在 _CUSTOM 里登记即可。
"""

from __future__ import annotations

from app.core.exceptions import NotFoundError
from app.services.geo.base import WebChatChannel
from app.services.geo.config import ChannelSpec, get_spec, load_specs

# channel -> 自定义实现类，例：{"deepseek": DeepSeekChannel}
_CUSTOM: dict[str, type[WebChatChannel]] = {}


def build_channel(
    channel: str,
    overrides: dict | None = None,
    *,
    profile_key: str | None = None,
) -> WebChatChannel:
    spec: ChannelSpec | None = get_spec(channel)
    if spec is None:
        raise NotFoundError(
            f"未配置的 GEO 通道：{channel}，请检查 channels.yaml"
        )
    cls = _CUSTOM.get(channel, WebChatChannel)
    return cls(spec.merged(overrides), profile_key=profile_key)


def all_specs() -> list[ChannelSpec]:
    return list(load_specs().values())
