import { Cartesian3, Cartographic, Ray, SceneMode, type Scene, type Entity } from 'cesium'

type State = { position: Cartesian3; clamped: boolean; epoch: number; checked: boolean; allowed: boolean; priority: boolean }
type Options = { ready?: () => boolean; hasModels: () => boolean; symbols: () => Entity[]; active: (entity: Entity) => boolean }
type RayScene = Scene & { pickFromRay?: (ray: Ray, excluded: Entity[]) => { position?: Cartesian3 } | undefined }

/** Cache anchor visibility, with at most four model ray picks per queued batch. */
export function createMarkerOcclusion(scene: Scene, options: Options) {
  const states = new WeakMap<Entity, State>()
  const pending = new Map<Entity, State>()
  let epoch = 0
  let moving = false
  let processing = false
  let alive = true
  let waitingFrame = !!scene.postRender
  let batch: ReturnType<typeof setTimeout> | undefined
  let settle: ReturnType<typeof setTimeout> | undefined
  function drawable() {
    return scene.mode === SceneMode.SCENE3D && scene.canvas.clientWidth > 0 && scene.canvas.clientHeight > 0
      && scene.drawingBufferWidth > 0 && scene.drawingBufferHeight > 0
  }
  function invalidate() {
    if (!alive) return
    epoch++
    waitingFrame = !!scene.postRender
    pending.clear()
    clearTimeout(batch)
    batch = undefined
    scene.requestRender()
  }
  function schedule(delay = 0) {
    if (alive && !processing && batch === undefined && pending.size) batch = setTimeout(process, delay)
  }
  function process() {
    batch = undefined
    if (!alive || moving || waitingFrame || !drawable()) return
    processing = true
    let delay = 0
    try {
      for (const [entity, state] of pending) {
        if (!options.active(entity) || state.epoch !== epoch) pending.delete(entity)
      }
      if (!pending.size) return
      const hasModels = options.hasModels()
      if (hasModels && options.ready && !options.ready()) { delay = 16; return }
      const version = epoch
      let changed = false
      const symbols = hasModels ? options.symbols() : undefined
      for (const [entity, state] of [...pending].sort((a, b) => Number(b[1].priority) - Number(a[1].priority)).slice(0, 4)) {
        pending.delete(entity)
        if (!options.active(entity) || state.epoch !== version) continue
        const coordinate = Cartographic.fromCartesian(state.position)
        if (!coordinate) continue
        if (state.clamped) coordinate.height = scene.globe.getHeight(coordinate) ?? coordinate.height
        const anchor = Cartesian3.fromRadians(coordinate.longitude, coordinate.latitude, coordinate.height)
        const origin = scene.camera.positionWC
        const distance = Cartesian3.distance(origin, anchor)
        const ray = new Ray(origin, Cartesian3.normalize(Cartesian3.subtract(anchor, origin, new Cartesian3()), new Cartesian3()))
        const tolerance = Math.max(0.1, distance * 1e-6)
        const beforeAnchor = (hit: Cartesian3 | undefined) => !!hit && Cartesian3.distance(origin, hit) < distance - tolerance
        let visible = false
        try {
          visible = !beforeAnchor(scene.globe.pick(ray, scene))
          if (visible && symbols) {
            const pick = (scene as RayScene).pickFromRay
            visible = !!pick && !beforeAnchor(pick.call(scene, ray, symbols)?.position)
          }
        } catch {
          // Unsupported ray picking leaves the original depth-tested anchor in use.
          visible = false
        }
        if (epoch !== version || !alive) return
        state.checked = true
        state.allowed = visible
        changed ||= visible
      }
      if (changed) scene.requestRender()
    } finally {
      processing = false
      schedule(delay)
    }
  }
  function pause() {
    moving = true
    invalidate()
    clearTimeout(settle)
  }
  function resume() {
    clearTimeout(settle)
    moving = false
    invalidate()
  }
  const cleanup = [scene.camera.moveStart.addEventListener(pause), scene.camera.moveEnd.addEventListener(resume),
    scene.camera.changed.addEventListener(() => { pause(); settle = setTimeout(resume, 100) })]
  if (scene.postRender) cleanup.push(scene.postRender.addEventListener(() => {
    if (!waitingFrame) return
    waitingFrame = false
    schedule()
  }))
  const terrainEvent = scene.globe.tileLoadProgressEvent
  if (terrainEvent) cleanup.push(terrainEvent.addEventListener(invalidate))
  return {
    allowed(entity: Entity, position: Cartesian3, clamped: boolean, priority = false) {
      if (!alive || moving || !drawable()) return false
      let state = states.get(entity)
      if (!state || state.epoch !== epoch || state.clamped !== clamped || !Cartesian3.equals(state.position, position)) {
        state = { position: Cartesian3.clone(position), clamped, epoch, checked: false, allowed: false, priority }
        states.set(entity, state)
      }
      state.priority ||= priority
      if (!state.checked) {
        pending.set(entity, state)
        schedule()
      }
      return state.allowed
    },
    invalidate,
    destroy() {
      alive = false
      epoch++
      clearTimeout(batch)
      clearTimeout(settle)
      pending.clear()
      for (const stop of cleanup) stop()
    },
  }
}
