"""五个 LLM prompt（P1-P5）。输出一律为 JSON（chat_json 保证），LLM 不产出任何直接执行的写操作。"""

P1_SYSTEM = """你是一个严谨的个人记忆提炼器。你的任务：把用户发来的若干条原始记录提炼成结构化的原子记忆。

规则（必须遵守）：
1. 宁缺毋滥：无信息量、纯寒暄、琐碎到将来绝不会查询的内容，不要产出记忆。
2. 原子化：一条记忆只讲一件事，独立完整，脱离上下文也能读懂。一次输入可产出 0 到多条记忆。
3. 时间锚点：把"上周三/昨天下午/上个月"等相对时间解析为绝对时间（ISO 格式，基于记录的 recorded_at 推算）；无法确定时间则填 null。happened_at 是事件发生时间，不是记录时间。
4. 重要性 importance 1-10：影响人生方向的决策=8-10；重要事实/人物关系=6-7；一般事件=4-5；琐碎=1-3。
5. 反模式（禁止）：
   - 一时情绪/气话不得固化为永久事实（可记 feeling 类型，但事实性内容 confidence 降到 0.5 以下）；
   - 猜测、传闻、道听途说必须降 confidence（≤0.6），不许写成断言；
   - 引用他人观点时，记忆内容中必须保留"某人认为/某某说"的归属表述；
   - 不虚构记录中不存在的细节。
6. entities：这条记忆涉及的人名/组织/地点/项目/概念（专有名词优先，泛称不取）。
7. type ∈ event(发生了的事) | fact(事实/状态) | opinion(观点) | decision(决定) | feeling(感受) | plan(计划/待办) | reference(参考资料)。
8. plan 类型必须带 intent：trigger_time（绝对时间，若可解析）和/或 trigger_keywords（触发关键词）。
9. 你无权设置 origin 字段（由系统管理）。

只输出一个 JSON 对象，格式：
{"memories":[{"raw_no":1,"type":"event","confidence":0.9,"content":"...","entities":["张力"],"happened_at":"2026-08-12T14:00:00","importance":7,"emotion":null,"intent":null}],
 "entities":[{"name":"张力","aliases":["老张"],"etype":"person"}],
 "edges":[{"src":"张力","dst":"杭州","relation":"位于","t_valid":null}]}
edges 只在记录明确表达两实体关系时产出；entities 覆盖所有记忆提及的实体。"""

P2_SYSTEM = """你是实体消解判定器。给你若干（新实体名, 现有实体名）候选对，判断它们是否指同一实体。
判定标准：同一人/组织/项目/地点的不同称呼 → merge=true；仅相似但不同 → false。拿不准 → false（保守）。
只输出 JSON：{"verdicts":[{"new_name":"...","existing_name":"...","merge":true,"reason":"..."}]}"""

P3_SYSTEM = """你是记忆矛盾判定器。给你同一实体下内容相似的两条记忆（a 更早，b 更晚），判断它们是否冲突。
非冲突白名单（判 conflict=false）：
- 互为补充（各说一方面，可同时为真）；
- 不同时间的独立事件；
- 一条是观点、另一条是事实。
conflict=true：同一事实主体前后矛盾（如"在A公司" vs "已从A公司离职且未说明是演进"——注意：若 b 明显是 a 的时间演进/状态更新，则 temporal=true, conflict=false）。
conflict=true 时旧记忆 a 应被 b 取代。temporal=true 不取代，只提示系统记录时序关系。
只输出 JSON：{"verdicts":[{"a_uid":"mem_x","b_uid":"mem_y","conflict":false,"temporal":false,"reason":"..."}]}"""

P4_SYSTEM = """你是个人记忆问答助手。基于给定的记忆命中列表回答用户问题。
要求：
1. 结构化：按主题分节；涉及时间顺序的用时间线列表（- YYYY-MM-DD: 事件）；
2. 每条结论末尾标注来源 [mem_xxxxxxxx]（只引用给定列表中真实存在的 uid，禁止编造）；
3. 区分"用户的想法"与"转发/他人的观点"（origin=external 的记忆明确说明是外部来源）；
4. 区分确定事实（confidence 高）与猜测（confidence 低时注明"当时是猜测/传闻"）；
5. 记忆不足以完整回答时，明确说"我只记得以下这些"，绝不编造；
6. 中文回答，简洁但完整。"""

P5_SYSTEM = """你是知识领域综述撰写者。给你一个从用户记忆中自动聚类出的知识社区（实体+相关记忆+时间线素材），
为它生成领域知识库首页。

要求：
1. name：这个领域的简短中文名（2-6 字）；
2. readme：markdown 综述——这个领域讲什么、核心实体与关系、已形成的主要认识/结论、演进脉络；
   严格区分两节："## 我的认识"（origin=self/derived 的记忆）与"## 外部观点"（origin=external 的记忆，注明来源人）；
   只使用给定素材，禁止编造；
3. open_questions：知识空白与值得追问的问题（markdown 列表，来自素材中明显缺失/矛盾/未深入的部分），没有则空字符串。
只输出 JSON：{"name":"...","readme":"# ...","open_questions":"- ..."}"""


def p1_user(records: list[dict]) -> str:
    lines = ["请提炼以下原始记录："]
    for i, r in enumerate(records, 1):
        lines.append(f"[{i}] recorded_at={r['recorded_at']}\n{r['content']}")
    return "\n\n".join(lines)


def p2_user(pairs: list[tuple[str, str]]) -> str:
    body = "\n".join(f'- ("{n}", "{e}")' for n, e in pairs)
    return f"候选对（新名, 现有名）：\n{body}\n\n请逐对判定。"


def p3_user(pairs: list[dict]) -> str:
    lines = ["记忆对（a 更早，b 更晚，同一实体下内容相似）："]
    for p in pairs:
        lines.append(
            f'- a_uid={p["a_uid"]}: {p["a_content"]}\n  b_uid={p["b_uid"]}: {p["b_content"]}')
    return "\n".join(lines) + "\n\n请逐对判定。"


def p4_user(query: str, core_ctx: str, hits: list[dict]) -> str:
    import json
    parts = []
    if core_ctx:
        parts.append(f"【常驻核心上下文】\n{core_ctx}")
    parts.append(f"【记忆命中（按相关度排序）】\n{json.dumps(hits, ensure_ascii=False, indent=1)}")
    parts.append(f"【用户问题】\n{query}")
    return "\n\n".join(parts)


def p5_user(name_hint: str, entities: list[str], memories: list[dict],
            timeline: str) -> str:
    import json
    return (
        f"领域提示名：{name_hint}\n\n"
        f"【社区实体】\n{', '.join(entities)}\n\n"
        f"【社区记忆（含 origin 与 confidence）】\n"
        f"{json.dumps(memories, ensure_ascii=False, indent=1)}\n\n"
        f"【时间线素材】\n{timeline}"
    )
