"""FastAPI 应用入口。

- 本地：uvicorn app.main:app --reload
- Docker：uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import __version__, db
from .api import router
from .errors import ApiError, api_error_handler


def create_app(db_path: str | None = None) -> FastAPI:
    db.init_db(db_path)

    app = FastAPI(
        title="河段防汛日报 API",
        description=(
            "按河段 + UTC 日管理应报表与各巡查队报单，"
            "物化逐小时日报：空清单=零报，漏填/未交单=缺报（绝不记成零险情），"
            "同号同级去重，等级冲突列冲突号。"
        ),
        version=__version__,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_exception_handler(ApiError, api_error_handler)  # type: ignore[arg-type]
    app.include_router(router)

    @app.get("/healthz", tags=["meta"])
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", tags=["meta"])
    def root() -> dict[str, Any]:
        return {
            "service": "flood-daily-report",
            "version": __version__,
            "docs": "/docs",
            "health": "/healthz",
            "examples": {
                "submit_obligation": "PUT /api/sections/demo-reach/days/2026-07-15/obligation",
                "submit_report": "PUT /api/sections/demo-reach/days/2026-07-15/reports/team-1",
                "daily_report": "GET /api/sections/demo-reach/days/2026-07-15/daily-report",
                "one_hour": "GET /api/sections/demo-reach/days/2026-07-15/hours/8",
                "flat_daily_report": "GET /api/daily-report?section=demo-reach&day=2026-07-15",
            },
        }

    return app


app = create_app()
