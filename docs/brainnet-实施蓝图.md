# brainnet 实施蓝图（v3 · 可直接开工）

> 配套文档：《人脑Agent-总体方案.md》(v2 架构设计)。本文是工程实施版：技术栈已在本机验证、模块接口已定义、DDL 已写全、分期任务可直接领走开工。项目将创建于 `/Users/zhengshan/project/ai/brainnet/`。

---

## 〇、可行性验证结论（2026-08-19 本机实测）

在 `/tmp/brainnet-verify` 临时环境中完成端到端冒烟验证，**全部通过**：

| 技术点 | 验证结果 |
|---|---|
| Python 环境 | 本机 3.12.13 + uv；uv venv 默认装 3.13，jieba 仅 SyntaxWarning 无碍 → **要求 Python ≥3.12** |
| SQLite | 3.50.4，FTS5 内置 ✅ |
| sqlite-vec | vec0 虚表 384 维 × 1000 行 ANN 查询通过 ✅ |
| jieba + FTS5 中文检索 | 三组中文查询全部正确命中 ✅（**踩坑**：jieba 切出空 token 会使 FTS5 报语法错，查询必须 `"token" OR "token"` 引号包裹、过滤空白，写入侧用 `cut_for_search` 空格拼接；已固化到下方 `fts_query()` 规范） |
| Louvain 社区检测 | networkx + python-louvain，模拟实体网正确检出 3 个语义社区 ✅（领域孵化核心算法可用） |
| FastAPI + APScheduler + pydantic | 单进程组装通过 ✅ |
| RRF 融合 | 纯 Python 实现验证 ✅ |

依赖清单（已验证可装）：`sqlite-vec jieba networkx python-louvain typer fastapi "uvicorn[standard]" apscheduler pydantic httpx openai`。M2 起追加 `fastmcp`。本地 embedding（sentence-transformers + torch）**不进 MVP**——torch 过重，embedding 走 OpenAI 兼容 API（用户现有 key，如智谱 embedding-3），无 key 时 BM25-only 降级。

## 一、v2 → v3 落地收敛决策（8 项）

| # | v2 设计 | v3 收敛 | 理由 |
|---|---|---|---|
| 1 | OpenClaw 插件 + Hermes provider 是 M4 主体 | 降级为 **M5 可选扩展**；M4 只做 MCP（zcode/Claude 通用） | 你未确认日常在用这两个框架；MCP 已覆盖 zcode 接入；provider 适配器只留接口层预留 |
| 2 | 微信转发入口 | **砍掉**。输入端收敛为：CLI / 本地 HTTP（iOS 快捷指令可直调）/ `~/Inbox` 文件夹投递 | 个人微信无官方 API，落地成本高收益低 |
| 3 | embedding 本地 bge-small-zh | OpenAI 兼容 API 优先，`embedding: none` 时纯 BM25 | torch 不进 MVP |
| 4 | 完整 ACT-R 公式 | 简化激活公式（见 §五 dream.decay） | 完整 ACT-R 无实证收益 |
| 5 | 领域孵化需"近30天被独立查询≥5次" | **冷启动策略**：`recall_log` 累积 <50 条时仅用密度条件（记忆≥15、实体≥8、内聚度≥0.25）；≥50 条后叠加使用信号门槛 | 新用户前 30 天检索量不足以触发任何孵化，会显得"系统坏了" |
| 6 | CORE.md 晋升三阈值（≥3次检索/≥3问法/高激活） | 保留，但 M3 才启用；M1-M2 CORE 由 persona 手写占位 | 晋升信号需要使用数据积累 |
| 7 | distill 批量攒批 3 条或 10min | 保留，另加"手动 `brain distill --now`" | 验收测试需要确定性触发 |
| 8 | dream 每晚 2-4 点 + 空闲触发 | APScheduler：每日 03:00 + `brain dream --now`；不做"空闲检测"（个人场景无必要） | 减少一个状态子系统 |

## 二、项目结构（创建于 `/Users/zhengshan/project/ai/brainnet/`）

```
brainnet/
├── pyproject.toml                # uv 管理；deps 见 §〇
├── config.example.yaml
├── README.md
├── brainnet/
│   ├── __init__.py
│   ├── config.py                 # yaml + env 加载，dataclass 配置
│   ├── db.py                     # 连接/扩展加载/DDL init/索引重建(索引=派生态可重建)
│   ├── schema.sql                # §三 完整 DDL
│   ├── fts.py                    # fts_query() 分词加引号规范(踩坑已固化)
│   ├── llm.py                    # OpenAI 兼容 chat provider；no-key→NoopLLM(降级)
│   ├── embed.py                  # OpenAI 兼容 embedding provider；none→BM25-only
│   ├── ingest/
│   │   ├── service.py            # ingest(content, origin, ...) -> raw_id；SHA去重
│   │   ├── http_api.py           # FastAPI: POST /ingest, POST /ask, GET /status
│   │   ├── cli.py                # typer: add/ask/distill/dream/status/export/serve
│   │   └── watcher.py            # ~/Inbox *.md 投递监听(watchdog 轮询 mtime 即可)
│   ├── pipeline/
│   │   ├── models.py             # pydantic: RawRecord/Memory/Entity/Edge/Intent/...
│   │   ├── distill.py            # distill_batch(raw_ids) -> DistillResult
│   │   ├── weave.py              # resolve_entities + merge_plan(确定性执行)
│   │   └── prompts.py            # 5 个 prompt 模板(§六)
│   ├── dream/
│   │   ├── runner.py             # dream_run() 编排 a-g 步骤 + DreamReport
│   │   ├── decay.py              # activation 衰断/强化(读 recall_log)
│   │   ├── conflict.py           # 矛盾检测→取代链(损失率检查)
│   │   ├── incubate.py           # Louvain→孵化条件→domains/ 生成(增量更新)
│   │   ├── promote.py            # CORE.md 晋升(三阈值+损失≤25%)
│   │   ├── reflect.py            # 周反思→insights/(derived 不计孵化阈值)
│   │   └── journal.py            # dreams-log/*.md + git 快照(subprocess git)
│   ├── recall/
│   │   ├── query.py              # 查询理解: 时间表达解析+实体链接(无LLM,规则+词典)
│   │   ├── search.py             # 四路召回+RRF+8s预算+熔断+recall_log落盘
│   │   └── answer.py             # 结构化答案组装(时间线/实体卡/来源)
│   └── mcp_server.py             # fastmcp: brain_remember/brain_search/brain_get (M2)
└── tests/
    ├── conftest.py               # 临时库+mock LLM fixture
    ├── test_ingest.py  test_distill.py  test_weave.py
    ├── test_recall.py  test_dream_decay.py  test_incubate.py  ...
```

数据目录（运行时生成，git init）：
```
~/.brainnet/                       # git 仓库
├── brain.sqlite
├── data/{inbox,memories,entities,domains,insights}/...
├── data/CORE.md  data/persona.md
├── data/intents.jsonl
├── dreams-log/YYYY-MM-DD.md
└── config.yaml                    # 从 config.example.yaml 复制
```

## 三、SQLite DDL（schema.sql，实施时直接用）

```sql
PRAGMA journal_mode=WAL;
-- L0 原始记录（真相源在 data/inbox/*.jsonl，此表供去重与关联）
CREATE TABLE IF NOT EXISTS raw_records(
  id TEXT PRIMARY KEY,             -- raw_<hash8>
  content TEXT NOT NULL,
  content_hash TEXT NOT NULL,      -- sha256, 唯一索引去重
  origin TEXT NOT NULL DEFAULT 'self',   -- self|external|derived (ingest 入口打标, LLM 不可写)
  origin_note TEXT,
  recorded_at TEXT NOT NULL,       -- ISO8601 记录时间
  ingested_at TEXT NOT NULL,
  distilled INTEGER DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_raw_hash ON raw_records(content_hash);

-- L1 原子记忆
CREATE TABLE IF NOT EXISTS memories(
  id TEXT PRIMARY KEY,             -- mem_<hash8>
  raw_id TEXT REFERENCES raw_records(id),
  type TEXT NOT NULL,              -- event|fact|opinion|decision|feeling|plan|reference
  origin TEXT NOT NULL,            -- 继承 raw origin; derived=LLM 提炼产物标记
  origin_note TEXT,
  confidence REAL DEFAULT 0.9,
  content TEXT NOT NULL,
  entities TEXT NOT NULL DEFAULT '[]',   -- JSON 数组(实体名)
  happened_at TEXT,                -- 事件发生时间(≠记录时间)
  importance INTEGER DEFAULT 5,    -- 1-10
  emotion TEXT,
  source_ref TEXT,                 -- inbox/2026-08-19.jsonl#L3 钻取指针
  status TEXT DEFAULT 'active',    -- active|superseded|archived
  supersedes TEXT REFERENCES memories(id),
  activation REAL DEFAULT 1.0,
  access_count INTEGER DEFAULT 0,
  last_accessed_at TEXT,
  domain_id TEXT,                  -- 归属领域(孵化后回填)
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mem_status ON memories(status);
CREATE INDEX IF NOT EXISTS idx_mem_happened ON memories(happened_at);
CREATE INDEX IF NOT EXISTS idx_mem_domain ON memories(domain_id);
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
  content_seg TEXT, content='', content_unseg=UNINDEXED);
  -- content_seg=jieba 空格分词列; content_unseg=原文(回显用); rowid 与 memories 对齐

-- L2 实体
CREATE TABLE IF NOT EXISTS entities(
  id TEXT PRIMARY KEY,             -- ent_<slug>
  name TEXT NOT NULL,
  aliases TEXT DEFAULT '[]',       -- JSON
  etype TEXT,                      -- person|org|place|project|concept|thing
  activation REAL DEFAULT 1.0,
  card_path TEXT,                  -- data/entities/<slug>.md
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS entities_fts USING fts5(name_seg TEXT, aliases_seg TEXT);

-- L2 关系边（带时间有效窗口）
CREATE TABLE IF NOT EXISTS edges(
  id TEXT PRIMARY KEY,
  src TEXT NOT NULL REFERENCES entities(id),
  dst TEXT NOT NULL REFERENCES entities(id),
  relation TEXT NOT NULL,          -- 开放集合: 认识|隶属|参与|位于|讨论过|...
  evidence_mem_id TEXT REFERENCES memories(id),
  t_valid TEXT, t_end TEXT,
  weight REAL DEFAULT 1.0,
  created_at TEXT NOT NULL,
  UNIQUE(src, dst, relation, t_valid)
);
CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src); CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst);

CREATE TABLE IF NOT EXISTS memory_entity_links(
  mem_id TEXT REFERENCES memories(id), ent_id TEXT REFERENCES entities(id),
  PRIMARY KEY(mem_id, ent_id));

-- L3 领域
CREATE TABLE IF NOT EXISTS domains(
  id TEXT PRIMARY KEY, slug TEXT UNIQUE NOT NULL, name TEXT,
  status TEXT DEFAULT 'active',    -- active|dormant
  stats TEXT,                      -- JSON: {mem_count, ent_count, cohesion, recall_30d}
  dir_path TEXT, created_at TEXT, last_grown_at TEXT
);

-- 前瞻记忆
CREATE TABLE IF NOT EXISTS intents(
  id TEXT PRIMARY KEY, mem_id TEXT REFERENCES memories(id),
  content TEXT NOT NULL,
  trigger_time TEXT,               -- ISO, 到期经输出通道提醒
  trigger_keywords TEXT,           -- JSON 数组
  expiry TEXT, cooldown_min INTEGER DEFAULT 60,
  fired_count INTEGER DEFAULT 0, last_fired_at TEXT,
  status TEXT DEFAULT 'active'     -- active|fired|expired
);
CREATE INDEX IF NOT EXISTS idx_intents_time ON intents(trigger_time) WHERE status='active';

-- 使用信号（使用驱动晋升的一等公民）
CREATE TABLE IF NOT EXISTS recall_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  query TEXT NOT NULL, query_norm TEXT,   -- 归一化(实体替换后)用于"查询多样性"统计
  hit_mem_ids TEXT,                -- JSON [id...]
  cited_mem_ids TEXT,              -- JSON 被答案引用的子集
  latency_ms INTEGER, degraded TEXT,      -- degraded: none|bm25_only|timeline_only
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recall_created ON recall_log(created_at);

CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  action TEXT NOT NULL,            -- supersede|merge|incubate|promote|archive|...
  detail TEXT, created_at TEXT NOT NULL
);
```

向量索引（sqlite-vec，db.py 中建，K=384 维；换 embedding 模型时须重建）：
```sql
CREATE VIRTUAL TABLE IF NOT EXISTS memories_vec USING vec0(embedding float[384]);
-- rowid 与 memories 对齐
```

## 四、模块接口（关键签名）

```python
# ingest/service.py
def ingest(content: str, origin: str = "self", origin_note: str | None = None,
           occurred_at: str | None = None, source: str = "cli") -> str  # raw_id
    # SHA256 30s 窗口去重 → data/inbox/YYYY-MM-DD.jsonl 追加 + raw_records 入库 → 返回

# pipeline/distill.py
class DistillResult(BaseModel):
    memories: list[Memory]; new_entities: list[EntityDraft]
    edges: list[EdgeDraft]; intents: list[IntentDraft]
def distill_batch(raw_ids: list[str]) -> DistillResult | None
    # 攒批(≥3 或10min); 1次 LLM 调用(见§六 P1); NoopLLM→整条原文一条粗记忆(origin=derived)
    # 产出过 pydantic 校验, 失败重试≤2; L1 写库 + FTS/vec 索引 + memories/*.jsonl 投影

# pipeline/weave.py
class MergePlan(BaseModel):  # LLM 只产出此 JSON, 代码确定性执行
    merges: list[dict]; creates: list[dict]; ignores: list[str]
def weave(result: DistillResult) -> None
    # 别名精确命中→合并; 余弦≥0.85 自动合并; 0.75~0.85 每50个攒一批 LLM 判定
    # 合并=卡片union+wikilink重写+损失率检查(新正文<70%旧→拒绝回退,记 audit)

# recall/search.py
@dataclass
class RecallResult: hits: list[Hit]; degraded: str; latency_ms: int
def recall(query: str, budget_ms: int = 8000, include_history: bool = False) -> RecallResult
    # query.py: 时间表达解析(上个月/上周三→[start,end]) + 实体链接(FTS entities)
    # 四路: BM25 / vec / 图2跳 / 时间过滤; 单路异常跳过; RRF(k=60,w=1,1,0.5)+agreement+0.1
    # 最终分=检索分*0.6+activation*0.25+importance*0.15; recall_log 落盘
    # 熔断: 进程内计数, 连续3次超时→60s内直接 BM25-only

# recall/answer.py
def answer(query: str, limit: int = 12) -> Answer
    # recall → LLM 组装结构化答案(时间线/实体卡/关系路径+每条[来源]); 记忆不足明说
    # NoopLLM→返回纯结构化命中列表(无叙述)

# dream/runner.py
def dream_run(phases: list[str] | None = None) -> DreamReport
    # 编排 decay→conflict→incubate→promote(每周日)→reflect(每周日)→archive→journal
    # 全程 audit_log + dreams-log diff + git commit; --confirm-mode 时破坏性操作 staged 待批

# dream/incubate.py (核心: 自动建库)
def incubate() -> list[Domain]
    # 活跃实体+边→networkx→best_partition; 每社区统计(记忆/实体/内聚度)
    # 门槛: mem≥15 & ent≥8 & cohesion≥0.25 & (recall_log<50条 ? true : 近30天独立query≥5)
    # 过门槛→LLM 生成 domains/<slug>/{README,timeline,entities,map,open-questions}.md
    #   (你的结论 self/derived 与外部观点 external 分节); 回填 domain_id; 已有域增量更新+损失率检查
    # 与已有域重叠>70%的社区跳过; 长期无增长→dormant

# dream/decay.py
def decay_and_reinforce() -> int
    # activation = 0.4 + 0.2*log10(1+access_count) + 0.1*(importance/10)
    #              - 0.15*sqrt(days_since_access)   → clamp [0.05, 1.5]
    # recall_log 强化: 被命中 access_count+1, 被引用 activation+0.05(周聚合, 防刷)
    # 30天未访问 activation*=0.9(下限0.05); <0.2 → archived(FTS 仍可命中)

# mcp_server.py (M2, fastmcp)
# 工具: brain_remember(text, origin?) / brain_search(query) →紧凑索引(~80 tok/条)
#       brain_get(mem_ids) →全量; brain_ask(question) →结构化答案
```

## 五、Prompt 规范（pipeline/prompts.py，5 个）

| id | 用途 | 输出 JSON | 模型档 | 降级 |
|---|---|---|---|---|
| P1 distill | 批量原始记录→原子记忆+实体+边+intent+时间锚点解析+重要性 | `{memories[], entities[], edges[], intents[]}` 严格 schema | mini | NoopLLM：整条原文粗记忆 |
| P2 entity-judge | 疑难实体对(0.75~0.85)批量判定合并 | `{verdicts:[{pair, merge:bool, reason}]}` | mini | 不合并(保守) |
| P3 conflict | 同实体相似记忆对批量判矛盾 | `{pairs:[{a,b,conflict,reason,transform?}]}` 非冲突白名单门 | 中档 | 不取代(保守) |
| P4 answer | 命中记忆→结构化中文答案(时间线/实体卡/来源/不足声明星) | markdown(非JSON) | 中档 | 无LLM→纯命中列表 |
| P5 incubate | 社区素材→领域 README/timeline/open-questions | `{readme, timeline, open_questions}` | 强档 | 不孵化(下轮再试) |

P1 反模式清单（写入 system）：一时情绪不固化为永久事实；猜测/传闻降 confidence；他人观点 origin=external+来源人；琐碎内容宁缺毋滥；时间相对词必须解析为绝对日期（相对 recorded_at）。

## 六、分期实施（P0→P5，每期有机器可验的验收）

| 期 | 内容 | 验收命令与预期 |
|---|---|---|
| **P0 骨架**(0.5天) | uv init、config/db/schema、inbox 写入、CLI add、`brain status` | `brain add "测试"` → `~/.brainnet/data/inbox/` 出现当日 JSONL，重复内容 30s 内去重 |
| **P1 记得住**(1天) | distill(P1)+Noop 降级、FTS+vec 索引、recall(BM25+vec+RRF)+answer(P4)、recall_log | 灌 20 条中文生活记录 → `brain ask "我提到过什么关于X的事"` 带来源回答；无 key 时 BM25-only 仍可用 |
| **P2 织成网**(1天) | weave(消解+MergePlan)、edges、图2跳检索、时间解析查询、intents(trigger_time)、fastmcp server | `brain ask "张力是谁"` 出实体卡+关系；"上周三"正确解析为绝对日期；`下周三提醒我…` 到期 macOS notification；zcode 经 MCP 可 brain_search |
| **P3 会思考**(1.5天) | dream 全套：decay/conflict/incubate(含冷启动)/promote(周日)/reflect/journal/git 快照 | 对某主题灌 30 条+自然查询 → `data/domains/` 长出知识库(README/时间线/图)；输入矛盾对→旧记忆 superseded 且 `--include-history` 可查；dreams-log 有 diff；git log 有快照 |
| **P4 随处可用**(1天) | iOS 快捷指令→本地 HTTP、~/Inbox watcher、Obsidian 兼容导出核验(`brain export --obsidian`)、persona.md 手写注入 | 手机快捷指令发一条→回家 `brain ask` 能召回；Obsidian 打开导出目录见图谱视图 |
| **P5 可选扩展** | OpenClaw memory 插件 / Hermes MemoryProvider 适配器、本地 embedding、web viewer | 按需启动，不阻塞主线 |

关键测试（tests/，随实施 TDD）：FTS 中文检索（含引号坑回归）、去重、RRF 数学、时间解析（"上周三/上个月/昨天下午"）、消解合并损失率检查、取代链完整性、孵化冷启动分支、降级链（no key→BM25-only）。

## 七、配置样例（config.example.yaml）

```yaml
data_dir: ~/.brainnet
llm:
  base_url: https://open.bigmodel.cn/api/paas/v4   # OpenAI 兼容; env: BRAINNET_LLM_BASE_URL
  api_key: env:BRAINNET_LLM_API_KEY                 # 无 key → NoopLLM 降级
  model_distill: glm-4-flash                        # mini 档
  model_main: glm-4-air                              # 中档(P3/P4)
  model_strong: glm-4-plus                           # 强档(P5 孵化)
embedding:
  provider: openai_compatible                        # none → BM25-only
  model: embedding-3
  dim: 384                                           # 换模型必须重建 vec 表
ingest: {batch_min: 3, idle_seconds: 600}
recall: {budget_ms: 8000, score: {retrieval: 0.6, activation: 0.25, importance: 0.15}}
dream: {cron: "0 3 * * *", confirm_mode: false, archive_threshold: 0.2,
        incubate: {min_mem: 15, min_ent: 8, min_cohesion: 0.25, warmup_recall_logs: 50}}
notify: macos                                        # P2 intents 提醒通道
```

## 八、风险已对冲项（速查）

LLM 提炼不稳→schema 校验+重试+Noop 降级；中文检索→jieba 引号规范已验证；隐私→全本地+可配 Ollama(base_url 指本地)；膨胀→activation+冷归档+写入门槛；dream 失控→append-only+损失率检查+git 快照+dreams-log；孵化误触发→冷启动策略+重叠去重+dormant；无网络/key→BM25-only 不崩；多设备→`~/.brainnet` 即 git 仓库 push/pull。
