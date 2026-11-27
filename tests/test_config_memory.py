"""内存库与环境变量配置的兼容性。"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import _from_database_url
from app.main import create_app


def test_shared_in_memory_database_works_across_connections():
    # 用例结束后由 conftest 的 autouse fresh_db 重新指向临时文件库
    app = create_app(":memory:")
    with TestClient(app) as c:
        r = c.put(
            "/api/sections/mem/days/2026-01-01/obligation",
            json={"default_teams": ["a"]},
        )
        assert r.status_code == 200
        r = c.put(
            "/api/sections/mem/days/2026-01-01/reports/a",
            json={"empty_hours": "all"},
        )
        assert r.status_code == 200
        rep = c.get("/api/daily-report?section=mem&day=2026-01-01").json()
        assert rep["summary"]["zero_hours"] == 24


def test_database_url_parsing():
    assert _from_database_url("sqlite:///:memory:") == ":memory:"
    assert _from_database_url("sqlite:////tmp/a.db") == "/tmp/a.db"
    assert _from_database_url("sqlite:///data/flood.db") == "data/flood.db"
