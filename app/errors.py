"""统一的 API 错误类型与处理器。"""
from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse


class ApiError(Exception):
    """业务错误基类，序列化为统一 JSON。"""

    def __init__(
        self,
        status_code: int = 400,
        code: str = "bad_request",
        message: str = "请求有误",
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


class PayloadError(ApiError):
    """请求体不符合约定（按 FastAPI 习惯返回 422）。"""

    def __init__(self, message: str, details: Any = None) -> None:
        super().__init__(422, "validation_error", message, details)


class VersionConflict(ApiError):
    """版号未按递增顺序提交。"""

    def __init__(self, message: str, details: Any = None) -> None:
        super().__init__(409, "version_conflict", message, details)


class NotFound(ApiError):
    def __init__(self, message: str, details: Any = None) -> None:
        super().__init__(404, "not_found", message, details)


async def api_error_handler(_request: Request, exc: ApiError) -> JSONResponse:
    body: dict[str, Any] = {
        "error": {
            "code": exc.code,
            "message": exc.message,
        },
        # 兼容直接读取 detail 的调用方 / 测试
        "detail": exc.message,
    }
    if exc.details is not None:
        body["error"]["details"] = exc.details
        body["details"] = exc.details
    return JSONResponse(status_code=exc.status_code, content=body)
