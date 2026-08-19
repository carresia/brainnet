import { useEffect } from 'react'
import { useBrain } from './store'
import { SearchBar } from './components/SearchBar'
import { RegionWall } from './components/RegionWall'
import { EpisodicStream } from './components/EpisodicStream'
import { SemanticGraph } from './components/SemanticGraph'
import { IntentBoard, HealthPanel } from './components/IntentBoard'
import { RegionDetail } from './components/RegionDetail'

export default function App() {
  const refreshAll = useBrain(s => s.refreshAll)
  const toggleHealth = useBrain(s => s.toggleHealth)
  const overview = useBrain(s => s.overview)

  useEffect(() => { refreshAll() }, [refreshAll])

  return (
    <div className="app">
      <header className="topbar">
        <h1>🧠 Brain Map</h1>
        <SearchBar />
        <div className="topbar-right">
          {overview && (
            <span className="totals">
              {overview.totals.memories} 记忆 · {overview.totals.entities} 实体 · {overview.totals.domains} 分区
            </span>
          )}
          <button className="mini-btn" onClick={() => toggleHealth(true)}>体检</button>
        </div>
      </header>

      <IntentBoard />
      <RegionWall />

      <main className="dual-view">
        <section className="panel episodic-panel">
          <h2>情景流 <small>海马体：按时间组织的自传体记忆</small></h2>
          <EpisodicStream />
        </section>
        <section className="panel graph-panel">
          <h2>语义网 <small>新皮层：概念与关系的网络</small></h2>
          <SemanticGraph />
        </section>
      </main>

      <footer className="foot">
        分类自动涌现（Louvain 社区）· 检索即激活扩散 · append-only 永不删除 ·
        本地运行 127.0.0.1
      </footer>

      <HealthPanel />
      <RegionDetail />
    </div>
  )
}
