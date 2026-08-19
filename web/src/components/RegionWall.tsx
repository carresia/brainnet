import { useState } from 'react'
import { useBrain } from '../store'
import { api } from '../api'
import type { Region, RegionKind } from '../types'

const KIND_LABEL: Record<RegionKind, string> = {
  domain: '成熟分区',
  sprout: '萌芽',
  growing: '发展中',
  dormant: '休眠',
}

/** fMRI 式热度着色：0=冷蓝 → 1=炽红 */
export function heatColor(heat: number): string {
  const h = Math.max(0, Math.min(1, heat))
  return `hsl(${Math.round(210 - 210 * h)}, 75%, ${Math.round(38 + 14 * h)}%)`
}

export function RegionCard({ region }: { region: Region }) {
  const { openDetail, refreshOverview } = useBrain()
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState('')

  const onRename = async () => {
    const name = window.prompt('分区改名（大脑自己长出来的名字，你可以改成习惯的叫法）', region.name)
    if (!name || !region.slug) return
    setBusy(true)
    try {
      const r = await api.rename(region.slug, name)
      if (r.ok) await refreshOverview()
    } finally { setBusy(false) }
  }
  const onPin = async () => {
    if (!region.slug) return
    setBusy(true)
    try { await api.pin(region.slug); await refreshOverview() } finally { setBusy(false) }
  }
  const onHatch = async () => {
    if (!region.ent_uids) return
    setBusy(true)
    try {
      const r = await api.incubateNow(region.ent_uids)
      setMsg(r.ok ? `已建库：${r.slug}` : `未成功：${r.reason}`)
      await refreshOverview()
    } finally { setBusy(false) }
  }

  return (
    <div
      className={`region-card kind-${region.kind} ${region.pinned ? 'pinned' : ''}`}
      style={{ ['--heat' as any]: heatColor(region.heat) }}
    >
      <div className="region-head">
        <span className="region-kind">{KIND_LABEL[region.kind]}</span>
        {region.pinned && <span className="pin-flag">置顶</span>}
      </div>
      <div className="region-name" title={region.name}
           onClick={() => region.slug && openDetail(region.slug)}>
        {region.name}
      </div>
      <div className="region-stats">
        <span>🧩 {region.mem_count} 记忆</span>
        <span>◉ {region.ent_count} 实体</span>
        <span>内聚 {region.cohesion}</span>
      </div>
      <div className="region-heat-bar">
        <div className="heat-fill" style={{ width: `${Math.round(region.heat * 100)}%` }} />
      </div>
      {region.growth_hint && <div className="growth-hint">{region.growth_hint}</div>}
      {region.kind === 'sprout' && region.ent_uids && (
        <button className="mini-btn hatch" disabled={busy} onClick={onHatch}>
          立即建库
        </button>
      )}
      {region.slug && (
        <div className="region-actions">
          <button className="mini-btn" disabled={busy} onClick={onRename}>改名</button>
          <button className="mini-btn" disabled={busy} onClick={onPin}>
            {region.pinned ? '取消置顶' : '置顶'}
          </button>
        </div>
      )}
      {msg && <div className="region-msg">{msg}</div>}
    </div>
  )
}

export function RegionWall() {
  const { overview } = useBrain()
  if (!overview) return null
  return (
    <section className="panel">
      <h2>大脑分区 <small>分类是长出来的，不是建出来的</small></h2>
      <div className="region-wall">
        {overview.regions.map((r, i) => <RegionCard key={r.slug ?? `marge-${i}`} region={r} />)}
      </div>
      {overview.hierarchy && overview.hierarchy.length > 0 && (
        <div className="hierarchy">
          {overview.hierarchy.map((h, i) => (
            <span key={i} className="hier-chip">{h.name}（{h.members.join(' / ')}）</span>
          ))}
        </div>
      )}
    </section>
  )
}
