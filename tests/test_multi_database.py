"""同进程多套库隔离：文件库 + 演练内存库 + 第二套内存库，互不串库。

覆盖需求：
- 每套 API 只用创建时选定的库受理应报表/报单、核对版号、更新与查询物化日报；
- 同一河段+日期+队伍可在两库各自从第 1 版填报；
- 再开一套内存库，先开的内存库仍能查到原结果；
- 一套库的写事务未结束时，另一套独立库仍能完成填报与查询。
"""
from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient

from app import db
from app.errors import NotFound, VersionConflict
from app.main import create_app

DAY = "2026-07-15"
SECTION = "shared-reach"
BASE = f"/api/sections/{SECTION}/days/{DAY}"


def _put_obligation(client, team="team-1", version=None):
    body: dict = {"default_teams": [team]}
    if version is not None:
        body["version"] = version
    return client.put(BASE + "/obligation", json=body)


def _put_report(client, team, version=None):
    body: dict = {"empty_hours": "all"}
    if version is not None:
        body["version"] = version
    return client.put(BASE + f"/reports/{team}", json=body)


@pytest.fixture()
def file_app(tmp_path):
    application = create_app(str(tmp_path / "file.db"))
    with TestClient(application) as c:
        yield c


@pytest.fixture()
def memory_apps():
    """两套独立内存库 app（drill-1 先开，drill-2 后开）。"""
    app1 = create_app(":memory:")
    app2 = create_app(":memory:")
    with TestClient(app1) as c1, TestClient(app2) as c2:
        yield c1, c2


# --------------------------------------------------------------- 文件库 vs 内存库

def test_file_and_memory_databases_are_independent(file_app, memory_apps):
    drill, _ = memory_apps

    # 文件库先从 v1 填报
    assert _put_obligation(file_app, team="file-team", version=1).status_code == 200
    assert _put_report(file_app, "file-team", version=1).status_code == 200

    # 演练内存库对同一河段+日期也能从 v1 填报（版号序列各自独立）
    assert _put_obligation(drill, team="drill-team", version=1).status_code == 200
    assert _put_report(drill, "drill-team", version=1).status_code == 200

    # 文件库接口仍查得到原日报，且内容是文件库的
    rep = file_app.get(BASE + "/daily-report").json()
    assert rep["obligation_version"] == 1
    assert rep["hours_by_hour"]["0"]["missing_teams"] == []  # file-team 已零报

    ob = file_app.get(BASE + "/obligation").json()
    assert ob["hours"]["0"] == ["file-team"]

    # 演练库是自己的数据：负责队伍不同
    drill_ob = drill.get(BASE + "/obligation").json()
    assert drill_ob["hours"]["0"] == ["drill-team"]

    # 两库各自再报 v2 都成功（互不借用版号）
    assert _put_obligation(file_app, team="file-team", version=2).status_code == 200
    assert _put_obligation(drill, team="drill-team", version=2).status_code == 200
    assert file_app.get(BASE + "/obligation").json()["version"] == 2
    assert drill.get(BASE + "/obligation").json()["version"] == 2


def test_version_conflict_is_scoped_per_database(file_app, memory_apps):
    drill, _ = memory_apps
    assert _put_obligation(file_app, version=1).status_code == 200
    assert _put_obligation(drill, version=1).status_code == 200

    # 文件库里 v1 已存在 -> 409；演练库同样 v1 也 409（各自计数）
    assert _put_obligation(file_app, version=1).status_code == 409
    assert _put_obligation(drill, version=1).status_code == 409
    # 文件库的 v2 不影响演练库：演练库仍可正常自增到 v2
    assert drill.put(BASE + "/obligation", json={"default_teams": ["team-1"]}).status_code == 200


def test_writes_to_memory_db_never_land_in_file_db(file_app, memory_apps):
    drill, _ = memory_apps
    # 文件库什么都没报
    assert file_app.get(BASE + "/daily-report").status_code == 404

    # 演练库完整填报
    assert _put_obligation(drill, version=1).status_code == 200
    assert _put_report(drill, "team-1", version=1).status_code == 200
    assert drill.get(BASE + "/daily-report").status_code == 200

    # 文件库依然没有数据（续报没有写进文件库，反之亦然）
    assert file_app.get(BASE + "/daily-report").status_code == 404
    assert file_app.get(
        "/api/reports", params={"section": SECTION, "day": DAY, "team": "team-1"}
    ).status_code == 404


def test_same_team_starts_at_version_one_in_each_database(file_app, memory_apps):
    drill, _ = memory_apps
    team = "team-7"
    assert _put_report(file_app, team, version=1).status_code == 200
    assert _put_report(drill, team, version=1).status_code == 200

    # 同一队伍在两库各报 v2 都被受理
    assert _put_report(file_app, team, version=2).status_code == 200
    assert _put_report(drill, team, version=2).status_code == 200
    # 再报 v1：两库都冲突
    assert _put_report(file_app, team, version=1).status_code == 409
    assert _put_report(drill, team, version=1).status_code == 409


# --------------------------------------------------------------- 两套内存库并存

def test_two_in_memory_databases_keep_separate_data(memory_apps):
    drill1, drill2 = memory_apps

    assert _put_obligation(drill1, team="first-team", version=1).status_code == 200
    assert _put_report(drill1, "first-team", version=1).status_code == 200

    # 后开第二套内存库并填报
    assert _put_obligation(drill2, team="second-team", version=1).status_code == 200

    # 先开的内存库仍能查到原结果，且没有被第二套覆盖
    rep1 = drill1.get(BASE + "/daily-report").json()
    assert rep1["summary"]["zero_hours"] == 24
    assert drill1.get(BASE + "/obligation").json()["hours"]["0"] == ["first-team"]

    # 第二套内存库是独立数据，且看不到第一套的报单
    assert drill2.get(BASE + "/obligation").json()["hours"]["0"] == ["second-team"]
    assert drill2.get(
        "/api/reports", params={"section": SECTION, "day": DAY, "team": "first-team"}
    ).status_code == 404
    # 第二套没交单 => 缺报
    h0 = drill2.get(BASE + "/hours/0").json()
    assert h0["status"] == "missing" and h0["missing_teams"] == ["second-team"]


def test_each_memory_database_has_own_anchor_and_uri():
    d1 = db.create_database(":memory:")
    d2 = db.create_database(":memory:")
    try:
        assert d1 is not d2
        assert d1._mem_uri != d2._mem_uri  # 独占命名的共享内存库
        d1.write_transaction  # 可独立打开事务
        with d1.write_transaction() as conn:
            conn.execute(
                "INSERT INTO obligation_versions VALUES ('x','2026-01-01',1,'{}','t')"
            )
        # d2 看不到 d1 的数据
        with d2.read_connection() as conn:
            assert conn.execute(
                "SELECT COUNT(*) AS n FROM obligation_versions"
            ).fetchone()["n"] == 0
    finally:
        d1.close()
        d2.close()


# --------------------------------------------------------------- 写事务并发不互斥

def test_open_write_transaction_in_one_db_does_not_block_other_db(tmp_path):
    """A 库写事务持锁未提交时，B 库仍能完成填报与查询（每库独立写锁）。"""
    db_a = db.create_database(str(tmp_path / "a.db"))
    db_b = db.create_database(":memory:")
    errors: list[Exception] = []
    entered = threading.Event()
    release = threading.Event()

    def long_writer():
        try:
            with db_a.write_transaction() as conn:
                conn.execute(
                    "INSERT INTO obligation_versions "
                    "VALUES ('locked','2026-01-01',1,'{}','t')"
                )
                entered.set()
                # 模拟写事务还没结束（等待外部放行才 COMMIT）
                if not release.wait(timeout=10):
                    raise TimeoutError("release 未被置位")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    t = threading.Thread(target=long_writer)
    t.start()
    assert entered.wait(timeout=5), "A 库事务未在预期时间内进入"

    # B 库是独立实例 + 独立锁：完整走完一次填报（含写事务）和查询
    from app import service

    hours = {str(h): ["team-b"] for h in range(24)}
    resp = service.submit_obligation("other", DAY, hours, 1, database=db_b)
    assert resp["version"] == 1
    service.submit_report(
        "other", DAY, "team-b", {str(h): [] for h in range(24)}, 1, database=db_b
    )
    report = service.get_daily_report("other", DAY, database=db_b)
    assert report["summary"]["zero_hours"] == 24

    # A 库在事务提交前，对外仍读不到未提交数据（连接视角的事务隔离）
    with pytest.raises(NotFound):
        service.get_obligation("locked", "2026-01-01", database=db_a)

    release.set()
    t.join(timeout=10)
    assert not t.is_alive()
    assert errors == []

    # 提交后 A 库数据可见
    assert service.get_obligation("locked", "2026-01-01", database=db_a)["version"] == 1
    db_a.close()
    db_b.close()


def test_concurrent_writes_to_two_databases_both_succeed(tmp_path):
    """两个线程分别写两套独立库，互不阻塞、各自版号从 1 开始。"""
    from app import service

    d1 = db.create_database(str(tmp_path / "c1.db"))
    d2 = db.create_database(":memory:")
    hours = {str(h): ["t"] for h in range(24)}
    results: dict[str, int] = {}
    barrier = threading.Barrier(2)

    def writer(name: str, database: db.Database):
        barrier.wait()
        resp = service.submit_obligation("sec", DAY, hours, 1, database=database)
        results[name] = resp["version"]

    t1 = threading.Thread(target=writer, args=("d1", d1))
    t2 = threading.Thread(target=writer, args=("d2", d2))
    t1.start(); t2.start()
    t1.join(10); t2.join(10)
    assert results == {"d1": 1, "d2": 1}
    assert service.get_obligation("sec", DAY, database=d1)["version"] == 1
    assert service.get_obligation("sec", DAY, database=d2)["version"] == 1
    d1.close(); d2.close()


# --------------------------------------------------------------- service 直调同样隔离

def test_service_layer_uses_explicit_database(tmp_path):
    from app import service

    d1 = db.create_database(str(tmp_path / "s1.db"))
    d2 = db.create_database(":memory:")
    hours = {str(h): ["t1"] for h in range(24)}

    service.submit_obligation("s", DAY, hours, 1, database=d1)
    service.submit_obligation("s", DAY, hours, 1, database=d2)

    assert service.get_daily_report("s", DAY, database=d1)["obligation_version"] == 1
    assert service.get_daily_report("s", DAY, database=d2)["obligation_version"] == 1

    # d1 再报 v2 不影响 d2 的版号序列：d2 最新仍是 v1，
    # 因此 d2 重报 v1 仍冲突，而可以正常自增到 v2。
    service.submit_obligation("s", DAY, hours, 2, database=d1)
    with pytest.raises(VersionConflict):
        service.submit_obligation("s", DAY, hours, 1, database=d2)
    assert service.submit_obligation("s", DAY, hours, database=d2)["version"] == 2
    d1.close(); d2.close()
