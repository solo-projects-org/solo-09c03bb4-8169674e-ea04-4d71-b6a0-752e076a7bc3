"""补充场景：先交单后下应报表、包装请求体、裸日路径、自增版号。"""
from __future__ import annotations

from app import service
from helpers import obligation_map


def test_reports_can_arrive_before_obligation(client):
    # 先交单（此时还没有应报表，不做重算）
    r = client.put(
        "/api/sections/pre-reach/days/2026-05-05/reports/team-1",
        json={"version": 7, "empty_hours": "all",
              "hours": {"8": [{"number": "X1", "level": 2}]}},
    )
    assert r.status_code == 200
    assert r.json()["daily_report"] is None

    # 后下应报表：首次物化全 24 小时并采到已有报单
    r = client.put(
        "/api/sections/pre-reach/days/2026-05-05/obligation",
        json={"version": 1, "default_teams": ["team-1"]},
    )
    assert r.status_code == 200
    h8 = client.get("/api/sections/pre-reach/days/2026-05-05/hours/8").json()
    assert h8["status"] == "ok" and h8["danger_count"] == 1
    h3 = client.get("/api/sections/pre-reach/days/2026-05-05/hours/3").json()
    assert h3["danger_count"] == 0


def test_wrapped_payload_with_inner_version_and_defaults(client):
    r = client.put(
        "/api/obligations?section=wrap-reach&day=2026-03-03",
        json={"obligation": {"version": 3, "default_teams": ["a", "b"]}},
    )
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 3
    ob = client.get("/api/obligation?section=wrap-reach&day=2026-03-03").json()
    assert ob["hours"]["12"] == ["a", "b"]

    # 包装层里的 version 也要被识别为递增控制
    r = client.put(
        "/api/obligations?section=wrap-reach&day=2026-03-03",
        json={"obligation": {"version": 3, "default_teams": ["a", "b"]}},
    )
    assert r.status_code == 409


def test_auto_assigned_versions_increase(client):
    url = "/api/sections/auto/days/2026-04-04/obligation"
    assert client.put(url, json={"default_teams": ["a"]}).json()["version"] == 1
    assert client.put(url, json={"default_teams": ["a"]}).json()["version"] == 2


def test_bare_day_path_returns_daily_report(client):
    service.submit_obligation("bare", "2026-02-02", obligation_map(), 1)
    r = client.get("/api/sections/bare/days/2026-02-02")
    assert r.status_code == 200
    assert len(r.json()["hours"]) == 24


def test_blank_report_form_is_all_missing_not_422(client):
    client.put(
        "/api/sections/blank/days/2026-06-06/obligation",
        json={"default_teams": ["a", "b"]},
    )
    # 只有版号、没有任何小时内容 => 整份漏填，受理为 v1
    r = client.put("/api/sections/blank/days/2026-06-06/reports/a", json={"version": 1})
    assert r.status_code == 200, r.text
    h8 = client.get("/api/sections/blank/days/2026-06-06/hours/8").json()
    # a 漏填、b 未交单 => 两队都缺
    assert h8["status"] == "missing"
    assert h8["missing_teams"] == ["a", "b"]
    assert h8["danger_count"] is None


def test_empty_hours_object_is_all_missing(client):
    client.put(
        "/api/sections/blank2/days/2026-06-06/obligation",
        json={"default_teams": ["a"]},
    )
    r = client.put(
        "/api/sections/blank2/days/2026-06-06/reports/a", json={"hours": {}}
    )
    assert r.status_code == 200
    assert client.get("/api/sections/blank2/days/2026-06-06/hours/1").json()["status"] == "missing"


def test_hour_out_of_range_is_422_or_404(client):
    service.submit_obligation("bare2", "2026-02-03", obligation_map(), 1)
    r = client.get("/api/sections/bare2/days/2026-02-03/hours/25")
    assert r.status_code == 422
    r = client.get("/api/hour?section=bare2&day=2026-02-03&hour=abc")
    assert r.status_code == 422
