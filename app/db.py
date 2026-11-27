"""SQLite 连接、表结构与事务辅助。

每个 :class:`Database` 实例持有完全独立的状态（库路径 / 内存 anchor /
写锁），因此同一进程里可以用多个 ``Database`` 同时承载多套 API，互不串库：

- 文件库之间：路径独立，各用各的连接与写锁；
- 内存库之间：每个实例一个独占命名的共享 cache 内存库 + 常驻 anchor 连接；
- 写锁是**每库一把** RLock：A 库写事务未提交时，B 库的填报与查询照常进行。

写事务使用库内 RLock + BEGIN IMMEDIATE 串行化；
“写新版单 + 增量重算小时结果”在同一个事务内提交，
任何一步失败都会 ROLLBACK，保留原状。

模块级函数（``init_db`` / ``connect`` / ``write_transaction`` 等）保留给
历史调用方与直接调用 ``app.service`` 的脚本，作用于“默认库”；
多套 API 并存时请显式持有各自的 :class:`Database` 实例，不要依赖默认库。
"""
from __future__ import annotations

import sqlite3
import threading
import uuid
from contextlib import contextmanager
from typing import Iterator

from .config import resolve_db_path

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


class Database:
    """一套独立的 SQLite 库（文件或独占内存库），自带连接工厂与写锁。"""

    def __init__(self, path: str | None = None) -> None:
        resolved = resolve_db_path(path)
        self.path: str = resolved
        # 每库一把写锁：一个库的长事务不阻塞其它独立库。
        self._write_lock = threading.RLock()
        self._closed = False

        # :memory: 库跨连接共享需要：一个常驻 anchor 连接 + 共享 cache URI。
        self._mem_uri: str | None = None
        self._mem_anchor: sqlite3.Connection | None = None
        if resolved == ":memory:":
            # 每个实例使用独立命名的共享内存库，多套内存库天然隔离。
            self._mem_uri = (
                f"file:floodmem_{uuid.uuid4().hex}?mode=memory&cache=shared"
            )
            self._mem_anchor = sqlite3.connect(
                self._mem_uri,
                uri=True,
                check_same_thread=False,
                isolation_level=None,
            )
            self._mem_anchor.row_factory = sqlite3.Row
            self._mem_anchor.executescript(SCHEMA)
            self._mem_anchor.commit()
        else:
            conn = self.connect()
            try:
                conn.executescript(SCHEMA)
                conn.commit()
                # WAL 持久化在库文件上，切到 WAL 后读写互不阻塞。
                conn.execute("PRAGMA journal_mode=WAL")
                conn.commit()
            finally:
                conn.close()

    # ------------------------------------------------------------------ 连接
    @property
    def is_memory(self) -> bool:
        return self.path == ":memory:"

    def connect(self) -> sqlite3.Connection:
        """开一条属于本库的新连接；调用方负责关闭。"""
        if self._closed:
            raise RuntimeError("Database 已关闭，不能再建立连接")
        if self.is_memory:
            assert self._mem_uri is not None
            conn = sqlite3.connect(
                self._mem_uri,
                uri=True,
                timeout=30.0,
                isolation_level=None,
                check_same_thread=False,
            )
        else:
            conn = sqlite3.connect(self.path, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("PRAGMA foreign_keys=ON")
        if not self.is_memory:
            conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    # ------------------------------------------------------------------ 事务
    @contextmanager
    def write_transaction(self) -> Iterator[sqlite3.Connection]:
        """串行写事务：BEGIN IMMEDIATE ... COMMIT，异常 ROLLBACK。"""
        with self._write_lock:
            conn = self.connect()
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
    def read_connection(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    # ------------------------------------------------------------------ 生命周期
    def close(self) -> None:
        """释放本库资源（内存库关闭 anchor 后数据即销毁）；幂等。"""
        if self._closed:
            return
        self._closed = True
        if self._mem_anchor is not None:
            try:
                self._mem_anchor.close()
            except sqlite3.Error:
                pass
            self._mem_anchor = None
            self._mem_uri = None

    def __repr__(self) -> str:  # pragma: no cover - 调试辅助
        kind = "memory" if self.is_memory else f"file:{self.path}"
        return f"<Database {kind} closed={self._closed}>"


def create_database(path: str | None = None) -> Database:
    """创建一套独立库（不影响默认库，也不影响任何已存在的实例）。"""
    return Database(path)


# ----------------------------------------------------------------------
# 模块级“默认库”兼容层：保留 init_db / connect / write_transaction 等旧 API，
# 供历史脚本与直接调用 app.service 的测试使用。多套 API 并存时不要依赖它。
# ----------------------------------------------------------------------

_default_lock = threading.RLock()
_default_db: Database | None = None


def get_default() -> Database:
    global _default_db
    with _default_lock:
        if _default_db is None:
            _default_db = Database()
        return _default_db


def set_default(database: Database) -> Database:
    """替换默认库（create_app 会调用，使模块级 app / 旧脚本指向新建库）。"""
    global _default_db
    with _default_lock:
        _default_db = database
    return database


def init_db(path: str | None = None) -> Database:
    """初始化默认库并建表（幂等语义：每次得到一套全新的默认库实例）。

    返回 :class:`Database`，便于调用方直接持有。历史上返回路径字符串的
    调用方不受影响（本函数返回值此前无人使用）。
    """
    return set_default(Database(path))


def get_db_path() -> str:
    return get_default().path


def connect() -> sqlite3.Connection:
    return get_default().connect()


@contextmanager
def write_transaction() -> Iterator[sqlite3.Connection]:
    """默认库的串行写事务（兼容旧签名，实际委托给默认 Database 实例）。"""
    with get_default().write_transaction() as conn:
        yield conn


@contextmanager
def read_connection() -> Iterator[sqlite3.Connection]:
    with get_default().read_connection() as conn:
        yield conn
