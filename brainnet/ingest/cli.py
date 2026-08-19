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


config_app = typer.Typer(help="模型档位与系统配置管理")
app.add_typer(config_app, name="config")

_ALLOWED_SECTIONS = {
    "llm": {"base_url", "api_key", "model_distill", "model_main", "model_strong", "timeout_seconds"},
    "embedding": {"provider", "base_url", "api_key", "model", "dim", "timeout_seconds"},
    "ingest": {"batch_min", "idle_seconds", "dedup_window_seconds"},
    "recall": {"budget_ms", "w_retrieval", "w_activation", "w_importance", "rrf_k",
               "graph_hop", "max_hits", "breaker_fails", "breaker_cooldown_seconds"},
    "dream": {"cron_hour", "confirm_mode", "archive_threshold", "promote_min_recalls",
              "promote_min_queries", "promote_min_activation", "core_budget_chars",
              "persona_budget_chars", "max_entry_loss_fraction"},
    "server": {"host", "port"},
    "watch": {"inbox_dir", "poll_seconds"},
    "dream.incubate": {"min_mem", "min_ent", "min_cohesion", "warmup_recall_logs",
                       "min_queries_30d", "overlap_skip"},
}


def _config_yaml_path() -> Path:
    cfg = load_config()
    path = cfg.data_dir / "config.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        example = Path(__file__).parent.parent.parent / "config.example.yaml"
        if example.exists():
            path.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
        else:
            path.write_text("# brainnet config\n", encoding="utf-8")
    return path


def _coerce(value: str, section: str, key: str) -> object:
    if key in ("batch_min", "idle_seconds", "dedup_window_seconds", "budget_ms", "rrf_k",
               "graph_hop", "max_hits", "breaker_fails", "breaker_cooldown_seconds",
               "cron_hour", "promote_min_recalls", "promote_min_queries",
               "core_budget_chars", "persona_budget_chars", "port", "poll_seconds",
               "dim", "min_mem", "min_ent", "warmup_recall_logs", "min_queries_30d"):
        return int(value)
    if key in ("w_retrieval", "w_activation", "w_importance", "promote_min_activation",
               "min_cohesion", "max_entry_loss_fraction", "overlap_skip"):
        return float(value)
    if key in ("confirm_mode",):
        return value.lower() in ("1", "true", "yes", "on")
    return value


@config_app.command("show")
def config_show() -> None:
    """显示三档模型、embedding、key 状态与当前是否降级。"""
    cfg = load_config()

    def mask(k: str | None) -> str:
        if not k:
            return "[yellow]未配置（降级模式）[/yellow]"
        return f"{k[:6]}…{k[-4:]}" if len(k) > 12 else "****"

    table = Table(title="brainnet 配置")
    table.add_column("项", style="cyan")
    table.add_column("值")
    table.add_row("llm.base_url", cfg.llm.base_url)
    table.add_row("llm.api_key", mask(cfg.llm.api_key))
    table.add_row("mini 档 model_distill", cfg.llm.model_distill)
    table.add_row("中档 model_main", cfg.llm.model_main)
    table.add_row("强档 model_strong", cfg.llm.model_strong)
    table.add_row("embedding.provider", cfg.embedding.provider)
    table.add_row("embedding.model", cfg.embedding.model)
    table.add_row("embedding.dim", str(cfg.embedding.dim))
    table.add_row("数据目录", str(cfg.data_dir))
    console.print(table)


@config_app.command("set")
def config_set(key: str = typer.Argument(..., help="如 llm.model_main"),
               value: str = typer.Argument(..., help="如 glm-4-plus")) -> None:
    """修改配置项（写回 config.yaml，保留注释，立即生效）。"""
    path = str(_config_yaml_path())
    parts = key.split(".")
    if len(parts) == 2:
        section, leaf = parts
    elif len(parts) == 3 and parts[:2] == ["dream", "incubate"]:
        section, leaf = "dream.incubate", parts[2]
    elif len(parts) == 1 and parts[0] == "data_dir":
        section, leaf = None, "data_dir"
    else:
        console.print(f"[red]不支持的键路径：{key}[/red]")
        raise typer.Exit(1)
    if section is not None and leaf not in _ALLOWED_SECTIONS[section]:
        console.print(f"[red]未知配置项：{key}（允许：{','.join(sorted(_ALLOWED_SECTIONS[section]))}）[/red]")
        raise typer.Exit(1)

    from ruamel.yaml import YAML
    yaml = YAML()
    data = yaml.load(Path(path).read_text(encoding="utf-8")) or {}
    if section is None:
        data[leaf] = value
    else:
        if len(parts) == 3:
            data.setdefault("dream", {}).setdefault("incubate", {})[leaf] = _coerce(value, section, leaf)
        else:
            data.setdefault(section, {})[leaf] = _coerce(value, section, leaf)
    yaml.dump(data, Path(path))
    console.print(f"[green]已设置[/green] {key} = {value}\n[dim]{path}[/dim]")


@config_app.command("test")
def config_test() -> None:
    """逐档真实调用验证连通性/延迟（无 key 的档显示降级）。"""
    import time as _t
    from ..llm import make_llm
    from ..embed import make_embedder
    cfg = load_config()
    llm = make_llm(cfg.llm)
    embedder = make_embedder(cfg.embedding)

    for tier in ("distill", "main", "strong"):
        model = {"distill": cfg.llm.model_distill, "main": cfg.llm.model_main,
                 "strong": cfg.llm.model_strong}[tier]
        if llm.name == "noop":
            console.print(f"[yellow]{tier:8} {model:16} 跳过：无 API key（降级模式）[/yellow]")
            continue
        t0 = _t.monotonic()
        ok = llm.chat_text("只回复一个字：好", "ping", tier=tier)
        ms = int((_t.monotonic() - t0) * 1000)
        if ok:
            console.print(f"[green]{tier:8} {model:16} OK {ms}ms[/green]")
        else:
            console.print(f"[red]{tier:8} {model:16} 失败（检查模型名/base_url/key）[/red]")
    if embedder.name == "noop":
        console.print("[yellow]embed    跳过：未启用 embedding（BM25-only）[/yellow]")
    else:
        t0 = _t.monotonic()
        vecs = embedder.embed_texts(["维度测试"])
        ms = int((_t.monotonic() - t0) * 1000)
        if vecs:
            dim_ok = len(vecs[0]) == cfg.embedding.dim
            console.print(f"[{'green' if dim_ok else 'red'}]embed    {cfg.embedding.model:16} "
                          f"OK {ms}ms 实际维度 {len(vecs[0])}（配置 {cfg.embedding.dim}"
                          f"{'匹配' if dim_ok else ' 不匹配！请 brain config set embedding.dim'}）[/{'green' if dim_ok else 'red'}]")
        else:
            console.print(f"[red]embed    {cfg.embedding.model:16} 失败[/red]")


if __name__ == "__main__":
    app()
