import type { MapLayer } from './types'

const categories = ['底图', '建筑', '道路', 'POI', '水体', '专题', '仿真结果']
export const BUILDING_LAYER_CATEGORY = '建筑轮廓与高度估计'
export function isEstimatedBuildingLayer(layer: Pick<MapLayer, 'category' | 'type' | 'source'>) {
  return layer.type === 'geojson' && [BUILDING_LAYER_CATEGORY, '建筑轮廓与高度'].includes(layer.category) && layer.source.endsWith(' · RS3DAda')
}

export function layerOrigin(layer: Pick<MapLayer, 'group_id' | 'origin'>): 'ordinary' | 'simulation' {
  return layer.origin ?? (layer.group_id ? 'simulation' : 'ordinary')
}
export function categoryOptions(layers: Pick<MapLayer, 'category'>[]) {
  return [...new Set([...categories, '自定义图层', ...layers.map(layer => layer.category.trim()).filter(Boolean)])]
}
export function orderedLayers(layers: MapLayer[]) {
  return [...layers].sort((left, right) => (left.order ?? 0) - (right.order ?? 0) || left.id.localeCompare(right.id))
}
export function layerGroups(layers: MapLayer[]) {
  const group = (layer: MapLayer) => layer.category
  const ordered = orderedLayers(layers)
  const custom = [...new Set(layers.map(group).filter(category => !categories.includes(category)))].sort((a, b) => a.localeCompare(b, 'zh-CN'))
  return [...categories, ...custom].map(category => ({ category, layers: ordered.filter(layer => group(layer) === category) }))
}
export function moveTarget(layers: MapLayer[], layer: MapLayer, direction: number) {
  if (!layer.orderable || !layer.attached || layers.some(item => item.order == null)) return null
  const ordered = orderedLayers(layers)
  const candidates = ordered.filter(item => item.orderable && item.attached)
  const index = candidates.findIndex(item => item.id === layer.id)
  if (index < 0) return null
  const neighbor = candidates[index + (direction < 0 ? -1 : 1)]
  return neighbor ? ordered.findIndex(item => item.id === neighbor.id) : null
}
export function objectCountLabel(layer: Pick<MapLayer, 'object_count' | 'type'>) {
  return layer.object_count == null ? '对象数未知' : `${layer.object_count.toLocaleString()} 个${layer.type === '3dtiles' ? '模型资源' : '对象'}`
}
