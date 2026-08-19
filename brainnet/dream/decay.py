"""dream/decay：激活值衰减与强化（简化 ACT-R，确定性、幂等——每次全量重算）。

activation = 0.4 + 0.2·log10(1+access_count) + 0.1·(importance/10)
             − 0.15·sqrt(距上次访问天数)，clamp [0.05, 1.5]
access_count 由 recall 命中自增（search._log_recall），被答案引用另有 +0.05
（mark_cited，Karpathy 正反馈）。低于归档阈值的记忆 status=archived：
移出热路径但仍可被全文检索（"想不起来但认得出"）。
"""
from __future__ import annotations

import json
import logging
import math
import sqlite3
from datetime import datetime

from ..config import Config
from ..db import audit, now_iso

log = logging.getLogger("brainnet.dream.decay")


def _days_since(ts: str | None, now: datetime) -> float:
    if not ts:
        return 30.0
    try:
        return max((now - datetime.fromisoformat(ts)).total_seconds() / 86400.0, 0.0)
    except ValueError:
        return 30.0


def compute_activation(access_count: int, importance: int, days_since_access: float) -> float:
    a = (0.4
         + 0.35 * math.log10(1 + access_count)
         + 0.1 * (importance / 10.0)
         - 0.15 * math.sqrt(days_since_access))
    return round(max(0.05, min(1.5, a)), 4)


def decay_and_reinforce(conn: sqlite3.Connection, cfg: Config) -> dict:
    now = datetime.now().astimezone()
    threshold = cfg.dream.archive_threshold
    rows = conn.execute(
        "SELECT uid, importance, access_count,"
        " COALESCE(last_accessed_at, created_at) AS anchor, status FROM memories"
    ).fetchall()
    recomputed = archived = 0
    for r in rows:
        act = compute_activation(r["importance"], r["access_count"],
                                 _days_since(r["anchor"], now))
        status = r["status"]
        if status == "active" and act < threshold:
            status = "archived"
            archived += 1
            audit(conn, "archive", f"{r['uid']} activation={act}")
        conn.execute("UPDATE memories SET activation=?, status=?, updated_at=? WHERE uid=?",
                     (act, status, now_iso(), r["uid"]))
        recomputed += 1
    # 实体激活值：成员记忆激活均值（参与排序）
    conn.execute(
        "UPDATE entities SET activation = COALESCE(("
        "  SELECT AVG(m.activation) FROM memories m JOIN memory_entity_links l"
        "   ON l.mem_uid=m.uid WHERE l.ent_uid=entities.uid AND m.status IN ('active','archived')"
        "), 1.0)")
    conn.commit()
    return {"recomputed": recomputed, "archived": archived}


def warmup_activation(conn: sqlite3.Connection) -> None:
    """测试/重放辅助：手动指定若干记忆为高访问（模拟使用信号）。"""
    conn.execute("UPDATE memories SET access_count=5, activation=1.0")
    conn.commit()
