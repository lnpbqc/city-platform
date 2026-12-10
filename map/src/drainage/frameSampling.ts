import type { DrainageFrame } from './types'

function blend(a: unknown, b: unknown, ratio: number): unknown {
  if (typeof a === 'number' && typeof b === 'number') return Math.max(0, a + (b - a) * ratio)
  if (Array.isArray(a) && Array.isArray(b)) {
    const key = ['outlet_id', 'pipe_id', 'node_id', 'facility_id'].find(name => a[0] && name in Object(a[0]))
    if (!key) return structuredClone(ratio < .5 ? a : b)
    const next = new Map(b.map(item => [item[key], item]))
    return a.map(item => blend(item, next.get(item[key]) ?? item, ratio))
  }
  if (a && b && typeof a === 'object' && typeof b === 'object') {
    const left = a as Record<string, unknown>, right = b as Record<string, unknown>
    return Object.fromEntries([...new Set([...Object.keys(left), ...Object.keys(right)])].map(key => [key, blend(left[key], right[key], ratio)]))
  }
  return structuredClone(ratio < .5 ? a : b)
}
function empty(value: unknown): unknown {
  if (typeof value === 'number') return 0
  if (typeof value === 'boolean') return false
  if (Array.isArray(value)) return value.map(empty)
  if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, empty(item)]))
  return value
}

/** Interpolate saved output for display only. Never advances or modifies the solver. */
export function sampleDrainageFrame(frames: DrainageFrame[], elapsed: number): DrainageFrame {
  const last = frames.at(-1)
  if (!last) throw new Error('当前方案没有可回放的时序结果。')
  const time = Math.max(0, Math.min(last.elapsed_s, elapsed))
  if (time >= last.elapsed_s) return structuredClone(last)
  const index = frames.findIndex(item => item.elapsed_s >= time), right = frames[Math.max(0, index)]!
  if (right.elapsed_s === time) return structuredClone(right)
  const left = index > 0 ? frames[index - 1]! : { ...empty(right) as DrainageFrame, elapsed_s: 0 }
  const ratio = Math.max(0, Math.min(1, (time - left.elapsed_s) / Math.max(1e-9, right.elapsed_s - left.elapsed_s)))
  return { ...blend(left, right, ratio) as DrainageFrame, elapsed_s: time }
}
