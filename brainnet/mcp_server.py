"""MCP server：把 brainnet 接入 zcode / Claude Code 等 agent 宿主。

工具（渐进披露：search 先返回紧凑索引 ~80 token/条，agent 按需 brain_get 取全量）：
- brain_remember(text, origin?)            随手记
- brain_search(query, include_history?)    紧凑索引检索
- brain_get(uids)                          按 uid 取全量记忆
- brain_ask(question)                      结构化问答（含 LLM 叙述，可用时）

运行：fastmcp run brainnet/mcp_server.py 或配置到宿主 MCP。
"""
from __future__ import annotations

import json

from .config import load_config, ensure_dirs
from .db import connect, init_db
from .ingest.service import ingest, pending_distill
from .pipeline.distill import distill_batch
from .recall.search import recall
from .recall.answer import answer

_cfg = load_config()
ensure_dirs(_cfg)
_conn = connect(_cfg)
init_db(_conn, _cfg)

from fastmcp import FastMCP

mcp = FastMCP("brainnet")


@mcp.tool()
def brain_remember(text: str, origin: str = "self", origin_note: str = "") -> str:
    """记录一条信息到长期记忆（origin=external 表示转发/引用他人观点）。"""
    uid = ingest(_conn, _cfg, text, origin=origin, origin_note=origin_note or None,
                 source="mcp")
    pending = pending_distill(_conn, _cfg)
    return json.dumps({"ok": True, "uid": uid, "pending_distill": len(pending)},
                      ensure_ascii=False)


@mcp.tool()
def brain_search(query: str, include_history: bool = False) -> str:
    """检索记忆：返回紧凑索引列表（uid/一句话/时间/分数），需要全文再 brain_get。"""
    result = recall(_conn, _cfg, query, include_history=include_history)
    return json.dumps({
        "hits": [{"uid": h.uid, "content": h.content[:60], "type": h.type,
                  "when": h.happened_at or h.created_at, "score": h.score}
                 for h in result.hits],
        "degraded": result.degraded,
        "entities": result.linked_entities,
    }, ensure_ascii=False)


@mcp.tool()
def brain_get(uids: str) -> str:
    """按 uid（逗号分隔）取记忆全量。"""
    ids = [u.strip() for u in uids.split(",") if u.strip()]
    if not ids:
        return "[]"
    ph = ",".join("?" for _ in ids)
    rows = _conn.execute(
        f"SELECT * FROM memories WHERE uid IN ({ph})", tuple(ids)).fetchall()
    return json.dumps([dict(r) for r in rows], ensure_ascii=False, default=str)


@mcp.tool()
def brain_ask(question: str) -> str:
    """结构化问答：时间线/实体卡/来源引用，可溯源到原始记录。"""
    result = answer(_conn, _cfg, question)
    return result["answer_md"]


@mcp.tool()
def brain_distill_now() -> str:
    """立即提炼全部待处理原始记录（默认攒批自动）。"""
    uids = pending_distill(_conn, _cfg, force=True)
    if not uids:
        return json.dumps({"distilled": 0}, ensure_ascii=False)
    outcome = distill_batch(_conn, _cfg, uids)
    return json.dumps({
        "distilled": len(uids),
        "memories": len(outcome.report.mem_uids) if outcome.report else 0,
        "degraded": outcome.degraded,
    }, ensure_ascii=False)


if __name__ == "__main__":
    mcp.run()
