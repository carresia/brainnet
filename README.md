# brainnet —— 个人第二大脑记忆引擎

随手记录 → 像人脑一样异步消化成原子记忆 → 织成带时间维度的知识网 → 每晚"做梦"巩固（衰减/去矛盾/主题聚类）→ 知识密集处**自动孵化领域知识库** → 提问时以时间线/实体卡/关系路径结构化作答，每条可溯源到原始记录。

设计文档见 `../人脑Agent-总体方案.md`（v2 架构）与 `../brainnet-实施蓝图.md`（v3 工程）。本文含**完整记忆框架全景**（§1–§12）。

---

# 第一部分：记忆框架全景

## 1. 总架构图

```
╔═══════════════════ 输入端（五通道 · 全部即时 · 零 LLM）═══════════════════╗
║  CLI brain add          HTTP POST /ingest（iOS 快捷指令）                 ║
║  ~/Inbox 文件夹投递(fwd_ 前缀=external)    MCP brain_remember             ║
║  serve 内部定时器（每 60s 检查攒批）                                       ║
╚═════════════════════════════════════════════════════════════════════════╝
      │ ① SHA256 内容去重（30s 窗口）
      │ ② origin 打标 self|external —— 由入口通道确定性决定，LLM 不可写
      │ ③ 双时间戳 recorded_at(事件发生) / ingested_at(系统接收)
      ▼
┌─ L0 原始层【感觉缓冲 · 不可变真相源】─────────────────────────────────────┐
│  文件: data/inbox/YYYY-MM-DD.jsonl（append-only，行号=钻取指针）        │
│  表:   raw_records（content_hash/origin/双时间戳/source_ref/distilled）  │
└──────────────────────────────────────────────────────────────────────────┘
      │ 攒批触发：≥3 条 或 最老一条空闲 10 分钟 或 --now 或 serve 定时
      ▼
┌─ distill 提炼【编码：1 次 LLM 调用，mini 档】────────────────────────────┐
│  输入: 编号原始记录 + recorded_at（供"上周三"→绝对日期解析）            │
│  P1 prompt → JSON Schema 校验 → 失败把错误信息附回重试≤2 → 仍败则降级   │
│  降级(无 key): 每条原文整条存为粗记忆(type=reference)，一字不丢          │
│  产出: 原子记忆[] + 实体草稿[] + 关系边草稿[] + 前瞻意图[]               │
│  纪律: origin 强制继承 raw.origin；raw_no 越界的记忆丢弃(防幻觉归属)     │
└──────────────────────────────────────────────────────────────────────────┘
      ▼
┌─ weave 织网【实体消解三层 · 便宜先行】───────────────────────────────────┐
│  ① 别名精确匹配: normalize(去空格/casefold) 后与 name/aliases 全等 → 复用│
│  ② 向量自动合并: 实体名 embedding vs 现有实体 emb(SQLite BLOB,384维)    │
│     余弦 ≥0.85 → 合并 + 新名并入别名（确定性执行，无 LLM）               │
│  ③ 疑难判定: 0.75~0.85 → 攒批 P2 LLM 判定(mini 档) → merge 或保守新建    │
│  同时: 记忆 content 的 embedding 归一化后写 memories_vec（检索用）       │
└──────────────────────────────────────────────────────────────────────────┘
      ▼
┌─ L1 情景层【海马体 · 原子记忆 = 最小检索单元】───────────────────────────┐
│  表: memories  索引: memories_fts(CJK bigram) + memories_vec(vec0 384维) │
│  投影: data/memories/YYYY/MM.jsonl   关联: memory_entity_links           │
│  字段: type(event|fact|opinion|decision|feeling|plan|reference)          │
│        origin(self|external|derived) confidence(猜测降级) importance 1-10│
│        happened_at(发生≠记录) emotion activation status supersedes      │
│        status: active → superseded(被取代) / archived(低激活归档)        │
└──────────────────────────────────────────────────────────────────────────┘
┌─ L2 语义层【新皮层 · 知识网】────────────────────────────────────────────┐
│  表: entities(name/aliases/etype/emb/activation) + edges + MEL          │
│  边: (src, 关系, dst) + evidence_mem_uid(哪条记忆证明) + t_valid/t_end   │
│      (时间有效窗口 → 支持"以前在A公司、现在在B公司")                     │
│  卡片: data/entities/<uid>.md（frontmatter + wikilink，Obsidian 兼容）   │
└──────────────────────────────────────────────────────────────────────────┘
      │  每晚 03:00 自动（或 brain dream --now）
      ▼
┌─ dream 睡眠巩固【记忆的整理与淘汰】──────────────────────────────────────┐
│ a.decay   activation = 0.4 + 0.35·log10(1+access_count)                 │
│                  + 0.1·(importance/10) − 0.15·√(距上次访问天数)          │
│           <0.2 → archived（移出热排序，全文检索仍可命中=「想不起但认得」）│
│ b.conflict 候选: 同一实体下 内容向量余弦∈[0.55,0.92] 的记忆对            │
│           → P3 LLM 判定(main 档，非冲突白名单门)                         │
│           conflict=true → 旧.status=superseded + 新.supersedes=旧uid    │
│                          ★ append-only：永不物理删除，--history 可查旧认知│
│           temporal=true(时间演进) → 仅记 audit 提示，不动数据            │
│           confirm_mode → 写 pending JSON，brain dream --approve 后生效   │
│ c.incubate 领域孵化 → 产出 L3（见 §7）                                   │
│ d.promote(周日) 使用驱动晋升: 近30天被检索≥3次 且 ≥3种不同问法 且         │
│           activation≥0.8 且 origin∈{self,derived} → LLM 合并进 CORE/     │
│           persona（字符预算 2000/1500；旧条目损失≤25% 否则回退追加）      │
│ e.reflect(周日) 近7天按实体共现聚类 → 洞察写 insights/YYYY-MM.md         │
│           ★只写文件不入库为记忆（防"反思反思"反馈环）                     │
│ f.journal  全程 dreams-log/*.md（人可读 diff 审查面，永不注入）          │
│           + git commit 快照（任意一次 dream 可回滚）                     │
└──────────────────────────────────────────────────────────────────────────┘
      ▼
┌─ L3 领域层【专长 · 自动孵化的知识库】────────────────────────────────────┐
│  data/domains/<slug>/                                                   │
│    README.md        LLM 综述（强档）：这个领域是什么/核心认识/演进脉络     │
│                     —— 严格分节「## 我的认识(self/derived)」与            │
│                     「## 外部观点(external，注明来源人)」                  │
│    timeline.md      确定性：社区记忆按时间排列（代码生成，永远最新）      │
│    entities.md      确定性：实体索引（按激活值排序）                      │
│    map.md           确定性：Mermaid 关系图（top-40 实体）                │
│    open-questions.md LLM：知识空白与值得追问的问题                       │
│  表: domains(stats/ent_set/status: active|dormant)                      │
│  ★ 源记忆不搬移不删除，只回填 memories.domain_uid —— L3 是 L1/L2 的      │
│    「编译视图」，不是另一份拷贝；域长期无增长 → dormant                   │
└──────────────────────────────────────────────────────────────────────────┘
┌─ 常驻核心层【自我概念】CORE.md + persona.md ─────────────────────────────┐
│  每次 ask 先注入（预算内）；只能由 promote 通道写入（使用信号过门槛）     │
└──────────────────────────────────────────────────────────────────────────┘
┌─ 前瞻记忆 intents【记得去做事】──────────────────────────────────────────┐
│  distill 的 plan 类记忆 → trigger_time(到期提醒) / trigger_keywords(命中 │
│  新记录即提醒，cooldown 防重复) / expiry 自动失效                        │
└──────────────────────────────────────────────────────────────────────────┘

  ═════════════════════ 回忆路径 recall ═════════════════════
  问题 → 常驻层先在场(CORE/persona) → 时间表达解析(12种中文模式→时间窗)
       → 实体链接(问题中的名字命中实体表)
       → 四路并行召回: ①bigram BM25 ②向量KNN ③实体图2跳邻域 ④时间窗过滤
         (单路失败即跳过该路；时间窗过滤后为空→放宽并标记 degraded)
       → 加权 RRF(k=60: bm25=1.0, vec=1.0, graph=0.5, time=0.3)
         + agreement bonus(多路同时命中 +0.05/路)
       → 最终分 = 0.6·检索分 + 0.25·(activation/1.5) + 0.15·(importance/10)
         ★ 遗忘参与回忆：久未使用的记忆自然沉底
       → superseded 默认排除(--include-history 可查被推翻的旧认知)
       → P4 LLM 组装结构化答案(时间线/实体卡/每条 [mem_xxx] 来源标注；
         记忆不足时明说"我只记得这些"，禁止编造) → 无 LLM 则纯命中列表
       → 命中写 recall_log(query/命中/被引用) → 反哺 decay 强化、
         promote 晋升、incubate 使用门槛 ★ 使用驱动闭环
       → 预算纪律: 8s 软预算逐路检查；连续 3 次超时熔断 60s(BM25-only)；
         全失败退化为时间线直读 —— 记忆系统故障绝不阻塞问答
```

## 2. 输入端：谁往里写、怎么写

### 2.1 先搞清楚：`brain` 命令是什么

表里的 CLI 命令（`brain add` / `brain ask` / `brain serve` …）**是本项目自带的命令行工具**——由 `brainnet/ingest/cli.py`（typer 框架）实现，入口在 `pyproject.toml` 的 `[project.scripts] brain = "brainnet.ingest.cli:app"`。它不是系统命令，需要以下两种方式之一启用：

```bash
# 方式 A（推荐，零污染）：在项目目录内用 uv 代理运行，所有命令加 uv run 前缀
cd /Users/zhengshan/project/ai/memory-dir/brainnet    # 本项目路径
uv sync --all-extras                                  # 首次：装依赖并注册 brain 命令
uv run brain add "随手记一条"                          # 之后这样用
uv run brain serve                                    # 起服务（HTTP/页面/定时任务）

# 方式 B（任意目录直接用 brain）：全局安装一次（已实测；extras 必须用 PEP 508 语法附在路径后）
uv tool install --editable "/Users/zhengshan/project/ai/memory-dir/brainnet[server,mcp]"
brain add "随手记一条"                                 # 之后在任意目录可直接 brain xxx
# 更新代码后无需重装（editable）；卸载：uv tool uninstall brainnet
```

本文档为简洁一律写 `brain xxx`；用方式 A 时请自行脑补 `uv run ` 前缀。

### 2.2 五个输入通道

| 通道 | 命令/接口 | origin 默认 | 怎么启动 / 用在哪 |
|---|---|---|---|
| CLI | `brain add "..." [--origin external --note 来源]` | self | §2.1 两种方式任一；`--at` 可补事件发生时间 |
| HTTP | `POST 127.0.0.1:8765/ingest` | 参数指定 | 先 `brain serve` 常驻；curl 示例与手机（iOS 快捷指令）完整配置步骤见 §2.3 |
| 文件夹 | `brain watch` | self；`fwd_` 前缀=external | 单独起 `brain watch`；`fwd_` 前缀的含义与完整说明见 §2.3 |
| MCP | 工具 `brain_remember(text, origin?)` | self | `fastmcp run brainnet/mcp_server.py` 启动，配置到 zcode/Claude Code 等 agent 宿主后，宿主里直接调用（宿主怎么配 MCP 见各自文档） |
| 定时器 | serve 内置 APScheduler | — | 不是输入口；它具体跑哪些任务、"3 小时后提醒我"是否真的会响、以什么形式提醒——见 §2.4 |

### 2.3 通道操作详解

#### HTTP：curl 与手机记录

本机 curl（serve 跑着即可）：

```bash
curl -X POST 127.0.0.1:8765/ingest \
  -H 'Content-Type: application/json' \
  -d '{"content": "和张三聊了记忆系统的设计", "origin": "self"}'
# 返回 {"ok":true,"uid":"raw_xxx","keyword_intents_fired":[]}
# 可选字段：origin("self"|"external")、origin_note("转自李四微信")、occurred_at("2026-08-12T14:00:00")
```

**用 iPhone 随手记**（iOS 快捷指令 → 你 Mac 上的 brain，照做即可）：

1. **同一 Wi-Fi**：iPhone 和 Mac 连同一个 Wi-Fi。
2. **查 Mac 的局域网 IP**：Mac 终端跑 `ipconfig getifaddr en0`，得到类似 `192.168.1.5`。
3. **让 serve 接受局域网访问**（默认只听本机 127.0.0.1，手机连不上）：
   ```bash
   uv run brain config set server.host 0.0.0.0    # 监听所有网卡
   uv run brain serve                               # 重启服务
   ```
   首次启动 macOS 会弹防火墙询问，点「允许」。⚠️ 服务无鉴权，**只在自己家的 Wi-Fi 这么用**；离开家前改回 `server.host 127.0.0.1`。
4. **建快捷指令**（iPhone「快捷指令」App → 右上角 ＋ 新建）：
   - 添加动作 → 搜「获取 URL 内容」（Get Contents of URL）
   - URL 填 `http://192.168.1.5:8765/ingest`（换成你的 IP）
   - 展开该动作的「显示更多」：方法选 **POST**，请求体选 **JSON**，添加字段 `content`，值点右侧的**变量图标**选「快捷指令输入」
   - 点顶部 ⓘ → 打开「在共享表单中显示」→ 命名如「记到大脑」→ 完成
5. **使用**：任何 App 里选中文本 → 分享 → 「记到大脑」→ 文本就进了 Mac 上的大脑（Mac 需开机且 serve 在跑）。

#### 文件夹投递：`fwd_` 前缀是什么意思

文件投递没有命令行参数可传，**文件名就是元数据**：

```
~/Inbox/
  周会纪要.md          ← 你自己写的内容          → origin=self（你的想法）
  fwd_李四推荐的文章.md  ← fwd = forwarded（转发）  → origin=external（别人的观点）
```

为什么要区分：origin=external 的内容**永远进不了你的自我认知层**（persona/CORE），领域综述里会被标为「外部观点」并注明来源（机制见第一部分 §12 Provenance）。所以：自己写的笔记正常命名；从微信/网页复制来的别人观点，文件名加 `fwd_` 前缀。

完整生命周期：启动 `uv run brain watch`（与 serve 是两个独立进程，需再开一个终端）→ 每 15 秒扫描一次 `~/Inbox`（目录可在 config.yaml 的 `watch.inbox_dir` 改）→ 发现新的 `.md`/`.txt` → 读全文入库 → 文件移入 `~/Inbox/processed/` 留档。同内容有 30 秒去重保护。

### 2.4 定时器：它到底跑什么、"提醒我"真的会响吗

serve 启动时注册了三个 APScheduler 任务（`server/http_api.py`）：

| 任务 | 频率 | 作用 |
|---|---|---|
| 攒批提炼 | 每 60 秒 | 检查待提炼记录是否攒够（≥3 条或闲置 10 分钟），够则触发 distill |
| **意图检查** | 每 60 秒 | 扫描 intents 表：`trigger_time` 到期 → **macOS 系统通知**（右上角横幅，进通知中心）→ 标记 fired |
| 夜间 dream | 每日 03:00 | 巩固：衰减/矛盾取代/领域孵化（周日加晋升与反思） |

**"3 小时后提醒我写工作总结"的完整链路与前提**：

```bash
uv run brain add "3小时后提醒我写今天的工作总结"
uv run brain distill --now    # LLM 识别为 plan 类型 → 生成 intent，trigger_time=现在+3h（绝对时间）
                               # 到点后（serve 在跑）→ Mac 右上角弹出系统通知
```

三个前提，缺一不响（诚实清单）：
1. **LLM 已配置**——提醒时间由 LLM 从你的自然语言里解析（"3 小时后" → 绝对时间戳）。降级模式（无 key）下这句话只是一条普通记忆，**不会**生成提醒；
2. **serve 常驻在跑**——到点检查由 serve 的每分钟任务执行；serve 没跑的期间到期的提醒，会在下次 `brain serve` 启动或 `brain status` 时补发（惰性检查）；
3. **Mac 未深度睡眠**——合盖睡眠期间通知会推迟到唤醒后弹出。手机上收不到（通知只发在 Mac 本机）。

提醒的另一种形态：关键词触发（不用等时间）。例如记录"下次提到『发布会』时提醒我看排练视频"——任何人（包括你自己）之后往 brain 里记的内容命中关键词，会立刻弹通知（60 分钟冷却防重复）。

### 2.5 ingest 收到一条记录后做的三件事

全部确定性、零 LLM、毫秒返回：SHA256 去重（30 秒窗口内同内容直接返回已有 uid）、origin 打标（**存在 LLM 写不到的表列里，防伪造——转发进来的他人观点永远进不了你的自我认知层**）、双时间戳（"上个月发生的事"与"上个月才想起记下来"是两回事，检索按发生时间优先）。

## 3. 提炼 distill：从哪里提取、Prompt 长什么样

**提取源**：`raw_records` 中 `distilled=0` 的记录（即 L0 的镜像表；真相原文永远在 `data/inbox/*.jsonl`）。**触发**：攒满 3 条 / 最老一条空闲 10 分钟 / 手动 `--now` / serve 定时。

**相似性在哪里发生**：distill 本身不做相似计算——它做的是**语义结构化**；相似性发生在两个地方：①weave 的实体消解（实体名向量，见 §4）；②dream 的矛盾检测（记忆内容向量，见 §5）。

**P1 prompt（`pipeline/prompts.py` 真实节选）**：

```
你是一个严谨的个人记忆提炼器。你的任务：把用户发来的若干条原始记录提炼成结构化的原子记忆。

规则（必须遵守）：
1. 宁缺毋滥：无信息量、纯寒暄、琐碎到将来绝不会查询的内容，不要产出记忆。
2. 原子化：一条记忆只讲一件事，独立完整，脱离上下文也能读懂。
3. 时间锚点：把"上周三/昨天下午"等相对时间解析为绝对时间（基于记录的 recorded_at
   推算）；happened_at 是事件发生时间，不是记录时间。
4. 重要性 importance 1-10：影响人生方向的决策=8-10；重要事实/人物关系=6-7；一般=4-5。
5. 反模式（禁止）：
   - 一时情绪/气话不得固化为永久事实（可记 feeling，但事实性内容 confidence 降到 0.5 以下）；
   - 猜测、传闻必须降 confidence（≤0.6），不许写成断言；
   - 引用他人观点时必须保留"某人认为"的归属表述；
   - 不虚构记录中不存在的细节。
6. entities：涉及的人名/组织/地点/项目/概念（专有名词优先）。
7. plan 类型必须带 intent：trigger_time 和/或 trigger_keywords。
8. 你无权设置 origin 字段（由系统管理）。

只输出一个 JSON 对象：
{"memories":[{"raw_no":1,"type":"event","confidence":0.9,"content":"...",
  "entities":["张力"],"happened_at":"2026-08-12T14:00:00","importance":7,...}],
 "entities":[{"name":"张力","aliases":["老张"],"etype":"person"}],
 "edges":[{"src":"张力","dst":"杭州","relation":"位于","t_valid":null}]}
```

一次调用处理一批记录（省 token），输出过 pydantic Schema 校验，失败把校验错误附回重试（≤2 次），仍失败 → 整批降级为粗记忆 + audit 记录。

## 4. 消解 weave：怎样判断"两个名字是同一个实体"

```
新实体名 "老张"
   │
   ├─① 别名精确匹配: entities 表 name/aliases 归一化全等 ────命中→ 复用 uid
   │                                                            └ 未命中
   ├─② 向量自动合并: 名字(+别名)文本 embedding（384 维，存 SQLite BLOB）
   │     与全部现有实体 emb 算余弦 ──── ≥0.85 → 合并：新名并入 aliases
   │                                              （确定性代码执行，无 LLM）
   │                              └ 0.75~0.85 ──┐
   ├─③ 疑难判定（攒批 50 个一次调用，mini 档）:                  │
   │     P2: "你是实体消解判定器…同一人/组织/项目的不同称呼 →     ▼
   │     merge=true；仅相似但不同 → false；拿不准 → false（保守）。
   │     只输出 JSON：{"verdicts":[{"new_name":..,"existing_name":..,
   │     "merge":true,"reason":..}]}" → merge 则并入，否则新建
   └─ 全部 <0.75 → 新建实体 + 生成 Markdown 卡片 + FTS 索引
```

被合并实体行会删除，但其名字与别名全部并入保留实体的 `aliases`（卡片、索引同步重写）——**信息零损失**。

## 5. 整合 conflict：原有记忆删除还是保留？

**保留，永远保留（append-only）**。这是本系统最重要的不变量：

```
矛盾对: "张三在腾讯工作"(旧)  vs  "张三已离职去字节"(新)
  │ 同一实体 + 内容向量余弦∈[0.55,0.92] → 候选
  ▼
P3 LLM 判定(main 档)，带非冲突白名单:
  - 互为补充(各说一方面)         → conflict=false
  - 不同时间的独立事件            → conflict=false
  - 一条观点一条事实              → conflict=false
  - 同一事实主体前后矛盾          → conflict=true
  - b 明显是 a 的时间演进/状态更新 → temporal=true(不取代)
  ▼
conflict=true 时:
  旧记忆: status='superseded'  ← 行还在、FTS/vec 索引还在，只是默认不进检索
  新记忆: supersedes=旧uid      ← 取代链指针
  audit_log 记录原因; confirm_mode 下写 pending 待人工 --approve
查询: brain ask "张三工作"          → 只见新认知
      brain ask "张三工作" --history → 连"被推翻的旧认知"一起返回（可查认知演变史）
```

为什么这么做：记忆演化必须可审计、可回滚；物理删除会让"我曾经以为…"永远消失，而人脑恰恰保留这种痕迹（"我记得他跟我说过在腾讯，后来才知道早离职了"）。

**整合后的记忆放哪里**：不搬家。L1 记忆永远在 `memories` 表；整合只是改状态（status/supersedes）和重算激活值。领域整合（L3）同样只回填 `domain_uid` 关联，不复制内容。

## 6. 分层总表：为什么分这么多层，每层干什么

| 层 | 人脑类比 | 职责（为什么需要它） | 存储（真相源文件 + 派生索引） |
|---|---|---|---|
| **L0 原始** | 感觉缓冲 | 不可变证据层。一切上层结构的出处；LLM 提错了可以重来 | `data/inbox/YYYY-MM-DD.jsonl` + `raw_records` |
| **L1 情景** | 海马体 | 原子记忆=最小检索单元。每条独立完整，自带全文/向量索引 | `memories` + `memories_fts` + `memories_vec` + `data/memories/YYYY/MM.jsonl` |
| **L2 语义** | 新皮层 | 跨记忆的概念网络。回答"张三是谁、和我们什么关系"这类关联问题 | `entities`/`edges`/MEL + `data/entities/*.md` |
| **L3 领域** | 专长 | 某块知识足够丰富后凝结成的独立知识库（自动孵化，见 §7） | `data/domains/<slug>/*.md` + `domains` |
| **常驻核心** | 自我概念 | "我是谁/长期关注什么"不靠检索碰运气，每次交互在场 | `CORE.md` + `persona.md`（预算内，仅晋升通道可写） |
| **前瞻** | 前瞻记忆 | "记得去做事"：时间/关键词触发 + 过期失效 | `intents` 表 |
| **元认知** | 元记忆 | 审查与反思：dreams-log（人看）、insights（周反思）、recall_log（使用信号）、audit_log | 对应文件与表，**永不注入上下文** |

**为什么这样分**：按"离上下文的距离 + 抽象层级"切——L0 存证据、L1 存事件、L2 存概念、L3 存领域综合、核心层存自我。上层全是从下层推导出来的（每条都可钻取回原文），所以除了 L0/L1 全部是可重建的派生结构；这保证了任何一步 LLM 出错，损害都是局部的、可重放的。

## 7. 知识库（L3）：某块记忆很丰富时怎样自动搭建

**孵化流程（dream.incubate）**：

```
活跃记忆的证据边 + 同一记忆内实体共现边
        ▼
   实体关系图（networkx）
        ▼
   Louvain 社区检测 → 若干候选社区
        ▼
   每个社区过四重门槛：
   ① 记忆数 ≥15   ② 实体数 ≥8   ③ 内聚度(内部边密度) ≥0.25
   ④ 使用信号：近 30 天被 ≥5 个不同查询命中过
      （冷启动豁免：recall_log 总量 <50 条时只看密度——新库期光写得多也该长出库，
        但过了冷启动，"光写得多"不再够，还要"被反复问起"——防自信垃圾成域）
        ▼
   与已有域实体集 Jaccard >0.7 ？
   ├─ 否 → 孵化新域: 确定性文件(timeline/entities/map, 纯代码) + LLM(强档)生成
   │        README 综述与 open-questions；回填 memories.domain_uid
   └─ 是 → 增量更新已有域: 确定性文件重生成；README 由 LLM 融合旧版+新素材重写，
            新长度 < 旧版 70% 视为丢内容 → 拒绝并保留旧版（损失率检查）
```

**知识库是记忆分层的一部分吗**：是——它是 L3，且**不是拷贝而是编译视图**。领域库不拥有数据：`timeline.md` 里的每一行都带着 `[mem_xxx]` 指回 L1 记忆，记忆又经 `source_ref` 指回 L0 原文。域长期无新记忆 → `dormant`（休眠不删除）。

**知识库放在哪里**：`~/.brainnet/data/domains/<领域名>/`（Markdown 文件，人可直接读、Obsidian 可直接打开），元数据在 `domains` 表。

**知识库怎样切片？——不切片，因为切片发生在更早的地方**：

> 传统 RAG 把文档切块（chunk）再向量化，是"**查询时才切**"的思路。brainnet 反其道：distill 在**写入时**就把记录语义切成了原子记忆——每条原子记忆本身就是最小检索单元，天然带 FTS 行和 384 维向量。L3 领域库是给人看的结构化视图（综述/时间线/图谱），不做向量切片、不进检索索引；检索永远命中 L1 记忆，再经 `domain_uid` 归属到领域。
> 好处：没有"chunk 边界切断语义"问题；每条命中都是一句完整的话；溯源链是确定的（chunk → 原文段落 的模糊映射不存在，只有 记忆 → 原文行号）。

## 8. 记忆的完整生命周期（状态机）

```
raw_records:  入库 ──distill──▶ distilled=1（永不回头，除手动重放）
memories:     active ──activation<0.2──▶ archived（仍可全文搜到，热排序沉底）
              active ──矛盾取代──▶ superseded（默认不可见，--history 可查）
              （三种状态都不物理删除；git 快照另有一层全量可回滚）
entities:     新建 ──消解合并──▶ 并入保留者（名字进 aliases，零损失）
domains:      active ──长期无增长──▶ dormant（休眠，可再激活）
intents:      active ──trigger_time 到期──▶ fired（通知）
              active ──expiry 过期──▶ expired
```

## 9. 溯源链：每条答案都能查到原始出处

```
回答中的 [mem_a1b2c3d4]
  → memories 表该行（content/origin/confidence/happened_at）
    → source_ref = "inbox/2026-08-12.jsonl#L14"  ← 打开文件第 14 行即你的原文
  关系结论 → edges.evidence_mem_uid → 证明这条边的记忆
  取代结论 → supersedes 指针 → 被取代的旧认知（认知演变史）
  领域综述 → timeline.md 的 [mem_xxx] → 同上回到原文
```

## 10. 使用驱动：记忆因"被证明有用"而变强

每次 recall 落盘 `recall_log`（查询、命中、被答案引用），它是三个机制的共同输入：

| 机制 | 用法 |
|---|---|
| decay 强化 | 被命中 access_count+1、被引用 activation+0.05（周聚合防刷） |
| promote 晋升 CORE | 近 30 天命中 ≥3 次、≥3 种问法、激活达标 |
| incubate 领域门槛 | 近 30 天被 ≥5 个不同查询问起（过了冷启动后） |

写入时 LLM 一次打分的 importance 只是初值；**长期权重由真实使用决定**。

## 11. 检索为什么是四路 + RRF

- **bigram BM25**：中文精确匹配（人名/专名），永远在线；
- **向量 KNN**：换说法的语义匹配（"跑步"≈“马拉松训练"）；
- **实体图 2 跳**：问"张力"能带出他参与的项目、项目相关的人——扁平检索做不到的关联推理；
- **时间窗**："上个月/上周三"过滤。
- 四路分数不可比 → RRF 只用名次融合（k=60），再加 agreement bonus（多路同时命中互相印证）；最终分混入 activation（遗忘参与回忆）。任一路失败跳过、超时熔断、全失败退化为时间线直读。

## 12. 安全、隐私与多设备

- 全本地：`~/.brainnet/` 即 git 仓库（多设备 push/pull 同步；dream 每晚自动 commit，任何巩固可回滚）。
- LLM 端点可配任意 OpenAI 兼容服务（含本地 Ollama 完全离线）。
- Provenance 结构性隔离：external 内容进不了 CORE/persona；领域综述中"外部观点"独立成节并注明来源人。
- distill/消解/矛盾判定全链路 JSON Schema 校验 + LLM 最小授权（只出数据，不执行写操作）。

---

# 第二部分：使用手册

## 快速开始

### 0. 前置条件（一次性的环境准备）

| 工具 | 必需吗 | 安装 | 说明 |
|---|---|---|---|
| **uv** | 必需 | `curl -LsSf https://astral.sh/uv/install.sh \| sh` | Python 包管理器（替代 pip/venv/pip-tools 三件套） |
| Python ≥3.12 | 必需 | 通常 Mac 已有；没有也不用手动装 | **uv 可以自动下载管理 Python**：`uv sync` 发现没有合适版本会自己拉一个 |
| Node + npm | 可选 | [nodejs.org](https://nodejs.org) 或 `brew install node` | 只在想用 Brain Map 可视化页面时需要（构建前端 `web/`）；纯 CLI 用法不需要 |
| Ollama | 可选 | [ollama.com](https://ollama.com) | 只在想完全免费离线跑本地模型时需要（FAQ Q2 场景 C） |

**要不要手动建虚拟环境？不要。** `uv sync` 会在项目目录下**自动创建独立的 `.venv/`**（与系统 Python 和其他项目完全隔离，删掉即卸载）并把依赖锁进 `uv.lock`——这正是用 uv 的原因，保持环境干净这件事它替你做了。你不需要执行任何 `python -m venv` / `activate` 之类的操作，`uv run` 会自动用这个环境。

### 1. 安装与验证

```bash
cd /Users/zhengshan/project/ai/memory-dir/brainnet   # 本项目路径
uv sync --all-extras          # 安装依赖（首次会自动创建 .venv，见上面"前置条件"）
uv run pytest tests/ -q       # 47 项测试全绿即安装成功

# 配置（可选；无配置也能跑，走降级路径）
mkdir -p ~/.brainnet && cp config.example.yaml ~/.brainnet/config.yaml
export BRAINNET_LLM_API_KEY=sk-xxx    # OpenAI 兼容 key（如智谱）；不配则降级模式

# 日常使用（brain 命令的安装方式见第一部分 §2.1；下面以 uv run 前缀为例）
uv run brain add "和张三在杭州聊了记忆系统，他认为知识网比向量库更符合人类检索习惯"
uv run brain add "转发的观点：..." --origin external --note "转自张三微信"
uv run brain add "下周三提醒我给张三发方案"          # plan 类自动生成定时提醒
uv run brain distill --now                          # 立即提炼（否则攒批自动）
uv run brain ask "上个月和张三聊了什么？"             # 时间线/实体卡/来源结构化回答
uv run brain ask "张三是谁？我们什么关系？"           # 实体卡 + 图 2 跳关联
uv run brain dream --now                            # 手动巩固（默认每日 03:00 自动）
uv run brain status                                 # 总览 + 到期提醒
uv run brain export -o ~/MyBrain                    # 导出 Obsidian vault
```

**降级模式**（不配 key）：ingest/检索/时间线/衰减归档/git 快照照常工作；distill 退化为原文粗记忆（不织网）、检索 BM25-only、矛盾检测与晋升跳过——"记得住、查得到、不丢数据、不崩溃"的最小闭环。各功能的具体降级行为与恢复方法见下方 **FAQ Q1 / Q7**。

## 接入方式

- **CLI**：如上。
- **Brain Map 可视化**（`web/`，React + ECharts）：`cd web && npm install && npm run build` 后，`brain serve` 打开 `http://127.0.0.1:8765/` —— 大脑分区卡片墙（fMRI 式激活热度着色）、萌芽区差距提示与催熟、情景流｜语义网双栏（海马体 vs 新皮层）、搜索激活扩散发光（命中实体 2 跳邻域高亮）、待办意图条、记忆体检面板（认知更新率/独立思考占比）。开发模式：`cd web && npm run dev`（5173 端口，代理到 8765）。
- **模型档位管理**：`brain config show / set llm.model_main <模型名> / test`——三档模型与 embedding 任意替换（写回 yaml 保留注释；test 逐档真实调用验证连通与维度）。智谱 / DeepSeek / 本地 Ollama 三种配置速查表见下方 **FAQ Q2**。
- **本地 HTTP**（iOS 快捷指令可直调）：`brain serve` → `POST 127.0.0.1:8765/ingest {"content":"..."}` / `POST /ask {"query":"..."}`；内置定时任务（每日 dream、每分钟攒批提炼与提醒检查）。
- **文件夹投递**：`brain watch` 监听 `~/Inbox`（配置可改），`.md/.txt` 自动入库，处理完移入 `processed/`；文件名 `fwd_` 前缀 = external 来源。
- **MCP**（接入 zcode / Claude Code 等）：`fastmcp run brainnet/mcp_server.py`，工具：`brain_remember / brain_search / brain_get / brain_ask / brain_distill_now`（search 返回紧凑索引，按需 get 全量——渐进披露）。

## 常见问题（FAQ）

**Q1：不配 API key 能用吗？「降级模式」到底是什么？**
能用。降级模式 = 零 AI 的确定性最小闭环：

| 功能 | 降级模式下的行为 |
|---|---|
| `brain add` / 去重 / origin 打标 | **完全一样**（ingest 本来就零 LLM） |
| distill | 每条原文整条存为粗记忆——一字不丢，但不拆原子记忆、不织网 |
| `brain ask` | BM25 中文检索照常命中，回答不经 LLM 组织（直接输出时间线+来源） |
| dream | 衰减/归档/git 快照照跑；矛盾检测、领域孵化、CORE 晋升跳过 |
| 提醒 intents | 不会自动识别（粗记忆不含 intent 结构） |

一句话：**记得住、查得到、不丢数据、不崩溃**，只是失去"理解"能力。L0 不可变，随时可配 key 后重放（见 Q7）。

**Q2：怎么换模型？换哪家？**
用 `brain config show / set / test`（见「接入方式」）。厂商速查表：

| 场景 | llm.base_url | 三档模型 | embedding |
|---|---|---|---|
| 智谱（默认） | `https://open.bigmodel.cn/api/paas/v4` | glm-4-flash / glm-4-air / glm-4-plus | embedding-3，dim 384 |
| DeepSeek | `https://api.deepseek.com/v1` | deepseek-chat / deepseek-chat / deepseek-reasoner | 无自家 embedding，建议保留智谱或转本地 |
| 本地 Ollama（免费离线） | `http://localhost:11434/v1` | `ollama pull qwen2.5:7b`（内存充裕强档用 14b） | `ollama pull bge-m3`，dim 1024 |

注意三点：**本地地址（localhost/127.0.0.1）自动免 key**，云端需 `export BRAINNET_LLM_API_KEY=...`；**换 embedding 模型必须同步改 dim**（`brain config set embedding.dim <实际维度>`，系统自动重建向量索引，数据无损）；改完必跑 `brain config test` 验证连通与维度。

**Q3：`http://localhost:11434/v1` 打开是 404，是什么？**
那不是给人看的网页——它是 Ollama 的 OpenAI 兼容 **API 端点**，只接受程序发的 POST 请求（聊天/向量），浏览器 GET 返回 404 属正常。看 Ollama 状态访问 `http://localhost:11434/`（返回 "Ollama is running"），看已装模型用 `curl localhost:11434/api/tags`。brainnet 自己的页面是 `http://127.0.0.1:8765/`。

**Q4：Brain Map 页面打不开 / 是空的？**
两个前提：① 页面由 `brain serve` 托管在 `127.0.0.1:8765`，先起服务；② 前端需先构建一次（`cd web && npm install && npm run build`）。页面空白通常是**还没记录**——分类是长出来的：某主题积累 ≥15 条记忆、≥8 个实体且被反复问过，才自动孵化成分区；积累期以「萌芽/发展中」卡片显示还差多少（也可点卡片上的「立即建库」催熟）。

**Q5：记了矛盾的信息怎么办？旧记忆会被删掉吗？**
不用手动处理，也**永远不会物理删除**。每晚 dream 自动检测矛盾（同实体 + 内容向量相似 + LLM 判定，带非冲突白名单）：旧记忆标记 `superseded`、新记忆挂 `supersedes` 指针（append-only 取代链，机制详见第一部分 §5）。检索默认只返回新认知，`brain ask "..." --history` 可查"被推翻的旧认知"——认知演变史本身也是记忆。

**Q6：我的数据在哪？怎么备份 / 多设备同步？**
全部在本地 `~/.brainnet/`，且它本身就是 git 仓库：备份 = push 到你的私有远端；多设备 = 各设备 pull/push；dream 每晚自动 commit 快照，任何一次巩固都可回滚。真相源是人可读的文件（`data/inbox/*.jsonl` 等），SQLite 索引任何时候可重建。

**Q7：先用降级模式记了一阵，后来配了 key，历史要重记吗？**
不用。历史原文都在 L0，重放即可：`sqlite3 ~/.brainnet/brain.sqlite "UPDATE raw_records SET distilled=0"`，然后 `brain distill --now` —— 全部历史会被完整提炼成知识网（专门的 `--rebuild` 命令在路线图上，见「已知边界」）。

**Q8：为什么检索不到某条记忆？**
按概率排查：① 查询词与内容无共同 bigram——单字查询不命中索引，用 ≥2 字的词（"张三"而不是"张"）；② 记忆可能已被归档——页面勾选「显示归档冷区」，或 CLI 加 `--history`；③ 未配 embedding 时纯 BM25 不懂"换说法"（"跑步"搜不到"马拉松"）——配好 embedding 后按 Q7 重放即获得语义检索。

## 已知边界（设计取舍）

- 单字中文查询不命中 bigram 索引（专名均 ≥2 字，影响可忽略）。
- 时间性矛盾（"在A公司"→"离职"）在 dreams-log 记录为 temporal 提示，不自动改写边（谓词结构待后续版本）。
- Louvain 在稀疏小图上可能过度切分；真实密度数据（≥8 实体强连通）下稳定，孵化门槛与重叠去重兜底。
- 多写入并发未做（单用户单进程设计；`serve` 是唯一常驻进程）。
- 已降级蒸馏过的记录重放需手动 SQL 重置（`UPDATE raw_records SET distilled=0`），专门的 `--rebuild` 命令待补。

## 测试

47 项测试覆盖：ingest 去重/攒批、时间解析（12 种中文模式）、distill 全链路与 schema 重试、实体三层消解、bigram 中文检索、RRF 多路融合、取代链、使用驱动晋升与损失率回退、领域孵化（冷启动豁免/使用门槛/重叠增量）、无 key 端到端降级、**Brain Map API（分区涌现/萌芽提示/催熟/改名/置顶/时间线/体检）与真实 HTTP POST 冒烟**。

```bash
uv run pytest tests/ -q
```
