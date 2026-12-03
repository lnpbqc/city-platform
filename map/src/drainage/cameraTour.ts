import { BoundingSphere, Cartesian3, Cartographic, EasingFunction, HeadingPitchRange, SceneMode } from 'cesium'
import type { Viewer } from 'cesium'
import type { TourWaypoint } from './tourRoute.ts'
import { buildDrainageTour } from './tourRoute.ts'
import type { DrainageModel, SchemeId } from './types'

export type TourEnd = 'completed' | 'stopped' | 'manual' | 'changed' | 'hidden' | 'interrupted' | 'error'
export interface TourState {
  running: boolean; index: number; total: number; title: string; caption: string; estimated_s: number; reason?: TourEnd
}
interface FlightPort {
  fly(waypoint: TourWaypoint, duration: number, complete: () => void, cancel: () => void): void
  cancel(): void
}

/** Sequential flights with owned cancellation: a late callback cannot restart a stopped tour. */
export function createTourPlayback(port: FlightPort, changed: (state: TourState) => void) {
  let generation = 0, running = false, ownsFlight = false, disposed = false, index = 0
  let timer: ReturnType<typeof setTimeout> | undefined
  let route: TourWaypoint[] = [], reduced = false
  const state = (reason?: TourEnd): TourState => ({
    running, index, total: route.length, title: route[index]?.title ?? '', caption: route[index]?.caption ?? '',
    estimated_s: route.reduce((sum, item) => sum + (reduced ? 0 : item.flight_s) + item.hold_s, 0), reason,
  })
  function stop(reason: TourEnd = 'stopped') {
    if (!running) return
    ++generation
    running = false
    clearTimeout(timer); timer = undefined
    const cancel = ownsFlight
    ownsFlight = false
    if (cancel) port.cancel()
    changed(state(reason))
  }
  function visit(current: number) {
    if (!running || current !== generation) return
    ownsFlight = true
    changed(state())
    try {
      port.fly(route[index]!, reduced ? 0 : route[index]!.flight_s, () => {
        if (!running || current !== generation) return
        ownsFlight = false
        timer = setTimeout(() => {
          timer = undefined
          if (!running || current !== generation) return
          if (index + 1 === route.length) stop('completed')
          else { index++; visit(current) }
        }, route[index]!.hold_s * 1000)
      }, () => {
        if (!running || current !== generation) return
        ownsFlight = false
        stop('interrupted')
      })
    } catch (cause) {
      stop('error')
    }
  }
  return {
    start(waypoints: TourWaypoint[], reduceMotion = false) {
      if (disposed) return false
      stop('changed')
      if (!waypoints.length) return false
      route = waypoints.map(item => ({ ...item, target: [...item.target] }))
      reduced = reduceMotion; index = 0; running = true
      visit(++generation)
      return true
    },
    stop,
    destroy() { stop('hidden'); disposed = true },
  }
}

export function createDrainageCameraTour(viewer: Viewer) {
  let notify: ((state: TourState) => void) | undefined
  let cleanups: (() => void)[] = []
  let owned: symbol | undefined
  const clearListeners = () => { for (const cleanup of cleanups) cleanup(); cleanups = [] }
  const player = createTourPlayback({
    fly(waypoint, duration, complete, cancel) {
      const heading = waypoint.heading
      // Aim slightly below the subject so the replay dock does not cover it.
      const forward = waypoint.range_m * .11
      const right = (viewer.canvas?.clientWidth ?? 1024) >= 700 ? waypoint.range_m * .035 : 0
      const [longitude, latitude] = waypoint.target
      const aim = [longitude + (-Math.cos(heading) * right - Math.sin(heading) * forward)
        / (111320 * Math.max(.1, Math.cos(latitude * Math.PI / 180))),
        latitude + (Math.sin(heading) * right - Math.cos(heading) * forward) / 111320]
      const height = viewer.scene.globe?.getHeight?.(Cartographic.fromDegrees(aim[0]!, aim[1]!))
      const target = Cartesian3.fromDegrees(aim[0]!, aim[1]!, (Number.isFinite(height) ? height! : 0) + 20)
      const flight = owned = Symbol()
      viewer.camera.flyToBoundingSphere(new BoundingSphere(target, 50), {
        offset: new HeadingPitchRange(heading, waypoint.pitch, waypoint.range_m),
        duration, easingFunction: EasingFunction.CUBIC_IN_OUT,
        complete: () => { if (owned === flight) owned = undefined; complete() },
        cancel: () => { if (owned === flight) owned = undefined; cancel() },
      })
      viewer.scene.requestRender()
    },
    cancel() { if (owned) { owned = undefined; viewer.camera.cancelFlight() } },
  }, state => {
    if (!state.running) clearListeners()
    notify?.(state)
  })
  function listen(target: EventTarget | undefined, name: string, callback: EventListener) {
    if (!target?.addEventListener) return
    target.addEventListener(name, callback, { passive: true, capture: true })
    cleanups.push(() => target.removeEventListener(name, callback, true))
  }
  return {
    start(model: DrainageModel, scheme: SchemeId, changed: (state: TourState) => void, reducedMotion = false) {
      player.stop('changed')
      clearListeners()
      const route = buildDrainageTour(model, scheme)
      if (!route.length || viewer.isDestroyed()) return false
      if (viewer.scene.mode !== SceneMode.SCENE3D) viewer.scene.morphTo3D(0)
      // Cancel pre-existing navigation before owning our first flight.
      viewer.camera.cancelFlight()
      notify = changed
      const canvas = viewer.canvas ?? viewer.scene.canvas
      const document = canvas?.ownerDocument
      listen(canvas, 'pointerdown', () => player.stop('manual'))
      listen(canvas, 'wheel', () => player.stop('manual'))
      listen(canvas, 'touchstart', () => player.stop('manual'))
      listen(document, 'keydown', event => { if ((event as KeyboardEvent).key === 'Escape') player.stop('manual') })
      listen(document, 'visibilitychange', () => { if (document?.hidden) player.stop('hidden') })
      return player.start(route, reducedMotion)
    },
    stop: player.stop,
    destroy() { player.destroy(); clearListeners(); notify = undefined },
  }
}
