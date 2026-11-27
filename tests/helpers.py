"""测试构造辅助。"""
from __future__ import annotations

from typing import Any


def obligation_map(default: str | list[str] = "team-1", **special: Any) -> dict[str, list[str]]:
    """全 24 小时同一兜底队伍，special 覆盖指定小时（键可为 int/str）。"""
    base = [default] if isinstance(default, str) else list(default)
    hours = {str(h): list(base) for h in range(24)}
    for h, teams in special.items():
        hours[str(h)] = [teams] if isinstance(teams, str) else list(teams)
    return hours


def zero_report(**overrides: Any) -> dict[str, list[dict[str, Any]]]:
    """全 24 小时显式零报，overrides 覆盖非空清单。"""
    hours: dict[str, list[dict[str, Any]]] = {str(h): [] for h in range(24)}
    for h, dangers in overrides.items():
        hours[str(h)] = list(dangers)
    return hours


def danger(number: str, level: Any = 2) -> dict[str, Any]:
    return {"number": number, "level": level}
