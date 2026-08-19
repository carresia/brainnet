"""SQLite 连接与初始化。索引（FTS/vec）均为派生态，可从 data/ 真相源重建。"""
from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime
from pathlib import Path

import sqlite_vec

from .config import Config

SCHEMA_PATH = Path(__file__).parent / "schema.sql"


def now_iso() -> str:
    """本地时区 ISO8601（秒级），全库统一时间格式。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def new_uid(prefix: str, *parts: str) -> str:
    h = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:8]
    return f"{prefix}_{h}"


def connect(cfg: Config) -> sqlite3.Connection:
    conn = sqlite3.connect(cfg.db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db(conn: sqlite3.Connection, cfg: Config) -> None:
    """建表 + 轻量迁移 + 维度协商：embedding 维度变化时 vec 表作废重建（派生态）。"""
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    # 迁移：domains.pinned（v0.2 置顶功能）
    cols = [r[1] for r in conn.execute("PRAGMA table_info(domains)")]
    if "pinned" not in cols:
        conn.execute("ALTER TABLE domains ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")
    dim = cfg.embedding.dim
    row = conn.execute(
        "SELECT value FROM meta WHERE key='vec_dim'").fetchone()
    existing = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='memories_vec'").fetchone()
    if row is None or int(row["value"]) != dim or existing is None:
        if existing:
            conn.execute("DROP TABLE memories_vec")
        conn.execute(
            f"CREATE VIRTUAL TABLE memories_vec USING vec0(embedding float[{dim}])")
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('vec_dim', ?)", (str(dim),))
    conn.commit()


def meta_get(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def meta_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value))
    conn.commit()


def audit(conn: sqlite3.Connection, action: str, detail: str = "") -> None:
    conn.execute("INSERT INTO audit_log(action, detail, created_at) VALUES (?, ?, ?)",
                 (action, detail, now_iso()))
    conn.commit()
