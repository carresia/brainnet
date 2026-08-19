"""ingest：写入、去重、攒批触发。"""
from brainnet.ingest.service import ingest, pending_distill


def test_ingest_writes_inbox_and_db(cfg, conn):
    uid = ingest(conn, cfg, "今天和张三聊了记忆系统的设计", source="test")
    assert uid.startswith("raw_")
    row = conn.execute("SELECT * FROM raw_records WHERE uid=?", (uid,)).fetchone()
    assert row["origin"] == "self"
    day = row["ingested_at"][:10]
    inbox = (cfg.inbox_path / f"{day}.jsonl").read_text(encoding="utf-8").strip()
    assert uid in inbox and "张三" in inbox
    assert row["source_ref"] == f"inbox/{day}.jsonl#L1"


def test_ingest_dedup_window(cfg, conn):
    a = ingest(conn, cfg, "重复内容测试", source="test")
    b = ingest(conn, cfg, "重复内容测试", source="test")
    assert a == b
    assert conn.execute("SELECT COUNT(*) c FROM raw_records").fetchone()["c"] == 1


def test_ingest_distinct_content_not_deduped(cfg, conn):
    ingest(conn, cfg, "内容A", source="test")
    ingest(conn, cfg, "内容B", source="test")
    assert conn.execute("SELECT COUNT(*) c FROM raw_records").fetchone()["c"] == 2


def test_pending_distill_batch_rules(cfg, conn):
    for i in range(2):
        ingest(conn, cfg, f"记录{i}", source="test")
    assert pending_distill(conn, cfg) == []          # 2 < batch_min(3)
    ingest(conn, cfg, "记录3", source="test")
    assert len(pending_distill(conn, cfg)) == 3      # 达到 batch_min
    assert len(pending_distill(conn, cfg, force=True)) == 3


def test_origin_external_flag(cfg, conn):
    uid = ingest(conn, cfg, "转发的文章观点", origin="external",
                 origin_note="转自微信", source="test")
    row = conn.execute("SELECT origin, origin_note FROM raw_records WHERE uid=?",
                       (uid,)).fetchone()
    assert row["origin"] == "external" and row["origin_note"] == "转自微信"
