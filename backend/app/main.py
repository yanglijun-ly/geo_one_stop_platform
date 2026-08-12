"""FastAPI 应用入口。"""

from __future__ import annotations

import asyncio
import socket
import sys
from contextlib import asynccontextmanager
from pathlib import Path

# Windows 下 Playwright 需要 ProactorEventLoop 才能 create_subprocess；
# 若用 SelectorEventLoop（常见于 uvicorn --reload），启动浏览器会 NotImplementedError。
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.v1.router import api_router
from app.api.v1.uploads import UPLOAD_DIR
from app.core.config import BACKEND_DIR, settings
from app.core.database import close_db, init_db
from app.core.exceptions import register_exception_handlers
from app.core.logging import logger, setup_logging
from app.services.bootstrap import run_bootstrap
from app.services.task_runner import runner

# 允许同事通过 http://192.168.x.x:端口 访问（含开发态 5173 / 同端口 8000）
_LAN_ORIGIN_REGEX = (
    r"^https?://("
    r"localhost|127\.0\.0\.1|"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3}|"
    r"172\.(1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3}"
    r")(:\d+)?$"
)

FRONTEND_DIST = BACKEND_DIR.parent / "frontend" / "dist"


def _lan_ipv4_list() -> list[str]:
    """枚举本机局域网 IPv4，供启动日志提示同事访问地址。"""
    ips: list[str] = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    if not ips:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect(("8.8.8.8", 80))
                ip = sock.getsockname()[0]
                if ip and not ip.startswith("127."):
                    ips.append(ip)
        except OSError:
            pass
    return ips


def _frontend_ready() -> bool:
    return settings.serve_frontend and (FRONTEND_DIST / "index.html").is_file()


@asynccontextmanager
async def lifespan(_: FastAPI):
    setup_logging(settings.app_debug)
    logger.info(f"启动 {settings.app_name}")
    await init_db()
    await run_bootstrap()
    port = settings.app_port
    logger.info(f"API 文档：http://127.0.0.1:{port}/docs")
    if settings.app_host in {"0.0.0.0", "::"}:
        for ip in _lan_ipv4_list():
            if _frontend_ready():
                logger.info(f"局域网访问（推荐）：http://{ip}:{port}/")
            else:
                logger.info(
                    f"局域网 API：http://{ip}:{port}/  "
                    f"（前端未构建时请另开 Vite，或执行 frontend npm run build）"
                )
    if _frontend_ready():
        logger.info(f"已托管前端静态资源：{FRONTEND_DIST}")
    else:
        logger.info(
            "未托管前端 dist：同事局域网访问请先 npm run build，"
            "或临时用 vite --host 0.0.0.0"
        )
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

_cors_kwargs: dict = {
    "allow_origins": settings.cors_origins,
    "allow_credentials": True,
    "allow_methods": ["*"],
    "allow_headers": ["*"],
}
if settings.cors_allow_lan:
    _cors_kwargs["allow_origin_regex"] = _LAN_ORIGIN_REGEX
app.add_middleware(CORSMiddleware, **_cors_kwargs)

register_exception_handlers(app)
app.include_router(api_router, prefix=settings.api_prefix)

# 封面等本地上传资源，前端通过 /uploads/<filename> 访问
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")


@app.get("/health", tags=["系统"])
async def health() -> dict[str, str]:
    return {"status": "ok", "app": settings.app_name}


def _mount_frontend() -> None:
    """同端口托管 Vite 构建产物，方便局域网只开放一个端口。"""
    if not _frontend_ready():
        return

    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

    @app.get("/")
    async def frontend_index() -> FileResponse:
        return FileResponse(FRONTEND_DIST / "index.html")

    @app.get("/{full_path:path}")
    async def frontend_spa(full_path: str) -> FileResponse:
        # 绝不能把 API / 上传 / 文档 请求回成 HTML，否则前端会表现为「列表/保存失败」
        first = (full_path or "").split("/", 1)[0].lower()
        if first in {"api", "uploads", "docs", "redoc", "openapi.json", "health"}:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail=f"路径不存在：/{full_path}")
        candidate = FRONTEND_DIST / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(FRONTEND_DIST / "index.html")


_mount_frontend()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.app_host,
        port=settings.app_port,
        reload=False,
    )
