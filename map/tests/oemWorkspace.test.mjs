import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse, compileScript } from 'vue/compiler-sfc'
import ts from 'typescript'
import * as vue from 'vue'
import { renderToString } from 'vue/server-renderer'
import * as oemState from '../src/oem/oemState.ts'
import * as mapNavigation from '../src/map/mapNavigation.ts'

async function resultWorkspace(t, api) {
  const previousWindow = globalThis.window
  globalThis.window = { location: { hash: '#/simulation/oem/task/compare/batch' } }
  t.after(() => { globalThis.window = previousWindow })
  const { descriptor } = parse(readFileSync(new URL('../src/views/OemWorkspace.vue', import.meta.url), 'utf8'))
  const code = ts.transpileModule(compileScript(descriptor, { id: 'oem-results' }).content.replaceAll('import.meta.env', '({})'),
    { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
  const exports = {}
  new Function('require', 'exports', code)(name => {
    if (name === 'vue') return vue
    if (name === 'uuid') return { v4: () => 'result-request-key' }
    if (name.endsWith('/oem/api')) return api
    if (name.endsWith('/oem/oemState')) return oemState
    if (name.endsWith('/map/mapNavigation')) return mapNavigation
    if (name.endsWith('/api/api')) return { ApiError: class extends Error {} }
    if (name.endsWith('.vue') || name === '@lucide/vue' || name.includes('/map/') || name.includes('/imageryCapture')) return {}
    throw Error(name)
  }, exports)
  let state
  await renderToString(vue.createSSRApp({ setup() {
    state = exports.default.setup({ active: true, backend: 'online' }, { expose() {}, emit() {} })
    return () => null
  } }))
  return state
}

const oldResult = { id: 'old', model_id: 'fasterseg', model_version: 'fasterseg-v1', status: 'succeeded', result_asset_id: 'old-asset', stats: [{ id: 6, area_m2: 10 }] }
const newResult = { id: 'new', model_id: 'sparsemask', model_version: 'sparsemask-v1', status: 'succeeded', result_asset_id: 'new-asset', stats: [{ id: 4, area_m2: 10 }] }
const resultBatch = { id: 'batch', task_id: 'task', status: 'succeeded', result_asset_id: 'old-asset',
  current_result_id: 'old', pending_result_id: 'new', active_result_id: null, results: [newResult, oldResult] }

test('a pending metadata request does not block the original or healthy result', async t => {
  let release
  const pending = new Promise(resolve => { release = resolve })
  const state = await resultWorkspace(t, { getOemComparison: target => target.result_id === 'new'
    ? pending : Promise.resolve({ original_url: '/input', result_url: '/old' }) })
  state.batch.value = resultBatch
  const loading = state.loadComparison()
  try {
    await new Promise(resolve => setImmediate(resolve))
    assert.equal(state.comparison.value?.original_url, '/input')
    assert.equal(state.comparisonPanes.value[0].url, '/old')
    assert.equal(state.comparisonPanes.value[1].url, null)
  } finally {
    release({ original_url: '/input', result_url: '/new' })
    await loading
  }
})

test('metadata timeout aborts only the pending request and retry reuses healthy cache', async t => {
  let blocked = true, signal
  const calls = []
  const state = await resultWorkspace(t, { getOemComparison: (target, abortSignal) => {
    calls.push(target.result_id)
    if (blocked && target.result_id === 'new') { signal = abortSignal; return new Promise(() => {}) }
    return Promise.resolve({ original_url: '/input', result_url: '/' + target.result_id })
  } })
  state.batch.value = resultBatch
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const loading = state.loadComparison()
  await new Promise(resolve => setImmediate(resolve))
  t.mock.timers.tick(30_000)
  await loading
  assert.equal(signal?.aborted, true)
  assert.equal(state.comparisonPanes.value[0].url, '/old')
  assert.match(state.comparisonPanes.value[1].error, /超时/)
  blocked = false
  await state.loadComparison()
  assert.deepEqual(calls, ['old', 'new', 'new'])
  assert.equal(state.comparisonPanes.value[1].url, '/new')
})

test('retained success remains publishable after a cancelled or failed rerun', async t => {
  const state = await resultWorkspace(t, {})
  for (const status of ['cancelled', 'failed']) {
    const stopped = { ...newResult, status, result_asset_id: null }
    state.batch.value = { ...resultBatch, status, pending_result_id: null, results: [stopped, oldResult] }
    state.selectedResultId.value = oldResult.id
    assert.equal(state.canPublish.value, true)
    state.selectedResultId.value = stopped.id
    assert.equal(state.canPublish.value, false)
    state.selectedResultId.value = oldResult.id
    state.batch.value = { ...state.batch.value, active_result_id: stopped.id, results: [{ ...stopped, status: 'running' }, oldResult] }
    assert.equal(state.canPublish.value, false)
  }
})

test('selected model results pin comparison requests and ignore a late previous model response', async t => {
  let finishOld
  const requests = [], old = new Promise(resolve => { finishOld = resolve })
  const state = await resultWorkspace(t, { getOemComparison: target => {
    requests.push(target)
    return target.result_id === 'old' ? old : Promise.resolve({ model_id: 'sparsemask', result_url: '/new' })
  } })
  state.batch.value = resultBatch
  state.selectedResultId.value = 'old'
  const loadingOld = state.loadComparison()
  state.selectedResultId.value = 'new'
  const loadingNew = state.loadComparison()
  finishOld({ model_id: 'fasterseg', result_url: '/old' })
  await Promise.all([loadingOld, loadingNew])
  assert.deepEqual(requests, [{ batch_id: 'batch', result_id: 'old' }, { batch_id: 'batch', result_id: 'new' }])
  assert.equal(state.comparison.value.result_url, '/new')
  assert.deepEqual(state.statistics.value, newResult.stats)
  assert.equal(state.resultAssetId.value, 'new-asset')
})

test('pending results load once, share inflight requests, and header selection only changes details', async t => {
  const calls = []
  const state = await resultWorkspace(t, { getOemComparison: async target => {
    calls.push(target)
    return { original_url: '/input', result_url: '/' + target.result_id }
  } })
  state.batch.value = resultBatch
  state.selectedResultId.value = 'new'
  await Promise.all([state.loadComparison(), state.loadComparison()])
  assert.equal(calls.length, 2)
  assert.deepEqual(state.comparisonPanes.value.map(pane => pane.id), ['old', 'new'])
  state.selectComparisonResult('old')
  assert.deepEqual(state.statistics.value, oldResult.stats)
  assert.equal(state.resultAssetId.value, 'old-asset')
  await state.loadComparison()
  assert.equal(calls.length, 2)
  for (const status of ['queued', 'running', 'failed', 'cancelled']) {
    state.batch.value = { ...resultBatch, pending_result_id: null, active_result_id: status === 'running' ? 'new' : null,
      results: [{ ...newResult, status, result_asset_id: null }, oldResult] }
    state.selectedResultId.value = 'new'
    assert.deepEqual(state.displayResults.value.map(result => result.id), ['old'])
  }
})

test('selecting a pending result header during metadata loading does not discard the loaded panes', async t => {
  let release
  const ready = new Promise(resolve => { release = resolve })
  const state = await resultWorkspace(t, { getOemComparison: async target => {
    await ready
    return { original_url: '/input', result_url: '/' + target.result_id }
  } })
  state.batch.value = resultBatch
  state.selectedResultId.value = 'new'
  const loading = state.loadComparison()
  state.selectComparisonResult('old')
  release()
  await loading
  assert.equal(state.comparison.value.original_url, '/input')
  assert.deepEqual(state.comparisonPanes.value.map(pane => pane.url), ['/old', '/new'])
  assert.equal(state.selectedPaneId.value, 'old')
})

test('a failed comparison description is isolated to its result and can retry without refetching the original result', async t => {
  const calls = []
  let fail = true
  const state = await resultWorkspace(t, { getOemComparison: async target => {
    calls.push(target.result_id)
    if (target.result_id === 'new' && fail) throw Error('new result unavailable')
    return { original_url: '/input', result_url: '/' + target.result_id }
  } })
  state.batch.value = resultBatch
  state.selectedResultId.value = 'new'
  await state.loadComparison()
  assert.equal(state.comparison.value.original_url, '/input')
  assert.equal(state.comparisonPanes.value[0].url, '/old')
  assert.equal(state.comparisonPanes.value[1].error, 'new result unavailable')
  fail = false
  await state.loadComparison()
  assert.deepEqual(calls, ['old', 'new', 'new'])
  assert.equal(state.comparisonPanes.value[1].error, undefined)
  assert.equal(state.comparisonPanes.value[1].url, '/new')
})

test('workbench alignment reads the latest complete camera without cancelling the current drawing', async t => {
  const state = await resultWorkspace(t, {})
  const camera = { longitude: 113, latitude: 23, height: 900, heading: 1, pitch: -.6, roll: 0, scene_mode: '3d' }
  let saved = { camera, region: { id: 'r', label: '区域', longitude: 113, latitude: 23, range: 900, pitch: -45 } }
  window.localStorage = { getItem: () => JSON.stringify(saved) }
  const seen = []
  state.controller.value = { setCamera: value => seen.push(value), cancelAreaSelection: () => assert.fail('drawing must remain active') }
  state.drawing.value = true
  state.alignWorkbenchView()
  saved = { ...saved, camera: { ...camera, longitude: 114, scene_mode: '2d' } }
  state.alignWorkbenchView()
  assert.deepEqual(seen, [camera, saved.camera])
  assert.equal(state.drawing.value, true)
  window.localStorage.getItem = () => null
  state.alignWorkbenchView()
  assert.equal(state.workbenchCamera.value, null)
  assert.equal(seen.length, 2)
})

test('new-old choice requires confirmation and does not optimistically replace retained results', async t => {
  const writes = [], preview = { batch_id: 'batch', keep_result_id: 'new', preview_token: 'confirmed', will_publish: true, cleanup_assets: [], retained_assets: [] }
  const state = await resultWorkspace(t, {
    getResultChoicePreview: async (id, keep) => { assert.equal(id, 'batch'); assert.equal(keep, 'new'); return preview },
    chooseOemResult: async (...args) => { writes.push(args); return { id: 'operation', task_id: 'task', status: 'queued', kind: 'result_choice' } },
    getOemBatches: async () => [resultBatch], getOemGroups: async () => [],
    getOemComparison: async () => ({ model_id: 'sparsemask', result_url: '/new' }),
  })
  state.task.value = { id: 'task', name: '任意任务' }
  state.batch.value = resultBatch
  await state.requestResultChoice('new')
  assert.equal(state.choicePreview.value.preview_token, 'confirmed')
  assert.equal(writes.length, 0)
  state.choicePreview.value = null
  assert.equal(state.batch.value.current_result_id, 'old')
  await state.requestResultChoice('new')
  await state.confirmResultChoice()
  assert.deepEqual(writes, [['batch', 'new', 'confirmed', 'result-request-key']])
  assert.equal(state.batch.value.current_result_id, 'old')
  assert.equal(state.batch.value.pending_result_id, 'new')
  assert.equal(state.taskBusy.value, true)
})

test('workspace actions wait for task and model initialization instead of dropping the first upload click', async t => {
  let ready
  const pending = new Promise(resolve => { ready = resolve })
  const state = await resultWorkspace(t, { getOemStatus: async () => ({ configured: true }),
    getOemTask: async () => ({ id: 'task', name: 'test' }), getOemBatches: async () => [],
    getOemGroups: async () => [], getOemModels: () => pending })
  window.location.hash = '#/simulation/oem/task/select'
  const loading = state.loadPage()
  assert.equal(state.pageLoading.value, true)
  assert.equal(state.canAct.value, false)
  ready([])
  await loading
  assert.equal(state.pageLoading.value, false)
  assert.equal(state.task.value.id, 'task')
  assert.equal(state.canAct.value, true)
})

test('an older poll cannot move a newly prepared upload back to positioning', async () => {
  const previousWindow = globalThis.window
  globalThis.window = { location: { hash: '#/simulation/oem/task/compare/batch' } }
  try {
    const { descriptor } = parse(readFileSync(new URL('../src/views/OemWorkspace.vue', import.meta.url), 'utf8'))
    const source = compileScript(descriptor, { id: 'oem-workspace-race' }).content.replaceAll('import.meta.env', '({})')
    const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
    let resolveOld, calls = 0
    const old = new Promise(resolve => { resolveOld = resolve })
    const positioning = { id: 'batch', task_id: 'task', status: 'positioning', result_asset_id: null }
    const prepared = { ...positioning, status: 'prepared' }
    const api = { getOemBatches: () => ++calls === 1 ? old : Promise.resolve([prepared]), getOemComparison: async () => ({ bounds: [113,23,114,24] }) }
    const exports = {}
    new Function('require', 'exports', code)(name => {
      if (name === 'vue') return vue
      if (name === 'uuid') return { v4: () => 'test-key' }
      if (name.endsWith('/oem/api')) return api
      if (name.endsWith('/oem/oemState')) return oemState
      if (name.endsWith('/api/api')) return { ApiError: class extends Error {} }
      if (name.endsWith('.vue') || name === '@lucide/vue' || name.includes('/map/') || name.includes('/imageryCapture')) return {}
      throw Error(name)
    }, exports)
    let state
    await renderToString(vue.createSSRApp({ setup() {
      state = exports.default.setup({ active: true, backend: 'online' }, { expose() {}, emit() {} })
      return () => null
    } }))
    state.task.value = { id: 'task', name: '任意任务' }
    state.batch.value = positioning
    const polling = state.refresh()
    const preparing = state.imagePrepared(prepared)
    assert.equal(state.busy.value, true, 'actions stay disabled until the prepared comparison is ready')
    await preparing
    assert.equal(state.busy.value, false)
    resolveOld([positioning])
    await polling
    assert.equal(state.batch.value.status, 'prepared')
    assert.equal(state.batches.value[0].status, 'prepared')
  } finally { globalThis.window = previousWindow }
})

test('finishing an OEM footprint displays it before capture and redrawing clears it', async () => {
  const previousWindow = globalThis.window
  globalThis.window = { location: { hash: '#/simulation/oem/task/select' } }
  try {
    const { descriptor } = parse(readFileSync(new URL('../src/views/OemWorkspace.vue', import.meta.url), 'utf8'))
    const source = compileScript(descriptor, { id: 'oem-drawing-camera' }).content.replaceAll('import.meta.env', '({})')
    const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
    const geometry = { type: 'Polygon', coordinates: [[[113, 23], [114, 23], [114, 24], [113, 23]]] }
    const camera = { longitude: 113.5, latitude: 23.5, height: 1200, heading: .5, pitch: -.7, roll: .1, scene_mode: '3d' }
    const original = { ...camera }, provider = {}, captures = [], previews = []
    const exports = {}
    new Function('require', 'exports', code)(name => {
      if (name === 'vue') return vue
      if (name === 'uuid') return { v4: () => 'test-key' }
      if (name.endsWith('/oem/oemState')) return oemState
      if (name.endsWith('/api/api')) return { ApiError: class extends Error {} }
      if (name.includes('/imageryCapture')) return { capturePlan: (...args) => { captures.push(args); return { blocked: false } } }
      if (name.endsWith('.vue') || name === '@lucide/vue' || name.includes('/map/') || name.endsWith('/oem/api')) return {}
      throw Error(name)
    }, exports)
    let state, finish
    await renderToString(vue.createSSRApp({ setup() {
      state = exports.default.setup({ active: true, backend: 'online' }, { expose() {}, emit() {} })
      return () => null
    } }))
    state.controller.value = { beginAreaSelection: (mode, callback) => { assert.equal(mode, 'polygon'); finish = callback },
      setAreaPreview: value => previews.push(value),
      getCamera: () => camera, setCamera: value => Object.assign(camera, value),
      getImageryMetersPerPixel: () => 2.5, getImagerySource: () => provider }
    state.startDrawing()
    assert.equal(state.drawing.value, true)
    finish(geometry)
    assert.deepEqual(previews, [null, geometry])
    assert.deepEqual(camera, original)
    assert.deepEqual(captures, [[provider, geometry, 2.5]])
    assert.equal(state.drawing.value, false)
    assert.equal(state.error.value, '')
    state.startDrawing()
    assert.deepEqual(previews, [null, geometry, null])
    assert.equal(state.plan.value, null)
  } finally { globalThis.window = previousWindow }
})
