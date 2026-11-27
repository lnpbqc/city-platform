import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse, compileScript } from 'vue/compiler-sfc'
import ts from 'typescript'
import * as vue from 'vue'
import { renderToString } from 'vue/server-renderer'
import * as oemState from '../src/oem/oemState.ts'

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

test('finishing an OEM footprint keeps the tilted camera and uses its geographic geometry for capture', async () => {
  const previousWindow = globalThis.window
  globalThis.window = { location: { hash: '#/simulation/oem/task/select' } }
  try {
    const { descriptor } = parse(readFileSync(new URL('../src/views/OemWorkspace.vue', import.meta.url), 'utf8'))
    const source = compileScript(descriptor, { id: 'oem-drawing-camera' }).content.replaceAll('import.meta.env', '({})')
    const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
    const geometry = { type: 'Polygon', coordinates: [[[113, 23], [114, 23], [114, 24], [113, 23]]] }
    const camera = { longitude: 113.5, latitude: 23.5, height: 1200, heading: .5, pitch: -.7, roll: .1, scene_mode: '3d' }
    const original = { ...camera }, provider = {}, captures = []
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
      getCamera: () => camera, setCamera: value => Object.assign(camera, value),
      getImageryMetersPerPixel: () => 2.5, getImagerySource: () => provider }
    state.startDrawing()
    assert.equal(state.drawing.value, true)
    finish(geometry)
    assert.deepEqual(camera, original)
    assert.deepEqual(captures, [[provider, geometry, 2.5]])
    assert.equal(state.drawing.value, false)
    assert.equal(state.error.value, '')
  } finally { globalThis.window = previousWindow }
})
