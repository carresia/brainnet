"""Embedding 提供者：OpenAI 兼容 /embeddings。

provider=none 或无 key 时返回 None，检索自动降级为 BM25-only。
维度与配置不一致时同样返回 None（防止污染 vec 索引），并记录警告。
"""
from __future__ import annotations

import logging
import math
import struct

import httpx

from .config import EmbedConfig

log = logging.getLogger("brainnet.embed")


def pack_vec(vec: list[float]) -> bytes:
    return struct.pack(f"{len(vec)}f", *vec)


def unpack_vec(blob: bytes) -> list[float]:
    n = len(blob) // 4
    return list(struct.unpack(f"{n}f", blob))


def normalize(vec: list[float]) -> list[float]:
    """单位化（不改变余弦序；使 vec0 的 L2 距离满足 d²=2-2cos，conflict 检测依赖此换算）。"""
    mag = math.sqrt(sum(x * x for x in vec)) or 1.0
    return [x / mag for x in vec]


def cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


class NoopEmbed:
    name = "noop"

    def embed_texts(self, texts: list[str]) -> list[list[float]] | None:
        return None


class OpenAICompatEmbed:
    name = "openai_compatible"

    def __init__(self, cfg: EmbedConfig) -> None:
        self.cfg = cfg
        self._client = httpx.Client(timeout=cfg.timeout_seconds)

    def embed_texts(self, texts: list[str]) -> list[list[float]] | None:
        if not texts:
            return []
        try:
            resp = self._client.post(
                f"{self.cfg.base_url.rstrip('/')}/embeddings",
                headers={"Authorization": f"Bearer {self.cfg.api_key or 'local'}"},
                json={"model": self.cfg.model, "input": texts},
            )
            resp.raise_for_status()
            data = resp.json()["data"]
            vectors = [item["embedding"] for item in sorted(data, key=lambda d: d["index"])]
        except Exception as exc:
            log.warning("embed failed, degrade to BM25-only: %s", exc)
            return None
        if len(vectors) != len(texts):
            log.warning("embed count mismatch: %d != %d", len(vectors), len(texts))
            return None
        if len(vectors[0]) != self.cfg.dim:
            log.warning("embed dim %d != configured %d; check config embedding.dim",
                        len(vectors[0]), self.cfg.dim)
            return None
        return vectors


def make_embedder(cfg: EmbedConfig) -> OpenAICompatEmbed | NoopEmbed:
    # 本地端点（Ollama/LM Studio）无需鉴权，免 key 启用
    if cfg.provider != "none" and (
            cfg.api_key or any(h in cfg.base_url for h in ("localhost", "127.0.0.1"))):
        return OpenAICompatEmbed(cfg)
    return NoopEmbed()
