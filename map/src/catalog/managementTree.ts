import { request } from '../api/api.ts'
import type { AssetRecord, AssetReference, LayerRecord, Page } from '../layers/types'

export type TreeKind = 'layers' | 'assets'
export interface TreeNode {
  id: string; name: string; node_type: 'folder' | 'layer' | 'asset'; count: number
  scope: Record<string, string>; record_id?: string; record?: AssetRecord | LayerRecord; historical?: boolean
}
export interface SelectionRule { node: string; selected: boolean }
export interface TreeSelection {
  kind: TreeKind; rules: SelectionRule[]; query?: Record<string, string>; nodes?: string[]
  action?: 'attach' | 'detach' | 'show' | 'hide' | 'delete'; preview_token?: string
}
export interface SelectionPreview {
  count: number; task_ids: string[]; ordinary_count: number; preview_token: string; node_counts: Record<string, number>
  blocked: { id: string; node: string; name: string; references: AssetReference[]; protected: boolean }[]
}
export function getTree(kind: TreeKind, filters: Record<string, string>, parent = '', page = 1, signal?: AbortSignal) {
  return request<Page<TreeNode>>(`/api/management/tree?${new URLSearchParams({ ...filters, kind, parent, page: String(page) })}`, { signal })
}
export const previewTreeSelection = (body: TreeSelection) => request<SelectionPreview>('/api/management/selection-preview', {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
})
export const applyTreeSelection = (body: TreeSelection) => request<{ count: number; failed?: string[] }>('/api/management/selection', {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
})
