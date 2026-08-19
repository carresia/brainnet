"""dream/runner：编排 decay → conflict → incubate →（周日 promote + reflect）→ journal。

任何阶段异常都被捕获并写入报告（单阶段失败不拖垮整晚巩固）；
结束统一写 dreams-log + git 快照。
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime

from ..config import Config
from ..db import now_iso
from ..intents import check_due
from .decay import decay_and_reinforce
from .conflict import run_conflict, approve_pending
from .incubate import run_incubate
from .promote import run_promote
from .reflect import run_reflect
from .journal import write_journal, git_snapshot

log = logging.getLogger("brainnet.dream")

DEFAULT_PHASES = ["decay", "conflict", "incubate"]


def dream_run(conn: sqlite3.Connection, cfg: Config,
              phases: list[str] | None = None, with_weekly: bool | None = None) -> dict:
    phases = list(phases or DEFAULT_PHASES)
    if with_weekly is None:
        with_weekly = datetime.now().weekday() == 6          # 周日
    if with_weekly:
        for p in ("promote", "reflect"):
            if p not in phases:
                phases.append(p)

    report: dict[str, dict] = {"started_at": {"time": now_iso()}}   # type: ignore[assignment]

    def run(name: str, fn) -> None:
        try:
            report[name] = fn()
        except Exception as exc:
            log.exception("phase %s failed", name)
            report[name] = {"error": str(exc)}

    if "decay" in phases:
        run("decay", lambda: decay_and_reinforce(conn, cfg))
    if "conflict" in phases:
        run("conflict", lambda: run_conflict(conn, cfg))
    if "incubate" in phases:
        run("incubate", lambda: run_incubate(conn, cfg))
    if "promote" in phases:
        run("promote", lambda: run_promote(conn, cfg))
    if "reflect" in phases:
        run("reflect", lambda: run_reflect(conn, cfg))
    if "intents" in phases:
        run("intents", lambda: check_due(conn, cfg, notify=True))

    sections = {name: _fmt(name, body) for name, body in report.items()
                if name != "started_at"}
    log_path = write_journal(cfg, sections)
    snapshot = git_snapshot(cfg, f"dream {now_iso()}")
    report["journal"] = {"log": str(log_path), "git": snapshot}
    conn.commit()
    return report


def dream_approve(conn: sqlite3.Connection, cfg: Config) -> dict:
    applied = approve_pending(conn, cfg)
    snapshot = git_snapshot(cfg, f"dream approve {now_iso()}")
    return {"applied": applied, "git": snapshot}


def _fmt(name: str, body: dict) -> str:
    try:
        return f"```json\n{json.dumps(body, ensure_ascii=False, indent=1, default=str)}\n```"
    except Exception:
        return str(body)
