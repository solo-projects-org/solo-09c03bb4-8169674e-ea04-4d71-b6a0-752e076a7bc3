"""纯领域逻辑：变化指纹、增量差异、逐小时采信/去重/冲突判定。

不接触数据库，便于单测。
"""
from __future__ import annotations

from typing import Any

MISSING: tuple[str, ...] = ("__missing__",)


def level_key(level: Any) -> str:
    """等级归一：2 与 "2" 视为同一等级；None/空串视为未填等级。"""
    if level is None:
        return ""
    if isinstance(level, bool):
        return str(level)
    return str(level).strip()


def number_key(number: Any) -> str:
    return str(number).strip()


def teams_fingerprint(teams: list[str]) -> tuple[str, ...]:
    return tuple(sorted(set(teams)))


def entries_fingerprint(entries: list[dict[str, Any]]) -> tuple[tuple[str, str], ...]:
    """顺序无关的内容指纹；同号同级重复条目不影响“内容是否有变”。"""
    return tuple(
        sorted({(number_key(e["number"]), level_key(e.get("level"))) for e in entries})
    )


def team_hour_signature(hour_map: dict[str, Any] | None, hour: int) -> tuple[Any, ...]:
    """该队伍在某小时的有效内容：缺键=漏填哨兵，空清单=零报。"""
    if hour_map is None or str(hour) not in hour_map:
        return MISSING
    return ("entries", entries_fingerprint(hour_map[str(hour)]))


def obligation_changed_hours(
    old: dict[str, list[str]] | None,
    new: dict[str, list[str]],
) -> list[int]:
    """应报队伍集合发生变化的小时；首次提交时全部 24 小时都算变化。"""
    changed: list[int] = []
    for h in range(24):
        hs = str(h)
        old_fp = teams_fingerprint(old[hs]) if old and hs in old else None
        new_fp = teams_fingerprint(new[hs])
        if old_fp != new_fp:
            changed.append(h)
    return changed


def report_changed_hours(
    old_map: dict[str, Any] | None,
    new_map: dict[str, Any],
) -> list[int]:
    """该队报单中“实报内容”发生变化的小时（含 填报↔漏填 状态变化）。"""
    changed: list[int] = []
    for h in range(24):
        if team_hour_signature(old_map, h) != team_hour_signature(new_map, h):
            changed.append(h)
    return changed


def compute_hour_result(
    hour: int,
    responsible_teams: list[str],
    latest_maps: dict[str, dict[str, Any] | None],
) -> dict[str, Any]:
    """计算单个小时的日报结果。

    latest_maps[team] 为该队最新报单的 hours 映射；
    None 或缺少该小时键 => 缺报（漏填/未交单）。
    """
    missing_teams: list[str] = []
    # 险情号 -> 该号出现过的等级集合（"" 表示未填等级）
    levels_by_number: dict[str, set[str]] = {}

    for team in responsible_teams:
        hour_map = latest_maps.get(team)
        if hour_map is None or str(hour) not in hour_map:
            missing_teams.append(team)
            continue
        for entry in hour_map[str(hour)]:
            n = number_key(entry["number"])
            levels_by_number.setdefault(n, set()).add(level_key(entry.get("level")))

    conflict_numbers: list[str] = []
    conflict_details: list[dict[str, Any]] = []
    dangers: list[dict[str, str | None]] = []

    for number in sorted(levels_by_number):
        explicit_levels = sorted(lv for lv in levels_by_number[number] if lv)
        distinct_levels = sorted(set(explicit_levels))
        if len(distinct_levels) > 1:
            conflict_numbers.append(number)
            conflict_details.append({"number": number, "levels": distinct_levels})
            continue
        level = distinct_levels[0] if distinct_levels else None
        # 按号归并：无冲突时一号只列一次（同号同级自然只算一次）
        dangers.append({"number": number, "level": level})

    if missing_teams and conflict_numbers:
        status = "missing_and_conflict"
    elif missing_teams:
        status = "missing"
    elif conflict_numbers:
        status = "conflict"
    else:
        status = "ok"

    count = len(dangers) if status == "ok" else None

    result: dict[str, Any] = {
        "hour": hour,
        "status": status,
        "ok": status == "ok",
        "valid": status == "ok",
        "complete": status == "ok",
        "abnormal": status != "ok",
        "has_missing": bool(missing_teams),
        "has_conflict": bool(conflict_numbers),
        # 异常小时 count 必须为 None，绝不保留旧数或伪零
        "danger_count": count,
        "dangers_count": count,
        "num_dangers": count,
        "count": count,
        "total": count,
        "dangers": dangers if status == "ok" else [],
        "items": dangers if status == "ok" else [],
        "missing_teams": missing_teams,
        "missing": missing_teams,
        "teams_missing": missing_teams,
        "unreported_teams": missing_teams,
        "conflict_numbers": conflict_numbers,
        # 按题面“列出冲突号”，conflicts 直接用号列表；
        # 需要等级明细可读 conflict_details。
        "conflicts": conflict_numbers,
        "conflict_details": conflict_details,
    }
    return result
