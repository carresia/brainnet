# brainnet —— 个人第二大脑记忆引擎

随手记录 → 像人脑一样异步消化成原子记忆 → 织成带时间维度的知识网 → 每晚"做梦"巩固（衰减/去矛盾/主题聚类）→ 知识密集处**自动孵化领域知识库** → 提问时以时间线/实体卡/关系路径结构化作答，每条可溯源到原始记录。

设计文档见 `../人脑Agent-总体方案.md`（v2 架构）与 `../brainnet-实施蓝图.md`（v3 工程）。

## 核心机制

| 机制 | 说明 |
|---|---|
| 分层记忆 | L0 原始记录（不可变真相源）→ L1 原子记忆 → L2 实体+关系知识网 → L3 自动孵化的领域库；CORE.md/persona.md 常驻核心层 |
| 快慢分离 | `add` 即时零 LLM；攒批（≥3 条或 10 分钟空闲）后异步 LLM 提炼 |
| Provenance | origin ∈ self/external/derived 由入口打标存 SQLite 列，LLM 不可伪造；external 不进 persona/CORE |
| 检索 | 四路召回（CJK bigram BM25 + 向量 + 实体图 2 跳 + 时间窗）→ 加权 RRF + agreement bonus → 激活值参与排序；8s 预算 + 熔断降级 |
| 睡眠巩固 dream | ACT-R 式衰减/强化、矛盾取代链（append-only）、Louvain 社区检测 → 领域孵化、使用驱动晋升 CORE、周反思、git 快照 + dreams-log 审查面 |
| 使用驱动晋升 | 每次 recall 命中写 recall_log；记忆因"被反复证明有用"而晋升/孵化，不因"写得自信" |
| 全链路降级 | 无 LLM key → 粗记忆 + BM25-only + 确定性 dream；无 embedding → 跳过向量路；任何失败不阻塞问答 |

## 快速开始

```bash
cd brainnet
uv sync --all-extras          # 安装依赖（Python ≥3.12，SQLite FTS5 内置）
uv run pytest tests/ -q       # 38 项测试

# 配置（可选；无配置也能跑，走降级路径）
mkdir -p ~/.brainnet && cp config.example.yaml ~/.brainnet/config.yaml
export BRAINNET_LLM_API_KEY=sk-xxx    # OpenAI 兼容 key（如智谱）；不配则降级模式

# 日常使用
brain add "和张三在杭州聊了记忆系统，他认为知识网比向量库更符合人类检索习惯"
brain add "转发的观点：..." --origin external --note "转自张三微信"
brain add "下周三提醒我给张三发方案"          # plan 类自动生成定时提醒
brain distill --now                          # 立即提炼（否则攒批自动）
brain ask "上个月和张三聊了什么？"             # 时间线/实体卡/来源结构化回答
brain ask "张三是谁？我们什么关系？"           # 实体卡 + 图 2 跳关联
brain dream --now                            # 手动巩固（默认每日 03:00 自动）
brain status                                 # 总览 + 到期提醒
brain export -o ~/MyBrain                    # 导出 Obsidian vault
```

## 接入方式

- **CLI**：如上。
- **本地 HTTP**（iOS 快捷指令可直调）：`brain serve` → `POST 127.0.0.1:8765/ingest {"content":"..."}` / `POST /ask {"query":"..."}`；内置定时任务（每日 dream、每分钟攒批提炼与提醒检查）。
- **文件夹投递**：`brain watch` 监听 `~/Inbox`（配置可改），`.md/.txt` 自动入库，处理完移入 `processed/`；文件名 `fwd_` 前缀 = external 来源。
- **MCP**（接入 zcode / Claude Code 等）：`fastmcp run brainnet/mcp_server.py`，工具：`brain_remember / brain_search / brain_get / brain_ask / brain_distill_now`（search 返回紧凑索引，按需 get 全量——渐进披露）。

## 数据与隐私

- 一切都在本地：`~/.brainnet/`（本身是 git 仓库，多设备靠 git push/pull 同步；dream 每晚自动 commit 快照，可回滚）。
- 真相源是人可读的文件（`data/inbox/*.jsonl`、`data/memories/*.jsonl`、`data/entities/*.md`、`data/domains/*/`）；`brain.sqlite` 只是可重建的检索索引（FTS5 + sqlite-vec）。
- LLM 走 OpenAI 兼容端点（配置任意厂商或本地 Ollama `http://localhost:11434/v1` 实现全离线）。

## 已知边界（设计取舍）

- 单字中文查询不命中 bigram 索引（专名均 ≥2 字，影响可忽略）。
- 时间性矛盾（"在A公司"→"离职"）在 dreams-log 记录为 temporal 提示，不自动改写边（谓词结构待后续版本）。
- Louvain 在稀疏小图上可能过度切分；真实密度数据（≥8 实体强连通）下稳定，孵化门槛与重叠去重兜底。
- 多写入并发未做（单用户单进程设计；`serve` 是唯一常驻进程）。

## 测试

38 项测试覆盖：ingest 去重/攒批、时间解析（12 种中文模式）、distill 全链路与 schema 重试、实体三层消解、bigram 中文检索、RRF 多路融合、取代链、使用驱动晋升与损失率回退、领域孵化（冷启动豁免/使用门槛/重叠增量）、无 key 端到端降级。

```bash
uv run pytest tests/ -q
```
