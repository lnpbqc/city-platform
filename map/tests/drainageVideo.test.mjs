import { test } from 'node:test'
import assert from 'node:assert/strict'
import { Cartesian3, Event as CesiumEvent, SceneMode } from 'cesium'
import { buildVideoStory, sampleVideoStory, sampleDrainageFrame } from '../src/drainage/videoStory.ts'
import { recordVideoCanvas, videoMime } from '../src/drainage/videoExport.ts'
import { renderDrainageVideo } from '../src/drainage/videoRenderer.ts'


function fixture() {
  const frame = (time, rain, waiting) => ({ elapsed_s: time, rain_mm_h: rain, storage_m3: waiting + 10,
    uncontrolled_storage_m3: waiting, facility_storage_m3: 10, outflow_m3_s: 2, excess_inflow_m3_s: 0,
    nodes: [{ outlet_id: 'out', catchment_ids: ['area'], inflow_m3_s: 3, outflow_m3_s: 2, storage_m3: waiting, ponding_depth_m: .1, over_capacity: rain > 50 }],
    pipes: [{ pipe_id: 'pipe', outflow_m3_s: 2, over_capacity: rain > 50 }],
    junctions: [{ node_id: 'a', storage_m3: waiting, over_capacity: rain > 50 }],
    facilities: [{ facility_id: 'lid', storage_m3: 10, capture_m3_s: 1, release_m3_s: .2, fill_fraction: .5 }] })
  const coordinates = [[113.32, 23.12], [113.321, 23.12], [113.323, 23.121]]
  const geometry = { id: 'centralized', name: '集中式灰色', pipes: [{ id: 'pipe', length_m: 300,
    geometry: { type: 'LineString', coordinates }, corridor_basis: 'osm_surface_road', source_properties: { road_names: ['花城大道'] }, catchment_ids: ['area'] }],
    outlets: [{ id: 'out', name: '规划口', coordinate: coordinates[0] }] }
  const model = { boundary: { type: 'Polygon', coordinates: [[[113.31, 23.11], [113.33, 23.11], [113.33, 23.13], [113.31, 23.11]]] },
    catchments: [], schemes: [geometry, { ...geometry, id: 'distributed' }], network: { nodes: [{ id: 'a', coordinate: coordinates[0] }] } }
  return { id: 'saved-run', model, input: { rain_duration_min: 60, peak_rain_mm_h: 100 }, catchment_ids: ['area'],
    schemes: [{ ...geometry, frames: [frame(300, 10, 2), frame(1800, 100, 300), frame(3600, 0, 600), frame(7200, 0, 80)] }] }
}

test('48-second film moves through rain, rain stop and final overview without mutating saved results', () => {
  const run = fixture(), before = JSON.stringify(run), story = buildVideoStory(run, 'centralized')
  assert.equal(story.duration, 48)
  assert.deepEqual(story.anchors.map(x => x.seconds), [0, 5, 15, 27, 40, 48])
  assert.equal(sampleVideoStory(story, 0).frame.storage_m3, 0)
  assert.equal(sampleVideoStory(story, 15).frame.rain_mm_h, 100)
  assert.equal(sampleVideoStory(story, 27).frame.rain_mm_h, 0)
  assert.equal(sampleVideoStory(story, 40).frame.uncontrolled_storage_m3, 80)
  assert.equal(sampleVideoStory(story, 48).frame.uncontrolled_storage_m3, 80)
  assert.match(sampleVideoStory(story, 48).caption, /剩余/)
  assert.deepEqual(sampleVideoStory(story, 48).camera, sampleVideoStory(story, 0).camera)
  assert.equal(JSON.stringify(run), before)
})

test('frame interpolation matches IDs despite changed ordering, copies exact endpoints and never forces drying', () => {
  const run = fixture(), frames = run.schemes[0].frames
  frames[0].junctions.push({ node_id: 'b', storage_m3: 10, over_capacity: false })
  frames[1].junctions.unshift({ node_id: 'b', storage_m3: 30, over_capacity: true })
  const sample = sampleDrainageFrame(frames, 1050)
  assert.equal(sample.junctions.find(x => x.node_id === 'b').storage_m3, 20)
  assert.equal(sample.junctions.find(x => x.node_id === 'a').storage_m3, 151)
  assert.deepEqual(sampleDrainageFrame(frames, 300), frames[0])
  assert.deepEqual(sampleDrainageFrame(frames, 90000), frames.at(-1))
  sample.junctions[0].storage_m3 = 999
  assert.equal(frames[0].junctions[0].storage_m3, 2)
  const zero = { ...frames[0], elapsed_s: 0 }
  assert.deepEqual(sampleDrainageFrame([zero, frames[1]], 0), zero)
})

test('camera and simulation time stay continuous at every storyboard boundary', () => {
  const story = buildVideoStory(fixture(), 'centralized')
  for (const anchor of story.anchors.slice(1, -1)) {
    const a = sampleVideoStory(story, anchor.seconds - .00001), b = sampleVideoStory(story, anchor.seconds + .00001)
    assert.ok(Math.abs(a.camera.range_m - b.camera.range_m) < .01)
    assert.ok(Math.abs(a.camera.heading - b.camera.heading) < .001)
    assert.ok(Math.abs(a.camera.target[0] - b.camera.target[0]) < .000001)
    assert.ok(Math.abs(a.frame.elapsed_s - b.frame.elapsed_s) < .1)
  }
  for (let i = 1; i <= 480; i++) assert.ok(sampleVideoStory(story, i / 10).frame.elapsed_s >= sampleVideoStory(story, (i - 1) / 10).frame.elapsed_s)
})

test('invalid regions and unordered/nonfinite results fail explicitly; ongoing rain is not narrated as stopped', () => {
  const run = fixture()
  assert.throws(() => buildVideoStory(run, 'uploaded'), /缺少/)
  run.schemes[0].frames[1].elapsed_s = 0
  assert.throws(() => buildVideoStory(run, 'centralized'), /顺序/)
  const raining = fixture(); raining.schemes[0].frames.forEach(x => { x.rain_mm_h = 100 })
  assert.match(sampleVideoStory(buildVideoStory(raining, 'centralized'), 48).caption, /仍有降雨/)
})

class FakeRecorder {
  static supported = 'video/webm'
  static instances = []
  static isTypeSupported(mime) { return mime.startsWith(this.supported) }
  constructor(stream, options) { this.stream = stream; this.mimeType = options.mimeType; this.state = 'inactive'; FakeRecorder.instances.push(this) }
  start() { this.state = 'recording' }
  stop() { this.state = 'inactive'; this.ondataavailable?.({ data: new Blob(['x'.repeat(2048)]) }); this.onstop?.() }
}
function fakeCanvas() {
  let stops = 0
  const stream = { getTracks: () => [{ stop() { stops++ } }] }
  return { canvas: { captureStream: fps => { assert.equal(fps, 24); return stream } }, stops: () => stops }
}

test('video encoding selects supported format and returns actual blob MIME/extension with stopped tracks', async () => {
  const canvas = fakeCanvas(), signal = new AbortController()
  FakeRecorder.supported = 'video/webm'
  const recording = recordVideoCanvas(canvas.canvas, signal.signal, FakeRecorder)
  const result = await recording.finish()
  assert.equal(result.extension, 'webm'); assert.ok(result.blob.size >= 2048); assert.equal(result.mime, result.blob.type)
  assert.equal(canvas.stops(), 1)
  signal.abort(); assert.equal(canvas.stops(), 1)
  FakeRecorder.supported = 'video/mp4'
  assert.ok(videoMime(FakeRecorder).startsWith('video/mp4'))
  const mp4 = recordVideoCanvas(fakeCanvas().canvas, new AbortController().signal, FakeRecorder)
  assert.equal((await mp4.finish()).extension, 'mp4')
  FakeRecorder.supported = 'video/webm'
})

test('abort, encoding failure, empty result and premature stop never produce a successful clip', async () => {
  const canvas = fakeCanvas(), abort = new AbortController()
  const recording = recordVideoCanvas(canvas.canvas, abort.signal, FakeRecorder)
  abort.abort(); await assert.rejects(recording.result, { name: 'AbortError' }); assert.equal(canvas.stops(), 1)
  const broken = recordVideoCanvas(fakeCanvas().canvas, new AbortController().signal, FakeRecorder)
  FakeRecorder.instances.at(-1).onerror(); await assert.rejects(broken.result, /编码失败/)
  const early = recordVideoCanvas(fakeCanvas().canvas, new AbortController().signal, FakeRecorder)
  FakeRecorder.instances.at(-1).stop(); await assert.rejects(early.result, /意外中断/)
  class Empty extends FakeRecorder { stop() { this.state = 'inactive'; this.onstop?.() } }
  const empty = recordVideoCanvas(fakeCanvas().canvas, new AbortController().signal, Empty)
  await assert.rejects(empty.finish(), /为空/)
})

test('unsupported encoder or constructor failure releases resources and gives a useful error', () => {
  assert.throws(() => videoMime({ isTypeSupported: () => false }), /不支持/)
  assert.throws(() => recordVideoCanvas({}, new AbortController().signal, FakeRecorder), /不支持/)
  const canvas = fakeCanvas()
  class Broken extends FakeRecorder { constructor() { throw new Error('cannot encode') } }
  assert.throws(() => recordVideoCanvas(canvas.canvas, new AbortController().signal, Broken), /cannot encode/)
  assert.equal(canvas.stops(), 1)
})

function renderHarness(t) {
  const original = Object.fromEntries(['requestAnimationFrame', 'cancelAnimationFrame', 'MediaRecorder'].map(key => [key, Object.getOwnPropertyDescriptor(globalThis, key)]))
  const scheduled = new Map(); let counter = 0, copies = 0, now = 0, stopped = 0
  globalThis.requestAnimationFrame = fn => { scheduled.set(++counter, fn); return counter }
  globalThis.cancelAnimationFrame = id => scheduled.delete(id)
  globalThis.MediaRecorder = FakeRecorder
  t.after(() => { for (const [key, descriptor] of Object.entries(original)) { if (descriptor) Object.defineProperty(globalThis, key, descriptor); else delete globalThis[key] } })
  const ctx = Object.fromEntries(['fillRect', 'beginPath', 'moveTo', 'lineTo', 'stroke', 'fillText'].map(name => [name, () => {}]))
  ctx.drawImage = () => { copies++ }; ctx.createLinearGradient = () => ({ addColorStop() {} }); ctx.measureText = text => ({ width: text.length * 6 })
  const stream = { getTracks: () => [{ stop() { stopped++ } }] }
  const canvas = { getContext: () => ctx, captureStream: () => stream }
  const document = new EventTarget(); document.hidden = false; document.createElement = () => canvas
  const postRender = new CesiumEvent(), cameraMoves = [], restored = [], sources = []
  const viewer = { container: { ownerDocument: document, style: { width: '100%', height: '100%' }, querySelector: () => null },
    resolutionScale: .8, useDefaultRenderLoop: true, resize() {},
    scene: { canvas: {}, mode: SceneMode.SCENE3D, postRender, requestRender() {}, globe: { getHeight: () => 10 }, screenSpaceCameraController: { enableInputs: true } },
    camera: { positionWC: new Cartesian3(1, 2, 3), directionWC: new Cartesian3(0, 0, -1), upWC: new Cartesian3(0, 1, 0),
      lookAt: (target, offset) => cameraMoves.push({ target, offset }), lookAtTransform() {}, setView: state => restored.push(state), cancelFlight() {} },
    dataSources: { add(source) { sources.push(source); return Promise.resolve(source) }, remove() {} },
    isDestroyed: () => false, render() { postRender.raiseEvent() } }
  const frames = [], previews = [], progress = []
  const callbacks = { frame: frame => frames.push(frame), animate() {}, preview: value => previews.push(value), progress: value => progress.push(value) }
  return { viewer, document, frames, previews, progress, sources, callbacks, cameraMoves, restored, copies: () => copies, stopped: () => stopped,
    step() { const next = scheduled.entries().next().value; if (!next) return false; scheduled.delete(next[0]); now += 200; next[1](now); return true },
    pending: () => scheduled.size }
}

test('render pipeline copies post-render scene, creates a real recording blob and restores viewer state', async t => {
  const h = renderHarness(t), input = fixture(), before = JSON.stringify(input)
  const promise = renderDrainageVideo(h.viewer, input, 'centralized', h.callbacks, new AbortController().signal)
  for (let i = 0; i < 400 && h.step(); i++) {}
  const clip = await promise
  assert.equal(clip.extension, 'webm'); assert.equal(clip.blob.size, 2048)
  assert.ok(h.copies() > 200); assert.equal(h.frames.at(-1).uncontrolled_storage_m3, 80)
  assert.equal(h.viewer.container.style.width, '100%'); assert.equal(h.viewer.resolutionScale, .8)
  assert.equal(h.viewer.useDefaultRenderLoop, true); assert.equal(h.viewer.scene.screenSpaceCameraController.enableInputs, true)
  assert.equal(h.viewer.scene.postRender.numberOfListeners, 0); assert.equal(h.pending(), 0); assert.equal(h.stopped(), 1)
  assert.equal(h.restored.length, 1); assert.equal(h.previews.at(-1), null)
  assert.equal(JSON.stringify(input), before)
})

test('render cancellation and backgrounding remove callbacks and restore camera; stale work cannot resume', async t => {
  const h = renderHarness(t), abort = new AbortController()
  const promise = renderDrainageVideo(h.viewer, fixture(), 'centralized', h.callbacks, abort.signal)
  for (let i = 0; i < 30; i++) h.step()
  abort.abort(); await assert.rejects(promise, { name: 'AbortError' })
  assert.equal(h.pending(), 0); assert.equal(h.stopped(), 1); assert.equal(h.viewer.scene.postRender.numberOfListeners, 0)
  const again = renderDrainageVideo(h.viewer, fixture(), 'centralized', h.callbacks, new AbortController().signal)
  h.document.hidden = true; h.document.dispatchEvent(new Event('visibilitychange'))
  await assert.rejects(again, /后台/); assert.equal(h.pending(), 0)
})

test('cross-origin copy failure is reported and original render loop is restored', async t => {
  const h = renderHarness(t)
  h.viewer.render = () => { throw new DOMException('tainted scene', 'SecurityError') }
  const promise = renderDrainageVideo(h.viewer, fixture(), 'centralized', h.callbacks, new AbortController().signal)
  h.step(); await assert.rejects(promise, /tainted scene/)
  assert.equal(h.viewer.useDefaultRenderLoop, true); assert.equal(h.viewer.scene.postRender.numberOfListeners, 0)
})


