import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { compileScript, parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import * as vue from 'vue'
import * as tree from '../src/layers/layerTree.ts'
import * as oemState from '../src/oem/oemState.ts'

const { descriptor } = parse(readFileSync(new URL('../src/components/layers/LayerPanel.vue', import.meta.url), 'utf8'))
const script = ts.transpileModule(compileScript(descriptor, { id: 'layer-panel-test', inlineTemplate: true }).content,
  { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
const exports = {}
const tooltip = { inheritAttrs: false, setup: (_props, { slots }) => () => slots.default?.() }
const LayerItem = { props: ['layer'], setup: props => () => vue.h('article', { 'data-layer-id': props.layer.id }, props.layer.name) }
new Function('require', 'exports', script)(name => {
  if (name === 'vue') return { ...vue, Transition: tooltip, vModelText: {} }
  if (name.endsWith('UiTooltip.vue') || name.endsWith('ConfirmDialog.vue')) return tooltip
  if (name.endsWith('LayerItem.vue')) return LayerItem
  if (name.endsWith('layerTree')) return tree
  if (name.endsWith('oemState')) return oemState
  if (name === '@lucide/vue') return new Proxy({}, { get: () => () => null })
  throw Error(name)
}, exports)

const walk = n => [n, ...(n.children ?? []).flatMap(walk)]
const tick = async () => { await vue.nextTick(); await vue.nextTick() }
function mount(layers, filter = 'ordinary') {
  const node = tag => ({ tag, props: {}, children: [] })
  const renderer = vue.createRenderer({
    createElement: node, createText: text => ({ ...node('#text'), text }), createComment: () => node('#comment'),
    setText: (n, text) => { n.text = text }, setElementText: (n, text) => { n.text = text; n.children = [] },
    patchProp: (n, k, _old, value) => { n.props[k] = value },
    insert(n, p, a) {
      if (n.parent) n.parent.children.splice(n.parent.children.indexOf(n), 1)
      n.parent = p
      const i = p.children.indexOf(a)
      p.children.splice(i < 0 ? p.children.length : i, 0, n)
    },
    remove(n) { if (n.parent) n.parent.children.splice(n.parent.children.indexOf(n), 1) },
    parentNode: n => n.parent, nextSibling: n => n.parent?.children[n.parent.children.indexOf(n) + 1] ?? null,
  })
  const props = vue.reactive({ layers, open: true, filter, backend: 'online', catalogError: '', ordering: false, orderError: '' })
  const toggled = [], root = node('root')
  const app = renderer.createApp({ render: () => vue.h(exports.default, { ...props,
    onToggle: layer => { toggled.push(layer.id); layer.visible = !layer.visible },
  }) })
  app.mount(root)
  return { root, props, toggled, find: label => walk(root).find(n => n.props['aria-label'] === label), close: () => app.unmount() }
}

test('group visibility includes searched-out and built-in members and remains independent of folding', async t => {
  const ctx = mount([
    { id: 'a', name: '可搜索', category: '生活设施', attached: true, visible: true, builtin: false },
    { id: 'b', name: '其他名称', category: '生活设施', attached: true, visible: false, builtin: true },
    { id: 'c', name: '尚未加入', category: '生活设施', attached: false, visible: true },
    { id: 'd', name: '另一组', category: '水体', attached: true, visible: true },
  ], 'mine')
  t.after(ctx.close)
  ctx.find('搜索图层').props['onUpdate:modelValue']('可搜索')
  await tick()
  const toggle = ctx.find('隐藏生活设施分类全部图层')
  assert.equal(toggle.tag, 'button')
  assert.equal(toggle.props.type, 'button')
  assert.equal(toggle.props['aria-pressed'], 'mixed')
  assert.equal(walk(ctx.root).filter(n => n.props['data-layer-id']).length, 1)
  ctx.find('折叠或展开生活设施分类').props.onClick()
  await tick()
  assert.equal(ctx.find('折叠或展开生活设施分类').props['aria-expanded'], false)
  assert.equal(walk(ctx.root).filter(n => n.props['data-layer-id']).length, 0)
  toggle.props.onClick()
  await tick()
  assert.deepEqual(ctx.toggled, ['a'])
  assert.equal(ctx.find('显示生活设施分类全部图层').props['aria-pressed'], false)
  ctx.find('显示生活设施分类全部图层').props.onClick()
  await tick()
  assert.deepEqual(ctx.toggled, ['a', 'a', 'b'])
  assert.equal(ctx.find('隐藏生活设施分类全部图层').props['aria-pressed'], true)
  assert.equal(ctx.props.layers[2].visible, true)
  assert.equal(ctx.props.layers[3].visible, true)
})

test('thematic region visibility is independent and the parent controls all regions', async () => {
  const ctx = mount([
    { id: 'a', name: '水体', category: '专题', group_id: 'A', group_name: '区域甲', attached: true, visible: true },
    { id: 'b', name: '建筑', category: '专题', group_id: 'A', group_name: '区域甲', attached: true, visible: false },
    { id: 'c', name: '水体', category: '专题', group_id: 'B', group_name: '区域乙', attached: true, visible: true },
  ], 'simulation')
  ctx.find('折叠或展开区域甲任务').props.onClick()
  await tick()
  ctx.find('隐藏区域甲任务').props.onClick()
  await tick()
  assert.deepEqual(ctx.toggled, ['a'])
  assert.equal(ctx.props.layers[2].visible, true)
  ctx.find('显示区域甲任务').props.onClick()
  await tick()
  assert.deepEqual(ctx.toggled, ['a', 'a', 'b'])
  ctx.find('隐藏遥感解译分类全部图层').props.onClick()
  await tick()
  assert.ok(ctx.props.layers.every(layer => !layer.visible))
})

test('origin tabs isolate management even for identical category names without changing visibility', async t => {
  const ctx = mount([
    { id: 'normal', name: '普通专题', category: '专题', attached: true, visible: true },
    { id: 'oem', name: '水体', category: '专题', group_id: 'group', group_name: '识别任务', attached: true, visible: true },
  ], 'ordinary')
  t.after(ctx.close)
  const shown = () => walk(ctx.root).filter(n => n.props['data-layer-id']).map(n => n.props['data-layer-id'])
  assert.deepEqual(shown(), ['normal'])
  ctx.props.filter = 'simulation'
  await tick()
  assert.deepEqual(shown(), ['oem'])
  assert.deepEqual(ctx.toggled, [])
  ctx.find('隐藏遥感解译分类全部图层').props.onClick()
  await tick()
  assert.deepEqual(ctx.toggled, ['oem'])
  assert.equal(ctx.props.layers[0].visible, true)
})

test('selection boxes appear only in batch mode and clear when leaving it', async t => {
  const ctx = mount([{ id: 'one', name: '图层', category: '道路', attached: true, visible: true }])
  t.after(ctx.close)
  const boxes = () => walk(ctx.root).filter(n => n.tag === 'input' && n.props.type === 'checkbox')
  assert.equal(boxes().length, 0)
  ctx.find('批量管理图层').props.onClick(); await tick()
  assert.equal(boxes().length, 2)
  boxes()[1].props.onChange({ target: { checked: true } }); await tick()
  ctx.find('完成批量管理').props.onClick(); await tick()
  assert.equal(boxes().length, 0)
  ctx.find('批量管理图层').props.onClick(); await tick()
  assert.ok(boxes().every(box => !box.props.checked))
})
