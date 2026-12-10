import type { DrainageFrame, DrainagePipe, DrainageRun, SchemeId } from './types'
import { buildDrainageTour } from './tourRoute.ts'

export interface ResultTourCamera { target: [number, number]; heading: number; pitch: number; range_m: number }
export interface ResultTourPlan {
  duration: number; schemeName: string; frames: DrainageFrame[]
  hotspot: { pipe_id?: string; name: string; peak_index: number; peak_m3: number; basis: 'road_waiting' | 'corridor_waiting' | 'catchment_waiting' | 'flow' | 'dry' }
  localVolumes: number[]
  street?: { coordinates: number[][]; start_fraction: number; focal_fraction: number; end_fraction: number }
  anchors: { seconds: number; elapsed_s: number; camera: ResultTourCamera }[]
}
export interface ResultTourMoment {
  seconds: number; elapsed_s: number; frame_index: number; stage: string; caption: string; local_m3: number; camera: ResultTourCamera
}
const finite = (value: number | undefined) => Number.isFinite(value) ? Math.max(0, value!) : 0
const valid = (point: number[]) => point.length >= 2 && Number.isFinite(point[0]) && Number.isFinite(point[1]) && Math.abs(point[0]!) <= 180 && Math.abs(point[1]!) <= 90
const distance = (a: number[], b: number[]) => Math.hypot((b[0]! - a[0]!) * 111320 * Math.cos((a[1]! + b[1]!) * Math.PI / 360), (b[1]! - a[1]!) * 111320)
const lerp = (a: number, b: number, ratio: number) => a + (b - a) * ratio
const clamp = (value: number, end = 1) => Math.max(0, Math.min(end, value))
const roadNames = (pipe: DrainagePipe) => Array.isArray(pipe.source_properties?.road_names) ? pipe.source_properties.road_names.filter(name => typeof name === 'string' && name.trim()) : []

function pathAt(path: number[][], fraction: number): { target: [number, number]; heading: number } {
  const lengths = path.slice(1).map((point, index) => distance(path[index]!, point))
  let remaining = lengths.reduce((a, b) => a + b, 0) * fraction
  for (let i = 0; i < lengths.length; i++) {
    if (lengths[i]! > 0 && (remaining <= lengths[i]! || i === lengths.length - 1)) {
      const a = path[i]!, b = path[i + 1]!, ratio = clamp(remaining / lengths[i]!)
      return { target: [lerp(a[0]!, b[0]!, ratio), lerp(a[1]!, b[1]!, ratio)],
        heading: Math.atan2((b[0]! - a[0]!) * Math.cos(a[1]! * Math.PI / 180), b[1]! - a[1]!) }
    }
    remaining -= lengths[i]!
  }
  return { target: [path[0]![0]!, path[0]![1]!], heading: 0 }
}

function fractionAt(path: number[][], target: number[]) {
  const lengths = path.slice(1).map((point, i) => distance(path[i]!, point)), total = lengths.reduce((a, b) => a + b, 0)
  let travelled = 0, nearest = Infinity, fraction = .5
  for (let i = 0; i < lengths.length; i++) {
    const a = path[i]!, b = path[i + 1]!
    const x = (b[0]! - a[0]!) * Math.cos(a[1]! * Math.PI / 180), y = b[1]! - a[1]!
    const dx = (target[0]! - a[0]!) * Math.cos(a[1]! * Math.PI / 180), dy = target[1]! - a[1]!
    const ratio = clamp((dx * x + dy * y) / Math.max(1e-20, x * x + y * y))
    const error = distance(target, [lerp(a[0]!, b[0]!, ratio), lerp(a[1]!, b[1]!, ratio)])
    if (error < nearest) { nearest = error; fraction = (travelled + ratio * lengths[i]!) / Math.max(1, total) }
    travelled += lengths[i]!
  }
  return fraction
}

/** Extend only through shared endpoints of the same named road; never invent a shortcut across blocks. */
function streetPath(hotspot: DrainagePipe, candidates: DrainagePipe[]) {
  let path = hotspot.geometry.coordinates.map(point => [...point])
  const used = new Set([hotspot.id]), names = roadNames(hotspot)
  if (!names.length) return path
  for (const front of [true, false]) {
    let added = 0
    for (let step = 0; step < 6 && added < 180; step++) {
      const end = front ? path[0]! : path.at(-1)!
      const previous = front ? path[1]! : path.at(-2)!
      const options = candidates.filter(pipe => !used.has(pipe.id) && roadNames(pipe).some(name => names.includes(name)))
        .flatMap(pipe => {
          const points = pipe.geometry.coordinates
          const oriented = distance(end, points[0]!) < .25 ? points : distance(end, points.at(-1)!) < .25 ? points.slice().reverse() : undefined
          if (!oriented) return []
          // Prefer continuation over doubling back at a junction.
          const outward = [end[0]! - previous[0]!, end[1]! - previous[1]!]
          const next = oriented.find(point => distance(point, end) > .25) ?? oriented.at(-1)!
          const forward = [next[0]! - end[0]!, next[1]! - end[1]!]
          const alignment = (outward[0]! * forward[0]! + outward[1]! * forward[1]!) / Math.max(1e-20, Math.hypot(...outward) * Math.hypot(...forward))
          return alignment > -.1 ? [{ pipe, oriented, alignment }] : []
        }).sort((a, b) => b.alignment - a.alignment || a.pipe.id.localeCompare(b.pipe.id))
      const next = options[0]
      if (!next) break
      used.add(next.pipe.id)
      added += next.oriented.slice(1).reduce((sum, point, i) => sum + distance(next.oriented[i]!, point), 0)
      path = front ? [...next.oriented.slice(1).reverse().map(point => [...point]), ...path]
        : [...path, ...next.oriented.slice(1).map(point => [...point])]
    }
  }
  return path
}

/** Rank the same endpoint-mean volume that drives road-water rendering, not rain or road-name preference. */
export function buildResultTour(run: DrainageRun, schemeId: SchemeId): ResultTourPlan {
  const scheme = run.schemes.find(item => item.id === schemeId)
  const overview = buildDrainageTour(run.model, schemeId)[0]
  const frames = scheme?.frames ?? []
  if (!scheme || !overview || frames.length < 2) throw new Error('当前结果缺少有效边界或时序，请完成分析后再漫游。')
  if (frames.some((frame, i) => !Number.isFinite(frame.elapsed_s) || frame.elapsed_s < 0 || !Number.isFinite(frame.rain_mm_h)
    || !Number.isFinite(frame.storage_m3) || (i > 0 && frame.elapsed_s <= frames[i - 1]!.elapsed_s))) throw new Error('结果时间序列无效，请重新分析后再漫游。')
  const maps = frames.map(frame => new Map((frame.junctions ?? []).map(node => [node.node_id, finite(node.storage_m3)])))
  const allPipes = scheme.pipes.filter(pipe => !pipe.is_proposed_connector && pipe.geometry.coordinates.length >= 2 && pipe.geometry.coordinates.every(valid)
    && pipe.geometry.coordinates.slice(1).some((point, i) => distance(point, pipe.geometry.coordinates[i]!) > .1))
  const roads = allPipes.filter(pipe => pipe.corridor_basis === 'osm_surface_road')
  const roadProfile = run.model.network?.planning?.layout_basis === 'package_road_profile'
  const candidates = roadProfile ? roads : roads.length ? roads : allPipes
  const ranked = candidates.map(pipe => {
    const volumes = frames.map((frame, i) => {
      if (frame.junctions) return (finite(maps[i]!.get(pipe.start_node_id ?? '')) + finite(maps[i]!.get(pipe.end_node_id ?? ''))) / 2
      return frame.nodes.filter(node => node.catchment_ids.some(id => pipe.catchment_ids?.includes(id)))
        .reduce((sum, node) => sum + finite(node.storage_m3), 0)
    })
    const maximum = Math.max(...volumes), peak = volumes.indexOf(maximum)
    const flow = Math.max(...frames.map(frame => finite(frame.pipes?.find(state => state.pipe_id === pipe.id)?.outflow_m3_s)))
    return { pipe, volumes, maximum, peak, flow }
  }).sort((a, b) => b.maximum - a.maximum || b.flow - a.flow || a.pipe.id.localeCompare(b.pipe.id))
  const best = ranked[0]
  let localVolumes = best?.volumes ?? frames.map(frame => finite(frame.uncontrolled_storage_m3 ?? frame.storage_m3))
  let peakIndex = best?.peak ?? localVolumes.indexOf(Math.max(...localVolumes))
  let peak = localVolumes[peakIndex] ?? 0
  let basis: ResultTourPlan['hotspot']['basis'] = peak > .1 ? best ? roads.length ? 'road_waiting' : 'corridor_waiting' : 'catchment_waiting' : 'dry'
  if (best && peak <= .1 && best.flow > .00001) {
    basis = 'flow'
    const flows = frames.map(frame => finite(frame.pipes?.find(state => state.pipe_id === best.pipe.id)?.outflow_m3_s))
    peakIndex = flows.indexOf(Math.max(...flows)); peak = 0
  }
  let path = best ? streetPath(best.pipe, candidates) : [overview.target, overview.target]
  const aim = best ? pathAt(best.pipe.geometry.coordinates, .5) : pathAt(path, .5)
  if (!best) {
    const catchment = run.model.catchments.slice().sort((a, b) => {
      const weight = (id: string) => frames.reduce((max, frame) => Math.max(max, frame.nodes.filter(node => node.catchment_ids.includes(id)).reduce((sum, node) => sum + finite(node.storage_m3), 0)), 0)
      return weight(b.id) - weight(a.id) || a.id.localeCompare(b.id)
    })[0]
    if (catchment && valid(catchment.center)) {
      aim.target = [catchment.center[0]!, catchment.center[1]!]
      path = [aim.target, aim.target]
      localVolumes = frames.map(frame => frame.nodes.filter(node => node.catchment_ids.includes(catchment.id)).reduce((sum, node) => sum + finite(node.storage_m3), 0))
      peakIndex = localVolumes.indexOf(Math.max(...localVolumes)); peak = localVolumes[peakIndex] ?? 0
      basis = peak > .1 ? 'catchment_waiting' : 'dry'
    }
  }
  const peakTime = frames[peakIndex]!.elapsed_s
  const firstWet = Math.min(peakTime, frames.find(frame => frame.rain_mm_h > 0)?.elapsed_s ?? 0)
  const growing = peak > .1 ? frames.findIndex((frame, index) => frame.elapsed_s <= peakTime && localVolumes[index]! >= peak * .25) : peakIndex
  const rainPeakTime = frames.reduce((best, frame) => frame.rain_mm_h > best.rain_mm_h ? frame : best).elapsed_s
  // Reach the street by the rain peak even when the local waiting maximum occurs much later.
  const approachTime = Math.max(firstWet, Math.min(peakTime, rainPeakTime, frames[Math.max(0, growing)]!.elapsed_s))
  const focalFraction = fractionAt(path, aim.target), startFraction = focalFraction * .25, endFraction = focalFraction + (1 - focalFraction) * .75
  const [start, end] = [pathAt(path, startFraction), pathAt(path, endFraction)]
  const detailRange = Math.max(600, Math.min(850, overview.range_m * .15))
  const wide: ResultTourCamera = { target: [...overview.target], heading: 0, pitch: -1.16, range_m: overview.range_m }
  const close = (target: [number, number], heading = aim.heading): ResultTourCamera => ({ target, heading, pitch: -1.06, range_m: detailRange })
  const last = frames.at(-1)!.elapsed_s
  return { duration: 48, schemeName: scheme.name, frames, localVolumes,
    street: best ? { coordinates: path, start_fraction: startFraction, focal_fraction: focalFraction, end_fraction: endFraction } : undefined,
    hotspot: { pipe_id: best?.pipe.id, name: best ? roadNames(best.pipe).join(' / ') || (roads.length ? '未命名道路' : best.pipe.name || best.pipe.id) : '待排重点分区',
      peak_index: peakIndex, peak_m3: peak, basis },
    anchors: [
      { seconds: 0, elapsed_s: 0, camera: wide },
      { seconds: 4, elapsed_s: firstWet, camera: { ...wide, range_m: wide.range_m * .9 } },
      { seconds: 12, elapsed_s: approachTime, camera: close(start.target) },
      { seconds: 23, elapsed_s: peakTime, camera: close(aim.target) },
      { seconds: 30, elapsed_s: peakTime, camera: close(end.target) },
      { seconds: 40, elapsed_s: last, camera: close(end.target, aim.heading + .25) },
      { seconds: 48, elapsed_s: last, camera: wide },
    ] }
}

export function sampleResultTour(plan: ResultTourPlan, seconds: number): ResultTourMoment {
  const time = clamp(seconds, plan.duration)
  const index = Math.max(1, plan.anchors.findIndex(anchor => anchor.seconds >= time))
  const a = plan.anchors[index - 1]!, b = plan.anchors[index]!
  const ratio = clamp((time - a.seconds) / (b.seconds - a.seconds)), eased = ratio * ratio * (3 - 2 * ratio)
  const elapsed = lerp(a.elapsed_s, b.elapsed_s, ratio)
  const rightIndex = plan.frames.findIndex(frame => frame.elapsed_s >= elapsed)
  const frameIndex = Math.max(0, rightIndex), leftIndex = Math.max(0, frameIndex - 1)
  const left = plan.frames[leftIndex]!, right = plan.frames[frameIndex]!
  const fraction = clamp((elapsed - left.elapsed_s) / Math.max(1, right.elapsed_s - left.elapsed_s))
  const local = elapsed < plan.frames[0]!.elapsed_s ? (plan.localVolumes[0] ?? 0) * clamp(elapsed / Math.max(1, plan.frames[0]!.elapsed_s))
    : lerp(plan.localVolumes[leftIndex] ?? 0, plan.localVolumes[frameIndex] ?? 0, fraction)
  const rain = lerp(left.rain_mm_h, right.rain_mm_h, fraction)
  const wet = plan.hotspot.peak_m3 > .1
  const stage = time < 4 ? '片区总览 · 降雨开始' : time < 12 ? '锁定重点 · 推入街区' : time < 23 ? '水面变化 · 沿街推进'
    : time < 30 ? wet ? '待排峰值 · 近看道路' : '排水过程 · 沿线观察'
      : time < 40 ? rain > 0 ? '后续过程 · 降雨仍在继续' : '雨停之后 · 排水变化' : '返回总览 · 漫游结束'
  const caption = time >= 40 ? '回到全区视角，保留末时刻的计算余水。'
    : time >= 30 ? '继续推进至结果末时刻；水面随节点待排量变化，不强制清零。'
      : wet ? `根据当前方案全部时刻的${plan.hotspot.basis === 'catchment_waiting' ? '分区待排量' : '道路两端平均待排量'}选择重点。`
        : plan.hotspot.basis === 'flow' ? '本方案未出现明显待排，按最大管内流量选择观察走廊。' : '本方案未出现明显待排，展示当前排水过程。'
  const turn = Math.atan2(Math.sin(b.camera.heading - a.camera.heading), Math.cos(b.camera.heading - a.camera.heading))
  let target: [number, number] = [lerp(a.camera.target[0], b.camera.target[0], eased), lerp(a.camera.target[1], b.camera.target[1], eased)]
  if (plan.street && time >= 12 && time <= 40) {
    const street = plan.street
    const progress = time < 23 ? clamp((time - 12) / 11) : clamp((time - 23) / 7)
    const streetEase = progress * progress * (3 - 2 * progress)
    const fraction = time < 23 ? lerp(street.start_fraction, street.focal_fraction, streetEase)
      : time < 30 ? lerp(street.focal_fraction, street.end_fraction, streetEase) : street.end_fraction
    target = pathAt(street.coordinates, fraction).target
  }
  return { seconds: time, elapsed_s: elapsed, frame_index: elapsed - left.elapsed_s <= right.elapsed_s - elapsed ? leftIndex : frameIndex,
    stage, caption, local_m3: local, camera: {
      target,
      heading: a.camera.heading + turn * eased, pitch: lerp(a.camera.pitch, b.camera.pitch, eased), range_m: lerp(a.camera.range_m, b.camera.range_m, eased),
    } }
}
