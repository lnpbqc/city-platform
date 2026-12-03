import { Cartesian3, Cartographic, HeadingPitchRange, Matrix4, SceneMode } from 'cesium'
import type { Viewer } from 'cesium'
import type { DrainageFrame } from './types'
import { sampleDrainageFrame } from './frameSampling.ts'
import { sampleResultTour, type ResultTourPlan, type ResultTourMoment } from './resultTour.ts'

export type ResultTourEnd = 'completed' | 'stopped' | 'manual' | 'changed' | 'hidden' | 'error'
export interface ResultTourState extends ResultTourMoment {
  running: boolean; duration: number; hotspot: ResultTourPlan['hotspot']; frame: DrainageFrame; reason?: ResultTourEnd
}

/** In-place tour: one owner for camera and display time, no recorder, second canvas or window. */
export function createResultTourPlayer(viewer: Viewer) {
  let running = false, alive = true, generation = 0, animation: number | undefined
  let cleanups: (() => void)[] = [], state: ResultTourState | undefined
  let changed: ((state: ResultTourState) => void) | undefined
  const clear = () => { if (animation !== undefined) cancelAnimationFrame(animation); animation = undefined; cleanups.forEach(fn => fn()); cleanups = [] }
  function stop(reason: ResultTourEnd = 'stopped') {
    if (!running) return
    running = false; generation++; clear()
    if (!viewer.isDestroyed()) {
      try { viewer.camera.lookAtTransform(Matrix4.IDENTITY); viewer.scene.requestRender() } catch { /* release listeners even when the scene is failing */ }
    }
    if (state) { state = { ...state, running: false, reason }; changed?.(state) }
  }
  function listen(target: EventTarget | undefined, name: string, action: EventListener) {
    if (!target?.addEventListener) return
    target.addEventListener(name, action, { capture: true, passive: true })
    cleanups.push(() => target.removeEventListener(name, action, true))
  }
  function pose(moment: ResultTourMoment) {
    const [longitude, latitude] = moment.camera.target
    const heading = moment.camera.heading
    // Place the subject slightly above screen centre, leaving room for the compact replay dock.
    const forward = moment.camera.range_m * .09
    const lon = longitude - Math.sin(heading) * forward / (111320 * Math.max(.1, Math.cos(latitude * Math.PI / 180)))
    const lat = latitude - Math.cos(heading) * forward / 111320
    const height = viewer.scene.globe?.getHeight?.(Cartographic.fromDegrees(lon, lat))
    viewer.camera.lookAt(Cartesian3.fromDegrees(lon, lat, (Number.isFinite(height) ? height! : 0) + 2),
      new HeadingPitchRange(heading, moment.camera.pitch, moment.camera.range_m))
  }
  return {
    start(plan: ResultTourPlan, paint: (frame: DrainageFrame, seconds: number) => void, notify: (state: ResultTourState) => void, reduceMotion = false, animate: (seconds: number) => void = () => {}) {
      if (!alive || viewer.isDestroyed() || !plan.anchors.length || viewer.canvas?.ownerDocument?.hidden) return false
      stop('changed'); changed = notify
      viewer.camera.cancelFlight()
      if (viewer.scene.mode !== SceneMode.SCENE3D) viewer.scene.morphTo3D(0)
      const current = ++generation
      let start: number | undefined, previousPaint = -Infinity, previousStage = ''
      running = true; state = undefined
      const publish = (seconds: number) => {
        const moment = sampleResultTour(plan, seconds)
        let cameraMoment = moment
        if (reduceMotion) {
          const settled = plan.anchors.filter(item => item.seconds <= moment.seconds).at(-1)!
          cameraMoment = { ...moment, camera: settled.camera }
        }
        const refresh = seconds - previousPaint >= .2 || seconds >= plan.duration || moment.stage !== previousStage
        if (refresh) {
          const frame = sampleDrainageFrame(plan.frames, moment.elapsed_s)
          state = { ...moment, running: true, duration: plan.duration, hotspot: plan.hotspot, frame }
        }
        pose(cameraMoment)
        if (refresh) {
          paint(state!.frame, seconds); changed?.(state!)
          previousPaint = seconds; previousStage = moment.stage
        }
        animate(seconds)
        viewer.scene.requestRender()
      }
      const tick = (now: number) => {
        if (!running || current !== generation) return
        animation = undefined
        if (viewer.isDestroyed()) { stop('hidden'); return }
        try {
          start ??= now
          const seconds = Math.max(0, Math.min(plan.duration, (now - start) / 1000))
          publish(seconds)
          if (!running || current !== generation) return
          if (seconds >= plan.duration) { stop('completed'); return }
          animation = requestAnimationFrame(tick)
        } catch { stop('error') }
      }
      const canvas = viewer.canvas ?? viewer.scene.canvas, document = canvas?.ownerDocument
      listen(canvas, 'pointerdown', () => stop('manual'))
      listen(canvas, 'wheel', () => stop('manual'))
      listen(canvas, 'touchstart', () => stop('manual'))
      listen(document, 'keydown', event => { if ((event as KeyboardEvent).key === 'Escape') stop('manual') })
      listen(document, 'visibilitychange', () => { if (document?.hidden) stop('hidden') })
      try { publish(0); if (running && current === generation) animation = requestAnimationFrame(tick) }
      catch { stop('error'); return false }
      return running
    },
    stop,
    isRunning: () => running,
    destroy() { stop('hidden'); alive = false; clear(); changed = undefined },
  }
}
