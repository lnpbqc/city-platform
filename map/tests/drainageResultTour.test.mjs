import { test } from 'node:test'
import assert from 'node:assert/strict'
import { Cartesian3, Cartographic, SceneMode } from 'cesium'
import { buildResultTour, sampleResultTour } from '../src/drainage/resultTour.ts'
import { createResultTourPlayer } from '../src/drainage/resultTourPlayer.ts'
import { createDrainageOverlay } from '../src/drainage/mapOverlay.ts'

function fixture() {
  const pipe = (id, name, y, basis = 'osm_surface_road') => ({ id, name, length_m: 250, corridor_basis: basis,
    start_node_id: id + '-a', end_node_id: id + '-b', catchment_ids: ['area'],
    source_properties: { road_names: [name] }, geometry: { type: 'LineString', coordinates: [[113.31, y], [113.311, y + .0003], [113.312, y]] } })
  const pipes = [pipe('famous', '花城大道', 23.12), pipe('hot', '热点街', 23.125),
    { ...pipe('fake', '假设连接', 23.123), is_proposed_connector: true }, pipe('walk', '步道', 23.121, 'osm_footway')]
  const frame = (elapsed_s, rain_mm_h, volumes) => ({ elapsed_s, rain_mm_h, outflow_m3_s: 2, excess_inflow_m3_s: 0,
    storage_m3: volumes.reduce((a, b) => a + b, 0), uncontrolled_storage_m3: volumes.reduce((a, b) => a + b, 0),
    nodes: [], junctions: pipes.flatMap((pipe, i) => [{ node_id: pipe.start_node_id, storage_m3: volumes[i], over_capacity: true },
      { node_id: pipe.end_node_id, storage_m3: volumes[i], over_capacity: true }]),
    pipes: pipes.map(pipe => ({ pipe_id: pipe.id, outflow_m3_s: 2, over_capacity: false })) })
  const frames = [frame(300, 10, [5, 0, 3000, 5000]), frame(1800, 100, [40, 100, 9000, 9000]),
    frame(4800, 0, [20, 500, 9000, 9000]), frame(7200, 0, [0, 80, 9000, 9000])]
  const scheme = { id: 'centralized', name: '集中式', pipes, outlets: [] }
  const model = { boundary: { type: 'Polygon', coordinates: [[[113.30, 23.11], [113.33, 23.11], [113.33, 23.14], [113.30, 23.11]]] },
    catchments: [], network: { planning: { layout_basis: 'package_road_profile' }, nodes: pipes.flatMap(pipe => [
      { id: pipe.start_node_id, coordinate: pipe.geometry.coordinates[0] }, { id: pipe.end_node_id, coordinate: pipe.geometry.coordinates.at(-1) }]) },
    schemes: [scheme, { ...scheme, id: 'distributed' }] }
  const alternate = structuredClone(frames)
  alternate.forEach((frame, i) => frame.junctions.forEach(node => { node.storage_m3 = node.node_id.startsWith('famous') ? i === 1 ? 600 : 20 : 1 }))
  return { id: 'read-only-run', model, input: { peak_rain_mm_h: 100 }, catchment_ids: ['area'], schemes: [
    { ...scheme, frames }, { ...scheme, id: 'distributed', name: '分散式', frames: alternate }] }
}

test('result tour chooses the maximum road waiting result and its own peak, excluding bank connectors and footpaths', () => {
  const run = fixture(), before = JSON.stringify(run), plan = buildResultTour(run, 'centralized')
  assert.equal(plan.hotspot.pipe_id, 'hot'); assert.equal(plan.hotspot.name, '热点街')
  assert.equal(plan.hotspot.peak_index, 2); assert.equal(plan.hotspot.peak_m3, 500)
  assert.equal(plan.frames[plan.hotspot.peak_index].rain_mm_h, 0) // The maximum is later than peak rainfall.
  assert.equal(plan.hotspot.basis, 'road_waiting')
  assert.equal(JSON.stringify(run), before)
  assert.deepEqual(buildResultTour(run, 'centralized'), plan)
})

test('current scheme controls hotspot selection and deterministic ties do not depend on source ordering', () => {
  const run = fixture()
  assert.equal(buildResultTour(run, 'distributed').hotspot.pipe_id, 'famous')
  assert.equal(buildResultTour(run, 'distributed').hotspot.peak_index, 1)
  run.schemes[0].frames.forEach(frame => frame.junctions.forEach(node => { node.storage_m3 = 10 }))
  const selected = buildResultTour(run, 'centralized').hotspot.pipe_id
  run.schemes[0].pipes.reverse()
  assert.equal(buildResultTour(run, 'centralized').hotspot.pipe_id, selected)
})

test('timeline covers start, local peak, close observation, drainage and final overview with residual water', () => {
  const plan = buildResultTour(fixture(), 'centralized')
  assert.equal(plan.duration, 48)
  assert.deepEqual(plan.anchors.map(a => a.seconds), [0, 4, 12, 23, 30, 40, 48])
  assert.equal(sampleResultTour(plan, 0).elapsed_s, 0)
  assert.ok(sampleResultTour(plan, 12).elapsed_s <= 1800)
  assert.equal(sampleResultTour(plan, 23).elapsed_s, 4800)
  assert.equal(sampleResultTour(plan, 30).elapsed_s, 4800)
  assert.equal(sampleResultTour(plan, 40).elapsed_s, 7200)
  assert.equal(sampleResultTour(plan, 48).local_m3, 80)
  assert.deepEqual(sampleResultTour(plan, 48).camera, sampleResultTour(plan, 0).camera)
  assert.match(sampleResultTour(plan, 25).stage, /峰值/)
  for (let i = 1; i <= 480; i++) assert.ok(sampleResultTour(plan, i / 10).elapsed_s >= sampleResultTour(plan, (i - 1) / 10).elapsed_s)
})

test('target follows the bent hotspot corridor and extends only connected portions of the same street', () => {
  const run = fixture(), hotspot = run.schemes[0].pipes.find(p => p.id === 'hot')
  const previous = { ...structuredClone(hotspot), id: 'previous', geometry: { type: 'LineString', coordinates: [[113.308, 23.125], [113.31, 23.125]] } }
  const disconnected = { ...structuredClone(hotspot), id: 'disconnected', geometry: { type: 'LineString', coordinates: [[113.20, 23.125], [113.21, 23.125]] } }
  run.schemes[0].pipes.push(previous, disconnected)
  const plan = buildResultTour(run, 'centralized')
  assert.equal(plan.hotspot.pipe_id, 'hot')
  const center = sampleResultTour(plan, 23).camera.target
  assert.ok(Math.abs(center[0] - 113.311) < .00001)
  assert.ok(center[1] > 23.1252) // Not a straight endpoint chord.
  assert.ok(sampleResultTour(plan, 12).camera.target[0] < 113.31)
  assert.ok(sampleResultTour(plan, 30).camera.target[0] > 113.311)
  for (let second = 12; second <= 40; second += .25) {
    const target = sampleResultTour(plan, second).camera.target
    const error = Math.min(...plan.street.coordinates.slice(1).map((point, i) => {
      const a = plan.street.coordinates[i], b = point, dx = b[0] - a[0], dy = b[1] - a[1]
      const ratio = Math.max(0, Math.min(1, ((target[0] - a[0]) * dx + (target[1] - a[1]) * dy) / (dx * dx + dy * dy)))
      return Math.hypot(target[0] - a[0] - ratio * dx, target[1] - a[1] - ratio * dy)
    }))
    assert.ok(error < 1e-9, 'street target must follow bends instead of cutting across blocks')
  }
})

test('camera and result time remain continuous around every key shot', () => {
  const plan = buildResultTour(fixture(), 'centralized')
  for (const anchor of plan.anchors.slice(1, -1)) {
    const a = sampleResultTour(plan, anchor.seconds - 1e-5), b = sampleResultTour(plan, anchor.seconds + 1e-5)
    assert.ok(Math.abs(a.camera.range_m - b.camera.range_m) < .01)
    assert.ok(Math.abs(a.camera.heading - b.camera.heading) < .001)
    assert.ok(Math.hypot(a.camera.target[0] - b.camera.target[0], a.camera.target[1] - b.camera.target[1]) < 1e-7)
    assert.ok(Math.abs(a.elapsed_s - b.elapsed_s) < .1)
  }
})

test('dry and zero-flow runs do not invent flooding, and flow-only alternatives are labelled', () => {
  const run = fixture()
  run.schemes[0].frames.forEach(frame => frame.junctions.forEach(node => { node.storage_m3 = 0 }))
  const flowPlan = buildResultTour(run, 'centralized')
  assert.equal(flowPlan.hotspot.basis, 'flow'); assert.equal(flowPlan.hotspot.peak_m3, 0)
  assert.match(sampleResultTour(flowPlan, 20).caption, /流量/)
  run.schemes[0].frames.forEach(frame => frame.pipes.forEach(pipe => { pipe.outflow_m3_s = 0 }))
  const dryPlan = buildResultTour(run, 'centralized')
  assert.equal(dryPlan.hotspot.basis, 'dry'); assert.match(sampleResultTour(dryPlan, 25).stage, /排水过程/)
})

test('incomplete geographic/time results fail explicitly; non-road mode can use existing catchment results', () => {
  const run = fixture()
  assert.throws(() => buildResultTour(run, 'uploaded'), /缺少/)
  run.schemes[0].frames[1].elapsed_s = 0
  assert.throws(() => buildResultTour(run, 'centralized'), /时间序列/)
  const area = fixture(); area.schemes[0].pipes = []
  area.model.catchments = [{ id: 'area', center: [113.32, 23.12] }]
  area.schemes[0].frames.forEach((frame, i) => { frame.nodes = [{ outlet_id: 'out', catchment_ids: ['area'], storage_m3: i === 1 ? 40 : 10 }] })
  const plan = buildResultTour(area, 'centralized')
  assert.equal(plan.hotspot.basis, 'catchment_waiting'); assert.equal(plan.hotspot.peak_index, 1)
  assert.deepEqual(sampleResultTour(plan, 23).camera.target, [113.32, 23.12])
})

function harness(t) {
  const original = Object.fromEntries(['requestAnimationFrame', 'cancelAnimationFrame'].map(key => [key, Object.getOwnPropertyDescriptor(globalThis, key)]))
  const queue = new Map(); let id = 0, now = 0, unlocked = 0
  globalThis.requestAnimationFrame = action => { queue.set(++id, action); return id }
  globalThis.cancelAnimationFrame = key => queue.delete(key)
  t.after(() => { for (const [key, descriptor] of Object.entries(original)) { if (descriptor) Object.defineProperty(globalThis, key, descriptor); else delete globalThis[key] } })
  const document = new EventTarget(); document.hidden = false
  const canvas = new EventTarget(); canvas.ownerDocument = document
  const moves = [], sources = []
  const viewer = { canvas, container: { style: { width: '100%' } }, useDefaultRenderLoop: true,
    scene: { canvas, mode: SceneMode.SCENE3D, globe: { getHeight: () => 0 }, requestRender() {}, morphTo3D() { this.mode = SceneMode.SCENE3D } },
    camera: { lookAt: (target, offset) => moves.push({ target, offset }), lookAtTransform() { unlocked++ }, cancelFlight() {}, flyToBoundingSphere() {} },
    dataSources: { add(value) { sources.push(value); return Promise.resolve(value) }, remove() {} }, isDestroyed: () => false }
  const states = [], frames = [], animations = []
  const player = createResultTourPlayer(viewer), plan = buildResultTour(fixture(), 'centralized')
  return { viewer, document, canvas, sources, player, plan, states, frames, moves, animations, unlocked: () => unlocked,
    start(reduced = false) { return player.start(plan, frame => frames.push(frame), state => states.push(state), reduced, seconds => animations.push(seconds)) },
    step(delta = 100) { const item = queue.entries().next().value; if (!item) return false; queue.delete(item[0]); now += delta; item[1](now); return true },
    stale: () => queue.values().next().value, pending: () => queue.size }
}

test('in-map player synchronizes hydrology, reaches the actual final overview, and never resizes/replaces the scene', t => {
  const h = harness(t), before = JSON.stringify(fixture())
  assert.equal(h.start(), true)
  for (let i = 0; i < 600 && h.step(); i++) {}
  assert.equal(h.states.at(-1).reason, 'completed'); assert.equal(h.states.at(-1).frame.elapsed_s, 7200)
  assert.equal(h.states.at(-1).frame.junctions.find(x => x.node_id === 'hot-a').storage_m3, 80)
  assert.equal(h.pending(), 0); assert.equal(h.unlocked(), 1)
  assert.ok(h.animations.length > h.frames.length)
  const finalTarget = Cartographic.fromCartesian(h.moves.at(-1).target)
  assert.ok(Math.abs(finalTarget.longitude * 180 / Math.PI - h.plan.anchors.at(-1).camera.target[0]) < .000001)
  assert.equal(h.viewer.container.style.width, '100%'); assert.equal(h.viewer.useDefaultRenderLoop, true)
  assert.equal(JSON.stringify(fixture()), before)
})

test('manual mouse/wheel/Escape takeover stops owned work and ignores stale callbacks', t => {
  const h = harness(t)
  for (const name of ['pointerdown', 'wheel', 'touchstart', 'keydown']) {
    h.start(); h.step(); const stale = h.stale(), before = h.moves.length
    const event = new Event(name); if (name === 'keydown') event.key = 'Escape'
    ;(name === 'keydown' ? h.document : h.canvas).dispatchEvent(event)
    assert.equal(h.states.at(-1).reason, 'manual'); assert.equal(h.pending(), 0)
    stale(90000); assert.equal(h.moves.length, before)
  }
  const count = h.states.length
  h.canvas.dispatchEvent(new Event('pointerdown')); assert.equal(h.states.length, count)
})

test('hidden documents and destruction remove listeners; a prior generation cannot restart a newer tour', t => {
  const h = harness(t)
  h.start(); const old = h.stale(); h.start(); const before = h.moves.length
  old(9000); assert.equal(h.moves.length, before)
  h.document.hidden = true; h.document.dispatchEvent(new Event('visibilitychange'))
  assert.equal(h.states.at(-1).reason, 'hidden'); assert.equal(h.pending(), 0); assert.equal(h.start(), false)
  h.document.hidden = false; h.start(); h.player.destroy()
  assert.equal(h.start(), false); assert.equal(h.pending(), 0)
})

test('reduced-motion mode keeps settled views while time advances; camera errors do not count as completion', t => {
  const h = harness(t)
  h.start(true); h.step(100); h.step(1000)
  assert.equal(h.moves[0].offset.range, h.moves[2].offset.range)
  assert.ok(h.states.at(-1).frame.elapsed_s > 0)
  h.player.stop(); h.viewer.camera.lookAt = () => { throw new Error('dead camera') }
  assert.equal(h.start(), false); assert.equal(h.states.at(-1).reason, 'error')
})

test('overlay cancels tours on new data, schemes, view changes, hiding and disposal while preserving source results', t => {
  const h = harness(t), run = fixture(), original = JSON.stringify(run), overlay = createDrainageOverlay(h.viewer), states = []
  overlay.load(run.model); overlay.update('centralized', run.schemes[0].frames[0])
  const start = () => overlay.startTour(run, 'centralized', state => states.push(state))
  assert.ok(start()); overlay.update('distributed', run.schemes[1].frames[1]); assert.equal(states.at(-1).reason, 'changed')
  start(); overlay.load(run.model); assert.equal(states.at(-1).reason, 'changed')
  start(); overlay.setPresentation({ mode: 'surface', columns: false }); assert.equal(states.at(-1).reason, 'changed')
  start(); overlay.setActive(false); assert.equal(states.at(-1).reason, 'hidden'); assert.equal(start(), false)
  overlay.setActive(true); start(); const old = h.stale(); overlay.destroy(); old(99999)
  assert.equal(h.pending(), 0); assert.equal(JSON.stringify(run), original)
})
