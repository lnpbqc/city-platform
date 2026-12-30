<script setup lang="ts">
import { buildingTaskPath } from '../../router/workspaceRoute'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Box, ChevronDown, ChevronRight, FileImage, FileJson, Folder, FolderOpen, Layers, ScanLine, LoaderCircle, Pencil, Trash2, MapPin, Info } from '@lucide/vue'
import type { AssetRecord, LayerRecord, MapLayer } from '../../layers/types'
import { canRegisterAsset } from '../../catalog/assetReferences'
import { getTree, type TreeKind, type TreeNode } from '../../catalog/managementTree'
import ActionMenu from '../common/ActionMenu.vue'
import UiTooltip from '../common/UiTooltip.vue'

const props = defineProps<{
  kind: TreeKind; node: TreeNode; depth: number; query: Record<string, string>; epoch: number
  layers: MapLayer[]; counts: Record<string, number>; busy?: boolean; bulk?: boolean
  expansion: Record<string, boolean>
}>()
const emit = defineEmits<{
  select: [node: TreeNode, value: boolean]; nodes: [nodes: TreeNode[]]
  edit: [layer: LayerRecord]; join: [layer: MapLayer]; removeRecord: [layer: MapLayer]
  detail: [id: string]; register: [asset: AssetRecord]; deleteAsset: [asset: AssetRecord]
  expand: [id: string, value: boolean]
}>()
const expanded = computed(() => props.expansion[props.node.id] ?? (props.depth < 2 || !!props.query.task_id && props.node.scope.task_id === props.query.task_id))
const children = ref<TreeNode[]>([]), loading = ref(false), error = ref('')
const page = ref(0), total = ref(0)
let abort: AbortController | undefined
const selectedCount = computed(() => props.counts[props.node.id] ?? 0)
const layer = computed(() => props.layers.find(layer => layer.id === props.node.record_id))
const asset = computed(() => props.node.node_type === 'asset' ? props.node.record as AssetRecord : undefined)
const registeredLayer = computed(() => asset.value && props.layers.find(layer => layer.asset_id === asset.value!.id && !layer.group_id))
const icon = computed(() => props.node.node_type === 'folder'
  ? props.node.scope.topic && !props.node.scope.task_id ? ScanLine : expanded.value ? FolderOpen : Folder
  : asset.value ? asset.value.type === '3dtiles' ? Box : asset.value.type === 'raster' ? FileImage : FileJson : Layers)
const taskUrl = computed(() => {
  const id = props.node.scope.task_id
  if (!id || props.node.historical) return ''
  return props.node.scope.topic === 'buildings' ? buildingTaskPath(id) : `#/simulation/oem/${id}/select`
})
const meta = computed(() => {
  if (asset.value) return `${asset.value.type === 'raster' ? '影像 / 栅格' : asset.value.type} · ${asset.value.reference_count} 处引用${props.node.historical ? ' · 历史保留资产' : ''}`
  if (layer.value) return layer.value.attached ? layer.value.visible ? '已加入 · 显示' : '已加入 · 隐藏' : '未加入地图'
  return ''
})
async function load(more = false) {
  abort?.abort(); abort = new AbortController()
  const signal = abort.signal
  loading.value = true; error.value = ''
  try {
    const result = await getTree(props.kind, props.query, props.node.id, more ? page.value + 1 : 1, signal)
    if (signal.aborted) return
    children.value = more ? [...children.value, ...result.items] : result.items
    page.value = result.page; total.value = result.total
    emit('nodes', result.items)
  } catch (cause) { if (!signal.aborted) error.value = cause instanceof Error ? cause.message : '读取树节点失败' }
  finally { if (!signal.aborted) loading.value = false }
}
function toggle() { const next = !expanded.value; emit('expand', props.node.id, next); if (next && !children.value.length) void load() }
watch(() => [props.query, props.epoch], () => { children.value = []; if (expanded.value && props.node.node_type === 'folder') void load() }, { deep: true, immediate: true })
onBeforeUnmount(() => abort?.abort())
</script>

<template>
  <li class="tree-node" :class="{ selected: selectedCount > 0, topic: node.scope.topic && !node.scope.task_id, task: node.scope.task_id && !node.scope.role && !node.scope.id }" role="treeitem" :aria-expanded="node.node_type === 'folder' ? expanded : undefined" :aria-selected="selectedCount > 0">
    <div class="tree-row" :class="{ bulk }" :style="{ '--depth': depth }">
      <label v-if="bulk" class="tree-check"><input class="selection-checkbox" type="checkbox" :aria-label="`选择${node.name}`" :checked="selectedCount === node.count && node.count > 0" :indeterminate="selectedCount > 0 && selectedCount < node.count" :disabled="busy || node.count === 0" @change="emit('select', node, ($event.target as HTMLInputElement).checked)" /></label>
      <button v-if="node.node_type === 'folder'" class="node-label" :aria-label="`${expanded ? '收起' : '展开'}${node.name}`" @click="toggle">
        <ChevronDown v-if="expanded" :size="15" /><ChevronRight v-else :size="15" /><component :is="icon" :size="18" aria-hidden="true" />
        <strong>{{ node.name }}</strong><span class="count">{{ node.count }} {{ kind === 'assets' ? '份' : '层' }}</span>
      </button>
      <div v-else class="leaf-label"><component :is="icon" :size="18" aria-hidden="true" /><span><UiTooltip :text="node.name"><strong>{{ node.name }}</strong></UiTooltip><small>{{ meta }}</small></span></div>
      <div v-if="node.node_type === 'layer' && layer" class="node-actions">
        <button :disabled="busy" @click="emit('join', layer)"><MapPin :size="14" />{{ layer.attached ? '在地图查看' : '加入地图' }}</button>
        <a v-if="node.scope.topic === 'oem' && taskUrl" :href="taskUrl"><ScanLine :size="14" />管理任务</a>
        <ActionMenu v-else :label="`${node.name}更多操作`"><button :disabled="busy" @click="emit('edit', layer)"><Pencil :size="14" />调整分类 / 编辑</button><button class="danger" :disabled="busy" @click="emit('removeRecord', layer)"><Trash2 :size="14" />删除登记</button></ActionMenu>
      </div>
      <div v-else-if="asset" class="node-actions">
        <button @click="emit('detail', asset.id)"><Info :size="14" />详情</button>
        <ActionMenu :label="`${node.name}更多操作`"><button v-if="asset.origin !== 'simulation' && canRegisterAsset(asset)" :disabled="busy" @click="emit('register', asset)"><Layers :size="14" />登记为图层</button><button v-if="registeredLayer" :disabled="busy" @click="emit('edit', registeredLayer)"><Pencil :size="14" />调整分类</button><button class="danger" :disabled="busy || asset.protected" :title="asset.protected ? '内置资产文件受保护' : '删除资产受引用保护，不删除任务'" @click="emit('deleteAsset', asset)"><Trash2 :size="14" />删除资产</button></ActionMenu>
      </div>
      <a v-else-if="taskUrl && !node.scope.role && !node.scope.id" class="task-link" :href="taskUrl"><FolderOpen :size="14" />管理任务</a>
      <a v-else-if="node.scope.topic === 'buildings' && !node.scope.task_id" class="task-link" :href="buildingTaskPath()"><FolderOpen :size="14" />建筑任务列表</a>
    </div>
    <div v-if="error" role="alert" class="tree-error">{{ error }}<button @click="load()">重试</button></div>
    <ul v-if="node.node_type === 'folder' && expanded" role="group">
      <ManagementTreeNode v-for="child in children" :key="child.id" :node="child" :kind="kind" :depth="depth + 1" :query="query" :epoch="epoch" :layers="layers" :counts="counts" :busy="busy" :bulk="bulk" :expansion="expansion"
        @expand="(id, value) => emit('expand', id, value)"
        @select="(node, value) => emit('select', node, value)" @nodes="emit('nodes', $event)"
        @edit="emit('edit', $event)" @join="emit('join', $event)" @remove-record="emit('removeRecord', $event)"
        @detail="emit('detail', $event)" @register="emit('register', $event)" @delete-asset="emit('deleteAsset', $event)" />
      <li v-if="loading" class="tree-status" role="status"><LoaderCircle :size="15" class="spin" />读取中…</li>
      <li v-else-if="children.length < total" class="tree-status"><button @click="load(true)">继续加载（{{ children.length }} / {{ total }}）</button></li>
      <li v-else-if="!children.length" class="tree-status">此分组暂无匹配数据</li>
    </ul>
  </li>
</template>

<style scoped>
ul { list-style: none; margin: 0; padding: 0; }
.tree-node { border-bottom: 1px solid #e2e8f0; }
.tree-row { display: grid; grid-template-columns: 0 minmax(0, 1fr) auto; align-items: center; min-height: 52px; padding: 4px 14px; color: #1e293b; background: white; transition: background .12s; }
.tree-row.bulk { grid-template-columns: 32px minmax(0, 1fr) auto; }
.tree-check { grid-column: 1; display: grid; place-items: center; width: 32px; min-height: 40px; cursor: pointer; }
.node-label, .leaf-label { grid-column: 2; padding-left: calc(var(--depth) * 20px); }
.leaf-label { padding-left: calc(24px + var(--depth) * 20px); }
.node-label, .leaf-label { display: flex; align-items: center; text-align: left; gap: 8px; min-width: 0; flex: 1; }
.node-label { min-height: 36px; justify-content: flex-start; }
strong { font-size: 14px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.leaf-label > span { min-width: 0; display: grid; gap: 4px; }
small { font-size: 12px; color: #475569; }
.count { padding: 3px 7px; background: #e2e8f0; border-radius: 5px; color: #334155; font-size: 12px; white-space: nowrap; }
.tree-row:has(.node-label) { background: #eef1f6; min-height: 44px; }
.task > .tree-row { background: #f7f9fc; }
.tree-row:hover, .tree-row:focus-within { background: #edf3ff; }
.selected > .tree-row { background: #e1ebff; box-shadow: inset 3px 0 var(--blue); }
.node-actions, .task-link { grid-column: 3; justify-self: end; }
.node-actions { display: flex; align-items: center; gap: 8px; padding-left: 12px; }
.node-actions > *, .task-link { display: inline-flex; align-items: center; gap: 4px; font-size: 12px; min-height: 32px; color: #234ec5; }
.node-actions > .danger { color: #a52b2b; }
button:disabled { color: #64748b; opacity: 1; cursor: not-allowed; }
button:focus-visible, a:focus-visible, input:focus-visible { outline: 2px solid var(--blue); outline-offset: 2px; }
.tree-status, .tree-error { padding: 10px 28px; color: #475569; font-size: 12px; display: flex; gap: 8px; }
.tree-error { color: #a52b2b; }
@media (max-width: 760px) { .tree-row { padding-inline: 8px; } .node-label, .leaf-label { padding-left: calc(var(--depth) * 12px); } .node-actions { gap: 3px; padding-left: 5px; } }
</style>
