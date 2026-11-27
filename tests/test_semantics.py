"""核心语义：缺报≠零、零报、漏填、只采最新、去重、等级冲突。"""
from __future__ import annotations

import pytest

from app import service
from app.errors import NotFound
from helpers import danger, obligation_map, zero_report

SEC, DAY = "reach-a", "2026-07-15"


def setup_obligation(**special):
    service.submit_obligation(SEC, DAY, obligation_map(**special), supplied_version=1)


def hour(result: dict, h: int) -> dict:
    return result["hours_by_hour"][str(h)]


def test_no_submission_hour_is_missing_and_not_zero():
    setup_obligation()
    report = service.get_daily_report(SEC, DAY)
    h3 = hour(report, 3)
    assert h3["status"] == "missing"
    assert h3["missing_teams"] == ["team-1"]
    # 关键：没交单不能记成零险情
    assert h3["danger_count"] is None
    assert h3["count"] is None
    assert h3["abnormal"] is True


def test_explicit_empty_list_is_zero_report():
    setup_obligation()
    service.submit_report(SEC, DAY, "team-1", zero_report(), supplied_version=1)
    h3 = hour(service.get_daily_report(SEC, DAY), 3)
    assert h3["status"] == "ok"
    assert h3["missing_teams"] == []
    assert h3["danger_count"] == 0


def test_omitted_hour_key_counts_as_missing():
    setup_obligation()
    hours = zero_report()
    del hours["9"]  # 漏填第 9 小时
    service.submit_report(SEC, DAY, "team-1", hours, supplied_version=1)

    h8 = hour(service.get_daily_report(SEC, DAY), 8)
    h9 = hour(service.get_daily_report(SEC, DAY), 9)
    assert h8["status"] == "ok" and h8["danger_count"] == 0
    assert h9["status"] == "missing"
    assert h9["missing_teams"] == ["team-1"]
    assert h9["danger_count"] is None


def test_only_latest_report_version_is_adopted():
    setup_obligation()
    v1 = zero_report(**{"4": [danger("X-4", 2)], "5": [danger("X-5", 1)]})
    service.submit_report(SEC, DAY, "team-1", v1, supplied_version=1)
    assert hour(service.get_daily_report(SEC, DAY), 4)["danger_count"] == 1

    # v2：第 4 小时改成空清单（零报），第 5 小时整小时漏填
    v2 = zero_report()
    del v2["5"]
    service.submit_report(SEC, DAY, "team-1", v2, supplied_version=2)

    h4 = hour(service.get_daily_report(SEC, DAY), 4)
    h5 = hour(service.get_daily_report(SEC, DAY), 5)
    assert h4["status"] == "ok" and h4["danger_count"] == 0
    assert h5["status"] == "missing"
    # 旧版 X-5 不得沿用
    assert h5["danger_count"] is None


def test_same_number_same_level_across_teams_counts_once():
    setup_obligation(**{"8": ["team-1", "team-2"]})
    service.submit_report(
        SEC, DAY, "team-1", zero_report(**{"8": [danger("X-8", 2)]}), 1
    )
    service.submit_report(
        SEC, DAY, "team-2", zero_report(**{"8": [danger("X-8", "2")]}), 1
    )
    h8 = hour(service.get_daily_report(SEC, DAY), 8)
    assert h8["status"] == "ok"
    assert h8["danger_count"] == 1
    assert [d["number"] for d in h8["dangers"]] == ["X-8"]


def test_duplicate_same_item_within_one_report_counts_once():
    setup_obligation()
    service.submit_report(
        SEC, DAY, "team-1",
        zero_report(**{"8": [danger("X-8", 2), danger("X-8", 2)]}), 1
    )
    h8 = hour(service.get_daily_report(SEC, DAY), 8)
    assert h8["danger_count"] == 1


def test_same_number_different_level_is_conflict_without_count():
    setup_obligation(**{"10": ["team-1", "team-3"]})
    service.submit_report(
        SEC, DAY, "team-1", zero_report(**{"10": [danger("X-10", 2)]}), 1
    )
    service.submit_report(
        SEC, DAY, "team-3", zero_report(**{"10": [danger("X-10", 3)]}), 1
    )
    h10 = hour(service.get_daily_report(SEC, DAY), 10)
    assert h10["status"] == "conflict"
    assert h10["missing_teams"] == []
    assert h10["conflict_numbers"] == ["X-10"]
    assert h10["conflicts"] == ["X-10"]
    assert h10["danger_count"] is None
    assert h10["dangers"] == []
    assert h10["conflict_details"] == [{"number": "X-10", "levels": ["2", "3"]}]


def test_missing_and_conflict_listed_together():
    setup_obligation(**{"11": ["team-1", "team-2", "team-3"]})
    service.submit_report(
        SEC, DAY, "team-1", zero_report(**{"11": [danger("X-11", 1)]}), 1
    )
    service.submit_report(
        SEC, DAY, "team-2", zero_report(**{"11": [danger("X-11", 2)]}), 1
    )
    # team-3 完全不交单
    h11 = hour(service.get_daily_report(SEC, DAY), 11)
    assert h11["status"] == "missing_and_conflict"
    assert h11["missing_teams"] == ["team-3"]
    assert h11["conflict_numbers"] == ["X-11"]
    assert h11["danger_count"] is None


def test_different_sections_and_days_are_isolated():
    setup_obligation()
    service.submit_report(SEC, DAY, "team-1", zero_report(), 1)
    assert service.get_daily_report(SEC, DAY)["summary"]["zero_hours"] == 24

    with pytest.raises(NotFound):
        service.get_daily_report("other-reach", DAY)
    with pytest.raises(NotFound):
        service.get_daily_report(SEC, "2026-07-16")

    service.submit_obligation("other-reach", DAY, obligation_map(), 1)
    assert hour(service.get_daily_report("other-reach", DAY), 0)["status"] == "missing"


def test_summary_counts():
    setup_obligation(**{"8": ["team-1", "team-2"]})
    service.submit_report(
        SEC, DAY, "team-1", zero_report(**{"8": [danger("X", 1)]}), 1
    )
    # team-2 未交 -> h8 missing；其余 23 小时 team-1 已零报
    rep = service.get_daily_report(SEC, DAY)
    s = rep["summary"]
    assert s["missing_hours"] == 1
    assert s["ok_hours"] == 23
    assert s["zero_hours"] == 23
    assert s["abnormal_hours"] == 1
