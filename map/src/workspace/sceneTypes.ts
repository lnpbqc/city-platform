import type { CameraState } from '../map/mapNavigation'
import type { TilesPlacement } from '../layers/types'

export interface AssetVersionRef { asset_id: string; version: string }
export interface SceneLayerState extends TilesPlacement {
  building_display?: 'model' | 'heatmap'
  layer_id: string
  name?: string
  category?: string
  group_id?: string | null
  group_name?: string | null
  class_id?: number | null
  asset: AssetVersionRef | null
  map_attached: boolean
  map_visible: boolean
  map_opacity: number
  road_max_level?: number
  order: number
}
export interface SceneInput {
  name: string
  camera: CameraState
  layers: SceneLayerState[]
  network: null
  origin: string | null
  destination: string | null
  blocked_edges: string[]
  params: { mode: 'car' }
  seed: number
  current_time: string | null
  run_id: string | null
}
export interface SceneRecord extends SceneInput {
  id: string
  version: number
  created_at: string
  updated_at: string
}
