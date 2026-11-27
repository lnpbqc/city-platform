<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { Eye, EyeOff, Layers, LoaderCircle, RefreshCw, Trash2, ScanLine, ListChecks } from '@lucide/vue'
import { v4 as randomUUID } from 'uuid'
import type { AssetRecord, LayerRecord, MapLayer } from '../../layers/types'
import { applyTreeSelection, getTree, previewTreeSelection, type SelectionPreview, type SelectionRule, type TreeKind, type TreeNode } from '../../catalog/managementTree'
import { deleteOemTasks, previewOemTasks } from '../../oem/api'
import type { TaskDeletionPreview } from '../../oem/types'
import ConfirmDialog from '../common/ConfirmDialog.vue'
import ManagementTreeNode from './ManagementTreeNode.vue'

const props = defineProps<{ kind: TreeKind; query: Record<string, string>; revision: number; layers: MapLayer[]; active: boolean }>()
const emit = defineEmits<{
  changed: []; edit: [layer: LayerRecord]; join: [layer: MapLayer]; removeRecord: [layer: MapLayer]
  detail: [id: string]; register: [asset: AssetRecord]; deleteAsset: [asset: AssetRecord]
}>()
const roots = ref<TreeNode[]>([]), rules = ref<SelectionRule[]>([]), summary = ref<SelectionPreview | null>(null)
const expansion = reactive<Record<string, boolean>>({}), nodes = new Map<string, TreeNode>()
const loading = ref(false), busy = ref(false), error = ref(''), message = ref(''), epoch = ref(0)
const pending = ref<'detach' | 'delete' | 'tasks' | null>(null), taskPreview = ref<TaskDeletionPreview | null>(null)
let abort: AbortController | undefined, summaryGeneration = 0, summaryTimer: ReturnType<typeof setTimeout> | undefined
let deleteKey = ''
const count = computed(() => summary.value?.count ?? 0)
const counts = computed(() => summary.value?.node_counts ?? {})
const blocked = computed(() => pending.value === 'delete' && !!summary.value?.blocked.length)
const bulk = ref(false)
function toggleBulk() { bulk.value = !bulk.value; clearSelection() }
function body() { return { kind: props.kind, rules: rules.value, query: props.query, nodes: [...nodes.keys()] } }
async function updateSummary() {
  const generation = ++summaryGeneration
  if (!rules.value.length) { summary.value = null; return }
  try {
    const result = await previewTreeSelection(body())
    if (generation === summaryGeneration) summary.value = result
  } catch (cause) { if (generation === summaryGeneration) error.value = cause instanceof Error ? cause.message : '读取选择范围失败' }
}
function registerNodes(values: TreeNode[]) {
  for (const node of values) nodes.set(node.id, node)
  if (rules.value.length) { clearTimeout(summaryTimer); summaryTimer = setTimeout(updateSummary, 50) }
}
function select(node: TreeNode, selected: boolean) {
  rules.value = [...rules.value.filter(rule => rule.node !== node.id), { node: node.id, selected }]
  void updateSummary()
}
function clearSelection() { ++summaryGeneration; rules.value = []; summary.value = null }
async function load() {
  if (!props.active) return
  abort?.abort(); abort = new AbortController(); const signal = abort.signal
  loading.value = true; error.value = ''
  try {
    const result = await getTree(props.kind, props.query, '', 1, signal)
    if (signal.aborted) return
    nodes.clear(); roots.value = result.items; registerNodes(result.items); epoch.value++
    if (rules.value.length) await updateSummary()
  } catch (cause) { if (!signal.aborted) error.value = cause instanceof Error ? cause.message : '读取管理树失败' }
  finally { if (!signal.aborted) loading.value = false }
}
async function confirm(action: 'detach' | 'delete' | 'tasks') {
  error.value = ''; message.value = ''
  try {
    await updateSummary()
    if (!summary.value?.count) return
    if (action === 'tasks') taskPreview.value = await previewOemTasks({ ids: summary.value.task_ids })
    deleteKey = randomUUID(); pending.value = action
  } catch (cause) { error.value = cause instanceof Error ? cause.message : '读取操作影响失败' }
}
async function apply(action: 'attach' | 'detach' | 'show' | 'hide' | 'delete' | 'tasks') {
  if (busy.value) return
  busy.value = true; error.value = ''; message.value = ''
  try {
    if (action === 'tasks' && taskPreview.value) {
      await deleteOemTasks(taskPreview.value, deleteKey)
      message.value = '删除任务已进入处理队列，可在遥感解译专题查看进度。'
    } else {
      const preview = await previewTreeSelection(body())
      if (pending.value && preview.preview_token !== summary.value?.preview_token) {
        summary.value = preview; throw new Error('数据或引用已变化，请核对更新后的范围并再次确认')
      }
      const result = await applyTreeSelection({ ...body(), action: action as 'attach', preview_token: preview.preview_token })
      message.value = result.failed?.length ? `已完成 ${result.count} 项，${result.failed.length} 项清理未完成，可在资产详情重试。` : `已完成 ${result.count} 项操作。`
    }
    pending.value = null; taskPreview.value = null; clearSelection(); emit('changed'); await load()
  } catch (cause) { error.value = cause instanceof Error ? cause.message : '操作失败' }
  finally { busy.value = false }
}
function excludeBlocked() {
  rules.value = [...rules.value, ...(summary.value?.blocked ?? []).map(item => ({ node: item.node, selected: false }))]
  pending.value = null; void updateSummary()
}
watch(() => props.query, () => { clearSelection(); void load() }, { deep: true })
watch(() => [props.active, props.revision], () => { if (props.active) void load() }, { immediate: true })
onBeforeUnmount(() => { abort?.abort(); clearTimeout(summaryTimer); ++summaryGeneration })
</script>

<template>
  <section class="management-tree" :aria-label="kind === 'layers' ? '图层登记管理树' : '资产目录管理树'">
    <div class="tree-description"><p>{{ kind === 'layers' ? '按来源与任务管理图层' : '按来源与用途管理资产' }}</p><div class="tree-controls"><button :disabled="busy || loading" @click="load"><RefreshCw :size="14" />刷新树</button><button class="batch-button" :aria-pressed="bulk" :disabled="busy" @click="toggleBulk"><ListChecks :size="15" />{{ bulk ? '完成批量' : '批量管理' }}</button></div></div>
    <div v-if="bulk" class="tree-toolbar"><strong>已选 {{ count }} {{ kind === 'assets' ? '份资产' : '个图层' }}</strong>
      <template v-if="kind === 'layers' && count">
        <button :disabled="busy" @click="apply('attach')"><Layers :size="14" />加入地图</button>
        <button :disabled="busy" @click="apply('show')"><Eye :size="14" />显示</button><button :disabled="busy" @click="apply('hide')"><EyeOff :size="14" />隐藏</button>
        <button :disabled="busy" @click="confirm('detach')"><Trash2 :size="14" />移除所选图层</button>
        <button v-if="summary?.task_ids.length && !summary.ordinary_count" class="danger" :disabled="busy" @click="confirm('tasks')"><ScanLine :size="14" />删除所选任务</button>
      </template>
      <button v-else-if="kind === 'assets' && count" class="danger" :disabled="busy" @click="confirm('delete')"><Trash2 :size="14" />删除所选资产</button>
      <button :disabled="busy" @click="clearSelection">取消选择</button>
    </div>
    <p v-if="error && !pending" class="tree-error" role="alert">{{ error }}</p><p v-if="message" class="tree-message" role="status">{{ message }}</p>
    <p v-if="loading && !roots.length" class="tree-loading" role="status"><LoaderCircle :size="16" class="spin" />正在读取管理树…</p>
    <ul role="tree" :aria-label="kind === 'layers' ? '图层登记' : '资产目录'" aria-multiselectable="true">
      <ManagementTreeNode v-for="node in roots" :key="node.id" :node="node" :kind="kind" :depth="0" :query="query" :epoch="epoch" :layers="layers" :counts="counts" :busy="busy" :bulk="bulk" :expansion="expansion"
        @select="select" @nodes="registerNodes" @expand="(id, value) => expansion[id] = value"
        @edit="emit('edit', $event)" @join="emit('join', $event)" @remove-record="emit('removeRecord', $event)"
        @detail="emit('detail', $event)" @register="emit('register', $event)" @delete-asset="emit('deleteAsset', $event)" />
    </ul>
    <ConfirmDialog v-if="pending" :title="pending === 'tasks' ? '删除所选任务及成果？' : pending === 'delete' ? '永久删除所选资产？' : '移除所选图层？'"
      :confirm-label="pending === 'tasks' ? '确认删除任务' : pending === 'delete' ? '确认永久删除' : '确认移除'" :tone="pending === 'detach' ? 'primary' : 'danger'"
      :busy="busy" :blocked="blocked" :error="error" @close="pending = null; error = ''" @confirm="pending && apply(pending)">
      <template v-if="pending === 'tasks' && taskPreview"><p>将删除 {{ taskPreview.task_count }} 个任务、{{ taskPreview.batch_count }} 个批次及 {{ taskPreview.layer_count }} 个活动图层。请先下载需要保留的成果。</p>
        <ul><li v-for="task in taskPreview.tasks" :key="task.id">{{ task.name }}：{{ task.batch_count }} 批，{{ task.layer_count }} 层；清理 {{ task.cleanup_assets.length }} 份无引用资产，保留 {{ task.retained_assets.length }} 份引用资产。
          <details v-if="task.cleanup_assets.length"><summary>将清理的资产</summary><p v-for="asset in task.cleanup_assets" :key="asset.id">{{ asset.name }}</p></details><details v-if="task.retained_assets.length"><summary>引用保留资产</summary><p v-for="asset in task.retained_assets" :key="asset.id">{{ asset.name }} · {{ asset.references.length }} 处引用</p></details>
        </li></ul>
      </template>
      <template v-else-if="pending === 'delete'"><p>将永久删除 {{ count }} 份资产文件及其版本，不删除所属任务。请确认已下载需要保留的内容。</p>
        <div v-if="summary?.blocked.length"><p>{{ summary.blocked.length }} 份资产仍有引用或受保护，暂不能删除。</p><ul><li v-for="item in summary.blocked.slice(0, 20)" :key="item.id">{{ item.name }} · {{ item.protected ? '受保护' : `${item.references.length} 处引用` }}</li></ul><button class="text-button" @click="excludeBlocked">从选择中排除这些资产</button></div>
      </template>
      <p v-else>将从地图移除 {{ count }} 个图层。登记、任务和文件保留，可重新加入。</p>
    </ConfirmDialog>
  </section>
</template>

<style scoped>
.management-tree { border-top: 1px solid #d8e1ec; }
ul { list-style: none; margin: 0; padding: 0; }
.tree-description { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 12px 16px; color: #475569; background: #f8fafc; font-size: 12px; }
.tree-description p { margin: 0; }
.tree-controls { display: flex; align-items: center; gap: 8px; }
.tree-controls .batch-button { border: 1px solid #c6d3e5; border-radius: 6px; padding: 5px 10px; background: white; }
.tree-controls button:hover { background: #e8efff; }
.tree-description button, .tree-toolbar button { display: inline-flex; align-items: center; gap: 5px; min-height: 34px; white-space: nowrap; color: #234ec5; }
.tree-toolbar { display: flex; align-items: center; flex-wrap: wrap; gap: 14px; padding: 12px 16px; background: #e8efff; font-size: 12px; color: #1e3a70; border-block: 1px solid #bdcfff; }
.tree-toolbar .danger { color: #a52b2b; }
.tree-error { margin: 12px 16px; color: #a52b2b; font-size: 13px; }
.tree-message { margin: 12px 16px; color: #17684b; font-size: 13px; }
.tree-loading { display: flex; gap: 7px; padding: 12px 16px; color: #475569; }
button:focus-visible { outline: 2px solid var(--blue); outline-offset: 2px; }
@media(max-width: 760px) { .tree-toolbar button { min-height: 44px; } }
</style>
