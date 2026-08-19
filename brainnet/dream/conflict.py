"""dream/conflict：矛盾检测 → 取代链。

候选生成（确定性）：向量近邻（cos ∈ [0.55, 0.92]）且共享至少一个实体；
LLM（P3，中档）只做语义灰区判定并受"非冲突白名单"约束；
conflict=true → 旧记忆 superseded + 新记忆 supersedes 指针（append-only，永不物理删）；
temporal=true → 只记 audit 提示（时序边需更精细谓词结构，暂不自动改写）。
confirm_mode=true 时取代操作写 pending 待 `brain dream --approve`。
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from ..config import Config
from ..db import audit, now_iso, new_uid
from ..embed import unpack_vec, cosine
from ..llm import make_llm
from ..pipeline import prompts as P
from ..pipeline.models import ConflictJudgeResult

log = logging.getLogger("brainnet.dream.conflict")

COS_LO, COS_HI = 0.55, 0.92
MAX_PAIRS_PER_RUN = 30
LOOKBACK_DAYS = 180


def _shared_entity(conn: sqlite3.Connection, a: str, b: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM memory_entity_links x JOIN memory_entity_links y"
        " ON x.ent_uid=y.ent_uid WHERE x.mem_uid=? AND y.mem_uid=? LIMIT 1", (a, b)).fetchone()
    return row is not None


def candidate_pairs(conn: sqlite3.Connection) -> list[dict]:
    """向量近邻 + 同实体 → (a 旧, b 新) 候选对。"""
    since = (datetime.now().astimezone() - timedelta(days=LOOKBACK_DAYS)
             ).isoformat(timespec="seconds")
    rows = conn.execute(
        "SELECT m.uid, m.content, m.created_at, m.happened_at, v.embedding AS blob"
        " FROM memories m JOIN memories_vec v ON v.rowid=m.id"
        " WHERE m.status='active' AND COALESCE(m.happened_at, m.created_at) >= ?"
        " ORDER BY m.id DESC LIMIT 500", (since,)).fetchall()
    if len(rows) < 2:
        return []
    by_uid = {r["uid"]: r for r in rows}
    pairs: dict[tuple[str, str], float] = {}
    for r in rows:
        if r["blob"] is None:
            continue
        base = unpack_vec(r["blob"])
        for other in rows:
            if other["uid"] == r["uid"] or other["blob"] is None:
                continue
            sim = cosine(base, unpack_vec(other["blob"]))
            if COS_LO <= sim <= COS_HI:
                key = tuple(sorted([r["uid"], other["uid"]],
                                   key=lambda u: by_uid[u]["created_at"]))
                if key not in pairs or sim > pairs[key]:
                    pairs[key] = sim
    out = []
    for (a, b), sim in sorted(pairs.items(), key=lambda kv: -kv[1]):
        if len(out) >= MAX_PAIRS_PER_RUN:
            break
        if _shared_entity(conn, a, b):
            out.append({"a_uid": a, "a_content": by_uid[a]["content"],
                        "b_uid": b, "b_content": by_uid[b]["content"], "sim": round(sim, 3)})
    return out


def apply_supersede(conn: sqlite3.Connection, old_uid: str, new_uid: str, reason: str) -> None:
    conn.execute("UPDATE memories SET status='superseded', updated_at=? WHERE uid=? AND status='active'",
                 (now_iso(), old_uid))
    conn.execute("UPDATE memories SET supersedes=?, updated_at=? WHERE uid=?",
                 (old_uid, now_iso(), new_uid))
    audit(conn, "supersede", f"{old_uid} 被 {new_uid} 取代：{reason}")
    conn.commit()


def run_conflict(conn: sqlite3.Connection, cfg: Config) -> dict:
    has_vec = conn.execute(
        "SELECT COUNT(*) c FROM memories_vec").fetchone()["c"]
    if not has_vec:
        return {"candidates": 0, "superseded": 0, "temporal": 0, "pending": 0,
                "degraded": "no_vector"}     # 无 embedding → 无法生成候选（降级不崩）
    pairs = candidate_pairs(conn)
    if not pairs:
        return {"candidates": 0, "superseded": 0, "temporal": 0, "pending": 0}
    llm = make_llm(cfg.llm)
    if llm.name == "noop":
        return {"candidates": len(pairs), "superseded": 0, "temporal": 0,
                "pending": 0, "degraded": "no_llm"}

    raw = llm.chat_json(P.P3_SYSTEM, P.p3_user(pairs), tier="main")
    if raw is None:
        return {"candidates": len(pairs), "superseded": 0, "temporal": 0,
                "pending": 0, "degraded": "llm_failed"}
    try:
        judged = ConflictJudgeResult.model_validate(raw)
    except Exception as exc:
        log.warning("conflict judge schema invalid: %s", exc)
        return {"candidates": len(pairs), "superseded": 0, "temporal": 0,
                "pending": 0, "degraded": "schema"}

    superseded = temporal = pending = 0
    pending_ops = []
    for v in judged.verdicts:
        pair = next((p for p in pairs if p["a_uid"] == v.a_uid and p["b_uid"] == v.b_uid), None)
        if pair is None:      # 幻觉 uid，跳过
            continue
        if v.conflict:
            if cfg.dream.confirm_mode:
                pending_ops.append({"action": "supersede", "old": v.a_uid, "new": v.b_uid,
                                    "reason": v.reason})
                pending += 1
            else:
                apply_supersede(conn, v.a_uid, v.b_uid, v.reason)
                superseded += 1
        elif v.temporal:
            audit(conn, "temporal_hint", f"{v.a_uid} → {v.b_uid}: {v.reason}")
            temporal += 1
    if pending_ops:
        pending_file = cfg.pending_path / f"dream-{now_iso()[:10]}.json"
        pending_file.write_text(json.dumps(pending_ops, ensure_ascii=False, indent=1),
                                encoding="utf-8")
    return {"candidates": len(pairs), "superseded": superseded,
            "temporal": temporal, "pending": pending}


def approve_pending(conn: sqlite3.Connection, cfg: Config) -> int:
    """应用 pending 中的取代操作（`brain dream --approve`）。"""
    applied = 0
    for f in sorted(Path(cfg.pending_path).glob("dream-*.json")):
        ops = json.loads(f.read_text(encoding="utf-8"))
        for op in ops:
            if op.get("action") == "supersede":
                apply_supersede(conn, op["old"], op["new"], op.get("reason", ""))
                applied += 1
        f.rename(f.with_suffix(".applied"))
    return applied
