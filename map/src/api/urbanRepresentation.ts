import { ApiError, request } from './api.ts'

export interface RepresentationRuntimeInfo {
  available: boolean
  code?: string
  message: string
  type?: string
  adapter?: string | null
}

export interface RepresentationTask {
  id: string
  name: string
  unit?: string
}

export interface RepresentationProtocol {
  mode?: string
  description?: string
  default_seed?: number
  holdout?: { name?: string; expected_count?: number; selector?: Record<string, unknown> }
  [key: string]: unknown
}

export interface RepresentationValidationCheck {
  id?: string
  label?: string
  passed?: boolean
  detail?: string
}

export interface RepresentationValidation {
  standard?: string
  passed?: boolean
  checks?: RepresentationValidationCheck[]
  warnings?: string[]
  verified_files?: number
}

export interface RepresentationPackageRef {
  id: string
  name: string
  version: string
  model_id?: string
  dataset_id?: string
  row_count?: number
}

export interface RepresentationInputContract {
  schema_id?: string
  entity?: { type?: string; id_field?: string }
  row_count?: number
  required_features?: string[]
  accepted_datasets?: Array<{ dataset_id: string; version?: string }>
  features?: Array<{ name: string; path: string; format?: string; shape?: number[]; dtype?: string }>
  id_order?: { path?: string; format?: string; column?: string } | null
  spatial?: { path?: string; format?: string; id_field?: string; per_entity?: boolean; crs?: string } | null
  [key: string]: unknown
}

export interface RepresentationModelPackage {
  id: string
  kind: 'model'
  model_id: string
  version: string
  name: string
  description: string
  schema_version: string
  input_schema: string
  tasks: RepresentationTask[]
  runtime: RepresentationRuntimeInfo
  evaluation_protocol?: RepresentationProtocol | null
  compatible_data: RepresentationPackageRef[]
  run_count?: number
  has_model_card: boolean
  size_bytes: number
  source_filename: string
  archive_sha256: string
  created_at: string
  validated_at: string
}

export interface RepresentationModelPackageDetail extends RepresentationModelPackage {
  manifest: Record<string, unknown>
  validation: RepresentationValidation
  input_contract: RepresentationInputContract
  training_data?: Array<{ dataset_id: string; version?: string }>
}

export interface RepresentationDataPackage {
  id: string
  kind: 'dataset'
  dataset_id: string
  version: string
  name: string
  description: string
  schema_version: string
  input_schema: string
  row_count: number
  tasks: RepresentationTask[]
  label_tasks: string[]
  has_labels: boolean
  has_geometry: boolean
  feature_names: string[]
  compatible_models: RepresentationPackageRef[]
  run_count?: number
  size_bytes: number
  source_filename: string
  archive_sha256: string
  created_at: string
  validated_at: string
}

export interface RepresentationDataPackageDetail extends RepresentationDataPackage {
  manifest: Record<string, unknown>
  validation: RepresentationValidation
  input_contract: RepresentationInputContract
}

export interface RepresentationPackagePolicy {
  schema_version: string
  accepted_extensions: string[]
  archive_max_bytes: number
  expanded_max_bytes: number
  max_entries: number
  name_max_length: number
  description_max_length: number
  runtime: RepresentationRuntimeInfo
}

export interface RepresentationUploadResult {
  item: RepresentationModelPackageDetail | RepresentationDataPackageDetail
  deduplicated: boolean
}

export interface RepresentationDeleteResult {
  deleted: boolean
  kind: 'model' | 'dataset'
  id: string
  name: string
  natural_id: string
  version: string
  deleted_runs: number
  cleanup_warnings: string[]
}

export interface RepresentationCompatibilityCheck {
  id: string
  label: string
  passed: boolean
  detail?: string
}

export interface RepresentationCompatibility {
  model: RepresentationPackageRef
  data: RepresentationPackageRef
  compatible: boolean
  checks: RepresentationCompatibilityCheck[]
  reasons: string[]
  warnings: string[]
  runtime: RepresentationRuntimeInfo
  can_infer: boolean
  can_evaluate: boolean
  blocked_reasons: string[]
  evaluation_tasks: string[]
  common_tasks: string[]
  protocol?: RepresentationProtocol | null
}

export interface RepresentationRunMetric {
  n: number
  mae: number
  rmse: number
  r2: number
}

export interface RepresentationRunDocument {
  id: string
  mode: 'infer' | 'evaluate'
  status: 'queued' | 'running' | 'succeeded' | 'failed'
  scope?: { type?: string; name?: string; n?: number }
  seed?: number
  tasks: string[]
  model?: RepresentationPackageRef & { model_id?: string }
  data?: RepresentationPackageRef & { dataset_id?: string }
  grid_count?: number
  created_at?: string | null
  started_at?: string | null
  finished_at?: string | null
  metrics?: Record<string, RepresentationRunMetric> | null
  error?: string | null
  predictions_url?: string
  input_snapshot?: Record<string, unknown>
  result?: Record<string, unknown> | null
}

export interface RepresentationPredictionRow {
  task: string
  grid_id: string
  seed: number
  raw_prediction: number
  prediction: number
  reference?: number
  error?: number
  absolute_error?: number
}

export interface RepresentationPredictionResponse {
  columns: string[]
  rows: RepresentationPredictionRow[]
}

export interface RepresentationMapStop {
  position: number
  error: number
}

export interface RepresentationMapScale {
  method: string
  task: string
  error_scale: number
  count: number
  stops: RepresentationMapStop[]
}

export type RepresentationMapResponse = GeoJSON.FeatureCollection & {
  urban_scale?: RepresentationMapScale
}

export interface RepresentationGridCell {
  gridId: string
  geometry: GeoJSON.Geometry
  prediction: number | null
  reference: number | null
  error: number | null
  score: number | null
}

export interface RepresentationGridMapState {
  runId: string
  taskId: string
  scope: string
  task: string
  count: number
  errorScale: number
  stops: RepresentationMapStop[]
  cells: RepresentationGridCell[]
}

export interface RepresentationUploadOptions {
  signal?: AbortSignal
  onProgress?: (loaded: number, total: number) => void
  onUploaded?: () => void
}

function uploadApiError(status: number, body: unknown, traceId: string) {
  const envelope = body && typeof body === 'object' ? body as Record<string, unknown> : {}
  const detail = envelope.detail
  const code = typeof envelope.code === 'string' ? envelope.code : 'HTTP_ERROR'
  const message = typeof envelope.message === 'string'
    ? envelope.message
    : typeof detail === 'string'
      ? detail
      : `上传失败 (${status})`
  return new ApiError(message, status, detail, code, traceId)
}

/**
 * Upload a standardized package with real transfer progress and cancellation.
 * Validation happens on the server after the bytes have arrived.
 */
export function uploadRepresentationPackage(
  kind: 'model' | 'dataset',
  payload: { name: string; description: string; file: File },
  options: RepresentationUploadOptions = {},
): Promise<RepresentationUploadResult> {
  const aborted = () => new DOMException('上传已取消', 'AbortError')
  if (options.signal?.aborted) return Promise.reject(aborted())
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    const abort = () => xhr.abort()
    const cleanup = () => {
      options.signal?.removeEventListener('abort', abort)
      xhr.onload = xhr.onerror = xhr.onabort = xhr.ontimeout = null
      xhr.upload.onprogress = xhr.upload.onload = null
    }
    xhr.open('POST', `/api/urban-representation/${kind === 'model' ? 'model-packages' : 'data-packages'}`)
    xhr.upload.onprogress = (event) => {
      options.onProgress?.(event.loaded, event.lengthComputable ? event.total : 0)
    }
    xhr.upload.onload = () => options.onUploaded?.()
    xhr.onload = () => {
      let result: unknown
      try { result = JSON.parse(xhr.responseText) } catch { /* Proxy errors may be plain text. */ }
      cleanup()
      if (xhr.status >= 200 && xhr.status < 300 && result && typeof result === 'object') {
        resolve(result as RepresentationUploadResult)
      } else {
        reject(uploadApiError(xhr.status, result, xhr.getResponseHeader('X-Trace-ID') || ''))
      }
    }
    xhr.onerror = xhr.ontimeout = () => {
      cleanup()
      reject(new ApiError('无法连接数据服务，请检查后端是否已启动', 0, null, 'NETWORK_ERROR', ''))
    }
    xhr.onabort = () => {
      cleanup()
      reject(aborted())
    }
    options.signal?.addEventListener('abort', abort, { once: true })
    const body = new FormData()
    body.set('name', payload.name.trim())
    body.set('description', payload.description.trim())
    body.set('file', payload.file)
    try { xhr.send(body) } catch {
      cleanup()
      reject(new ApiError('无法开始上传', 0, null, 'NETWORK_ERROR', ''))
    }
  })
}

export const getRepresentationPackagePolicy = (signal?: AbortSignal) =>
  request<RepresentationPackagePolicy>('/api/urban-representation/package-policy', { signal })

export const listRepresentationModelPackages = (signal?: AbortSignal) =>
  request<{ items: RepresentationModelPackage[]; total: number }>('/api/urban-representation/model-packages', { signal })

export const listRepresentationDataPackages = (signal?: AbortSignal) =>
  request<{ items: RepresentationDataPackage[]; total: number }>('/api/urban-representation/data-packages', { signal })

export const getRepresentationModelPackage = (packageId: string, signal?: AbortSignal) =>
  request<RepresentationModelPackageDetail>(`/api/urban-representation/model-packages/${encodeURIComponent(packageId)}`, { signal })

export const getRepresentationDataPackage = (packageId: string, signal?: AbortSignal) =>
  request<RepresentationDataPackageDetail>(`/api/urban-representation/data-packages/${encodeURIComponent(packageId)}`, { signal })

export const deleteRepresentationModelPackage = (packageId: string, signal?: AbortSignal) =>
  request<RepresentationDeleteResult>(`/api/urban-representation/model-packages/${encodeURIComponent(packageId)}`, {
    method: 'DELETE',
    signal,
  })

export const deleteRepresentationDataPackage = (packageId: string, signal?: AbortSignal) =>
  request<RepresentationDeleteResult>(`/api/urban-representation/data-packages/${encodeURIComponent(packageId)}`, {
    method: 'DELETE',
    signal,
  })

export const getRepresentationCompatibility = (modelPackageId: string, dataPackageId: string, signal?: AbortSignal) => {
  const query = new URLSearchParams({ model_package_id: modelPackageId, data_package_id: dataPackageId })
  return request<RepresentationCompatibility>(`/api/urban-representation/compatibility?${query.toString()}`, { signal })
}

export const createRepresentationRun = (payload: {
  model_package_id: string
  data_package_id: string
  mode: 'infer' | 'evaluate'
}, signal?: AbortSignal) => request<RepresentationRunDocument>('/api/urban-representation/runs', {
  method: 'POST',
  signal,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(payload),
})

export const listRepresentationRuns = (limit = 30, signal?: AbortSignal) =>
  request<{ items: RepresentationRunDocument[]; total: number }>(`/api/urban-representation/runs?limit=${limit}`, { signal })

export const getRepresentationRun = (runId: string, signal?: AbortSignal) =>
  request<RepresentationRunDocument>(`/api/urban-representation/runs/${encodeURIComponent(runId)}`, { signal })

export const getRepresentationPredictions = (runId: string, signal?: AbortSignal) =>
  request<RepresentationPredictionResponse>(`/api/urban-representation/runs/${encodeURIComponent(runId)}/predictions?format=json`, { signal })

export function representationPredictionsDownloadUrl(runId: string) {
  return `/api/urban-representation/runs/${encodeURIComponent(runId)}/predictions?format=csv`
}

export const getRepresentationMapGeoJson = (runId: string, task: string, display: 'prediction' | 'error' | 'reference', signal?: AbortSignal) => {
  const query = new URLSearchParams({ task, display })
  return request<RepresentationMapResponse>(`/api/urban-representation/runs/${encodeURIComponent(runId)}/map?${query.toString()}`, { signal })
}
