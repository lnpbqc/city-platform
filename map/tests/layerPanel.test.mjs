import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { compileScript, parse } from 'vue/compiler-sfc'
import ts from 'typescript'
import * as vue from 'vue'
import * as tree from '../src/layers/layerTree.ts'

const { descriptor } = parse(readFileSync(new URL('../src/components/layers/LayerPanel.vue', import.meta.url), 'utf8'))
const script = ts.transpileModule(compileScript(descriptor, { id: 'layer-panel-test', inlineTemplate: true }).content,
  { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText
const exports = {}
const tooltip = { inheritAttrs: false, setup: (_props, { slots }) => () => slots.default?.() }
const LayerItem = { props: ['layer'], setup: props => () => vue.h('article', { 'data-layer-id': props.layer.id }, props.layer.name) }
new Function('require', 'exports', script)(name => {
  if (name === 'vue') return { ...vue, Transition: tooltip, vModelText: {} }
  if (name.endsWith('UiTooltip.vue')) return tooltip
  if (name.endsWith('LayerItem.vue')) return LayerItem
  if (name.endsWith('layerTree')) return tree
  if (name === '@lucide/vue') return new Proxy({}, { get: () => () => null })
  throw Error(name)
}, exports)

const walk = n => [n, ...(n.children ?? []).flatMap(walk)]
const tick = async () => { await vue.nextTick(); await vue.nextTick() }
function mount(layers, filter = 'all') {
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
