export interface OemTask { id: string; name: string; group_id: string | null; created_at: string }
export interface OemBatch {
  id: string; task_id: string; status: 'positioning' | 'prepared' | 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
  stage: string; progress: number; error: string; input_asset_id: string; result_asset_id: string | null
  bounds: number[] | null; pixels: number; warning: string; published_groups: string[]
  original_asset_id?: string | null
  image_info?: { width: number; height: number; format: string; has_georeference: boolean }
  image_url?: string
  georeference?: ImagePlacement & { errors_m: number[]; rmse_m: number }
  source: { provider: string; level: number }; created_at: string
  stats?: OemClass[]
  classes?: OemClass[]
}
export interface OemClass { id: number; name: string; color: string; area_m2?: number; ratio?: number; count?: number }
export interface OemGroup {
  id: string; task_id: string; name: string; version: number; bounds: number[] | null; batches: string[]; stats: OemClass[]
  layers: { id: string; name: string; class_id: number; asset_id: string; asset_version: string; url: string; color: string }[]
}
export interface OemComparison { bounds: number[]; classes: OemClass[]; original_url: string; result_url: string | null }

export interface ControlPoint { x: number; y: number; longitude: number; latitude: number }
export interface ImagePlacement { mode: 'embedded' | 'control_points'; points?: ControlPoint[]; geometry?: import('../layers/types').GeometryDocument | null }
export interface PlacementPreview { bounds: number[]; overlay_bounds: number[]; overlay_url: string; errors_m: number[]; rmse_m: number }
export interface DeletionPreview {
  kind: 'tasks' | 'batches'; id: string; task_id: string; name: string; batch_count: number; layer_count: number
  group_version: number; published: boolean; preview_token: string
  cleanup_assets: { id: string; name: string }[]
  retained_assets: { id: string; name: string; references: import('../layers/types').AssetReference[] }[]
}
export interface OemOperation {
  id: string; task_id: string; target_id: string; kind: 'tasks' | 'batches'; status: 'queued' | 'running' | 'succeeded' | 'failed'
  stage: string; error: string; detail: { committed: boolean; preview: DeletionPreview; cleanup_pending: string[]; remote_jobs: string[] }
}
export interface TaskDeletionPreview { ids: string[]; tasks: DeletionPreview[]; preview_token: string; task_count: number; batch_count: number; layer_count: number }
