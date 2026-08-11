"""FastAPI 应用入口。"""

from __future__ import annotations

import asyncio
import sys
from contextlib import asynccontextmanager

# Windows 下 Playwright 需要 ProactorEventLoop 才能 create_subprocess；
# 若用 SelectorEventLoop（常见于 uvicorn --reload），启动浏览器会 NotImplementedError。
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api.v1.router import api_router
from app.api.v1.uploads import UPLOAD_DIR
from app.core.config import settings
from app.core.database import close_db, init_db
from app.core.exceptions import register_exception_handlers
from app.core.logging import logger, setup_logging
from app.services.bootstrap import run_bootstrap
from app.services.task_runner import runner


@asynccontextmanager
async def lifespan(_: FastAPI):
    setup_logging(settings.app_debug)
    logger.info(f"启动 {settings.app_name}")
    await init_db()
    await run_bootstrap()
    logger.info(f"API 文档：http://{settings.app_host}:{settings.app_port}/docs")
    yield
    await runner.shutdown()
    await close_db()
    logger.info("服务已停止")


app = FastAPI(
    title=settings.app_name,
    description="AI 生文 · 自动发文 · GEO 观测 一站式平台",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

register_exception_handlers(app)
app.include_router(api_router, prefix=settings.api_prefix)

# 封面等本地上传资源，前端通过 /uploads/<filename> 访问
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")


@app.get("/health", tags=["系统"])
async def health() -> dict[str, str]:
    return {"status": "ok", "app": settings.app_name}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.app_host,
        port=settings.app_port,
        reload=settings.app_debug,
    )
