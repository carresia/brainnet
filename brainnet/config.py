"""配置加载：config.yaml + 环境变量覆盖。

约定：
- api_key 值形如 ``env:VAR_NAME`` 时从环境变量解析；
- 所有顶层键可用环境变量 BRAINNET_<KEY>__<NESTED> 覆盖（双下划线分层）。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

DEFAULT_DATA_DIR = Path.home() / ".brainnet"


@dataclass
class LLMConfig:
    base_url: str = "https://open.bigmodel.cn/api/paas/v4"
    api_key: str | None = None          # None / 明文 / env:VAR
    model_distill: str = "glm-4-flash"  # mini 档：P1/P2
    model_main: str = "glm-4-air"       # 中档：P3/P4
    model_strong: str = "glm-4-plus"    # 强档：P5 孵化
    timeout_seconds: float = 60.0


@dataclass
class EmbedConfig:
    provider: str = "openai_compatible"  # openai_compatible | none
    base_url: str = "https://open.bigmodel.cn/api/paas/v4"
    api_key: str | None = None
    model: str = "embedding-3"
    dim: int = 384  # 换模型必须重建 memories_vec 表
    timeout_seconds: float = 20.0


@dataclass
class IngestConfig:
    batch_min: int = 3          # 攒批条数阈值
    idle_seconds: int = 600     # 最老未提炼记录的空闲阈值
    dedup_window_seconds: int = 30


@dataclass
class RecallConfig:
    budget_ms: int = 8000
    w_retrieval: float = 0.6
    w_activation: float = 0.25
    w_importance: float = 0.15
    rrf_k: int = 60
    graph_hop: int = 2
    max_hits: int = 12
    breaker_fails: int = 3
    breaker_cooldown_seconds: int = 60


@dataclass
class IncubateConfig:
    min_mem: int = 15
    min_ent: int = 8
    min_cohesion: float = 0.25
    warmup_recall_logs: int = 50   # recall_log 总量低于此值时跳过使用信号门槛（冷启动）
    min_queries_30d: int = 5
    overlap_skip: float = 0.7      # 与已有域的实体 Jaccard 超过此值则不新建域


@dataclass
class DreamConfig:
    cron_hour: int = 3
    confirm_mode: bool = False       # True 时矛盾取代写入 pending 待人工批准
    archive_threshold: float = 0.2
    promote_min_recalls: int = 3
    promote_min_queries: int = 3
    promote_min_activation: float = 0.8
    core_budget_chars: int = 2000
    persona_budget_chars: int = 1500
    max_entry_loss_fraction: float = 0.25
    incubate: IncubateConfig = field(default_factory=IncubateConfig)


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8765


@dataclass
class WatchConfig:
    inbox_dir: Path = Path.home() / "Inbox"   # 投递文件夹；fwd_ 前缀文件视为 external
    poll_seconds: int = 15


@dataclass
class Config:
    data_dir: Path = DEFAULT_DATA_DIR
    llm: LLMConfig = field(default_factory=LLMConfig)
    embedding: EmbedConfig = field(default_factory=EmbedConfig)
    ingest: IngestConfig = field(default_factory=IngestConfig)
    recall: RecallConfig = field(default_factory=RecallConfig)
    dream: DreamConfig = field(default_factory=DreamConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    watch: WatchConfig = field(default_factory=WatchConfig)

    # ---- 派生路径 ----
    @property
    def db_path(self) -> Path:
        return self.data_dir / "brain.sqlite"

    @property
    def data_path(self) -> Path:
        return self.data_dir / "data"

    @property
    def inbox_path(self) -> Path:
        return self.data_path / "inbox"

    @property
    def memories_path(self) -> Path:
        return self.data_path / "memories"

    @property
    def entities_path(self) -> Path:
        return self.data_path / "entities"

    @property
    def domains_path(self) -> Path:
        return self.data_path / "domains"

    @property
    def insights_path(self) -> Path:
        return self.data_path / "insights"

    @property
    def dreams_log_path(self) -> Path:
        return self.data_dir / "dreams-log"

    @property
    def pending_path(self) -> Path:
        return self.data_dir / "pending"

    @property
    def core_file(self) -> Path:
        return self.data_path / "CORE.md"

    @property
    def persona_file(self) -> Path:
        return self.data_path / "persona.md"


def _resolve_secret(value: str | None) -> str | None:
    if value is None:
        return None
    if value.startswith("env:"):
        return os.environ.get(value[4:]) or None
    return value


def _apply_env_overrides(raw: dict) -> None:
    """BRAINNET_DATA_DIR=x（顶层）或 BRAINNET_LLM__API_KEY=x（嵌套）覆盖 yaml 值。"""
    for key, val in os.environ.items():
        if not key.startswith("BRAINNET_") or key == "BRAINNET_CONFIG":
            continue
        path = key[len("BRAINNET_"):].lower().split("__")
        node = raw
        for part in path[:-1]:
            node = node.setdefault(part, {})
        node[path[-1]] = val


def load_config(path: Path | str | None = None) -> Config:
    raw: dict = {}
    candidates = [Path(path)] if path else [
        Path(os.environ.get("BRAINNET_CONFIG", "")) if os.environ.get("BRAINNET_CONFIG") else None,
        DEFAULT_DATA_DIR / "config.yaml",
    ]
    for cand in candidates:
        if cand and Path(cand).exists():
            raw = yaml.safe_load(Path(cand).read_text(encoding="utf-8")) or {}
            break

    _apply_env_overrides(raw)

    def section(name: str) -> dict:
        return raw.get(name) or {}

    llm_raw = dict(section("llm"))
    embed_raw = dict(section("embedding"))
    llm_cfg = LLMConfig(**{k: v for k, v in llm_raw.items() if k in LLMConfig.__dataclass_fields__})
    embed_cfg = EmbedConfig(**{k: v for k, v in embed_raw.items() if k in EmbedConfig.__dataclass_fields__})
    # embedding 未单独配置 key 时复用 llm key
    if embed_raw.get("api_key") is None:
        embed_cfg.api_key = llm_cfg.api_key

    dream_raw = dict(section("dream"))
    incub_raw = dict(dream_raw.pop("incubate", {}))
    dream_cfg = DreamConfig(**{k: v for k, v in dream_raw.items() if k in DreamConfig.__dataclass_fields__})
    if incub_raw:
        dream_cfg.incubate = IncubateConfig(**{
            k: v for k, v in incub_raw.items() if k in IncubateConfig.__dataclass_fields__})

    cfg = Config(
        data_dir=Path(raw.get("data_dir", DEFAULT_DATA_DIR)).expanduser(),
        llm=llm_cfg,
        embedding=embed_cfg,
        ingest=IngestConfig(**{k: v for k, v in section("ingest").items() if k in IngestConfig.__dataclass_fields__}),
        recall=RecallConfig(**{k: v for k, v in section("recall").items() if k in RecallConfig.__dataclass_fields__}),
        dream=dream_cfg,
        server=ServerConfig(**{k: v for k, v in section("server").items() if k in ServerConfig.__dataclass_fields__}),
    )
    if raw.get("watch"):
        w = raw["watch"]
        cfg.watch = WatchConfig(**{
            "inbox_dir": Path(w.get("inbox_dir", cfg.watch.inbox_dir)).expanduser(),
            "poll_seconds": w.get("poll_seconds", cfg.watch.poll_seconds),
        })

    cfg.llm.api_key = _resolve_secret(cfg.llm.api_key)
    cfg.embedding.api_key = _resolve_secret(cfg.embedding.api_key)
    return cfg


def ensure_dirs(cfg: Config) -> None:
    for p in [cfg.data_dir, cfg.data_path, cfg.inbox_path, cfg.memories_path,
              cfg.entities_path, cfg.domains_path, cfg.insights_path,
              cfg.dreams_log_path, cfg.pending_path]:
        p.mkdir(parents=True, exist_ok=True)
