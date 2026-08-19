"""管线数据模型（pydantic v2）。LLM 产出一律先过这些 schema 校验再入库。"""
from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, Field, field_validator

MemType = Literal["event", "fact", "opinion", "decision", "feeling", "plan", "reference"]
Origin = Literal["self", "external", "derived"]


class IntentDraft(BaseModel):
    """plan 类记忆携带的前瞻触发器。"""
    trigger_time: str | None = None      # 绝对 ISO 时间（LLM 负责把"下周三"解析为绝对时间）
    trigger_keywords: list[str] = Field(default_factory=list)


class MemoryCandidate(BaseModel):
    raw_no: int = 1                      # 归属第几条原始记录（1 起）
    type: MemType = "reference"
    confidence: float = 0.9
    content: str = Field(min_length=2)
    entities: list[str] = Field(default_factory=list)
    happened_at: str | None = None
    importance: int = 5
    emotion: str | None = None
    intent: IntentDraft | None = None

    @field_validator("importance")
    @classmethod
    def _clamp_importance(cls, v: int) -> int:
        return max(1, min(10, v))

    @field_validator("confidence")
    @classmethod
    def _clamp_confidence(cls, v: float) -> float:
        return max(0.05, min(1.0, v))

    @field_validator("content")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()


class EntityDraft(BaseModel):
    name: str = Field(min_length=1)
    aliases: list[str] = Field(default_factory=list)
    etype: str | None = None


class EdgeDraft(BaseModel):
    src: str
    dst: str
    relation: str
    t_valid: str | None = None


class DistillResult(BaseModel):
    """P1 distill 的完整产出。"""
    memories: list[MemoryCandidate] = Field(default_factory=list)
    entities: list[EntityDraft] = Field(default_factory=list)
    edges: list[EdgeDraft] = Field(default_factory=list)


class EntityMergeVerdict(BaseModel):
    """P2 实体疑难对判定。"""
    new_name: str
    existing_name: str
    merge: bool = False
    reason: str = ""


class MergePlan(BaseModel):
    verdicts: list[EntityMergeVerdict] = Field(default_factory=list)


class ConflictVerdict(BaseModel):
    """P3 矛盾判定：a=旧 b=新（按时间序）。"""
    a_uid: str
    b_uid: str
    conflict: bool = False
    reason: str = ""
    temporal: bool = False               # 纯时间演进（旧事实被新事实更新）→ 只记录建议，不取代


class ConflictJudgeResult(BaseModel):
    verdicts: list[ConflictVerdict] = Field(default_factory=list)


class IncubateContent(BaseModel):
    """P5 领域孵化 LLM 产出。"""
    name: str
    readme: str
    open_questions: str = ""


class Hit(BaseModel):
    uid: str
    content: str
    type: str
    origin: str
    status: str = "active"
    happened_at: str | None = None
    created_at: str | None = None
    importance: int = 5
    activation: float = 1.0
    score: float = 0.0
    sources: list[str] = Field(default_factory=list)   # 命中路径：bm25/vec/graph/time
    source_ref: str | None = None


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


def loads(s: str, default):
    if not s:
        return default
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return default
