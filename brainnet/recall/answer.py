"""answer：结构化答案组装。常驻核心层先在场；LLM 可用时生成结构化叙述，
不可用时降级为纯结构化命中列表（时间线/实体卡/来源），绝不编造。"""
from __future__ import annotations

import json
import logging
import re
import sqlite3

from ..config import Config
from ..llm import make_llm
from ..pipeline import prompts as P
from .search import recall, mark_cited

log = logging.getLogger("brainnet.answer")

MEM_UID_RE = re.compile(r"mem_[0-9a-f]{8}")


def _core_context(cfg: Config) -> str:
    parts = []
    for f in (cfg.core_file, cfg.persona_file):
        if f.exists():
            text = f.read_text(encoding="utf-8").strip()
            if text:
                parts.append(f"### {f.name}\n{text}")
    return "\n\n".join(parts)


def _entity_cards(conn: sqlite3.Connection, names: list[str]) -> list[str]:
    cards = []
    for name in names:
        row = conn.execute(
            "SELECT uid, name, aliases FROM entities WHERE name=?", (name,)).fetchone()
        if row:
            aliases = json.loads(row["aliases"] or "[]")
            label = f"{name}（又称：{'、'.join(aliases)}）" if aliases else name
            n_mem = conn.execute(
                "SELECT COUNT(*) c FROM memory_entity_links WHERE ent_uid=?",
                (row["uid"],)).fetchone()["c"]
            cards.append(f"- **{label}** — 关联记忆 {n_mem} 条")
    return cards


def _timeline_block(hits) -> str:
    by_date: dict[str, list[str]] = {}
    for h in hits:
        d = (h.happened_at or h.created_at or "")[:10] or "未知时间"
        by_date.setdefault(d, []).append(f"  - {h.content} [{h.uid}]（{h.type}，来源:{h.origin}）")
    if not by_date:
        return ""
    lines = ["## 时间线"]
    for d in sorted(by_date):
        lines.append(f"- **{d}**")
        lines.extend(by_date[d])
    return "\n".join(lines)


def answer(conn: sqlite3.Connection, cfg: Config, query: str,
           include_history: bool = False) -> dict:
    """返回 {answer_md, hits, degraded, linked_entities, time_window}。"""
    result = recall(conn, cfg, query, include_history=include_history)
    llm = make_llm(cfg.llm)

    payload_hits = [
        {"uid": h.uid, "content": h.content, "type": h.type, "origin": h.origin,
         "confidence_hint": "低（当时为猜测/传闻）", "happened_at": h.happened_at,
         "importance": h.importance, "source_ref": h.source_ref}
        for h in result.hits
    ]
    entity_cards = _entity_cards(conn, result.linked_entities)

    answer_md: str | None = None
    if llm.name != "noop" and result.hits:
        core_ctx = _core_context(cfg)
        answer_md = llm.chat_text(
            P.P4_SYSTEM, P.p4_user(query, core_ctx, payload_hits), tier="main")
        if answer_md:
            cited = sorted(set(MEM_UID_RE.findall(answer_md))
                           & {h.uid for h in result.hits})
            mark_cited(conn, query, cited)

    if answer_md is None:
        # 降级：纯结构化输出（无叙述），同样可用
        blocks = []
        if result.time_window:
            blocks.append(f"（时间范围：{result.time_window[0]} ~ {result.time_window[1]}）")
        if entity_cards:
            blocks.append("## 实体\n" + "\n".join(entity_cards))
        tl = _timeline_block(result.hits)
        if tl:
            blocks.append(tl)
        if result.hits and not tl:
            blocks.append("## 相关记忆")
            blocks.extend(f"- {h.content} [{h.uid}]" for h in result.hits)
        if not blocks:
            blocks.append("我只记得这些之外没有更多相关内容（或尚无记录）。")
        if result.degraded not in ("none",):
            blocks.append(f"\n> 检索降级模式：{result.degraded}")
        answer_md = "\n\n".join(blocks)

    return {
        "answer_md": answer_md,
        "hits": [h.model_dump() for h in result.hits],
        "degraded": result.degraded,
        "linked_entities": result.linked_entities,
        "time_window": result.time_window,
        "latency_ms": result.latency_ms,
    }
