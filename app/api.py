"""HTTP 路由。

主路径（REST 嵌套风格）：
  PUT/GET /api/sections/{section}/days/{day}/obligation
  PUT/GET /api/sections/{section}/days/{day}/reports/{team}
  GET     /api/sections/{section}/days/{day}/daily-report
  GET     /api/sections/{section}/days/{day}/hours/{hour}

同时提供常见的扁平/别名路径（query/body 传参），方便不同调用习惯。

路由由 :func:`build_router` 按库构建：每套 ``create_app`` 生成的路由都闭包绑定
创建时选定的 :class:`~app.db.Database`，请求处理时通过依赖注入把该库传给
service 层，因此同进程多套 API 各用各的库，不会串库。
"""
from __future__ import annotations

import hashlib
import re
from typing import Any

from fastapi import APIRouter, Body, Depends, Query

from . import service
from .db import Database, get_default as get_default_db
from .errors import PayloadError
from .normalization import (
    DAY_KEYS,
    SECTION_KEYS,
    TEAM_KEYS,
    extract_version,
    normalize_day,
    normalize_obligation,
    normalize_report,
    parse_hour,
    pick_identifier,
)


def _op_id(path: str, method: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", path).strip("_").lower()
    digest = hashlib.sha1(path.encode()).hexdigest()[:6]
    return f"{method.lower()}_{slug}_{digest}"


def _resolve_section_day(
    section: str | None, day: str | None, payload: Any
) -> tuple[str, str]:
    sec = section or pick_identifier(payload, SECTION_KEYS)
    day_raw = day or pick_identifier(payload, DAY_KEYS)
    if not sec:
        raise PayloadError("缺少河段标识 section")
    if day_raw is None:
        raise PayloadError("缺少 UTC 日期 day（YYYY-MM-DD）")
    return str(sec).strip(), normalize_day(day_raw)


def _resolve_team(team: str | None, payload: Any) -> str:
    t = team or pick_identifier(payload, TEAM_KEYS)
    if not t:
        raise PayloadError("缺少巡查队伍标识 team")
    return str(t).strip()


def _body_version(
    payload: Any, version: int | None, ver: int | None, v: int | None
) -> int | None:
    qv = version if version is not None else (ver if ver is not None else v)
    return extract_version(payload, qv)


def build_router(database: Database) -> APIRouter:
    """构建一套只服务于指定库的路由（每建一套 app 就调一次）。"""
    router = APIRouter()

    def get_db() -> Database:
        # 依赖工厂：让每个端点都拿到本套路由绑定的库。
        return database

    def _add_alias(path: str, endpoint, methods: list[str], **kwargs: Any) -> None:
        for m in methods:
            router.add_api_route(
                path,
                endpoint,
                methods=[m],
                include_in_schema=False,
                operation_id=_op_id(path, m),
                **kwargs,
            )

    # ================================================================ 应报表

    _OB_PATHS = [
        "/api/sections/{section}/days/{day}/obligation",
        "/api/river-sections/{section}/days/{day}/obligation",
        "/api/obligations",
        "/api/obligation",
        "/obligations",
        "/obligation",
    ]

    @router.put(_OB_PATHS[0], tags=["应报表"])
    @router.post(_OB_PATHS[0], tags=["应报表"])
    def put_obligation(
        section: str | None = None,
        day: str | None = None,
        payload: Any = Body(default=None),
        version: int | None = Query(default=None, description="严格递增版号；不传则服务端自增"),
        ver: int | None = Query(default=None, include_in_schema=False),
        v: int | None = Query(default=None, include_in_schema=False),
        database: Database = Depends(get_db),
    ):
        sec, norm_day = _resolve_section_day(section, day, payload)
        hours = normalize_obligation(payload)
        supplied = _body_version(payload, version, ver, v)
        return service.submit_obligation(sec, norm_day, hours, supplied, database)

    # 其余别名路径（隐藏文档）
    for _path in _OB_PATHS[1:]:
        _add_alias(_path, put_obligation, ["PUT", "POST"])

    _GET_OB_PATHS = [
        "/api/sections/{section}/days/{day}/obligation",
        "/api/river-sections/{section}/days/{day}/obligation",
        "/api/obligation",
        "/obligation",
    ]

    @router.get(_GET_OB_PATHS[0], tags=["应报表"])
    def get_obligation(
        section: str,
        day: str,
        database: Database = Depends(get_db),
    ):
        return service.get_obligation(section, normalize_day(day), database)

    for _p in _GET_OB_PATHS[1:]:
        _add_alias(_p, get_obligation, ["GET"])

    # ================================================================ 队伍报单

    _REPORT_PUT_PATHS = [
        "/api/sections/{section}/days/{day}/reports/{team}",
        "/api/river-sections/{section}/days/{day}/reports/{team}",
        "/api/reports",
        "/api/report",
        "/reports",
        "/report",
    ]

    @router.put(_REPORT_PUT_PATHS[0], tags=["队伍报单"])
    @router.post(_REPORT_PUT_PATHS[0], tags=["队伍报单"])
    def put_report(
        section: str | None = None,
        day: str | None = None,
        team: str | None = None,
        payload: Any = Body(default=None),
        version: int | None = Query(default=None),
        ver: int | None = Query(default=None, include_in_schema=False),
        v: int | None = Query(default=None, include_in_schema=False),
        database: Database = Depends(get_db),
    ):
        sec, norm_day = _resolve_section_day(section, day, payload)
        team_name = _resolve_team(team, payload)
        hours_map = normalize_report(payload)
        supplied = _body_version(payload, version, ver, v)
        return service.submit_report(
            sec, norm_day, team_name, hours_map, supplied, database
        )

    for _path in _REPORT_PUT_PATHS[1:]:
        _add_alias(_path, put_report, ["PUT", "POST"])

    # ================================================================ 日报 / 小时

    _DAILY_PATHS = [
        "/api/sections/{section}/days/{day}/daily-report",
        "/api/sections/{section}/days/{day}/daily_report",
        "/api/sections/{section}/days/{day}/report",
        "/api/sections/{section}/days/{day}",
        "/api/river-sections/{section}/days/{day}/daily-report",
    ]

    @router.get(_DAILY_PATHS[0], tags=["河段日报"])
    def get_daily_report(
        section: str,
        day: str,
        hour: int | None = Query(default=None, description="只返回某一小时（0-23）"),
        database: Database = Depends(get_db),
    ):
        norm_day = normalize_day(day)
        h = parse_hour(hour) if hour is not None else None
        return service.get_daily_report(section, norm_day, h, database)

    for _p in _DAILY_PATHS[1:]:
        _add_alias(_p, get_daily_report, ["GET"])

    @router.get("/api/sections/{section}/days/{day}/hours/{hour}", tags=["河段日报"])
    def get_one_hour(
        section: str,
        day: str,
        hour: str,
        database: Database = Depends(get_db),
    ):
        return service.get_hour_report(
            section, normalize_day(day), parse_hour(hour), database
        )

    _add_alias(
        "/api/river-sections/{section}/days/{day}/hours/{hour}",
        get_one_hour,
        ["GET"],
    )

    def _flat_report_dispatch(
        section: str | None = Query(default=None),
        day: str | None = Query(default=None),
        date: str | None = Query(default=None),
        team: str | None = Query(default=None),
        hour: str | None = Query(default=None),
        all_versions: bool = Query(default=False, alias="all"),
        database: Database = Depends(get_db),
    ):
        """扁平 GET：有 team 查队报，否则查日报；带 hour 查单小时。"""
        if not section:
            raise PayloadError("缺少 section 查询参数")
        day_raw = day or date
        if not day_raw:
            raise PayloadError("缺少 day/date 查询参数")
        norm_day = normalize_day(day_raw)
        if hour is not None:
            return service.get_hour_report(
                section, norm_day, parse_hour(hour), database
            )
        if team:
            return service.get_team_report(
                section, norm_day, team, all_versions, database
            )
        return service.get_daily_report(section, norm_day, None, database)

    for _p in (
        "/api/daily-report",
        "/api/daily_report",
        "/api/daily-reports",
        "/api/daily_reports",
        "/api/daily",
        "/daily-report",
    ):
        router.add_api_route(
            _p,
            _flat_report_dispatch,
            methods=["GET"],
            tags=["河段日报"],
            operation_id=_op_id(_p, "get"),
        )

    # 队报查询的扁平路径（与上面的通用分发分开，避免语义混淆）
    for _p in ("/api/team-report", "/api/team_reports"):
        router.add_api_route(
            _p,
            _flat_report_dispatch,
            methods=["GET"],
            tags=["队伍报单"],
            operation_id=_op_id(_p, "get"),
        )

    # 通用 /api/report(s) GET：有 team 查队报，否则日报
    for _p in ("/api/report", "/api/reports", "/report", "/reports"):
        _add_alias(_p, _flat_report_dispatch, ["GET"])

    @router.get("/api/hour", tags=["河段日报"])
    def flat_hour(
        section: str,
        day: str,
        hour: str,
        database: Database = Depends(get_db),
    ):
        return service.get_hour_report(
            section, normalize_day(day), parse_hour(hour), database
        )

    return router


# 兼容历史导入（``from app.api import router``）：模块级路由绑定默认库。
# 多套 API 场景请使用 build_router(database)，不要复用本对象。
router = build_router(get_default_db())
