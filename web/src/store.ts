import { create } from 'zustand'
import type { Overview, GraphData, TimelineData, Stats, IntentItem, AskResult } from './types'
import { api } from './api'

interface BrainState {
  overview: Overview | null
  graph: GraphData | null
  timeline: TimelineData | null
  stats: Stats | null
  intents: IntentItem[]
  askResult: AskResult | null
  asking: boolean
  // 搜索发光：命中实体名 → 语义网 2 跳邻域高亮
  highlightNodes: Set<string> | null
  detailSlug: string | null
  showHealth: boolean
  includeArchived: boolean
  refreshAll: () => Promise<void>
  refreshOverview: () => Promise<void>
  loadTimeline: (month?: string) => Promise<void>
  doAsk: (q: string) => Promise<void>
  openDetail: (slug: string | null) => void
  toggleHealth: (v?: boolean) => void
  toggleArchived: () => Promise<void>
  spreadHighlight: (entityNames: string[]) => void
}

/** 在语义网上做 2 跳 BFS——可视化"激活扩散式回忆"。 */
export function spreadTwoHops(names: string[], graph: GraphData | null): Set<string> | null {
  if (!graph || names.length === 0) return null
  const byName = new Map(graph.nodes.map(n => [n.name, n.id]))
  const adj = new Map<string, string[]>()
  for (const e of graph.edges) {
    adj.set(e.source, [...(adj.get(e.source) ?? []), e.target])
    adj.set(e.target, [...(adj.get(e.target) ?? []), e.source])
  }
  let frontier = names.map(n => byName.get(n)).filter((x): x is string => !!x)
  if (frontier.length === 0) return null
  const visited = new Set<string>(frontier)
  for (let hop = 0; hop < 2; hop++) {
    const next: string[] = []
    for (const id of frontier)
      for (const nb of adj.get(id) ?? [])
        if (!visited.has(nb)) { visited.add(nb); next.push(nb) }
    frontier = next
  }
  return visited
}

export const useBrain = create<BrainState>((set, get) => ({
  overview: null,
  graph: null,
  timeline: null,
  stats: null,
  intents: [],
  askResult: null,
  asking: false,
  highlightNodes: null,
  detailSlug: null,
  showHealth: false,
  includeArchived: false,

  refreshAll: async () => {
    const [overview, graph, stats, intentsResp] = await Promise.all([
      api.overview(), api.graph(150), api.stats(), api.intents(),
    ])
    set({ overview, graph, stats, intents: intentsResp.items })
    await get().loadTimeline()
  },
  refreshOverview: async () => {
    set({ overview: await api.overview() })
  },
  loadTimeline: async (month?: string) => {
    const cur = get().timeline?.month
    set({ timeline: await api.timeline(month ?? cur, get().includeArchived) })
  },
  doAsk: async (q: string) => {
    set({ asking: true, askResult: null })
    try {
      const r = await api.ask(q)
      set({ askResult: r, asking: false })
      get().spreadHighlight(r.linked_entities)
      get().refreshOverview()      // activation 变了，热度刷新
    } catch {
      set({ asking: false })
    }
  },
  openDetail: (slug) => set({ detailSlug: slug }),
  toggleHealth: (v) => set(s => ({ showHealth: v ?? !s.showHealth })),
  toggleArchived: async () => {
    set(s => ({ includeArchived: !s.includeArchived }))
    await get().loadTimeline()
  },
  spreadHighlight: (entityNames) => {
    set({ highlightNodes: spreadTwoHops(entityNames, get().graph) })
  },
}))
