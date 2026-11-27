"""FastAPI 应用入口。

- 本地：uvicorn app.main:app --reload
- Docker：uvicorn app.main:app --host 0.0.0.0 --port 8000

同一进程可多次调用 :func:`create_app` 得到多套互不串库的 API：
每套 app 在创建时选定自己的 :class:`~app.db.Database`（文件库或内存库），
路由闭包绑定该库，请求只在本库内受理应报表/报单、核对版号、更新与查询物化日报。
"""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from . import __version__, db
from .api import build_router
from .db import Database
from .errors import ApiError, api_error_handler


def create_app(
    db_path: str | None = None,
    database: Database | None = None,
) -> FastAPI:
    """创建一套 API。

    - 传 ``database``：复用给定的库实例（同进程多套 app 各自持有独立实例）；
    - 否则按 ``db_path`` 新建一套库（``:memory:`` 为独占内存库）。
    新建的实例不会触碰或关闭任何已存在的库。
    """
    if database is None:
        database = db.create_database(db_path)
        owns_database = True
    else:
        # 外部注入的库实例由注入方管理生命周期，app 关闭时不替它 close。
        owns_database = False
    # 同步为模块“默认库”，使模块级 app、历史脚本里直接调 app.service 的
    # 函数也落到这套库；HTTP 路由则通过依赖注入显式使用本实例，不依赖默认库。
    db.set_default(database)

    app = FastAPI(
        title="河段防汛日报 API",
        description=(
            "按河段 + UTC 日管理应报表与各巡查队报单，"
            "物化逐小时日报：空清单=零报，漏填/未交单=缺报（绝不记成零险情），"
            "同号同级去重，等级冲突列冲突号。"
        ),
        version=__version__,
    )
    app.state.database = database
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_exception_handler(ApiError, api_error_handler)  # type: ignore[arg-type]
    app.include_router(build_router(database))

    @app.on_event("shutdown")
    def _close_database() -> None:
        # 只关闭 app 自建的库；注入的库由所有者（如测试夹具/宿主进程）管理。
        if owns_database:
            database.close()

    @app.get("/healthz", tags=["meta"])
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", tags=["meta"])
    def root() -> dict[str, Any]:
        return {
            "service": "flood-daily-report",
            "version": __version__,
            "database": "memory" if database.is_memory else database.path,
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
