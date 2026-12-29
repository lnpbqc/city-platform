import { specialReason } from './specialRoads.ts'
import type original from './full-extent.json'

type Risk = {
  id: string
  high_review?: boolean
  estimate_only?: boolean
  structure_check?: string
  level: number
  pending: boolean
  depth_pending: boolean
  missing_reason: string
  score: number | null
  depth_m: number | null
  peak_m: number | null
}

// CADDIES HK v2: reviewed parent IDs from caddies_hk_5m_v2_sensitivity74/building14.csv.
const buildingOverlap = new Set([
  'osm-way-111855483-0',
  'osm-way-246469478-0',
  'osm-way-294923432-0',
  'osm-way-297494165-0',
  'osm-way-322852883-0',
  'osm-way-418326313-0',
  'osm-way-435674067-0',
  'osm-way-925402253-0',
  'osm-way-1351563877-0',
  'osm-way-1351563880-0',
  'osm-way-1351563884-0',
  'osm-way-1498999086-0',
  'osm-way-1535205485-0',
  'osm-way-1535205492-0',
])

function ungradedReason(values: Omit<Risk, 'id'>, parentId: string, structure: string, cover: string, postEvent: string) {
  if (values.level !== 0) return ''
  if (buildingOverlap.has(parentId)) return '该街段在地图上与建筑轮廓重叠，沿线缺少完整的路面水深数据。'
  if (values.high_review && values.missing_reason) return values.missing_reason
  const structural = specialReason(values.level, structure, cover, values.structure_check)
  if (structural) return structural
  if (values.missing_reason === '沿线存在建筑遮挡') return '该街段靠近建筑，部分路面缺少模拟水深数据。'
  if (values.missing_reason) return values.missing_reason + '。'
  if (postEvent) return '该街段建成时间较晚，模拟所用地形与排水资料可能未反映现状。'
  return '该街段的路面水深尚未核实。'
}

// Keep each district's clipped geometry and routing nodes, but rate the whole parent street.
export function createHkLayer(design: { roads: Risk[], limits: number[], aliases: Record<string, string> }) {
  const byId = new Map(design.roads.map(({id, ...values}) => [id, values]))
  return (key: string, base: typeof original) => ({
    ...base,
    limits: design.limits,
    features: base.features.map(f => {
      const parentId = design.aliases[key + '/' + f.id] ?? f.id
      const values = byId.get(parentId)
      if (!values) throw new Error('Missing design storm result for ' + key + '/' + f.id)
      const { structure, cover_type, post_event } = f.properties
      const reason = ungradedReason(values, parentId, structure, cover_type, post_event)
      return { ...f, properties: { ...f.properties, ...values, specialReason: reason } }
    }),
  })
}
