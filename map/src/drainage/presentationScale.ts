export type DrainageViewMode = 'surface' | 'raised' | 'underground' | 'road-water'
export interface DrainagePresentation { mode: DrainageViewMode; columns: boolean }
export const MAX_STORAGE_COLUMNS = 32
export const PIPE_LIFT_M = 6
export const SCHEMATIC_DEPTH_M = 18
// Display encodings only. These values must never enter the hydraulic model.
export const pipeDisplayRadius = (diameter = .6) => Math.max(1.4, Math.min(7, diameter * 3))
export const storageDisplayHeight = (volume: number) => Math.min(100, 4 * Math.cbrt(Math.max(0, Number.isFinite(volume) ? volume : 0)))
/** Qualitative display index only: not surface hydraulics, depth or a water balance. */
export function roadWaterAppearance(startVolume = 0, endVolume = 0) {
  const finite = (value: number) => Number.isFinite(value) ? Math.max(0, value) : 0
  const volume = (finite(startVolume) + finite(endVolume)) / 2
  const intensity = Math.min(1, Math.log1p(volume) / Math.log1p(2000))
  const band = Math.round(intensity * 4) / 4
  return { visible: volume > .1, intensity, width_m: 12 + 20 * band, lift_m: .08 + .72 * band }
}
export function largestStorageNodes<T extends { node_id: string; storage_m3: number }>(nodes: T[]) {
  return nodes.filter(node => Number.isFinite(node.storage_m3) && node.storage_m3 > .1)
    .slice().sort((a, b) => b.storage_m3 - a.storage_m3 || a.node_id.localeCompare(b.node_id))
    .slice(0, MAX_STORAGE_COLUMNS)
}
