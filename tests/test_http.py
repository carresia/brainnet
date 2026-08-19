"""HTTP API 冒烟：真实 POST 端点（/ingest /ask）——曾因局部请求模型定义漏测过一次。"""
import pytest
from fastapi.testclient import TestClient

from brainnet.ingest.service import ingest
from brainnet.recall.search import reset_breaker


@pytest.fixture()
def client(cfg, conn):
    from brainnet.server.http_api import build_app
    return TestClient(build_app(cfg, with_scheduler=False))


def test_ingest_post(cfg, conn, client):
    r = client.post("/ingest", json={"content": "HTTP 记录的一条测试", "origin": "self"})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert conn.execute("SELECT COUNT(*) c FROM raw_records").fetchone()["c"] == 1


def test_ask_post_degraded(cfg, conn, client):
    ingest(conn, cfg, "给张三的 HTTP 冒烟记忆", source="test")
    conn.execute(
        "INSERT INTO memories(uid, type, origin, confidence, content, entities,"
        " importance, status, activation, created_at, updated_at)"
        " VALUES ('mem_http01','event','self',0.9,'给张三的 HTTP 冒烟记忆','[]',5,"
        " 'active',1.0, datetime('now'), datetime('now'))")
    conn.execute("INSERT INTO memories_fts(rowid, content_seg, content_unseg)"
                 " SELECT id, '张三 HTTP 冒烟 记忆', '给张三的 HTTP 冒烟记忆'"
                 " FROM memories WHERE uid='mem_http01'")
    conn.commit()
    reset_breaker()
    r = client.post("/ask", json={"query": "张三 冒烟"})
    assert r.status_code == 200
    body = r.json()
    assert len(body["hits"]) >= 1 and "answer_md" in body


def test_status_and_dream_now(cfg, conn, client):
    assert client.get("/status").json()["ok"] is True
    r = client.post("/dream/now")
    assert r.status_code == 200 and "decay" in r.json()
