"""dream/incubate：领域孵化（"自动建知识库"）。

流程：活跃证据构图 → Louvain 社区检测 → 孵化门槛（密度 + 使用信号，冷启动豁免使用信号）
→ 确定性文件（timeline/entities/map，纯代码）+ LLM 生成（README/open-questions，强档）
→ 回填 domain_uid；与已有域高重叠则增量更新而非新建；README 增量重写带损失率检查。

库不是设计出来的，是长出来的：光写得多长不出库，还要被反复问起（使用信号门槛）。
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
from datetime import datetime, timedelta

import networkx as nx
import community as community_louvain

from ..config import Config
from ..db import audit, now_iso, new_uid
from ..llm import make_llm
from ..pipeline import prompts as P
from ..pipeline.models import IncubateContent

log = logging.getLogger("brainnet.dream.incubate")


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


def _community_stats(conn: sqlite3.Connection, g: nx.Graph, ent_uids: set[str]) -> dict:
    ph = ",".join("?" for _ in ent_uids) or "NULL"
    mems = conn.execute(
        f"SELECT DISTINCT m.uid FROM memories m JOIN memory_entity_links l"
        f" ON l.mem_uid=m.uid WHERE l.ent_uid IN ({ph}) AND m.status IN ('active','archived')",
        tuple(ent_uids)).fetchall()
    mem_uids = {r["uid"] for r in mems}
    n = len(ent_uids)
    inner_edges = sum(1 for u, v in g.edges() if u in ent_uids and v in ent_uids)
    possible = n * (n - 1) / 2 if n > 1 else 1
    return {"mem_uids": mem_uids, "mem_count": len(mem_uids), "ent_count": n,
            "cohesion": round(inner_edges / possible, 3) if possible else 0.0}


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


def _deterministic_files(conn: sqlite3.Connection, cfg: Config, dir_path,
                         ent_rows: list[sqlite3.Row], mem_rows: list[sqlite3.Row]) -> str:
    """纯代码生成 timeline.md / entities.md / map.md，返回时间线文本（LLM 素材）。"""
    name_of = {r["uid"]: r["name"] for r in ent_rows}
    tl_lines = []
    for m in sorted(mem_rows, key=lambda r: r["happened_at"] or r["created_at"] or ""):
        d = (m["happened_at"] or m["created_at"] or "")[:10]
        tl_lines.append(f"- {d} {'—' if d else ''}{m['content']} [{m['uid']}]")
    timeline = "\n".join(tl_lines) or "- （暂无）"
    (dir_path / "timeline.md").write_text(
        f"# 时间线\n\n{timeline}\n", encoding="utf-8")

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


def run_incubate(conn: sqlite3.Connection, cfg: Config) -> dict:
    inc = cfg.dream.incubate
    g = _build_graph(conn)
    if g.number_of_nodes() < inc.min_ent:
        return {"communities": 0, "incubated": [], "skipped": "graph_too_small"}

    partition = community_louvain.best_partition(g)
    communities: dict[int, set[str]] = {}
    for uid, cid in partition.items():
        communities.setdefault(cid, set()).add(uid)

    total_logs = conn.execute("SELECT COUNT(*) c FROM recall_log").fetchone()["c"]
    warmup = total_logs < inc.warmup_recall_logs
    ent_rows_all = {r["uid"]: r for r in conn.execute(
        "SELECT uid, name, aliases, activation FROM entities").fetchall()}
    existing_domains = conn.execute("SELECT * FROM domains").fetchall()

    results = []
    for cid, ent_uids in communities.items():
        stats = _community_stats(conn, g, ent_uids)
        if (stats["mem_count"] < inc.min_mem or stats["ent_count"] < inc.min_ent
                or stats["cohesion"] < inc.min_cohesion):
            continue
        queries = _queries_30d(conn, stats["mem_uids"])
        if not warmup and queries < inc.min_queries_30d:
            continue

        # 与已有域重叠：高重叠 → 增量更新；否则新建
        target = None
        for d in existing_domains:
            d_set = set(json.loads(d["ent_set"] or "[]"))
            if _jaccard(d_set, ent_uids) > inc.overlap_skip:
                target = d
                break

        ent_rows = [ent_rows_all[u] for u in ent_uids if u in ent_rows_all]
        ph = ",".join("?" for _ in stats["mem_uids"]) or "NULL"
        mem_rows = conn.execute(
            f"SELECT uid, content, origin, confidence, happened_at, created_at"
            f" FROM memories WHERE uid IN ({ph}) AND status IN ('active','archived')"
            f" ORDER BY COALESCE(happened_at, created_at)",
            tuple(stats["mem_uids"])).fetchall()

        if target is None:
            hint = max(ent_rows, key=lambda r: r["activation"])["name"]
            llm = make_llm(cfg.llm)
            content = _incubate_with_llm(conn, cfg, llm, hint, ent_rows, mem_rows)
            slug = _slugify(content.name if content else hint)
            uid = new_uid("dom", slug)
            dir_path = cfg.domains_path / slug
            dir_path.mkdir(parents=True, exist_ok=True)
            timeline = _deterministic_files(conn, cfg, dir_path, ent_rows, mem_rows)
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
                 json.dumps({**{k: v for k, v in stats.items() if k != "mem_uids"},
                             "queries_30d": queries, "warmup": warmup}, ensure_ascii=False),
                 json.dumps(sorted(ent_uids)), str(dir_path.relative_to(cfg.data_dir)),
                 now_iso(), now_iso()))
            ph2 = ",".join("?" for _ in stats["mem_uids"]) or "NULL"
            conn.execute(
                f"UPDATE memories SET domain_uid=? WHERE uid IN ({ph2})",
                (uid, *stats["mem_uids"]))
            audit(conn, "incubate", f"新域 {slug}：{stats['mem_count']} 记忆 / "
                  f"{stats['ent_count']} 实体 / 内聚 {stats['cohesion']} / 30天查询 {queries}"
                  f"{'（冷启动豁免使用门槛）' if warmup else ''}")
            results.append({"slug": slug, "mode": "new", "mem": stats["mem_count"],
                            "ent": stats["ent_count"], "queries_30d": queries})
        else:
            dir_path = cfg.data_dir / target["dir_path"]
            dir_path.mkdir(parents=True, exist_ok=True)
            _deterministic_files(conn, cfg, dir_path, ent_rows, mem_rows)
            readme = _grow_readme(conn, cfg, target, ent_rows, mem_rows)
            conn.execute(
                "UPDATE domains SET stats=?, ent_set=?, last_grown_at=? WHERE uid=?",
                (json.dumps({**{k: v for k, v in stats.items() if k != "mem_uids"},
                             "queries_30d": queries}, ensure_ascii=False),
                 json.dumps(sorted(ent_uids)), now_iso(), target["uid"]))
            ph2 = ",".join("?" for _ in stats["mem_uids"]) or "NULL"
            conn.execute(
                f"UPDATE memories SET domain_uid=? WHERE uid IN ({ph2})",
                (target["uid"], *stats["mem_uids"]))
            audit(conn, "incubate", f"增量更新域 {target['slug']}（readme: {readme}）")
            results.append({"slug": target["slug"], "mode": "grow", "readme": readme,
                            "mem": stats["mem_count"], "ent": stats["ent_count"],
                            "queries_30d": queries})

    conn.commit()
    return {"communities": len(communities), "incubated": results,
            "warmup": warmup}


def _incubate_with_llm(conn, cfg, llm, hint, ent_rows, mem_rows) -> IncubateContent | None:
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
