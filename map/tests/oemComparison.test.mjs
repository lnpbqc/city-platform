import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse, compileScript } from 'vue/compiler-sfc'
import ts from 'typescript'
import * as vue from 'vue'

async function comparison() {
  const providers = [], viewers = [], mounted = [], unmounted = []
  class Event {
    listeners = new Set()
    addEventListener(fn) { this.listeners.add(fn); return () => this.listeners.delete(fn) }
    raise() { for (const fn of this.listeners) fn() }
  }
  class Vector {
    constructor(value = 0) { this.value = value }
    clone() { return new Vector(this.value) }
  }
  class Provider {
    errorEvent = new Event()
    constructor({ url }) { this.url = url; providers.push(this) }
  }
  class Viewer {
    imageryLayers = { removeAll() {}, addImageryProvider() {} }
    camera = { changed: new Event(), position: new Vector(), direction: new Vector(), up: new Vector(), right: new Vector(),
      frustum: { left: -1, right: 1, top: 1, bottom: -1 }, view: null,
      setView({ destination }) { this.view = destination; this.position = new Vector(destination[0]) } }
    scene = { globe: { tileLoadProgressEvent: new Event() }, morphTo2D() {}, requestRender() {} }
    constructor() { viewers.push(this) }
    resize() {}
    destroy() { this.destroyed = true }
  }
  const { descriptor } = parse(readFileSync(new URL('../src/oem/OemComparison.vue', import.meta.url), 'utf8'))
  const code = ts.transpileModule(compileScript(descriptor, { id: 'comparison-test' }).content,
    { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
  const exports = {}
  new Function('require', 'exports', code)(name => {
    if (name === 'vue') return { ...vue, onMounted: fn => mounted.push(fn), watch() {}, onBeforeUnmount: fn => unmounted.push(fn) }
    if (name === 'cesium') return { Viewer, UrlTemplateImageryProvider: Provider,
      Cartesian3: { equalsEpsilon: (a, b) => a.value === b.value }, Color: { fromCssColorString() {} },
      Rectangle: { fromDegrees: (...bounds) => bounds } }
    if (name === './oemState') return { sameFrustum: (a, b) => JSON.stringify(a) === JSON.stringify(b) }
    if (name === '@lucide/vue') return {}
    throw Error(name)
  }, exports)
  const props = vue.reactive({ original: { bounds: [0, 0, 1, 1], original_url: '/input' },
    results: [{ id: 'old', title: 'FasterSeg', url: '/old' }], selectedResultId: 'old', busy: false })
  const state = exports.default.setup(props, { expose() {}, emit() {} })
  state.setHost('original', {})
  state.setHost('old', {})
  await mounted[0]()
  return { providers, viewers, props, state, paint: state.paint, unmount: unmounted[0] }
}

test('adding, selecting and retaining results reuses original and retained viewers/providers', async () => {
  const { providers, viewers, props, state, paint, unmount } = await comparison()
  viewers[0].camera.position = new viewers[0].camera.position.constructor(42)
  viewers[0].camera.frustum.right = 5
  viewers[0].camera.changed.raise()
  props.results = [...props.results, { id: 'new', title: 'SparseMask', url: '/new' }]
  state.setHost('new', {})
  await paint()
  assert.equal(viewers.length, 3)
  assert.equal(providers.length, 3)
  assert(viewers.every(viewer => viewer.camera.position.value === 42))
  viewers[2].camera.position.value = 55
  viewers[2].camera.changed.raise()
  assert(viewers.every(viewer => viewer.camera.position.value === 55))
  props.selectedResultId = 'new'
  await paint()
  assert.equal(providers.length, 3)
  props.results = [props.results[1]]
  await paint()
  assert.equal(viewers[1].destroyed, true)
  assert.equal(viewers[2].destroyed, undefined)
  assert.equal(providers.length, 3)
  assert.equal(viewers[0].camera.position.value, 55)
  props.original = { ...props.original, bounds: [2, 3, 4, 5] }
  await paint()
  assert.deepEqual(viewers[0].camera.view, [2, 3, 4, 5])
  state.reset()
  assert.deepEqual(viewers[2].camera.view, [2, 3, 4, 5])
  unmount()
  assert(viewers.every(viewer => viewer.destroyed))
})

test('provider failures stay in their own pane and stale failures are ignored', async () => {
  const { providers, props, state, paint, unmount } = await comparison()
  const stale = [...providers[1].errorEvent.listeners][0]
  props.results = [{ ...props.results[0], url: '/replaced' }]
  await paint()
  stale()
  assert.equal(state.paneErrors.value.old, '')
  ;[...providers[2].errorEvent.listeners][0]()
  assert.match(state.paneErrors.value.old, /加载失败/)
  assert.equal(state.paneErrors.value.original, '')
  assert.equal(providers.length, 3)
  unmount()
  assert(providers.every(provider => provider.errorEvent.listeners.size === 0))
})
