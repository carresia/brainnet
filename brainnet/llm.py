"""LLM 提供者：OpenAI 兼容 /chat/completions，三档模型（distill=mini / main / strong）。

降级原则贯穿：无 key 或调用彻底失败返回 None，调用方走确定性降级路径，
记忆系统的核心功能（存、BM25 检索、时间线）不依赖 LLM。
"""
from __future__ import annotations

import json
import re
import logging
from dataclasses import dataclass

import httpx

from .config import LLMConfig

log = logging.getLogger("brainnet.llm")

TIERS = ("distill", "main", "strong")


@dataclass
class ChatResult:
    text: str


class NoopLLM:
    """不可用占位：一切调用返回 None。"""

    name = "noop"

    def chat_json(self, system: str, user: str, tier: str = "main",
                  retries: int = 2) -> dict | None:
        return None

    def chat_text(self, system: str, user: str, tier: str = "main") -> str | None:
        return None


class OpenAICompatLLM:
    name = "openai_compatible"

    def __init__(self, cfg: LLMConfig) -> None:
        self.cfg = cfg
        self._client = httpx.Client(timeout=cfg.timeout_seconds)

    def _model(self, tier: str) -> str:
        return {
            "distill": self.cfg.model_distill,
            "main": self.cfg.model_main,
            "strong": self.cfg.model_strong,
        }.get(tier, self.cfg.model_main)

    def _post(self, system: str, user: str, tier: str, json_mode: bool) -> str | None:
        body: dict = {
            "model": self._model(tier),
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.2,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        resp = self._client.post(
            f"{self.cfg.base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {self.cfg.api_key or 'local'}"},
            json=body,
        )
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"]

    def chat_text(self, system: str, user: str, tier: str = "main") -> str | None:
        try:
            return self._post(system, user, tier, json_mode=False)
        except Exception as exc:  # 网络/鉴权/限流：统一降级为 None
            log.warning("chat_text failed (tier=%s): %s", tier, exc)
            return None

    def chat_json(self, system: str, user: str, tier: str = "main",
                  retries: int = 2) -> dict | None:
        """结构化调用：解析失败时把错误信息附回重试（自纠错）。"""
        prompt = user
        for attempt in range(retries + 1):
            try:
                text = self._post(system, prompt, tier, json_mode=True)
            except Exception as exc:
                log.warning("chat_json attempt %d failed (tier=%s): %s", attempt + 1, tier, exc)
                return None  # 网络/HTTP 层错误不重试（重试也大概率失败）
            parsed = extract_json(text)
            if isinstance(parsed, dict):
                return parsed
            prompt = (
                f"{user}\n\n---\n你上一次的输出不是合法 JSON 对象"
                f"（错误：{str(parsed)[:200]}）。请只输出一个合法的 JSON 对象，不要任何其他文字。"
            )
        return None


def extract_json(text: str) -> dict | str:
    """从模型输出中稳健提取 JSON 对象；失败时返回错误说明字符串。"""
    if not text:
        return "empty response"
    text = text.strip()
    # 代码围栏
    fence = re.search(r"```(?:json)?\s*(.+?)\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
        return f"top-level is {type(obj).__name__}, expected object"
    except json.JSONDecodeError as exc:
        # 容错：截取首个 { 到最后一个 }
        start, end = text.find("{"), text.rfind("}")
        if 0 <= start < end:
            try:
                obj = json.loads(text[start:end + 1])
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                pass
        return f"JSONDecodeError: {exc}"


def make_llm(cfg: LLMConfig) -> OpenAICompatLLM | NoopLLM:
    # 本地端点（Ollama/LM Studio）无需鉴权，免 key 启用
    if cfg.api_key or any(h in cfg.base_url for h in ("localhost", "127.0.0.1")):
        return OpenAICompatLLM(cfg)
    return NoopLLM()
