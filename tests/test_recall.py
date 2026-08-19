"""recall：中文 BM25、RRF 融合、时间过滤、superseded 排除、recall_log、图 2 跳。"""
import json

from brainnet.pipeline.distill import distill_batch
from brainnet.ingest.service import ingest, pending_distill
from brainnet.recall.search import recall, reset_breaker


def _seed(cfg, conn, patched, contents, entities_per=None):
    """逐条 ingest+distill，构造带实体的记忆库。"""
    for i, c in enumerate(contents):
        ingest(conn, cfg, c, source="test")
        patched.queue_json({
            "memories": [{"raw_no": 1, "type": "event", "confidence": 0.9,
                          "content": c, "entities": (entities_per or {}).get(i, []),
                          "happened_at": None, "importance": 5, "emotion": None,
                          "intent": None}],
            "entities": [{"name": e, "aliases": [], "etype": None}
                         for e in (entities_per or {}).get(i, [])],
            "edges": [],
        })
        uids = pending_distill(conn, cfg, force=True)
        distill_batch(conn, cfg, uids)


CONTENTS = [
    "和张三在杭州聊了记忆系统的设计",
    "张三说他下周去字节跳动入职",
    "妈妈生日买了礼物她很开心",
    "杭州出差顺便看了梦想小镇",
]


def test_bm25_chinese_hit(cfg, conn, patched):
    reset_breaker()
    _seed(cfg, conn, patched, CONTENTS,
          {0: ["张三", "杭州"], 1: ["张三"], 2: ["妈妈"], 3: ["杭州"]})
    result = recall(conn, cfg, "张三 杭州")
    assert result.hits
    top = result.hits[0].content
    assert "张三" in top and "杭州" in top


def test_recall_log_written(cfg, conn, patched):
    reset_breaker()
    _seed(cfg, conn, patched, ["唯一一条记忆内容"], {0: []})
    recall(conn, cfg, "记忆内容")
    row = conn.execute("SELECT * FROM recall_log ORDER BY id DESC").fetchone()
    assert row and json.loads(row["hit_mem_uids"])
    mem = conn.execute("SELECT access_count FROM memories").fetchone()
    assert mem["access_count"] == 1


def test_superseded_excluded_and_history_included(cfg, conn, patched):
    reset_breaker()
    _seed(cfg, conn, patched, ["旧事实：张三在腾讯工作", "新事实：张三离职了"],
          {0: ["张三"], 1: ["张三"]})
    old = conn.execute("SELECT uid FROM memories WHERE content LIKE '旧事实%'").fetchone()["uid"]
    conn.execute("UPDATE memories SET status='superseded' WHERE uid=?", (old,))
    conn.commit()
    r1 = recall(conn, cfg, "张三工作")
    assert old not in [h.uid for h in r1.hits]
    r2 = recall(conn, cfg, "张三工作", include_history=True)
    assert old in [h.uid for h in r2.hits]


def test_time_filter(cfg, conn, patched):
    """时间窗内命中 → 窗外被过滤；窗内全空 → 放宽并标记 degraded（鲁棒性设计）。"""
    reset_breaker()
    from datetime import datetime, timedelta
    _seed(cfg, conn, patched, ["旧记录内容", "新记录内容"], {0: [], 1: []})
    old_uid = conn.execute("SELECT uid FROM memories WHERE content LIKE '旧%'").fetchone()["uid"]
    new_uid = conn.execute("SELECT uid FROM memories WHERE content LIKE '新%'").fetchone()["uid"]
    two_days_ago = (datetime.now().astimezone() - timedelta(days=2)).isoformat(timespec="seconds")
    conn.execute("UPDATE memories SET happened_at=? WHERE uid=?", (two_days_ago, old_uid))
    conn.commit()
    # "前天"窗口 = [前天00:00, 昨天00:00)：旧记录 happened_at 在窗内、新记录（今天）不在
    result = recall(conn, cfg, "前天记录内容")
    uids = [h.uid for h in result.hits]
    assert old_uid in uids and new_uid not in uids
    # 查询"昨天"：窗内无命中 → 放宽（degraded 标记），结果不空
    result2 = recall(conn, cfg, "昨天记录内容")
    assert result2.degraded == "no_time_filter" and result2.hits


def test_graph_two_hop(cfg, conn, patched):
    """图扩展：查询命中实体 A → 2 跳邻域实体关联的记忆被召回。"""
    reset_breaker()
    _seed(cfg, conn, patched,
          ["张力认识李四", "李四参与项目X", "项目X交付了"],
          {0: ["张力", "李四"], 1: ["李四", "项目X"], 2: ["项目X"]})
    conn.execute("INSERT INTO edges(uid, src, dst, relation, created_at)"
                 " SELECT 'edg_t1', e1.uid, e2.uid, '认识', datetime('now')"
                 " FROM entities e1, entities e2 WHERE e1.name='张力' AND e2.name='李四'")
    conn.execute("INSERT INTO edges(uid, src, dst, relation, created_at)"
                 " SELECT 'edg_t2', e1.uid, e2.uid, '参与', datetime('now')"
                 " FROM entities e1, entities e2 WHERE e1.name='李四' AND e2.name='项目X'")
    conn.commit()
    result = recall(conn, cfg, "张力")
    uids = [h.uid for h in result.hits]
    assert uids
    graph_hits = [h for h in result.hits if "graph" in h.sources]
    assert graph_hits            # 项目X 交付（2跳）经图路被召回
