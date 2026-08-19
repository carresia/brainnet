"""本地端点免 key 启用（Ollama 场景）。"""
from brainnet.config import LLMConfig, EmbedConfig
from brainnet.llm import make_llm
from brainnet.embed import make_embedder


def test_local_base_url_no_key():
    llm = make_llm(LLMConfig(base_url="http://localhost:11434/v1"))
    assert llm.name == "openai_compatible"
    emb = make_embedder(EmbedConfig(base_url="http://localhost:11434/v1"))
    assert emb.name == "openai_compatible"


def test_remote_without_key_still_noop():
    assert make_llm(LLMConfig()).name == "noop"
    assert make_embedder(EmbedConfig()).name == "noop"
