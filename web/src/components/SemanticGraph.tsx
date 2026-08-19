import { useEffect, useRef } from 'react'
import * as echarts from 'echarts'
import { useBrain } from '../store'

const REGION_PALETTE = ['#f97583', '#79b8ff', '#85e89d', '#ffab70', '#b392f0',
  '#f8e3a1', '#76e5d8', '#ea8fff']

export function SemanticGraph() {
  const ref = useRef<HTMLDivElement>(null)
  const chart = useRef<echarts.ECharts | null>(null)
  const { graph, highlightNodes } = useBrain()

  useEffect(() => {
    if (ref.current && !chart.current) {
      chart.current = echarts.init(ref.current, undefined, { renderer: 'canvas' })
      chart.current.on('click', (p: any) => {
        if (p.dataType === 'node' && p.data) window.alert(
          `${p.data.name}\n关联度：${p.data.symbolSize} · 激活：${p.data.activation}`)
      })
    }
    const onResize = () => chart.current?.resize()
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  useEffect(() => {
    if (!chart.current || !graph) return
    const slugIndex = new Map<string, number>()
    const nextSlug = (s: string | null) => {
      if (!s) return -1
      if (!slugIndex.has(s)) slugIndex.set(s, slugIndex.size)
      return slugIndex.get(s)!
    }
    const hl = highlightNodes
    const nodes = graph.nodes.map(n => ({
      id: n.id, name: n.name,
      symbolSize: Math.min(12 + n.degree * 3, 46),
      activation: n.activation,
      category: Math.max(0, nextSlug(n.region)),
      itemStyle: {
        color: n.region ? REGION_PALETTE[nextSlug(n.region) % REGION_PALETTE.length]
          : (n.cold ? '#4a5568' : '#8b949e'),
        opacity: hl ? (hl.has(n.id) ? 1 : 0.12) : (n.cold ? 0.45 : 0.95),
        shadowBlur: hl && hl.has(n.id) ? 18 : 0,
        shadowColor: '#63e6be',
      },
      label: { show: n.degree >= 3 || (hl?.has(n.id) ?? false) },
    }))
    const edges = graph.edges.map(e => ({
      source: e.source, target: e.target,
      value: e.relation,
      lineStyle: {
        color: hl ? '#30363d' : '#3d4451',
        opacity: hl ? 0.35 : 0.6,
        width: e.relation === '共现' ? 1 : 2,
        type: e.relation === '共现' ? 'dotted' : 'solid',
      },
    }))
    chart.current.setOption({
      backgroundColor: 'transparent',
      tooltip: { formatter: (p: any) => p.dataType === 'edge' ? `关系：${p.data.value}` : p.data?.name },
      series: [{
        type: 'graph', layout: 'force', roam: true,
        draggable: true,
        categories: [...slugIndex.keys()].map(s => ({ name: s })),
        force: { repulsion: 130, edgeLength: [40, 110], gravity: 0.08 },
        label: { color: '#c9d1d9', fontSize: 11 },
        lineStyle: { curveness: 0.12 },
        emphasis: { focus: 'adjacency', lineStyle: { width: 3 } },
        data: nodes, links: edges,
      }],
    }, { notMerge: true })
  }, [graph, highlightNodes])

  return (
    <div className="graph-box">
      <div className="graph-legend">
        {highlightNodes && <span className="legend-hl">◉ 激活扩散中（{highlightNodes.size} 个实体发亮）</span>}
        <span className="legend-dim">虚线=共现 · 实线=显式关系 · 灰色=含归档记忆</span>
      </div>
      <div ref={ref} className="graph-canvas" />
    </div>
  )
}
