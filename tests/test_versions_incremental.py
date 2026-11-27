"""版号递增受理 + 只重算真正变化的小时 + 更正不沿用旧数。"""
from __future__ import annotations

import pytest

from app import service
from app.errors import VersionConflict
from helpers import danger, obligation_map, zero_report

SEC, DAY = "reach-v", "2026-08-01"


def h(result, n):
    return result["hours_by_hour"][str(n)]


# ---------------------------------------------------------------- versions

def test_obligation_version_must_increase():
    service.submit_obligation(SEC, DAY, obligation_map(), 1)
    with pytest.raises(VersionConflict) as ei:
        service.submit_obligation(SEC, DAY, obligation_map(), 1)
    assert ei.value.status_code == 409
    with pytest.raises(VersionConflict):
        service.submit_obligation(SEC, DAY, obligation_map(), 0)

    # 不传版号 => 服务端自增到 2
    resp = service.submit_obligation(SEC, DAY, obligation_map())
    assert resp["version"] == 2
    assert service.get_obligation(SEC, DAY)["version"] == 2


def test_report_version_must_increase_per_team():
    service.submit_obligation(SEC, DAY, obligation_map(), 1)
    service.submit_report(SEC, DAY, "team-1", zero_report(), 1)
    with pytest.raises(VersionConflict):
        service.submit_report(SEC, DAY, "team-1", zero_report(), 1)
    # 另一支队的版号序列独立，从 1 开始没问题
    service.submit_report(SEC, DAY, "team-2", zero_report(), 1)
    # 自增
    assert service.submit_report(SEC, DAY, "team-1", zero_report())["version"] == 2


# ---------------------------------------------------------------- obligation diff

def test_first_obligation_recomputes_all_hours():
    resp = service.submit_obligation(SEC, DAY, obligation_map(), 1)
    assert resp["recomputed_hours"] == list(range(24))


def test_identical_correction_recomputes_nothing():
    service.submit_obligation(SEC, DAY, obligation_map(), 1)
    resp = service.submit_obligation(SEC, DAY, obligation_map(), 2)
    assert resp["recomputed_hours"] == []
    assert resp["changes"] == []


def test_only_hours_with_responsible_team_changes_recompute():
    service.submit_obligation(SEC, DAY, obligation_map(), 1)
    changed = obligation_map(**{"8": ["team-1", "team-2"], "9": "team-2"})
    resp = service.submit_obligation(SEC, DAY, changed, 2)
    assert resp["recomputed_hours"] == [8, 9]
    assert {c["reason"] for c in resp["changes"]} == {"obligation_teams_changed"}


def test_correction_picks_up_existing_report_and_clears_stale_count():
    service.submit_obligation(SEC, DAY, obligation_map(**{"8": "team-1"}), 1)
    service.submit_report(
        SEC, DAY, "team-1", zero_report(**{"8": [danger("X-8", 2)]}), 1
    )
    assert h(service.get_daily_report(SEC, DAY), 8)["danger_count"] == 1

    # team-2 的报单在更正前就已存在，但当时不对 h8 负责，因此不影响结果
    service.submit_report(
        SEC, DAY, "team-2", zero_report(**{"8": [danger("X-8", 3)]}), 1
    )
    assert h(service.get_daily_report(SEC, DAY), 8)["status"] == "ok"

    # 更正：h8 负责队伍改为 team-1 + team-2 => 同号等级冲突，旧险情数作废
    resp = service.submit_obligation(
        SEC, DAY, obligation_map(**{"8": ["team-1", "team-2"]}), 2
    )
    assert resp["recomputed_hours"] == [8]
    h8 = h(service.get_daily_report(SEC, DAY), 8)
    assert h8["status"] == "conflict"
    assert h8["conflict_numbers"] == ["X-8"]
    assert h8["danger_count"] is None

    # 再更正回 team-1 单独负责 => 恢复可计数
    service.submit_obligation(SEC, DAY, obligation_map(**{"8": "team-1"}), 3)
    h8b = h(service.get_daily_report(SEC, DAY), 8)
    assert h8b["status"] == "ok"
    assert h8b["danger_count"] == 1


def test_adding_report_for_previously_missing_hour_clears_missing():
    service.submit_obligation(SEC, DAY, obligation_map(), 1)
    assert h(service.get_daily_report(SEC, DAY), 2)["status"] == "missing"
    service.submit_report(SEC, DAY, "team-1", zero_report(), 1)
    assert h(service.get_daily_report(SEC, DAY), 2)["status"] == "ok"
    assert h(service.get_daily_report(SEC, DAY), 2)["danger_count"] == 0


# ---------------------------------------------------------------- report diff

def test_report_recompute_only_changed_hours():
    service.submit_obligation(SEC, DAY, obligation_map(), 1)

    r1 = zero_report(**{"8": [danger("A", 1)]})
    resp1 = service.submit_report(SEC, DAY, "team-1", r1, 1)
    assert resp1["recomputed_hours"] == list(range(24))

    # 内容完全相同的 v2：无需重算任何小时
    resp2 = service.submit_report(SEC, DAY, "team-1", dict(r1), 2)
    assert resp2["content_changed_hours"] == []
    assert resp2["recomputed_hours"] == []

    # 只改第 8 小时
    r3 = zero_report(**{"8": [danger("B", 2)]})
    resp3 = service.submit_report(SEC, DAY, "team-1", r3, 3)
    assert resp3["content_changed_hours"] == [8]
    assert resp3["recomputed_hours"] == [8]


def test_reordered_items_are_not_a_content_change():
    service.submit_obligation(SEC, DAY, obligation_map(), 1)
    r1 = zero_report(**{"8": [danger("A", 1), danger("B", 2)]})
    service.submit_report(SEC, DAY, "team-1", r1, 1)

    r2 = zero_report(**{"8": [danger("B", 2), danger("A", 1)]})
    resp = service.submit_report(SEC, DAY, "team-1", r2, 2)
    assert resp["content_changed_hours"] == []
    assert resp["recomputed_hours"] == []


def test_omitting_previously_filled_hour_recomputes_to_missing():
    service.submit_obligation(SEC, DAY, obligation_map(), 1)
    r1 = zero_report(**{"7": [danger("X7", 1)]})
    service.submit_report(SEC, DAY, "team-1", r1, 1)
    assert h(service.get_daily_report(SEC, DAY), 7)["danger_count"] == 1

    r2 = zero_report()
    del r2["7"]
    resp = service.submit_report(SEC, DAY, "team-1", r2, 2)
    assert 7 in resp["content_changed_hours"]
    assert 7 in resp["recomputed_hours"]
    h7 = h(service.get_daily_report(SEC, DAY), 7)
    assert h7["status"] == "missing"
    assert h7["danger_count"] is None


def test_report_from_non_responsible_team_is_not_recomputed():
    service.submit_obligation(SEC, DAY, obligation_map(), 1)  # 只有 team-1 负责
    resp = service.submit_report(
        SEC, DAY, "team-9", zero_report(**{"8": [danger("X", 1)]}), 1
    )
    assert resp["recomputed_hours"] == []
    assert 8 in resp["skipped_not_responsible_hours"]
    # 日报仍因 team-1 缺报而 missing
    assert h(service.get_daily_report(SEC, DAY), 8)["missing_teams"] == ["team-1"]
