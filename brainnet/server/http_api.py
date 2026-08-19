"""本地 HTTP 服务：/ingest /ask /status /dream/now + APScheduler（每日 dream、
每分钟攒批 distill 与意图到期检查）。仅绑定 127.0.0.1，个人本机使用。"""
from __future__ import annotations

import logging

from ..config import Config, ensure_dirs
from ..db import connect, init_db
from ..ingest.service import ingest, pending_distill
from ..intents import check_due, match_keywords
from ..pipeline.distill import distill_batch
from ..recall.answer import answer
from ..dream.runner import dream_run

log = logging.getLogger("brainnet.server")

# 请求模型必须在模块级定义：本文件启用了 from __future__ import annotations，
# FastAPI 的类型解析拿不到函数内的局部类（会误判为 query 参数）。
from pydantic import BaseModel


class IngestReq(BaseModel):
    content: str
    origin: str = "self"
    origin_note: str | None = None
    occurred_at: str | None = None


class AskReq(BaseModel):
    query: str
    include_history: bool = False


def build_app(cfg: Config, with_scheduler: bool = True):
    from fastapi import FastAPI

    app = FastAPI(title="brainnet", version="0.1.0")
    ensure_dirs(cfg)
    conn = connect(cfg)
    init_db(conn, cfg)

    @app.post("/ingest")
    def do_ingest(req: IngestReq):
        uid = ingest(conn, cfg, req.content, origin=req.origin,
                     origin_note=req.origin_note, occurred_at=req.occurred_at,
                     source="http")
        kw = match_keywords(conn, cfg, req.content)      # 关键词型意图即时触发
        return {"ok": True, "uid": uid, "keyword_intents_fired": kw}

    @app.post("/ask")
    def do_ask(req: AskReq):
        return answer(conn, cfg, req.query, include_history=req.include_history)

    @app.get("/status")
    def do_status():
        counts = {}
        for table in ("raw_records", "memories", "entities", "edges", "domains",
                      "intents", "recall_log"):
            counts[table] = conn.execute(f"SELECT COUNT(*) c FROM {table}").fetchone()["c"]
        return {"ok": True, "counts": counts}

    @app.post("/dream/now")
    def do_dream():
        return dream_run(conn, cfg)

    # Brain Map API + 前端静态托管（web/dist 存在时）
    from ..server.map_api import build_map_router
    app.include_router(build_map_router(cfg, conn))
    from pathlib import Path as _P
    dist = _P(__file__).resolve().parent.parent.parent / "web" / "dist"
    if dist.exists():
        from fastapi.staticfiles import StaticFiles
        app.mount("/", StaticFiles(directory=dist, html=True), name="web")

    if with_scheduler:
        from apscheduler.schedulers.asyncio import AsyncIOScheduler
        scheduler = AsyncIOScheduler()

        async def _distill_tick():
            try:
                uids = pending_distill(conn, cfg)
                if uids:
                    out = distill_batch(conn, cfg, uids)
                    log.info("auto distill %s → %s memories%s", len(uids),
                             len(out.report.mem_uids) if out.report else 0,
                             " (degraded)" if out.degraded else "")
            except Exception:
                log.exception("auto distill failed")

        async def _intents_tick():
            try:
                check_due(conn, cfg, notify=True)
            except Exception:
                log.exception("intents tick failed")

        async def _dream_job():
            try:
                report = dream_run(conn, cfg)
                log.info("nightly dream: %s",
                         {k: v for k, v in report.items() if k != "started_at"})
            except Exception:
                log.exception("nightly dream failed")

        # 攒批提炼 + 意图：每 60s；夜间 dream：每日 cfg.dream.cron_hour 点
        scheduler.add_job(_distill_tick, "interval", seconds=60, id="distill")
        scheduler.add_job(_intents_tick, "interval", seconds=60, id="intents")
        scheduler.add_job(_dream_job, "cron", hour=cfg.dream.cron_hour, minute=0,
                          id="dream")

        @app.on_event("startup")
        async def _start():
            scheduler.start()

        @app.on_event("shutdown")
        async def _stop():
            scheduler.shutdown(wait=False)

    return app


def run_server(cfg: Config, conn, with_scheduler: bool = True) -> None:
    import uvicorn
    app = build_app(cfg, with_scheduler=with_scheduler)
    uvicorn.run(app, host=cfg.server.host, port=cfg.server.port, log_level="info")
