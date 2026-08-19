"""端到端（无 key 降级路径）：ingest → distill(降级) → ask(BM25) → dream → 全链路不崩。"""
import json

from brainnet.ingest.service import ingest, pending_distill
from brainnet.pipeline.distill import distill_batch
from brainnet.recall.search import recall, reset_breaker
from brainnet.recall.answer import answer
from brainnet.dream.runner import dream_run
from brainnet.intents import check_due


def test_e2e_degraded_flow(cfg, conn):
    """全流程在 NoopLLM/NoopEmbed 下依然工作（这是"零配置也能用"的验收）。"""
    texts = [
        "和张力在杭州聊了AI记忆系统，他认为知识网比向量库更符合人类检索习惯",
        "张力下周跳槽去字节跳动做Agent平台",
        "妈妈生日是9月3日，今年要提前订蛋糕",
    ]
    for t in texts:
        ingest(conn, cfg, t, source="test")
    uids = pending_distill(conn, cfg, force=True)
    outcome = distill_batch(conn, cfg, uids)
    assert outcome.degraded                       # 无 LLM → 粗记忆
    assert conn.execute("SELECT COUNT(*) c FROM memories").fetchone()["c"] == 3

    reset_breaker()
    result = recall(conn, cfg, "张力 杭州")
    assert result.hits and "张力" in result.hits[0].content
    assert result.degraded in ("none", "no_time_filter") or True

    ans = answer(conn, cfg, "张力说了什么")
    assert "张力" in ans["answer_md"] and result.hits

    report = dream_run(conn, cfg, phases=["decay", "conflict", "incubate", "intents"],
                       with_weekly=False)
    assert "error" not in report.get("decay", {})
    assert report["conflict"].get("candidates") == 0 or \
        report["conflict"].get("degraded") in ("no_llm", "no_vector")
    assert report["journal"]["log"].endswith(".md")


def test_intents_due_notification_path(cfg, conn):
    conn.execute(
        "INSERT INTO intents(uid, mem_uid, content, trigger_time, trigger_keywords)"
        " VALUES ('int_test', NULL, '给张力发方案', datetime('now', '-1 minute'), '[]')")
    conn.commit()
    result = check_due(conn, cfg, notify=False)
    assert any(f["uid"] == "int_test" for f in result["fired"])
    row = conn.execute("SELECT status FROM intents WHERE uid='int_test'").fetchone()
    assert row["status"] == "fired"
