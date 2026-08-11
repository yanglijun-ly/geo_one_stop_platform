"""SQLAlchemy 2.0 异步引擎与会话。"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import settings

engine = create_async_engine(
    settings.resolved_database_url,
    echo=False,
    future=True,
    # SQLite 默认禁止跨线程共享连接，异步驱动下需要放开
    connect_args={"check_same_thread": False}
    if settings.resolved_database_url.startswith("sqlite")
    else {},
)

SessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI 依赖注入用的会话。"""
    async with SessionLocal() as session:
        yield session


@asynccontextmanager
async def session_scope() -> AsyncGenerator[AsyncSession, None]:
    """后台任务用的会话：脱离请求生命周期，自行管理提交与回滚。"""
    async with SessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def init_db() -> None:
    """建表。骨架阶段直接 create_all；缺列时补 ALTER，避免每次都清库。"""
    from app.models.base import Base
    from app import models  # noqa: F401  确保所有模型完成注册

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if settings.resolved_database_url.startswith("sqlite"):
            await _ensure_sqlite_columns(conn)


async def _table_columns(conn, table: str) -> set[str]:
    from sqlalchemy import text

    result = await conn.execute(text(f"PRAGMA table_info({table})"))
    return {row[1] for row in result.fetchall()}


async def _table_exists(conn, table: str) -> bool:
    from sqlalchemy import text

    result = await conn.execute(
        text("SELECT name FROM sqlite_master WHERE type='table' AND name=:n"),
        {"n": table},
    )
    return result.fetchone() is not None


async def _index_list(conn, table: str) -> list[dict]:
    from sqlalchemy import text

    result = await conn.execute(text(f"PRAGMA index_list({table})"))
    # seq, name, unique, origin, partial
    return [
        {"name": row[1], "unique": bool(row[2]), "origin": row[3]}
        for row in result.fetchall()
    ]


async def _index_columns(conn, index_name: str) -> list[str]:
    from sqlalchemy import text

    result = await conn.execute(text(f"PRAGMA index_info({index_name})"))
    # seqno, cid, name
    rows = sorted(result.fetchall(), key=lambda r: r[0])
    return [row[2] for row in rows]


async def _ensure_user_id_column(conn, table: str) -> None:
    from sqlalchemy import text

    if not await _table_exists(conn, table):
        return
    columns = await _table_columns(conn, table)
    if "user_id" not in columns:
        await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN user_id INTEGER"))


async def _has_legacy_single_unique(conn, table: str, column: str) -> bool:
    """检测是否仍存在仅约束单列的 UNIQUE（旧单租户 schema）。"""
    for idx in await _index_list(conn, table):
        if not idx["unique"]:
            continue
        cols = await _index_columns(conn, idx["name"])
        if cols == [column]:
            return True
    return False


async def _rebuild_geo_channel_accounts(conn) -> None:
    """重建 geo_channel_accounts：UNIQUE(channel) → UNIQUE(user_id, channel)。

    SQLite 无法直接改 UNIQUE 约束；旧 UNIQUE(channel) 索引名可能残留。
    """
    from sqlalchemy import text

    await conn.execute(text("ALTER TABLE geo_channel_accounts RENAME TO geo_channel_accounts_old"))
    await conn.execute(
        text(
            """
            CREATE TABLE geo_channel_accounts (
                id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                channel VARCHAR(32) NOT NULL,
                display_name VARCHAR(128) NOT NULL DEFAULT '',
                enabled BOOLEAN NOT NULL DEFAULT 1,
                overrides JSON NOT NULL DEFAULT '{}',
                profile_dir VARCHAR(1024) NOT NULL DEFAULT '',
                logged_in BOOLEAN NOT NULL DEFAULT 0,
                last_checked_at DATETIME,
                last_error TEXT NOT NULL DEFAULT '',
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL,
                CONSTRAINT ux_geo_channel_user_channel UNIQUE (user_id, channel)
            )
            """
        )
    )
    await conn.execute(
        text(
            """
            INSERT INTO geo_channel_accounts (
                id, user_id, channel, display_name, enabled, overrides,
                profile_dir, logged_in, last_checked_at, last_error,
                created_at, updated_at
            )
            SELECT
                id, user_id, channel, display_name, enabled, overrides,
                profile_dir, logged_in, last_checked_at, last_error,
                created_at, updated_at
            FROM geo_channel_accounts_old
            """
        )
    )
    await conn.execute(text("DROP TABLE geo_channel_accounts_old"))
    await conn.execute(
        text("CREATE INDEX IF NOT EXISTS ix_geo_channel_accounts_user_id ON geo_channel_accounts (user_id)")
    )
    await conn.execute(
        text("CREATE INDEX IF NOT EXISTS ix_geo_channel_accounts_channel ON geo_channel_accounts (channel)")
    )


async def _rebuild_app_settings(conn) -> None:
    """重建 app_settings：UNIQUE(key) → UNIQUE(user_id, key)。"""
    from sqlalchemy import text

    await conn.execute(text("ALTER TABLE app_settings RENAME TO app_settings_old"))
    await conn.execute(
        text(
            """
            CREATE TABLE app_settings (
                id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                key VARCHAR(128) NOT NULL,
                value JSON NOT NULL DEFAULT '{}',
                description VARCHAR(512) NOT NULL DEFAULT '',
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL,
                CONSTRAINT ux_app_settings_user_key UNIQUE (user_id, key)
            )
            """
        )
    )
    await conn.execute(
        text(
            """
            INSERT INTO app_settings (
                id, user_id, key, value, description, created_at, updated_at
            )
            SELECT
                id, user_id, key, value, description, created_at, updated_at
            FROM app_settings_old
            """
        )
    )
    await conn.execute(text("DROP TABLE app_settings_old"))
    await conn.execute(
        text("CREATE INDEX IF NOT EXISTS ix_app_settings_user_id ON app_settings (user_id)")
    )
    await conn.execute(
        text("CREATE INDEX IF NOT EXISTS ix_app_settings_key ON app_settings (key)")
    )


async def _ensure_sqlite_columns(conn) -> None:
    """给已有表补新列；必要时重建带旧 UNIQUE 的表以支持多租户。"""
    from sqlalchemy import text

    # 既有补列：geo_answers.new_chat_ok
    if await _table_exists(conn, "geo_answers"):
        columns = await _table_columns(conn, "geo_answers")
        if "new_chat_ok" not in columns:
            await conn.execute(
                text(
                    "ALTER TABLE geo_answers ADD COLUMN new_chat_ok "
                    "BOOLEAN NOT NULL DEFAULT 1"
                )
            )

    if await _table_exists(conn, "geo_task_runs"):
        columns = await _table_columns(conn, "geo_task_runs")
        if "brand_metrics" not in columns:
            await conn.execute(
                text(
                    "ALTER TABLE geo_task_runs ADD COLUMN brand_metrics "
                    "JSON NOT NULL DEFAULT '{}'"
                )
            )

    if await _table_exists(conn, "published_article_links"):
        columns = await _table_columns(conn, "published_article_links")
        if "source" not in columns:
            await conn.execute(
                text(
                    "ALTER TABLE published_article_links ADD COLUMN source "
                    "VARCHAR(32) NOT NULL DEFAULT 'publish'"
                )
            )

    tenant_tables = [
        "articles",
        "prompt_templates",
        "publish_accounts",
        "publish_tasks",
        "published_article_links",
        "geo_tasks",
        "llm_profiles",
        "app_settings",
        "geo_channel_accounts",
    ]
    for table in tenant_tables:
        await _ensure_user_id_column(conn, table)

    # 新复合唯一索引（即便旧单列 UNIQUE 仍在，也先建；重建表时会一并处理）
    # 说明：旧 UNIQUE(channel)/UNIQUE(key) 的 SQLite 索引名可能残留为
    # sqlite_autoindex_*；若仍存在仅单列的唯一索引，下方会整表重建。
    if await _table_exists(conn, "geo_channel_accounts"):
        await conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_geo_channel_user_channel "
                "ON geo_channel_accounts (user_id, channel)"
            )
        )
    if await _table_exists(conn, "app_settings"):
        await conn.execute(
            text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_app_settings_user_key "
                "ON app_settings (user_id, key)"
            )
        )

    # 旧 UNIQUE(channel) / UNIQUE(key) 会阻止多用户写入同 channel/key —— 检测到则整表重建
    if await _table_exists(conn, "geo_channel_accounts") and await _has_legacy_single_unique(
        conn, "geo_channel_accounts", "channel"
    ):
        await _rebuild_geo_channel_accounts(conn)

    if await _table_exists(conn, "app_settings") and await _has_legacy_single_unique(
        conn, "app_settings", "key"
    ):
        await _rebuild_app_settings(conn)


async def close_db() -> None:
    await engine.dispose()
