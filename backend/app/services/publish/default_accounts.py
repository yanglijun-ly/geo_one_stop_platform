"""预置发布账号（用户注册 / 启动同步时写入）。

密码落库前会加密。仅在该用户尚未配置对应平台账号时创建，不覆盖已有账号。

出于安全考虑，仓库内不附带任何真实账号口令；需要预置时在本地自行填写，切勿提交到公开仓库。
"""

from __future__ import annotations

from typing import Any

# platform, name, username, password(可空), remark
# 示例（勿提交真实凭据）：
# {
#     "platform": "zhihu",
#     "name": "知乎主号",
#     "username": "your_phone",
#     "password": "your_password",
#     "remark": "本地预置",
# }
DEFAULT_PUBLISH_ACCOUNTS: list[dict[str, Any]] = []
