import { useBrain } from '../store'

const TYPE_LABEL: Record<string, string> = {
  event: '事件', fact: '事实', opinion: '观点', decision: '决定',
  feeling: '感受', plan: '计划', reference: '参考',
}

export function EpisodicStream() {
  const { timeline, loadTimeline, includeArchived, toggleArchived } = useBrain()
  if (!timeline) return null
  return (
    <div className="episodic">
      <div className="epi-nav">
        <button onClick={() => loadTimeline(timeline.prev)}>◀</button>
        <span className="epi-month">{timeline.month}</span>
        <button disabled={timeline.next > new Date().toISOString().slice(0, 7)}
                onClick={() => loadTimeline(timeline.next)}>▶</button>
        <label className="archived-toggle">
          <input type="checkbox" checked={includeArchived} onChange={toggleArchived} />
          显示归档冷区
        </label>
      </div>
      <div className="epi-days">
        {timeline.days.length === 0 && (
          <div className="epi-empty">这个月还没有记忆。</div>
        )}
        {timeline.days.map(d => (
          <div key={d.date} className="epi-day">
            <div className="epi-date">{d.date.slice(5)}</div>
            <div className="epi-items">
              {d.items.map(m => (
                <div key={m.uid} className={`epi-item ${m.status === 'archived' ? 'cold' : ''}
                                             ${m.status === 'superseded' ? 'super' : ''}`}>
                  <span className={`origin-tag origin-${m.origin}`}>
                    {m.origin === 'external' ? '外部' : m.origin === 'derived' ? '提炼' : '我'}
                  </span>
                  <span className="type-tag">{TYPE_LABEL[m.type] ?? m.type}</span>
                  <span className="epi-content">{m.content}</span>
                  {m.status === 'superseded' && <span className="status-tag">已被取代</span>}
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}
