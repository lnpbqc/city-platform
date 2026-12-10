import { Cartesian3, Cartographic, HeadingPitchRange, Matrix4, SceneMode } from 'cesium'
import type { Viewer } from 'cesium'
import type { DrainageFrame, DrainageRun, SchemeId } from './types'
import { buildVideoStory, sampleVideoStory, type VideoSample, type VideoStory } from './videoStory.ts'
import { recordVideoCanvas, videoAbortError, type RecordedVideo } from './videoExport.ts'

export interface VideoProgress { seconds: number; duration: number; stage: string; preparing?: boolean }
export interface VideoCallbacks {
  frame: (frame: DrainageFrame) => void
  animate: (seconds: number) => void
  progress: (progress: VideoProgress) => void
  preview: (stream: MediaStream | null) => void
  restoreCamera?: () => boolean
}
const WIDTH = 1280, HEIGHT = 720
const font = (size: number, weight = 400) => `${weight} ${size}px "Microsoft YaHei", "PingFang SC", sans-serif`
const pretty = (value: number, digits = 0) => value.toLocaleString('zh-CN', { maximumFractionDigits: digits })

/** Separate render surface: no settings panels, mouse cursor, or other desktop content. */
export function composeVideoFrame(ctx: CanvasRenderingContext2D, scene: HTMLCanvasElement, story: VideoStory, sample: VideoSample, credits: string) {
  ctx.drawImage(scene, 0, 0, WIDTH, HEIGHT)
  const rain = Math.min(1, Math.max(0, sample.frame.rain_mm_h / 100))
  if (rain > 0) {
    ctx.fillStyle = `rgba(18,35,54,${.08 * rain})`; ctx.fillRect(0, 0, WIDTH, HEIGHT)
    ctx.strokeStyle = `rgba(205,233,250,${.12 + rain * .23})`; ctx.lineWidth = 1.1
    ctx.beginPath()
    for (let i = 0; i < Math.ceil(45 + 170 * rain); i++) {
      const y = ((i * 79.13 + sample.seconds * (420 + i % 5 * 40)) % (HEIGHT + 60)) - 30
      const x = ((i * 137.73 - sample.seconds * 95) % (WIDTH + 80) + WIDTH + 80) % (WIDTH + 80) - 40
      ctx.moveTo(x, y); ctx.lineTo(x - 9, y + 16 + rain * 10)
    }
    ctx.stroke()
  }
  const top = ctx.createLinearGradient(0, 0, 0, 190)
  top.addColorStop(0, 'rgba(3,13,25,.85)'); top.addColorStop(1, 'rgba(3,13,25,0)')
  ctx.fillStyle = top; ctx.fillRect(0, 0, WIDTH, 190)
  const bottom = ctx.createLinearGradient(0, 470, 0, HEIGHT)
  bottom.addColorStop(0, 'rgba(3,13,25,0)'); bottom.addColorStop(1, 'rgba(3,13,25,.94)')
  ctx.fillStyle = bottom; ctx.fillRect(0, 470, WIDTH, HEIGHT - 470)
  ctx.fillStyle = '#5ce2cc'; ctx.fillRect(44, 41, 4, 46)
  ctx.font = font(26, 600); ctx.fillStyle = '#f0fbff'; ctx.fillText('城市雨洪 · 动态演绎', 62, 65)
  ctx.font = font(14); ctx.fillStyle = '#a5c7d3'; ctx.fillText(story.schemeName, 62, 91)
  ctx.textAlign = 'right'; ctx.font = font(13, 500); ctx.fillStyle = '#f5d8a2'
  ctx.fillText('模拟演示 · 非实测水深', WIDTH - 44, 56)
  ctx.fillStyle = '#a5c7d3'; ctx.fillText(`事件时间 ${pretty(sample.frame.elapsed_s / 60, 1)} min`, WIDTH - 44, 80)
  ctx.textAlign = 'left'; ctx.font = font(15, 500); ctx.fillStyle = '#66e4cb'; ctx.fillText(sample.stage, 44, 565)
  ctx.font = font(27, 600); ctx.fillStyle = '#f0fbff'
  ctx.fillText(sample.seconds < 15 ? '从天空走进雨中的街道' : sample.seconds < 27 ? '观察水面与排水的同步变化'
    : sample.seconds < 40 ? (sample.frame.rain_mm_h ? '雨势变化，排水持续' : '雨停之后，水仍在流动') : '回到城市，回看这场雨', 44, 607)
  ctx.font = font(14); ctx.fillStyle = '#b6cdd7'; ctx.fillText(sample.caption, 44, 638)
  const values = [
    ['当前雨强', `${pretty(sample.frame.rain_mm_h, 1)} mm/h`],
    ['当前外排', `${pretty(sample.frame.outflow_m3_s, 2)} m³/s`],
    [sample.frame.uncontrolled_storage_m3 === undefined ? '当前暂存' : '节点待排', `${pretty(sample.frame.uncontrolled_storage_m3 ?? sample.frame.storage_m3)} m³`],
  ]
  values.forEach(([label, value], index) => {
    const x = 862 + index * 124
    ctx.font = font(12); ctx.fillStyle = '#9ebfce'; ctx.fillText(label!, x, 574)
    ctx.font = font(18, 600); ctx.fillStyle = '#e2f9ff'; ctx.fillText(value!, x, 606)
  })
  ctx.fillStyle = '#547080'; ctx.fillRect(44, 664, WIDTH - 88, 2)
  ctx.fillStyle = '#5ce2cc'; ctx.fillRect(44, 664, (WIDTH - 88) * sample.seconds / story.duration, 2)
  ctx.font = font(10); ctx.fillStyle = '#91acba'
  ctx.fillText(`运行 ${story.runId} · 时序插值展示`, 44, 686)
  // Preserve textual imagery/3D asset attribution from the original scene's credits.
  if (credits) {
    const lines: string[] = []
    let line = ''
    for (const character of credits) {
      if (ctx.measureText(line + character).width > WIDTH - 88) { lines.push(line); line = '' }
      line += character
    }
    if (line) lines.push(line)
    lines.forEach((text, index) => ctx.fillText(text, 44, 701 + index * 11))
  }
}

export async function renderDrainageVideo(viewer: Viewer, run: DrainageRun, scheme: SchemeId, callbacks: VideoCallbacks, signal: AbortSignal): Promise<RecordedVideo> {
  const story = buildVideoStory(run, scheme)
  if (signal.aborted) throw videoAbortError()
  if (viewer.isDestroyed() || viewer.scene.mode !== SceneMode.SCENE3D) throw new Error('请先切回三维场景，再生成演示视频。')
  const container = viewer.container as HTMLElement
  const document = container.ownerDocument
  if (document.hidden) throw new Error('请保持当前页面可见，再生成演示视频。')
  const canvas = document.createElement('canvas'); canvas.width = WIDTH; canvas.height = HEIGHT
  const ctx = canvas.getContext('2d')
  if (!ctx) throw new Error('无法创建视频画布。')
  const saved = { width: container.style.width, height: container.style.height,
    resolution: viewer.resolutionScale, loop: viewer.useDefaultRenderLoop,
    position: Cartesian3.clone(viewer.camera.positionWC), direction: Cartesian3.clone(viewer.camera.directionWC), up: Cartesian3.clone(viewer.camera.upWC),
    inputs: viewer.scene.screenSpaceCameraController.enableInputs }
  let recorder: ReturnType<typeof recordVideoCanvas> | undefined
  let raf = 0, removePost: (() => void) | undefined, settled = false
  let resolveLoop: () => void, rejectLoop: (error: unknown) => void
  const done = new Promise<void>((yes, no) => { resolveLoop = yes; rejectLoop = no })
  void done.catch(() => {})
  const fail = (error: unknown) => { if (!settled) { settled = true; rejectLoop(error) } }
  const abort = () => fail(videoAbortError())
  const hidden = () => { if (document.hidden) fail(new Error('页面已转入后台，视频生成已停止；请保持页面可见后重试。')) }
  signal.addEventListener('abort', abort, { once: true }); document.addEventListener('visibilitychange', hidden)
  let sample = sampleVideoStory(story, 0), start: number | undefined, lastWater = -Infinity, lastProgress = -Infinity
  let warmStart: number | undefined
  const move = (value: VideoSample) => {
    const [lng, lat] = value.camera.target
    const ground = viewer.scene.globe.getHeight(Cartographic.fromDegrees(lng, lat)) ?? 0
    viewer.camera.lookAt(Cartesian3.fromDegrees(lng, lat, ground + 1), new HeadingPitchRange(value.camera.heading, value.camera.pitch, value.camera.range_m))
  }
  try {
    viewer.camera.cancelFlight()
    viewer.useDefaultRenderLoop = false
    viewer.scene.screenSpaceCameraController.enableInputs = false
    container.style.width = `${WIDTH}px`; container.style.height = `${HEIGHT}px`
    viewer.resolutionScale = 1; viewer.resize()
    callbacks.progress({ seconds: 0, duration: story.duration, stage: '准备场景与视频编码', preparing: true })
    callbacks.frame(sample.frame)
    // Copy immediately after WebGL rendering; no preserveDrawingBuffer is necessary.
    removePost = viewer.scene.postRender.addEventListener(() => {
      try {
        const creditElement = viewer.container.querySelector('.cesium-widget-credits')
        const credits = [creditElement?.textContent?.replace(/\s+/g, ' ').trim(),
          ...Array.from(creditElement?.querySelectorAll('img') ?? []).map(img => img.alt)].filter(Boolean).join(' · ')
        composeVideoFrame(ctx, viewer.scene.canvas, story, sample, credits)
      } catch (error) { fail(error) }
    })
    const tick = (now: number) => {
      if (settled) return
      try {
        if (signal.aborted) throw videoAbortError()
        if (viewer.isDestroyed()) throw new Error('场景已关闭，视频未生成。')
        warmStart ??= now
        // Briefly load detail tiles before returning to the opening overview.
        const warming = now - warmStart < 4000
        if (warming) move(sampleVideoStory(story, now - warmStart < 2200 ? 15 : 0))
        else {
          if (start === undefined) {
            recorder = recordVideoCanvas(canvas, signal)
            callbacks.preview(recorder.stream)
            void recorder.result.catch(fail)
            start = now
          }
          sample = sampleVideoStory(story, (now - start) / 1000)
          move(sample)
          if (sample.seconds - lastWater >= .2 || sample.seconds === story.duration) {
            callbacks.frame(sample.frame); lastWater = sample.seconds
          }
          callbacks.animate(sample.seconds)
          if (sample.seconds - lastProgress >= .2) {
            callbacks.progress({ seconds: sample.seconds, duration: story.duration, stage: sample.stage }); lastProgress = sample.seconds
          }
        }
        viewer.scene.requestRender(); viewer.render()
        if (settled) return
        if (!warming && sample.seconds >= story.duration) { settled = true; resolveLoop(); return }
        raf = requestAnimationFrame(tick)
      } catch (error) { fail(error) }
    }
    raf = requestAnimationFrame(tick)
    await done
    callbacks.progress({ seconds: story.duration, duration: story.duration, stage: '正在封装视频' })
    return await recorder!.finish()
  } finally {
    settled = true; cancelAnimationFrame(raf); removePost?.()
    signal.removeEventListener('abort', abort); document.removeEventListener('visibilitychange', hidden)
    recorder?.cancel(); callbacks.preview(null)
    if (!viewer.isDestroyed()) {
      if (callbacks.restoreCamera?.() !== false) {
        viewer.camera.lookAtTransform(Matrix4.IDENTITY)
        viewer.camera.setView({ destination: saved.position, orientation: { direction: saved.direction, up: saved.up } })
      }
      viewer.scene.screenSpaceCameraController.enableInputs = saved.inputs
      container.style.width = saved.width; container.style.height = saved.height
      viewer.resolutionScale = saved.resolution; viewer.resize(); viewer.useDefaultRenderLoop = saved.loop
      viewer.scene.requestRender()
    }
  }
}
