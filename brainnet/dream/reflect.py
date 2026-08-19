"""dream/reflect：周反思。近 7 天记忆按实体共现聚类 → 洞察写 insights/YYYY-MM.md。

防反馈环：反思产物只写文件，不入库为记忆、不计入孵化门槛
（honcho / OpenClaw 的结构性排除同款纪律）。
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timedelta

import networkx as nx

from ..config import Config
from ..db import now_iso
from ..llm import make_llm

log = logging.getLogger("brainnet.dream.reflect")

PROMPT_SYS = """你是个人记忆的反思者。给你最近一周的记忆（已按主题聚成若干簇），
产出高阶洞察：反复出现的主题、模式与趋势、值得注意的变化、悬而未决的事。
只使用给定素材，中文 markdown 输出，每条洞察一行（- 开头），最多 10 条。"""
PROMPT_USR = "【记忆簇】\n{clusters}"


def _clusters(conn: sqlite3.Connection, since: str) -> list[dict]:
    """实体共现连通分量：同一记忆提及的实体互连，连通块即主题簇。"""
    rows = conn.execute(
        "SELECT m.uid, m.content, m.importance FROM memories m"
        " WHERE m.status='active' AND m.created_at >= ? ORDER BY m.importance DESC",
        (since,)).fetchall()
    if not rows:
        return []
    ph = ",".join("?" for _ in rows) or "NULL"
    links = conn.execute(
        f"SELECT l.mem_uid, l.ent_uid FROM memory_entity_links l"
        f" JOIN entities e ON e.uid=l.ent_uid WHERE l.mem_uid IN ({ph})", 
        tuple(r["uid"] for r in rows)).fetchall()
    ent_names = {r["uid"]: r["name"] for r in conn.execute(
        "SELECT uid, name FROM entities").fetchall()}
    mem_of = {r["uid"]: r for r in rows}
    g = nx.Graph()
    for l in links:
        g.add_node(l["mem_uid"])
    by_ent: dict[str, list[str]] = {}
    for l in links:
        by_ent.setdefault(l["ent_uid"], []).append(l["mem_uid"])
    for ent_uid, mems in by_ent.items():
        for i in range(len(mems) - 1):
            g.add_edge(mems[i], mems[i + 1])
    clusters = []
    for comp in nx.connected_components(g):
        mems = [mem_of[u] for u in comp if u in mem_of]
        if not mems:
            continue
        ents = sorted({ent_names[e] for e, ms in by_ent.items()
                       if set(ms) & comp})
        clusters.append({"entities": ents[:8],
                         "top": [m["content"] for m in
                                 sorted(mems, key=lambda r: -r["importance"])[:5]]})
    clusters.sort(key=lambda c: -len(c["top"]))
    return clusters[:10]


def run_reflect(conn: sqlite3.Connection, cfg: Config) -> dict:
    since = (datetime.now().astimezone() - timedelta(days=7)).isoformat(timespec="seconds")
    clusters = _clusters(conn, since)
    if not clusters:
        return {"clusters": 0}
    body = "\n\n".join(
        f"簇{i}（{', '.join(c['entities'])}）：\n" + "\n".join(f"- {t}" for t in c["top"])
        for i, c in enumerate(clusters, 1))

    llm = make_llm(cfg.llm)
    insight = llm.chat_text(PROMPT_SYS, PROMPT_USR.format(clusters=body), tier="main")
    if not insight:
        # 确定性降级：纯统计摘要
        insight = "\n".join(
            f"- 主题「{', '.join(c['entities'])}」本周 {len(c['top'])} 条高重要性记忆"
            for c in clusters)

    month = datetime.now().strftime("%Y-%m")
    cfg.insights_path.mkdir(parents=True, exist_ok=True)
    f = cfg.insights_path / f"{month}.md"
    header = f"\n## 周反思 {now_iso()[:10]}\n\n"
    with f.open("a", encoding="utf-8") as fh:
        fh.write(header + insight.rstrip() + "\n")
    return {"clusters": len(clusters), "written": str(f.relative_to(cfg.data_dir))}
