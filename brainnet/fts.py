"""中文分词与 FTS5 查询规范：CJK bigram + 英数整词。

本机验证踩坑记录（两条，均已在此固化）：
1. jieba 切词依赖上下文：查询"张三 杭州"切出"张三"，而"和张三在杭州"语境下被切成
   "张"/"三"——索引与查询不一致，人名等未登录词检索静默失效。
   解法：在 CJK 字符流上生成跨词边界的 bigram（Elasticsearch CJK bigram 同款），
   查询侧与写入侧使用同一函数，天然一致，且无需词典。
2. FTS5 查询必须对每个 token 双引号包裹并过滤空白，否则空 token 导致
   `syntax error near "OR"`。

已知限制：单个汉字的查询无法命中 bigram 索引（中文专名均 ≥2 字，影响可忽略）。
"""
from __future__ import annotations

import re

_CJK = re.compile(r"[\u4e00-\u9fff]+")
_WORD = re.compile(r"[A-Za-z0-9_\-]+")


def tokens(text: str) -> list[str]:
    """索引/查询统一分词：CJK 段字符 bigram + 英数整词（casefold），去重保序。"""
    out: list[str] = []
    for run in _CJK.findall(text):
        if len(run) == 1:
            out.append(run)
        else:
            out.extend(run[i:i + 2] for i in range(len(run) - 1))
    for seg in _CJK.split(text):
        for w in _WORD.findall(seg):
            out.append(w.casefold())
    seen: dict[str, None] = {}
    for t in out:
        if t:
            seen.setdefault(t, None)
    return list(seen)


def seg(text: str) -> str:
    """FTS 写入列：空格分隔分词结果。"""
    return " ".join(tokens(text))


def fts_query(text: str) -> str:
    """FTS5 MATCH 表达式：带引号的 token 以 OR 连接。"""
    return " OR ".join(f'"{t}"' for t in tokens(text))
