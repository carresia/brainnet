"""standing intents：前瞻记忆的触发执行。

时间型：trigger_time 到期 → 通知 + status=fired（serve 模式定时检查，CLI 惰性检查）。
关键词型：新 ingest 内容命中 trigger_keywords → 通知（cooldown 内不重复），不改变状态。
过期（expiry）自动失效。通知通道 macOS osascript，失败静默（不阻塞主流程）。
"""
from __future__ import annotations

import json
import logging
import sqlite3
import subprocess

from .config import Config
from .db import now_iso

log = logging.getLogger("brainnet.intents")


def notify(title: str, message: str) -> None:
    safe_msg = message.replace('"', "'")[:200]
    safe_title = title.replace('"', "'")[:50]
    try:
        subprocess.run(
            ["osascript", "-e",
             f'display notification "{safe_msg}" with title "{safe_title}"'],
            capture_output=True, timeout=10)
    except Exception as exc:
        log.info("notify failed: %s", exc)


def check_due(conn: sqlite3.Connection, cfg: Config, notify: bool = True) -> list[dict]:
    """到期时间型 intent → 通知并标记 fired；过期的标记 expired。"""
    now = now_iso()
    expired = conn.execute(
        "UPDATE intents SET status='expired' WHERE status='active'"
        " AND expiry IS NOT NULL AND expiry < ?", (now,)).rowcount
    due = conn.execute(
        "SELECT uid, content FROM intents WHERE status='active'"
        " AND trigger_time IS NOT NULL AND trigger_time <= ?", (now,)).fetchall()
    fired = []
    for r in due:
        conn.execute("UPDATE intents SET status='fired', fired_count=fired_count+1,"
                     " last_fired_at=? WHERE uid=?", (now, r["uid"]))
        fired.append({"uid": r["uid"], "content": r["content"]})
        if notify:
            notify("brainnet 提醒", r["content"])
    conn.commit()
    return {"fired": fired, "expired": expired}  # type: ignore[return-value]


def match_keywords(conn: sqlite3.Connection, cfg: Config, text: str) -> list[dict]:
    """新内容命中关键词型 intent → 提醒（cooldown 控制）。"""
    now = now_iso()
    hits = []
    for r in conn.execute(
            "SELECT uid, content, trigger_keywords, cooldown_min, last_fired_at"
            " FROM intents WHERE status='active' AND trigger_keywords != '[]'").fetchall():
        keywords = json.loads(r["trigger_keywords"] or "[]")
        if not any(k and k in text for k in keywords):
            continue
        if r["last_fired_at"]:
            from datetime import datetime, timedelta
            try:
                last = datetime.fromisoformat(r["last_fired_at"])
                if datetime.now().astimezone() - last < timedelta(minutes=r["cooldown_min"]):
                    continue
            except ValueError:
                pass
        conn.execute("UPDATE intents SET last_fired_at=? WHERE uid=?", (now, r["uid"]))
        hits.append({"uid": r["uid"], "content": r["content"]})
        notify("brainnet 关联提醒", f"「{text[:60]}」关联：{r['content']}")
    conn.commit()
    return hits
