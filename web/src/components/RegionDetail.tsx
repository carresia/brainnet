import { useEffect, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import { api } from '../api'
import { useBrain } from '../store'

export function RegionDetail() {
  const slug = useBrain(s => s.detailSlug)
  const openDetail = useBrain(s => s.openDetail)
  const [data, setData] = useState<any>(null)
  useEffect(() => {
    if (slug) { setData(null); api.domainDetail(slug).then(setData).catch(() => setData({ error: true })) }
  }, [slug])
  if (!slug) return null
  const onClose = () => openDetail(null)
  return (
    <div className="drawer-mask" onClick={onClose}>
      <div className="drawer" onClick={e => e.stopPropagation()}>
        {!data ? <p>加载中…</p> : data.error ? <p>加载失败</p> : (
          <>
            <h2>{data.name}
              <small>记忆 {data.mem_count} · 实体 {data.ent_count} · 热度 {(data.heat * 100).toFixed(0)}%</small>
            </h2>
            {data.files?.README && (
              <div className="domain-readme"><ReactMarkdown>{data.files['README']}</ReactMarkdown></div>
            )}
            {data.files?.open_questions && (
              <>
                <h3>开放问题</h3>
                <div className="domain-readme"><ReactMarkdown>{data.files['open-questions']}</ReactMarkdown></div>
              </>
            )}
            <h3>实体</h3>
            <div className="domain-ents">
              {data.entities?.map((e: any) => (
                <span key={e.uid} className="ent-chip">{e.name}</span>
              ))}
            </div>
            <h3>记忆时间线（最近）</h3>
            <ul className="domain-mems">
              {data.memories?.slice(0, 30).map((m: any) => (
                <li key={m.uid}>
                  <span className="mem-date">{(m.happened_at || m.created_at || '').slice(0, 10)}</span>
                  {m.content.slice(0, 70)}
                </li>
              ))}
            </ul>
          </>
        )}
        <button className="mini-btn" onClick={onClose}>关闭</button>
      </div>
    </div>
  )
}
