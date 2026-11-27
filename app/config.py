"""配置：SQLite 路径可通过环境变量覆盖。

优先级：FLOOD_DB_PATH > DB_PATH > DATABASE_URL（识别 sqlite:// 形式）> data/flood.db
"""
from __future__ import annotations

import os
from pathlib import Path


def _from_database_url(url: str) -> str | None:
    u = url.strip()
    if not u.startswith("sqlite"):
        return None
    if ":memory:" in u:
        return ":memory:"
    # 绝对路径四斜杠：sqlite:////tmp/x.db
    if u.startswith("sqlite:////"):
        return "/" + u[len("sqlite:////"):]
    # 相对路径三斜杠：sqlite:///data/x.db
    if u.startswith("sqlite:///"):
        return u[len("sqlite:///"):]
    if "://" in u:
        return u.split("://", 1)[1]
    return u


def _default_db_path() -> str:
    for key in ("FLOOD_DB_PATH", "DB_PATH"):
        v = os.environ.get(key)
        if v:
            return v
    url = os.environ.get("DATABASE_URL")
    if url:
        parsed = _from_database_url(url)
        if parsed:
            return parsed
    return "data/flood.db"


DEFAULT_DB_PATH = _default_db_path()


def resolve_db_path(path: str | os.PathLike[str] | None = None) -> str:
    # 未显式传路径时实时读环境变量，而不是只用导入期的 DEFAULT_DB_PATH。
    raw = str(path) if path is not None else _default_db_path()
    if raw == ":memory:":
        return raw
    p = Path(raw)
    if p.parent and str(p.parent) not in ("", "."):
        p.parent.mkdir(parents=True, exist_ok=True)
    return str(p)
