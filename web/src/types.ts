export type RegionKind = 'domain' | 'sprout' | 'growing' | 'dormant'

export interface Region {
  kind: RegionKind
  uid: string | null
  slug: string | null
  name: string
  mem_count: number
  ent_count: number
  cohesion: number
  queries_30d: number
  heat: number                    // 0-1，fMRI 式激活热度
  pinned: boolean
  last_grown_at: string | null
  has_readme: boolean
  growth_hint?: string
  ent_uids?: string[]
}

export interface Overview {
  regions: Region[]
  totals: Record<string, number>
  hierarchy: { name: string; members: string[] }[] | null
}

export interface GraphNode {
  id: string
  name: string
  type: string | null
  degree: number
  activation: number
  region: string | null
  cold: boolean
}

export interface GraphEdge {
  source: string
  target: string
  relation: string
}

export interface GraphData {
  nodes: GraphNode[]
  edges: GraphEdge[]
}

export interface MemoryItem {
  uid: string
  content: string
  type: string
  origin: string
  importance?: number
  status?: string
  happened_at: string | null
  created_at: string | null
  source_ref?: string | null
}

export interface TimelineData {
  month: string
  prev: string
  next: string
  days: { date: string; items: MemoryItem[] }[]
}

export interface Stats {
  week_new: number
  week_superseded: number
  recalls_7d: number
  self_ratio: number | null
  external_ratio: number | null
  top_memories: { uid: string; content: string; access_count: number; activation: number }[]
  intents: Record<string, number>
  origin_counts: Record<string, number>
}

export interface IntentItem {
  uid: string
  content: string
  trigger_time: string | null
  trigger_keywords: string[]
  status: string
}

export interface AskResult {
  answer_md: string
  hits: MemoryItem[]
  degraded: string
  linked_entities: string[]
  time_window: [string, string] | null
  latency_ms: number
}
