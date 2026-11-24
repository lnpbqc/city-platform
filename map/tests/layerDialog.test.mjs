import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import * as vue from 'vue'
import * as poi from '../src/map/poi.ts'
import * as tree from '../src/layers/layerTree.ts'

const { descriptor } = parse(readFileSync(new URL('../src/components/layers/LayerDialog.vue', import.meta.url), 'utf8'))
const source = ts.transpileModule(descriptor.scriptSetup.content, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
const create = new Function('require', 'defineProps', 'defineEmits', 'exports', source + '\nreturn { categoryChoice, newCategory, category, availableCategories, kind, file, error, selectFile, submit, limits, limitsLoading, limitsError, loadLimits, formatLimit, mode, name, url }')
const limits = { geojson_max_bytes: 1024 ** 3, zip_max_bytes: 10 * 1024 ** 3, zip_expanded_max_bytes: 20 * 1024 ** 3, zip_max_entries: 10000000 }
async function setup({ fetchLimits = async () => limits, load = true } = {}) {
  const calls = [], events = []
  const dialog = create(name => {
    if (name === 'vue') return { ...vue, onMounted() {}, onBeforeUnmount() {} }
    if (name === '../../map/poi') return poi
    if (name === '../../layers/layerTree') return tree
    if (name === '@lucide/vue') return {}
    if (name === '../../api/api') return {
      getUploadLimits: fetchLimits,
      uploadLayer: async body => { calls.push(body); return { id: 'saved' } },
      registerAsset: async body => ({ entry_url: body.location }),
      saveLayer: async body => { calls.push(body); return { id: 'saved' } },
    }
    throw Error(name)
  }, () => ({ categories: ['社区设施', '社区设施'] }), () => (...event) => events.push(event), {})
  if (load) await dialog.loadLimits()
  return { dialog, calls, events }
}
test('category options reuse saved categories; only a valid submitted new name is persisted', async () => {
  const { dialog, calls, events } = await setup()
  assert.equal(dialog.availableCategories.value.filter(value => value === '社区设施').length, 1)
  dialog.categoryChoice.value = '__new_category__'
  dialog.newCategory.value = '   '
  await dialog.submit()
  assert.match(dialog.error.value, /分类名称/)
  assert.equal(calls.length, 0)
  dialog.newCategory.value = ' 社区设施 '
  dialog.file.value = new File(['{}'], 'points.geojson')
  await dialog.submit()
  assert.equal(calls[0].get('category'), '社区设施')
  assert.equal(events[0][0], 'saved')
})
test('GeoJSON accepts exactly 1 GiB and rejects one byte more; ZIP is capped at 10 GiB', async () => {
  const { dialog, calls } = await setup()
  const chosen = size => { const file = new File(['{}'], 'points.geojson'); Object.defineProperty(file, 'size', { value: size }); return file }
  dialog.selectFile({ target: { files: [chosen(1073741825)] } })
  await dialog.submit()
  assert.match(dialog.error.value, /上限/)
  assert.equal(calls.length, 0)
  dialog.selectFile({ target: { files: [chosen(1073741824)] } })
  await dialog.submit()
  assert.equal(calls.length, 1)
  dialog.kind.value = '3dtiles'
  dialog.selectFile({ target: { files: [chosen(10 * 1024 ** 3 + 1)] } })
  assert.match(dialog.error.value, /10 GiB/)
})

test('file validation and size labels use the limits supplied by the backend', async () => {
  const { dialog, calls } = await setup({ fetchLimits: async () => ({ ...limits, geojson_max_bytes: 4, zip_max_bytes: 8 }) })
  dialog.selectFile({ target: { files: [new File(['12345'], 'small.json')] } })
  await dialog.submit()
  assert.match(dialog.error.value, /上限/)
  assert.equal(calls.length, 0)
  dialog.selectFile({ target: { files: [new File(['1234'], 'small.json')] } })
  await dialog.submit()
  assert.equal(calls.length, 1)
  dialog.kind.value = '3dtiles'
  dialog.selectFile({ target: { files: [new File(['123456789'], 'small.zip')] } })
  await dialog.submit()
  assert.equal(calls.length, 1)
  assert.equal(dialog.formatLimit(2 * 1024 ** 3), '2 GiB')
  assert.equal(dialog.formatLimit(3 * 1024 ** 2), '3 MiB')
})

test('loading and failed limits block uploads, allow URL registration and support retry', async () => {
  let resolveLimits, attempts = 0
  const { dialog, calls } = await setup({ load: false, fetchLimits: () => {
    attempts++
    return new Promise(resolve => { resolveLimits = resolve })
  } })
  const pending = dialog.loadLimits()
  dialog.file.value = new File(['{}'], 'small.json')
  await dialog.submit()
  assert.equal(calls.length, 0)
  assert.equal(dialog.limitsLoading.value, true)
  resolveLimits(limits)
  await pending
  await dialog.submit()
  assert.equal(calls.length, 1)
  assert.equal(attempts, 1)

  let failing = true
  const failed = await setup({ fetchLimits: async () => {
    if (failing) throw Error('上传限制读取失败')
    return limits
  } })
  assert.match(failed.dialog.limitsError.value, /上传限制读取失败/)
  failed.dialog.file.value = new File(['{}'], 'small.json')
  await failed.dialog.submit()
  assert.equal(failed.calls.length, 0)
  failed.dialog.mode.value = 'url'
  failed.dialog.url.value = 'https://example.invalid/tileset.json'
  await failed.dialog.submit()
  assert.equal(failed.calls.length, 1)
  failing = false
  await failed.dialog.loadLimits()
  assert.equal(failed.dialog.limitsError.value, '')
  failed.dialog.mode.value = 'upload'
  await failed.dialog.submit()
  assert.equal(failed.calls.length, 2)
})
