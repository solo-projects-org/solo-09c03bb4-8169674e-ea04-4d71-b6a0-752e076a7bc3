"""完整 HTTP 链路：多种路径风格、简写、错误码与中文标识。"""
from __future__ import annotations

DAY = "2026-07-15"
BASE = f"/api/sections/demo-reach/days/{DAY}"


def _full_empty_hours_except(*omit: int) -> list[int]:
    omitted = set(omit)
    return [h for h in range(24) if h not in omitted]


def test_health_and_root(client):
    assert client.get("/healthz").json()["status"] == "ok"
    assert client.get("/").status_code == 200


def test_full_flood_day_scenario_over_http(client):
    # 1) 应报表：兜底一队；8 时双队；9 时二队；10 时一+三；11 时一+二+三
    ob = {
        "version": 1,
        "default_teams": ["team-1"],
        "hours": {
            "8": ["team-1", "team-2"],
            "9": ["team-2"],
            "10": ["team-1", "team-3"],
            "11": ["team-1", "team-2", "team-3"],
        },
    }
    r = client.put(BASE + "/obligation", json=ob)
    assert r.status_code == 200, r.text
    assert r.json()["recomputed_hours"] == list(range(24))

    # 重复同版号 => 409
    assert client.put(BASE + "/obligation", json=ob).status_code == 409

    # 2) 一队：全天零报，设置 8/10/11 时险情
    t1 = {
        "version": 1,
        "empty_hours": "all",
        "hours": {
            "8": [{"number": "X-8", "level": 2}],
            "10": [{"number": "X-10", "level": 2}],
            "11": [{"number": "X-11", "level": 1}],
        },
    }
    assert client.put(BASE + "/reports/team-1", json=t1).status_code == 200

    # 二队：显式零报除 9 时外的所有小时（9 时漏填）；8 时同号同级；11 时等级冲突
    t2 = {
        "version": 1,
        "empty_hours": _full_empty_hours_except(9),
        "hours": {
            "8": [{"danger_id": "X-8", "grade": "2"}],
            "11": [{"id": "X-11", "level": 2}],
        },
    }
    r = client.put(BASE + "/reports/team-2", json=t2)
    assert r.status_code == 200

    # 三队：10 时给出不同等级（冲突）；11 时漏填；其余零报
    t3 = {
        "version": 1,
        "empty_hours": _full_empty_hours_except(11),
        "hours": {"10": [{"number": "X-10", "level": 3}]},
    }
    assert client.put(BASE + "/reports/team-3", json=t3).status_code == 200

    rep = client.get(BASE + "/daily-report").json()
    by = rep["hours_by_hour"]

    assert by["3"]["status"] == "ok" and by["3"]["danger_count"] == 0
    assert by["5"]["status"] == "ok" and by["5"]["danger_count"] == 0

    h8 = by["8"]
    assert h8["status"] == "ok" and h8["danger_count"] == 1

    h9 = by["9"]
    assert h9["status"] == "missing" and h9["missing_teams"] == ["team-2"]
    assert h9["danger_count"] is None

    h10 = by["10"]
    assert h10["status"] == "conflict"
    assert h10["conflict_numbers"] == ["X-10"]
    assert h10["danger_count"] is None

    h11 = by["11"]
    assert h11["status"] == "missing_and_conflict"
    assert h11["missing_teams"] == ["team-3"]
    assert h11["conflict_numbers"] == ["X-11"]
    assert h11["danger_count"] is None

    # 单小时路由与 ?hour= 过滤
    assert client.get(BASE + "/hours/9").json()["missing_teams"] == ["team-2"]
    filtered = client.get(BASE + "/daily-report?hour=10").json()
    assert len(filtered["hours"]) == 1
    assert filtered["hours"][0]["conflict_numbers"] == ["X-10"]

    # 3) 更正：5 时给 team-1 加 team-2；team-2 最新报单 5 时是零报 => 转 ok
    corr = {
        "version": 2,
        "default_teams": ["team-1"],
        "hours": {
            "5": ["team-1", "team-2"],
            "8": ["team-1", "team-2"],
            "9": ["team-2"],
            "10": ["team-1", "team-3"],
            "11": ["team-1", "team-2", "team-3"],
        },
    }
    r = client.put(BASE + "/obligation", json=corr)
    assert r.status_code == 200
    assert r.json()["recomputed_hours"] == [5]
    h5 = client.get(BASE + "/hours/5").json()
    assert h5["status"] == "ok" and h5["danger_count"] == 0

    # 4) team-1 v2：只把 8 时改成空清单，其余内容不变
    t1v2 = {
        "version": 2,
        "empty_hours": "all",
        "hours": {
            "8": [],
            "10": [{"number": "X-10", "level": 2}],
            "11": [{"number": "X-11", "level": 1}],
        },
    }
    r = client.put(BASE + "/reports/team-1", json=t1v2)
    assert r.status_code == 200
    assert r.json()["recomputed_hours"] == [8]
    # team-2 在 8 时仍报 X-8/2，故去重后 1 个
    assert client.get(BASE + "/hours/8").json()["danger_count"] == 1


def test_flat_query_and_body_identifier_routes(client):
    r = client.put(
        "/api/obligations?section=flat-reach&day=2026-08-08",
        json={"default_teams": ["a"]},
    )
    assert r.status_code == 200, r.text

    r = client.put(
        "/api/reports",
        json={
            "section": "flat-reach",
            "date": "2026-08-08",
            "team": "a",
            "empty_hours": "all",
        },
    )
    assert r.status_code == 200, r.text

    r = client.get("/api/daily-report?section=flat-reach&date=2026-08-08")
    assert r.status_code == 200
    assert r.json()["summary"]["zero_hours"] == 24

    r = client.get("/api/hour?section=flat-reach&day=2026-08-08&hour=0")
    assert r.status_code == 200 and r.json()["danger_count"] == 0

    # 通用 /api/reports GET：带 team 查队报
    r = client.get("/api/reports?section=flat-reach&day=2026-08-08&team=a")
    assert r.status_code == 200 and r.json()["version"] == 1


def test_post_method_aliases_work(client):
    r = client.post(
        "/api/obligation",
        json={"section": "post-reach", "day": "2026-01-01", "default_teams": ["t"]},
    )
    assert r.status_code == 200
    r = client.post(
        "/api/report",
        json={
            "section": "post-reach",
            "day": "2026-01-01",
            "team": "t",
            "hours": {"0": []},
        },
    )
    assert r.status_code == 200
    # 0 时零报，其余 23 小时缺报
    rep = client.get("/api/daily?section=post-reach&day=2026-01-01").json()
    assert rep["hours_by_hour"]["0"]["status"] == "ok"
    assert rep["summary"]["missing_hours"] == 23


def test_chinese_identifiers_and_payload_keys(client):
    r = client.put(
        "/api/obligations",
        json={
            "section": "清河三段",
            "日期": "2026-07-15",
            "default_teams": ["巡查一队"],
        },
    )
    assert r.status_code == 200, r.text
    r = client.put(
        "/api/reports",
        json={
            "section": "清河三段",
            "day": "2026-07-15",
            "team": "巡查一队",
            "empty_hours": "all",
            "hours": {"8": [{"险情号": "险-001", "等级": "重大"}]},
        },
    )
    assert r.status_code == 200, r.text
    h8 = client.get(
        "/api/hour",
        params={"section": "清河三段", "day": "2026-07-15", "hour": 8},
    ).json()
    assert h8["status"] == "ok"
    assert h8["dangers"] == [{"number": "险-001", "level": "重大"}]


def test_missing_obligation_returns_404(client):
    r = client.get("/api/sections/nope/days/2026-01-01/daily-report")
    assert r.status_code == 404
    assert "detail" in r.json()


def test_invalid_payload_returns_422(client):
    r = client.put("/api/sections/x/days/2026-01-01/obligation", json={"hours": {"8": []}})
    assert r.status_code == 422
    r = client.put("/api/sections/x/days/not-a-date/obligation", json={"default_teams": ["a"]})
    assert r.status_code == 422
    r = client.put("/api/sections/x/days/2026-01-01/obligation", json={"default_teams": []})
    assert r.status_code == 422


def test_openapi_schema_generates(client):
    r = client.get("/openapi.json")
    assert r.status_code == 200
    assert "河段防汛日报 API" in r.json()["info"]["title"]
