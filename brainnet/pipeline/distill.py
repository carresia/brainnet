"""distill：编码为情景记忆。攒批触发、一次 LLM 调用、schema 校验自纠错、无 LLM 降级为粗记忆。"""
from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass, field

from ..config import Config
from ..db import audit
from ..llm import make_llm
from .models import DistillResult, MemoryCandidate
from . import prompts as P
from .weave import apply_distill, ApplyReport

log = logging.getLogger("brainnet.distill")


@dataclass
class DistillOutcome:
    raw_uids: list[str] = field(default_factory=list)
    report: ApplyReport | None = None
    degraded: bool = False       # 无 LLM / 校验失败 → 粗记忆降级
    error: str | None = None


def _load_raws(conn: sqlite3.Connection, uids: list[str]) -> dict[str, sqlite3.Row]:
    raws: dict[str, sqlite3.Row] = {}
    for uid in uids:
        row = conn.execute("SELECT * FROM raw_records WHERE uid=?", (uid,)).fetchone()
        if row:
            raws[uid] = row
    return raws


def _degraded_result(raws: dict[str, sqlite3.Row]) -> DistillResult:
    """无 LLM 降级：每条原文一条粗记忆（保证"记得住"），不产实体/边。"""
    mems = []
    for no, (uid, r) in enumerate(sorted(raws.items()), 1):
        mems.append(MemoryCandidate(
            raw_no=no, type="reference", confidence=0.5,
            content=r["content"][:500], importance=3))
    return DistillResult(memories=mems)


def _call_distill_llm(llm, records: list[dict], retries: int = 2) -> DistillResult | None:
    """schema 级自纠错：合法 JSON 但不满足模型时，把校验错误附回重试。"""
    last_err = None
    for _ in range(retries + 1):
        user = P.p1_user(records)
        if last_err:
            user += (f"\n\n---\n你上一次的输出未通过结构校验：{last_err[:300]}。"
                     f"请修正后重新输出完整 JSON 对象。")
        raw = llm.chat_json(P.P1_SYSTEM, user, tier="distill")
        if raw is None:
            return None
        try:
            result = DistillResult.model_validate(raw)
            result.memories = [m for m in result.memories if str(m.raw_no) in
                               {str(i) for i in range(1, len(records) + 1)}]
            return result
        except Exception as exc:
            last_err = str(exc)
    return None


def distill_batch(conn: sqlite3.Connection, cfg: Config, uids: list[str]) -> DistillOutcome:
    outcome = DistillOutcome(raw_uids=list(uids))
    raws = _load_raws(conn, uids)
    if not raws:
        return outcome
    raw_map = {str(i): r for i, r in enumerate(
        sorted(raws.values(), key=lambda x: x["id"]), 1)}

    llm = make_llm(cfg.llm)
    result: DistillResult | None = None

    if llm.name != "noop":
        records = [
            {"recorded_at": r["recorded_at"], "content": r["content"]}
            for r in raw_map.values()]
        result = _call_distill_llm(llm, records)
        if result is None:
            outcome.error = "schema or llm failed after retries"

    if result is None:
        result = _degraded_result(raw_map)
        outcome.degraded = True
        audit(conn, "distill_degraded", f"{len(raws)} 条降级为粗记忆")

    report = apply_distill(conn, cfg, result, raw_map)
    outcome.report = report
    for uid in raws:
        conn.execute("UPDATE raw_records SET distilled=1 WHERE uid=?", (uid,))
    conn.commit()
    return outcome
