import { useBrain } from '../store'
import ReactMarkdown from 'react-markdown'

export function IntentBoard() {
  const intents = useBrain(s => s.intents)
  if (intents.length === 0) return null
  return (
    <section className="intent-bar">
      <span className="intent-title">⏰ 待办意图</span>
      {intents.slice(0, 5).map(i => (
        <span key={i.uid} className="intent-chip" title={i.content}>
          {i.trigger_time ? `⏳ ${i.trigger_time.slice(5, 16).replace('T', ' ')}` : '🔑'}
          {' '}{i.content.slice(0, 24)}
        </span>
      ))}
      {intents.length > 5 && <span className="intent-more">+{intents.length - 5}</span>}
    </section>
  )
}

export function HealthPanel() {
  const stats = useBrain(s => s.stats)
  const showHealth = useBrain(s => s.showHealth)
  const toggleHealth = useBrain(s => s.toggleHealth)
  const totals = useBrain(s => s.overview?.totals)
  if (!showHealth) return null
  return (
    <div className="drawer-mask" onClick={() => toggleHealth(false)}>
      <div className="drawer" onClick={e => e.stopPropagation()}>
        <h2>记忆体检 <small>元认知：反思自身思维</small></h2>
        {!stats ? <p>加载中…</p> : (
          <>
            <div className="health-grid">
              <div className="health-cell"><b>{stats.week_new}</b><span>本周新记忆</span></div>
              <div className="health-cell"><b>{stats.week_superseded}</b><span>认知更新（旧观点被取代）</span></div>
              <div className="health-cell"><b>{stats.recalls_7d}</b><span>本周回想次数</span></div>
              <div className="health-cell">
                <b>{stats.self_ratio != null ? Math.round(stats.self_ratio * 100) + '%' : '—'}</b>
                <span>独立思考占比（其余为外部输入）</span>
              </div>
            </div>
            <h3>最活跃记忆</h3>
            <ul className="top-list">
              {stats.top_memories.map(m => (
                <li key={m.uid}>
                  <span className="top-count">{m.access_count} 次</span> {m.content.slice(0, 60)}
                </li>
              ))}
            </ul>
            {totals && (
              <h3>总量 · {Object.entries(totals).map(([k, v]) => `${k}:${v}`).join(' · ')}</h3>
            )}
            <p className="health-note">
              独立思考占比 = origin 为「我/提炼」的记忆比例。如果外部输入持续偏高，
              说明最近的记录以转发引用为主——大脑在输入，没有消化。
            </p>
          </>
        )}
        <button className="mini-btn" onClick={() => toggleHealth(false)}>关闭</button>
      </div>
    </div>
  )
}
