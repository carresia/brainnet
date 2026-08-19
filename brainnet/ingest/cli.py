"""brain CLI：add / ask / distill / dream / status / serve / watch / export。"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from .. import __version__
from ..config import Config, load_config, ensure_dirs
from ..db import connect, init_db
from ..ingest.service import ingest, pending_distill
from ..intents import check_due
from ..pipeline.distill import distill_batch
from ..recall.answer import answer
from ..dream.runner import dream_run, dream_approve

app = typer.Typer(no_args_is_help=True, help="brainnet：个人第二大脑记忆引擎")
console = Console()


def _setup() -> tuple[Config, object]:
    cfg = load_config()
    ensure_dirs(cfg)
    conn = connect(cfg)
    init_db(conn, cfg)
    return cfg, conn


@app.command()
def add(
    text: str = typer.Argument(..., help="要记录的内容"),
    origin: str = typer.Option("self", "--origin", "-o", help="self|external（转发/引用他人）"),
    note: str = typer.Option(None, "--note", "-n", help="来源说明（external 建议填写）"),
    at: str = typer.Option(None, "--at", help="事件发生时间 ISO（默认=现在）"),
) -> None:
    """随手记一条：即时入 L0，攒批后自动提炼。"""
    cfg, conn = _setup()
    uid = ingest(conn, cfg, text, origin=origin, origin_note=note, occurred_at=at)
    console.print(f"[green]已记住[/green] {uid}")
    pending = pending_distill(conn, cfg)
    if pending:
        console.print(f"[dim]待提炼 {len(pending)} 条（攒批自动/`brain distill --now` 立即）[/dim]")


@app.command()
def ask(
    query: str = typer.Argument(..., help="问题"),
    history: bool = typer.Option(False, "--history", help="包含被取代的旧认知"),
    json_out: bool = typer.Option(False, "--json", help="输出 JSON（含命中明细）"),
) -> None:
    """回忆：结构化回答（时间线/实体卡/来源可溯源）。"""
    cfg, conn = _setup()
    result = answer(conn, cfg, query, include_history=history)
    if json_out:
        console.print_json(json.dumps(result, ensure_ascii=False))
        return
    console.print(result["answer_md"])
    if result["degraded"] not in ("none",):
        console.print(f"[yellow]（检索降级：{result['degraded']}）[/yellow]")
    console.print(f"[dim]{len(result['hits'])} 条命中 · {result['latency_ms']}ms[/dim]")


@app.command()
def distill(
    now: bool = typer.Option(False, "--now", help="忽略攒批条件，立即提炼全部待处理"),
) -> None:
    """触发提炼（LLM 把 L0 原始记录加工为原子记忆+实体+关系）。"""
    cfg, conn = _setup()
    uids = pending_distill(conn, cfg, force=now)
    if not uids:
        console.print("[dim]没有待提炼的记录[/dim]")
        return
    outcome = distill_batch(conn, cfg, uids)
    rep = outcome.report
    if rep:
        console.print(
            f"[green]提炼完成[/green]：{len(rep.mem_uids)} 记忆 · {len(rep.new_entities)} 实体 · "
            f"{rep.edges} 关系 · {rep.intents} 意图"
            + ("[yellow]（LLM 不可用，降级为粗记忆）[/yellow]" if outcome.degraded else ""))
    else:
        console.print("[yellow]提炼失败[/yellow]" + (f": {outcome.error}" if outcome.error else ""))


@app.command()
def dream(
    now: bool = typer.Option(False, "--now", help="立即执行（默认等同 --now）"),
    approve: bool = typer.Option(False, "--approve", help="应用 pending 中的取代操作"),
    phases: str = typer.Option(None, "--phases", help="逗号分隔：decay,conflict,incubate,promote,reflect,intents"),
    with_weekly: bool = typer.Option(None, "--with-weekly/--no-weekly", help="强制启用/禁用周任务"),
) -> None:
    """睡眠巩固：衰减强化 / 矛盾取代 / 领域孵化 / 晋升 CORE / 周反思。"""
    cfg, conn = _setup()
    if approve:
        result = dream_approve(conn, cfg)
        console.print(f"[green]已应用[/green] {result['applied']} 个取代操作（git: {result['git']}）")
        return
    phase_list = phases.split(",") if phases else None
    report = dream_run(conn, cfg, phases=phase_list, with_weekly=with_weekly)
    for name, body in report.items():
        if name == "started_at":
            continue
        console.print(f"[bold]{name}[/bold]: {json.dumps(body, ensure_ascii=False, default=str)}")


@app.command()
def status() -> None:
    """总览统计 + 到期提醒检查。"""
    cfg, conn = _setup()
    due = check_due(conn, cfg, notify=True)
    stats = {
        "原始记录": conn.execute("SELECT COUNT(*) c FROM raw_records").fetchone()["c"],
        "待提炼": conn.execute("SELECT COUNT(*) c FROM raw_records WHERE distilled=0").fetchone()["c"],
        "记忆(active)": conn.execute("SELECT COUNT(*) c FROM memories WHERE status='active'").fetchone()["c"],
        "记忆(archived)": conn.execute("SELECT COUNT(*) c FROM memories WHERE status='archived'").fetchone()["c"],
        "记忆(superseded)": conn.execute("SELECT COUNT(*) c FROM memories WHERE status='superseded'").fetchone()["c"],
        "实体": conn.execute("SELECT COUNT(*) c FROM entities").fetchone()["c"],
        "关系边": conn.execute("SELECT COUNT(*) c FROM edges").fetchone()["c"],
        "领域": conn.execute("SELECT COUNT(*) c FROM domains").fetchone()["c"],
        "活跃意图": conn.execute("SELECT COUNT(*) c FROM intents WHERE status='active'").fetchone()["c"],
        "检索日志": conn.execute("SELECT COUNT(*) c FROM recall_log").fetchone()["c"],
    }
    table = Table(title=f"brainnet v{__version__} · {cfg.data_dir}")
    table.add_column("指标", style="cyan")
    table.add_column("值", justify="right")
    for k, v in stats.items():
        table.add_row(k, str(v))
    console.print(table)
    domains = conn.execute("SELECT slug, status FROM domains ORDER BY last_grown_at DESC").fetchall()
    if domains:
        console.print("领域库: " + ", ".join(f"{d['slug']}({d['status']})" for d in domains))


@app.command()
def serve(
    scheduler: bool = typer.Option(True, "--scheduler/--no-scheduler", help="内置定时任务"),
) -> None:
    """启动本地 HTTP 服务（127.0.0.1）+ 可选定时任务（每日 dream、攒批 distill、意图检查）。"""
    from ..server.http_api import build_app, run_server
    cfg, conn = _setup()
    run_server(cfg, conn, with_scheduler=scheduler)


@app.command()
def watch() -> None:
    """监听投递文件夹（默认 ~/Inbox）：新 .md/.txt 自动 ingest；fwd_ 前缀视为 external。"""
    from ..server.watcher import watch_loop
    cfg, conn = _setup()
    watch_loop(cfg, conn)


@app.command()
def export(
    out: Path = typer.Option(None, "--out", "-o", help="导出目录（默认 ~/.brainnet-export）"),
) -> None:
    """导出 Obsidian 兼容 vault（实体卡 wikilink / 领域库 / 洞察 / 核心层）。"""
    cfg, conn = _setup()
    out = (out or Path.home() / ".brainnet-export").expanduser()
    out.mkdir(parents=True, exist_ok=True)
    copied = 0
    for sub in ("entities", "domains", "insights"):
        src = cfg.data_path / sub
        if src.exists():
            shutil.copytree(src, out / sub, dirs_exist_ok=True)
            copied += 1
    for f in (cfg.core_file, cfg.persona_file):
        if f.exists():
            shutil.copy(f, out / f.name)
            copied += 1
    # MOC 索引
    lines = ["# brainnet", ""]
    for r in conn.execute("SELECT name, card_path FROM entities ORDER BY activation DESC").fetchall():
        if r["card_path"]:
            lines.append(f"- [[{Path(r['card_path']).stem}]]")
    (out / "HOME.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    console.print(f"[green]已导出[/green] {copied} 组内容 → {out}（Obsidian 打开即可见图谱）")


if __name__ == "__main__":
    app()
