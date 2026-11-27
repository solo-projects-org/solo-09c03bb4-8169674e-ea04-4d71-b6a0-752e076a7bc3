"""输入归一化的宽容度与校验。"""
from __future__ import annotations

import pytest

from app.errors import PayloadError
from app.normalization import normalize_obligation, normalize_report, parse_hour


def test_parse_hour_variants():
    assert parse_hour(8) == 8
    assert parse_hour("8") == 8
    assert parse_hour("08") == 8
    assert parse_hour("8时") == 8
    assert parse_hour("08:00") == 8
    with pytest.raises(PayloadError):
        parse_hour(24)
    with pytest.raises(PayloadError):
        parse_hour("八点")


def test_obligation_default_teams_expands_24_hours():
    hours = normalize_obligation({"default_teams": ["a", "b"], "hours": {"9": ["c"]}})
    assert len(hours) == 24
    assert hours["3"] == ["a", "b"]
    assert hours["9"] == ["c"]  # 显式值整体覆盖兜底


def test_obligation_requires_every_hour_without_default():
    with pytest.raises(PayloadError):
        normalize_obligation({"hours": {"0": ["a"]}})


def test_obligation_rejects_empty_team_list():
    with pytest.raises(PayloadError):
        normalize_obligation({"default_teams": ["a"], "hours": {"8": []}})


def test_obligation_accepts_list_entries_and_scalar_team():
    entries = [{"hour": h, "teams": "a"} for h in range(24)]
    entries[0] = {"hour": 0, "teams": "a"}
    entries[1] = {"hour": 1, "teams": ["b", "c"]}
    hours = normalize_obligation(entries)
    assert hours["0"] == ["a"]
    assert hours["1"] == ["b", "c"]
    assert hours["23"] == ["a"]

    # 只有部分小时且无兜底 => 不合法
    with pytest.raises(PayloadError):
        normalize_obligation([{"hour": 0, "teams": "a"}])


def test_obligation_string_teams_split_on_chinese_delimiters():
    h = normalize_obligation({"default_teams": "一队、二队,三队"})
    assert h["0"] == ["一队", "二队", "三队"]


def test_report_distinguishes_missing_key_and_empty_list():
    m = normalize_report({"hours": {"8": [], "9": [{"number": "X", "level": 2}]}})
    assert "7" not in m
    assert m["8"] == []
    assert m["9"] == [{"number": "X", "level": "2"}]


def test_report_empty_hours_all_shorthand():
    m = normalize_report({"empty_hours": "all", "hours": {"8": [{"id": 7, "grade": 3}]}})
    assert len(m) == 24
    assert m["3"] == []
    assert m["8"] == [{"number": "7", "level": "3"}]


def test_report_empty_hours_list_is_explicit_zero():
    m = normalize_report({"empty_hours": [0, 1, 2]})
    assert m == {"0": [], "1": [], "2": []}


def test_report_accepts_list_entries_and_aliases():
    m = normalize_report(
        [{"hour": "8时", "dangers": [{"danger_id": "X1", "severity": "高"}]}]
    )
    assert m["8"] == [{"number": "X1", "level": "高"}]


def test_report_accepts_number_to_level_mapping():
    m = normalize_report({"hours": {"8": {"X1": 2, "X2": 3}}})
    assert m["8"] == [
        {"number": "X1", "level": "2"},
        {"number": "X2", "level": "3"},
    ]


def test_report_scalar_danger_numbers():
    m = normalize_report({"hours": {"8": ["X1", 2]}})
    assert m["8"] == [
        {"number": "X1", "level": None},
        {"number": "2", "level": None},
    ]


def test_report_bad_hour_value_raises():
    with pytest.raises(PayloadError):
        normalize_report({"hours": {"8": "not-a-list"}})
    with pytest.raises(PayloadError):
        normalize_report({"hours": {"8": [{"level": 2}]}})  # 缺号
