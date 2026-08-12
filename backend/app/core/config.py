"""启动期配置。

业务配置（LLM 密钥、平台账号、GEO 通道开关）不放这里，
它们存在数据库 app_settings 表中，由前端「配置中心」维护。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
DATA_DIR = BACKEND_DIR / "data"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "GEO One-Stop Platform"
    # 公司公用机 / 局域网访问请用 0.0.0.0；仅本机调试可改回 127.0.0.1
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    app_debug: bool = True
    api_prefix: str = "/api/v1"

    cors_origins: list[str] = Field(
        default=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ]
    )
    # 允许局域网 Origin（10/172.16-31/192.168 + localhost），方便同事用 IP 访问
    cors_allow_lan: bool = True
    # 若已执行 frontend npm run build，由后端同端口托管静态页面（推荐局域网单入口）
    serve_frontend: bool = True

    database_url: str = "sqlite+aiosqlite:///./data/geo.db"

    max_concurrent_publish: int = 10
    max_concurrent_geo: int = 10
    max_concurrent_writer: int = 10
    # 兼容旧环境变量；未再作为统一池上限
    max_concurrent_tasks: int = 10
    task_timeout: int = 600

    secret_key: str = "change-me-to-a-random-32-byte-string"

    # 默认模型：仅作无配置时的运行时兜底，不在注册时写入密钥。
    # 同时认 DASHSCOPE_* 这组更直观的变量名。
    llm_base_url: str = Field(
        default="https://dashscope.aliyuncs.com/compatible-mode/v1",
        validation_alias=AliasChoices("LLM_BASE_URL", "DASHSCOPE_BASE_URL"),
    )
    llm_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("LLM_API_KEY", "DASHSCOPE_API_KEY"),
    )
    llm_model: str = Field(
        default="deepseek-v4-pro",
        validation_alias=AliasChoices("LLM_MODEL", "DASHSCOPE_MODEL"),
    )

    playwright_headless: bool = True
    browser_profile_dir: str = "./data/browser_profiles"

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        # 允许 .env 里写成逗号分隔的字符串
        if isinstance(v, str) and not v.strip().startswith("["):
            return [item.strip() for item in v.split(",") if item.strip()]
        return v

    @property
    def resolved_database_url(self) -> str:
        """把相对路径的 SQLite 地址锚定到 backend/ 目录，避免受启动 cwd 影响。"""
        prefix = "sqlite+aiosqlite:///./"
        if self.database_url.startswith(prefix):
            rel = self.database_url[len(prefix) :]
            return f"sqlite+aiosqlite:///{(BACKEND_DIR / rel).as_posix()}"
        return self.database_url

    @property
    def resolved_browser_profile_dir(self) -> Path:
        path = Path(self.browser_profile_dir)
        return path if path.is_absolute() else (BACKEND_DIR / path).resolve()


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    settings.resolved_browser_profile_dir.mkdir(parents=True, exist_ok=True)
    return settings


settings = get_settings()
