import type { DrainageFrame, DrainageRun, SchemeId } from './types'
import { buildDrainageTour, type TourWaypoint } from './tourRoute.ts'

export const VIDEO_SECONDS = 48
export interface VideoCamera { target: [number, number]; heading: number; pitch: number; range_m: number }
export interface VideoSample { seconds: number; stage: string; caption: string; frame: DrainageFrame; camera: VideoCamera }
export interface VideoStory {
  duration: number; schemeName: string; runId: string; frames: DrainageFrame[]
  anchors: { seconds: number; simulation: number; camera: VideoCamera }[]
}
const clamp = (value: number, low = 0, high = 1) => Math.max(low, Math.min(high, value))
const mix = (a: number, b: number, ratio: number) => a + (b - a) * ratio
const smooth = (ratio: number) => ratio * ratio * (3 - 2 * ratio)
const camera = (shot: TourWaypoint, extra: Partial<VideoCamera> = {}): VideoCamera => ({
  target: [...shot.target], heading: shot.heading, pitch: shot.pitch, range_m: shot.range_m, ...extra,
})

export { sampleDrainageFrame } from './frameSampling.ts'
import { sampleDrainageFrame } from './frameSampling.ts'

export function buildVideoStory(run: DrainageRun, scheme: SchemeId): VideoStory {
  const result = run.schemes.find(item => item.id === scheme)
  const shots = buildDrainageTour(run.model, scheme)
  const frames = result?.frames ?? []
  if (!result || shots.length < 2 || frames.length < 2) throw new Error('缺少有效区域、方案或时序结果，无法生成演示视频。')
  if (frames.some((item, index) => !Number.isFinite(item.elapsed_s) || item.elapsed_s < 0
    || !Number.isFinite(item.rain_mm_h) || !Number.isFinite(item.storage_m3)
    || (index > 0 && item.elapsed_s <= frames[index - 1]!.elapsed_s))) throw new Error('时序结果不完整或时间顺序错误，请重新计算后生成视频。')
  const last = frames.at(-1)!.elapsed_s
  if (last <= 0) throw new Error('时序结果没有有效时长。')
  const peak = frames.reduce((best, item) => item.rain_mm_h > best.rain_mm_h ? item : best).elapsed_s
  const firstWet = frames.findIndex(item => item.rain_mm_h > 0)
  const stop = firstWet < 0 ? last : frames.slice(firstWet + 1).find(item => item.rain_mm_h === 0)?.elapsed_s ?? last
  const overview = shots[0]!, street = shots.find(item => item.id === 'street') ?? overview
  const next = shots.find(item => item.id === 'advance') ?? street
  const closeRange = Math.max(700, street.range_m * .82)
  const early = Math.min(peak * .25, stop * .15)
  return { duration: VIDEO_SECONDS, schemeName: result.name, runId: run.id, frames,
    anchors: [
      { seconds: 0, simulation: 0, camera: camera(overview) },
      { seconds: 5, simulation: early, camera: camera(overview, { range_m: overview.range_m * .82, pitch: -1.08 }) },
      { seconds: 15, simulation: Math.min(peak, stop), camera: camera(street, { range_m: closeRange, pitch: -.91 }) },
      { seconds: 27, simulation: stop, camera: camera(next, { range_m: closeRange, pitch: -.88 }) },
      { seconds: 40, simulation: last, camera: camera(next, { heading: next.heading + .3, range_m: closeRange * 1.1, pitch: -.96 }) },
      { seconds: VIDEO_SECONDS, simulation: last, camera: camera(overview) },
    ] }
}

export function sampleVideoStory(story: VideoStory, seconds: number): VideoSample {
  const time = clamp(seconds, 0, story.duration)
  const index = Math.max(1, story.anchors.findIndex(item => item.seconds >= time))
  const a = story.anchors[index - 1]!, b = story.anchors[index]!
  const ratio = clamp((time - a.seconds) / (b.seconds - a.seconds)), eased = smooth(ratio)
  const frame = sampleDrainageFrame(story.frames, mix(a.simulation, b.simulation, ratio))
  const turn = Math.atan2(Math.sin(b.camera.heading - a.camera.heading), Math.cos(b.camera.heading - a.camera.heading))
  const waiting = frame.uncontrolled_storage_m3 ?? frame.storage_m3
  const stage = time < 5 ? '01 / 雨幕渐起' : time < 15 ? '02 / 推入街区'
    : time < 27 ? '03 / 雨中道路' : time < 40 ? (frame.rain_mm_h > 0 ? '04 / 雨势变化' : '04 / 雨停后排水') : '05 / 返回总览'
  const caption = time >= 40 ? (frame.rain_mm_h > 0 ? '本段计算仍有降雨，保留当前结果并返回总览。'
    : waiting > .1 ? '降雨过程结束，画面保留计算得到的剩余待排水量。' : '本次计算的待排水量已回落，返回片区总览。')
    : frame.rain_mm_h > 0 ? '雨量、节点待排与外排同步演进；道路水面为示意映射。'
      : '雨幕消退，排水继续；水面随节点待排量变化。'
  return { seconds: time, stage, caption, frame, camera: {
    target: [mix(a.camera.target[0], b.camera.target[0], eased), mix(a.camera.target[1], b.camera.target[1], eased)],
    heading: a.camera.heading + turn * eased, pitch: mix(a.camera.pitch, b.camera.pitch, eased),
    range_m: mix(a.camera.range_m, b.camera.range_m, eased),
  } }
}

