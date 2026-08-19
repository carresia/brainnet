# 人脑Agent（代号 brainnet）——总体设计方案 v2

> 定位：一个本地运行的"第二大脑"记忆引擎。你平时随手把见闻、想法、事件发给它；它像人脑一样异步消化这些信息，织成一张带时间维度的知识网；你问"过去发生过什么"时，它以结构化形式（时间线 / 实体卡 / 关系图，每条可溯源到原始记录）回答你；当某块知识积累到足够丰富时，它自动把这块孵化成一个独立的知识库。

**v2 修订记录（2026-08-19）**：补研 openclaw / hermes-agent 两个个人助手框架的记忆体系后修订。核心变化：① 晋升机制从"写入驱动"改为"使用驱动"（检索信号成为一等公民）；② 新增 Provenance 来源分级（你的想法 ≠ 转发的观点）；③ 新增前瞻记忆（standing intents）；④ 新增常驻核心层 CORE.md/persona.md（带预算与熔断）；⑤ dream 破坏性操作加人类审查面 + 损失率检查；⑥ recall 加超时预算与熔断降级；⑦ distill 加反模式清单；⑧ 接入形态扩展为"独立服务 + OpenClaw 插件 + Hermes provider"三路，`data/` 即 git 仓库获得多设备同步。

---

## 一、从 13 个项目中学到了什么

先给结论：**没有一个是"个人生活记录型"记忆系统**（前 11 个面向 coding agent 工具观察，后 2 个是通用个人助手框架），但每个项目都有可直接搬过来的精华。方案 = 精华组合 + 针对"个人记录"场景的重新设计。

**设计原则第 0 条（OpenClaw 引 LongMemEval 的结论）：写什么，比怎么索引更重要。** 检索花样是第二位的，写入策展（什么值得成为记忆、以什么身份成为记忆）才是第一位——v2 的多数修订都源于此。

| 来源项目 | 直接吸取的设计 | 规避的坑 |
|---|---|---|
| **TencentDB-Agent-Memory** | L0→L3 分层金字塔 + "文件为真相源、SQLite 为检索引擎"双后端 + RRF(k=60) 混合检索 + 全链路可回溯钻取 | 双宿主×双后端组合爆炸 |
| **agentmemory** | 四层认知记忆 + Ebbinghaus 衰减/访问强化 + 矛盾检测 + 三流检索加权 RRF + agreement bonus + 无 key 优雅降级 | 文件 KV 全扫描；工具面范围蔓延 |
| **honcho** | Dream 巩固纪律：阈值触发 + 8h 冷却 + surprisal 新异度采样 + source_ids 推导树 | Postgres + 双进程 + 三家 LLM key |
| **llm_wiki** | wiki 页 + wikilink 知识组织 + Louvain 社区检测 + 知识空白洞察 + LLM 最小授权（JSON 指令 + locked fields + 长度 sanity check） | 全量读文件 O(n)；摄入成本高 |
| **MemoryBear** | ACT-R 激活值遗忘（激活值参与检索重排——遗忘与检索闭环）+ 滑动窗口攒批提炼 + 实体消解分层（确定性先行、LLM 只判疑难） | 4 中间件运维灾难 |
| **MemClaw** | 矛盾取代链（append-only + supersedes 指针，确定性先行 LLM 断灰区带安全门）+ Karpathy 循环 + 结晶化 + 单 SQL 多因子打分 | 四微服务过重 |
| **claude-mem** | 三层渐进披露检索（索引 ~80 token → 时间线 → 按需全量） | 完全无巩固、只增不减 |
| **letta** | 记忆编辑即工具 + sleeptime 双 agent 分工 + 记忆 git 版本化 | 重型平台包袱；无遗忘 |
| **beads** | 版本化存储天然可回滚 + token 经济学自觉 | 无语义检索 |
| **ai-agent-memory** | 写入门槛治理（Q1/Q2/Q3）+ P 级 TTL + 反思复利 | 无自动捕获、无语义检索 |
| **agno** | LLM tool-calling 写记忆可审计可禁用；可插拔优化策略 | 全量注入；记忆与知识割裂 |
| **OpenClaw** ★v2 | **使用驱动晋升**（检索行为落盘为晋升主信号：频次 0.24/多样性 0.15/相关性 0.30）+ **Provenance 来源分级存 SQLite 列（模型不可伪造，untrusted 结构性进不了注入与晋升）** + curated core / episodic 分层边界 + **standing intents（前瞻记忆编译成触发字段+cron）** + Lane1 零模型/Lane2 escalation 双通道（15s 预算+熔断）+ 召回环预防 + 巩固重写损失率检查（≤25%）+ DREAMS.md 人类审查面 + workspace 即 git 多设备同步 | 无图无多跳（文档自认）；内容级污染传播不完整；MEMORY.md 整文件重写的并发天花板 |
| **Hermes Agent** ★v2 | **有界精选记忆的容量经济学**（2200 字符硬上限 + 用量百分比常驻提示 + 满时引导同轮整合 + 3 次失败熔断防记忆副作用吞掉交互）+ **后台 review 的缓存感知成本工程**（同模型全量重放≈廉价 cache 读；换便宜模型自动切 digest）+ 记忆安全体系（写入扫描+快照二次扫描+`<memory-context>`围栏+跨流式 chunk scrubber 防递归污染+外部漂移检测）+ **distill 反模式清单**（不固化环境性失败/不把死路写成工作流）+ write_approval（staged pending + 人审批）+ MemoryProvider 完整生命周期（prefetch/sync_turn/on_session_end/on_pre_compress/on_delegation/backup_paths）+ cron 与记忆严格隔离（定时任务提示词会污染画像） | 内置记忆无语义检索无巩固 daemon；单外部 provider 零和；整合靠满时报错当轮自救 |

**领域共性共识**（13 个项目交叉验证）：快慢分离（接收即时、提炼异步批处理）；分层+渐进披露（上层存结构、下层存证据）；混合检索+RRF；演化 append-only+取代链；LLM 只出最小授权指令、确定性代码执行；dream 产物不回流防反馈环。

---

## 二、v1→v2 反思结论（对照 openclaw / hermes 之后）

**站住的**：文件真相源+索引可重建（OpenClaw "cutover is lossless by construction"）；确定性门控+LLM 边界内判断（OpenClaw 五原则）；知识网差异化（OpenClaw 自认短板，多跳/时间线正是实体图+时间窗口的强项）；append-only+取代链+可回滚（OpenClaw preimage+损失率检查互证）。

**修正的七处**：
1. **晋升改使用驱动**：v1 的 importance 是 distill 时 LLM 一次打分（"写得自信"）；v2 加 `recall_log`，每次检索命中落盘（query/命中id/rank/是否被引用），成为 activation 强化与领域孵化的一等输入——记忆因为持续有用而毕业。
2. **补 Provenance**：转发进来的文章/聊天记录是 external，不等于你的想法；origin 存 SQLite 列（LLM 写不到），external 不进 persona、领域综述区分"你的结论 vs 外部观点"。
3. **补前瞻记忆**：plan 类型从死数据升级为 standing intent（触发字段+编译 cron+expiry 自动失效）。
4. **补常驻核心层**：CORE.md + persona.md 每次交互在场（带预算/用量显示/熔断），只允许使用信号过门槛的 dream 晋升写入。
5. **dream 加审查面**：默认自动 + dreams-log 可读 diff + "提议-确认"开关；重写类操作加损失率检查（新内容 <70% 旧长度即拒绝回退）。
6. **recall 加预算熔断**：8s 软预算，单路失败降级，连续 3 次超时熔断冷却，绝不因记忆系统故障阻塞问答。
7. **distill 加反模式清单**：不固化一时情绪为永久事实、猜测必须标 confidence、他人观点必须带 origin+来源人。

**形态升级**：OpenClaw 有 memory 插件 slot（`MemoryPluginCapability`），Hermes 有 MemoryProvider ABC（pip entry point）——brainnet 额外实现这两个适配器，即可寄生在你日常使用的助手上；`data/` 即 git 仓库，多设备靠 git 同步。

---

## 三、总体架构

```
【输入端】                        【核心引擎：单进程本地服务】                  【输出端】
─────────────                   ─────────────────────────────            ─────────────
CLI: brain add "..."             ingest  感觉登记(即时,零LLM,打origin标)      CLI: brain ask "..."
快捷指令/Raycast → HTTP             │                                        MCP: 接入 ZCode/Claude Code
微信转发(可选,默认origin=external)   ▼ 异步攒批(≥3条或10min空闲)                OpenClaw memory插件 ★v2
文件夹投递: ~/Inbox/**/*.md        distill 编码(1次LLM: 原子记忆+实体          Hermes MemoryProvider ★v2
                                  │        +关系+时间锚点+重要性+反模式清单)
                                  ▼
                                  weave   织网(实体消解:别名→余弦≥0.85自动
                                  │        →0.75~0.85 LLM批量判;LLM只出JSON)
                                  ▼
                                  dream   睡眠巩固(每晚+空闲触发,阈值+冷却)
                                  │  ├ 衰减/强化(ACT-R + recall_log使用信号★)
                                  │  ├ 矛盾检测→取代链(损失率检查★)
                                  │  ├ 社区检测→领域孵化★(条件含使用信号)
                                  │  ├ 周反思→洞察(不回流防反馈环)
                                  │  ├ 晋升→CORE.md(使用驱动,过三阈值★)
                                  │  └ 冷归档(低激活移出热检索,仍可全文搜)
                                  ▼        + dreams-log人类审查面 + git快照★
                                  recall  回忆(8s预算+熔断降级★)
                                     常驻层 CORE.md/persona.md 每次在场★
                                     四路召回+RRF+激活值排序+渐进披露
                                     plan类记忆→standing intents→定时提醒★
```

设计立场（针对所有研究项目教训的明确取舍）：
- **单进程、单 SQLite、零外部服务**（个人场景下 PG/Neo4j/ES/Redis 是纯负担；FTS5+sqlite-vec+图表撑到几十万条）；
- **文件是真相源、SQLite 是可重建的派生索引**（DB 损坏可从文件重放重建；`data/` 本身是 git 仓库——版本、回滚、多设备同步一体解决）；
- **LLM 可插拔 + 全面降级**：无 key 时 ingest 照收、检索只剩 BM25、dream 只做确定性部分（衰减/归档），功能不崩；
- **失败绝不阻塞**：recall 全链路预算化、分级降级、熔断；
- **不做成 agent 平台**：推理由外部 agent（zcode/Claude/OpenClaw/Hermes，经 MCP 或插件接口）或内置问答命令完成，本系统只做记忆。

---

## 四、记忆模型：分层 + 元认知（对齐认知科学）

| 层 | 人脑类比 | 内容 | 物理形态 | 写入者 |
|---|---|---|---|---|
| **Instructions** | 先天反射 | 系统规约 | `AGENTS.md` | 仅人类 |
| **Curated core** ★ | 自我概念 | 核心关注点 + 用户画像，**每次交互常驻在场** | `CORE.md`、`persona.md`（预算内） | 仅 dream 晋升通道 |
| **L0 原始层** | 感觉缓冲 | 每条原始记录，不可变、永不删除 | `data/inbox/YYYY-MM-DD.jsonl` | ingest |
| **L1 情景层** | 情景记忆 | 原子记忆卡片 | `data/memories/*.jsonl` + SQLite | distill |
| **L2 语义层** | 语义记忆 | 实体卡 + 关系边 = **知识网** | `data/entities/*.md` + 图表 | weave/dream |
| **L3 自传层** | 专长 | **自动孵化的领域知识库** | `data/domains/<slug>/` | dream 孵化 |
| **Prospective** ★ | 前瞻记忆 | standing intents（记得去做事） | SQLite intents 表 | distill 的 plan 类 |
| **Review** | 元认知 | 梦境日志、反思洞察 | `dreams-log/`、`data/insights/` | dream（永不注入） |

最重要的边界（OpenClaw 同款）：**curated core 小、常驻、只能通过门控晋升写入；L0-L3 大、自由追加、只能靠检索或升级通道访问。**

### L1 原子记忆卡片 schema（v2 加 ★ 字段）

```jsonc
{
  "id": "mem_a1b2c3",
  "type": "event | fact | opinion | decision | feeling | plan | reference",
  "origin": "self | external | derived",      // ★Provenance: self=你原生, external=转发/引用他人, derived=LLM提炼产物
  "origin_note": "转自张力的微信",              // ★external 必填来源说明
  "confidence": 0.9,                           // ★猜测/传闻要显式降级, 不许写成断言
  "content": "和张力在杭州聊了 AI 记忆系统，他认为知识网比向量库更符合人类检索习惯",
  "entities": ["张力", "杭州", "AI记忆系统"],
  "happened_at": "2026-08-12T14:00:00+08:00", // 事件发生时间 ≠ 记录时间, 双时间戳都存
  "importance": 7,                             // 1-10 初值, 后续被使用信号修正
  "emotion": "兴奋",                            // 可选
  "source_id": "inbox/2026-08-12.jsonl#l14",  // 溯源指针, 可钻取回原文
  "status": "active | superseded | archived",
  "supersedes": null,                          // 矛盾取代链
  "activation": 1.0,                           // ACT-R 激活值, dream 更新、recall 排序用
  "access_count": 0, "last_accessed_at": null
}
```

Provenance 规则（OpenClaw 式结构性隔离）：origin 存 SQLite 列（LLM 工具写不到）；ingest 入口确定性打标（转发通道默认 external，CLI 直录默认 self，distill 产物自动 derived）；**external 不进 persona/CORE 晋升候选**；领域综述中外部观点单独成节并注明来源。

### L2 知识网

- **实体**：人/组织/地点/项目/概念/物品，带 `aliases`、类型、activation、Markdown 卡片（Obsidian 兼容 wikilink）。
- **边**：`(实体, 关系, 实体)` + `evidence_memory_id` + `t_valid/t_end`（时间有效窗口——支持"他以前在A公司、现在在B公司"）。
- 关系类型开放集合，distill 提炼、dream 合并规整。

### Standing Intents（前瞻记忆）★v2

plan 类记忆自动升级：`{intent_id, content, trigger: {time?: ISO, keywords?: []}, scope, expiry, fire_budget, cooldown, status}`。时间型编译成本地定时任务（到期经输出通道提醒）；关键词型在 ingest/recall 时做确定性匹配触发；过期自动失效归档。灵感：OpenClaw（"把意图存成散文是最不可靠的设计"）。

---

## 五、五阶段流水线

### 1. ingest（感觉登记）——即时，零 LLM
任意入口 → SHA256 去重（30s 窗口）→ 打记录时间戳 + **origin 标**（入口决定）→ 追加当日 inbox JSONL → 立即回"已记住"。

### 2. distill（编码为情景记忆）——异步攒批（≥3 条 / 10min 空闲 / 手动）
一次 LLM 处理一批原始记录，产出：原子记忆（含 origin/confidence）、实体+别名、关系三元组（带时间）、时间锚点解析（"上周三"→绝对日期）、重要性、plan→intent 提取。

**反模式清单进 prompt**（Hermes 式负面约束）：
- 一时情绪/气话不得固化为永久事实（可记 feeling，但事实部分标低 confidence）；
- 猜测、传闻、道听途说必须降 confidence，不许写成断言；
- 引用他人观点必须带 origin=external + 来源人，与你的想法分开；
- 琐碎无信息量的内容宁可不产 L1（L0 原文永远都在）。

工程约束：JSON Schema 校验 + 重试（≤2 次附错误信息）；LLM 只输出数据不输出写操作；无 key 降级为整条原文入一条粗记忆。

### 3. weave（联想织网）——紧跟 distill
别名精确命中 → 余弦 ≥0.85 自动合并 → 0.75~0.85 攒批 LLM 判定（便宜先行）。合并 = 卡片 union + wikilink 确定性重写（locked fields 不许 LLM 动）+ **损失率检查**（合并后正文 <70% 原长度即拒绝回退）。冲突边留给 dream。

### 4. dream（睡眠巩固）——每晚 2-4 点 + 白天累积触发（间隔 ≥4h 冷却）

| 步骤 | 做什么 | 学自 |
|---|---|---|
| a. 衰减/强化 | `activation = base + log(access_count) - 衰减(天数) + 0.1×importance`；30 天未访问 ×0.9（下限 0.1）；**强化主信号来自 recall_log**（被检索命中 +、被答案引用 ++） | ACT-R + OpenClaw 使用驱动 |
| b. 矛盾检测 | 同实体、余弦 0.7~0.9 的记忆对 → LLM 批量判定（非冲突白名单安全门）→ 取代链（append-only）；纯时间性矛盾转为时序边而非取代 | MemClaw |
| c. **领域孵化 ★** | Louvain 社区检测；孵化条件 = 记忆 ≥15 **且** 实体 ≥8 **且** 内聚度 ≥0.25 **且** 该社区近 30 天被独立查询命中 ≥5 次**（使用信号门槛，防自信垃圾成域）；生成 `domains/<slug>/{README, timeline, entities, map, open-questions}.md`；综述中"你的结论"与"外部观点"分节；后续增量更新带损失率检查 | llm_wiki + MemoryBear + OpenClaw 晋升门槛 |
| d. 周反思 | 近 7 天聚类 → 洞察写 `insights/`；洞察可入库但标 derived 且**不计孵化阈值**（防反馈环） | honcho/OpenClaw |
| e. **晋升 CORE ★** | 候选 = 近期高激活 + 高频被检索（≥3 次）+ 跨查询多样性（≥3 个不同问法）+ origin ∈ {self, derived}；LLM 合并进 CORE.md/persona.md，受字符预算约束（CORE 2000 / persona 1500），**旧条目损失 ≤25%** 否则回退 append-only；重写 diff 写 dreams-log | OpenClaw Deep dreaming 三阈值 |
| f. 冷归档 | activation <0.2 → archived：移出热索引，全文检索仍可命中（"想不起来但认得出"） | agentmemory |
| g. 审查与快照 | **全程写 dreams-log（人可读 diff）**；"提议-确认"模式可开（破坏性操作 staged 待批）；结束对 data/ 做 git commit | OpenClaw DREAMS.md + Hermes write_approval |

### 5. recall（回忆）——8s 软预算，分级降级 ★v2

```
问题 ─→ 常驻层先在场: CORE.md + persona.md(预算内)
     ─→ 查询理解(时间解析/实体链接; 可选轻量查询重写)
     ─→ standing intents 关键词匹配(有提醒类意图先亮出)
     ─→ 四路并行召回(单路失败即跳过该路):
        ① FTS5 BM25(jieba)  ② 向量(sqlite-vec)  ③ 图2跳扩展  ④ 时间窗过滤
     ─→ 加权 RRF(k=60) + agreement bonus
     ─→ 最终分 = 检索分×0.6 + activation×0.25 + importance×0.15   ← 遗忘参与回忆
     ─→ superseded 默认排除(--include-history 可查被推翻的旧认知)
     ─→ ★命中写 recall_log(query/命中id/rank/被引用否) → 反哺 dream
     ─→ 结构化答案: 时间线/实体卡/关系路径/每条附[来源]可钻取回原文
        记忆不足时明说"我只记得这些", 不编造
     ─→ 反馈: 采纳→activation+0.1; 纠正→-0.15 且纠正本身入新记忆
     ─→ 超预算/熔断: 连续3次超时冷却60s; 向量路挂→纯BM25; 全挂→时间线兜底
```

渐进披露：MCP/插件接口先返回紧凑索引（id+一句话+时间+分数，~80 token/条），agent 自行决定展开哪些。

---

## 六、存储设计

```
~/.brainnet/                        # 本身是 git 仓库(多设备同步靠 git) ★v2
  brain.sqlite                      # 检索引擎(可随时从 data/ 重建; 含 origin/provenance 列)
  data/
    inbox/YYYY-MM-DD.jsonl          # L0
    memories/YYYY/MM.jsonl          # L1 (JSONL 供重放)
    entities/<slug>.md              # L2 实体卡
    domains/<slug>/                 # L3 领域知识库
    CORE.md  persona.md             # 常驻核心层(预算内)
    intents.jsonl                   # standing intents
    insights/YYYY-MM.md             # 反思洞察
  dreams-log/YYYY-MM-DD.md          # dream 审查面(给人看, 永不注入)
  config.yaml                       # LLM/embedding/阈值/审查模式开关
```

SQLite 表：`memories`（+FTS5/vec 虚表）、`entities`（+FTS/vec）、`edges`、`memory_entity_links`、`domains`、`intents`、**`recall_log` ★**、`audit_log`。全表真索引。

## 七、技术选型

| 项 | 选择 | 理由 |
|---|---|---|
| 语言 | **Python 3.12** | sqlite-vec / networkx+louvain / jieba / openai-sdk 生态最全 |
| 存储 | SQLite（FTS5 + sqlite-vec） | 单文件零运维，几十万条无压力 |
| 服务 | FastAPI 单进程（API + asyncio 后台任务 + APScheduler） | 一个进程装下全部 |
| LLM | OpenAI 兼容可插拔（含 Ollama 本地） | 提炼用 mini 级，反思/孵化用强模型 |
| Embedding | 本地 bge-small-zh 或 API | 中文效果好、免费、离线 |
| 图算法 | networkx + python-louvain | Louvain、2 跳扩展 |
| 接入 | CLI(typer) + MCP server(fastmcp) + **OpenClaw 插件 ★ + Hermes provider ★** | 三路覆盖 |
| 可视化 | 阶段一 Obsidian 直开 data/；后期内置 web viewer | 零成本先有图谱视图 |

成本：每条记录 1~2 次 mini 级调用；每晚 dream 一次批量；纯本地（Ollama+本地 embedding）可完全免费离线。

## 八、分期实施（每期独立可用）

**M1「记得住」**（~1 周）：CLI add/ask + ingest（含 origin 标）+ distill + SQLite（FTS+vec）混合检索问答 + recall_log 落盘。
验收：20 条生活记录后，`brain ask "我上周提到过什么关于X的事"` 带来源回答。

**M2「织成网」**（~1 周）：实体/关系抽取 + 分层消解 + 图 2 跳检索 + 时间解析 + standing intents（时间型先落地）。
验收：`brain ask "张力是谁？我们什么关系？"` 返回实体卡+关系+时间线；"下周三提醒我X"能到期提醒。

**M3「会思考」**（~1-2 周）：dream 全套——ACT-R 衰减强化（含 recall_log 信号）、矛盾取代链、**使用驱动晋升 CORE**、**领域孵化（含使用门槛）**、dreams-log 审查面、git 快照。
验收：某主题灌 30 条并自然查询若干次 → 自动长出领域知识库；矛盾信息 → 取代且可查历史；CORE.md 可解释地增长。

**M4「随处可用」**（~1 周）：MCP server、**OpenClaw memory 插件 + Hermes MemoryProvider 两个适配器**、快捷指令/Raycast 入口、（可选）微信转发入口、内置 web viewer。
验收：手机快捷指令记一条，回家经 zcode/OpenClaw 问"我最近在想什么"，得到结构化汇总。

## 九、主要风险与对策

| 风险 | 对策 |
|---|---|
| LLM 提炼质量不稳 | Schema 校验+重试；反模式清单；L0 不可变 ⇒ 换强模型可全量重放重建 |
| 中文检索效果 | jieba + 二元组兜底 |
| 隐私（生活记录敏感） | 全本地；LLM 可指 Ollama 离线；external 内容可配置不入 LLM 只入索引 |
| 记忆膨胀 | activation 生命周期 + 冷归档 + 渐进披露 + 写入门槛 |
| dream 破坏性操作失控 | append-only + 损失率检查 + dreams-log + 提议-确认开关 + git 快照，任意一步可回滚 |
| 自动建库误触发 | 孵化阈值含**使用信号门槛**（v2：光写得多是长不出库的，还要被反复问起）+ 冷却 + 确认模式 |
| 记忆投毒/污染（转发内容混入自我认知） | Provenance 结构性隔离：external 进不了 CORE/persona，综述分区呈现 |
| 检索系统故障拖垮问答 | 8s 预算 + 分级降级 + 熔断，最坏退化为时间线直读 |
