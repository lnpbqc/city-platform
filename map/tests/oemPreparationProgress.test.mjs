import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse, compileScript } from 'vue/compiler-sfc'
import ts from 'typescript'
import * as vue from 'vue'
import { renderToString } from 'vue/server-renderer'

const { descriptor } = parse(readFileSync(new URL('../src/oem/OemPreparationProgress.vue', import.meta.url), 'utf8'))
const code = ts.transpileModule(compileScript(descriptor, { id: 'preparation-progress', inlineTemplate: true }).content,
  { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
const exports = {}
new Function('require', 'exports', code)(name => {
  if (name === 'vue') return vue
  if (name === '@lucide/vue') return new Proxy({}, { get: () => () => null })
  if (name.endsWith('UiTooltip.vue')) return { props: ['text'], setup: (props, { slots }) => () => vue.h('div', { 'data-tooltip': props.text }, slots.default?.()) }
  throw Error(name)
}, exports)
const html = progress => renderToString(vue.createSSRApp(exports.default, { progress }))

test('tile progress exposes the actual fraction and percentage without showing a page notice', async () => {
  const value = await html({ stage: '准备影像', done: 20, total: 48 })
  assert.match(value, /41\.7% · 20\/48 张瓦片/)
  assert.match(value, /aria-valuenow="41\.7"/)
  assert.match(value, /width:41\.7%/)
  assert.match(value, /aria-label="取消准备影像"/)
})
test('upload and crop stages have no fabricated percentage', async () => {
  const value = await html({ stage: '上传影像并裁剪', done: null, total: null })
  assert.match(value, /暂无可计量进度/)
  assert.match(value, /indeterminate/)
  assert.doesNotMatch(value, /aria-valuenow/)
})
