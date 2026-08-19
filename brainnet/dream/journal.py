"""dream/journal：梦境日志（人类审查面，永不注入）+ git 快照（可回滚）。"""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from ..config import Config
from ..db import now_iso

log = logging.getLogger("brainnet.dream.journal")


def write_journal(cfg: Config, sections: dict[str, str]) -> Path:
    cfg.dreams_log_path.mkdir(parents=True, exist_ok=True)
    path = cfg.dreams_log_path / f"{now_iso()[:10]}.md"
    lines = [f"# Dream Report {now_iso()}", ""]
    for name, body in sections.items():
        lines.append(f"## {name}")
        lines.append("")
        lines.append(body if body else "（无操作）")
        lines.append("")
    with path.open("a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path


def git_snapshot(cfg: Config, message: str) -> str:
    """对 data_dir 做一次 git commit；失败不阻塞（返回状态说明）。"""
    root = cfg.data_dir
    try:
        def git(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run(["git", "-C", str(root), *args],
                                  capture_output=True, text=True, timeout=30)

        if not (root / ".git").exists():
            r = git("init", "-q")
            if r.returncode != 0:
                return f"git init failed: {r.stderr.strip()}"
        git("add", "-A")
        r = git("commit", "-q", "-m", message)
        if r.returncode != 0 and "nothing to commit" not in r.stdout + r.stderr:
            return f"git commit failed: {(r.stderr or r.stdout).strip()}"
        return "ok"
    except Exception as exc:
        return f"git unavailable: {exc}"
