"""发布器注册表。新增平台只需在 _PUBLISHERS 里加一行。"""

from __future__ import annotations

from app.core.exceptions import NotFoundError
from app.services.publish.baijiahao import BaijiahaoPublisher
from app.services.publish.base import Publisher
from app.services.publish.bilibili import BilibiliPublisher
from app.services.publish.netease import NeteasePublisher
from app.services.publish.sohu import SohuPublisher
from app.services.publish.taptap import TapTapPublisher
from app.services.publish.toutiao import ToutiaoPublisher
from app.services.publish.yidian import YidianPublisher
from app.services.publish.zhihu import ZhihuPublisher

_PUBLISHERS: dict[str, Publisher] = {
    p.platform: p
    for p in (
        NeteasePublisher(),
        ToutiaoPublisher(),
        SohuPublisher(),
        TapTapPublisher(),
        BaijiahaoPublisher(),
        BilibiliPublisher(),
        ZhihuPublisher(),
        YidianPublisher(),
    )
}


def get_publisher(platform: str) -> Publisher:
    publisher = _PUBLISHERS.get(platform)
    if publisher is None:
        raise NotFoundError(f"未支持的发布平台：{platform}")
    return publisher


def all_publishers() -> list[Publisher]:
    return list(_PUBLISHERS.values())
