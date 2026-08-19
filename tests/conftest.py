"""测试夹具：临时数据目录 + 可编程 MockLLM + 确定性 MockEmbed。

MockEmbed 用字符 3-gram 的稳定哈希投影生成向量——共享片段越多余弦越高，
足以测试实体消解/矛盾候选的相似度逻辑，无需真实 embedding API。
"""
from __future__ import annotations

import hashlib
import math
from datetime import datetime

import pytest

from brainnet.config import Config, ensure_dirs
from brainnet.db import connect, init_db


class MockLLM:
    name = "mock"

    def __init__(self):
        self.json_queue: list = []
        self.text_queue: list = []
        self.json_calls: list[tuple[str, str]] = []
        self.text_calls: list[tuple[str, str]] = []

    def chat_json(self, system, user, tier="main", retries=2):
        self.json_calls.append((system[:60], user[:120]))
        if self.json_queue:
            resp = self.json_queue.pop(0)
            return resp(system, user) if callable(resp) else resp
        return None

    def chat_text(self, system, user, tier="main"):
        self.text_calls.append((system[:60], user[:120]))
        if self.text_queue:
            resp = self.text_queue.pop(0)
            return resp(system, user) if callable(resp) else resp
        return None

    def queue_json(self, *responses) -> None:
        self.json_queue.extend(responses)


class MockEmbed:
    name = "mock"
    dim = 384

    def embed_texts(self, texts):
        return [self._vec(t) for t in texts]

    def _vec(self, t: str):
        v = [0.0] * self.dim
        grams = set()
        for size in (2, 3):
            grams.update(t[i:i + size] for i in range(len(t) - size + 1))
        grams.add(t)                                   # 全文 gram（短文本兜底）
        for g in grams:
            h = int(hashlib.md5(g.encode()).hexdigest(), 16)
            v[h % self.dim] += 1.0
            v[(h >> 24) % self.dim] += 0.7             # 双桶占位：单桶碰撞不再产生 cos=1
        mag = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / mag for x in v]


@pytest.fixture()
def cfg(tmp_path) -> Config:
    c = Config(data_dir=tmp_path / "brainnet")
    ensure_dirs(c)
    return c


@pytest.fixture()
def conn(cfg) -> object:
    c = connect(cfg)
    init_db(c, cfg)
    return c


@pytest.fixture()
def mock_llm():
    return MockLLM()


@pytest.fixture()
def mock_embed():
    return MockEmbed()


@pytest.fixture()
def patched(monkeypatch, mock_llm, mock_embed):
    """把全项目所有 make_llm/make_embedder 调用点替换为 mock。"""
    import brainnet.llm as L
    import brainnet.embed as E
    import brainnet.pipeline.weave as weave
    import brainnet.pipeline.distill as distill
    import brainnet.recall.search as search
    import brainnet.dream.conflict as conflict
    import brainnet.dream.incubate as incubate
    import brainnet.dream.promote as promote
    import brainnet.dream.reflect as reflect

    monkeypatch.setattr(L, "make_llm", lambda _cfg: mock_llm)
    monkeypatch.setattr(E, "make_embedder", lambda _cfg: mock_embed)
    for mod in (weave, distill, search, conflict, incubate, promote, reflect):
        if hasattr(mod, "make_llm"):
            monkeypatch.setattr(mod, "make_llm", lambda _cfg: mock_llm)
        if hasattr(mod, "make_embedder"):
            monkeypatch.setattr(mod, "make_embedder", lambda _cfg: mock_embed)
    return mock_llm


FIXED_NOW = datetime(2026, 8, 19, 15, 0)  # 周三
