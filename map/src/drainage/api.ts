import { request } from '../api/api'
import type { DrainageInput, DrainageModel, DrainageRun, DrainageSummary, DrainagePackage } from './types'

export const getDrainageModel = (signal?: AbortSignal) => request<DrainageModel>('/api/drainage/model', { signal })
export const getDrainageRuns = (signal?: AbortSignal) => request<DrainageSummary[]>('/api/drainage/runs', { signal })
export const getDrainageRun = (id: string, signal?: AbortSignal) => request<DrainageRun>(`/api/drainage/runs/${encodeURIComponent(id)}`, { signal })
export const createDrainageRun = (input: DrainageInput, signal?: AbortSignal) => request<DrainageRun>('/api/drainage/runs', {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(input), signal,
})
export const getDrainagePackages = (signal?: AbortSignal) => request<DrainagePackage[]>('/api/drainage/packages', { signal })
export const uploadDrainagePackage = (file: File, signal?: AbortSignal) => {
  const data = new FormData()
  data.append('file', file)
  return request<DrainagePackage>('/api/drainage/packages', { method: 'POST', body: data, signal })
}
