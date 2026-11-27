"""SQLite 连接、表结构与事务辅助。

写事务使用进程内 RLock + BEGIN IMMEDIATE 串行化；
“写新版单 + 增量重算小时结果”在同一个事务内提交，
任何一步失败都会 ROLLBACK，保留原状。
"""
from __future__ import annotations

import sqlite3
import threading
import uuid
from contextlib import contextmanager
from typing import Iterator

from .config import resolve_db_path

_write_lock = threading.RLock()
_db_path: str | None = None

# :memory: 库跨连接共享需要：一个常驻 anchor 连接 + 共享 cache URI。
_mem_uri: str | None = None
_mem_anchor: sqlite3.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS obligation_versions (
    section      TEXT NOT NULL,
    day          TEXT NOT NULL,              -- UTC 日 YYYY-MM-DD
    version      INTEGER NOT NULL,
    hours_json   TEXT NOT NULL,              -- {"0": ["team-a", ...], ...} 全 24 小时
    created_at   TEXT NOT NULL,
    PRIMARY KEY (section, day, version)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS report_versions (
    section      TEXT NOT NULL,
    day          TEXT NOT NULL,
    team         TEXT NOT NULL,
    version      INTEGER NOT NULL,
    hours_json   TEXT NOT NULL,              -- 仅含显式填报的小时；缺键=漏填
    created_at   TEXT NOT NULL,
    PRIMARY KEY (section, day, team, version)
) WITHOUT ROWID;

-- 物化的逐小时日报读模型：查日报只 SELECT 这张表，不重扫报单。
CREATE TABLE IF NOT EXISTS hourly_result (
    section             TEXT NOT NULL,
    day                 TEXT NOT NULL,
    hour                INTEGER NOT NULL,
    obligation_version  INTEGER NOT NULL,
    status              TEXT NOT NULL,       -- ok | missing | conflict | missing_and_conflict
    danger_count        INTEGER,             -- 异常小时为 NULL，绝不保留旧数/记 0
    result_json         TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    PRIMARY KEY (section, day, hour)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS idx_report_latest
    ON report_versions (section, day, team, version DESC);
"""


def init_db(path: str | None = None) -> str:
    """初始化全局数据库路径并建表（幂等）。"""
    global _db_path, _mem_uri, _mem_anchor

    # 重新初始化时释放旧的内存 anchor；文件库无需特别处理。
    if _mem_anchor is not None:
        try:
            _mem_anchor.close()
        except sqlite3.Error:
            pass
        _mem_anchor = None
        _mem_uri = None

    raw = path if path is not None else None
    resolved = resolve_db_path(raw)
    _db_path = resolved

    if resolved == ":memory:":
        # 每个 init 使用独立命名的共享内存库，保证 create_app(":memory:") 得到干净库。
        _mem_uri = f"file:floodmem_{uuid.uuid4().hex}?mode=memory&cache=shared"
        _mem_anchor = sqlite3.connect(
            _mem_uri, uri=True, check_same_thread=False, isolation_level=None
        )
        _mem_anchor.row_factory = sqlite3.Row
        _mem_anchor.executescript(SCHEMA)
        _mem_anchor.commit()
        return resolved

    conn = connect()
    try:
        conn.executescript(SCHEMA)
        conn.commit()
        # WAL 持久化在库文件上，切到 WAL 后读写互不阻塞。
        conn.execute("PRAGMA journal_mode=WAL")
        conn.commit()
    finally:
        conn.close()
    return _db_path


def get_db_path() -> str:
    if _db_path is None:
        init_db()
    assert _db_path is not None
    return _db_path


def connect() -> sqlite3.Connection:
    if _db_path is None:
        init_db()
    assert _db_path is not None
    if _db_path == ":memory:":
        assert _mem_uri is not None
        conn = sqlite3.connect(
            _mem_uri, uri=True, timeout=30.0, isolation_level=None, check_same_thread=False
        )
    else:
        conn = sqlite3.connect(_db_path, timeout=30.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    if _db_path != ":memory:":
        conn.execute("PRAGMA synchronous=NORMAL")
    return conn


@contextmanager
def write_transaction() -> Iterator[sqlite3.Connection]:
    """串行写事务：BEGIN IMMEDIATE ... COMMIT，异常 ROLLBACK。"""
    with _write_lock:
        conn = connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()


@contextmanager
def read_connection() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()
