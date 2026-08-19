"""Brain Map API 测试：overview 分区涌现、timeline、stats、干预端点。"""
import json

import pytest
from fastapi.testclient import TestClient

from brainnet.pipeline.distill import distill_batch
from brainnet.ingest.service import ingest, pending_distill
from brainnet.dream.incubate import run_incubate


def _seed(cfg, conn, patched, ents, tag, n=16):
    k = len(ents)
    for i in range(n):
        picked = [ents[(i + j) % k] for j in range(min(4, k))]
        content = f"{tag}第{i}件事：{'和'.join(picked)}一起推进{tag}计划"
        ingest(conn, cfg, content, source="test")
        patched.queue_json({
            "memories": [{"raw_no": 1, "type": "event", "confidence": 0.9,
                          "content": content, "entities": picked, "happened_at": None,
                          "importance": 6, "emotion": None, "intent": None}],
            "entities": [{"name": e, "aliases": [], "etype": None} for e in picked],
            "edges": [],
        })
        distill_batch(conn, cfg, pending_distill(conn, cfg, force=True))


def _client(cfg, conn):
    from brainnet.server.map_api import build_map_router
    from fastapi import FastAPI
    app = FastAPI()
    app.include_router(build_map_router(cfg, conn))
    return TestClient(app)


def test_overview_domain_and_sprout(cfg, conn, patched):
    _seed(cfg, conn, patched, [f"甲{i}" for i in range(8)], "编程")
    _seed(cfg, conn, patched, [f"乙{i}" for i in range(8)], "家庭")
    patched.queue_json(
        {"name": "编程", "readme": "# 编程\n\n## 我的认识\n- 测试综述", "open_questions": ""})
    run_incubate(conn, cfg)          # 冷启动：密度够即孵化（家庭未 seed 完不孵化）
    c = _client(cfg, conn)
    r = c.get("/map/overview").json()
    kinds = {x["kind"] for x in r["regions"]}
    assert "domain" in kinds
    dom = next(x for x in r["regions"] if x["kind"] == "domain")
    assert dom["mem_count"] >= 15 and "heat" in dom and dom["pinned"] is False
    assert r["totals"]["memories"] >= 30


def _fill_recall_logs(conn, n=60):
    for i in range(n):
        conn.execute("INSERT INTO recall_log(query, query_norm, hit_mem_uids,"
                     " cited_mem_uids, latency_ms, degraded, created_at)"
                     " VALUES (?,?,?,?,?,?,datetime('now'))",
                     (f"无关{i}", f"无关{i}", "[]", "[]", 5, "none"))
    conn.commit()


def test_overview_sprout_growth_hint(cfg, conn, patched):
    """密度够但使用信号不够（过了冷启动）→ 萌芽区 + 差距提示。

    双主题基线：单主题 8 实体图会被 Louvain 切碎（已知分辨率特性）。
    """
    _seed(cfg, conn, patched, [f"甲{i}" for i in range(8)], "编程")
    _seed(cfg, conn, patched, [f"乙{i}" for i in range(8)], "家庭")
    _fill_recall_logs(conn)
    c = _client(cfg, conn)
    r = c.get("/map/overview").json()
    sprouts = [x for x in r["regions"] if x["kind"] == "sprout"]
    assert sprouts and sprouts[0]["growth_hint"]
    assert sprouts[0]["ent_uids"]        # 催熟端点需要实体集合


def test_incubate_now_and_rename_pin(cfg, conn, patched):
    _seed(cfg, conn, patched, [f"甲{i}" for i in range(8)], "编程")
    _seed(cfg, conn, patched, [f"乙{i}" for i in range(8)], "家庭")
    _fill_recall_logs(conn)
    c = _client(cfg, conn)
    sprout = next(x for x in c.get("/map/overview").json()["regions"]
                  if x["kind"] == "sprout")
    # 催熟：密度够 → 立即建库
    r = c.post("/map/domain/incubate-now", json={"ents": sprout["ent_uids"]}).json()
    assert r["ok"] is True and r["mode"] == "new"
    slug = r["slug"]
    # 改名（含目录迁移）
    r2 = c.post(f"/map/domain/{slug}/rename", json={"name": "我的编程世界"}).json()
    assert r2["ok"] and r2["slug"] != slug
    assert (cfg.domains_path / r2["slug"]).exists()
    detail = c.get(f"/map/domain/{r2['slug']}").json()
    assert detail["files"]["README"] is not None
    # 置顶切换
    assert c.post(f"/map/domain/{r2['slug']}/pin").json()["pinned"] is True
    # 密度不足的催熟请求被拒绝
    r3 = c.post("/map/domain/incubate-now", json={"ents": ["ent_nonexist"]}).json()
    assert r3["ok"] is False


def test_timeline_and_graph_and_stats(cfg, conn, patched):
    from tests.test_incubate import _seed_topic, TOPIC_A_ENTS
    _seed_topic(cfg, conn, patched, TOPIC_A_ENTS, "编程")
    c = _client(cfg, conn)
    tl = c.get("/map/timeline").json()
    assert tl["month"] and tl["days"] and tl["days"][0]["items"][0]["uid"].startswith("mem_")
    g = c.get("/map/graph").json()
    assert len(g["nodes"]) >= 8 and len(g["edges"]) > 0
    s = c.get("/map/stats").json()
    assert s["week_new"] >= 16 and s["self_ratio"] is not None
