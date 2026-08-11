"""统一业务异常与全局异常处理。"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import logger


class AppError(Exception):
    """所有业务异常的基类。"""

    status_code = 400
    code = "APP_ERROR"

    def __init__(self, message: str, detail: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail


class AuthError(AppError):
    """未登录或令牌无效。"""

    status_code = 401
    code = "AUTH_ERROR"


class ForbiddenError(AppError):
    status_code = 403
    code = "FORBIDDEN"


class NotFoundError(AppError):
    status_code = 404
    code = "NOT_FOUND"


class ConfigError(AppError):
    """配置缺失或非法，例如未填 LLM API Key。"""

    status_code = 400
    code = "CONFIG_ERROR"


class LLMError(AppError):
    status_code = 502
    code = "LLM_ERROR"


class PublishError(AppError):
    status_code = 502
    code = "PUBLISH_ERROR"


class GeoChannelError(AppError):
    status_code = 502
    code = "GEO_CHANNEL_ERROR"


def _payload(code: str, message: str, detail: Any = None) -> dict[str, Any]:
    return {"code": code, "message": message, "detail": detail}


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        logger.warning(f"[{exc.code}] {exc.message} | detail={exc.detail}")
        return JSONResponse(
            status_code=exc.status_code,
            content=_payload(exc.code, exc.message, exc.detail),
        )

    @app.exception_handler(RequestValidationError)
    async def _validation_error(
        _: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=_payload("VALIDATION_ERROR", "请求参数校验失败", exc.errors()),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=_payload("HTTP_ERROR", str(exc.detail)),
        )

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        logger.exception(f"未捕获异常: {exc}")
        return JSONResponse(
            status_code=500,
            content=_payload("INTERNAL_ERROR", "服务器内部错误", str(exc)),
        )
