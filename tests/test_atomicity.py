"""写入失败必须整体回滚，保留原状（更正与日报同事务）。"""
from __future__ import annotations

import pytest

from app import service
from helpers import obligation_map


def _snapshot():
    rep = service.get_daily_report("r", "2026-09-01")
    return rep["obligation_version"], rep["hours"]


def test_failed_obligation_recompute_rolls_back_version_and_results(monkeypatch):
    service.submit_obligation("r", "2026-09-01", obligation_map(), 1)
    before_version, before_hours = _snapshot()

    def boom(*a, **k):
        raise RuntimeError("simulated disk failure")

    monkeypatch.setattr(service, "recompute_hours", boom)

    with pytest.raises(RuntimeError):
        service.submit_obligation(
            "r", "2026-09-01", obligation_map(**{"8": ["team-1", "team-2"]}), 2
        )

    monkeypatch.undo()

    # 版号 2 没有落库：最新仍是 v1，且可以再次用 v2 提交
    assert service.get_obligation("r", "2026-09-01")["version"] == 1
    after_version, after_hours = _snapshot()
    assert after_version == before_version == 1
    assert after_hours == before_hours

    resp = service.submit_obligation(
        "r", "2026-09-01", obligation_map(**{"8": ["team-1", "team-2"]}), 2
    )
    assert resp["version"] == 2


def test_failed_report_write_rolls_back(monkeypatch):
    service.submit_obligation("r", "2026-09-02", obligation_map(), 1)

    def boom(*a, **k):
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(service, "recompute_hours", boom)
    with pytest.raises(RuntimeError):
        service.submit_report("r", "2026-09-02", "team-1", {}, 1)
    monkeypatch.undo()

    # 报单 v1 被回滚，因此现在提交 v1 仍应成功（而不是 409）
    resp = service.submit_report("r", "2026-09-02", "team-1", {}, 1)
    assert resp["version"] == 1


def test_api_returns_500_and_keeps_state(raw_client, monkeypatch):
    base = "/api/sections/r2/days/2026-09-03"
    r = raw_client.put(base + "/obligation", json={"version": 1, "default_teams": ["t1"]})
    assert r.status_code == 200
    before = raw_client.get(base + "/daily-report").json()

    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(service, "recompute_hours", boom)
    r = raw_client.put(
        base + "/obligation",
        json={"version": 2, "default_teams": ["t1", "t2"]},
    )
    assert r.status_code == 500

    after = raw_client.get(base + "/daily-report").json()
    assert after["obligation_version"] == 1
    assert after["hours"] == before["hours"]

    # 数据库没有被毒化：恢复后正常服务，旧版号仍冲突
    monkeypatch.undo()
    r = raw_client.put(base + "/obligation", json={"version": 1, "default_teams": ["t1"]})
    assert r.status_code == 409
