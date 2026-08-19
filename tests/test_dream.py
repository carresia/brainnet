"""dream：decay 公式与归档、conflict 取代链、promote 阈值与损失率回退。"""
import json
from datetime import datetime, timedelta

from brainnet.pipeline.distill import distill_batch
from brainnet.ingest.service import ingest, pending_distill
from brainnet.dream.decay import compute_activation, decay_and_reinforce
from brainnet.dream.conflict import run_conflict
from brainnet.dream.promote import run_promote
from brainnet.recall.search import recall, reset_breaker


def test_activation_formula():
    # 高频访问 + 高重要 + 最近访问 → 高激活
    hot = compute_activation(access_count=10, importance=9, days_since_access=1)
    # 从未访问 + 低重要 + 30 天前 → 低激活
    cold = compute_activation(access_count=0, importance=3, days_since_access=30)
    assert hot > 0.6 and cold < 0.35
    # 越久越低（单调）
    assert compute_activation(2, 5, 3) > compute_activation(2, 5, 40)
    # clamp 生效
    assert compute_activation(999, 10, 0) <= 1.5
    assert compute_activation(0, 1, 365) >= 0.05


def test_decay_archives_low_activation(cfg, conn):
    old = (datetime.now().astimezone() - timedelta(days=400)).isoformat(timespec="seconds")
    conn.execute(
        "INSERT INTO memories(uid, type, origin, origin_note, confidence, content, entities,"
        " importance, status, activation, created_at, updated_at, last_accessed_at)"
        " VALUES ('mem_old1','fact','self',NULL,0.9,'陈年旧事','[]',2,'active',1.0,?,?,?)",
        (old, old, old))
    report = decay_and_reinforce(conn, cfg)
    assert report["archived"] == 1
    assert conn.execute(
        "SELECT status FROM memories WHERE uid='mem_old1'").fetchone()["status"] == "archived"


def test_conflict_supersede_chain(cfg, conn, patched):
    """近同句（高 3-gram 重叠 → 余弦 >0.55）+ 同实体 → LLM 判冲突 → 取代链。"""
    reset_breaker()
    old_at = (datetime.now().astimezone() - timedelta(days=10)).isoformat(timespec="seconds")
    for content, at in [("张三目前在腾讯公司工作", old_at),
                        ("张三目前在字节跳动公司工作",
                         datetime.now().astimezone().isoformat(timespec="seconds"))]:
        ingest(conn, cfg, content, source="test")
        patched.queue_json({
            "memories": [{"raw_no": 1, "type": "fact", "confidence": 0.95, "content": content,
                          "entities": ["张三"], "happened_at": at, "importance": 6,
                          "emotion": None, "intent": None}],
            "entities": [{"name": "张三", "aliases": [], "etype": "person"}],
            "edges": [],
        })
        distill_batch(conn, cfg, pending_distill(conn, cfg, force=True))
    old_uid = conn.execute("SELECT uid FROM memories WHERE content LIKE '%腾讯%'").fetchone()["uid"]
    new_uid = conn.execute("SELECT uid FROM memories WHERE content LIKE '%字节%'").fetchone()["uid"]
    patched.queue_json({"verdicts": [
        {"a_uid": old_uid, "b_uid": new_uid, "conflict": True,
         "temporal": False, "reason": "雇主事实矛盾"}]})
    report = run_conflict(conn, cfg)
    assert report["candidates"] >= 1 and report["superseded"] == 1
    assert conn.execute("SELECT status FROM memories WHERE uid=?",
                        (old_uid,)).fetchone()["status"] == "superseded"
    assert conn.execute("SELECT supersedes FROM memories WHERE uid=?",
                        (new_uid,)).fetchone()["supersedes"] == old_uid


def test_promote_requires_usage_threshold(cfg, conn, patched):
    """记忆没被检索过 → 不晋升；被 3 次 3 种问法检索且高激活 → 晋升写入 CORE.md。"""
    reset_breaker()
    ingest(conn, cfg, "我的长期目标是做出个人知识系统", source="test")
    patched.queue_json({
        "memories": [{"raw_no": 1, "type": "decision", "confidence": 0.95,
                      "content": "我的长期目标是做出个人知识系统", "entities": [],
                      "happened_at": None, "importance": 9, "emotion": None, "intent": None}],
        "entities": [], "edges": [],
    })
    distill_batch(conn, cfg, pending_distill(conn, cfg, force=True))

    r0 = run_promote(conn, cfg)
    assert r0["candidates"] == 0                      # 无使用信号

    for q in ("我的目标是什么", "长期目标", "知识系统的事业"):
        recall(conn, cfg, q)
    conn.execute("UPDATE memories SET activation=1.0")   # 达到激活阈值
    conn.commit()
    patched.queue_json({"core": "- 我的长期目标是做出个人知识系统",
                        "persona": "- 专注个人知识管理"})
    r1 = run_promote(conn, cfg)
    assert r1["candidates"] >= 1
    assert cfg.core_file.exists() and "长期目标" in cfg.core_file.read_text(encoding="utf-8")


def test_promote_loss_check_fallback(cfg, conn, patched):
    """LLM 重写丢了旧条目（>25%）→ 回退追加而非覆写。"""
    cfg.core_file.parent.mkdir(parents=True, exist_ok=True)
    cfg.core_file.write_text("- 旧核心条目一\n- 旧核心条目二\n- 旧核心条目三\n"
                             "- 旧核心条目四\n", encoding="utf-8")
    reset_breaker()
    ingest(conn, cfg, "新候选记忆关于健康", source="test")
    patched.queue_json({
        "memories": [{"raw_no": 1, "type": "fact", "confidence": 0.9,
                      "content": "新候选记忆关于健康", "entities": [], "happened_at": None,
                      "importance": 8, "emotion": None, "intent": None}],
        "entities": [], "edges": [],
    })
    distill_batch(conn, cfg, pending_distill(conn, cfg, force=True))
    for q in ("健康", "身体", "锻炼"):
        recall(conn, cfg, q)
    conn.execute("UPDATE memories SET activation=1.0")
    conn.commit()
    # LLM 输出完全丢掉旧条目 → 损失率检查拒绝 → fallback 追加
    patched.queue_json({"core": "- 只有新条目，旧的全丢了", "persona": "- x"})
    run_promote(conn, cfg)
    text = cfg.core_file.read_text(encoding="utf-8")
    assert "旧核心条目一" in text          # 旧内容保留
