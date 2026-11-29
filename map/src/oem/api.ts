import { request } from '../api/api.ts'
import type { Page } from '../layers/types'
import type { OemTask, OemBatch, OemGroup, OemComparison, OemClass, DeletionPreview, OemOperation, ImagePlacement, PlacementPreview, TaskDeletionPreview, OemModel, OemModelId, OemResult, ResultChoicePreview } from './types'

const json = (body: unknown, method = 'POST'): RequestInit => ({ method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
export const getOemTasks = (page = 1) => request<Page<OemTask>>(`/api/oem/tasks?page=${page}`)
export const createOemTask = (name: string) => request<OemTask>('/api/oem/tasks', json({ name }))
export const getOemTask = (id: string) => request<OemTask>(`/api/oem/tasks/${id}`)
export const renameOemTask = (id: string, name: string) => request<OemTask>(`/api/oem/tasks/${id}`, json({ name }, 'PATCH'))
export const getOemBatches = (id: string) => request<OemBatch[]>(`/api/oem/tasks/${id}/batches`)
export const getOemBatch = (id: string) => request<OemBatch>(`/api/oem/batches/${id}`)
export const getOemModels = () => request<OemModel[]>('/api/oem/models')
export const createOemResult = (id: string, model_id: OemModelId, key: string) => request<OemResult>(`/api/oem/batches/${id}/results`,
  { ...json({ model_id }), headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key } })
export const actOemResult = (id: string, action: 'cancel' | 'retry') => request<OemResult>(`/api/oem/results/${id}/${action}`, { method: 'POST' })
export const getResultChoicePreview = (id: string, keep_result_id: string) => request<ResultChoicePreview>(`/api/oem/batches/${id}/result-choice-preview`, json({ keep_result_id }))
export const chooseOemResult = (id: string, keep_result_id: string, preview_token: string, key: string) => request<OemOperation>(`/api/oem/batches/${id}/result-choice`,
  { ...json({ keep_result_id, preview_token }), headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key } })
export const prepareOemBatch = (id: string, form: FormData, signal: AbortSignal, key: string) => request<OemBatch>(`/api/oem/tasks/${id}/batches`, { method: 'POST', body: form, signal, headers: { 'Idempotency-Key': key } })
export const actOemBatch = (id: string, action: 'submit' | 'cancel' | 'retry') => request<OemBatch>(`/api/oem/batches/${id}/${action}`, { method: 'POST' })
export const getOemGroups = () => request<OemGroup[]>('/api/oem/groups')
export const renameOemGroup = (id: string, name: string) => request<OemGroup>(`/api/oem/groups/${id}`, json({ name }, 'PATCH'))
export const publishOemBatch = (id: string, body: { group_id?: string; name?: string; expected_version: number; result_id?: string }, key: string) => request<OemGroup>(`/api/oem/batches/${id}/publish`,
  { ...json(body), headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key } })
export const getOemComparison = (target: { batch_id: string; result_id?: string } | { group_id: string; version: number }, signal?: AbortSignal) => request<OemComparison>(`/api/oem/comparison?${new URLSearchParams(Object.entries(target).map(([key, value]) => [key, String(value)]))}`, { signal })
export const getOemStatus = () => request<{ configured: boolean; classes: OemClass[] }>('/api/oem/status')
export const getDeletionPreview = (kind: 'tasks' | 'batches', id: string) => request<DeletionPreview>(`/api/oem/${kind}/${id}/deletion-preview`)
export const deleteOem = (preview: DeletionPreview, key: string) => request<OemOperation>(`/api/oem/${preview.kind}/${preview.id}`,
  { ...json({ preview_token: preview.preview_token }, 'DELETE'), headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key } })
export const getOemOperations = () => request<OemOperation[]>('/api/oem/operations')
export const getOemOperation = (id: string) => request<OemOperation>(`/api/oem/operations/${id}`)
export const retryOemOperation = (id: string) => request<OemOperation>(`/api/oem/operations/${id}/retry`, { method: 'POST' })
export const uploadOemImage = (id: string, file: File, signal: AbortSignal, key: string) => {
  const body = new FormData(); body.append('file', file)
  return request<OemBatch>(`/api/oem/tasks/${id}/images`, { method: 'POST', body, signal, headers: { 'Idempotency-Key': key } })
}
export const previewPlacement = (id: string, body: ImagePlacement) => request<PlacementPreview>(`/api/oem/batches/${id}/placement-preview`, json(body))
export const prepareUploadedImage = (id: string, body: ImagePlacement) => request<OemBatch>(`/api/oem/batches/${id}/prepare-image`, json(body))
export const previewOemTasks = (selection: { ids?: string[]; all?: boolean }) => request<TaskDeletionPreview>('/api/oem/task-deletion-preview', json(selection))
export const deleteOemTasks = (preview: TaskDeletionPreview, key: string) => request<OemOperation[]>('/api/oem/tasks', {
  ...json({ ids: preview.ids, preview_token: preview.preview_token }, 'DELETE'), headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key },
})
