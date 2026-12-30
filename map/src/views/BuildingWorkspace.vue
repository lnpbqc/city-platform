<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { ArrowLeft, ArrowRight, Box, Check, Download, FileImage, FolderOpen, History, Layers, LocateFixed, Map, Minus, Navigation2, Pencil, Pentagon, Plus, RefreshCw, ScanLine, Trash2, Upload, X } from '@lucide/vue'
import { v4 as randomUUID } from 'uuid'
import type { FeatureCollection } from 'geojson'
import { request } from '../api/api'
import { BUILDING_LAYER_CATEGORY } from '../layers/layerTree'
import { buildingTaskId, buildingTaskPath } from '../router/workspaceRoute'
import { mapLayer, type LayerRecord, type MapLayer, type Selection } from '../layers/types'
import { createMapController, type MapController } from '../map/mapController'
import { readMapView } from '../map/mapNavigation'
import ConfirmDialog from '../components/common/ConfirmDialog.vue'
import OemImageRegistration from '../oem/OemImageRegistration.vue'
import OemPreparationProgress from '../oem/OemPreparationProgress.vue'
import { captureAvailableTiles, capturePlan, type ImagerySource } from '../oem/imageryCapture'
import type { ImagePlacement, OemBatch, PlacementPreview } from '../oem/types'
import type { HeightHeatmap } from '../map/heightHeatmap'
import MapLegend from '../components/map/MapLegend.vue'

const props = defineProps<{ layers: MapLayer[] }>()
const emit = defineEmits<{ published: []; taskRenamed: [id: string, name: string]; taskDeleted: [id: string]; manageTask: [id: string, name: string]; viewLayer: [id: string]; viewAsset: [id: string] }>()
type Status = 'prepared' | 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
interface BuildingTask { id: string; name: string; created_at: string }
interface Job {
  id: string
  task_id: string
  published: boolean
  mode: 'auto' | 'provided'
  status: Status
  error: string
  created_at: string
  bounds: [number, number, number, number]
  artifact_url: string | null
  progress?: { stage: 'outline' | 'height'; done: number; total: number } | null
}
const maxSelectionPixels = 4096
const base = '/api/buildings/jobs'
const taskBase = '/api/buildings/tasks'
const labels: Record<Status, string> = { prepared: '待提交', queued: '等待推理', running: '识别中', succeeded: '识别完成', failed: '失败', cancelled: '已取消' }
const host = ref<HTMLElement>()
const tasks = ref<BuildingTask[]>([])
const tasksLoading = ref(true)
const taskEditor = ref<HTMLDialogElement>()
const editingTask = ref<BuildingTask | null>(null)
const taskName = ref('')
const taskError = ref('')
const savingTask = ref(false)
const taskId = ref(buildingTaskId(window.location.hash))
const activeTask = computed(() => tasks.value.find(task => task.id === taskId.value))
const jobs = ref<Job[]>([]), current = ref<Job | null>(null)
const inferenceProgress = computed(() => current.value?.status === 'running' ? current.value.progress : null)
const jobStage = computed(() => {
  const progress = inferenceProgress.value
  if (!progress) return current.value ? labels[current.value.status] : ''
  return progress.stage === 'outline' ? '轮廓识别' : '建筑估高'
})
const imageSource = ref<'map' | 'upload' | 'existing'>('map')
const workMode = ref<'model' | 'heatmap'>('model')
const heatmapData = shallowRef<HeightHeatmap | null>(null)
const previewLayers = shallowRef<MapLayer[]>([])
const heatOpacity = ref(.6)
const completedJobs = computed(() => jobs.value.filter(job => job.status === 'succeeded'))
const draft = ref<Pick<OemBatch, 'id' | 'image_info' | 'image_url'> | null>(null)
const vertexCount = ref(0)
const plan = shallowRef<ReturnType<typeof capturePlan> | null>(null)
const captureProgress = ref<{ stage: string; done: number | null; total: number | null } | null>(null)
const captureLimit = computed(() => {
  const area = plan.value
  if (!area) return ''
  if (Math.max(...area.selectedPixels) > maxSelectionPixels) return '选区超过 4096 × 4096 像素'
  if (area.blocked) return '影像瓦片总量超过 6400 万像素'
  return ''
})
const selection = ref<Selection | null>(null)
const notice = ref(''), error = ref(''), busy = ref(false), drawing = ref(false)
const published = ref<LayerRecord | null>(null)
const publishedLayer = computed(() => current.value && (
  props.layers.find(item => item.task_id === taskId.value && (item.building_display ?? 'model') === workMode.value)
    ?? (published.value?.building_display === workMode.value ? published.value : null)
))
const taskTimeFormat = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
})
function formatTaskTime(value: string) {
  const date = new Date(/(?:Z|[+-]\d{2}:\d{2})$/i.test(value) ? value : value + 'Z')
  return Number.isNaN(date.getTime()) ? value : taskTimeFormat.format(date)
}
const whitePreview = ref(false)
const previewCount = ref<number | null>(null)
const deleteTarget = shallowRef<Job | null>(null)
const taskDeleteTarget = shallowRef<BuildingTask | null>(null)
const deleteError = ref('')
const deleteBusy = ref(false)
const canDelete = computed(() => current.value !== null && !['queued', 'running'].includes(current.value.status))
const mode = ref<'auto' | 'provided'>('auto')
const footprintSource = ref('')
const footprintFile = shallowRef<File>()
const footprintLayers = computed(() => props.layers.filter(item =>
  item.type === 'geojson' && item.static !== false && item.asset_id && item.asset_version && item.asset_source_kind !== 'external'))
const selectedLayer = computed(() => footprintLayers.value.find(item => item.id === footprintSource.value))
const ready = computed(() => workMode.value === 'heatmap' || mode.value === 'auto' || !!(footprintSource.value ? selectedLayer.value : footprintFile.value))
let controller: MapController | undefined
let source: ImagerySource | undefined, file: File | undefined, layer: MapLayer | undefined
let captureKey = '', uploadKey = '', revision = 0, alive = true
let previewUrl: string | undefined
let timer: ReturnType<typeof setTimeout> | undefined, captureAbort: AbortController | undefined

function message(failure: unknown) {
  return failure instanceof Error ? failure.message : '操作失败'
}

async function act(action: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try { await action() }
  catch (failure) { if (alive && !(failure instanceof Error && failure.name === 'AbortError')) error.value = message(failure) }
  finally { if (alive) busy.value = false }
}

function focus([west, south, east, north]: Job['bounds']) {
  const latitude = (north + south) / 2
  controller?.setCamera({ longitude: (west + east) / 2, latitude,
    height: Math.max(north - south, (east - west) * Math.cos(latitude * Math.PI / 180), .0008) * 200000,
    heading: 0, pitch: -Math.PI / 2, roll: 0, scene_mode: '3d' })
}

function remember(job: Job) {
  current.value = job
  jobs.value = [job, ...jobs.value.filter(other => other.id !== job.id)]
}

function schedule() {
  clearTimeout(timer)
  const job = current.value
  if (!alive || !job || !['queued', 'running'].includes(job.status)) return
  timer = setTimeout(async () => {
    const version = revision
    try {
      const next = await request<Job>(`${base}/${job.id}`)
      if (!alive || version !== revision) return
      remember(next)
      if (next.status === 'succeeded') await showResult(next, version)
    } catch (failure) { if (alive && version === revision) error.value = message(failure) }
    finally { if (version === revision) schedule() }
  }, 1500)
}

function clearResult() {
  heatmapData.value = null
  previewLayers.value = []
  if (layer) controller?.remove(layer)
  layer = undefined
  previewCount.value = null
  if (previewUrl) URL.revokeObjectURL(previewUrl)
  previewUrl = undefined
}

async function showResult(job: Job, version: number, white = false) {
  if (workMode.value === 'heatmap') {
    if (!job.artifact_url || !controller || version !== revision) return
    const grid = await request<HeightHeatmap>(`${base}/${job.id}/heatmap`)
    if (!alive || version !== revision) return
    clearResult()
    heatmapData.value = grid
    if (!grid.building_count || !grid.bounds) return
    const preview = mapLayer({ id: `${job.id}-heatmap-preview`, type: 'geojson', url: '',
      name: '高度热图', category: BUILDING_LAYER_CATEGORY, source: '模型估算', building_display: 'heatmap', map_opacity: heatOpacity.value })
    preview.heightHeatmap = grid
    layer = preview
    await controller.load(preview)
    if (!alive || version !== revision || layer !== preview) return
    if (preview.status === 'error') throw new Error(preview.error)
    previewLayers.value = [preview]
    previewCount.value = grid.building_count
    focus(grid.bounds)
    return
  }
  const id = white ? `${job.id}-height-preview` : job.id
  if (!job.artifact_url || !controller || layer?.id === id || version !== revision) return
  const result = await request<FeatureCollection>(job.artifact_url)
  if (!alive || version !== revision) return
  if (white) {
    for (const feature of result.features) {
      const height = feature.properties?.model_height_estimate_m
      if (typeof height === 'number' && Number.isFinite(height) && height > 0 && height <= 1000)
        feature.properties = { ...feature.properties, map_extrude_height_m: height }
    }
  }
  clearResult()
  previewUrl = URL.createObjectURL(new Blob([JSON.stringify(result)], { type: 'application/geo+json' }))
  const preview = mapLayer({ id, type: 'geojson', url: previewUrl, name: '建筑轮廓预览', category: BUILDING_LAYER_CATEGORY, source: '模型估算' })
  if (white) {
    preview.color = '#dce6f3'
    preview.opacity = 0.8
  }
  layer = preview
  await controller.load(preview)
  if (!alive || version !== revision || layer !== preview) return
  if (preview.status === 'error') {
    const failure = new Error(preview.error)
    clearResult()
    throw failure
  }
  previewCount.value = result.features.length
  whitePreview.value = white
  focus(job.bounds)
  if (white) controller.tilt()
}

async function selectJob(job: Job) {
  if (job.task_id !== taskId.value) return
  clearArea()
  const version = ++revision
  clearTimeout(timer)
  selection.value = null
  published.value = null
  whitePreview.value = false
  clearResult()
  remember(job)
  focus(job.bounds)
  await controller?.setImageOverlay(null)
  schedule()
  const overlay = await request<Pick<PlacementPreview, 'overlay_url' | 'overlay_bounds'>>(`${base}/${job.id}/overlay`)
  if (!alive || version !== revision) return
  await controller?.setImageOverlay(overlay.overlay_url, overlay.overlay_bounds, 1)
  await showResult(job, version)
}

function chooseFootprints(event: Event) {
  footprintFile.value = (event.target as HTMLInputElement).files?.[0]
}

function attachFootprints(form: FormData) {
  if (workMode.value === 'heatmap' || mode.value === 'auto') return
  const source = selectedLayer.value
  if (source?.asset_id && source.asset_version) {
    form.append('footprint_asset_id', source.asset_id)
    form.append('footprint_version', source.asset_version)
  } else if (!footprintSource.value && footprintFile.value) {
    form.append('footprints', footprintFile.value)
  } else throw new Error('请选择建筑轮廓图层或上传 GeoJSON')
}

watch([mode, footprintSource, footprintFile], () => {
  captureKey = randomUUID()
  if (!current.value) clearResult()
})

async function previewFootprints() {
  await act(async () => {
    if (!controller || !ready.value) return
    ++revision
    clearTimeout(timer)
    current.value = null
    selection.value = null
    clearArea()
    clearResult()
    await controller.setImageOverlay(null)
    if (!alive) return
    if (selectedLayer.value) {
      layer = { ...selectedLayer.value, attached: false, visible: true, opacity: 1 }
    } else {
      previewUrl = URL.createObjectURL(footprintFile.value!)
      layer = mapLayer({ id: 'footprint-input', name: '已有轮廓', type: 'geojson', url: previewUrl,
        category: BUILDING_LAYER_CATEGORY, source: '上传文件' })
    }
    layer.color = '#0d9488'
    await controller.load(layer)
    if (!alive || !layer) return
    if (layer.status === 'error') {
      const reason = layer.error
      clearResult()
      throw new Error(reason)
    }
    await controller.locate(layer)
  })
}

function switchImageSource(value: 'map' | 'upload' | 'existing') {
  if (imageSource.value === value) return
  clearArea()
  imageSource.value = value
}

function clearArea() {
  controller?.cancelAreaSelection()
  controller?.setAreaPreview(null)
  plan.value = null
  source = undefined
  vertexCount.value = 0
  notice.value = ''
  error.value = ''
}

async function selectArea() {
  const map = controller
  if (!activeTask.value || !map || !ready.value) return
  await act(async () => {
    clearArea()
    let imagery: ImagerySource
    try {
      imagery = map.getImagerySource()
    } catch {
      notice.value = '正在加载卫星影像…'
      if (!await map.setBasemap('imagery')) {
        const detail = notice.value
        throw new Error(detail && detail !== '正在加载卫星影像…' ? detail : '卫星影像加载失败，请重试')
      }
      if (!alive) return
      imagery = map.getImagerySource()
    } finally {
      notice.value = ''
    }
    if (current.value) {
      ++revision
      clearTimeout(timer)
      current.value = null
      selection.value = null
      clearResult()
      void map.setImageOverlay(null)
    }
    drawing.value = true
    map.beginAreaSelection('polygon', geometry => {
      drawing.value = false
      notice.value = ''
      map.setAreaPreview(geometry)
      vertexCount.value = (geometry.coordinates as number[][][])[0]!.length - 1
      try {
        source = imagery
        plan.value = capturePlan(imagery, geometry, map.getImageryMetersPerPixel())
        captureKey = randomUUID()
      } catch (failure) { error.value = message(failure) }
    }, () => { drawing.value = false })
  })
}

function lowerImageryLevel() {
  const area = plan.value
  if (!area || !source || area.level <= (source.provider.minimumLevel ?? 0)) return
  error.value = ''
  try {
    plan.value = capturePlan(source, area.geometry, area.metersPerPixel, area.level - 1)
    captureKey = randomUUID()
  } catch (failure) { error.value = message(failure) }
}

async function submitCapture() {
  await act(async () => {
    const task = activeTask.value
    if (!task || !plan.value || captureLimit.value || !source || !ready.value) return
    captureAbort = new AbortController()
    const signal = captureAbort.signal
    captureProgress.value = { stage: '获取卫星瓦片', done: 0, total: plan.value.tiles.length }
    let job: Job
    try {
      const { form } = await captureAvailableTiles(source, plan.value, signal, (done, total) => {
        captureProgress.value = { stage: '获取卫星瓦片', done, total }
      })
      signal.throwIfAborted()
      captureProgress.value = { stage: '上传影像并裁剪', done: null, total: null }
      form.append('task_id', task.id)
      attachFootprints(form)
      job = await request<Job>(`${base}/capture`, { method: 'POST', body: form, signal, headers: { 'Idempotency-Key': captureKey } })
      signal.throwIfAborted()
    } finally {
      captureProgress.value = null
      captureAbort = undefined
    }
    await selectJob(job)
  })
}

function imageForm(image: File, placement?: ImagePlacement) {
  const form = new FormData()
  form.append('image', image)
  if (placement) form.append('placement', JSON.stringify(placement))
  return form
}

async function chooseFile(event: Event) {
  const input = event.target as HTMLInputElement
  const selected = input.files?.[0]
  input.value = ''
  const task = activeTask.value
  if (!selected || !task) return
  await act(async () => {
    const info = await request<Pick<OemBatch, 'image_info' | 'image_url'>>(`${base}/inspect`, { method: 'POST', body: imageForm(selected) })
    if (!alive || taskId.value !== task.id) return
    file = selected
    uploadKey = randomUUID()
    draft.value = { ...info, id: uploadKey }
  })
}

function previewImage(value: ImagePlacement) {
  return request<PlacementPreview>(`${base}/placement-preview`, { method: 'POST', body: imageForm(file!, value) })
}

async function confirmImage(value: ImagePlacement) {
  const task = activeTask.value
  if (!task || !file) return
  const form = imageForm(file, value)
  form.append('task_id', task.id)
  attachFootprints(form)
  const job = await request<Job>(`${base}/upload`, { method: 'POST', body: form, headers: { 'Idempotency-Key': uploadKey } })
  if (!alive || taskId.value !== task.id) return
  draft.value = null
  file = undefined
  await selectJob(job)
}

async function changeJob(action: 'cancel' | 'retry') {
  await act(async () => {
    if (!current.value) return
    const url = `${base}/${current.value.id}`
    const job = await request<Job>(action === 'retry' ? url + '/retry' : url, { method: action === 'retry' ? 'POST' : 'DELETE' })
    await selectJob(job)
  })
}

function askDelete() {
  if (!canDelete.value) return
  deleteError.value = ''
  deleteTarget.value = current.value
}

async function deleteJob() {
  const target = deleteTarget.value
  if (!target || deleteBusy.value) return
  deleteBusy.value = true
  deleteError.value = ''
  try {
    const response = await request<unknown>(`${base}/${target.id}?purge=true`, { method: 'DELETE' })
    if (response !== undefined) throw new Error('当前后端尚未启用任务删除，请更新后重试')
    if (!alive) return
    jobs.value = jobs.value.filter(job => job.id !== target.id)
    if (current.value?.id === target.id) {
      ++revision
      clearTimeout(timer)
      current.value = null
      selection.value = null
      published.value = null
      whitePreview.value = false
      clearResult()
      await controller?.setImageOverlay(null)
    }
    deleteTarget.value = null
  } catch (failure) {
    if (alive) deleteError.value = message(failure)
  } finally {
    deleteBusy.value = false
  }
}

async function publish() {
  await act(async () => {
    const job = current.value
    if (!job) return
    const result = await request<LayerRecord>(`${base}/${job.id}/publish`, { method: 'POST' })
    if (!alive) return
    if (taskId.value === job.task_id && current.value?.id === job.id) {
      published.value = result
      remember({ ...job, published: true })
    }
    emit('published')
  })
}

async function toggleWhitePreview() {
  await act(async () => {
    if (current.value) await showResult(current.value, revision, !whitePreview.value)
  })
}

async function loadJobs() {
  const task = activeTask.value
  if (!task) return
  const list = await request<Job[]>(`${base}?task_id=${encodeURIComponent(task.id)}`)
  if (alive && taskId.value === task.id) jobs.value = list
}

function openTaskEditor(task: BuildingTask | null = null) {
  editingTask.value = task
  taskName.value = task?.name ?? ''
  taskError.value = ''
  taskEditor.value?.showModal()
}

async function saveTask() {
  const name = taskName.value.trim()
  if (!name || name === editingTask.value?.name || savingTask.value) return
  savingTask.value = true
  taskError.value = ''
  const target = editingTask.value
  try {
    const task = await request<BuildingTask>(target ? `${taskBase}/${target.id}` : taskBase, {
      method: target ? 'PATCH' : 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name }),
    })
    if (!alive) return
    taskEditor.value?.close()
    if (target) {
      tasks.value = tasks.value.map(item => item.id === task.id ? task : item)
      emit('taskRenamed', task.id, task.name)
    } else {
      tasks.value = [task, ...tasks.value]
      window.location.hash = buildingTaskPath(task.id)
    }
  } catch (failure) {
    if (alive) taskError.value = message(failure)
  } finally {
    savingTask.value = false
  }
}

function askDeleteTask(task: BuildingTask) {
  deleteError.value = ''
  taskDeleteTarget.value = task
}

async function deleteTask() {
  const task = taskDeleteTarget.value
  if (!task || deleteBusy.value) return
  deleteBusy.value = true
  deleteError.value = ''
  try {
    const response = await request<unknown>(`${taskBase}/${task.id}`, { method: 'DELETE' })
    if (response !== undefined) throw new Error('请更新后端后再删除建筑任务')
    if (!alive) return
    taskDeleteTarget.value = null
    if (taskId.value === task.id) window.location.hash = buildingTaskPath()
    tasks.value = tasks.value.filter(item => item.id !== task.id)
    emit('taskDeleted', task.id)
  } catch (failure) {
    if (alive) deleteError.value = message(failure)
  } finally {
    deleteBusy.value = false
  }
}

async function openTask() {
  if (!activeTask.value) {
    controller?.setActive(false)
    return
  }
  await nextTick()
  if (!alive || !activeTask.value) return
  initializeMap()
  controller?.setActive(true)
  controller?.resume()
  await loadJobs()
}

function syncTask() {
  const id = buildingTaskId(window.location.hash)
  if (id === taskId.value) return
  ++revision
  clearTimeout(timer)
  captureAbort?.abort()
  clearArea()
  clearResult()
  draft.value = null
  file = undefined
  selection.value = null
  current.value = null
  jobs.value = []
  published.value = null
  deleteTarget.value = null
  taskDeleteTarget.value = null
  whitePreview.value = false
  taskId.value = id
  void controller?.setImageOverlay(null)
  void openTask().catch(failure => {
    if (alive && taskId.value === id) error.value = message(failure)
  })
}

async function switchWorkMode(value: 'model' | 'heatmap') {
  if (value === workMode.value) return
  await act(async () => {
    workMode.value = value
    if (imageSource.value === 'existing') imageSource.value = 'map'
    captureKey = randomUUID()
    const version = ++revision
    clearTimeout(timer)
    clearResult()
    selection.value = null
    try { if (current.value) await showResult(current.value, version) }
    finally { schedule() }
  })
}

watch(heatOpacity, value => {
  if (layer?.building_display === 'heatmap') { layer.opacity = value; controller?.appearance(layer) }
})

watch(draft, async value => {
  controller?.setActive(!value && !!activeTask.value)
  if (!value && activeTask.value) { await nextTick(); controller?.resume() }
})

function initializeMap() {
  if (controller || !host.value) return
  controller = createMapController(host.value, picked => { selection.value = picked }, text => { notice.value = text }, undefined, undefined, {
    terrain: false,
    projectImageryUrl: import.meta.env.VITE_BUILDING_IMAGERY_URL,
  })
  let camera
  try { camera = readMapView(localStorage)?.camera } catch { /* storage may be disabled */ }
  controller.setCamera(camera ?? { longitude: 113.5709, latitude: 23.3103, height: 1800, heading: 0, pitch: -Math.PI / 2, roll: 0, scene_mode: '3d' })
}

onMounted(() => {
  window.addEventListener('hashchange', syncTask)
  void act(async () => {
    const list = await request<BuildingTask[]>(taskBase)
    if (!alive) return
    tasks.value = list
    await openTask()
  }).finally(() => { tasksLoading.value = false })
})
onBeforeUnmount(() => {
  window.removeEventListener('hashchange', syncTask)
  alive = false; revision++; clearTimeout(timer); captureAbort?.abort(); clearResult(); controller?.destroy()
})
</script>

<template>
  <section class="building-workspace" aria-label="建筑轮廓与高度估计专题">
    <header class="building-heading">
      <a v-if="!activeTask" class="topic-back" href="#/simulation"><ArrowLeft :size="16" />专题入口</a>
      <div class="heading-title">
        <p v-if="activeTask" class="field-hint">{{ BUILDING_LAYER_CATEGORY }}</p>
        <h1 :title="activeTask?.name">{{ activeTask?.name ?? BUILDING_LAYER_CATEGORY }}</h1>
      </div>
      <div v-if="activeTask" class="task-actions">
        <a class="soft-button" :href="buildingTaskPath()"><FolderOpen :size="16" />切换任务</a>
        <button class="soft-button" type="button" :disabled="!!draft" @click="openTaskEditor(activeTask)"><Pencil :size="15" />编辑名称</button>
        <button class="soft-button" type="button" :disabled="busy || drawing || !!draft" @click="emit('manageTask', activeTask.id, activeTask.name)"><Layers :size="16" />管理成果</button>
        <button class="soft-button remove-task" type="button" :disabled="busy || drawing || !!draft" @click="askDeleteTask(activeTask)"><Trash2 :size="15" />删除任务</button>
      </div>
      <div v-if="activeTask" class="mode-switch work-mode" role="group" aria-label="工作模式">
        <button :aria-pressed="workMode === 'model'" :disabled="busy || drawing || !!draft" @click="switchWorkMode('model')">建筑建模</button>
        <button :aria-pressed="workMode === 'heatmap'" :disabled="busy || drawing || !!draft" @click="switchWorkMode('heatmap')">高度热图</button>
      </div>
    </header>

    <p v-if="error" role="alert" class="building-error">{{ error }}</p>
    <section v-if="!activeTask" class="task-list" aria-labelledby="building-task-list-title">
      <header class="task-list-heading">
        <div>
          <h2 id="building-task-list-title">建筑任务</h2>
          <p>新建或选择任务后，可圈选地图范围或上传影像进行识别。</p>
        </div>
        <button class="primary-button" type="button" :disabled="tasksLoading || !!error" @click="openTaskEditor()"><Plus :size="16" />新建任务</button>
      </header>
      <p v-if="tasksLoading" class="task-empty" role="status">正在读取任务…</p>
      <p v-else-if="!tasks.length && !error" class="task-empty"><FolderOpen :size="26" />暂无建筑任务</p>
      <ul v-else class="task-links">
        <li v-for="task in tasks" :key="task.id">
          <span class="task-icon"><FolderOpen :size="20" /></span>
          <div class="task-detail">
            <strong :title="task.name">{{ task.name }}</strong>
            <small>创建于 {{ formatTaskTime(task.created_at) }}</small>
          </div>
          <div class="task-actions">
            <button class="soft-button" type="button" :aria-label="`编辑名称：${task.name}`" @click="openTaskEditor(task)"><Pencil :size="15" />编辑名称</button>
            <button class="soft-button remove-task" type="button" :aria-label="`删除任务：${task.name}`" @click="askDeleteTask(task)"><Trash2 :size="15" />删除任务</button>
            <a class="soft-button enter-task" :href="buildingTaskPath(task.id)" :aria-label="`进入任务：${task.name}`">进入任务<ArrowRight :size="15" /></a>
          </div>
        </li>
      </ul>
    </section>
    <dialog ref="taskEditor" class="task-editor" aria-labelledby="building-task-editor-title" @cancel="savingTask && $event.preventDefault()">
      <form @submit.prevent="saveTask">
        <h2 id="building-task-editor-title">{{ editingTask ? '编辑任务名称' : '新建建筑任务' }}</h2>
        <label for="building-task-name">任务名称</label>
        <input id="building-task-name" v-model="taskName" required maxlength="120" autofocus :disabled="savingTask" />
        <p v-if="taskError" role="alert" class="building-error">{{ taskError }}</p>
        <footer>
          <button type="button" class="soft-button" :disabled="savingTask" @click="taskEditor?.close()">取消</button>
          <button type="submit" class="primary-button" :disabled="savingTask || !taskName.trim() || taskName.trim() === editingTask?.name">
            {{ savingTask ? '保存中…' : editingTask ? '保存名称' : '创建并进入' }}
          </button>
        </footer>
      </form>
    </dialog>
    <section v-if="draft && activeTask" class="panel registration">
      <button type="button" @click="draft = null; file = undefined"><ArrowLeft :size="16" />{{ workMode === 'heatmap' ? '返回高度热图' : '返回建模' }}</button>
      <OemImageRegistration :key="draft.id" :batch="draft" :active="true" :preview-image="previewImage" :confirm-image="confirmImage" />
    </section>

    <div v-if="activeTask || controller" v-show="activeTask && !draft" class="building-content">
      <aside class="building-sidebar" aria-label="建模设置与结果">
        <section v-if="workMode === 'model'" class="building-card setup-card">
          <h2>建模方式</h2>
          <div class="mode-switch" role="group" aria-label="建模方式">
            <button :aria-pressed="mode === 'auto'" :disabled="busy || drawing" @click="mode = 'auto'">
              <ScanLine :size="16" />全自动建模
            </button>
            <button :aria-pressed="mode === 'provided'" :disabled="busy || drawing" @click="mode = 'provided'">
              <Layers :size="16" />已有轮廓
            </button>
          </div>
          <div v-show="mode === 'provided'" class="footprint-input">
            <label for="building-footprints">建筑轮廓</label>
            <select id="building-footprints" v-model="footprintSource" :disabled="busy || drawing">
              <option value="">上传 GeoJSON 文件</option>
              <option v-for="item in footprintLayers" :key="item.id" :value="item.id">{{ item.name }}</option>
            </select>
            <label v-show="!footprintSource" class="file-control" :class="{ disabled: busy || drawing }">
              <Upload :size="16" /><span>{{ footprintFile?.name || '选择轮廓文件' }}</span>
              <input type="file" aria-label="选择轮廓文件" accept=".geojson,.json" :disabled="busy || drawing" @change="chooseFootprints" />
            </label>
            <button v-if="ready" class="soft-button" :disabled="busy || drawing" @click="previewFootprints">
              <LocateFixed :size="16" />定位轮廓
            </button>
          </div>
        </section>

        <section class="building-card imagery-card">
          <h2>{{ workMode === 'heatmap' ? '热图来源' : '影像来源' }}</h2>
          <div class="mode-switch" role="group" aria-label="影像来源">
            <button :aria-pressed="imageSource === 'map'" :disabled="busy || drawing" @click="switchImageSource('map')">
              <Map :size="16" />地图圈选
            </button>
            <button :aria-pressed="imageSource === 'upload'" :disabled="busy || drawing" @click="switchImageSource('upload')">
              <FileImage :size="16" />上传影像
            </button>
            <button v-if="workMode === 'heatmap'" :aria-pressed="imageSource === 'existing'" :disabled="busy || drawing" @click="switchImageSource('existing')">已有估高结果</button>
          </div>

          <p v-if="!ready" class="next-step">先选择建筑轮廓</p>
          <template v-else-if="imageSource === 'map'">
            <div v-if="drawing" class="action-row">
              <button class="primary-button" @click="controller?.finishAreaSelection()"><Check :size="16" />完成选区</button>
              <button class="soft-button" @click="clearArea">取消</button>
            </div>
            <template v-else-if="vertexCount">
              <div class="area-summary" role="status">
                <Pentagon :size="16" />
                <span>{{ vertexCount }} 个顶点<span v-if="plan"> · 约 {{ plan.selectedPixels[0] }} × {{ plan.selectedPixels[1] }} 像素</span>
                  <small v-if="plan">{{ plan.source.provider }} · {{ plan.metersPerPixel.toFixed(2) }} 米／像素</small>
                </span>
              </div>
              <p v-if="captureLimit" class="area-warning" role="alert">{{ captureLimit }}</p>
              <button v-if="plan" class="primary-button full" :disabled="busy || !!captureLimit" @click="submitCapture">
                <ScanLine :size="16" />{{ workMode === 'heatmap' ? '生成高度热图' : mode === 'provided' ? '按轮廓估高' : '识别选区' }}
              </button>
              <button v-if="captureLimit && plan && source && plan.level > (source.provider.minimumLevel ?? 0)"
                class="soft-button" :disabled="busy" @click="lowerImageryLevel">降低一级影像分辨率</button>
              <div class="action-row">
                <button class="soft-button" :disabled="busy" @click="selectArea"><Pentagon :size="15" />重画</button>
                <button class="soft-button" :disabled="busy" @click="clearArea"><X :size="15" />清除</button>
              </div>
            </template>
            <button v-else class="primary-button full" :disabled="busy" @click="selectArea">
              <Pentagon :size="16" />绘制多边形
            </button>
          </template>
          <template v-else-if="imageSource === 'upload'">
            <label class="file-control" :class="{ disabled: busy }">
              <Upload :size="16" /><span>选择影像并定位</span>
              <input type="file" aria-label="选择影像并定位" accept=".tif,.tiff,.jpg,.jpeg,.png" :disabled="busy" @change="chooseFile" />
            </label>
            <small class="field-hint">GeoTIFF、JPG 或 PNG</small>
          </template>
          <template v-else-if="imageSource === 'existing'">
            <p v-if="!completedJobs.length" class="field-hint">本任务暂无成功的估高记录，可圈选地图或上传影像生成。</p>
            <select v-else aria-label="选择已有估高结果" :value="current?.status === 'succeeded' ? current.id : ''" :disabled="busy" @change="event => act(async () => {
              const job = completedJobs.find(item => item.id === (event.target as HTMLSelectElement).value)
              if (job) await selectJob(job)
            })">
              <option value="" disabled>选择已有估高结果</option>
              <option v-for="job in completedJobs" :key="job.id" :value="job.id">{{ formatTaskTime(job.created_at) }}</option>
            </select>
          </template>
        </section>

        <section v-if="workMode === 'heatmap'" class="building-card">
          <h2>热图显示</h2>
          <p class="field-hint">颜色表示邻域平均建筑离地高度，缺少有效估高的区域透明。</p>
          <label class="heat-opacity">不透明度 <input v-model.number="heatOpacity" type="range" min="0" max="1" step="0.05" aria-label="热图不透明度" /><output>{{ Math.round(heatOpacity * 100) }}%</output></label>
          <p v-if="heatmapData && !heatmapData.building_count" role="status" class="field-hint">没有有效估高，无法生成高度热图。</p>
          <small v-if="heatmapData?.building_count" class="field-hint">{{ heatmapData.building_count }} 栋有效建筑 · 网格约 {{ Math.round(heatmapData.cell_size_m) }} 米</small>
          <small v-if="heatmapData?.height_stats" class="field-hint">
            估高最小 {{ heatmapData.height_stats.min_m.toFixed(1) }} 米 · 中位数 {{ heatmapData.height_stats.median_m.toFixed(1) }} 米 · 最大 {{ heatmapData.height_stats.max_m.toFixed(1) }} 米<br />
            超过 200 米：{{ heatmapData.height_stats.above_200_count }} 栋
          </small>
        </section>

        <section class="building-card history-card">
          <div class="card-heading">
            <h2><History :size="16" />识别记录</h2>
            <button class="icon-button" type="button" aria-label="刷新识别记录" title="刷新识别记录" :disabled="busy || drawing" @click="act(loadJobs)">
              <RefreshCw :size="16" />
            </button>
          </div>
          <p v-if="!jobs.length" class="field-hint">暂无识别记录</p>
          <select v-else aria-label="选择识别记录" :value="current?.id || ''" :disabled="busy || drawing" @change="event => act(async () => {
            const job = jobs.find(item => item.id === (event.target as HTMLSelectElement).value)
            if (job) await selectJob(job)
          })">
            <option value="" disabled>选择识别记录</option>
            <option v-for="job in jobs" :key="job.id" :value="job.id">{{ formatTaskTime(job.created_at) }} · {{ job.mode === 'provided' ? '已有轮廓' : '全自动' }} · {{ labels[job.status] }}</option>
          </select>
          <template v-if="current">
            <div class="job-summary">
              <p class="job-status" role="status" :data-status="current.status">{{ jobStage }}</p>
              <span v-if="previewCount !== null" class="field-hint">{{ previewCount }} 个轮廓</span>
              <button v-if="canDelete" class="task-delete" type="button" :disabled="busy || drawing" @click="askDelete">
                <Trash2 :size="15" />删除记录
              </button>
            </div>
            <div v-if="current.status === 'queued' || current.status === 'running'" class="job-progress">
              <progress :value="inferenceProgress?.done" :max="inferenceProgress?.total ?? 1" :aria-label="jobStage" />
              <span v-if="inferenceProgress" class="field-hint">
                {{ Math.round(inferenceProgress.done / inferenceProgress.total * 1000) / 10 }}% · {{ inferenceProgress.done }}/{{ inferenceProgress.total }} 个分片
              </span>
            </div>
            <p v-if="current.error" class="field-hint">{{ current.error }}</p>
            <button v-if="['queued', 'running'].includes(current.status)" class="soft-button" :disabled="busy" @click="changeJob('cancel')">取消识别</button>
            <button v-if="['prepared', 'failed', 'cancelled'].includes(current.status)" class="soft-button" :disabled="busy" @click="changeJob('retry')">重试识别</button>
            <template v-if="current.artifact_url">
              <div class="result-actions">
                <button v-if="workMode === 'model'" class="soft-button" :disabled="busy" :aria-pressed="whitePreview" @click="toggleWhitePreview">
                  <Box :size="15" />{{ whitePreview ? '平面轮廓' : '白模预览' }}
                </button>
                <a class="soft-button" :href="current.artifact_url" download><Download :size="15" />GeoJSON</a>
              </div>
              <template v-if="publishedLayer">
                <div class="published-layer" role="status" :title="publishedLayer.name">
                  <Check :size="15" /><span>已发布 · {{ publishedLayer.name }}</span>
                </div>
                <div class="result-actions">
                  <button class="soft-button" :disabled="busy || drawing" @click="emit('viewLayer', publishedLayer.id)">
                    <LocateFixed :size="16" />在地图查看
                  </button>
                  <button v-if="publishedLayer.asset_id" class="soft-button" :disabled="busy || drawing"
                    @click="emit('viewAsset', publishedLayer.asset_id)">
                    <FolderOpen :size="16" />查看资产
                  </button>
                </div>
              </template>
              <button v-if="!current.published || !publishedLayer" class="primary-button full" :disabled="busy || drawing" @click="publish">
                <Layers :size="16" />发布到任务成果
              </button>
            </template>
          </template>
        </section>
      </aside>

      <section class="building-map panel" aria-label="建筑影像与轮廓预览">
        <div ref="host" class="building-canvas" aria-label="卫星影像圈选地图" />
        <OemPreparationProgress v-if="captureProgress" class="capture-progress" :progress="captureProgress" @cancel="captureAbort?.abort()" />
        <MapLegend v-if="workMode === 'heatmap'" :layers="previewLayers" />
        <div v-if="drawing || notice" class="map-note" role="status">
          <Pentagon v-if="drawing" :size="16" />
          {{ notice || '单击加点 · 至少 3 点 · 双击闭合' }}
        </div>
        <div class="map-tools panel" role="toolbar" aria-label="地图工具">
          <button class="icon-button" aria-label="放大地图" title="放大地图" @click="controller?.zoom(1)"><Plus :size="18" /></button>
          <button class="icon-button" aria-label="缩小地图" title="缩小地图" @click="controller?.zoom(-1)"><Minus :size="18" /></button>
          <button class="icon-button" aria-label="指北" title="指北" @click="controller?.north()"><Navigation2 :size="17" /></button>
        </div>
        <div v-if="selection" class="map-selection" role="status">
          <Box :size="16" />
          {{ typeof selection.properties.model_height_estimate_m === 'number' ? '估高 ' + selection.properties.model_height_estimate_m.toFixed(1) + ' 米' : '暂无估高' }}
        </div>
      </section>
    </div>
    <ConfirmDialog v-if="deleteTarget" title="删除建筑识别记录？" confirm-label="删除记录"
      :busy="deleteBusy" :error="deleteError" @close="deleteTarget = null" @confirm="deleteJob">
      <p>移除识别记录、输入影像和识别文件。已发布的任务成果会保留。</p>
    </ConfirmDialog>
    <ConfirmDialog v-else-if="taskDeleteTarget" title="删除建筑任务？" confirm-label="删除任务"
      :busy="deleteBusy" :error="deleteError" @close="taskDeleteTarget = null" @confirm="deleteTask">
      <p>将删除「{{ taskDeleteTarget.name }}」及其识别记录、输入影像和识别文件。已发布的资产和图层会保留。</p>
    </ConfirmDialog>
  </section>
</template>

<style scoped>
.task-list { width: min(100%, 920px); align-self: center; min-height: 0; overflow: auto; scrollbar-width: none; padding: 6px 2px; }
.task-list-heading { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; padding: 18px 0; }
.task-list-heading h2, .task-editor h2 { margin: 0; font-size: 18px; font-weight: 650; }
.task-list-heading p { margin: 5px 0 0; color: #475569; line-height: 1.5; }
.task-links { padding: 0; margin: 0; list-style: none; display: grid; gap: 8px; }
.task-links li { display: flex; align-items: center; gap: 12px; padding: 12px 14px; border: 1px solid #d5dfeb; border-radius: 9px; background: #fff; transition: border-color .15s; }
.task-links li:hover, .task-links li:focus-within { border-color: #9eb8e4; }
.task-icon { display: grid; flex: 0 0 40px; height: 40px; place-items: center; border-radius: 8px; color: #1d4ed8; background: #edf3ff; }
.task-detail { flex: 1; min-width: 0; display: grid; gap: 4px; }
.task-detail strong, .heading-title h1 { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.task-detail small { color: #475569; }
.task-actions { display: flex; flex-wrap: wrap; gap: 6px; }
.task-actions .soft-button { padding-inline: 10px; white-space: nowrap; }
.task-actions .enter-task { background: #edf3ff; color: #1d4ed8; }
.task-actions .soft-button:hover:not(:disabled) { background: #e4edfd; border-color: #9eb8e4; }
.task-actions .remove-task { color: #992b27; }
.task-actions .remove-task:hover:not(:disabled) { background: #fef0ef; border-color: #e8b6b2; }
.task-empty { display: grid; place-items: center; gap: 8px; margin: 0; padding: 42px 12px; border: 1px dashed #cbd5e1; border-radius: 9px; background: #f8faff; color: #475569; }
.task-editor { width: min(420px, calc(100% - 28px)); padding: 20px; border: 1px solid #d5dfeb; border-radius: 10px; background: white; color: var(--text); box-shadow: 0 16px 44px #15274933; }
.task-editor::backdrop { background: #17263a60; }
.task-editor form { display: grid; gap: 8px; }
.task-editor h2 { margin-bottom: 8px; }
.task-editor input { width: 100%; min-height: 40px; padding: 8px 10px; border: 1px solid #cbd5e1; border-radius: 6px; font: inherit; }
.task-editor footer { display: flex; justify-content: flex-end; gap: 8px; margin-top: 8px; }
.task-editor footer .soft-button { min-width: 60px; }
.heat-opacity { display: flex; align-items: center; gap: 8px; font-size: 12px; }
.heat-opacity input { flex: 1; min-width: 40px; }
.building-workspace { position: absolute; inset: 80px 16px 16px; display: flex; flex-direction: column; gap: 12px; color: var(--text); font-size: 14px; }
.building-heading { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 14px; padding: 0 4px; flex-shrink: 0; }
.heading-title { min-width: 0; }
.heading-title p { margin: 0 0 2px; }
.building-heading h1 { margin: 0; font-size: 20px; font-weight: 650; }
.topic-back { display: inline-flex; align-items: center; gap: 6px; color: #1d4ed8; white-space: nowrap; }
.building-heading .task-actions { margin-left: auto; }
.building-content { flex: 1; min-height: 0; display: grid; grid-template-columns: 320px minmax(0, 1fr); gap: 12px; }
.building-sidebar { min-height: 0; overflow: auto; display: flex; flex-direction: column; gap: 12px; padding: 0 3px 2px 0; }
.building-card { display: flex; flex-direction: column; gap: 10px; min-width: 0; padding: 14px; border: 1px solid #d5dfeb; border-radius: 8px; background: white; }
.building-card h2 { margin: 0; font-size: 14px; font-weight: 650; display: flex; align-items: center; gap: 6px; }
.building-card p { margin: 0; overflow-wrap: anywhere; }
.building-card select { width: 100%; min-width: 0; min-height: 38px; padding: 6px 8px; border: 1px solid #cbd5e1; border-radius: 6px; background: white; color: var(--text); font: inherit; }
.mode-switch, .action-row, .result-actions { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 6px; }
.mode-switch { gap: 3px; padding: 3px; border-radius: 7px; background: #edf2f8; }
.mode-switch button, .soft-button, .file-control { display: inline-flex; justify-content: center; align-items: center; gap: 6px; padding: 6px; min-height: 36px; border-radius: 5px; font-size: 13px; }
.mode-switch button { border: 1px solid transparent; color: #475569; background: transparent; }
.mode-switch button[aria-pressed="true"] { border-color: #b9cbef; background: #fff; color: #1d4ed8; font-weight: 650; }
.soft-button, .file-control { border: 1px solid #d5dfeb; background: #f8faff; color: #25466f; text-decoration: none; }
.file-control { position: relative; cursor: pointer; min-width: 0; }
.file-control span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.file-control input { position: absolute; inset: 0; width: 100%; opacity: 0; cursor: inherit; }
.file-control.disabled { opacity: .6; cursor: not-allowed; }
.building-workspace :is(button, input, select, a):focus-visible, .file-control:focus-within { outline: 2px solid #2563eb; outline-offset: 2px; }
.footprint-input { display: grid; gap: 8px; }
.footprint-input > label:not(.file-control), .field-hint, .next-step { color: #475569; font-size: 12px; line-height: 1.5; }
.full { width: 100%; min-height: 40px; }
.area-summary { display: flex; align-items: center; gap: 8px; padding: 8px 10px; background: #fff7e6; color: #854c0d; border-radius: 6px; }
.building-card .area-warning { color: #9f2525; font-size: 13px; }
.area-summary small { display: block; margin-top: 2px; color: #674b29; }
.card-heading { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.card-heading .icon-button, .map-tools .icon-button { width: 34px; height: 34px; padding: 0; color: #475569; }
.published-layer { display: flex; align-items: center; gap: 5px; color: #166534; font-size: 12px; }
.published-layer svg { flex-shrink: 0; }
.published-layer span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.job-summary { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.task-delete { margin-left: auto; min-height: 34px; padding: 4px 6px; gap: 4px; background: transparent; color: #992b27; }
.task-delete:hover:not(:disabled) { background: #fef0ef; }
.job-status { width: fit-content; padding: 3px 8px; border-radius: 4px; background: #edf3ff; color: #1e40af; font-size: 12px; font-weight: 650; }
.job-status[data-status="succeeded"] { background: #e6f5ed; color: #166534; }
.job-status[data-status="failed"] { background: #fef0ef; color: #9f2525; }
.job-progress { display: grid; gap: 4px; }
.job-progress progress { width: 100%; accent-color: var(--blue); }
.building-map { position: relative; min-height: 0; overflow: hidden; }
.building-canvas { position: absolute; inset: 0; }
.building-map .capture-progress { right: 60px; max-width: calc(100% - 72px); }
.map-tools, .map-note, .map-selection { position: absolute; z-index: 2; }
.map-tools { top: 12px; right: 12px; display: flex; flex-direction: column; gap: 2px; padding: 4px; }
.map-note, .map-selection { left: 12px; display: flex; align-items: center; gap: 6px; padding: 8px 10px; border: 1px solid #d5dfeb; border-radius: 6px; background: #fff; color: #334155; font-size: 13px; }
.map-note { top: 12px; max-width: calc(100% - 80px); }
.map-selection { bottom: 32px; }
.registration { flex: 1; min-height: 0; overflow: auto; padding: 10px; }
.building-error { margin: 0; padding: 8px 12px; border-left: 3px solid #a52b2b; background: #fff; color: #a52b2b; overflow-wrap: anywhere; }
@media (max-width: 900px) {
  .building-content { grid-template-columns: 270px minmax(0, 1fr); }
}
@media (max-width: 700px) {
  .building-heading { flex-wrap: wrap; gap: 10px; }
  .work-mode { width: 100%; }
  .building-workspace { inset: 80px 10px 10px; overflow: auto; }
  .building-content { flex: none; grid-template-columns: minmax(0, 1fr); }
  .building-sidebar { display: contents; }
  .building-map { min-height: 52vh; order: 1; }
  .history-card { order: 2; }
}
@media (max-width: 560px) {
  .building-heading .task-actions { margin-left: 0; }
  .task-links li { flex-wrap: wrap; }
  .task-links .task-actions { width: 100%; justify-content: flex-end; }
}
</style>
