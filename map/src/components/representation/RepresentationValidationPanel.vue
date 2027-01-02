<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { CircleAlert, CircleCheck, Download, LoaderCircle, Play, RefreshCw } from '@lucide/vue'
import { ApiError } from '../../api/api'
import {
  createRepresentationRun,
  getRepresentationCompatibility,
  getRepresentationMapGeoJson,
  getRepresentationPredictions,
  getRepresentationRun,
  listRepresentationDataPackages,
  listRepresentationModelPackages,
  listRepresentationRuns,
  representationPredictionsDownloadUrl,
  type RepresentationCompatibility,
  type RepresentationDataPackage,
  type RepresentationGridCell,
  type RepresentationGridMapState,
  type RepresentationModelPackage,
  type RepresentationPredictionRow,
  type RepresentationRunDocument,
} from '../../api/urbanRepresentation'

const props = defineProps<{ initialModelId?: string; initialDataId?: string; active?: boolean }>()
const emit = defineEmits<{ gridState: [state: RepresentationGridMapState | null] }>()

const loading = ref(true)
const refreshing = ref(false)
const models = ref<RepresentationModelPackage[]>([])
const datasets = ref<RepresentationDataPackage[]>([])
const modelId = ref('')
const dataId = ref('')
const mode = ref<'infer' | 'evaluate'>('evaluate')
const compatibility = ref<RepresentationCompatibility | null>(null)
const compatibilityLoading = ref(false)
const loadError = ref('')
const actionError = ref('')
const notice = ref('')
const activeRun = ref<RepresentationRunDocument | null>(null)
const submittingRun = ref(false)
const runs = ref<RepresentationRunDocument[]>([])
const predictions = ref<RepresentationPredictionRow[]>([])
const predictionsLoading = ref(false)
const selectedTask = ref('')
const gridQuery = ref('')
const showGrid = ref(true)
const gridLoading = ref(false)
const gridError = ref('')
let listController: AbortController | null = null
let compatibilityController: AbortController | null = null
let runController: AbortController | undefined
let pollTimer: number | undefined
let gridRequestId = 0

const selectedModel = computed(() => models.value.find(item => item.id === modelId.value) ?? null)
const runtimeAvailable = computed(() => selectedModel.value?.runtime.available !== false)
const canEvaluate = computed(() => compatibility.value?.can_evaluate === true)
const canInfer = computed(() => compatibility.value?.can_infer === true)
const taskOptions = computed(() => {
  const tasks = selectedModel.value?.tasks ?? []
  return tasks.length ? tasks : [{ id: 'population', name: '人口规模' }]
})
const scopeLabel = computed(() => activeRun.value?.scope?.name || compatibility.value?.protocol?.holdout?.name || '留出范围')
const taskLabel = (taskId: string) => selectedModel.value?.tasks.find(task => task.id === taskId)?.name ?? taskId
const filteredPredictions = computed(() => {
  const query = gridQuery.value.trim().toLowerCase()
  return predictions.value
    .filter(row => !selectedTask.value || row.task === selectedTask.value)
    .filter(row => !query || row.grid_id.toLowerCase().includes(query))
    .slice(0, 160)
})
const isBusy = computed(() => activeRun.value?.status === 'queued' || activeRun.value?.status === 'running')
const gridAvailable = computed(() => activeRun.value?.status === 'succeeded' && activeRun.value?.mode === 'evaluate')
const gridChecked = computed({
  get: () => gridAvailable.value && showGrid.value,
  set: (value: boolean) => {
    if (!gridAvailable.value) return
    showGrid.value = value
  },
})
const statusLabel = (status?: string) => ({ queued: '排队中', running: '运行中', succeeded: '已完成', failed: '失败' }[status ?? ''] ?? '未运行')
const modeLabel = (value: string) => value === 'evaluate' ? '预测并评估' : '只预测'
const isFiniteNumber = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value)
const formatNumber = (value: unknown) => isFiniteNumber(value) ? value.toLocaleString('zh-CN', { maximumFractionDigits: 2 }) : '—'
const numberOrNull = (value: unknown) => isFiniteNumber(value) ? value : null
const formatDate = (value?: string | null) => {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('zh-CN', { hour12: false })
}
const errorText = (cause: unknown) => cause instanceof ApiError ? cause.description || cause.message : cause instanceof Error ? cause.message : '请求失败，请重试'
function clearMessages() {
  actionError.value = ''
  notice.value = ''
}

async function loadPackages(initial = false) {
  listController?.abort()
  const controller = new AbortController()
  listController = controller
  if (initial) loading.value = true
  else refreshing.value = true
  loadError.value = ''
  try {
    const [modelResult, dataResult, runResult] = await Promise.all([
      listRepresentationModelPackages(controller.signal),
      listRepresentationDataPackages(controller.signal),
      listRepresentationRuns(20, controller.signal),
    ])
    if (controller.signal.aborted) return
    models.value = modelResult.items
    datasets.value = dataResult.items
    runs.value = runResult.items
    const currentRun = activeRun.value
    if (currentRun && (
      (currentRun.model?.id && !models.value.some(item => item.id === currentRun.model?.id))
      || (currentRun.data?.id && !datasets.value.some(item => item.id === currentRun.data?.id))
    )) {
      stopRunRequests()
      activeRun.value = null
      predictions.value = []
      clearGrid()
    }
    if (props.initialModelId && models.value.some(item => item.id === props.initialModelId)) modelId.value = props.initialModelId
    else if (!models.value.some(item => item.id === modelId.value)) modelId.value = models.value[0]?.id ?? ''
    const compatible = models.value.find(item => item.id === modelId.value)?.compatible_data ?? []
    if (props.initialDataId && datasets.value.some(item => item.id === props.initialDataId && compatible.some(ref => ref.id === item.id))) dataId.value = props.initialDataId
    else if (!datasets.value.some(item => item.id === dataId.value && compatible.some(ref => ref.id === item.id))) {
      dataId.value = datasets.value.find(item => compatible.some(ref => ref.id === item.id))?.id ?? datasets.value[0]?.id ?? ''
    }
  } catch (cause) {
    if (!controller.signal.aborted) loadError.value = errorText(cause)
  } finally {
    if (listController === controller) {
      loading.value = false
      refreshing.value = false
      listController = null
    }
  }
}

async function loadCompatibility() {
  compatibilityController?.abort()
  compatibility.value = null
  if (!modelId.value || !dataId.value) return
  const controller = new AbortController()
  compatibilityController = controller
  compatibilityLoading.value = true
  try {
    const result = await getRepresentationCompatibility(modelId.value, dataId.value, controller.signal)
    if (!controller.signal.aborted) {
      compatibility.value = result
      if (mode.value === 'evaluate' && !result.can_evaluate && result.can_infer) mode.value = 'infer'
      if (mode.value === 'infer' && !result.can_infer && result.can_evaluate) mode.value = 'evaluate'
      selectedTask.value ||= result.common_tasks[0] ?? selectedModel.value?.tasks[0]?.id ?? ''
    }
  } catch (cause) {
    if (!controller.signal.aborted) actionError.value = errorText(cause)
  } finally {
    if (compatibilityController === controller) {
      compatibilityLoading.value = false
      compatibilityController = null
    }
  }
}

function stopRunRequests() {
  if (pollTimer !== undefined) window.clearTimeout(pollTimer)
  pollTimer = undefined
  runController?.abort()
  runController = undefined
  predictionsLoading.value = false
}

function beginRunRequests() {
  stopRunRequests()
  runController = new AbortController()
  return runController.signal
}

function schedulePoll(signal: AbortSignal) {
  pollTimer = window.setTimeout(() => {
    pollTimer = undefined
    void pollRun(signal)
  }, 1000)
}

async function pollRun(signal: AbortSignal) {
  const run = activeRun.value
  if (signal.aborted || !run || !isBusy.value) return
  try {
    const current = await getRepresentationRun(run.id, signal)
    if (signal.aborted) return
    activeRun.value = current
    if (isBusy.value) schedulePoll(signal)
    else if (current.status === 'succeeded') {
      notice.value = `运行已完成，共生成 ${current.grid_count ?? 0} 个网格结果。`
      await loadPredictions(signal)
      await refreshRunHistory(signal)
    } else {
      actionError.value = current.error || '运行失败，请查看运行详情。'
      await refreshRunHistory(signal)
    }
  } catch (cause) {
    if (signal.aborted) return
    actionError.value = errorText(cause)
    schedulePoll(signal)
  }
}

async function startRun() {
  if (submittingRun.value || isBusy.value) return
  clearMessages()
  if (!compatibility.value?.compatible || !runtimeAvailable.value) {
    actionError.value = compatibility.value?.blocked_reasons?.join('；') || '当前模型、数据或运行时不可用'
    return
  }
  if (mode.value === 'evaluate' && !canEvaluate.value) {
    actionError.value = '当前组合不支持留出评估'
    return
  }
  if (mode.value === 'infer' && !canInfer.value) {
    actionError.value = '当前组合不支持只预测'
    return
  }
  const signal = beginRunRequests()
  submittingRun.value = true
  predictions.value = []
  clearGrid()
  try {
    const run = await createRepresentationRun({ model_package_id: modelId.value, data_package_id: dataId.value, mode: mode.value })
    if (signal.aborted) return
    activeRun.value = run
    if (run.status === 'succeeded') {
      await loadPredictions(signal)
      await refreshRunHistory(signal)
    } else if (isBusy.value) {
      schedulePoll(signal)
    } else if (run.status === 'failed') {
      actionError.value = run.error || '运行失败，请查看运行详情。'
    }
  } catch (cause) {
    if (!signal.aborted) actionError.value = errorText(cause)
  } finally {
    submittingRun.value = false
  }
}

async function loadPredictions(signal: AbortSignal) {
  const run = activeRun.value
  if (signal.aborted || run?.status !== 'succeeded') return
  predictionsLoading.value = true
  try {
    const response = await getRepresentationPredictions(run.id, signal)
    if (signal.aborted) return
    predictions.value = response.rows
    selectedTask.value ||= response.rows[0]?.task ?? ''
  } catch (cause) {
    if (!signal.aborted) actionError.value = errorText(cause)
  } finally {
    if (!signal.aborted) predictionsLoading.value = false
  }
}

async function refreshRunHistory(signal: AbortSignal) {
  if (signal.aborted) return
  try {
    const response = await listRepresentationRuns(20, signal)
    if (!signal.aborted) runs.value = response.items
  } catch { /* keep current history */ }
}

function observeRun() {
  const signal = beginRunRequests()
  if (activeRun.value?.status === 'succeeded') void loadPredictions(signal)
  else if (isBusy.value) schedulePoll(signal)
}

function openRun(run: RepresentationRunDocument) {
  clearMessages()
  predictions.value = []
  clearGrid()
  activeRun.value = run
  modelId.value = run.model?.id ?? modelId.value
  dataId.value = run.data?.id ?? dataId.value
  selectedTask.value = run.tasks[0] ?? ''
  observeRun()
}

function downloadPredictions() {
  if (!activeRun.value) return
  const link = document.createElement('a')
  link.href = representationPredictionsDownloadUrl(activeRun.value.id)
  link.download = `urban-representation-${activeRun.value.id}.csv`
  link.click()
}

function clearGrid() {
  gridRequestId += 1
  gridLoading.value = false
  gridError.value = ''
  emit('gridState', null)
}

async function loadGrid() {
  const run = activeRun.value
  const task = selectedTask.value
  if (!run || run.status !== 'succeeded' || run.mode !== 'evaluate' || !task || !showGrid.value) return
  if (!taskOptions.value.some(item => item.id === task)) return
  const requestId = ++gridRequestId
  gridLoading.value = true
  gridError.value = ''
  try {
    const geojson = await getRepresentationMapGeoJson(run.id, task, 'error')
    if (requestId !== gridRequestId) return
    if (!activeRun.value || activeRun.value.id !== run.id || selectedTask.value !== task || !showGrid.value) return
    const scale = geojson.urban_scale
    const cells: RepresentationGridCell[] = []
    for (const feature of geojson.features) {
      const properties = (feature.properties ?? {}) as Record<string, unknown>
      const rawId = properties.urban_grid_id
      const gridId = rawId === null || rawId === undefined ? '' : String(rawId)
      if (!gridId || !feature.geometry) continue
      cells.push({
        gridId,
        geometry: feature.geometry,
        prediction: numberOrNull(properties.urban_prediction),
        reference: numberOrNull(properties.urban_reference),
        error: numberOrNull(properties.urban_error),
        score: numberOrNull(properties.urban_color),
      })
    }
    if (!cells.length) {
      gridError.value = '当前任务没有可显示的网格结果。'
      emit('gridState', null)
      return
    }
    if (!scale || !Array.isArray(scale.stops) || !scale.stops.length || !Number.isFinite(scale.error_scale) || scale.error_scale < 0) {
      gridError.value = '地图接口未返回误差色阶信息，请确认后端服务已更新。'
      emit('gridState', null)
      return
    }
    emit('gridState', {
      runId: run.id,
      taskId: task,
      scope: scopeLabel.value,
      task: taskLabel(task),
      count: cells.length,
      errorScale: scale.error_scale,
      stops: scale.stops,
      cells,
    })
  } catch (cause) {
    if (requestId === gridRequestId) {
      gridError.value = errorText(cause)
      emit('gridState', null)
    }
  } finally {
    if (requestId === gridRequestId) gridLoading.value = false
  }
}

function refresh() {
  clearMessages()
  void loadPackages(false)
}

watch([modelId, dataId], () => void loadCompatibility())
watch(() => props.active, active => {
  if (active) {
    clearMessages()
    void loadPackages(false)
    if (activeRun.value) observeRun()
  } else {
    stopRunRequests()
  }
})
watch(() => props.initialModelId, value => {
  if (value && models.value.some(item => item.id === value)) modelId.value = value
})
watch(() => props.initialDataId, value => {
  if (value && datasets.value.some(item => item.id === value)) dataId.value = value
})
watch(
  [
    () => activeRun.value?.id,
    () => activeRun.value?.status,
    () => activeRun.value?.mode,
    selectedTask,
    showGrid,
  ],
  () => {
    const run = activeRun.value
    const validTask = taskOptions.value.some(item => item.id === selectedTask.value)
    if (run && run.status === 'succeeded' && run.mode === 'evaluate' && showGrid.value && validTask) void loadGrid()
    else clearGrid()
  },
)

onMounted(() => void loadPackages(true))
onBeforeUnmount(() => {
  stopRunRequests()
  listController?.abort()
  compatibilityController?.abort()
  gridRequestId += 1
  emit('gridState', null)
})
</script>

<template>
  <section class="validation-panel" aria-label="模型验证">
    <header class="validation-head">
      <div>
        <h2>模型验证</h2>
        <p>选择兼容的模型包和数据包，运行预测并查看留出评估。</p>
      </div>
      <button type="button" class="validation-refresh" :disabled="loading || refreshing" @click="refresh">
        <RefreshCw :size="13" :class="{ spin: refreshing }" />{{ refreshing ? '刷新中' : '刷新' }}
      </button>
    </header>

    <div v-if="loading" class="validation-state"><LoaderCircle :size="18" class="spin" />正在读取模型与数据包…</div>
    <div v-else-if="loadError" class="validation-state error" role="alert"><CircleAlert :size="17" /><span>{{ loadError }}</span></div>
    <template v-else>
      <div class="validation-form">
        <label><span>模型包</span><select v-model="modelId"><option v-for="item in models" :key="item.id" :value="item.id">{{ item.name }} · v{{ item.version }}</option></select></label>
        <label><span>数据包</span><select v-model="dataId"><option v-for="item in datasets" :key="item.id" :value="item.id">{{ item.name }} · v{{ item.version }}</option></select></label>
        <label><span>运行模式</span><select v-model="mode"><option value="evaluate" :disabled="!canEvaluate">预测并评估</option><option value="infer" :disabled="!canInfer">只预测</option></select></label>
      </div>

      <div v-if="compatibilityLoading" class="validation-state compact"><LoaderCircle :size="15" class="spin" />正在检查输入契约…</div>
      <div v-else-if="compatibility" class="compatibility-box" :class="{ passed: compatibility.compatible, blocked: !compatibility.compatible }">
        <div class="compatibility-title"><CircleCheck v-if="compatibility.compatible" :size="15" /><CircleAlert v-else :size="15" /><strong>{{ compatibility.compatible ? '模型与数据包兼容' : '当前组合不可运行' }}</strong><span v-if="compatibility.runtime">运行时：{{ compatibility.runtime.available ? '可用' : '不可用' }}</span></div>
        <div class="compatibility-meta"><span>协议：{{ compatibility.protocol?.description || compatibility.protocol?.mode || '未声明' }}</span><span>留出范围：{{ compatibility.protocol?.holdout?.name || '按模型协议' }}</span><span>任务：{{ compatibility.common_tasks.map(taskLabel).join('、') || '—' }}</span></div>
        <ul v-if="compatibility.blocked_reasons?.length" class="compatibility-reasons"><li v-for="reason in compatibility.blocked_reasons" :key="reason">{{ reason }}</li></ul>
      </div>

      <button class="run-button" type="button" :disabled="submittingRun || isBusy || !compatibility?.compatible || !runtimeAvailable" @click="startRun"><Play :size="15" />{{ submittingRun ? '正在提交…' : isBusy ? statusLabel(activeRun?.status) : `开始${modeLabel(mode)}` }}</button>
      <p v-if="!runtimeAvailable" class="inline-warning"><CircleAlert :size="14" />{{ selectedModel?.runtime.message || '推理运行时不可用' }}</p>
      <p v-if="actionError" class="inline-error" role="alert"><CircleAlert :size="14" />{{ actionError }}</p>
      <p v-if="notice" class="inline-notice" role="status"><CircleCheck :size="14" />{{ notice }}</p>

      <section v-if="activeRun" class="run-card">
        <div class="run-card-head"><div><strong>当前运行</strong><span class="run-id">{{ activeRun.id }}</span></div><span class="run-status" :class="activeRun.status"><LoaderCircle v-if="isBusy" :size="12" class="spin" /><CircleCheck v-else-if="activeRun.status === 'succeeded'" :size="12" /><CircleAlert v-else-if="activeRun.status === 'failed'" :size="12" />{{ statusLabel(activeRun.status) }}</span></div>
        <div class="run-meta"><span>{{ modeLabel(activeRun.mode) }}</span><span>seed {{ activeRun.seed ?? '—' }}</span><span>{{ activeRun.scope?.name || '协议范围' }}</span><span>创建于 {{ formatDate(activeRun.created_at) }}</span></div>
        <div v-if="activeRun.error" class="run-error">{{ activeRun.error }}</div>
        <div v-if="activeRun.metrics" class="metric-grid">
          <article v-for="(metric, task) in activeRun.metrics" :key="task" class="metric-card"><span>{{ taskLabel(task) }}</span><strong>R² {{ formatNumber(metric.r2) }}</strong><small>MAE {{ formatNumber(metric.mae) }} · RMSE {{ formatNumber(metric.rmse) }}</small></article>
        </div>
      </section>

      <section v-if="activeRun?.status === 'succeeded'" class="result-section">
        <div class="result-head"><h3>结果展示</h3><button type="button" class="download-button" @click="downloadPredictions"><Download :size="14" />下载 CSV</button></div>
        <div class="result-controls">
          <label><span>任务</span><select v-model="selectedTask"><option v-for="task in taskOptions" :key="task.id" :value="task.id">{{ task.name }}</option></select></label>
          <label class="grid-toggle" :class="{ disabled: !gridAvailable }" :title="gridAvailable ? '在右下角显示误差网格小窗，点击网格可在三维中框选' : '只预测运行没有参考值和误差'">
            <input v-model="gridChecked" type="checkbox" :disabled="!gridAvailable" />
            <span>在地图上显示网格（按误差着色）</span>
          </label>
        </div>
        <p v-if="activeRun.mode === 'infer'" class="inline-hint"><CircleAlert :size="14" />只预测运行没有参考值和误差，无法按误差着色显示网格。</p>
        <p v-else-if="gridLoading" class="inline-hint"><LoaderCircle :size="14" class="spin" />正在加载误差网格…</p>
        <p v-if="gridError" class="inline-error" role="alert"><CircleAlert :size="14" />{{ gridError }}</p>
        <div class="table-tools"><input v-model="gridQuery" placeholder="按 grid_id 筛选" /><span>{{ filteredPredictions.length }} 条当前显示</span></div>
        <div v-if="predictionsLoading" class="validation-state compact"><LoaderCircle :size="15" class="spin" />正在读取逐网格结果…</div>
        <div v-else class="prediction-table-wrap"><table><thead><tr><th>grid_id</th><th>预测值</th><th>参考值</th><th>误差</th></tr></thead><tbody><tr v-for="row in filteredPredictions" :key="`${row.task}-${row.grid_id}`"><td>{{ row.grid_id }}</td><td>{{ formatNumber(row.prediction) }}</td><td>{{ formatNumber(row.reference) }}</td><td>{{ formatNumber(row.error) }}</td></tr><tr v-if="!filteredPredictions.length"><td colspan="4" class="empty-cell">暂无匹配结果</td></tr></tbody></table></div>
      </section>

      <section v-if="runs.length" class="history-section">
        <div class="history-title"><h3>最近运行</h3><span>{{ runs.length }} 条</span></div>
        <div class="history-list">
          <button v-for="run in runs" :key="run.id" type="button" class="history-row" @click="openRun(run)"><span><strong>{{ run.model?.name || '模型运行' }}</strong><small>{{ modeLabel(run.mode) }} · {{ formatDate(run.created_at) }}</small></span><span class="history-status" :class="run.status">{{ statusLabel(run.status) }}</span></button>
        </div>
      </section>
    </template>

  </section>
</template>

<style scoped>
.validation-panel { display: grid; gap: 12px; min-width: 0; color: #334a60; overflow-x: hidden; }
.validation-head, .result-head, .history-title, .run-card-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; min-width: 0; }
.validation-head > div, .result-head > div, .run-card-head > div { min-width: 0; }
.validation-head h2, .result-head h3, .history-title h3 { margin: 0; color: #253f58; font-size: 14px; font-weight: 650; }
.validation-head p { margin: 5px 0 0; color: #64748b; font-size: 11px; line-height: 1.6; }
.validation-refresh, .download-button { display: inline-flex; align-items: center; gap: 5px; flex: 0 0 auto; padding: 6px 8px; color: #2453c0; background: #edf3ff; border: 1px solid #bdcdf3; border-radius: 5px; font-size: 11px; white-space: nowrap; }
.validation-refresh:disabled, .download-button:disabled { opacity: .55; cursor: not-allowed; }
.validation-form, .result-controls { display: grid; gap: 9px; }
.validation-form label, .result-controls label { display: grid; gap: 4px; }
.validation-form label > span, .result-controls label > span { color: #64748b; font-size: 11px; }
select, input { min-width: 0; width: 100%; padding: 7px 8px; color: #334a60; background: #fff; border: 1px solid #cbd7e4; border-radius: 5px; font-size: 12px; }
.result-controls { margin-top: 10px; }
.result-controls .grid-toggle { display: flex; align-items: center; gap: 7px; min-width: 0; min-height: 30px; padding-top: 2px; cursor: pointer; }
.result-controls .grid-toggle > span { min-width: 0; color: #334a60; font-size: 11px; line-height: 1.5; }
.result-controls .grid-toggle input[type='checkbox'] { flex: 0 0 auto; width: 15px; height: 15px; margin: 0; padding: 0; border: 0; background: transparent; accent-color: #2864c7; cursor: pointer; }
.result-controls .grid-toggle.disabled { cursor: not-allowed; }
.result-controls .grid-toggle.disabled > span { color: #94a3b8; }
.result-controls .grid-toggle.disabled input[type='checkbox'] { cursor: not-allowed; }
.compatibility-box { min-width: 0; padding: 10px; border: 1px solid #cbd7e4; border-radius: 7px; background: #f8fafc; overflow-wrap: anywhere; }
.compatibility-box.passed { background: #f3fbf7; border-color: #b8e0c7; }.compatibility-box.blocked { background: #fff8f7; border-color: #f0c4bd; }
.compatibility-title { display: flex; align-items: flex-start; gap: 6px; min-width: 0; color: #2f6d43; font-size: 12px; }.blocked .compatibility-title { color: #a33b2e; }.compatibility-title strong { min-width: 0; overflow-wrap: anywhere; }.compatibility-title span { margin-left: auto; color: #64748b; font-size: 10px; font-weight: 400; white-space: nowrap; }
.compatibility-meta { display: grid; gap: 3px; min-width: 0; margin-top: 7px; color: #64748b; font-size: 10px; line-height: 1.5; overflow-wrap: anywhere; }.compatibility-reasons { margin: 7px 0 0; padding-left: 17px; color: #a33b2e; font-size: 10px; line-height: 1.5; overflow-wrap: anywhere; }
.run-button { display: inline-flex; align-items: center; justify-content: center; gap: 6px; min-height: 34px; padding: 7px 10px; color: #fff; background: #2864c7; border: 1px solid #2457ad; border-radius: 5px; font-size: 12px; }.run-button:disabled { opacity: .5; cursor: not-allowed; }
.inline-warning, .inline-error, .inline-notice, .inline-hint { display: flex; align-items: flex-start; gap: 6px; margin: 0; padding: 8px 9px; border-radius: 5px; font-size: 11px; line-height: 1.5; }.inline-warning { color: #8a5b12; background: #fff8e8; }.inline-error { color: #a33b2e; background: #fff0ee; }.inline-notice { color: #2f6d43; background: #f0faf3; }.inline-hint { color: #64748b; background: #f4f8fc; }
.run-card, .result-section, .history-section { min-width: 0; padding: 11px; background: #fbfdff; border: 1px solid #d7e1ec; border-radius: 7px; }.run-card-head strong { display: block; color: #253f58; font-size: 12px; }.run-id { display: block; margin-top: 3px; color: #94a3b8; font-family: ui-monospace, monospace; font-size: 9px; overflow-wrap: anywhere; }.run-status, .history-status { display: inline-flex; align-items: center; gap: 4px; flex: 0 0 auto; padding: 3px 6px; border-radius: 4px; font-size: 10px; }.run-status.succeeded, .history-status.succeeded { color: #2f6d43; background: #eaf8ee; }.run-status.failed, .history-status.failed { color: #a33b2e; background: #fff0ee; }.run-status.queued, .run-status.running, .history-status.queued, .history-status.running { color: #8a5b12; background: #fff8e8; }
.run-meta { display: flex; flex-wrap: wrap; gap: 6px 10px; margin-top: 9px; color: #64748b; font-size: 10px; }.run-error { margin-top: 9px; padding: 7px; color: #a33b2e; background: #fff0ee; border-radius: 4px; font-size: 10px; }.metric-grid { display: grid; gap: 6px; margin-top: 10px; }.metric-card { padding: 7px 8px; background: #f1f6fb; border-radius: 5px; }.metric-card span, .metric-card small { display: block; color: #64748b; font-size: 10px; }.metric-card strong { display: block; margin: 3px 0; color: #2453c0; font-size: 12px; }
.table-tools { display: flex; align-items: center; gap: 8px; min-width: 0; margin: 10px 0 6px; }.table-tools input { flex: 1 1 auto; min-width: 0; }.table-tools span { flex: 0 0 auto; color: #64748b; font-size: 10px; white-space: nowrap; }.prediction-table-wrap { max-height: 280px; overflow-x: auto; overflow-y: auto; border: 1px solid #d7e1ec; border-radius: 5px; scrollbar-width: thin; }.prediction-table-wrap table { width: 100%; table-layout: auto; border-collapse: collapse; font-size: 10px; font-variant-numeric: tabular-nums; }.prediction-table-wrap th, .prediction-table-wrap td { padding: 6px 4px; text-align: right; white-space: nowrap; border-bottom: 1px solid #e6edf4; }.prediction-table-wrap th:first-child, .prediction-table-wrap td:first-child { padding-left: 7px; text-align: left; }.prediction-table-wrap th:last-child, .prediction-table-wrap td:last-child { padding-right: 7px; }.prediction-table-wrap th { position: sticky; top: 0; color: #64748b; background: #f4f8fc; font-weight: 500; }.empty-cell { padding: 18px !important; color: #64748b; text-align: center !important; }
.history-title { align-items: center; margin-bottom: 6px; }.history-title span { color: #64748b; font-size: 10px; }
.history-list { display: grid; max-height: 150px; padding-right: 4px; overflow-y: auto; overscroll-behavior: contain; scrollbar-width: thin; scrollbar-color: #b3c0d0 transparent; }
.history-list::-webkit-scrollbar { width: 6px; }
.history-list::-webkit-scrollbar-thumb { background: #b3c0d0; border-radius: 3px; }
.history-list::-webkit-scrollbar-track { background: transparent; }
.history-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; width: 100%; height: 50px; padding: 8px 0; color: #334a60; text-align: left; border-bottom: 1px solid #e6edf4; }.history-row:last-child { border-bottom: 0; }.history-row > span:first-child { min-width: 0; }.history-row strong, .history-row small { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }.history-row strong { font-size: 11px; }.history-row small { margin-top: 3px; color: #64748b; font-size: 9px; }
.validation-state { display: flex; align-items: center; gap: 7px; padding: 15px 8px; color: #64748b; font-size: 11px; }.validation-state.compact { padding: 7px 0; }.validation-state.error { color: #a33b2e; background: #fff0ee; border-radius: 5px; }.spin { animation: spin 1s linear infinite; }@keyframes spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .spin { animation: none; } }
</style>
