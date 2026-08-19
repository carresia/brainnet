"""weave：联想织网。distill 产出的候选在这里落库。

实体消解四层（便宜先行）：
1. 精确匹配：normalize 后与现有 name/aliases 全等；
2. 向量自动合并：embedding 余弦 ≥0.85；
3. 疑难判定：0.75~0.85 攒批交 LLM（P2），无 LLM 时保守不合并；
4. 新建实体。

LLM 只输出 MergePlan JSON，合并由代码确定性执行。所有写入同步维护
FTS / vec / MEL / 实体卡片（均派生态）。
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
from dataclasses import dataclass, field

from ..config import Config
from ..db import now_iso, new_uid, audit
from ..embed import make_embedder, pack_vec, unpack_vec, cosine, normalize
from ..fts import seg
from ..llm import make_llm
from .models import DistillResult, MergePlan
from . import prompts as P

log = logging.getLogger("brainnet.weave")

MERGE_AUTO = 0.85
MERGE_SUSPECT = 0.75


@dataclass
class ApplyReport:
    mem_uids: list[str] = field(default_factory=list)
    new_entities: list[str] = field(default_factory=list)
    merged_entities: list[tuple[str, str]] = field(default_factory=list)  # (并入者, 被并者)
    edges: int = 0
    intents: int = 0
    degraded: bool = False


def _norm(name: str) -> str:
    return re.sub(r"\s+", "", name).casefold()


def _load_entities(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT uid, name, aliases, emb FROM entities ORDER BY id").fetchall()


def _alias_index(rows: list[sqlite3.Row]) -> dict[str, str]:
    idx: dict[str, str] = {}
    for r in rows:
        idx.setdefault(_norm(r["name"]), r["uid"])
        for a in json.loads(r["aliases"] or "[]"):
            idx.setdefault(_norm(a), r["uid"])
    return idx


def _write_card(conn: sqlite3.Connection, cfg: Config, uid: str) -> None:
    """确定性生成实体卡（frontmatter + 相关记忆 top5 + wikilink），Obsidian 兼容。"""
    ent = conn.execute("SELECT * FROM entities WHERE uid=?", (uid,)).fetchone()
    if ent is None:
        return
    aliases = json.loads(ent["aliases"] or "[]")
    related = conn.execute(
        "SELECT m.content, m.happened_at, m.created_at FROM memories m "
        "JOIN memory_entity_links l ON l.mem_uid=m.uid "
        "WHERE l.ent_uid=? AND m.status='active' "
        "ORDER BY m.activation DESC LIMIT 5", (uid,)).fetchall()
    linked = conn.execute(
        "SELECT DISTINCT CASE WHEN e.src=? THEN e.dst ELSE e.src END AS other "
        "FROM edges e WHERE e.src=? OR e.dst=? LIMIT 15",
        (uid, uid, uid)).fetchall()
    lines = [
        "---",
        f"uid: {uid}",
        f"name: {ent['name']}",
        f"aliases: {json.dumps(aliases, ensure_ascii=False)}",
        f"type: {ent['etype'] or ''}",
        "---",
        f"# {ent['name']}",
        "",
    ]
    if aliases:
        lines.append(f"又称：{'、'.join(aliases)}")
        lines.append("")
    others = [r["other"] for r in linked if r["other"]]
    if others:
        names = [conn.execute("SELECT name FROM entities WHERE uid=?", (o,)).fetchone() for o in others]
        names = [r["name"] for r in names if r]
        if names:
            lines.append("## 关联")
            lines.append(" ".join(f"[[{n}]]" for n in names))
            lines.append("")
    if related:
        lines.append("## 相关记忆")
        for r in related:
            t = (r["happened_at"] or r["created_at"] or "")[:10]
            lines.append(f"- {t} {'—' if t else ''}{r['content']}")
        lines.append("")
    card = cfg.entities_path / f"{uid}.md"
    card.write_text("\n".join(lines), encoding="utf-8")
    conn.execute("UPDATE entities SET card_path=?, updated_at=? WHERE uid=?",
                 (str(card.relative_to(cfg.data_dir)), now_iso(), uid))


def _create_entity(conn: sqlite3.Connection, cfg: Config, name: str,
                   aliases: list[str], etype: str | None, emb: list[float] | None) -> str:
    uid = new_uid("ent", name)
    now = now_iso()
    conn.execute(
        "INSERT INTO entities(uid, name, aliases, etype, emb, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (uid, name, json.dumps(aliases, ensure_ascii=False), etype,
         pack_vec(emb) if emb else None, now, now))
    conn.execute(
        "INSERT INTO entities_fts(rowid, name_seg, aliases_seg) VALUES "
        "((SELECT id FROM entities WHERE uid=?), ?, ?)",
        (uid, seg(name), seg(" ".join(aliases))))
    _write_card(conn, cfg, uid)
    return uid


def _merge_entity(conn: sqlite3.Connection, cfg: Config, keep_uid: str, drop_uid: str) -> None:
    """确定性合并：别名并入、链接/边重定向、被并者删除（名字保留于 aliases，无内容损失）。"""
    keep = conn.execute("SELECT * FROM entities WHERE uid=?", (keep_uid,)).fetchone()
    drop = conn.execute("SELECT * FROM entities WHERE uid=?", (drop_uid,)).fetchone()
    if keep is None or drop is None:
        return
    aliases = list(dict.fromkeys(
        json.loads(keep["aliases"] or "[]") + [drop["name"]]
        + json.loads(drop["aliases"] or "[]")))
    aliases = [a for a in aliases if _norm(a) != _norm(keep["name"])]
    conn.execute("UPDATE memory_entity_links SET ent_uid=? WHERE ent_uid=? AND mem_uid NOT IN "
                 "(SELECT mem_uid FROM memory_entity_links WHERE ent_uid=?)",
                 (keep_uid, drop_uid, keep_uid))
    conn.execute("DELETE FROM memory_entity_links WHERE ent_uid=?", (drop_uid,))
    conn.execute("UPDATE edges SET src=? WHERE src=?", (keep_uid, drop_uid))
    conn.execute("UPDATE edges SET dst=? WHERE dst=?", (keep_uid, drop_uid))
    conn.execute("UPDATE entities SET aliases=?, updated_at=? WHERE uid=?",
                 (json.dumps(aliases, ensure_ascii=False), now_iso(), keep_uid))
    conn.execute("DELETE FROM entities WHERE uid=?", (drop_uid,))
    audit(conn, "merge", f"{drop['name']}({drop_uid}) 并入 {keep['name']}({keep_uid})")
    _write_card(conn, cfg, keep_uid)


def _add_alias(conn: sqlite3.Connection, cfg: Config, uid: str, name: str) -> None:
    """把消解合并确认的别名并入现有实体（含 FTS 更新）。"""
    row = conn.execute("SELECT name, aliases FROM entities WHERE uid=?", (uid,)).fetchone()
    if row is None or _norm(name) == _norm(row["name"]):
        return
    aliases = list(dict.fromkeys(json.loads(row["aliases"] or "[]") + [name]))
    conn.execute("UPDATE entities SET aliases=?, updated_at=? WHERE uid=?",
                 (json.dumps(aliases, ensure_ascii=False), now_iso(), uid))
    conn.execute("UPDATE entities_fts SET aliases_seg=? WHERE rowid="
                 "(SELECT id FROM entities WHERE uid=?)",
                 (seg(" ".join(aliases)), uid))


def resolve_entities(conn: sqlite3.Connection, cfg: Config,
                     names: list[tuple[str, str | None, list[str]]],
                     drafts_meta: dict[str, tuple[str | None, list[str]]]) -> dict[str, str]:
    """names: (名字, etype, aliases)。返回 名字 -> 实体 uid。"""
    embedder = make_embedder(cfg.embedding)
    llm = make_llm(cfg.llm)
    existing = _load_entities(conn)
    alias_idx = _alias_index(existing)
    mapping: dict[str, str] = {}

    fresh_names = []
    for name, etype, aliases in names:
        norm = _norm(name)
        if not norm:
            continue
        if norm in alias_idx:
            mapping[name] = alias_idx[norm]
            continue
        fresh_names.append((name, etype, aliases))

    # 向量消解（embedder 可用时）
    suspects: list[tuple[str, str, float]] = []   # (新名, 现有uid, 相似度)
    embs: dict[str, list[float] | None] = {}
    if fresh_names and embedder.name != "noop":
        vectors = embedder.embed_texts([n for n, _, _ in fresh_names])
        if vectors:
            for (name, _, _), vec in zip(fresh_names, vectors):
                embs[name] = vec
                best_uid, best_sim = None, 0.0
                for r in existing:
                    eb = r["emb"]
                    if eb is None:
                        continue
                    sim = cosine(vec, unpack_vec(eb))
                    if sim > best_sim:
                        best_sim, best_uid = sim, r["uid"]
                if best_uid and best_sim >= MERGE_AUTO:
                    mapping[name] = best_uid
                    _add_alias(conn, cfg, best_uid, name)
                elif best_uid and best_sim >= MERGE_SUSPECT:
                    suspects.append((name, best_uid, best_sim))
                # 低于 0.75：新建（走后面统一创建）

    # 疑难对 LLM 判定（无 LLM 保守跳过 → 新建）
    if suspects:
        pairs, meta = [], {}
        for name, uid, _sim in suspects:
            row = conn.execute("SELECT name FROM entities WHERE uid=?", (uid,)).fetchone()
            if row:
                pairs.append((name, row["name"]))
                meta[name] = uid
        plan_raw = llm.chat_json(P.P2_SYSTEM, P.p2_user(pairs), tier="distill")
        if plan_raw:
            try:
                plan = MergePlan.model_validate(plan_raw)
                for v in plan.verdicts:
                    uid = meta.get(v.new_name)
                    if uid and v.merge:
                        mapping[v.new_name] = uid
                        _add_alias(conn, cfg, uid, v.new_name)
            except Exception as exc:
                log.warning("merge plan invalid, fallback to create: %s", exc)

    for name, etype, aliases in fresh_names:
        if name in mapping:
            continue
        meta_etype, meta_aliases = drafts_meta.get(name, (None, []))
        etype = etype or meta_etype
        aliases = list(dict.fromkeys(aliases + (meta_aliases or [])))
        mapping[name] = _create_entity(conn, cfg, name, aliases, etype, embs.get(name))
    return mapping


def apply_distill(conn: sqlite3.Connection, cfg: Config, result: DistillResult,
                  raws: dict[str, sqlite3.Row]) -> ApplyReport:
    """把 DistillResult 落库：实体解析 → 记忆/边/intent 写入 → 索引同步 → JSONL 投影。"""
    report = ApplyReport()

    # 1. 实体解析
    names: list[tuple[str, str | None, list[str]]] = []
    drafts_meta: dict[str, tuple[str | None, list[str]]] = {}
    for d in result.entities:
        drafts_meta[d.name] = (d.etype, d.aliases)
    for m in result.memories:
        for e in m.entities:
            if e and e not in [n for n, _, _ in names]:
                names.append((e, None, []))
    mapping = resolve_entities(conn, cfg, names, drafts_meta)
    report.new_entities = sorted({uid for uid in mapping.values()})

    # 2. 记忆写入（批量 embed 一次）
    embedder = make_embedder(cfg.embedding)
    contents = [m.content for m in result.memories]
    vectors = embedder.embed_texts(contents) if embedder.name != "noop" else None
    now = now_iso()

    for i, m in enumerate(result.memories):
        raw = raws.get(str(m.raw_no))
        raw_uid = raw["uid"] if raw else None
        origin = raw["origin"] if raw else "derived"
        origin_note = raw["origin_note"] if raw else None
        source_ref = raw["source_ref"] if raw else None
        uid = new_uid("mem", m.content, raw_uid or "", str(i))
        happened = m.happened_at
        if happened:
            happened = _iso_or_none(happened)
        conn.execute(
            "INSERT INTO memories(uid, raw_uid, type, origin, origin_note, confidence, content,"
            " entities, happened_at, importance, emotion, source_ref, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (uid, raw_uid, m.type, origin, origin_note, m.confidence, m.content,
             json.dumps(m.entities, ensure_ascii=False), happened, m.importance,
             m.emotion, source_ref, now, now))
        mid = conn.execute("SELECT id FROM memories WHERE uid=?", (uid,)).fetchone()["id"]
        conn.execute("INSERT INTO memories_fts(rowid, content_seg, content_unseg) VALUES (?,?,?)",
                     (mid, seg(m.content), m.content))
        if vectors and vectors[i]:
            conn.execute("INSERT INTO memories_vec(rowid, embedding) VALUES (?,?)",
                         (mid, pack_vec(normalize(vectors[i]))))
        for e in m.entities:
            ent_uid = mapping.get(e)
            if ent_uid:
                conn.execute("INSERT OR IGNORE INTO memory_entity_links(mem_uid, ent_uid)"
                             " VALUES (?,?)", (uid, ent_uid))
        if m.intent and (m.intent.trigger_time or m.intent.trigger_keywords):
            t_uid = new_uid("int", uid)
            conn.execute(
                "INSERT INTO intents(uid, mem_uid, content, trigger_time, trigger_keywords)"
                " VALUES (?,?,?,?,?)",
                (t_uid, uid, m.content, _iso_or_none(m.intent.trigger_time),
                 json.dumps(m.intent.trigger_keywords, ensure_ascii=False)))
            report.intents += 1
        report.mem_uids.append(uid)

    # 3. 边写入（实体名 → uid）
    for e in result.edges:
        src, dst = mapping.get(e.src), mapping.get(e.dst)
        if not src or not dst or src == dst:
            continue
        conn.execute(
            "INSERT OR IGNORE INTO edges(uid, src, dst, relation, evidence_mem_uid, t_valid,"
            " created_at) VALUES (?,?,?,?,?,?,?)",
            (new_uid("edg", src, dst, e.relation, e.t_valid or ""), src, dst, e.relation,
             report.mem_uids[0] if report.mem_uids else None, _iso_or_none(e.t_valid), now))
        report.edges += 1

    # 4. 真相源投影：data/memories/YYYY/MM.jsonl
    month = now[:7]
    proj = cfg.memories_path / month
    proj.mkdir(parents=True, exist_ok=True)
    with (proj / f"{month}.jsonl").open("a", encoding="utf-8") as f:
        for uid in report.mem_uids:
            row = conn.execute("SELECT * FROM memories WHERE uid=?", (uid,)).fetchone()
            f.write(json.dumps(dict(row), ensure_ascii=False) + "\n")

    conn.commit()
    return report


def _iso_or_none(value: str | None) -> str | None:
    if not value:
        return None
    from datetime import datetime
    try:
        return datetime.fromisoformat(value).isoformat(timespec="seconds")
    except ValueError:
        return None
