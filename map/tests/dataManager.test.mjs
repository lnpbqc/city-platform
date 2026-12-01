import { beforeEach, mock, test } from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { stripTypeScriptTypes } from 'node:module'
import { parse, compileScript, compileTemplate } from 'vue/compiler-sfc'
import { createRenderer, nextTick } from 'vue'

const asset = { id: 'asset-one', name: '点位资产', original_name: 'points.geojson', type: 'geojson', source_kind: 'upload',
  protected: false, entry_url: '/data-files/asset-one/data.geojson', status: 'active', error: '', byte_size: 20, file_count: 1,
  uploaded_at: null, discovered_at: '2026-10-25T00:00:00Z', current_version: '1.0.0', source: '', references: [], reference_count: 0 }
const overview = { asset_count: 61, object_count: 8, run_count: 3, total_byte_size: 100, assets_by_type: { geojson: 61 }, assets_added_last_7_days: 2 }
let calls, list, statistics, storageStatistics, registeredLayers
beforeEach(() => {
  registeredLayers = []
  calls = { pages: [], statistics: 0, storage: 0, detail: [], writes: 0 }
  list = async query => ({ items: [asset], total: 61, ...query })
  statistics = async () => overview
  storageStatistics = async () => ({ source_bytes: 100, render_bytes: 2048, database_bytes: 3072, temporary_bytes: 1024 })
  globalThis.Document = class {}
  globalThis.ShadowRoot = class {}
  globalThis.document = Object.assign(new Document(), { activeElement: null })
})
mock.module('../src/api/api.ts', { exports: {
  ApiError: class extends Error {},
  request: async path => {
    const url = new URL(path, 'http://test')
    if (url.pathname !== '/api/management/tree') throw new Error('Unexpected tree request: ' + url.pathname)
    const kind = url.searchParams.get('kind'), parent = url.searchParams.get('parent')
    const query = { ...Object.fromEntries(url.searchParams), page: Number(url.searchParams.get('page') || 1), page_size: 20 }
    if (!parent) return { items: [{ id: kind + '-root', name: kind === 'assets' ? '普通资产' : '普通图层', node_type: 'folder', count: kind === 'assets' ? 61 : registeredLayers.length, scope: { origin: 'ordinary' } }], total: 1, page: 1, page_size: 20 }
    if (kind === 'assets') {
      calls.pages.push(query)
      const result = await list(query)
      return { ...result, items: result.items.map(record => ({ id: record.id, name: record.name, node_type: 'asset', count: 1, scope: { origin: 'ordinary', id: record.id }, record_id: record.id, record })) }
    }
    return { items: registeredLayers.map(record => ({ id: record.id, name: record.name, node_type: 'layer', count: 1, scope: { origin: 'ordinary', id: record.id }, record_id: record.id, record })), total: registeredLayers.length, page: 1, page_size: 20 }
  },
  getScenes: async () => ({ items: [], total: 4 }),
  getAssetPage: query => { calls.pages.push({ ...query }); return list(query) },
  getStats: includeStorage => { calls.statistics++; if (includeStorage) calls.storage++; return statistics() },
  getStorageStats: () => { calls.storage++; return storageStatistics() },
  getAsset: async id => { calls.detail.push(id); return { ...asset, id, files: [] } },
  deleteAsset: async () => { calls.writes++ }, reconcileAssets: async () => { calls.writes++; return { discovered: 0 } },
} })

const treeModules = new Map()
async function compileTree(relative) {
  const file = new URL(relative, import.meta.url)
  if (treeModules.has(file.href)) return treeModules.get(file.href)
  const descriptor = parse(await readFile(file, 'utf8'), { filename: file.pathname }).descriptor
  const script = compileScript(descriptor, { id: relative })
  const template = compileTemplate({ source: descriptor.template.content, filename: file.pathname, id: relative, compilerOptions: { bindingMetadata: script.bindings } })
  assert.deepEqual(template.errors, [])
  let code = stripTypeScriptTypes(script.content, { mode: 'transform' }).replace('export default', 'const component =')
  code += '\n' + template.code.replace('export function render', 'function render') + '\ncomponent.render = render; export default component'
  code = stripTypeScriptTypes(code, { mode: 'transform' })
  const imports = [...code.matchAll(/import\s+([\s\S]*?)\s+from\s+(['"])([^'"]+)\2\s*;?/g)]
  for (const [statement, binding, , specifier] of imports) {
    let replacement
    if (specifier === 'vue') replacement = `import ${binding} from '${import.meta.resolve('vue')}';`
    else if (specifier === '@lucide/vue') replacement = `const ${binding.replace(/\bas\b/g, ':')} = new Proxy({}, { get: () => ({ render: () => null }) });`
    else if (specifier.endsWith('ManagementTreeNode.vue')) replacement = `import ${binding} from '${await compileTree('../src/components/data/ManagementTreeNode.vue')}';`
    else if (specifier.endsWith('.vue')) replacement = `const ${binding} = { inheritAttrs: false, setup: (_props, { slots }) => () => slots.default?.() };`
    else replacement = `import ${binding} from '${specifier.startsWith('.') ? new URL(specifier.endsWith('.ts') ? specifier : specifier + '.ts', file).href : import.meta.resolve(specifier)}';`
    code = code.replace(statement, replacement)
  }
  const result = 'data:text/javascript;base64,' + Buffer.from(code).toString('base64')
  treeModules.set(file.href, result)
  return result
}
const managementTreeModule = await compileTree('../src/components/data/ManagementTree.vue')

const filename = new URL('../src/views/DataManagerView.vue', import.meta.url)
const descriptor = parse(await readFile(filename, 'utf8')).descriptor
const script = compileScript(descriptor, { id: 'data-manager-test' })
const template = compileTemplate({ source: descriptor.template.content, filename: filename.pathname, id: 'data-manager-test', compilerOptions: { bindingMetadata: script.bindings } })
assert.deepEqual(template.errors, [])
let compiled = stripTypeScriptTypes(script.content, { mode: 'transform' }).replace('export default', 'const component =')
compiled += '\n' + template.code.replace('export function render', 'function render') + '\ncomponent.render = render; export default component'
compiled = compiled.replace(/import\s+([\s\S]*?)\s+from\s+(['"])([^'"]+)\2\s*;?/g, (_statement, binding, _quote, specifier) => {
  if (specifier === 'vue') return `import ${binding} from '${import.meta.resolve('vue')}';`
  if (specifier === '@lucide/vue') return `const ${binding.replace(/\bas\b/g, ':')} = new Proxy({}, { get: () => ({ render: () => null }) });`
  if (specifier.endsWith('ManagementTree.vue')) return `import ${binding} from '${managementTreeModule}';`
  if (specifier.endsWith('.vue')) return `const ${binding} = { render: () => null };`
  return `import ${binding} from '${new URL(specifier + '.ts', new URL('../src/views/DataManagerView.vue', import.meta.url)).href}';`
})
const component = (await import('data:text/javascript;base64,' + Buffer.from(compiled).toString('base64'))).default

function detach(node) { if (node.parent) { const index = node.parent.children.indexOf(node); if (index >= 0) node.parent.children.splice(index, 1) } }
const renderer = createRenderer({
  createElement: tag => ({ tagName: tag.toUpperCase(), text: '', children: [], style: {}, addEventListener() {}, removeEventListener() {}, getRootNode: () => document,
    get options() { return this.children.filter(node => node.tagName === 'OPTION') } }),
  createText: text => ({ text, children: [] }), createComment: () => ({ text: '', children: [] }),
  insert(node, parent, anchor) { detach(node); node.parent = parent; const index = anchor ? parent.children.indexOf(anchor) : -1; parent.children.splice(index < 0 ? parent.children.length : index, 0, node) },
  remove: detach, setText: (node, text) => { node.text = text },
  setElementText(node, text) { node.text = text; node.children = [] },
  patchProp: (node, key, _previous, value) => { node[key] = value },
  parentNode: node => node.parent ?? null, nextSibling: node => node.parent?.children[node.parent.children.indexOf(node) + 1] ?? null,
})
const flush = async () => { await new Promise(setImmediate); await nextTick() }
const text = node => (node.text ?? '') + (node.children ?? []).map(text).join('')
async function setup(t, props = {}) {
  registeredLayers = props.layers ?? []
  const root = { children: [] }
  const app = renderer.createApp(component, { active: true, recovery: 0, revision: 0, layers: [], backend: 'online', catalogError: '', deleting: '', ...props })
  app.mount(root); t.after(() => app.unmount()); await flush()
  return { root, state: app._instance.setupState, props: app._instance.props, text: () => text(root) }
}

test('scene references open the scene tab with the exact ID and show the scene count', async t => {
  const ctx = await setup(t)
  assert.match(ctx.text(), /场景\s*4/)
  await ctx.state.openDetail(asset.id)
  ctx.state.showScene('scene-from-asset')
  await flush()
  assert.equal(ctx.state.tab, 'scenes')
  assert.equal(ctx.state.sceneQuery, 'scene-from-asset')
  assert.equal(ctx.state.detailId, '')
  assert.equal(calls.writes, 0)
})

test('entering and recovery preserve each tree query and open detail without writes', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const ctx = await setup(t, { active: false })
  assert.equal(calls.pages.length, 0)
  ctx.props.active = true; await flush()
  ctx.state.changeTab('assets')
  ctx.state.query = '道路'; ctx.state.kind = 'geojson'; ctx.state.status = 'active'
  await flush(); t.mock.timers.tick(250); await flush()
  await ctx.state.openDetail(asset.id)
  const before = calls.pages.length
  ctx.props.active = false; await flush()
  ctx.props.recovery++; ctx.props.revision++; await flush()
  assert.equal(calls.pages.length, before)
  ctx.props.active = true; await flush()
  assert.equal(calls.pages.at(-1).q, '道路')
  assert.equal(ctx.state.query, '道路')
  assert.equal(ctx.state.kind, 'geojson')
  ctx.state.changeTab('records'); ctx.state.query = '图层搜索'; await flush(); t.mock.timers.tick(250); await flush()
  ctx.state.changeTab('assets'); await flush()
  assert.equal(ctx.state.query, '道路')
  assert.equal(ctx.state.recordTreeQuery.q, '图层搜索')
  assert.equal(ctx.state.assetTreeQuery.q, '道路')
  assert.ok(calls.detail.length >= 2)
  assert.equal(calls.writes, 0)
})

test('overview shows real object and run totals and failed statistics leave asset rows visible', async t => {
  const ctx = await setup(t)
  assert.match(ctx.text(), /对象数量\s*8\s*个/)
  assert.match(ctx.text(), /识别批次\s*3\s*批/)
  statistics = async () => { throw new Error('无权限：统计读取受限 · trace_id: stats') }
  ctx.state.changeTab('assets'); await flush()
  await ctx.state.refreshStats(); await flush()
  assert.match(ctx.text(), /无权限查看综合统计/)
  assert.match(ctx.text(), /点位资产/)
  assert.doesNotMatch(ctx.text(), /资产目录加载失败|还没有资产/)
  const pages = calls.pages.length
  statistics = async () => ({ ...overview, run_count: 9 })
  await ctx.state.refreshStats(); await flush()
  assert.equal(calls.pages.length, pages)
  assert.match(ctx.text(), /识别批次\s*9\s*批/)
})

test('tree errors and empty groups remain distinct from overview failures', async t => {
  const ctx = await setup(t)
  assert.equal(ctx.state.tab, 'records')
  assert.match(ctx.text(), /图层登记\s*0.*场景\s*4.*资产目录\s*61/)
  ctx.props.catalogError = '无权限：目录读取受限'; await flush()
  assert.match(ctx.text(), /无权限：目录读取受限/)
  ctx.props.catalogError = ''; await flush()
  assert.match(ctx.text(), /此分组暂无匹配数据/)
  list = async () => { throw new Error('无权限：资产读取受限') }
  ctx.state.changeTab('assets'); await flush()
  assert.match(ctx.text(), /无权限：资产读取受限/)
  list = async query => ({ ...query, items: [], total: 0 })
  await ctx.state.refreshData(); await flush()
  assert.match(ctx.text(), /此分组暂无匹配数据/)
  assert.doesNotMatch(ctx.text(), /无权限：资产读取受限/)
  assert.equal(calls.writes, 0)
})

const elements = (node, matches) => [node, ...(node.children ?? []).flatMap(child => elements(child, matches))].filter(matches)

test('scanning existing files refreshes the visible asset tree', async t => {
  const ctx = await setup(t)
  ctx.state.changeTab('assets'); await flush()
  assert.match(ctx.text(), /点位资产/)
  list = async query => ({ items: [{ ...asset, id: 'discovered', name: '扫描发现的资产' }], total: 1, ...query })
  const scan = elements(ctx.root, node => node.tagName === 'BUTTON' && text(node).trim() === '扫描已有文件')[0]
  await scan.onClick(); await flush()
  assert.equal(calls.writes, 1)
  assert.match(ctx.text(), /扫描发现的资产/)
  assert.doesNotMatch(ctx.text(), /点位资产/)
})

test('overview keeps four metrics with storage breakdown in collapsed details and labeled filters', async t => {
  const ctx = await setup(t)
  const cards = elements(ctx.root, node => node.class?.split(' ').includes('stat-card'))
  assert.equal(cards.length, 4)
  assert.match(text(cards[0]), /资产数量61份近 7 天新增 2 份/)
  assert.match(text(cards[3]), /源资产容量100B/)
  const details = elements(ctx.root, node => node.class === 'stats-details')[0]
  assert.equal(details.open, undefined)
  details.open = true
  details.onToggle({ currentTarget: details })
  await flush()
  const storage = elements(details, node => node.class === 'storage-card')[0]
  assert.match(text(storage), /源资产容量100 B/)
  assert.match(text(storage), /显示产物2.0 KB/)
  assert.match(text(storage), /数据库（含索引）3.0 KB/)
  assert.match(text(storage), /临时空间1.0 KB/)
  ctx.state.changeTab('assets'); await flush()
  const controls = elements(ctx.root, node => node.tagName === 'SELECT' || node.tagName === 'INPUT')
  for (const control of controls) {
    assert.ok(control['aria-label'] || control.parent.tagName === 'LABEL')
  }
  const tree = elements(ctx.root, node => node.role === 'tree' && node['aria-label'] === '资产目录')[0]
  assert.equal(tree['aria-multiselectable'], 'true')
  assert.equal(calls.writes, 0)
})

test('overview shows zero values, grouped large counts and missing storage without inventing totals', async t => {
  statistics = async () => ({ ...overview, asset_count: 0, object_count: 1234567, run_count: 0, total_byte_size: 1024 ** 4, assets_by_type: {}, assets_added_last_7_days: 0, storage: null })
  const ctx = await setup(t)
  const cards = elements(ctx.root, node => node.class?.split(' ').includes('stat-card'))
  assert.match(text(cards[0]), /资产数量0份近 7 天新增 0 份/)
  assert.match(text(cards[1]), /1,234,567/)
  assert.match(text(cards[2]), /识别批次0批/)
  assert.match(text(cards[3]), /源资产容量1.0TB/)
  assert.match(ctx.text(), /显示产物暂不可用/)
  assert.equal(ctx.state.bytes(1024 ** 3), '1.0 GB')
  assert.equal(ctx.state.bytes(1024), '1.0 KB')
  assert.equal(ctx.state.bytes(0), '0 B')
  assert.equal(calls.writes, 0)
})

test('tree pagination does not reload overview or disk statistics', async t => {
  const ctx = await setup(t)
  assert.equal(calls.pages.length, 0)
  assert.equal(calls.statistics, 1)
  assert.equal(calls.storage, 0)
  ctx.state.changeTab('assets'); await flush()
  const more = elements(ctx.root, node => node.tagName === 'BUTTON' && text(node).startsWith('继续加载'))[0]
  assert.ok(more)
  await more.onClick(); await flush()
  assert.equal(calls.pages.at(-1).page, 2)
  assert.equal(calls.statistics, 1)
  assert.equal(calls.storage, 0)
  await ctx.state.refreshData(); await flush()
  assert.equal(calls.statistics, 2)
  assert.equal(calls.storage, 0)
})

test('storage loads on expansion, deduplicates pending requests and reloads on reopening', async t => {
  let resolveStorage
  storageStatistics = () => new Promise(resolve => { resolveStorage = resolve })
  const ctx = await setup(t)
  const details = elements(ctx.root, node => node.tagName === 'DETAILS')[0]
  details.open = true
  details.onToggle({ currentTarget: details })
  await flush()
  assert.equal(calls.storage, 1)
  assert.match(ctx.text(), /正在读取空间统计/)
  assert.equal(ctx.state.stats.asset_count, 61)
  await ctx.state.refreshStorage()
  assert.equal(calls.storage, 1)
  details.open = false
  details.onToggle({ currentTarget: details })
  assert.equal(calls.storage, 1)
  resolveStorage({ render_bytes: 2048, database_bytes: 3072, temporary_bytes: 1024 })
  await flush()
  assert.match(ctx.text(), /显示产物2.0 KB/)
  storageStatistics = async () => ({ render_bytes: 4096, database_bytes: 3072, temporary_bytes: 1024 })
  details.open = true
  details.onToggle({ currentTarget: details })
  await flush()
  assert.equal(calls.storage, 2)
  assert.match(ctx.text(), /显示产物4.0 KB/)
  assert.equal(calls.statistics, 1)
})

test('failed storage reads keep overview and asset rows usable and can be retried in place', async t => {
  const ctx = await setup(t)
  ctx.state.changeTab('assets'); await flush()
  storageStatistics = async () => { throw new Error('磁盘统计暂时不可用') }
  const details = elements(ctx.root, node => node.tagName === 'DETAILS')[0]
  details.open = true
  details.onToggle({ currentTarget: details })
  await flush()
  assert.match(ctx.text(), /磁盘统计暂时不可用/)
  assert.match(ctx.text(), /点位资产/)
  assert.equal(ctx.state.stats.asset_count, 61)
  assert.equal(ctx.state.statsError, '')
  assert.equal(details.open, true)
  const retry = elements(details, node => node.tagName === 'BUTTON' && text(node) === '刷新空间统计')[0]
  storageStatistics = async () => ({ render_bytes: 10, database_bytes: 20, temporary_bytes: 30 })
  await retry.onClick(); await flush()
  assert.doesNotMatch(ctx.text(), /磁盘统计暂时不可用/)
  assert.match(ctx.text(), /显示产物10 B/)
  assert.equal(calls.storage, 2)
  assert.equal(details.open, true)
})

test('overview preserves metric placeholders while loading and offers retry after statistics fail', async t => {
  let resolveStats
  statistics = () => new Promise(resolve => { resolveStats = resolve })
  const ctx = await setup(t)
  assert.equal(elements(ctx.root, node => node.class?.split(' ').includes('stat-card')).length, 4)
  assert.match(ctx.text(), /正在读取综合统计/)
  resolveStats(overview); await flush()
  statistics = async () => { throw new Error('统计服务不可用') }
  await ctx.state.refreshStats(); await flush()
  assert.match(ctx.text(), /综合统计加载失败/)
  const retry = elements(ctx.root, node => node.tagName === 'BUTTON' && text(node) === '重试统计')[0]
  statistics = async () => overview
  await retry.onClick(); await flush()
  assert.equal(ctx.state.stats.asset_count, 61)
  assert.doesNotMatch(ctx.text(), /综合统计加载失败/)
})

test('visible upload edit and delete actions preserve their original events and records', async t => {
  const events = []
  const layer = { id: 'layer-one', name: '测试图层', category: 'POI', type: 'geojson', url: '/data/points.geojson', builtin: false }
  const ctx = await setup(t, { layers: [layer], onAdd: () => events.push(['add']), onEdit: value => events.push(['edit', value]), onDeleteRecord: value => events.push(['delete', value]) })
  const buttons = elements(ctx.root, node => node.tagName === 'BUTTON')
  for (const label of ['上传 / 登记数据', '调整分类 / 编辑', '删除登记']) {
    const button = buttons.find(node => text(node).trim() === label)
    assert.ok(button, label)
    button.onClick()
  }
  assert.deepEqual(events, [['add'], ['edit', layer], ['delete', layer]])
  assert.equal(calls.writes, 0)
})

test('data trees show checkboxes only after entering batch management', async t => {
  const ctx = await setup(t)
  const boxes = () => elements(ctx.root, node => node.tagName === 'INPUT' && node.type === 'checkbox')
  assert.equal(boxes().length, 0)
  const button = elements(ctx.root, node => node.tagName === 'BUTTON' && text(node).trim() === '批量管理')[0]
  assert.ok(button)
  await button.onClick(); await flush()
  assert.ok(boxes().length)
  const finish = elements(ctx.root, node => node.tagName === 'BUTTON' && text(node).trim() === '完成批量')[0]
  await finish.onClick(); await flush()
  assert.equal(boxes().length, 0)
})
