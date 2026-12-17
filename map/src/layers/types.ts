import type { DisplayKind, DisplaySummary } from '../map/displayRules'
import { heightStops, type HeightHeatmap } from '../map/heightHeatmap.ts'
export interface RenderDescriptor {
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
  key?: string
  url?: string | null
  profile?: string
  recipe?: string
  manifest?: { bounds: number[]; minzoom: number; maxzoom: number; source_layer: string; contains_roads?: boolean } | null
  stage?: string
  error?: string | null
  byte_size?: number | null
  source_state?: string
  source_expires_at?: string | null
}
export type LayerKind = 'geojson' | '3dtiles'
export interface TilesGroundAnchor { longitude: number; latitude: number; height: number }
export interface TilesPlacement {
  tiles_height_offset_m?: number
  tiles_ground_anchor?: TilesGroundAnchor | null
  tiles_align_to_terrain?: boolean | null
}
export const tilesPlacement = (state: TilesPlacement & { tiles_calibrated?: boolean }, defaultAlign: boolean | null = null): Required<TilesPlacement> => state.tiles_calibrated ? ({
  tiles_height_offset_m: 0, tiles_ground_anchor: null, tiles_align_to_terrain: false,
}) : ({
  tiles_height_offset_m: state.tiles_height_offset_m ?? 0,
  tiles_ground_anchor: state.tiles_ground_anchor ? { ...state.tiles_ground_anchor } : null,
  tiles_align_to_terrain: state.tiles_align_to_terrain ?? defaultAlign,
})
export function sameTilesPlacement(left: TilesPlacement, right: TilesPlacement) {
  const a = left.tiles_ground_anchor, b = right.tiles_ground_anchor
  return (left.tiles_height_offset_m ?? 0) === (right.tiles_height_offset_m ?? 0)
    && (left.tiles_align_to_terrain ?? true) === (right.tiles_align_to_terrain ?? true)
    && a?.longitude === b?.longitude && a?.latitude === b?.latitude && a?.height === b?.height
}

export interface LayerRecord extends TilesPlacement {
  building_display?: 'model' | 'heatmap'
  origin?: 'ordinary' | 'simulation'
  task_id?: string | null
  display_summary?: DisplaySummary | null
  id: string
  name: string
  category: string
  group_id?: string | null
  group_name?: string | null
  class_id?: number | null
  type: LayerKind
  url: string
  source: string
  created_at?: string
  asset_id?: string | null
  asset_version?: string | null
  asset_source_kind?: 'default' | 'upload' | 'external' | 'generated' | null
  tiles_calibrated?: boolean
  tiles_calibration_allowed?: boolean
  tiles_revision?: number
  tiles_terrain_anchor?: TilesGroundAnchor | null
  map_attached?: boolean
  map_visible?: boolean
  map_opacity?: number
  road_max_level?: number
}
export type LayerInput = Omit<LayerRecord, 'id' | 'created_at' | 'asset_id' | 'asset_version' | 'asset_source_kind' | 'tiles_calibrated' | 'tiles_calibration_allowed' | 'tiles_revision' | 'tiles_terrain_anchor' | keyof LayerMapState>
export interface LayerMapState extends TilesPlacement {
  map_attached: boolean
  map_visible: boolean
  map_opacity: number
  road_max_level: number
}
export interface Bookmark {
  id: string
  name: string
  kind: 'region' | 'point' | 'scene'
  region_id: string | null
  longitude: number | null
  latitude: number | null
  created_at: string
  state?: import('../router/workspaceState').WorkspaceState | null
}
export type BookmarkInput =
  | { name: string; kind: 'region'; region_id: string }
  | { name: string; kind: 'point'; longitude: number; latitude: number }
  | { name: string; kind: 'scene'; state: import('../router/workspaceState').WorkspaceState }
export type AssetReference =
  | { type: 'oem_batch' | 'oem_result' | 'oem_publication'; id: string; name: string; task_id: string }
  | { type?: 'layer'; id: string; name: string }
  | { type: 'scene' | 'run'; id: string; name: string; version: number; asset_version: string }
export interface AssetRecord {
  origin?: 'ordinary' | 'simulation'
  oem_task_id?: string | null
  oem_task_name?: string | null
  oem_batch_id?: string | null
  oem_result_id?: string | null
  oem_role?: string | null
  render?: RenderDescriptor | null
  id: string
  original_name: string | null
  type: LayerKind | 'network' | 'raster' | 'unknown'
  entry_url: string | null
  byte_size: number | null
  file_count: number | null
  uploaded_at: string | null
  discovered_at: string
  status: 'active' | 'deleting' | 'delete_error' | 'missing' | 'unsafe'
  error: string
  references: AssetReference[]
  reference_count: number
  current_version?: string
  tiles_calibrated?: boolean
  revision?: number
  tiles_terrain_anchor?: TilesGroundAnchor | null
  source_kind?: 'default' | 'upload' | 'external' | 'generated'
  protected?: boolean
  name?: string
  source?: string
  coordinate_description?: string
  bounds?: { west: number; south: number; east: number; north: number; min_height: number | null; max_height: number | null } | null
}
export interface AssetDetail extends AssetRecord {
  files: { path: string; size: number }[]
}
export interface Page<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}
export interface AssetQuery {
  page?: number
  page_size?: number
  type?: AssetRecord['type'] | ''
  status?: AssetRecord['status'] | 'ready' | ''
  q?: string
  from?: string
  to?: string
  sort?: 'byte_size' | '-byte_size' | ''
}
export type AssetFilters = Omit<AssetQuery, 'page' | 'page_size'>
export interface StatsOverview {
  storage?: { source_bytes: number; render_bytes: number; database_bytes: number; temporary_bytes: number } | null
  asset_count: number
  object_count: number
  run_count: number
  total_byte_size: number
  assets_by_type: Record<string, number>
  assets_added_last_7_days: number
}
export interface UploadLimits {
  geojson_max_bytes: number
  zip_max_bytes: number
  zip_expanded_max_bytes: number
  zip_max_entries: number
}
export interface AssetRegisterInput {
  name: string
  type: LayerKind | 'network'
  location: string
  source?: string
  coordinate_description?: string
}
export interface AssetVersionRecord {
  display_summary?: DisplaySummary | null
  render?: RenderDescriptor | null
  tiles_calibrated?: boolean
  revision?: number
  tiles_terrain_anchor?: TilesGroundAnchor | null
  asset_id: string
  version: string
  name: string
  type: AssetRecord['type']
  source_kind: 'default' | 'upload' | 'external' | 'generated'
  protected: boolean
  source: string
  coordinate_description: string
  entry_url: string | null
  byte_size: number | null
  file_count: number | null
  files: { path: string; size: number }[]
  bounds: Exclude<AssetRecord['bounds'], undefined>
  status: 'ready' | 'missing' | 'unsafe'
  created_at: string
}
export interface LayerCatalogRecord extends Omit<LayerRecord, 'type' | 'url'> {
  render?: RenderDescriptor | null
  type: LayerKind | 'basemap'
  url: string | null
  asset: { asset_id: string; version: string } | null
  builtin: boolean
  campus: CampusKey | null
  static: boolean
  orderable: boolean
  object_count: number | null
  unit: string | null
  legend: { label: string; color: string; value?: string | number | null }[]
  order: number
}
export interface MapLayer extends LayerRecord {
  heightHeatmap?: HeightHeatmap
  flatBuildingPreview?: boolean
  tilesModelOrigin?: TilesGroundAnchor | null
  tilesTerrainNotice?: string
  render?: RenderDescriptor | null
  builtin: boolean
  attached: boolean
  visible: boolean
  opacity: number
  status: 'idle' | 'loading' | 'ready' | 'error'
  error: string
  color: string
  object_count?: number | null
  unit?: string | null
  legend?: LayerCatalogRecord['legend']
  order?: number
  orderable?: boolean
  campus?: CampusKey | null
  static?: boolean
  progress?: number | null
  loadPhase?: string
  traceId?: string
  errorCode?: string
}
export interface MapLayerReference {
  layer_id: string
  asset_id: string
  version: string
  campus?: string
}
export interface MapViewportFeature {
  type: 'Feature'
  id: string
  geometry: GeometryDocument
  properties: Record<string, unknown>
  __object: { object_id: string; feature_index: number; asset: { asset_id: string; version: string }; weight: number; source_object_ids?: string[] }
  __display?: { kind?: DisplayKind; road_class?: string; road_rank?: number; poi_category?: string; priority?: number; name?: string }
}
export interface MapViewportResult {
  buildings_only?: boolean
  type: 'FeatureCollection'
  features: MapViewportFeature[]
  truncated: boolean
}
export type NearbyPointKind = 'poi' | 'point'
export interface NearbyPoi extends ObjectRecord { distance_m: number; layer_id: string }

export interface Selection {
  title: string
  layerName: string
  properties: Record<string, unknown>
  resourceType?: LayerKind
  objectId?: string
  layerId?: string
  asset?: { asset_id: string; version: string }
  object?: ObjectRecord | null
  detailLoading?: boolean
  detailError?: string
}
export interface GeometryDocument {
  type: 'Point' | 'MultiPoint' | 'LineString' | 'MultiLineString' | 'Polygon' | 'MultiPolygon' | 'GeometryCollection'
  coordinates?: unknown[] | null
  geometries?: GeometryDocument[] | null
}
export interface ObjectRecord {
  display_kind?: DisplayKind
  object_id: string
  asset: { asset_id: string; version: string }
  layer_id: string | null
  type: string
  name: string | null
  height_m: number | null
  level: string | null
  semantic_source: string
  confidence: number | null
  coordinates: number[] | null
  geometry: GeometryDocument | null
  properties: Record<string, unknown>
  feature_index: number | null
  temporal?: import('../temporal/temporalTypes').ObjectTemporal | null
}
export interface ObjectQuery {
  asset_id?: string
  version?: string
  layer_id?: string
  campus?: CampusKey
  type?: string
  q?: string
  bbox?: string
  time?: string
  resolution?: import('../temporal/temporalTypes').TimeResolution
  page?: number
  page_size?: number
}
export interface ObjectSummary {
  total: number
  types: { type: string; count: number; area_m2: number | null; min_height_m: number | null; max_height_m: number | null }[]
}
const sampleTemplates: LayerRecord[] = [
  {
    id: 'campus-buildings',
    name: '校园建筑白模',
    category: '三维建筑',
    type: 'geojson',
    url: '/samples/campus-buildings.geojson',
    source: 'OSM公开轮廓 · 高度含估计 · 非测绘模型',
  },
  {
    id: 'demo-buildings',
    name: '三维建筑小样',
    category: '三维模型',
    type: '3dtiles',
    url: '/samples/buildings/tileset.json',
    source: '合成演示 · 非真实建筑',
  },
]
export function samplesForCampus(key: CampusKey): LayerRecord[] {
  const campus = campuses.find((item) => item.key === key)!
  return sampleTemplates.map((record) => ({
    ...record,
    campus: key,
    url: record.url.replace('/samples/', `/samples/${key}/`),
    source: `${campus.shortName} · ${record.source}`,
  }))
}
export const samples = samplesForCampus(defaultCampus.key)
export function mapLayer(record: LayerRecord | LayerCatalogRecord, builtin = false): MapLayer {
  const catalog = 'asset' in record ? record : undefined
  return {
    ...record,
    type: record.type === 'basemap' ? 'geojson' : record.type,
    url: record.url ?? '',
    asset_id: catalog ? catalog.asset?.asset_id ?? null : record.asset_id,
    asset_version: catalog ? catalog.asset?.version ?? null : record.asset_version,
    builtin: catalog?.builtin ?? builtin,
    attached: false,
    visible: record.map_visible ?? true,
    opacity: record.map_opacity ?? 1,
    road_max_level: record.road_max_level ?? 2,
    ...(record.type === '3dtiles' ? tilesPlacement(record) : {}),
    status: 'idle',
    error: '',
    color:
      catalog?.legend?.[0]?.color ?? (record.id === 'demo-roads'
        ? '#e2a23b'
        : record.id === 'demo-areas'
          ? '#36b9ba'
          : record.type === '3dtiles' || record.id === 'campus-buildings'
            ? '#9eafc1'
            : '#347af0'),
    ...(record.building_display === 'heatmap' ? { unit: '米', legend: [...heightStops, { label: '缺测', color: 'transparent' }] } : {}),
  }
}
import { campuses, defaultCampus, type CampusKey } from '../map/campuses.ts'
