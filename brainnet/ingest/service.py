"""ingest：感觉登记。即时、零 LLM：去重 → 打 origin 标 → 追加 inbox JSONL（不可变真相源）→ 入库。"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta

from ..config import Config
from ..db import now_iso, new_uid


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def ingest(conn: sqlite3.Connection, cfg: Config, content: str,
           origin: str = "self", origin_note: str | None = None,
           occurred_at: str | None = None, source: str = "cli") -> str:
    """写入一条原始记录，返回 raw uid（30 秒窗口内同内容去重，返回已有 uid）。"""
    content = content.strip()
    if not content:
        raise ValueError("content is empty")
    if origin not in ("self", "external", "derived"):
        origin = "self"

    content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
    window_start = (datetime.now().astimezone()
                    - timedelta(seconds=cfg.ingest.dedup_window_seconds)).isoformat(timespec="seconds")
    dup = conn.execute(
        "SELECT uid, ingested_at FROM raw_records WHERE content_hash=? AND ingested_at>=? "
        "ORDER BY id DESC LIMIT 1", (content_hash, window_start)).fetchone()
    if dup:
        return dup["uid"]

    occurred = _parse_time(occurred_at)
    recorded_at = (occurred or datetime.now().astimezone()).isoformat(timespec="seconds")
    ingested_at = now_iso()
    uid = new_uid("raw", content, ingested_at)

    # 真相源：data/inbox/YYYY-MM-DD.jsonl（按 ingested 日期分片）
    day = ingested_at[:10]
    inbox_file = cfg.inbox_path / f"{day}.jsonl"
    line_no = 1
    if inbox_file.exists():
        with inbox_file.open("rb") as f:
            line_no = sum(1 for _ in f) + 1
    record = {
        "uid": uid, "content": content, "origin": origin, "origin_note": origin_note,
        "recorded_at": recorded_at, "ingested_at": ingested_at, "source": source,
    }
    with inbox_file.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")

    conn.execute(
        "INSERT INTO raw_records(uid, content, content_hash, origin, origin_note,"
        " recorded_at, ingested_at, source_ref) VALUES (?,?,?,?,?,?,?,?)",
        (uid, content, content_hash, origin, origin_note, recorded_at, ingested_at,
         f"inbox/{day}.jsonl#L{line_no}"))
    conn.commit()
    return uid


def pending_distill(conn: sqlite3.Connection, cfg: Config, force: bool = False) -> list[str]:
    """返回应触发提炼的 undistilled uid 列表。

    攒批条件（满足其一）：数量 ≥ batch_min；或最老一条已空闲超过 idle_seconds；force 时全取。
    """
    rows = conn.execute(
        "SELECT uid, ingested_at FROM raw_records WHERE distilled=0 ORDER BY id").fetchall()
    if not rows:
        return []
    if force:
        return [r["uid"] for r in rows]
    if len(rows) >= cfg.ingest.batch_min:
        return [r["uid"] for r in rows]
    oldest = datetime.fromisoformat(rows[0]["ingested_at"])
    if (datetime.now().astimezone() - oldest).total_seconds() > cfg.ingest.idle_seconds:
        return [r["uid"] for r in rows]
    return []
