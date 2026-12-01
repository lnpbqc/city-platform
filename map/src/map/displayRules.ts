import type { GeometryDocument, MapLayer, ObjectRecord } from '../layers/types'

export type DisplayKind = 'poi' | 'road' | 'point' | 'geometry' | 'empty'
export type DisplaySummary = Record<DisplayKind | 'normalized', number>
const roadValues = new Set(('motorway trunk primary motorway_link trunk_link primary_link secondary tertiary secondary_link tertiary_link residential unclassified living_street service footway cycleway path steps pedestrian track busway corridor').split(' '))
const poiKeys = ['amenity', 'shop', 'tourism', 'railway', 'aeroway', 'leisure', 'historic']
const pointHighways = new Set(['bus_stop', 'platform', 'elevator', 'rest_area', 'services'])

export function poiName(properties: Record<string, unknown>) {
  for (const key of ['name:zh', '名称', '名稱', 'name']) {
    const value = properties[key]
    if (typeof value !== 'string') continue
    const name = value.trim()
    if (name && !/^(?:未命名(?:\s*POI)?|其他|餐馆|餐厅|商店|学校|医院|停车场|图书馆|酒店|便利店|卫生间|restaurant|cafe|shop|school|hospital|parking|library|hotel|toilets|atm|\d+)$/i.test(name)) return name
  }
  return ''
}

export function displayKind(geometry: GeometryDocument | null | undefined, properties: Record<string, unknown> = {}): DisplayKind {
  if (!geometry) return 'empty'
  if (geometry.type === 'Point' || geometry.type === 'MultiPoint') {
    if (!poiName(properties)) return 'point'
    const category = ['category', '类别', '類別', 'fclass'].map(key => properties[key]).find(value => typeof value === 'string' && value.trim()) || ''
    const named = /餐饮|餐飲|restaurant|cafe|food|bar|pub|住宿|hotel|hostel|motel|guest_house|医疗|醫療|hospital|clinic|pharmacy|doctors|dentist|教育|school|university|college|kindergarten|library|交通|parking|station|bus|fuel|airport|购物|購物|商|mall|supermarket|convenience|shop|文旅|景点|景點|attraction|museum|viewpoint|park|garden|artwork|historic|memorial|monument|公共|police|fire_station|post_office|townhall|community_centre|toilets|drinking_water|waste|recycling/i.test(String(category))
    return poiKeys.some(key => typeof properties[key] === 'string' && String(properties[key]).trim())
      || named || properties.object_type === 'poi' || typeof properties.highway === 'string' && pointHighways.has(properties.highway) ? 'poi' : 'point'
  }
  if (geometry.type === 'LineString' || geometry.type === 'MultiLineString') {
    const highway = properties.highway || properties.fclass || ''
    return typeof highway === 'string' && roadValues.has(highway.toLowerCase()) || properties.object_type === 'road' ? 'road' : 'geometry'
  }
  return 'geometry'
}

export function objectDisplayKind(object: ObjectRecord | null | undefined): DisplayKind {
  return object?.display_kind ?? displayKind(object?.geometry ?? (object?.coordinates?.length ? { type: 'Point' } : null), object?.properties)
}
export const hasPois = (layer: Pick<MapLayer, 'display_summary'>) => (layer.display_summary?.poi ?? 0) > 0
export const hasRoads = (layer: Pick<MapLayer, 'display_summary'>) => (layer.display_summary?.road ?? 0) > 0
export function pointWeight(properties: Record<string, unknown>) {
  for (const key of ['importance', 'weight', 'priority']) {
    const value = properties[key]
    if ((typeof value === 'number' || typeof value === 'string')
      && !(typeof value === 'string' && (!value.trim() || /^[-+]?0[xob]/i.test(value.trim())))
      && Number.isFinite(Number(value))) return Number(value)
  }
  return 0
}
export function pointCell(lon: number, lat: number, mpp: number) {
  const latitude = Math.max(-85.05112878, Math.min(85.05112878, lat)) * Math.PI / 180
  const world = 2 * Math.PI * 6378137
  const size = 32 * Math.max(mpp, 1e-6) / Math.max(.01, Math.cos(latitude))
  const x = ((lon + 180) % 360 + 360) % 360 / 360 * world
  const y = (1 - Math.asinh(Math.tan(latitude)) / Math.PI) / 2 * world
  return `${Math.floor(x / size)}/${Math.floor(y / size)}`
}

export function normalizeGeometry(geometry: GeometryDocument | null | undefined): { geometry: GeometryDocument | null; normalized: number } {
  if (!geometry) return { geometry: null, normalized: 0 }
  if ('crs' in geometry) throw new Error('几何须使用 WGS84 经纬度，不接受旧式 crs 声明')
  if (!['Point', 'MultiPoint', 'LineString', 'MultiLineString', 'Polygon', 'MultiPolygon', 'GeometryCollection'].includes(geometry.type))
    throw new Error('不支持的几何类型')
  if (geometry.type === 'GeometryCollection') return { geometry, normalized: 0 }
  const coordinates = geometry.coordinates
  if (!Array.isArray(coordinates)) return { geometry, normalized: 0 }
  if (!coordinates.length) return { geometry: null, normalized: 1 }
  const memberType = ({ MultiPoint: 'Point', MultiLineString: 'LineString', MultiPolygon: 'Polygon' } as Record<string, GeometryDocument['type']>)[geometry.type]
  if (memberType) {
    let normalized = 0
    const cleaned = coordinates.flatMap(member => {
      const part = normalizeGeometry({ type: memberType, coordinates: member as unknown[] })
      normalized += part.normalized
      return part.geometry ? [part.geometry.coordinates] : []
    })
    return { geometry: cleaned.length ? { ...geometry, coordinates: cleaned } : null, normalized }
  }
  if (geometry.type === 'Polygon') {
    if (Array.isArray(coordinates[0]) && !coordinates[0].length && coordinates.slice(1).some(ring => Array.isArray(ring) && ring.length))
      throw new Error('多边形外环不能为空')
    const cleaned = coordinates.filter(ring => !Array.isArray(ring) || ring.length)
    return { geometry: cleaned.length ? { ...geometry, coordinates: cleaned } : null, normalized: coordinates.length - cleaned.length }
  }
  return { geometry, normalized: 0 }
}
