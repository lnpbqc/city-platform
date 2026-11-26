import type { GeometryDocument, MapViewportFeature } from '../layers/types'
import { vertexCount } from './tileGeometry.ts'

export type Bounds = [number, number, number, number]
const windows = ([w, s, e, n]: Bounds): Bounds[] => w <= e ? [[w, s, e, n]] : [[w, s, 180, n], [-180, s, e, n]]
export function coversBounds(outer: Bounds, inner: Bounds) {
  return windows(inner).every(part => windows(outer).some(area => area[0] <= part[0] && area[1] <= part[1] && area[2] >= part[2] && area[3] >= part[3]))
}
export function expandBounds([w, s, e, n]: Bounds): Bounds {
  const width = (e - w + 360) % 360 || 360
  if (width * 1.5 >= 360) return [-180, Math.max(-90, s - (n - s) / 4), 180, Math.min(90, n + (n - s) / 4)]
  const wrap = (x: number) => ((x + 180) % 360 + 360) % 360 - 180
  return [wrap(w - width / 4), Math.max(-90, s - (n - s) / 4), wrap(e + width / 4), Math.min(90, n + (n - s) / 4)]
}
export function isBuilding(feature: MapViewportFeature) {
  const height = feature.properties?.map_extrude_height_m
  return ['Polygon', 'MultiPolygon'].includes(feature.geometry?.type ?? '') && typeof height === 'number' && Number.isFinite(height) && height > 0 && height <= 1000
}
export function geometryBounds(geometry: GeometryDocument): Bounds {
  const values: number[][] = []
  const visit = (value: unknown) => {
    if (!Array.isArray(value)) return
    if (typeof value[0] === 'number') values.push(value as number[])
    else value.forEach(visit)
  }
  const collect = (part: GeometryDocument) => {
    visit(part.coordinates)
    part.geometries?.forEach(collect)
  }
  collect(geometry)
  const box = values.reduce<Bounds>((box, p) => [Math.min(box[0], p[0]!), Math.min(box[1], p[1]!), Math.max(box[2], p[0]!), Math.max(box[3], p[1]!)], [180, 90, -180, -90])
  const longitudes = values.map(p => p[0]!).sort((a, b) => a - b)
  let gap = -1
  for (let index = 0; index < longitudes.length; index++) {
    const next = longitudes[(index + 1) % longitudes.length]!
    const width = next - longitudes[index]! + (index === longitudes.length - 1 ? 360 : 0)
    if (width > gap) { gap = width; box[0] = next; box[2] = longitudes[index]! }
  }
  return box
}
export function intersectsBounds(a: Bounds, b: Bounds) {
  return windows(a).some(left => windows(b).some(right => left[0] <= right[2] && left[2] >= right[0] && left[1] <= right[3] && left[3] >= right[1]))
}
export function featureMeasure(feature: MapViewportFeature) {
  return { signature: JSON.stringify([feature.geometry, ['Polygon', 'MultiPolygon'].includes(feature.geometry.type) ? feature.properties.map_extrude_height_m : null]),
    bytes: new TextEncoder().encode(JSON.stringify(feature)).length, vertices: vertexCount(feature.geometry), bounds: geometryBounds(feature.geometry) }
}
