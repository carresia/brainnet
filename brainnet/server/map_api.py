"""Brain Map API：记忆可视化的只读投影 + 三个轻干预端点（改名/置顶/催熟）。

全部数据来自现有表与文件，零新增存储。挂载于 http_api（127.0.0.1）。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

from pydantic import BaseModel

from ..config import Config
from ..db import connect, init_db
from ..dream.incubate import detect_communities, incubate_now, _slugify

log = logging.getLogger("brainnet.map")

router = None


class RenameReq(BaseModel):
    name: str


class IncubateReq(BaseModel):
    ents: list[str]


def _heat(conn, mem_uids: set[str]) -> float:
    """分区热度：成员记忆激活均值 / 1.5，clamp [0,1] —— fMRI 式着色依据。"""
    if not mem_uids:
        return 0.0
    ph = ",".join("?" for _ in mem_uids)
    row = conn.execute(
        f"SELECT AVG(activation) a FROM memories WHERE uid IN ({ph})"
        f" AND status IN ('active','archived')", tuple(mem_uids)).fetchone()
    return round(min(max((row["a"] or 0) / 1.5, 0), 1), 3)


def _region_domain(conn, cfg: Config, d) -> dict:
    stats = json.loads(d["stats"] or "{}")
    ent_uids = set(json.loads(d["ent_set"] or "[]"))
    ph = ",".join("?" for _ in ent_uids) or "NULL"
    mem_uids = {r["uid"] for r in conn.execute(
        f"SELECT DISTINCT m.uid FROM memories m JOIN memory_entity_links l"
        f" ON l.mem_uid=m.uid WHERE l.ent_uid IN ({ph})"
        f" AND m.status IN ('active','archived')", tuple(ent_uids)).fetchall()}
    return {
        "kind": "domain" if d["status"] == "active" else "dormant",
        "uid": d["uid"], "slug": d["slug"], "name": d["name"] or d["slug"],
        "mem_count": stats.get("mem_count", len(mem_uids)),
        "ent_count": stats.get("ent_count", len(ent_uids)),
        "cohesion": stats.get("cohesion", 0),
        "queries_30d": stats.get("queries_30d", 0),
        "heat": _heat(conn, mem_uids),
        "pinned": bool(d["pinned"]),
        "last_grown_at": d["last_grown_at"],
        "has_readme": (cfg.data_dir / d["dir_path"] / "README.md").exists(),
    }


def build_map_router(cfg: Config, conn):
    from fastapi import APIRouter, HTTPException
    from pydantic import BaseModel

    api = APIRouter(prefix="/map", tags=["brain-map"])

    # ---------- ① 分区总览（皮层视图） ----------
    @api.get("/overview")
    def overview():
        domains = conn.execute(
            "SELECT * FROM domains ORDER BY pinned DESC, last_grown_at DESC").fetchall()
        regions = [_region_domain(conn, cfg, d) for d in domains]
        domain_slugs = {r["slug"] for r in regions}

        # 萌芽/发展中社区：自动涌现但未（够格）孵化的
        infos = detect_communities(conn, cfg)
        seen: set[frozenset] = set()
        for info in infos:
            key = info.ent_uids
            if key in seen or info.overlap_slug in domain_slugs:
                continue
            seen.add(key)
            inc = cfg.dream.incubate
            if info.meets_density and not info.meets_usage:
                hint = f"再被不同问法检索 {inc.min_queries_30d - info.queries_30d} 次可自动建库"
                kind = "sprout"                     # 萌芽：密度够，差使用信号
            elif not info.meets_density and info.mem_count >= max(3, inc.min_mem // 2):
                hint = f"再积累 {inc.min_mem - info.mem_count} 条记忆可开始评估建库"
                kind = "growing"                    # 发展中：密度也不够但已有规模
            else:
                continue
            regions.append({
                "kind": kind, "uid": None, "slug": None,
                "name": "、".join(info.ent_names[:3]) + ("" if len(info.ent_names) <= 3 else "…"),
                "mem_count": info.mem_count, "ent_count": info.ent_count,
                "cohesion": info.cohesion, "queries_30d": info.queries_30d,
                "heat": _heat(conn, info.mem_uids), "pinned": False,
                "last_grown_at": None, "has_readme": False,
                "growth_hint": hint, "ent_uids": sorted(info.ent_uids),
            })
        regions.sort(key=lambda r: (not r["pinned"], -r["heat"]))

        # 层级：粗分辨率（0.5）大类 → 子分区（成熟域的归组提示）
        hierarchy = None
        try:
            coarse = detect_communities(conn, cfg, resolution=0.5)
            by_slug = {r["slug"]: r for r in regions if r["slug"]}
            groups = []
            for c in coarse:
                members = [by_slug[s]["name"] for s in domain_slugs
                           if by_slug.get(s) and set(json.loads(
                               next(d["ent_set"] for d in domains if d["slug"] == s) or "[]"
                           )) & set(c.ent_uids)]
                if len(members) >= 2:
                    groups.append({"name": "、".join(c.ent_names[:2]), "members": members})
            if groups:
                hierarchy = groups
        except Exception as exc:  # 层级是增强信息，失败不阻塞总览
            log.debug("hierarchy failed: %s", exc)

        totals = {}
        for t in ("memories", "entities", "edges", "domains", "recall_log"):
            totals[t] = conn.execute(f"SELECT COUNT(*) c FROM {t}").fetchone()["c"]
        totals["intents_active"] = conn.execute(
            "SELECT COUNT(*) c FROM intents WHERE status='active'").fetchone()["c"]
        return {"regions": regions, "totals": totals, "hierarchy": hierarchy}

    # ---------- 分区详情 ----------
    @api.get("/domain/{slug}")
    def domain_detail(slug: str):
        d = conn.execute("SELECT * FROM domains WHERE slug=?", (slug,)).fetchone()
        if d is None:
            raise HTTPException(404, "domain not found")
        base = _region_domain(conn, cfg, d)
        dir_path = cfg.data_dir / d["dir_path"]
        files = {}
        for fname in ("README.md", "open-questions.md"):
            p = dir_path / fname
            files[fname.replace(".md", "")] = p.read_text(encoding="utf-8") if p.exists() else None
        ent_uids = json.loads(d["ent_set"] or "[]")
        ph = ",".join("?" for _ in ent_uids) or "NULL"
        mems = conn.execute(
            f"SELECT uid, content, type, origin, happened_at, created_at, importance,"
            f" activation, status FROM memories m JOIN memory_entity_links l"
            f" ON l.mem_uid=m.uid WHERE l.ent_uid IN ({ph})"
            f" ORDER BY COALESCE(happened_at, created_at) DESC LIMIT 200",
            tuple(ent_uids)).fetchall()
        ents = conn.execute(
            f"SELECT uid, name, aliases, activation FROM entities WHERE uid IN ({ph})",
            tuple(ent_uids)).fetchall()
        return {**base, "files": files,
                "memories": [dict(m) for m in mems],
                "entities": [dict(e) | {"aliases": json.loads(e["aliases"] or "[]")}
                             for e in ents]}

    # ---------- ③ 语义网（L2 投影） ----------
    @api.get("/graph")
    def graph(limit: int = 150):
        limit = max(10, min(limit, 400))
        node_rows = conn.execute(
            "SELECT e.uid, e.name, e.aliases, e.etype, e.activation,"
            " (SELECT m.domain_uid FROM memory_entity_links l JOIN memories m"
            "  ON m.uid=l.mem_uid WHERE l.ent_uid=e.uid AND m.domain_uid IS NOT NULL"
            "  GROUP BY m.domain_uid ORDER BY COUNT(*) DESC LIMIT 1) region_uid"
            " FROM entities e ORDER BY e.activation DESC LIMIT ?", (limit,)).fetchall()
        uids = [r["uid"] for r in node_rows]
        if not uids:
            return {"nodes": [], "edges": []}
        ph = ",".join("?" for _ in uids)
        # 显式关系边（distill 提炼/dream 规整）∪ 同记忆共现边（知识网的实际骨架）
        explicit = conn.execute(
            f"SELECT src, dst, relation FROM edges WHERE src IN ({ph}) AND dst IN ({ph})",
            tuple(uids) * 2).fetchall()
        seen_pairs = {(min(r["src"], r["dst"]), max(r["src"], r["dst"])) for r in explicit}
        cooc = []
        for r in conn.execute(
                f"SELECT l1.ent_uid a, l2.ent_uid b, COUNT(*) c FROM memory_entity_links l1"
                f" JOIN memory_entity_links l2 ON l1.mem_uid=l2.mem_uid AND l1.ent_uid<l2.ent_uid"
                f" JOIN memories m ON m.uid=l1.mem_uid AND m.status='active'"
                f" WHERE l1.ent_uid IN ({ph}) AND l2.ent_uid IN ({ph})"
                f" GROUP BY l1.ent_uid, l2.ent_uid ORDER BY c DESC LIMIT ?",
                (*uids, *uids, limit * 3)):
            key = (min(r["a"], r["b"]), max(r["a"], r["b"]))
            if key not in seen_pairs:
                seen_pairs.add(key)
                cooc.append({"source": r["a"], "target": r["b"], "relation": "共现"})
        edges = [{"source": r["src"], "target": r["dst"], "relation": r["relation"]}
                 for r in explicit] + cooc
        degree: dict[str, int] = {}
        for e in edges:
            degree[e["source"]] = degree.get(e["source"], 0) + 1
            degree[e["target"]] = degree.get(e["target"], 0) + 1
        archived_uids = {r["mem_uid"] for r in conn.execute(
            f"SELECT DISTINCT l.mem_uid FROM memory_entity_links l"
            f" JOIN memories m ON m.uid=l.mem_uid WHERE l.ent_uid IN ({ph})"
            f" AND m.status='archived'", tuple(uids))}
        region_names = {r["uid"]: r["slug"] for r in
                        conn.execute("SELECT uid, slug FROM domains").fetchall()}
        return {
            "nodes": [{"id": r["uid"], "name": r["name"], "type": r["etype"],
                       "degree": degree.get(r["uid"], 0), "activation": r["activation"],
                       "region": region_names.get(r["region_uid"]),
                       "cold": bool(archived_uids)} for r in node_rows],
            "edges": edges,
        }

    # ---------- ② 情景流（L1 时间线投影） ----------
    @api.get("/timeline")
    def timeline(month: str | None = None, include_archived: bool = False):
        month = month or datetime.now().strftime("%Y-%m")
        start = f"{month}-01"
        try:
            y, m = int(month[:4]), int(month[5:7])
            ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
            end = f"{ny}-{nm:02d}-01"
        except Exception:
            raise HTTPException(400, "month must be YYYY-MM")
        statuses = "('active','superseded')" + (",'archived'" if include_archived else "")
        rows = conn.execute(
            f"SELECT uid, content, type, origin, importance, status, happened_at,"
            f" created_at, source_ref FROM memories WHERE status IN {statuses}"
            f" AND COALESCE(happened_at, created_at) >= ? AND COALESCE(happened_at, created_at) < ?"
            f" ORDER BY COALESCE(happened_at, created_at)", (start, end)).fetchall()
        days: dict[str, list] = {}
        for r in rows:
            d = (r["happened_at"] or r["created_at"])[:10]
            days.setdefault(d, []).append(dict(r))
        prev = (datetime.strptime(start, "%Y-%m-%d")
                - timedelta(days=1)).strftime("%Y-%m")
        return {"month": month, "prev": prev, "next": end[:7],
                "days": [{"date": k, "items": v} for k, v in sorted(days.items())]}

    # ---------- ⑤ 记忆体检（元认知） ----------
    @api.get("/stats")
    def stats():
        since = (datetime.now().astimezone() - timedelta(days=7)
                 ).isoformat(timespec="seconds")
        week_new = conn.execute(
            "SELECT COUNT(*) c FROM memories WHERE created_at >= ?", (since,)).fetchone()["c"]
        week_superseded = conn.execute(
            "SELECT COUNT(*) c FROM memories WHERE status='superseded'"
            " AND updated_at >= ?", (since,)).fetchone()["c"]
        origin_rows = conn.execute(
            "SELECT origin, COUNT(*) c FROM memories WHERE status='active'"
            " GROUP BY origin").fetchall()
        origins = {r["origin"]: r["c"] for r in origin_rows}
        top = conn.execute(
            "SELECT uid, content, access_count, activation FROM memories"
            " WHERE status='active' ORDER BY access_count DESC, activation DESC LIMIT 5").fetchall()
        intents = conn.execute(
            "SELECT status, COUNT(*) c FROM intents GROUP BY status").fetchall()
        recalls_7d = conn.execute(
            "SELECT COUNT(*) c FROM recall_log WHERE created_at >= ?", (since,)).fetchone()["c"]
        self_n = origins.get("self", 0) + origins.get("derived", 0)
        ext_n = origins.get("external", 0)
        return {
            "week_new": week_new, "week_superseded": week_superseded,
            "recalls_7d": recalls_7d,
            "self_ratio": round(self_n / (self_n + ext_n), 3) if (self_n + ext_n) else None,
            "external_ratio": round(ext_n / (self_n + ext_n), 3) if (self_n + ext_n) else None,
            "top_memories": [dict(r) for r in top],
            "intents": {r["status"]: r["c"] for r in intents},
            "origin_counts": origins,
        }

    # ---------- ④ 待办意图 ----------
    @api.get("/intents")
    def intents():
        rows = conn.execute(
            "SELECT uid, content, trigger_time, trigger_keywords, status,"
            " fired_count, expiry FROM intents"
            " WHERE status='active' ORDER BY trigger_time IS NULL, trigger_time").fetchall()
        return {"items": [dict(r) | {"trigger_keywords": json.loads(
            r["trigger_keywords"] or "[]")} for r in rows]}

    # ---------- 干预：改名 / 置顶 / 催熟 ----------
    @api.post("/domain/{slug}/rename")
    def rename(slug: str, req: RenameReq):
        d = conn.execute("SELECT * FROM domains WHERE slug=?", (slug,)).fetchone()
        if d is None:
            raise HTTPException(404, "domain not found")
        new_slug = _slugify(req.name)
        if new_slug != slug:
            if conn.execute("SELECT 1 FROM domains WHERE slug=?", (new_slug,)).fetchone():
                raise HTTPException(409, f"slug 已存在：{new_slug}")
            old_dir = cfg.data_dir / d["dir_path"]
            new_dir = cfg.domains_path / new_slug
            if old_dir.exists():
                old_dir.rename(new_dir)
            conn.execute(
                "UPDATE domains SET slug=?, name=?, dir_path=?, last_grown_at=last_grown_at"
                " WHERE uid=?", (new_slug, req.name,
                                 str(new_dir.relative_to(cfg.data_dir)), d["uid"]))
        else:
            conn.execute("UPDATE domains SET name=? WHERE uid=?", (req.name, d["uid"]))
        conn.commit()
        return {"ok": True, "slug": new_slug, "name": req.name}

    @api.post("/domain/{slug}/pin")
    def pin(slug: str):
        d = conn.execute("SELECT pinned FROM domains WHERE slug=?", (slug,)).fetchone()
        if d is None:
            raise HTTPException(404, "domain not found")
        conn.execute("UPDATE domains SET pinned=? WHERE slug=?",
                     (0 if d["pinned"] else 1, slug))
        conn.commit()
        return {"ok": True, "pinned": not d["pinned"]}

    @api.post("/domain/incubate-now")
    def incubate_now_ep(req: IncubateReq):
        return incubate_now(conn, cfg, req.ents)

    return api
