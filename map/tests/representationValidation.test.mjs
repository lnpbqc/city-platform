import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import * as vue from 'vue'

const source = await readFile(new URL('../src/components/representation/RepresentationValidationPanel.vue', import.meta.url), 'utf8')
const { descriptor } = parse(source)
const javascript = ts.transpileModule(descriptor.scriptSetup.content, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText
const create = new Function('require', 'defineProps', 'defineEmits', 'exports', 'window', `${javascript}
  return { activeRun, actionError, compatibility, mode, openRun, predictions, predictionsLoading, startRun }
`)

const run = (id, status = 'succeeded') => ({ id, status, mode: 'infer', tasks: ['population'] })
const predictionsFor = id => ({ rows: [{ grid_id: id, task: 'population' }] })
const settle = () => new Promise(resolve => setImmediate(resolve))

function setup(t, api) {
  const props = vue.reactive({ active: true })
  const hooks = []
  const timers = new Set()
  const window = {
    setTimeout(callback) { timers.add(callback); return callback },
    clearTimeout(callback) { timers.delete(callback) },
  }
  const readEmptyList = async () => ({ items: [] })
  const modules = {
    vue: { ...vue, onMounted() {}, onBeforeUnmount: callback => hooks.push(callback) },
    '../../api/api': { ApiError: class extends Error {} },
    '../../api/urbanRepresentation': {
      listRepresentationModelPackages: readEmptyList,
      listRepresentationDataPackages: readEmptyList,
      listRepresentationRuns: readEmptyList,
      ...api,
    },
  }
  const scope = vue.effectScope()
  const panel = scope.run(() => create(id => modules[id] ?? {}, () => props, () => () => {}, {}, window))
  t.after(() => { hooks.forEach(callback => callback()); scope.stop() })
  return { panel, props, timers, poll() {
    assert.equal(timers.size, 1)
    const [callback] = timers
    timers.delete(callback)
    callback()
  } }
}

test('a late prediction response does not replace the selected run results', async t => {
  const first = Promise.withResolvers()
  const { panel } = setup(t, {
    getRepresentationPredictions: id => id === 'A' ? first.promise : Promise.resolve(predictionsFor(id)),
  })
  panel.openRun(run('A'))
  panel.openRun(run('B'))
  await settle()
  assert.deepEqual(panel.predictions.value, predictionsFor('B').rows)

  first.resolve(predictionsFor('A'))
  await settle()
  assert.equal(panel.activeRun.value.id, 'B')
  assert.deepEqual(panel.predictions.value, predictionsFor('B').rows)
})

test('an old poll failure cannot report an error or start another poll after a switch', async t => {
  const previousPoll = Promise.withResolvers()
  const { panel, poll, timers } = setup(t, {
    getRepresentationRun: () => previousPoll.promise,
    getRepresentationPredictions: async id => predictionsFor(id),
  })
  panel.openRun(run('A', 'running'))
  poll()
  panel.openRun(run('B'))
  await settle()

  previousPoll.reject(new Error('old status request failed'))
  await settle()
  assert.equal(panel.activeRun.value.id, 'B')
  assert.equal(panel.actionError.value, '')
  assert.equal(timers.size, 0)
})

test('leaving and returning to the validation tab restarts only the current polling', async t => {
  const pending = []
  const { panel, poll, props, timers } = setup(t, {
    getRepresentationRun(_id, signal) {
      const response = Promise.withResolvers()
      pending.push({ response, signal })
      return response.promise
    },
    getRepresentationPredictions: async id => predictionsFor(id),
  })
  panel.openRun(run('A', 'running'))
  poll()
  props.active = false
  await vue.nextTick()
  assert.equal(pending[0].signal?.aborted, true)

  props.active = true
  await vue.nextTick()
  poll()
  pending[0].response.resolve(run('A', 'failed'))
  pending[1].response.resolve(run('A'))
  await settle()
  assert.equal(panel.activeRun.value.status, 'succeeded')
  assert.deepEqual(panel.predictions.value, predictionsFor('A').rows)
  assert.equal(panel.actionError.value, '')
  assert.equal(timers.size, 0)
})

test('duplicate clicks create one run and a failed submission can be retried', async t => {
  const first = Promise.withResolvers()
  const retry = Promise.withResolvers()
  const calls = []
  const { panel, timers } = setup(t, {
    createRepresentationRun(payload) {
      calls.push(payload)
      return calls.length === 1 ? first.promise : retry.promise
    },
  })
  panel.mode.value = 'infer'
  panel.compatibility.value = { compatible: true, can_infer: true }

  const submitted = panel.startRun()
  const duplicate = panel.startRun()
  assert.equal(calls.length, 1)

  first.reject(new Error('submission failed'))
  await Promise.all([submitted, duplicate])
  assert.equal(panel.actionError.value, 'submission failed')
  const resubmitted = panel.startRun()
  assert.equal(calls.length, 2)
  retry.resolve(run('B', 'queued'))
  await resubmitted
  assert.equal(panel.activeRun.value.id, 'B')
  assert.equal(timers.size, 1)
})
