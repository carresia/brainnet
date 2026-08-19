import type {
  Overview, GraphData, TimelineData, Stats, IntentItem, AskResult,
} from './types'

async function j<T>(resp: Response): Promise<T> {
  if (!resp.ok) throw new Error(`${resp.status} ${await resp.text()}`)
  return resp.json()
}

export const api = {
  overview: () => fetch('/map/overview').then(r => j<Overview>(r)),
  graph: (limit = 150) =>
    fetch(`/map/graph?limit=${limit}`).then(r => j<GraphData>(r)),
  timeline: (month?: string, includeArchived = false) =>
    fetch(`/map/timeline${month ? `?month=${month}` : ''}${includeArchived ? `${month ? '&' : '?'}include_archived=true` : ''}`)
      .then(r => j<TimelineData>(r)),
  stats: () => fetch('/map/stats').then(r => j<Stats>(r)),
  intents: () => fetch('/map/intents').then(r => j<{ items: IntentItem[] }>(r)),
  domainDetail: (slug: string) =>
    fetch(`/map/domain/${encodeURIComponent(slug)}`).then(r => j<any>(r)),
  ask: (query: string) =>
    fetch('/ask', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query }),
    }).then(r => j<AskResult>(r)),
  rename: (slug: string, name: string) =>
    fetch(`/map/domain/${encodeURIComponent(slug)}/rename`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    }).then(r => j<{ ok: boolean; slug: string }>(r)),
  pin: (slug: string) =>
    fetch(`/map/domain/${encodeURIComponent(slug)}/pin`, { method: 'POST' })
      .then(r => j<{ ok: boolean; pinned: boolean }>(r)),
  incubateNow: (ents: string[]) =>
    fetch('/map/domain/incubate-now', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ents }),
    }).then(r => j<{ ok: boolean; reason?: string; slug?: string }>(r)),
}
