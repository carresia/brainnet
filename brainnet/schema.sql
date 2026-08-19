-- brainnet 完整 DDL（v3 蓝图 §三，实施修正：整数自增主键供 FTS/vec rowid 对齐，
-- uid 文本键对外引用；FTS5/vec 表由代码双写同步，均为可重建的派生态索引）
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS meta(
  key TEXT PRIMARY KEY,
  value TEXT
);

-- L0 原始记录（真相源为 data/inbox/*.jsonl，此表供去重与关联）
CREATE TABLE IF NOT EXISTS raw_records(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  uid TEXT UNIQUE NOT NULL,             -- raw_<hash8>
  content TEXT NOT NULL,
  content_hash TEXT NOT NULL,           -- sha256
  origin TEXT NOT NULL DEFAULT 'self',  -- self|external|derived（ingest 入口打标，LLM 不可写）
  origin_note TEXT,
  recorded_at TEXT NOT NULL,            -- 用户标注/推断的事件时间（可与 ingested_at 相同）
  ingested_at TEXT NOT NULL,            -- 系统接收时间
  source_ref TEXT,                      -- inbox/YYYY-MM-DD.jsonl#L<n> 钻取指针
  distilled INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_raw_hash ON raw_records(content_hash);
CREATE INDEX IF NOT EXISTS idx_raw_distilled ON raw_records(distilled);

-- L1 原子记忆
CREATE TABLE IF NOT EXISTS memories(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  uid TEXT UNIQUE NOT NULL,             -- mem_<hash8>
  raw_uid TEXT REFERENCES raw_records(uid),
  type TEXT NOT NULL,                   -- event|fact|opinion|decision|feeling|plan|reference
  origin TEXT NOT NULL,                 -- self|external|derived（强制继承 raw.origin，derived 另含提炼产物标记）
  origin_note TEXT,
  confidence REAL NOT NULL DEFAULT 0.9,
  content TEXT NOT NULL,
  entities TEXT NOT NULL DEFAULT '[]',  -- JSON 实体名数组（解析时刻的名字）
  happened_at TEXT,                     -- 事件发生时间（≠记录时间）
  importance INTEGER NOT NULL DEFAULT 5,-- 1-10
  emotion TEXT,
  source_ref TEXT,                      -- inbox/2026-08-19.jsonl#L3 钻取指针
  status TEXT NOT NULL DEFAULT 'active',-- active|superseded|archived
  supersedes TEXT REFERENCES memories(uid),
  activation REAL NOT NULL DEFAULT 1.0,
  access_count INTEGER NOT NULL DEFAULT 0,
  last_accessed_at TEXT,
  domain_uid TEXT,                      -- 孵化后回填
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mem_status ON memories(status);
CREATE INDEX IF NOT EXISTS idx_mem_happened ON memories(happened_at);
CREATE INDEX IF NOT EXISTS idx_mem_domain ON memories(domain_uid);
CREATE INDEX IF NOT EXISTS idx_mem_activation ON memories(activation);

-- FTS：content_seg 为 jieba 空格分词列，content_unseg 保留原文（回显/高亮用）
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(content_seg, content_unseg UNINDEXED);

-- L2 实体
CREATE TABLE IF NOT EXISTS entities(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  uid TEXT UNIQUE NOT NULL,             -- ent_<slug>
  name TEXT NOT NULL,
  aliases TEXT NOT NULL DEFAULT '[]',   -- JSON 数组
  etype TEXT,                           -- person|org|place|project|concept|thing
  activation REAL NOT NULL DEFAULT 1.0,
  emb BLOB,                             -- name+aliases 的 embedding（struct pack，消解用；派生态可重建）
  card_path TEXT,                       -- data/entities/<slug>.md
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS entities_fts USING fts5(name_seg, aliases_seg UNINDEXED);

-- L2 关系边（带时间有效窗口）
CREATE TABLE IF NOT EXISTS edges(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  uid TEXT UNIQUE NOT NULL,
  src TEXT NOT NULL REFERENCES entities(uid),
  dst TEXT NOT NULL REFERENCES entities(uid),
  relation TEXT NOT NULL,               -- 认识|隶属|参与|位于|讨论过|...（开放集合）
  evidence_mem_uid TEXT REFERENCES memories(uid),
  t_valid TEXT,
  t_end TEXT,
  weight REAL NOT NULL DEFAULT 1.0,
  created_at TEXT NOT NULL,
  UNIQUE(src, dst, relation, t_valid)
);
CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst);

CREATE TABLE IF NOT EXISTS memory_entity_links(
  mem_uid TEXT NOT NULL REFERENCES memories(uid),
  ent_uid TEXT NOT NULL REFERENCES entities(uid),
  PRIMARY KEY(mem_uid, ent_uid)
);
CREATE INDEX IF NOT EXISTS idx_mel_ent ON memory_entity_links(ent_uid);

-- L3 领域（自动孵化）
CREATE TABLE IF NOT EXISTS domains(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  uid TEXT UNIQUE NOT NULL,
  slug TEXT UNIQUE NOT NULL,
  name TEXT,
  status TEXT NOT NULL DEFAULT 'active', -- active|dormant
  stats TEXT,                            -- JSON {mem_count, ent_count, cohesion, queries_30d}
  ent_set TEXT NOT NULL DEFAULT '[]',   -- JSON 实体 uid 集合（重叠检测用）
  dir_path TEXT,
  created_at TEXT NOT NULL,
  last_grown_at TEXT
);

-- 前瞻记忆（standing intents）
CREATE TABLE IF NOT EXISTS intents(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  uid TEXT UNIQUE NOT NULL,
  mem_uid TEXT REFERENCES memories(uid),
  content TEXT NOT NULL,
  trigger_time TEXT,                     -- ISO 到期提醒
  trigger_keywords TEXT NOT NULL DEFAULT '[]', -- JSON
  expiry TEXT,
  cooldown_min INTEGER NOT NULL DEFAULT 60,
  fired_count INTEGER NOT NULL DEFAULT 0,
  last_fired_at TEXT,
  status TEXT NOT NULL DEFAULT 'active'  -- active|fired|expired
);
CREATE INDEX IF NOT EXISTS idx_intents_time ON intents(trigger_time) WHERE status='active';

-- 使用信号（使用驱动晋升的一等公民）
CREATE TABLE IF NOT EXISTS recall_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  query TEXT NOT NULL,
  query_norm TEXT,                       -- 归一化（实体替换后），用于查询多样性统计
  hit_mem_uids TEXT NOT NULL DEFAULT '[]',   -- JSON
  cited_mem_uids TEXT NOT NULL DEFAULT '[]', -- JSON 被答案引用子集
  latency_ms INTEGER,
  degraded TEXT,                         -- none|bm25_only|timeline_only|...
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recall_created ON recall_log(created_at);

-- 审计日志（dream 一切破坏性/晋升动作）
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  action TEXT NOT NULL,                  -- supersede|merge|incubate|promote|archive|...
  detail TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_log(action);
