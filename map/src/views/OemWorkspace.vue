<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { ArrowLeft, ScanLine, Plus, Minus, Layers, RefreshCw, Trash2, FileImage, Map } from '@lucide/vue'
import { v4 as randomUUID } from 'uuid'
import { createMapController, type MapController } from '../map/mapController'
import { ApiError } from '../api/api'
import ConfirmDialog from '../components/common/ConfirmDialog.vue'
import ActionMenu from '../components/common/ActionMenu.vue'
import UiTooltip from '../components/common/UiTooltip.vue'
import OemPreparationProgress from '../oem/OemPreparationProgress.vue'
import OemImageRegistration from '../oem/OemImageRegistration.vue'
import OemOperations from '../oem/OemOperations.vue'
import { readMapView } from '../map/mapNavigation'
import type { GeometryDocument } from '../layers/types'
import BasemapSwitcher from '../components/map/BasemapSwitcher.vue'
import { capturePlan, captureAvailableTiles, type ImagerySource } from '../oem/imageryCapture'
import { oemRoute } from '../oem/oemState'
import * as api from '../oem/api'
import type { OemTask, OemBatch, OemGroup, OemComparison, DeletionPreview, OemOperation, TaskDeletionPreview } from '../oem/types'
import OemComparisonView from '../oem/OemComparison.vue'

const props = defineProps<{ active: boolean; backend: string }>()
const emit = defineEmits<{ published: []; viewTask: [id: string]; manageTask: [id: string] }>()
const route = ref(oemRoute(window.location.hash))
const tasks = ref<OemTask[]>([]), task = ref<OemTask | null>(null), batches = ref<OemBatch[]>([])
const batch = ref<OemBatch | null>(null), groups = ref<OemGroup[]>([]), comparison = ref<OemComparison | null>(null)
const taskName = ref(''), newName = ref(''), scope = ref('batch')
const inputMode = ref<'map' | 'upload'>('map'), imageFile = ref<File | null>(null)
const operations = ref<OemOperation[]>([]), operationsView = ref<InstanceType<typeof OemOperations>>()
const selectedTasks = ref(new Set<string>()), allTasksSelected = ref(false)
const pendingDeletion = ref<DeletionPreview | null>(null), pendingTasks = ref<TaskDeletionPreview | null>(null)
const deleteBusy = ref(false), deleteError = ref(''), publishDialog = ref(false)
let deletionKey = ''
const error = ref(''), notice = ref(''), busy = ref(false), preparing = ref(false), configured = ref(true)
const preparationProgress = ref<{ stage: string; done: number | null; total: number | null } | null>(null)
const pageNumber = ref(1), totalTasks = ref(0), drawing = ref(false)
const mapHost = ref<HTMLElement>(), controller = shallowRef<MapController>()
const plan = shallowRef<ReturnType<typeof capturePlan> | null>(null)
let captureSource: ImagerySource | undefined, inputAbort: AbortController | undefined, generation = 0
let captureKey = ''
let poll: ReturnType<typeof setInterval> | undefined, polling = false, mounted = false
const selectedGroup = computed(() => groups.value.find(item => item.task_id === route.value.taskId))
const batchPublished = computed(() => !!batch.value && !!selectedGroup.value?.batches.includes(batch.value.id))
const taskBusy = computed(() => operations.value.some(item => item.task_id === route.value.taskId && ['queued', 'running'].includes(item.status)))
const statistics = computed(() => scope.value === 'group' ? selectedGroup.value?.stats : batch.value?.stats)
const taskSelectionCount = computed(() => allTasksSelected.value ? totalTasks.value : selectedTasks.value.size)
const vectorAvailable = !!import.meta.env.VITE_TIANDITU_KEY
const stateNames = { positioning: '待定位', prepared: '待提交', queued: '排队中', running: '识别中', succeeded: '已完成', failed: '失败', cancelled: '已取消' }
const status = computed(() => batch.value ? stateNames[batch.value.status] : '')
const canAct = computed(() => props.backend === 'online' && !busy.value && !preparing.value && !taskBusy.value)
function navigate(path: string) { window.location.hash = path }
function taskPath(id: string, suffix = 'select') { return `/simulation/oem/${encodeURIComponent(id)}/${suffix}` }
function message(failure: unknown) { return failure instanceof Error ? failure.message : String(failure) }
async function perform(action: () => Promise<void>) {
  if (busy.value) return
  busy.value = true; error.value = ''
  try { await action() } catch (failure) { error.value = message(failure) } finally { busy.value = false }
}
async function loadTasks() {
  const result = await api.getOemTasks(pageNumber.value)
  tasks.value = result.items; totalTasks.value = result.total
  if (pageNumber.value > Math.max(1, Math.ceil(result.total / 20))) { pageNumber.value = Math.max(1, Math.ceil(result.total / 20)); await loadTasks() }
}
async function refreshGroups() { groups.value = await api.getOemGroups() }
async function loadComparison() {
  if (!batch.value) return
  const identity = batch.value.id, mode = scope.value
  if (batch.value.status === 'positioning') return
  const group = selectedGroup.value
  const value = mode === 'group' && group ? await api.getOemComparison({ group_id: group.id, version: group.version })
    : await api.getOemComparison({ batch_id: identity })
  if (batch.value?.id === identity && scope.value === mode) comparison.value = value
}
async function initializeMap() {
  await nextTick()
  if (!mapHost.value || route.value.page !== 'select') return
  if (!controller.value) {
    controller.value = createMapController(mapHost.value, () => {}, value => { notice.value = value }, undefined, undefined, { terrain: false })
    let camera
    try { camera = readMapView(window.localStorage)?.camera } catch { /* local storage can be disabled */ }
    controller.value.setCamera(camera ?? { longitude: 113.32, latitude: 23.12, height: 12000, heading: 0, pitch: -Math.PI/2, roll: 0, scene_mode: '3d' })
  }
  controller.value.setActive(props.active)
  controller.value.resume()
}
async function loadPage() {
  const current = ++generation
  inputAbort?.abort(); drawing.value = false; plan.value = null
  controller.value?.cancelAreaSelection()
  route.value = oemRoute(window.location.hash)
  if (route.value.page !== 'select' && controller.value) { controller.value.destroy(); controller.value = undefined }
  error.value = ''; notice.value = ''; comparison.value = null; scope.value = 'batch'
  controller.value?.setActive(props.active && route.value.page === 'select')
  if (!props.active || route.value.page === 'home') return
  try {
    const config = await api.getOemStatus()
    if (current !== generation) return
    configured.value = config.configured
    if (route.value.page === 'tasks') { await loadTasks(); return }
    const id = route.value.taskId!
    const [record, list, groupList] = await Promise.all([api.getOemTask(id), api.getOemBatches(id), api.getOemGroups()])
    if (current !== generation) return
    task.value = record; taskName.value = record.name; batches.value = list; groups.value = groupList
    batch.value = list.find(item => item.id === route.value.batchId) ?? null
    if (route.value.page === 'select') { if (inputMode.value === 'map') await initializeMap() }
    else if (batch.value) await loadComparison()
    else error.value = '批次不存在，请从任务列表重新打开'
  } catch (failure) { if (current === generation) error.value = message(failure) }
}
function addressChanged() { void loadPage() }
async function createTask() {
  await perform(async () => { const record = await api.createOemTask(newName.value.trim()); newName.value = ''; navigate(taskPath(record.id)) })
}
function startDrawing() {
  error.value = ''; notice.value = ''; plan.value = null
  const map = controller.value
  if (!map) return
  drawing.value = true
  map.beginAreaSelection('polygon', (geometry: GeometryDocument) => {
    drawing.value = false
    try {
      const mpp = map.getImageryMetersPerPixel()
      captureSource = map.getImagerySource()
      plan.value = capturePlan(captureSource, geometry, mpp)
      captureKey = randomUUID()
      if (plan.value.blocked) error.value = '单批超过 6400 万像素，请缩小选区，分批添加'
    } catch (failure) { error.value = message(failure) }
  }, () => { drawing.value = false })
}
async function prepare() {
  if (!plan.value || !captureSource || !task.value || preparing.value) return
  preparing.value = true; error.value = ''; notice.value = ''; inputAbort = new AbortController()
  preparationProgress.value = { stage: '准备影像', done: 0, total: plan.value.tiles.length }
  try {
    const id = task.value.id
    const { form } = await captureAvailableTiles(captureSource, plan.value, inputAbort.signal, (done, total, actual) => {
      plan.value = actual
      preparationProgress.value = { stage: '准备影像', done, total }
    })
    preparationProgress.value = { stage: '上传影像并裁剪', done: null, total: null }
    const record = await api.prepareOemBatch(id, form, inputAbort.signal, captureKey)
    navigate(taskPath(id, 'compare/' + record.id))
  } catch (failure) { if (!(failure instanceof Error && failure.name === 'AbortError')) error.value = message(failure) }
  finally { preparing.value = false; preparationProgress.value = null }
}
async function run(action: 'submit' | 'cancel' | 'retry') {
  await perform(async () => {
    batch.value = await api.actOemBatch(batch.value!.id, action)
    batches.value = await api.getOemBatches(task.value!.id)
    await loadComparison()
  })
}
let publishKey: string | null = null, publishSignature = ''
async function publish() {
  await perform(async () => {
    const body = { expected_version: selectedGroup.value?.version ?? 0 }
    const signature = JSON.stringify([batch.value!.id, body])
    if (signature !== publishSignature) { publishSignature = signature; publishKey = randomUUID() }
    await api.publishOemBatch(batch.value!.id, body, publishKey!)
    await refreshGroups()
    batch.value = await api.getOemBatch(batch.value!.id)
    task.value = await api.getOemTask(task.value!.id)
    publishDialog.value = false
    notice.value = `已发布到“仿真推演 → 遥感解译 → ${task.value.name}”，更新八类图层。`
    emit('published'); await loadComparison()
  })
}
async function renameTask() {
  await perform(async () => { task.value = await api.renameOemTask(task.value!.id, taskName.value); await refreshGroups(); emit('published') })
}
async function askDeleteBatch(item: OemBatch) {
  await perform(async () => { pendingDeletion.value = await api.getDeletionPreview('batches', item.id); deletionKey = randomUUID(); deleteError.value = '' })
}
async function askDeleteTasks(ids?: string[]) {
  await perform(async () => {
    pendingTasks.value = await api.previewOemTasks(ids ? { ids } : allTasksSelected.value ? { all: true } : { ids: [...selectedTasks.value] })
    deletionKey = randomUUID(); deleteError.value = ''
  })
}
async function confirmDeletion() {
  deleteBusy.value = true; deleteError.value = ''
  try {
    if (pendingTasks.value) await api.deleteOemTasks(pendingTasks.value, deletionKey)
    else if (pendingDeletion.value) await api.deleteOem(pendingDeletion.value, deletionKey)
    pendingTasks.value = null; pendingDeletion.value = null; selectedTasks.value = new Set(); allTasksSelected.value = false
    notice.value = '删除已进入处理队列，完成前保留原地图成果。'
    await operationsView.value?.refresh()
  } catch (cause) { deleteError.value = message(cause) }
  finally { deleteBusy.value = false }
}
function selectTask(id: string, value: boolean) {
  const next = new Set(selectedTasks.value); value ? next.add(id) : next.delete(id)
  selectedTasks.value = next; allTasksSelected.value = false
}
async function managementChanged(values: OemOperation[]) {
  operations.value = values; emit('published')
  if (!props.active) return
  if (route.value.page === 'tasks') { await loadTasks(); return }
  if (!task.value || !['select', 'compare'].includes(route.value.page)) return
  try {
    task.value = await api.getOemTask(task.value.id)
    batches.value = await api.getOemBatches(task.value.id); await refreshGroups()
    if (batch.value) {
      const current = batches.value.find(item => item.id === batch.value!.id)
      if (!current) { navigate(taskPath(task.value.id)); return }
      batch.value = current
      if (route.value.page === 'compare') await loadComparison()
    }
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 404) navigate('/simulation/oem')
    else error.value = message(cause)
  }
}
function chooseImage(event: Event) {
  imageFile.value = (event.target as HTMLInputElement).files?.[0] ?? null
  if (imageFile.value && imageFile.value.size > 1024 ** 3) { error.value = '单幅影像上传上限为 1 GiB'; imageFile.value = null }
}
async function uploadImage() {
  if (!imageFile.value || !task.value || preparing.value) return
  preparing.value = true; error.value = ''; inputAbort = new AbortController()
  notice.value = ''; preparationProgress.value = { stage: '上传影像并读取坐标', done: null, total: null }
  try {
    const value = await api.uploadOemImage(task.value.id, imageFile.value, inputAbort.signal, randomUUID())
    navigate(taskPath(task.value.id, 'compare/' + value.id))
  } catch (cause) { if (!(cause instanceof Error && cause.name === 'AbortError')) error.value = message(cause) }
  finally { preparing.value = false; preparationProgress.value = null }
}
async function imagePrepared(value: OemBatch) {
  await perform(async () => {
    batch.value = value; batches.value = await api.getOemBatches(value.task_id); await loadComparison(); emit('published')
  })
}
async function refresh() {
  if (polling || !props.active || preparing.value || busy.value) return
  const current = generation, currentBatch = batch.value
  polling = true
  try {
    if (route.value.page === 'tasks') await loadTasks()
    else if (task.value && route.value.taskId === task.value.id) {
      const list = await api.getOemBatches(task.value.id)
      if (current !== generation || batch.value !== currentBatch || busy.value || preparing.value || !props.active) return
      batches.value = list
      if (batch.value) {
        const previous = batch.value.result_asset_id
        const value = list.find(item => item.id === batch.value!.id)
        if (value) batch.value = value
        if (value?.result_asset_id && value.result_asset_id !== previous) await loadComparison()
      }
    }
  } catch (failure) { error.value = message(failure) } finally { polling = false }
}
watch(scope, () => { if (route.value.page === 'compare') void perform(loadComparison) })
watch(inputMode, async value => {
  controller.value?.cancelAreaSelection(); plan.value = null; drawing.value = false
  if (value === 'upload') { controller.value?.destroy(); controller.value = undefined }
  else if (route.value.page === 'select') await initializeMap()
})
watch(() => props.active, active => {
  controller.value?.setActive(active && route.value.page === 'select' && inputMode.value === 'map')
  if (active && mounted) void loadPage()
  else inputAbort?.abort()
})
onMounted(() => { mounted = true; window.addEventListener('hashchange', addressChanged); window.addEventListener('popstate', addressChanged); poll = setInterval(() => { void refresh() }, 2000); void loadPage() })
onBeforeUnmount(() => { mounted = false; generation++; inputAbort?.abort(); clearInterval(poll); controller.value?.destroy(); window.removeEventListener('hashchange', addressChanged); window.removeEventListener('popstate', addressChanged) })
</script>

<template>
  <section class="oem-workspace" :class="{ 'has-map': route.page === 'select' }">
    <header class="oem-heading">
      <button v-if="route.page !== 'home'" class="back" @click="navigate(route.page === 'tasks' ? '/simulation' : '/simulation/oem')"><ArrowLeft :size="16" />{{ route.page === 'tasks' ? '专题入口' : '任务列表' }}</button>
      <div><h1>{{ route.page === 'home' ? '仿真推演专题' : 'OEM 遥感解译' }}</h1><p>{{ route.page === 'home' ? '从地图选区到专题成果' : '卫星影像圈选 · 八类地表识别 · 分批补充成果' }}</p></div>
      <button v-if="task && (route.page === 'select' || route.page === 'compare')" @click="navigate(taskPath(task.id))"><Plus :size="16" />添加范围</button>
    </header>
    <p v-if="error" role="alert" class="oem-error">{{ error }}<button @click="error = ''">关闭</button></p>
    <p v-if="notice" role="status" class="oem-notice">{{ notice }}</p>
    <OemOperations ref="operationsView" :active="active" @changed="managementChanged" />
    <div v-if="route.page === 'home'" class="topic-grid">
      <button class="topic-card panel" @click="navigate('/simulation/oem')"><span class="topic-icon"><ScanLine :size="28" /></span><strong>OEM 遥感解译</strong><span>圈选卫星影像，识别八类地表。分批补充范围，保存为可查询的地图图层。</span><b>进入专题 →</b></button>
    </div>
    <section v-else-if="route.page === 'tasks'" class="tasks-content panel">
      <form class="create-task" @submit.prevent="createTask"><label for="new-oem-name">新建识别任务</label><input id="new-oem-name" v-model="newName" maxlength="120" required placeholder="输入任务名称，可使用任意名称" /><button class="primary-button" :disabled="!canAct || !newName.trim()"><Plus :size="16" />新建并选择范围</button></form>
      <div class="list-title"><h2>我的识别任务</h2><button :disabled="busy" @click="perform(loadTasks)"><RefreshCw :size="15" />刷新</button></div>
      <p v-if="!tasks.length" class="empty">还没有识别任务。新建任务后，在卫星地图上圈选范围。</p>
      <div v-if="tasks.length" class="task-selection"><button @click="allTasksSelected = false; selectedTasks = new Set(tasks.map(item => item.id))">选择本页</button><button v-if="totalTasks > tasks.length" @click="allTasksSelected = true; selectedTasks = new Set()">选择全部 {{ totalTasks }} 个任务</button><span v-if="taskSelectionCount">已选 {{ taskSelectionCount }} 个任务</span><button v-if="taskSelectionCount" class="danger-text" :disabled="!canAct" @click="askDeleteTasks()"><Trash2 :size="14" />删除所选任务</button><button v-if="taskSelectionCount" @click="selectedTasks = new Set(); allTasksSelected = false">取消选择</button></div>
      <article v-for="item in tasks" :key="item.id" class="task-row">
        <input type="checkbox" :checked="allTasksSelected || selectedTasks.has(item.id)" :aria-label="`选择任务${item.name}`" @change="selectTask(item.id, ($event.target as HTMLInputElement).checked)" />
        <button class="task-open" @click="navigate(taskPath(item.id))"><ScanLine :size="19" /><span><strong>{{ item.name }}</strong><small>{{ new Date(item.created_at).toLocaleString('zh-CN') }}</small></span><span>打开任务 →</span></button>
        <button class="danger-text" :aria-label="`删除任务${item.name}`" :disabled="!canAct" @click="askDeleteTasks([item.id])"><Trash2 :size="16" />删除</button>
      </article>
      <div v-if="totalTasks > 20" class="pager"><button :disabled="pageNumber === 1" @click="pageNumber--; perform(loadTasks)">上一页</button><span>{{ pageNumber }} / {{ Math.ceil(totalTasks / 20) }}</span><button :disabled="pageNumber * 20 >= totalTasks" @click="pageNumber++; perform(loadTasks)">下一页</button></div>
    </section>
    <div v-else class="oem-body">
      <aside class="oem-sidebar panel">
        <section class="oem-block"><div class="oem-block-heading"><h2>任务</h2><ActionMenu v-if="task" :label="`${task.name}任务更多操作`"><button class="danger" :disabled="!canAct" @click="askDeleteTasks([task.id])"><Trash2 :size="14" />删除任务及成果</button></ActionMenu></div><form @submit.prevent="renameTask"><label for="oem-task-name">任务名称</label><div class="field-row"><input id="oem-task-name" v-model="taskName" required maxlength="120" /><button :disabled="!canAct || taskName.trim() === task?.name">保存</button></div></form></section>
        <p v-if="taskBusy" class="service-hint">任务正在撤回或清理，完成后可继续操作。</p>
        <p v-if="!configured" class="service-hint">推理服务尚未配置，提交后将等待服务连接。</p>
        <template v-if="route.page === 'select'">
          <section class="oem-block">
          <div class="input-mode-tabs" role="tablist" aria-label="识别影像来源"><button role="tab" :aria-selected="inputMode === 'map'" :class="{ active: inputMode === 'map' }" @click="inputMode = 'map'"><Map :size="15" />地图圈选</button><button role="tab" :aria-selected="inputMode === 'upload'" :class="{ active: inputMode === 'upload' }" @click="inputMode = 'upload'"><FileImage :size="15" />上传影像</button></div>
          <div v-if="inputMode === 'upload'" class="upload-image-form"><h2>上传自有影像</h2><label for="oem-upload-image">JPG / PNG / RGB GeoTIFF<input id="oem-upload-image" type="file" accept=".jpg,.jpeg,.png,.tif,.tiff" :disabled="!canAct" @change="chooseImage" /></label><p class="hint">单文件最多 1 GiB、6400 万像素。GeoTIFF 可读取已有坐标；普通图片通过原图与地图配对选点定位。</p><button class="primary-button" :disabled="!canAct || !imageFile" @click="uploadImage"><FileImage :size="15" />上传并定位</button></div>
          <template v-else><h2>选择识别范围</h2><p class="hint">在卫星地图上逐点点击，至少选择三个点后完成闭合。</p>
          <div class="actions"><button class="primary-button" :disabled="!canAct || !controller" @click="startDrawing">{{ plan ? '重新绘制' : '绘制多边形' }}</button><button v-if="drawing" @click="controller?.finishAreaSelection()">完成选区</button><button v-if="drawing" @click="controller?.cancelAreaSelection()">取消</button></div>
          <p v-if="drawing" class="hint">单击添加顶点，双击结束，也可点击完成选区。</p>
          <div v-if="plan" class="capture-summary"><strong>{{ plan.width.toLocaleString() }} × {{ plan.height.toLocaleString() }} 像素</strong><span>{{ plan.source.provider }}</span><span>约 {{ plan.metersPerPixel.toFixed(2) }} 米／像素</span><p v-if="plan.warning" class="warning">范围较大，不推荐一次处理，建议分批添加。</p><button class="primary-button" :disabled="!canAct || plan.blocked" @click="prepare">裁剪并预览</button></div>
          </template>
          </section>
        </template>
        <template v-else-if="batch">
          <section class="oem-block"><div class="oem-block-heading"><h2>当前批次</h2><span class="state" :class="{ success: batch.status === 'succeeded' }">{{ status }}</span></div><p class="hint">{{ batch.stage }} · {{ batch.pixels.toLocaleString() }} 像素</p>
          <p v-if="batch.source?.provider" class="hint">影像来源：{{ batch.source.provider }}</p>
          <p v-if="batch.pixels > 16000000" class="warning">范围超过 1600 万像素，建议分批处理。</p>
          <progress v-if="batch.status === 'running'" :value="batch.progress" max="1" aria-label="识别进度" />
          <p v-if="batch.error" class="oem-error">{{ batch.error }}</p>
          <div class="actions"><button v-if="batch.status === 'prepared'" class="primary-button" :disabled="!canAct" @click="run('submit')">开始识别</button><button v-if="['queued', 'running'].includes(batch.status)" :disabled="!canAct" @click="run('cancel')">取消识别</button><button v-if="['failed', 'cancelled'].includes(batch.status)" :disabled="!canAct" @click="run('retry')">重新识别</button></div>
          <label for="oem-compare-scope">对比范围</label><select id="oem-compare-scope" v-model="scope"><option value="batch">当前批次</option><option value="group" :disabled="!selectedGroup?.layers.length">整个图层组</option></select>
          </section>
          <section class="oem-block oem-result-block"><div class="oem-block-heading"><h2>地图成果</h2><span v-if="batchPublished" class="state success">已发布 · 第 {{ selectedGroup?.version }} 版</span></div><div class="publish-path"><Layers :size="15" /><span>仿真推演 / 遥感解译<br /><strong>{{ task?.name }} · 八类图层</strong></span></div>
          <button v-if="!batchPublished" class="primary-button publish" :disabled="!canAct || batch.status !== 'succeeded'" @click="error = ''; publishDialog = true"><Layers :size="16" />发布到地图</button>
          <div v-if="selectedGroup?.layers.length" class="published-links"><button :class="batchPublished ? 'primary-button' : 'secondary-button'" @click="emit('viewTask', task!.id)">在地图查看</button><button class="secondary-button" @click="emit('manageTask', task!.id)">管理任务图层</button></div>
          <details class="result-downloads"><summary>下载成果</summary><div class="downloads"><a v-if="batch.status !== 'positioning'" :href="`/api/assets/${batch.input_asset_id}/download`" aria-label="下载原图 GeoTIFF">原图 GeoTIFF</a><span v-else class="download-disabled">原图 GeoTIFF</span><a v-if="batch.result_asset_id" :href="`/api/assets/${batch.result_asset_id}/download`" aria-label="下载分类 GeoTIFF">分类 GeoTIFF</a><span v-else class="download-disabled">分类 GeoTIFF</span><details v-if="selectedGroup?.layers.length" class="geojson-download"><summary>分类 GeoJSON</summary><div class="class-download-menu"><a v-for="layer in selectedGroup.layers" :key="layer.id" :href="`/api/assets/${layer.asset_id}/versions/${layer.asset_version}/geojson`" :aria-label="`下载${layer.name} GeoJSON`">{{ layer.name }}</a></div></details><span v-else class="download-disabled" title="发布到地图后生成分类 GeoJSON">分类 GeoJSON</span><a v-if="batch.original_asset_id" class="uploaded-original" :href="`/api/assets/${batch.original_asset_id}/download`">原始上传文件</a></div><p class="hint">分类 GeoJSON 在发布到地图后生成，包含任务当前已发布的合并成果。</p></details>
          <details v-if="statistics"><summary>{{ scope === 'group' ? '图层组' : '当前批次' }}面积与占比</summary><div v-for="item in statistics" :key="item.id" class="class-stat"><i :style="{ background: item.color }" /><span>{{ item.name }}<small>{{ ((item.area_m2 ?? 0) / 1e6).toFixed(4) }} km² · {{ ((item.ratio ?? 0) * 100).toFixed(1) }}%</small></span></div></details>
          </section>
        </template>
        <section class="oem-block"><div class="list-title"><h2>已添加范围</h2><span>{{ batches.length }} 批</span></div>
        <p v-if="!batches.length" class="hint">可以逐步添加范围，合并到同一个区域组。</p>
        <article v-for="(item, index) in batches" :key="item.id" class="batch-entry" :class="{ selected: item.id === batch?.id }"><button class="batch-row" @click="navigate(taskPath(item.task_id, 'compare/' + item.id))"><strong>范围 {{ batches.length-index }}</strong><span>{{ stateNames[item.status] }}</span><small>{{ new Date(item.created_at).toLocaleString('zh-CN') }}</small></button><ActionMenu class="batch-menu" :label="`范围${batches.length-index}更多操作`"><button class="danger" :aria-label="`删除范围${batches.length-index}`" :disabled="!canAct" @click="askDeleteBatch(item)"><Trash2 :size="15" />删除批次</button></ActionMenu></article>
        </section>
      </aside>
      <main class="oem-main panel">
        <OemPreparationProgress v-if="preparationProgress" :progress="preparationProgress" @cancel="inputAbort?.abort()" />
        <div v-if="route.page === 'select' && inputMode === 'map'" ref="mapHost" class="selection-map" aria-label="卫星影像圈选地图" />
        <div v-if="route.page === 'select' && inputMode === 'map' && controller" class="oem-zoom panel" role="toolbar" aria-label="圈选地图缩放" @pointerdown.stop @click.stop @dblclick.stop>
          <UiTooltip text="放大地图"><button class="icon-button" aria-label="放大地图" @click="controller.zoom(1)"><Plus :size="19" /></button></UiTooltip>
          <UiTooltip text="缩小地图"><button class="icon-button" aria-label="缩小地图" @click="controller.zoom(-1)"><Minus :size="19" /></button></UiTooltip>
        </div>
        <BasemapSwitcher v-if="route.page === 'select' && inputMode === 'map' && controller" :controller="controller" :vector-available="vectorAvailable" class="oem-basemap" />
        <div v-if="route.page === 'select' && inputMode === 'upload'" class="upload-image-empty"><FileImage :size="48" /><h2>使用自己的遥感影像</h2><p>上传 → 定位预览 → 开始识别 → 发布到任务地图图层</p><p>左侧选择 JPG、PNG 或 RGB GeoTIFF。</p></div>
        <OemImageRegistration v-if="route.page === 'compare' && batch?.status === 'positioning'" :key="batch.id" :batch="batch" :active="active" @prepared="imagePrepared" />
        <OemComparisonView v-else-if="route.page === 'compare'" :comparison="comparison" />
      </main>
    </div>
    <ConfirmDialog v-if="publishDialog && batch" title="发布识别成果到地图" confirm-label="确认发布" tone="primary" busy-label="正在发布…" :busy="busy" :error="error" @close="publishDialog = false; error = ''" @confirm="publish">
      <p><strong>所属任务：{{ task?.name }}</strong></p><p>本次发布当前批次。{{ selectedGroup?.layers.length ? '更新原有八类图层，不重复创建；重叠区域使用本批结果。' : '首次创建八类地图图层。' }}</p>
      <div class="publish-preview-path">仿真推演 → 遥感解译 → <strong>{{ task?.name }}</strong></div>
      <ul class="publish-class-list"><li v-for="item in (batch.classes ?? selectedGroup?.stats ?? [])" :key="item.id"><i :style="{ background: item.color }" />{{ item.name }}</li></ul><p>已有显隐、透明度和移除状态保留。</p>
    </ConfirmDialog>
    <ConfirmDialog v-if="pendingDeletion || pendingTasks" :title="pendingTasks ? '删除任务及成果？' : '删除识别批次？'" :confirm-label="pendingTasks ? '确认删除任务' : '确认删除批次'" :busy="deleteBusy" :error="deleteError" @close="pendingDeletion = null; pendingTasks = null" @confirm="confirmDeletion">
      <template v-if="pendingTasks"><p>将删除 {{ pendingTasks.task_count }} 个任务、{{ pendingTasks.batch_count }} 个批次及 {{ pendingTasks.layer_count }} 个活动图层。此操作不可恢复，请先下载需要保留的成果。</p>
        <div v-for="item in pendingTasks.tasks" :key="item.id" class="delete-preview"><strong>{{ item.name }}</strong><p>清理 {{ item.cleanup_assets.length }} 份无引用资产，保留 {{ item.retained_assets.length }} 份引用资产。</p><details v-if="item.cleanup_assets.length"><summary>查看将清理的资产</summary><p v-for="asset in item.cleanup_assets" :key="asset.id">{{ asset.name }}</p></details><details v-if="item.retained_assets.length"><summary>查看保留的资产</summary><p v-for="asset in item.retained_assets" :key="asset.id">{{ asset.name }} · {{ asset.references.length }} 处引用</p></details></div>
      </template>
      <template v-else-if="pendingDeletion"><p>将删除“{{ pendingDeletion.name }}”中的当前批次，请先下载需要保留的原图与结果。</p><p>{{ pendingDeletion.published ? '撤回本批贡献，并按剩余批次原发布顺序重建；被覆盖的旧结果会重新出现。准备完成前保留当前地图成果。' : '取消相关推理，清理无引用影像和结果。' }}</p><p>清理 {{ pendingDeletion.cleanup_assets.length }} 份无引用资产，保留 {{ pendingDeletion.retained_assets.length }} 份历史引用资产。</p></template>
    </ConfirmDialog>
  </section>
</template>

<style scoped src="../oem/oem.css"></style>
