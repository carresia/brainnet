"""dream/incubate：领域孵化（"自动建知识库"）+ 社区检测（Brain Map 复用）。

流程：活跃证据构图 → Louvain 社区检测 → 孵化门槛（密度 + 使用信号，冷启动豁免）
→ 确定性文件（timeline/entities/map，纯代码）+ LLM 生成（README/open-questions，强档）
→ 回填 domain_uid；与已有域高重叠则增量更新而非新建；README 增量重写带损失率检查。

库不是设计出来的，是长出来的：光写得多长不出库，还要被反复问起（使用信号门槛）。
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import networkx as nx
import community as community_louvain

from ..config import Config
from ..db import audit, now_iso, new_uid
from ..llm import make_llm
from ..pipeline import prompts as P
from ..pipeline.models import IncubateContent

log = logging.getLogger("brainnet.dream.incubate")


@dataclass
class CommunityInfo:
    """一个 Louvain 社区的体检结果（Brain Map overview 与孵化共用）。"""
    ent_uids: frozenset
    ent_names: list[str] = field(default_factory=list)
    mem_uids: set = field(default_factory=set)
    mem_count: int = 0
    ent_count: int = 0
    cohesion: float = 0.0
    queries_30d: int = 0
    meets_density: bool = False       # 记忆≥15 且 实体≥8 且 内聚≥0.25
    meets_usage: bool = False         # 近30天≥5 个不同查询（冷启动期豁免为 True）
    warmup: bool = True
    overlap_slug: str | None = None   # 与已有域高重叠 → 应增量更新该域而非新建


def _build_graph(conn: sqlite3.Connection) -> nx.Graph:
    """活跃记忆的证据边 + 实体共现（同一条记忆提及的实体互连）构图。"""
    g = nx.Graph()
    for r in conn.execute("SELECT uid FROM entities").fetchall():
        g.add_node(r["uid"])
    for r in conn.execute(
            "SELECT src, dst, weight FROM edges WHERE evidence_mem_uid IN"
            " (SELECT uid FROM memories WHERE status='active')").fetchall():
        if g.has_node(r["src"]) and g.has_node(r["dst"]):
            g.add_edge(r["src"], r["dst"], weight=r["weight"])
    for r in conn.execute(
            "SELECT l1.ent_uid a, l2.ent_uid b FROM memory_entity_links l1"
            " JOIN memory_entity_links l2 ON l1.mem_uid=l2.mem_uid AND l1.ent_uid<l2.ent_uid"
            " JOIN memories m ON m.uid=l1.mem_uid WHERE m.status='active'").fetchall():
        if g.has_node(r["a"]) and g.has_node(r["b"]):
            if g.has_edge(r["a"], r["b"]):
                g[r["a"]][r["b"]]["weight"] += 0.5
            else:
                g.add_edge(r["a"], r["b"], weight=0.5)
    return g


def _queries_30d(conn: sqlite3.Connection, mem_uids: set[str]) -> int:
    since = (datetime.now().astimezone() - timedelta(days=30)).isoformat(timespec="seconds")
    distinct: set[str] = set()
    for r in conn.execute(
            "SELECT query_norm, hit_mem_uids FROM recall_log WHERE created_at >= ?",
            (since,)).fetchall():
        if mem_uids & set(json.loads(r["hit_mem_uids"] or "[]")):
            distinct.add(r["query_norm"] or r["query"])
    return len(distinct)


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 0.0
    return len(a & b) / len(a | b)


def _slugify(name: str) -> str:
    return re.sub(r"[/\\\s:#*?\"<>|]+", "_", name).strip("_")[:40] or "domain"


def detect_communities(conn: sqlite3.Connection, cfg: Config,
                       resolution: float = 1.0) -> list[CommunityInfo]:
    """社区体检：Louvain（可指定 resolution，0.5 用于大类层级）+ 门槛判定。"""
    inc = cfg.dream.incubate
    g = _build_graph(conn)
    if g.number_of_nodes() < inc.min_ent:
        return []
    if resolution == 1.0:
        partition = community_louvain.best_partition(g)
    else:
        partition = community_louvain.best_partition(g, resolution=resolution, randomize=False)
    communities: dict[int, set[str]] = {}
    for uid, cid in partition.items():
        communities.setdefault(cid, set()).add(uid)

    total_logs = conn.execute("SELECT COUNT(*) c FROM recall_log").fetchone()["c"]
    warmup = total_logs < inc.warmup_recall_logs
    ent_rows = {r["uid"]: r for r in conn.execute(
        "SELECT uid, name FROM entities").fetchall()}
    existing_domains = conn.execute("SELECT slug, ent_set FROM domains").fetchall()

    infos: list[CommunityInfo] = []
    for ent_uids in communities.values():
        ph = ",".join("?" for _ in ent_uids) or "NULL"
        mems = conn.execute(
            f"SELECT DISTINCT m.uid FROM memories m JOIN memory_entity_links l"
            f" ON l.mem_uid=m.uid WHERE l.ent_uid IN ({ph})"
            f" AND m.status IN ('active','archived')", tuple(ent_uids)).fetchall()
        mem_uids = {r["uid"] for r in mems}
        n = len(ent_uids)
        inner = sum(1 for u, v in g.edges() if u in ent_uids and v in ent_uids)
        possible = n * (n - 1) / 2 if n > 1 else 1
        cohesion = round(inner / possible, 3) if possible else 0.0
        mem_count = len(mem_uids)
        meets_density = (mem_count >= inc.min_mem and n >= inc.min_ent
                         and cohesion >= inc.min_cohesion)
        queries = _queries_30d(conn, mem_uids)
        meets_usage = warmup or queries >= inc.min_queries_30d
        overlap = None
        for d in existing_domains:
            if _jaccard(set(json.loads(d["ent_set"] or "[]")), ent_uids) > inc.overlap_skip:
                overlap = d["slug"]
                break
        infos.append(CommunityInfo(
            ent_uids=frozenset(ent_uids),
            ent_names=[ent_rows[u]["name"] for u in ent_uids if u in ent_rows],
            mem_uids=mem_uids, mem_count=mem_count, ent_count=n, cohesion=cohesion,
            queries_30d=queries, meets_density=meets_density, meets_usage=meets_usage,
            warmup=warmup, overlap_slug=overlap))
    infos.sort(key=lambda i: -i.mem_count)
    return infos


def _deterministic_files(conn: sqlite3.Connection, cfg: Config, dir_path,
                         ent_rows: list[sqlite3.Row], mem_rows: list[sqlite3.Row]) -> str:
    """纯代码生成 timeline.md / entities.md / map.md，返回时间线文本（LLM 素材）。"""
    tl_lines = []
    for m in sorted(mem_rows, key=lambda r: r["happened_at"] or r["created_at"] or ""):
        d = (m["happened_at"] or m["created_at"] or "")[:10]
        tl_lines.append(f"- {d} {'—' if d else ''}{m['content']} [{m['uid']}]")
    timeline = "\n".join(tl_lines) or "- （暂无）"
    (dir_path / "timeline.md").write_text(f"# 时间线\n\n{timeline}\n", encoding="utf-8")

    ent_md = ["# 实体索引", ""]
    for r in sorted(ent_rows, key=lambda r: -r["activation"]):
        aliases = json.loads(r["aliases"] or "[]")
        alias = f"（又称：{'、'.join(aliases)}）" if aliases else ""
        ent_md.append(f"- [[{r['name']}]]{alias} — 激活 {r['activation']}")
    (dir_path / "entities.md").write_text("\n".join(ent_md) + "\n", encoding="utf-8")

    mermaid = ["```mermaid", "graph LR"]
    shown = {r["uid"]: r["name"] for r in sorted(ent_rows, key=lambda r: -r["activation"])[:40]}
    for r in ent_rows:
        if r["uid"] in shown:
            mermaid.append(f"  {r['uid']}[\"{r['name']}\"]")
    for r in conn.execute("SELECT src, dst, relation FROM edges").fetchall():
        if r["src"] in shown and r["dst"] in shown:
            mermaid.append(f"  {r['src']} -- {r['relation']} --> {r['dst']}")
    mermaid.append("```")
    (dir_path / "map.md").write_text("# 关系图\n\n" + "\n".join(mermaid) + "\n",
                                      encoding="utf-8")
    return timeline


def _incubate_with_llm(llm, hint, ent_rows, mem_rows) -> IncubateContent | None:
    if llm.name == "noop":
        return None
    timeline = "\n".join(
        f"- {(m['happened_at'] or m['created_at'] or '')[:10]} {m['content']}" for m in mem_rows)
    payload = [{"content": m["content"], "origin": m["origin"],
                "confidence": m["confidence"]} for m in mem_rows]
    raw = llm.chat_json(
        P.P5_SYSTEM,
        P.p5_user(hint, [r["name"] for r in ent_rows], payload, timeline),
        tier="strong")
    if raw is None:
        return None
    try:
        return IncubateContent.model_validate(raw)
    except Exception as exc:
        log.warning("incubate content invalid: %s", exc)
        return None


def _hatch_community(conn: sqlite3.Connection, cfg: Config, info: CommunityInfo,
                     existing_domain_row: sqlite3.Row | None = None) -> dict:
    """孵化/增量更新一个社区（新建或 grow），返回结果摘要。"""
    ent_rows = conn.execute(
        f"SELECT uid, name, aliases, activation FROM entities WHERE uid IN"
        f" ({','.join('?' for _ in info.ent_uids)})", tuple(info.ent_uids)).fetchall()
    ph = ",".join("?" for _ in info.mem_uids) or "NULL"
    mem_rows = conn.execute(
        f"SELECT uid, content, origin, confidence, happened_at, created_at"
        f" FROM memories WHERE uid IN ({ph}) AND status IN ('active','archived')"
        f" ORDER BY COALESCE(happened_at, created_at)", tuple(info.mem_uids)).fetchall()
    llm = make_llm(cfg.llm)

    if existing_domain_row is None:
        hint = max(ent_rows, key=lambda r: r["activation"])["name"]
        content = _incubate_with_llm(llm, hint, ent_rows, mem_rows)
        slug = _slugify(content.name if content else hint)
        uid = new_uid("dom", slug)
        dir_path = cfg.domains_path / slug
        dir_path.mkdir(parents=True, exist_ok=True)
        _deterministic_files(conn, cfg, dir_path, ent_rows, mem_rows)
        if content:
            (dir_path / "README.md").write_text(content.readme + "\n", encoding="utf-8")
            if content.open_questions:
                (dir_path / "open-questions.md").write_text(
                    "# 开放问题\n\n" + content.open_questions + "\n", encoding="utf-8")
        else:
            (dir_path / "README.md").write_text(
                f"# {hint}（待生成）\n\n> LLM 不可用，综述待下次 dream 生成。"
                f"确定性内容（时间线/实体/关系图）已就绪。\n", encoding="utf-8")
        conn.execute(
            "INSERT INTO domains(uid, slug, name, status, stats, ent_set, dir_path,"
            " created_at, last_grown_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (uid, slug, content.name if content else hint, "active",
             json.dumps({"mem_count": info.mem_count, "ent_count": info.ent_count,
                         "cohesion": info.cohesion, "queries_30d": info.queries_30d,
                         "warmup": info.warmup}, ensure_ascii=False),
             json.dumps(sorted(info.ent_uids)), str(dir_path.relative_to(cfg.data_dir)),
             now_iso(), now_iso()))
        conn.execute(
            f"UPDATE memories SET domain_uid=? WHERE uid IN ({ph})",
            (uid, *info.mem_uids))
        audit(conn, "incubate", f"新域 {slug}：{info.mem_count} 记忆 / {info.ent_count} 实体 / "
              f"内聚 {info.cohesion} / 30天查询 {info.queries_30d}"
              f"{'（冷启动豁免使用门槛）' if info.warmup else ''}")
        return {"slug": slug, "mode": "new", "mem": info.mem_count,
                "ent": info.ent_count, "queries_30d": info.queries_30d}

    d = existing_domain_row
    dir_path = cfg.data_dir / d["dir_path"]
    dir_path.mkdir(parents=True, exist_ok=True)
    _deterministic_files(conn, cfg, dir_path, ent_rows, mem_rows)
    readme_status = _grow_readme(conn, cfg, d, ent_rows, mem_rows)
    conn.execute(
        "UPDATE domains SET stats=?, ent_set=?, last_grown_at=? WHERE uid=?",
        (json.dumps({"mem_count": info.mem_count, "ent_count": info.ent_count,
                     "cohesion": info.cohesion, "queries_30d": info.queries_30d},
                    ensure_ascii=False),
         json.dumps(sorted(info.ent_uids)), now_iso(), d["uid"]))
    conn.execute(f"UPDATE memories SET domain_uid=? WHERE uid IN ({ph})",
                 (d["uid"], *info.mem_uids))
    audit(conn, "incubate", f"增量更新域 {d['slug']}（readme: {readme_status}）")
    return {"slug": d["slug"], "mode": "grow", "readme": readme_status,
            "mem": info.mem_count, "ent": info.ent_count,
            "queries_30d": info.queries_30d}


def run_incubate(conn: sqlite3.Connection, cfg: Config) -> dict:
    infos = detect_communities(conn, cfg)
    if not infos:
        return {"communities": 0, "incubated": [], "skipped": "graph_too_small"}
    domains_by_slug = {d["slug"]: d for d in conn.execute("SELECT * FROM domains").fetchall()}
    results = []
    for info in infos:
        if not info.meets_density:
            continue
        if not info.meets_usage:
            continue
        target = domains_by_slug.get(info.overlap_slug) if info.overlap_slug else None
        results.append(_hatch_community(conn, cfg, info, existing_domain_row=target))
    conn.commit()
    return {"communities": len(infos), "incubated": results, "warmup": infos[0].warmup}


def incubate_now(conn: sqlite3.Connection, cfg: Config, ent_uids: list[str]) -> dict:
    """页面临时催熟（POST /map/.../incubate-now）：密度门槛仍然强制，只豁免使用信号。"""
    inc = cfg.dream.incubate
    ent_uids = list(dict.fromkeys(ent_uids))
    if len(ent_uids) < inc.min_ent:
        return {"ok": False, "reason": f"实体数 {len(ent_uids)} < {inc.min_ent}，密度不足"}
    infos = detect_communities(conn, cfg)
    info = next((i for i in infos if set(ent_uids) <= set(i.ent_uids)), None)
    if info is None or not info.meets_density:
        mem = info.mem_count if info else "?"
        return {"ok": False,
                "reason": f"密度门槛未达标（需记忆≥{inc.min_mem} 实体≥{inc.min_ent} "
                          f"内聚≥{inc.min_cohesion}；当前记忆 {mem}）"}
    domains_by_slug = {d["slug"]: d for d in conn.execute("SELECT * FROM domains").fetchall()}
    target = domains_by_slug.get(info.overlap_slug) if info.overlap_slug else None
    result = _hatch_community(conn, cfg, info, existing_domain_row=target)
    conn.commit()
    return {"ok": True, **result}


def _grow_readme(conn, cfg, domain_row, ent_rows, mem_rows) -> str:
    """已有域 README 增量重写；新长度不足旧版 70% 视为丢内容，拒绝并保留旧版。"""
    readme_path = cfg.data_dir / domain_row["dir_path"] / "README.md"
    old = readme_path.read_text(encoding="utf-8") if readme_path.exists() else ""
    llm = make_llm(cfg.llm)
    if llm.name == "noop":
        return "kept_no_llm"
    timeline = "\n".join(f"- {(m['happened_at'] or m['created_at'] or '')[:10]} {m['content']}"
                         for m in mem_rows)
    payload = [{"content": m["content"], "origin": m["origin"]} for m in mem_rows]
    raw = llm.chat_json(
        P.P5_SYSTEM + "\n\n这是增量更新：请融合旧版 README 与新素材，保留旧版中仍然有效的信息。",
        P.p5_user(domain_row["name"] or domain_row["slug"],
                  [r["name"] for r in ent_rows], payload, timeline)
        + f"\n\n【旧版 README】\n{old}",
        tier="strong")
    if raw is None:
        return "kept_llm_failed"
    try:
        content = IncubateContent.model_validate(raw)
    except Exception:
        return "kept_schema"
    if old and len(content.readme) < len(old) * 0.7:
        audit(conn, "incubate_readme_rejected",
              f"{domain_row['slug']}：新 {len(content.readme)} < 旧 {len(old)}×0.7，保留旧版")
        return "kept_loss_check"
    readme_path.parent.mkdir(parents=True, exist_ok=True)
    readme_path.write_text(content.readme + "\n", encoding="utf-8")
    return "regenerated"
