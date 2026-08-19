import { useState } from 'react'
import { useBrain } from '../store'
import ReactMarkdown from 'react-markdown'

export function SearchBar() {
  const [q, setQ] = useState('')
  const { doAsk, asking, askResult } = useBrain()
  return (
    <div className="search-wrap">
      <div className="search-bar">
        <input
          value={q}
          placeholder="问一句，图上发光响应…（如：上个月和张三聊了什么）"
          onChange={e => setQ(e.target.value)}
          onKeyDown={e => e.key === 'Enter' && q.trim() && doAsk(q.trim())}
        />
        <button disabled={asking || !q.trim()} onClick={() => doAsk(q.trim())}>
          {asking ? '回忆中…' : '回想'}
        </button>
      </div>
      {askResult && (
        <div className="answer-panel">
          <div className="answer-meta">
            {askResult.time_window && (
              <span>时间范围 {askResult.time_window[0]?.slice(0, 10)} ~ {askResult.time_window[1]?.slice(0, 10)}</span>
            )}
            <span>{askResult.hits.length} 条命中 · {askResult.latency_ms}ms
              {askResult.degraded !== 'none' && ` · 降级:${askResult.degraded}`}</span>
          </div>
          <div className="answer-md"><ReactMarkdown>{askResult.answer_md}</ReactMarkdown></div>
          {askResult.linked_entities.length > 0 && (
            <div className="answer-ents">
              激活扩散：{askResult.linked_entities.map(e => (
                <span key={e} className="ent-chip">{e}</span>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
