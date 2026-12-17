import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { randomUUID } from 'node:crypto'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import * as vue from 'vue'
import { mapLayer } from '../src/layers/types.ts'

const { descriptor } = parse(await readFile(new URL('../src/views/BuildingWorkspace.vue', import.meta.url), 'utf8'))
const javascript = ts.transpileModule(descriptor.scriptSetup.content.replaceAll('import.meta.env', '({})'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText
const create = new Function('require', 'defineProps', 'defineEmits', 'exports', `${javascript}
  return { workMode, mode, ready, current, heatmapData, previewLayers, heatOpacity, error, publishedLayer,
    switchWorkMode, selectJob, confirmImage, submitCapture, publish, attachFootprints,
    configure(map) { controller = map; file = new File(['image'], 'image.png'); source = {}; plan.value = { selectedPixels: [8, 8] }; captureKey = 'capture'; } }
`)
const job = { id: 'job', status: 'succeeded', artifact_url: '/api/buildings/jobs/job/artifacts', bounds: [113, 23, 113.01, 23.01] }
const grid = { width: 1, height: 1, heights: [30], bounds: job.bounds, building_count: 1, cell_size_m: 20 }
function setup(t, data = grid) {
  const calls = [], loaded = [], removed = [], hooks = []
  const controller = { remove: layer => removed.push(layer), load: async layer => { loaded.push(layer); layer.status = 'ready'; layer.attached = true },
    cancelAreaSelection() {}, setAreaPreview() {}, setCamera() {}, setImageOverlay: async () => {}, appearance() {}, tilt() {}, destroy() {} }
  const request = async (url, options) => {
    calls.push({ url, options })
    if (url.endsWith('/heatmap')) return data
    if (url.endsWith('/artifacts')) return { type: 'FeatureCollection', features: [] }
    if (url.endsWith('/overlay')) return { overlay_url: 'image', overlay_bounds: job.bounds }
    if (url.includes('/publish')) return { id: 'published', asset_id: job.id, building_display: url.split('=')[1] }
    if (url.endsWith('/upload') || url.endsWith('/capture')) return job
    return []
  }
  const modules = {
    vue: { ...vue, onMounted() {}, onBeforeUnmount: fn => hooks.push(fn) },
    uuid: { v4: randomUUID }, '../api/api': { request }, '../layers/types': { mapLayer },
    '../oem/imageryCapture': { captureAvailableTiles: async () => ({ form: new FormData() }) },
  }
  const scope = vue.effectScope()
  const state = scope.run(() => create(id => modules[id] ?? {}, () => ({ layers: [] }), () => () => {}, {}))
  state.configure(controller)
  t.after(() => { hooks.forEach(fn => fn()); scope.stop() })
  return { state, calls, loaded, removed }
}

test('switching result modes reuses the task and excludes provided footprints from heatmap inputs', async t => {
  const { state, calls, loaded, removed } = setup(t)
  state.mode.value = 'provided'
  assert.equal(state.ready.value, false)
  await state.selectJob(job)
  await state.switchWorkMode('heatmap')
  assert.equal(state.ready.value, true)
  assert.equal(loaded.at(-1).building_display, 'heatmap')
  assert.equal(loaded.at(-1).heightHeatmap, grid)
  assert.equal(removed.length, 1)
  const form = new FormData()
  state.attachFootprints(form)
  assert.deepEqual([...form], [])
  await state.switchWorkMode('model')
  assert.equal(state.mode.value, 'provided')
  assert.equal(state.ready.value, false)
  assert.equal(calls.some(call => call.options?.method === 'POST'), false)
})

for (const entry of ['upload', 'capture']) test(`heatmap ${entry} input estimates automatically and publishes its display mode`, async t => {
  const { state, calls } = setup(t)
  state.mode.value = 'provided'
  await state.switchWorkMode('heatmap')
  if (entry === 'upload') await state.confirmImage({})
  else await state.submitCapture()
  assert.equal(state.error.value, '')
  assert.equal(state.heatmapData.value.building_count, 1)
  const submitted = calls.find(call => call.url.endsWith('/' + entry))
  assert.ok(submitted)
  assert.equal(submitted.options.body.has('footprints'), false)
  assert.equal(submitted.options.body.has('footprint_asset_id'), false)
  await state.publish()
  assert.ok(calls.some(call => call.url.endsWith('/publish?display=heatmap')))
  assert.equal(state.publishedLayer.value.building_display, 'heatmap')
})

test('empty heatmap leaves no renderable preview', async t => {
  const { state, loaded } = setup(t, { ...grid, building_count: 0, bounds: null, heights: [], width: 0, height: 0 })
  await state.switchWorkMode('heatmap')
  await state.selectJob(job)
  assert.equal(state.heatmapData.value.building_count, 0)
  assert.equal(state.previewLayers.value.length, 0)
  assert.equal(loaded.length, 0)
})
