"""测试夹具：每个用例使用独立的临时 SQLite 文件。"""
from __future__ import annotations

import os
import tempfile

# 必须在 import app 之前指定一个可写的临时库，避免污染工作区。
_BOOT_DIR = tempfile.mkdtemp(prefix="flood-boot-")
os.environ.setdefault("FLOOD_DB_PATH", os.path.join(_BOOT_DIR, "boot.db"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db(tmp_path):
    db.init_db(str(tmp_path / "flood-test.db"))
    yield


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def raw_client():
    """不重新抛出服务端异常，用于验证 500 + 回滚。"""
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
