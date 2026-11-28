export interface OemTask { id: string; name: string; group_id: string | null; created_at: string }
export type OemModelId = 'fasterseg' | 'sparsemask'
export interface OemModel { id: OemModelId; name: string; model_version: string; available: boolean | null; error: string }
export interface OemResult {
  id: string; batch_id: string; input_asset_id: string; result_asset_id: string | null
  model_id: OemModelId; model_version: string; status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
  stage: string; progress: number; error: string; created_at: string; stats?: OemClass[]
}
export interface OemBatch {
  id: string; task_id: string; status: 'positioning' | 'prepared' | 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
  stage: string; progress: number; error: string; input_asset_id: string; result_asset_id: string | null
  bounds: number[] | null; pixels: number; warning: string; published_groups: string[]
  original_asset_id?: string | null
  placement_revision?: number
  image_info?: { width: number; height: number; format: string; has_georeference: boolean }
  image_url?: string
  georeference?: ImagePlacement & { errors_m: number[]; rmse_m: number }
  source: { provider: string; level: number }; created_at: string
  stats?: OemClass[]
  classes?: OemClass[]
  current_result_id?: string | null; pending_result_id?: string | null; active_result_id?: string | null; results?: OemResult[]
}
export interface OemClass { id: number; name: string; color: string; area_m2?: number; ratio?: number; count?: number }
export interface OemGroup {
  id: string; task_id: string; name: string; version: number; bounds: number[] | null; batches: string[]; stats: OemClass[]
  layers: { id: string; name: string; class_id: number; asset_id: string; asset_version: string; url: string; color: string }[]
  contributions?: { batch_id: string; result_id: string | null; model_id: OemModelId; model_version: string }[]
}
export interface OemComparison { bounds: number[]; classes: OemClass[]; original_url: string; result_url: string | null; model_id?: OemModelId | null; model_name?: string }
export interface OemComparisonPane { id: string; title: string; url: string | null; label?: string; choice?: string; error?: string }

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
  id: string; task_id: string; target_id: string; kind: 'tasks' | 'batches' | 'result_choice'; status: 'queued' | 'running' | 'succeeded' | 'failed'
  stage: string; error: string; detail: { committed: boolean; preview: DeletionPreview | ResultChoicePreview; cleanup_pending: string[]; remote_jobs: string[] }
}
export interface ResultChoicePreview {
  name: string; batch_id: string; keep_result_id: string; discard_result_id: string
  current_result_id: string; pending_result_id: string; will_publish: boolean; group_version: number; preview_token: string
  cleanup_assets: { id: string; name: string }[]
  retained_assets: { id: string; name: string; references: import('../layers/types').AssetReference[] }[]
}
export interface TaskDeletionPreview { ids: string[]; tasks: DeletionPreview[]; preview_token: string; task_count: number; batch_count: number; layer_count: number }
