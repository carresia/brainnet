"""文件夹投递监听：轮询 mtime（简单可靠，无额外依赖）。

约定：投递目录（默认 ~/Inbox）内新增/变更的 .md/.txt 自动 ingest；
文件名 fwd_ 前缀 → origin=external；处理完成后移入 processed/。
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

from ..config import Config
from ..ingest.service import ingest

log = logging.getLogger("brainnet.watcher")


def _snapshot(d: Path) -> dict[Path, float]:
    return {p: p.stat().st_mtime for p in d.glob("*")
            if p.is_file() and p.suffix.lower() in (".md", ".txt")}


def watch_loop(cfg: Config, conn, once: bool = False) -> None:
    src = cfg.watch.inbox_dir.expanduser()
    src.mkdir(parents=True, exist_ok=True)
    processed = src / "processed"
    processed.mkdir(exist_ok=True)
    console = logging.getLogger("brainnet")
    console.info("watching %s", src)

    seen: dict[Path, float] = _snapshot(src)
    while True:
        current = _snapshot(src)
        for path, mtime in current.items():
            if path in seen and seen[path] == mtime:
                continue
            # 新文件或被修改：等一个周期再读（写入中防半读）
            if path in seen and current[path] == seen[path]:
                continue
            time.sleep(1.0)
            try:
                text = path.read_text(encoding="utf-8").strip()
            except Exception as exc:
                log.warning("read %s failed: %s", path, exc)
                seen[path] = mtime
                continue
            if text:
                origin = "external" if path.name.startswith("fwd_") else "self"
                uid = ingest(conn, cfg, text, origin=origin,
                             origin_note=f"file:{path.name}", source="watch")
                log.info("ingested %s as %s (%s)", path.name, uid, origin)
            dest = processed / path.name
            path.rename(dest)
            seen.pop(path, None)
        seen.update({p: m for p, m in current.items() if p not in seen or seen[p] != m})
        if once:
            break
        time.sleep(cfg.watch.poll_seconds)
