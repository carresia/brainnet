"""dream/promote：使用驱动晋升 CORE.md / persona.md（curated core）。

候选三阈值（OpenClaw 式）：近 30 天被检索 ≥N 次、来自 ≥N 个不同问法、激活值达标，
且 origin ∈ {self, derived}（external 结构性进不了自我认知）。
LLM 合并重写受字符预算约束；旧条目损失率 >25% 则回退 append-only。
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timedelta

from ..config import Config
from ..db import audit
from ..llm import make_llm

log = logging.getLogger("brainnet.dream.promote")

PROMPT = """你是个人核心记忆的策展人。给定当前 {name} 的内容和若干候选记忆（都已被反复检索验证过价值），
把候选中值得"永远在场"的信息合并进 {name}：
- 保持简洁紧凑的条目式 markdown（- 开头一行一条）；
- 合并重复信息，过时信息删除；
- 不虚构；不加入候选之外的内容；
- 总长度不超过 {budget} 字符。

只输出 JSON：{{"{key}": "新的完整内容"}}

【当前 {name}】
{current}

【候选记忆】
{candidates}"""


def _candidates(conn: sqlite3.Connection, cfg: Config) -> list[sqlite3.Row]:
    since = (datetime.now().astimezone() - timedelta(days=30)).isoformat(timespec="seconds")
    logs = conn.execute(
        "SELECT query_norm, hit_mem_uids FROM recall_log WHERE created_at >= ?",
        (since,)).fetchall()
    hit_count: dict[str, int] = {}
    queries: dict[str, set[str]] = {}
    for r in logs:
        for uid in json.loads(r["hit_mem_uids"] or "[]"):
            hit_count[uid] = hit_count.get(uid, 0) + 1
            queries.setdefault(uid, set()).add(r["query_norm"] or r["query"])
    if not hit_count:
        return []
    d = cfg.dream
    ph = ",".join("?" for _ in hit_count) or "NULL"
    rows = conn.execute(
        f"SELECT uid, content, importance, activation FROM memories"
        f" WHERE uid IN ({ph}) AND status='active' AND origin IN ('self','derived')"
        f" AND importance >= 5", tuple(hit_count)).fetchall()
    out = []
    for r in rows:
        if (hit_count[r["uid"]] >= d.promote_min_recalls
                and len(queries[r["uid"]]) >= d.promote_min_queries
                and r["activation"] >= d.promote_min_activation):
            out.append(r)
    return out


def _entry_lines(text: str) -> list[str]:
    return [l.strip() for l in text.splitlines()
            if l.strip().startswith("-") and len(l.strip()) > 3]


def _loss_ok(old: str, new: str, max_loss: float) -> bool:
    """新版保留的旧条目行比例 ≥ 1 - max_loss。"""
    old_entries = _entry_lines(old)
    if not old_entries:
        return True
    kept = sum(1 for l in old_entries if l in new)
    return kept >= len(old_entries) * (1 - max_loss)


def run_promote(conn: sqlite3.Connection, cfg: Config) -> dict:
    cands = _candidates(conn, cfg)
    if not cands:
        return {"candidates": 0, "promoted": 0}
    llm = make_llm(cfg.llm)
    if llm.name == "noop":
        return {"candidates": len(cands), "promoted": 0, "degraded": "no_llm"}

    report = {}
    for name, path, budget in (
            ("CORE.md", cfg.core_file, cfg.dream.core_budget_chars),
            ("persona.md", cfg.persona_file, cfg.dream.persona_budget_chars)):
        key = name.split(".")[0].lower()          # 统一小写键：core / persona
        current = path.read_text(encoding="utf-8") if path.exists() else "（空）"
        cand_text = "\n".join(f"- {r['content']} [{r['uid']}]" for r in cands)
        raw = llm.chat_json(
            "你是严谨的记忆策展人，只输出 JSON。",
            PROMPT.format(name=name, key=key, budget=budget,
                          current=current, candidates=cand_text),
            tier="main")
        new_content = None
        if raw:
            new_content = raw.get(key) or raw.get(name) or raw.get(key.upper())
        if not new_content:
            report[name] = "skipped_llm"
            continue
        if len(new_content) > budget:
            report[name] = "skipped_over_budget"
            continue
        old = current if current != "（空）" else ""
        if not _loss_ok(old, new_content, cfg.dream.max_entry_loss_fraction):
            # 重写损失过大：回退 append-only（只追加候选）
            merged = old.rstrip() + ("\n" if old else "")
            additions = [l for l in _entry_lines(new_content) if l not in old]
            merged += "\n".join(additions[:5])
            path.write_text(merged[:budget], encoding="utf-8")
            audit(conn, "promote_fallback", f"{name} 重写损失超限，回退追加")
            report[name] = "fallback_append"
            continue
        path.write_text(new_content, encoding="utf-8")
        audit(conn, "promote", f"{name} 晋升 {len(cands)} 候选合并")
        report[name] = "rewritten"
    conn.commit()
    return {"candidates": len(cands), "promoted": len(cands), "detail": report}
