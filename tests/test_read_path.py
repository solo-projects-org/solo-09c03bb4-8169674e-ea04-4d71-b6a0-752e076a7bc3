"""查日报不重扫报单：GET 路径产生的 SQL 不得访问 report_versions。"""
from __future__ import annotations

from app import db, service
from helpers import obligation_map, zero_report


def test_daily_report_selects_only_materialized_tables(client, monkeypatch):
    service.submit_obligation("r", "2026-10-01", obligation_map(**{"8": ["t1", "t2"]}), 1)
    service.submit_report("r", "2026-10-01", "t1", zero_report(), 1)
    service.submit_report("r", "2026-10-01", "t2", zero_report(), 1)

    orig_connect = db.Database.connect
    statements: list[str] = []

    def spying_connect(self):
        conn = orig_connect(self)
        conn.set_trace_callback(lambda sql: statements.append(sql))
        return conn

    monkeypatch.setattr(db.Database, "connect", spying_connect)

    resp = client.get("/api/sections/r/days/2026-10-01/daily-report")
    assert resp.status_code == 200
    assert len(resp.json()["hours"]) == 24

    accessed_report_table = [s for s in statements if "report_versions" in s]
    assert accessed_report_table == [], f"查日报重扫了报单: {accessed_report_table}"
    # 确实读了物化结果表
    assert any("hourly_result" in s for s in statements)


def test_single_hour_also_uses_materialized_table(client, monkeypatch):
    service.submit_obligation("r", "2026-10-02", obligation_map(), 1)

    orig_connect = db.Database.connect
    statements: list[str] = []

    def spying_connect(self):
        conn = orig_connect(self)
        conn.set_trace_callback(lambda sql: statements.append(sql))
        return conn

    monkeypatch.setattr(db.Database, "connect", spying_connect)
    resp = client.get("/api/sections/r/days/2026-10-02/hours/3")
    assert resp.status_code == 200
    assert not [s for s in statements if "report_versions" in s]
