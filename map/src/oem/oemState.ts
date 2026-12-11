export const classNames = ['裸地', '草灌地', '开发用地', '道路', '树木', '水体', '农业用地', '建筑']
export const classColors = ['#800000', '#00FF00', '#C0C0C0', '#FFFFFF', '#318B57', '#0000FF', '#7FFF00', '#FF0000']
type FrustumExtent = { near?: number; far?: number; width?: number; left?: number; right?: number; top?: number; bottom?: number }
export function sameFrustum(left: FrustumExtent, right: FrustumExtent) {
  return (['width', 'left', 'right', 'top', 'bottom'] as const).every(key => left[key] === right[key])
}
export function captureSize(width: number, height: number) {
  const pixels = width * height
  return { pixels, warning: pixels > 16_000_000, blocked: pixels > 64_000_000 }
}
export function nestedThematicGroups<T extends { group_id?: string | null; group_name?: string | null; visible: boolean }>(layers: T[]) {
  return [...new Set(layers.map(layer => layer.group_id).filter(Boolean))].map(id => {
    const members = layers.filter(layer => layer.group_id === id)
    const count = members.filter(layer => layer.visible).length
    return { id: id!, name: members[0]?.group_name ?? '未命名区域组', layers: members,
      visibility: count === 0 ? false : count === members.length ? true : 'mixed' as const }
  })
}
export function oemRoute(hash: string): { page: 'home' | 'flood' | 'tasks' | 'select' | 'compare'; taskId?: string; batchId?: string } {
  const parts = hash.replace(/^#\//, '').split('/')
  if (parts[0] === 'simulation' && parts[1] === 'flood') return { page: 'flood' }
  if (parts[0] !== 'simulation' || parts[1] !== 'oem') return { page: 'home' }
  if (!parts[2]) return { page: 'tasks' }
  const taskId = decodeURIComponent(parts[2])
  return parts[3] === 'compare' && parts[4]
    ? { page: 'compare', taskId, batchId: decodeURIComponent(parts[4]) }
    : { page: 'select', taskId }
}
