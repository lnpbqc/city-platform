import type { DrainageModel, DrainagePipe, SchemeId } from './types'

export interface TourWaypoint {
  id: string; title: string; caption: string; target: [number, number]
  heading: number; pitch: number; range_m: number; flight_s: number; hold_s: number
}
const radians = (degrees: number) => degrees * Math.PI / 180
const valid = (point: number[]) => point.length >= 2 && Number.isFinite(point[0]) && Number.isFinite(point[1])
  && Math.abs(point[0]!) <= 180 && Math.abs(point[1]!) <= 90
const distance = (a: number[], b: number[]) => Math.hypot(
  (a[0]! - b[0]!) * 111320 * Math.cos((a[1]! + b[1]!) * Math.PI / 360), (a[1]! - b[1]!) * 111320)
const roadNames = (pipe: DrainagePipe): string[] => Array.isArray(pipe.source_properties?.road_names)
  ? pipe.source_properties.road_names.filter(name => typeof name === 'string') : []
const midpoint = (pipe: DrainagePipe): [number, number] => {
  const path = pipe.geometry.coordinates
  const lengths = path.slice(1).map((point, i) => distance(path[i]!, point))
  let remaining = lengths.reduce((sum, length) => sum + length, 0) / 2
  for (let i = 0; i < lengths.length; i++) {
    if (remaining <= lengths[i]! && lengths[i]! > 0) {
      const a = path[i]!, b = path[i + 1]!, ratio = remaining / lengths[i]!
      return [a[0]! + (b[0]! - a[0]!) * ratio, a[1]! + (b[1]! - a[1]!) * ratio]
    }
    remaining -= lengths[i]!
  }
  return [path[0]![0]!, path[0]![1]!]
}

/** A repeatable shot sequence anchored to this run, independent of rain/time.
 * It is a presentation route, not a vehicle trajectory or hydraulic flow path.
 */
export function buildDrainageTour(model: DrainageModel, scheme: SchemeId): TourWaypoint[] {
  const boundary = model.boundary?.type === 'MultiPolygon'
    ? (model.boundary.coordinates as number[][][][]).flatMap(part => part[0] ?? [])
    : model.boundary?.type === 'Polygon' ? (model.boundary.coordinates as number[][][])[0] ?? [] : []
  const coordinates = boundary.filter(valid)
  const geometry = model.schemes.find(item => item.id === scheme)
  if (coordinates.length < 3 || !geometry) return []
  const west = Math.min(...coordinates.map(point => point[0]!)), east = Math.max(...coordinates.map(point => point[0]!))
  const south = Math.min(...coordinates.map(point => point[1]!)), north = Math.max(...coordinates.map(point => point[1]!))
  const center: [number, number] = [(west + east) / 2, (south + north) / 2]
  const span = distance([west, south], [east, north])
  if (span < 1 || span > 100000) return []
  const overviewRange = Math.max(900, span * 1.6)
  const detailRange = Math.max(750, Math.min(1400, span * .35))
  const pipes = geometry.pipes.filter(pipe => !pipe.is_proposed_connector
    && pipe.geometry.coordinates.length >= 2 && pipe.geometry.coordinates.every(valid))
  const declaredRoads = pipes.filter(pipe => pipe.corridor_basis === 'osm_surface_road')
  const candidates = declaredRoads.length ? declaredRoads : pipes
  const preference = (pipe: DrainagePipe) => {
    const names = roadNames(pipe)
    return names.some(name => name.includes('花城大道')) ? 10000
      : names.some(name => name.includes('华夏路')) ? 8000 : names.some(name => name.includes('临江大道')) ? 5000 : 0
  }
  const ranked = candidates.map(pipe => ({ pipe, center: midpoint(pipe) })).sort((a, b) => {
    const score = (item: typeof a) => preference(item.pipe) - distance(item.center, center)
      + Math.min(300, Number.isFinite(item.pipe.length_m) ? item.pipe.length_m : 0)
    return score(b) - score(a) || a.pipe.id.localeCompare(b.pipe.id)
  })
  const first = ranked[0]
  const sameStreet = first ? roadNames(first.pipe) : []
  const following = first ? ranked.filter(item => item !== first && distance(item.center, first.center) > 120)
    .sort((a, b) => {
      const score = (item: typeof a) => (roadNames(item.pipe).some(name => sameStreet.includes(name)) ? 10000 : 0)
        - Math.abs(distance(item.center, first.center) - 350)
      return score(b) - score(a) || a.pipe.id.localeCompare(b.pipe.id)
    })[0] : undefined
  const street = first?.center ?? center, next = following?.center ?? street
  const roadHeading = first ? (() => {
    const a = first.pipe.geometry.coordinates[0]!, b = first.pipe.geometry.coordinates.at(-1)!
    return Math.atan2((b[0]! - a[0]!) * Math.cos(street[1] * Math.PI / 180), b[1]! - a[1]!)
  })() : 0
  const shot = (id: string, title: string, caption: string, target: [number, number],
    heading: number, pitch: number, range: number, flight = 4): TourWaypoint =>
    ({ id, title, caption, target, heading, pitch: radians(pitch), range_m: range, flight_s: flight, hold_s: 2 })
  const overview = shot('overview', '片区总览', '俯瞰选区、道路布局与当前方案。', center, 0, -68, overviewRange, 3)
  const route = [overview]
  if (first) {
    route.push(shot('street', declaredRoads.length ? '沿街水面' : '管网沿线',
      declaredRoads.length ? '斜看道路淹水示意与沿街建筑。' : '观察当前管网的空间走向。', street, roadHeading, -56, detailRange))
    if (following) route.push(shot('advance', declaredRoads.length ? '道路推进' : '沿线推进',
      '顺着候选走廊移动视角；相机路线不代表水流路径。', next, roadHeading, -54, detailRange))
    route.push(shot('city-first', '建筑与水面', '从斜上方看已有三维建筑与道路，保留当前图层。', street, roadHeading - radians(40), -55, detailRange * 1.15))
    route.push(shot('city-second', '换向观察', '绕同一区域换一个方向，观察空间层次。', street, roadHeading + radians(45), -55, detailRange * 1.15))
  }
  const outlet = geometry.outlets.filter(outlet => valid(outlet.coordinate))
    .slice().sort((a, b) => a.id.localeCompare(b.id))[0]
  if (outlet) route.push(shot('outfall', /江|水道|岸/.test(outlet.name) ? '水边规划排口' : '规划排口',
    '查看本方案的规划出口；位置、外排与淹水效果仍按原演示假设。',
    [outlet.coordinate[0]!, outlet.coordinate[1]!], radians(20), -58, detailRange * 1.1))
  route.push({ ...overview, id: 'return', title: '返回总览', caption: '漫游结束后停在全区视角，继续自由查看。' })
  return route
}
