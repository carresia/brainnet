"""recall：四路召回（BM25/向量/图2跳/时间窗）→ 加权 RRF + agreement bonus →
激活值参与最终排序 → recall_log 落盘（使用驱动晋升的一等信号）。

预算纪律：整体 8s 软预算逐路检查；单路异常跳过；连续超时熔断进入 BM35-only；
全失败退化为时间线直读。任何失败不阻塞问答。
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from dataclasses import dataclass, field

from ..config import Config
from ..db import now_iso
from ..embed import make_embedder, pack_vec, normalize
from ..fts import fts_query
from .query import parse_time_expr, link_entities, normalize_query
from ..pipeline.models import Hit

log = logging.getLogger("brainnet.recall")

ACTIVE_STATUSES = ("active", "archived")  # archived 仍可被搜到（激活值排序自然靠后）


class _Breaker:
    """进程内熔断器：连续 N 次整体超时 → 冷却期内直接 BM25-only。"""

    def __init__(self, fails: int, cooldown: int) -> None:
        self.limit, self.cooldown = fails, cooldown
        self._fails = 0
        self._until = 0.0

    def tripped(self) -> bool:
        return time.monotonic() < self._until

    def record(self, ok: bool) -> None:
        if ok:
            self._fails = 0
            return
        self._fails += 1
        if self._fails >= self.limit:
            self._until = time.monotonic() + self.cooldown
            self._fails = 0


_breaker: _Breaker | None = None


def get_breaker(cfg: Config) -> _Breaker:
    global _breaker
    if _breaker is None:
        _breaker = _Breaker(cfg.recall.breaker_fails, cfg.recall.breaker_cooldown_seconds)
    return _breaker


def reset_breaker() -> None:
    global _breaker
    _breaker = None


@dataclass
class RecallResult:
    hits: list[Hit] = field(default_factory=list)
    degraded: str = "none"     # none | bm25_only | no_time_filter | timeline_only
    latency_ms: int = 0
    time_window: tuple[str, str] | None = None
    linked_entities: list[str] = field(default_factory=list)


def _bm25(conn: sqlite3.Connection, query: str, top_k: int,
          statuses: tuple) -> list[str]:
    q = fts_query(query)
    if not q:
        return []
    st = ",".join("?" for _ in statuses)
    rows = conn.execute(
        f"SELECT m.uid FROM memories_fts f JOIN memories m ON m.id=f.rowid "
        f"WHERE memories_fts MATCH ? AND m.status IN ({st}) "
        f"ORDER BY bm25(memories_fts) LIMIT ?", (q, *statuses, top_k)).fetchall()
    return [r["uid"] for r in rows]


def _vector(conn: sqlite3.Connection, cfg: Config, query: str, top_k: int,
            statuses: tuple) -> list[str]:
    embedder = make_embedder(cfg.embedding)
    if embedder.name == "noop":
        raise RuntimeError("embedder unavailable")
    vec = embedder.embed_texts([query])
    if not vec:
        raise RuntimeError("embed failed")
    blob = pack_vec(normalize(vec[0]))
    st = ",".join("?" for _ in statuses)
    rows = conn.execute(
        f"SELECT m.uid, v.distance FROM memories_vec v JOIN memories m ON m.id=v.rowid "
        f"WHERE v.embedding MATCH ? AND k=? AND m.status IN ({st})",
        (blob, top_k, *statuses)).fetchall()
    return [r["uid"] for r in rows]


def _graph(conn: sqlite3.Connection, cfg: Config, ent_uids: list[str], top_k: int) -> list[str]:
    """图 2 跳扩展：命中实体 → 邻域实体（按跳数）→ 其关联记忆（活跃优先）。"""
    if not ent_uids:
        return []
    hop1: set[str] = set(ent_uids)
    for uid in ent_uids:
        for r in conn.execute(
                "SELECT src, dst FROM edges WHERE src=? OR dst=?", (uid, uid)).fetchall():
            hop1.add(r["src"] if r["src"] != uid else r["dst"])
    hop2: set[str] = set()
    for uid in list(hop1)[:80]:
        for r in conn.execute(
                "SELECT src, dst FROM edges WHERE src=? OR dst=?", (uid, uid)).fetchall():
            hop2.add(r["src"] if r["src"] != uid else r["dst"])
    neighborhood = hop1 | hop2
    if not neighborhood:
        return []
    ph = ",".join("?" for _ in neighborhood)
    rows = conn.execute(
        f"SELECT m.uid, SUM(m.activation) s FROM memories m "
        f"JOIN memory_entity_links l ON l.mem_uid=m.uid "
        f"WHERE l.ent_uid IN ({ph}) AND m.status='active' "
        f"GROUP BY m.uid ORDER BY s DESC LIMIT ?", (*neighborhood, top_k)).fetchall()
    return [r["uid"] for r in rows]


def _in_window(row: sqlite3.Row, window: tuple[str, str]) -> bool:
    t = row["happened_at"] or row["created_at"]
    return bool(t and window[0] <= t < window[1])


def _timeline(conn: sqlite3.Connection, window: tuple[str, str], top_k: int) -> list[str]:
    rows = conn.execute(
        "SELECT uid FROM memories WHERE status='active' AND "
        "COALESCE(happened_at, created_at) >= ? AND COALESCE(happened_at, created_at) < ? "
        "ORDER BY importance DESC, activation DESC LIMIT ?", (*window, top_k)).fetchall()
    return [r["uid"] for r in rows]


def recall(conn: sqlite3.Connection, cfg: Config, query: str,
           budget_ms: int | None = None, include_history: bool = False) -> RecallResult:
    t0 = time.monotonic()
    budget = (budget_ms or cfg.recall.budget_ms) / 1000
    rc = cfg.recall
    result = RecallResult()
    statuses = ("active", "archived", "superseded") if include_history else ACTIVE_STATUSES

    window = parse_time_expr(query)
    result.time_window = window
    ent_rows = link_entities(conn, query)
    result.linked_entities = [r["name"] for r in ent_rows]

    lanes: dict[str, list[str]] = {}
    breaker = get_breaker(cfg)
    vector_ok = not breaker.tripped()

    def remaining() -> float:
        return budget - (time.monotonic() - t0)

    # Lane 1: BM25（永远在线）
    try:
        lanes["bm25"] = _bm25(conn, query, rc.max_hits * 3, statuses)
    except Exception as exc:
        log.warning("bm25 lane failed: %s", exc)

    # Lane 2: 向量
    if vector_ok and remaining() > 1.5:
        try:
            lanes["vec"] = _vector(conn, cfg, query, rc.max_hits * 3, statuses)
        except Exception as exc:
            log.info("vec lane degraded: %s", exc)

    # Lane 3: 图 2 跳
    ent_uids = [r["uid"] for r in ent_rows]
    if ent_uids and remaining() > 0.5:
        try:
            lanes["graph"] = _graph(conn, cfg, ent_uids, rc.max_hits * 2)
        except Exception as exc:
            log.warning("graph lane failed: %s", exc)

    # 时间过滤（对已召回集合施加；过滤后为空则放宽，标记 degraded）
    if window and lanes:
        filtered: dict[str, list[str]] = {}
        for k, uids in lanes.items():
            kept = []
            for uid in uids:
                row = conn.execute(
                    "SELECT happened_at, created_at FROM memories WHERE uid=?", (uid,)).fetchone()
                if row and _in_window(row, window):
                    kept.append(uid)
            if kept:
                filtered[k] = kept
        if filtered:
            lanes = filtered
        elif lanes:
            result.degraded = "no_time_filter"   # 时间窗内无命中：放宽避免空结果

    # Lane 4 兜底：时间线直读（无任何命中且有时间窗）
    if not any(lanes.values()) and window:
        lanes["time"] = _timeline(conn, window, rc.max_hits)
        if lanes["time"]:
            result.degraded = "timeline_only"

    # RRF 融合 + agreement bonus
    weights = {"bm25": 1.0, "vec": 1.0, "graph": 0.5, "time": 0.3}
    rrf: dict[str, float] = {}
    lane_hits: dict[str, set[str]] = {}
    for lane, uids in lanes.items():
        for rank, uid in enumerate(uids):
            if lane in lane_hits.get(uid, set()):
                continue                     # 同一 lane 内去重
            lane_hits.setdefault(uid, set()).add(lane)
            rrf[uid] = rrf.get(uid, 0.0) + weights.get(lane, 1.0) / (rc.rrf_k + rank + 1)
    if not rrf:
        result.latency_ms = int((time.monotonic() - t0) * 1000)
        _log_recall(conn, query, [], [], result)
        breaker.record(ok=not result.degraded or result.degraded == "no_time_filter")
        return result

    max_rrf = max(rrf.values()) or 1.0
    rows = {r["uid"]: r for r in conn.execute(
        f"SELECT * FROM memories WHERE uid IN ({','.join('?'*len(rrf))}) "
        f"AND status IN ({','.join('?'*len(statuses))})",
        (*rrf.keys(), *statuses)).fetchall()}

    scored: list[Hit] = []
    for uid, s in rrf.items():
        row = rows.get(uid)
        if row is None:
            continue
        norm = s / max_rrf
        agreement = 0.05 * (len(lane_hits.get(uid, set())) - 1)
        final = (rc.w_retrieval * min(norm + agreement, 1.0)
                 + rc.w_activation * min(row["activation"] / 1.5, 1.0)
                 + rc.w_importance * row["importance"] / 10)
        scored.append(Hit(
            uid=uid, content=row["content"], type=row["type"], origin=row["origin"],
            status=row["status"], happened_at=row["happened_at"], created_at=row["created_at"],
            importance=row["importance"], activation=row["activation"], score=round(final, 4),
            sources=sorted(lane_hits.get(uid, set())), source_ref=row["source_ref"]))
    scored.sort(key=lambda h: h.score, reverse=True)
    result.hits = scored[: rc.max_hits]

    result.latency_ms = int((time.monotonic() - t0) * 1000)
    _log_recall(conn, query, [h.uid for h in result.hits], [], result,
                entity_names=result.linked_entities)
    breaker.record(ok=result.latency_ms <= budget * 1000)
    return result


def _log_recall(conn: sqlite3.Connection, query: str, hits: list[str], cited: list[str],
                result: RecallResult, entity_names: list[str] | None = None) -> None:
    conn.execute(
        "INSERT INTO recall_log(query, query_norm, hit_mem_uids, cited_mem_uids,"
        " latency_ms, degraded, created_at) VALUES (?,?,?,?,?,?,?)",
        (query, normalize_query(query, entity_names or []),
         json.dumps(hits), json.dumps(cited), result.latency_ms,
         result.degraded, now_iso()))
    conn.execute(
        "UPDATE memories SET access_count=access_count+1, last_accessed_at=? "
        f"WHERE uid IN ({','.join('?'*len(hits)) or 'NULL'})",
        (now_iso(), *hits))
    conn.commit()


def mark_cited(conn: sqlite3.Connection, query: str, cited_uids: list[str]) -> None:
    """答案组装后被引用的记忆补记（answer 阶段调用；同时作为 Karpathy 正反馈信号）。"""
    row = conn.execute(
        "SELECT id, query FROM recall_log ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        return
    conn.execute("UPDATE recall_log SET cited_mem_uids=? WHERE id=?",
                 (json.dumps(cited_uids), row["id"]))
    for uid in cited_uids:
        conn.execute("UPDATE memories SET activation=MIN(activation+0.05, 1.5) "
                     "WHERE uid=? AND status='active'", (uid,))
    conn.commit()
