"""把多种常见请求体写法归一化为内部结构。

规范形态：
- 应报表 hours: {"0": ["一队", "二队"], ...}（归一化后始终覆盖 0..23）
- 报单   hours: {"8": [{"number": "X1", "level": "2"}], "9": []}
  缺键表示漏填；显式空清单 [] 表示零报。

解析器对字段别名、整数/字符串编号、列表式 entries 等都保持宽容，
但语义不合法（小时越界、队伍为空等）会抛 PayloadError(422)。
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Any

from .errors import PayloadError


class HourContainerMissing(PayloadError):
    """请求里完全找不到逐小时容器（区别于容器内容非法）。"""

HOURS: tuple[int, ...] = tuple(range(24))

SECTION_KEYS = ("section", "section_id", "reach", "river_section", "river", "河段", "河段编号")
DAY_KEYS = ("day", "date", "utc_day", "report_day", "日期", "日")
TEAM_KEYS = ("team", "team_name", "team_id", "patrol_team", "unit", "队伍", "队伍名称", "队")
VERSION_KEYS = ("version", "ver", "v", "rev", "revision", "版号", "版本")

_OBLIGATION_CONTAINER_KEYS = (
    "hours", "teams_by_hour", "obligations", "schedule", "table",
    "assignments", "mapping", "duty", "data",
)
_REPORT_CONTAINER_KEYS = (
    "hours", "dangers_by_hour", "items", "entries", "reports",
    "records", "report", "data",
)
_WRAPPER_KEYS = ("obligation", "report", "payload", "body", "request", "data")
_DEFAULT_TEAM_KEYS = ("default_teams", "default", "fallback_teams", "teams_default", "defaults")
_EMPTY_HOUR_KEYS = ("empty_hours", "zero_hours", "empty", "zero_report_hours")

_TEAM_LIST_KEYS = ("teams", "responsible_teams", "patrol_teams", "units", "team_list", "队伍")
_DANGER_LIST_KEYS = ("dangers", "items", "records", "entries", "list", "reports", "险情", "险情列表")
_NUMBER_KEYS = (
    "number", "danger_number", "danger_id", "id", "code", "no", "seq",
    "serial", "num", "险情号", "险情编号", "编号",
)
_LEVEL_KEYS = ("level", "grade", "severity", "danger_level", "rank", "等级", "级别")
_HOUR_KEYS = ("hour", "h", "at", "clock", "time", "小时", "时点")

_SPLIT_RE = re.compile(r"[,，、;；/]+")
_HOUR_PREFIX_RE = re.compile(r"^\s*0*(\d{1,2})")


# ---------------------------------------------------------------- basics

def _first_key(d: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return None


def _candidate_dicts(payload: Any):
    """顶层 dict 以及常见包装键里的 dict，用于跨层找标识/版号/默认值。"""
    if isinstance(payload, dict):
        yield payload
        for wk in _WRAPPER_KEYS:
            inner = payload.get(wk)
            if isinstance(inner, dict):
                yield inner


def pick_identifier(payload: Any, keys: tuple[str, ...]) -> str | None:
    for d in _candidate_dicts(payload):
        v = _first_key(d, keys)
        if v is not None:
            return str(v).strip()
    return None


def normalize_day(value: Any) -> str:
    if value is None or str(value).strip() == "":
        raise PayloadError("缺少 UTC 日期 day（格式 YYYY-MM-DD）")
    s = str(value).strip()
    if s.lower() in ("today", "utc-today", "now"):
        return datetime.now(timezone.utc).date().isoformat()
    # 容忍 2026-7-1 这类未补零日期
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m:
        try:
            y, mo, d = (int(x) for x in m.groups())
            return date(y, mo, d).isoformat()
        except ValueError as exc:
            raise PayloadError(f"无效的 UTC 日期 {value!r}") from exc
    try:
        return date.fromisoformat(s[:10] if len(s) > 10 and "T" in s else s).isoformat()
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).date().isoformat()
    except (ValueError, TypeError) as exc:
        raise PayloadError(f"无效的 UTC 日期 {value!r}，应为 YYYY-MM-DD") from exc


def parse_hour(value: Any) -> int:
    h = try_parse_hour(value)
    if h is None:
        raise PayloadError(f"无法解析小时 {value!r}，应为 0-23 的整数或 '8时'/'08:00' 形式")
    return h


def try_parse_hour(value: Any) -> int | None:
    """能识别为小时键则返回 0-23；不像小时键返回 None；越界抛 422。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        h = value
    elif isinstance(value, float) and value.is_integer():
        h = int(value)
    else:
        s = str(value).strip()
        if re.fullmatch(r"\d{1,2}", s):
            h = int(s)
        else:
            m = _HOUR_PREFIX_RE.match(s)
            if not m:
                return None
            h = int(m.group(1))
    if not 0 <= h <= 23:
        raise PayloadError(f"小时越界：{h}，只允许 0-23（UTC）")
    return h


def parse_version(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise PayloadError("version 必须是正整数")
    try:
        v = int(value)
    except (TypeError, ValueError) as exc:
        raise PayloadError(f"version 必须是整数，收到 {value!r}") from exc
    if v < 1:
        raise PayloadError("version 必须从 1 开始递增")
    return v


def extract_version(payload: Any, query_version: int | None = None) -> int | None:
    if query_version is not None:
        return parse_version(query_version)
    for d in _candidate_dicts(payload):
        v = _first_key(d, VERSION_KEYS)
        if v is not None:
            return parse_version(v)
    return None


# ---------------------------------------------------------------- teams

def normalize_teams(value: Any, *, hour: int | None = None) -> list[str]:
    where = f"第 {hour} 小时" if hour is not None else "应报表"
    if value is None:
        raise PayloadError(f"{where}必须指定至少一支负责队伍")
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        items: list[Any] = _SPLIT_RE.split(str(value)) if isinstance(value, str) else [value]
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        raise PayloadError(f"{where}的队伍格式无效：{value!r}")

    teams: list[str] = []
    for item in items:
        if isinstance(item, dict):
            name = _first_key(item, TEAM_KEYS)
            if name is None:
                raise PayloadError(f"{where}存在缺少队伍名的条目：{item!r}")
            name = str(name).strip()
        elif item is None:
            name = ""
        else:
            name = str(item).strip()
        if not name:
            raise PayloadError(f"{where}存在空队伍名")
        if name not in teams:
            teams.append(name)
    if not teams:
        raise PayloadError(f"{where}至少指定一队")
    return teams


# ---------------------------------------------------------------- dangers

def _level_key(level: Any) -> str:
    if level is None:
        return ""
    if isinstance(level, bool):
        return str(level)
    if isinstance(level, (dict, list)):
        raise PayloadError(f"险情等级必须是标量（数字或字符串），收到 {level!r}")
    return str(level).strip()


def normalize_danger(item: Any, *, hour: int | None = None) -> dict[str, str | None]:
    where = f"第 {hour} 小时" if hour is not None else "报单"
    if isinstance(item, (str, int, float)) and not isinstance(item, bool):
        number = str(item).strip()
        if not number:
            raise PayloadError(f"{where}存在空险情号")
        return {"number": number, "level": None}
    if not isinstance(item, dict):
        raise PayloadError(f"{where}的险情条目格式无效：{item!r}")

    number = _first_key(item, _NUMBER_KEYS)
    if number is None or str(number).strip() == "":
        raise PayloadError(f"{where}的险情条目缺少险情号：{item!r}")
    number = str(number).strip()

    raw_level = _first_key(item, _LEVEL_KEYS)
    level = _level_key(raw_level)
    return {"number": number, "level": level or None}


def normalize_danger_list(value: Any, *, hour: int) -> list[dict[str, str | None]]:
    if value is None:
        return []
    if isinstance(value, list):
        raw_items = value
    elif isinstance(value, dict):
        listed = _first_key(value, _DANGER_LIST_KEYS)
        if isinstance(listed, list):
            raw_items = listed
        elif _first_key(value, _NUMBER_KEYS) is not None:
            # 单个险情对象被直接放在小时键上
            raw_items = [value]
        else:
            # {"X1": 2, "X2": {"level": 3}} 这种 险情号->等级 的映射
            raw_items = []
            for number, lv in value.items():
                if isinstance(lv, dict):
                    entry = dict(lv)
                    entry.setdefault("number", number)
                    raw_items.append(entry)
                else:
                    raw_items.append({"number": number, "level": lv})
    else:
        raise PayloadError(f"第 {hour} 小时的险情清单必须是数组")
    return [normalize_danger(it, hour=hour) for it in raw_items]


# ---------------------------------------------------------------- container extraction

def _looks_like_hour_mapping(d: dict[str, Any]) -> bool:
    for k in d:
        h = try_parse_hour(k)  # 越界的小时形态键会抛错，向上传播前先视为小时映射
        if h is not None:
            return True
    return False


def extract_hour_container(payload: Any, preferred_keys: tuple[str, ...]) -> Any:
    """返回逐小时容器：dict（小时键 -> 值）或 list（条目数组）。"""
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        raise PayloadError("请求体必须是 JSON 对象，或逐小时条目数组")

    for k in preferred_keys:
        if k in payload and payload[k] is not None:
            v = payload[k]
            if isinstance(v, (dict, list)):
                if isinstance(v, dict) and not _looks_like_hour_mapping(v):
                    # 可能再嵌一层，如 {"data": {"items": [ ... ]}}
                    for k2 in preferred_keys:
                        if k2 != k and isinstance(v.get(k2), (dict, list)):
                            return v[k2]
                return v
            raise PayloadError(f"字段 {k!r} 必须是对象或数组")

    if _looks_like_hour_mapping(payload):
        return payload

    for wk in _WRAPPER_KEYS:
        inner = payload.get(wk)
        if isinstance(inner, dict):
            for k in preferred_keys:
                if k in inner and isinstance(inner[k], (dict, list)):
                    return inner[k]
            if _looks_like_hour_mapping(inner):
                return inner
        elif isinstance(inner, list):
            return inner

    raise HourContainerMissing(
        "未找到逐小时数据：请使用 {'hours': {'0': ..., '8': ...}} 形式，"
        "或 [{'hour': 8, ...}] 条目数组"
    )


def _iter_hour_entries(container: Any, value_keys_hint: str) -> list[tuple[int, Any]]:
    entries: list[tuple[int, Any]] = []
    if isinstance(container, dict):
        for raw_hour, value in container.items():
            h = try_parse_hour(raw_hour)  # 越界小时会抛 422
            if h is None:
                # 允许夹带 version 等元字段
                continue
            entries.append((h, value))
        return entries
    if isinstance(container, list):
        for idx, entry in enumerate(container):
            if not isinstance(entry, dict):
                raise PayloadError(f"第 {idx} 个小时条目必须是对象：{entry!r}")
            raw_hour = _first_key(entry, _HOUR_KEYS)
            if raw_hour is None:
                raise PayloadError(f"第 {idx} 个条目缺少 hour 字段：{entry!r}")
            h = parse_hour(raw_hour)
            entries.append((h, entry))
        return entries
    raise PayloadError(f"{value_keys_hint}格式无效")


# ---------------------------------------------------------------- obligation

def normalize_obligation(payload: Any) -> dict[str, list[str]]:
    defaults: list[str] | None = None
    for d in _candidate_dicts(payload):
        raw_default = _first_key(d, _DEFAULT_TEAM_KEYS)
        if raw_default is not None:
            defaults = normalize_teams(raw_default)
            break

    try:
        container = extract_hour_container(payload, _OBLIGATION_CONTAINER_KEYS)
    except HourContainerMissing:
        if defaults is not None:
            container = {}
        else:
            raise

    explicit: dict[int, list[str]] = {}
    for h, value in _iter_hour_entries(container, "应报表 hours"):
        team_value: Any = value
        if isinstance(value, dict) and not _looks_like_hour_mapping(value):
            listed = _first_key(value, _TEAM_LIST_KEYS)
            if listed is not None:
                team_value = listed
            elif _first_key(value, TEAM_KEYS) is not None:
                team_value = value
        teams = normalize_teams(team_value, hour=h)
        explicit[h] = teams

    result: dict[str, list[str]] = {}
    for h in HOURS:
        if h in explicit:
            result[str(h)] = explicit[h]
        elif defaults is not None:
            result[str(h)] = list(defaults)
        else:
            raise PayloadError(
                f"应报表必须为每个小时（0-23 UTC）指定至少一队；"
                f"第 {h} 小时缺失，可使用 default_teams 设置兜底队伍"
            )
    return result


# ---------------------------------------------------------------- report

def _empty_hour_spec(payload: Any) -> set[int]:
    spec: Any = None
    for d in _candidate_dicts(payload):
        spec = _first_key(d, _EMPTY_HOUR_KEYS)
        if spec is not None:
            break
    if spec is None:
        return set()
    if isinstance(spec, str) and spec.strip().lower() == "all":
        return set(HOURS)
    if isinstance(spec, list):
        return {parse_hour(h) for h in spec}
    if isinstance(spec, int) and not isinstance(spec, bool):
        return {parse_hour(spec)}
    raise PayloadError("empty_hours 必须是小时数组，或 \"all\"")


def normalize_report(payload: Any) -> dict[str, list[dict[str, str | None]]]:
    """返回仅含显式填报小时的映射。缺键=漏填，[]=零报。

    完全没有逐小时内容（空对象 / 仅版号 / 空请求体）视为“整份漏填”，
    返回空映射并正常受理；各负责小时会据此判为缺报，而不是 422。
    """
    if payload is None:
        return {}
    zero_spec = _empty_hour_spec(payload)
    try:
        container = extract_hour_container(payload, _REPORT_CONTAINER_KEYS)
    except HourContainerMissing:
        container = {}
    result: dict[int, list[dict[str, str | None]]] = {}

    # empty_hours 是“这些小时显式为空清单”的简写，等价于逐键写 []。
    for h in zero_spec:
        result[h] = []

    for h, value in _iter_hour_entries(container, "报单 hours"):
        dangers_value: Any = value
        if isinstance(value, dict):
            dangers_value = value  # normalize_danger_list 能识别各种 dict 形态
        result[h] = normalize_danger_list(dangers_value, hour=h)

    return {str(h): result[h] for h in sorted(result)}
