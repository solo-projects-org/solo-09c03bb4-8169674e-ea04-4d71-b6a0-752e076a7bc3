"""测试夹具：每个用例使用独立的全新内存库，app 与 service 直调共用同一实例。"""
from __future__ import annotations

import os
import tempfile

# 必须在 import app 之前指定一个可写的临时库，避免污染工作区。
_BOOT_DIR = tempfile.mkdtemp(prefix="flood-boot-")
os.environ.setdefault("FLOOD_DB_PATH", os.path.join(_BOOT_DIR, "boot.db"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest.fixture(autouse=True)
def database():
    """每用例一套全新独立内存库，并设为模块默认库（service 直调走它）。

    autouse 保证即使只用 monkeypatch、不请求 client 的用例，
    也不会沿用上一用例已关闭的默认库。
    """
    instance = db.create_database(":memory:")
    db.set_default(instance)
    yield instance
    instance.close()


@pytest.fixture()
def app(database):
    # 复用 autouse 实例：HTTP 路由与本用例的 service 直调必然是同一套库。
    # 注入的库由 database 夹具管理生命周期，app shutdown 不会关闭它。
    return create_app(database=database)


@pytest.fixture()
def client(app):
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def raw_client(app):
    """不重新抛出服务端异常，用于验证 500 + 回滚。"""
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
