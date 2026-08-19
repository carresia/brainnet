"""incubate：领域孵化（自动建库）——密度门槛、冷启动豁免、domain_uid 回填、重叠增量更新。"""
import json

from brainnet.pipeline.distill import distill_batch
from brainnet.ingest.service import ingest, pending_distill
from brainnet.dream.incubate import run_incubate

TOPIC_A_ENTS = ["张力", "李四", "王五", "赵六", "钱七", "孙八", "周九", "吴十"]
TOPIC_B_ENTS = ["健身房", "跑步", "马拉松", "游泳", "瑜伽", "单车", "拉伸", "饮食"]


def _seed_topic(cfg, conn, patched, ents, tag, n=16):
    """每条记忆挂滑动窗口的 4 个连续实体（高连通链式结构）——
    规则 step 模式会生成可分裂的团，真实共现数据不会。"""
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


def test_incubate_cold_start(cfg, conn, patched):
    """无任何检索日志（冷启动）→ 密度条件即可孵化；确定性文件总是生成。"""
    _seed_topic(cfg, conn, patched, TOPIC_A_ENTS, "AI创业")
    _seed_topic(cfg, conn, patched, TOPIC_B_ENTS, "健身")
    # P5 只对第一个孵化域被调用；第二个域也调用——按 mock 队列顺序给两个响应
    patched.queue_json(
        {"name": "AI创业", "readme": "# AI创业\n\n## 我的认识\n- 张力的核心项目",
         "open_questions": "- 融资进展如何？"},
        {"name": "健身", "readme": "# 健身\n\n## 我的认识\n- 马拉松训练中",
         "open_questions": ""})
    report = run_incubate(conn, cfg)
    assert report["warmup"] is True
    slugs = [r["slug"] for r in report["incubated"]]
    assert len(report["incubated"]) == 2 and len(slugs) == len(set(slugs))
    # 域目录确定性文件 + LLM 文件
    dom_dirs = list(cfg.domains_path.iterdir())
    assert len(dom_dirs) == 2
    for d in dom_dirs:
        assert (d / "timeline.md").exists()
        assert (d / "entities.md").exists()
        assert (d / "map.md").exists()
        assert (d / "README.md").exists()
    # domain_uid 回填
    n = conn.execute(
        "SELECT COUNT(*) c FROM memories WHERE domain_uid IS NOT NULL").fetchone()["c"]
    assert n == 32


def test_incubate_requires_usage_after_warmup(cfg, conn, patched):
    """过了冷启动（recall_log ≥50 条）且无查询 → 不孵化。"""
    _seed_topic(cfg, conn, patched, TOPIC_A_ENTS, "AI创业")
    for i in range(50):        # 灌 50 条无关检索日志
        conn.execute("INSERT INTO recall_log(query, query_norm, hit_mem_uids,"
                     " cited_mem_uids, latency_ms, degraded, created_at)"
                     " VALUES (?,?,?,?,?,?,datetime('now'))",
                     (f"无关问题{i}", f"无关问题{i}", "[]", "[]", 10, "none", ))
    conn.commit()
    report = run_incubate(conn, cfg)
    assert report["incubated"] == []      # 密度够但无使用信号 → 不建库


def test_incubate_overlap_grows_existing(cfg, conn, patched):
    """同一社区再次 dream → 与已有域高重叠 → 增量更新而非新建。

    基线用双主题（16 实体图下单主题才能整体保社区——Louvain 分辨率特性），
    之后仅给 A 主题追加记忆，验证 A 域增量更新、域总数不增。
    """
    _seed_topic(cfg, conn, patched, TOPIC_A_ENTS, "AI创业")
    _seed_topic(cfg, conn, patched, TOPIC_B_ENTS, "健身")
    patched.queue_json(
        {"name": "AI创业", "readme": "# AI创业\n\n初始综述", "open_questions": ""},
        {"name": "健身", "readme": "# 健身\n\n初始综述", "open_questions": ""})
    r1 = run_incubate(conn, cfg)
    assert len(r1["incubated"]) == 2 and all(x["mode"] == "new" for x in r1["incubated"])
    # A 主题追加记忆后再孵化
    _seed_topic(cfg, conn, patched, TOPIC_A_ENTS[:4], "AI创业", n=4)
    patched.queue_json(
        {"name": "AI创业", "readme": "# AI创业\n\n初始综述\n\n## 我的认识\n- 更新后的综述内容更长一些以通过损失检查",
         "open_questions": ""})
    r2 = run_incubate(conn, cfg)
    grows = {x["slug"]: x["mode"] for x in r2["incubated"]}
    assert grows.get("AI创业") == "grow"
    assert conn.execute("SELECT COUNT(*) c FROM domains").fetchone()["c"] == 2
