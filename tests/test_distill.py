"""distill + weave：LLM 提炼落库全链路、schema 校验失败降级、实体消解三层。"""
import json

from brainnet.pipeline.distill import distill_batch
from brainnet.ingest.service import ingest, pending_distill

P1_OK = {
    "memories": [
        {"raw_no": 1, "type": "event", "confidence": 0.9,
         "content": "和张三在杭州聊了记忆系统设计", "entities": ["张三", "杭州", "记忆系统"],
         "happened_at": "2026-08-12T14:00:00", "importance": 7, "emotion": None,
         "intent": None},
        {"raw_no": 1, "type": "plan", "confidence": 0.9,
         "content": "下周三给张三发设计方案", "entities": ["张三"],
         "happened_at": None, "importance": 8, "emotion": None,
         "intent": {"trigger_time": "2026-08-26T09:00:00", "trigger_keywords": ["张三", "方案"]}},
    ],
    "entities": [
        {"name": "张三", "aliases": ["老张"], "etype": "person"},
        {"name": "杭州", "aliases": [], "etype": "place"},
        {"name": "记忆系统", "aliases": [], "etype": "concept"},
    ],
    "edges": [
        {"src": "张三", "dst": "杭州", "relation": "位于", "t_valid": None},
    ],
}


import itertools

_prep_counter = itertools.count()


def _prep(conn, cfg, n=1):
    """注意：每次调用必须产生不同内容（否则触发 30s 去重导致 pending 为空）。"""
    for _ in range(n):
        ingest(conn, cfg, f"raw content {next(_prep_counter)}", source="test")
    uids = pending_distill(conn, cfg, force=True)
    return uids


def test_distill_full_chain(cfg, conn, patched):
    patched.queue_json(P1_OK)
    uids = _prep(conn, cfg)
    outcome = distill_batch(conn, cfg, uids)
    assert not outcome.degraded
    rep = outcome.report
    assert len(rep.mem_uids) == 2 and len(rep.new_entities) == 3 and rep.edges == 1

    # 记忆字段
    row = conn.execute(
        "SELECT * FROM memories WHERE content LIKE '和张三%'").fetchone()
    assert row["type"] == "event" and row["happened_at"] == "2026-08-12T14:00:00"
    assert row["origin"] == "self"            # 继承 raw origin，LLM 无权改
    assert row["source_ref"] and "inbox/" in row["source_ref"]

    # intent 落库
    it = conn.execute("SELECT * FROM intents").fetchone()
    assert it["trigger_time"] == "2026-08-26T09:00:00"
    assert json.loads(it["trigger_keywords"]) == ["张三", "方案"]

    # FTS 中文命中
    hits = conn.execute(
        "SELECT m.uid FROM memories_fts f JOIN memories m ON m.id=f.rowid"
        " WHERE memories_fts MATCH '\"张三\" OR \"杭州\"'").fetchall()
    assert hits

    # 实体卡片生成 + MEL
    ent = conn.execute("SELECT * FROM entities WHERE name='张三'").fetchone()
    assert ent and json.loads(ent["aliases"]) == ["老张"]
    assert (cfg.entities_path / f"{ent['uid']}.md").exists()
    mel = conn.execute(
        "SELECT COUNT(*) c FROM memory_entity_links WHERE ent_uid=?", (ent["uid"],)).fetchone()
    assert mel["c"] == 2

    # 投影 JSONL
    month = row["created_at"][:7]
    proj = (cfg.memories_path / month / f"{month}.jsonl").read_text(encoding="utf-8")
    assert "张三" in proj

    # raw 标记已提炼
    assert conn.execute(
        "SELECT COUNT(*) c FROM raw_records WHERE distilled=1").fetchone()["c"] == 1


def test_distill_invalid_then_retry_ok(cfg, conn, patched):
    patched.queue_json({"memories": "not a list"}, P1_OK)   # 第一次非法 → 自纠错重试
    uids = _prep(conn, cfg)
    outcome = distill_batch(conn, cfg, uids)
    assert not outcome.degraded
    assert len(patched.json_calls) == 2      # 重试发生


def test_distill_degraded_without_llm(cfg, conn):
    # patched fixture 未注入响应 → chat_json 返回 None → 粗记忆降级
    from brainnet.pipeline.distill import distill_batch as db
    uids = _prep(conn, cfg)
    outcome = db(conn, cfg, uids)
    assert outcome.degraded
    row = conn.execute("SELECT * FROM memories").fetchone()
    assert row["type"] == "reference" and row["origin"] == "self"  # 原文直录，归属仍是用户


def test_weave_alias_exact_merge(cfg, conn, patched):
    """第二次出现"老张"应精确命中别名合并，不新建实体。"""
    patched.queue_json(P1_OK)
    distill_batch(conn, cfg, _prep(conn, cfg))
    second = dict(P1_OK)
    second["memories"] = [dict(P1_OK["memories"][0], content="老张又聊了一次",
                               entities=["老张"])]
    second["entities"] = [{"name": "老张", "aliases": [], "etype": "person"}]
    second["edges"] = []
    patched.queue_json(second)
    distill_batch(conn, cfg, _prep(conn, cfg))
    names = [r["name"] for r in conn.execute("SELECT name FROM entities").fetchall()]
    assert "老张" not in names          # 并入张三
    assert conn.execute(
        "SELECT COUNT(*) c FROM entities WHERE name='张三'").fetchone()["c"] == 1


def test_weave_llm_suspect_merge(cfg, conn, patched, monkeypatch):
    """向量疑难对（0.75~0.85）走 P2 判定（mock 同意合并）。

    MockEmbed 是字符 n-gram 相似度（非语义），"张三"vs"张三丰"共享 2-gram，
    测试中放低 suspect 下限使其进入疑难区间（真实 embedding 下天然落入）。
    """
    import brainnet.pipeline.weave as weave
    monkeypatch.setattr(weave, "MERGE_SUSPECT", 0.05)
    patched.queue_json(P1_OK)
    distill_batch(conn, cfg, _prep(conn, cfg))
    suspect = dict(P1_OK)
    suspect["memories"] = [dict(P1_OK["memories"][0], content="张三丰说了些话",
                                entities=["张三丰"])]
    suspect["entities"] = [{"name": "张三丰", "aliases": [], "etype": "person"}]
    suspect["edges"] = []
    patched.queue_json(suspect)
    # P2 判定：张三丰 == 张三 → merge
    patched.queue_json({"verdicts": [{"new_name": "张三丰", "existing_name": "张三",
                                      "merge": True, "reason": "同一人"}]})
    distill_batch(conn, cfg, _prep(conn, cfg))
    assert conn.execute("SELECT COUNT(*) c FROM entities").fetchone()["c"] == 3
    ent = conn.execute("SELECT * FROM entities WHERE name='张三'").fetchone()
    assert "张三丰" in json.loads(ent["aliases"])
