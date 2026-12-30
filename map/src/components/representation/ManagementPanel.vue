<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  ChevronDown,
  ChevronUp,
  CircleAlert,
  CircleCheck,
  Database,
  Info,
  LoaderCircle,
  Package,
  RefreshCw,
  ShieldCheck,
  Trash2,
} from '@lucide/vue'
import { ApiError } from '../../api/api'
import ConfirmDialog from '../common/ConfirmDialog.vue'
import PackageUploadCard from './PackageUploadCard.vue'
import {
  deleteRepresentationDataPackage,
  deleteRepresentationModelPackage,
  getRepresentationDataPackage,
  getRepresentationModelPackage,
  getRepresentationPackagePolicy,
  listRepresentationDataPackages,
  listRepresentationModelPackages,
  type RepresentationDataPackage,
  type RepresentationDataPackageDetail,
  type RepresentationInputContract,
  type RepresentationModelPackage,
  type RepresentationModelPackageDetail,
  type RepresentationPackagePolicy,
  type RepresentationPackageRef,
  type RepresentationProtocol,
  type RepresentationTask,
  type RepresentationUploadResult,
} from '../../api/urbanRepresentation'

const props = defineProps<{ section: 'model' | 'dataset'; active?: boolean }>()
const emit = defineEmits<{ verify: [payload: { kind: 'model' | 'dataset'; id: string }] }>()

const loading = ref(true)
const refreshing = ref(false)
const listError = ref('')
const notice = ref('')
const recentId = ref('')
const policy = ref<RepresentationPackagePolicy | null>(null)
const models = ref<RepresentationModelPackage[]>([])
const dataPackages = ref<RepresentationDataPackage[]>([])
const pendingDelete = ref<{
  kind: 'model' | 'dataset'
  id: string
  name: string
  version: string
  runCount: number
} | null>(null)
const deleteBusy = ref(false)
const deleteError = ref('')

const expandedKey = ref('')
const detail = ref<RepresentationModelPackageDetail | RepresentationDataPackageDetail | null>(null)
const detailLoading = ref('')
const detailError = ref('')
const activeModelDetail = computed(() => detail.value?.kind === 'model' ? detail.value : null)
const activeDataDetail = computed(() => detail.value?.kind === 'dataset' ? detail.value : null)
const isModelSection = computed(() => props.section === 'model')
const sectionTitle = computed(() => isModelSection.value ? '模型包管理' : '数据包管理')
const sectionDescription = computed(() => isModelSection.value
  ? '上传标准模型包；版本、运行时、任务与输入契约由包内清单自动识别。登记通过后可按输入契约与数据包配对。'
  : '上传标准数据包；行数、特征、标签与空间信息由包内清单自动识别。是否支持评估由标签和模型评估协议共同决定。')
const loadingText = computed(() => isModelSection.value ? '正在读取已登记模型包…' : '正在读取已登记数据包…')
const hasSectionItems = computed(() => isModelSection.value ? models.value.length > 0 : dataPackages.value.length > 0)

let listController: AbortController | null = null

function errorText(cause: unknown) {
  if (cause instanceof ApiError) return cause.description || cause.message
  return cause instanceof Error ? cause.message : '请求失败，请重试'
}

function formatBytes(bytes: number) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MB`
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`
}

function formatDate(value: string) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
}

function shortHash(value: string) {
  return value ? `${value.slice(0, 12)}…${value.slice(-8)}` : '—'
}

function refsText(refs: RepresentationPackageRef[]) {
  return refs.map(ref => `${ref.name} v${ref.version}`).join('、')
}

function taskLabel(tasks: RepresentationTask[], taskId: string) {
  return tasks.find(task => task.id === taskId)?.name ?? taskId
}

function tasksText(tasks: RepresentationTask[]) {
  return tasks.map(task => `${task.name}${task.unit ? `（${task.unit}）` : ''}`).join('、') || '—'
}

function protocolModeLabel(mode?: string) {
  if (!mode) return '未声明模式'
  const labels: Record<string, string> = {
    holdout: '留出评估',
    custom: '自定义评估',
    none: '仅预测',
  }
  return labels[mode] ?? mode
}

function protocolLines(protocol?: RepresentationProtocol | null) {
  if (!protocol) return ['未声明评估协议']
  const lines: string[] = []
  if (protocol.mode) lines.push(`模式：${protocolModeLabel(protocol.mode)}`)
  if (protocol.description) lines.push(protocol.description)
  if (typeof protocol.default_seed === 'number') lines.push(`默认种子：${protocol.default_seed}`)
  return lines.length ? lines : ['已声明评估协议，但未提供摘要']
}

function textValue(value: unknown, fallback = '—') {
  return typeof value === 'string' && value.trim() ? value : fallback
}

function requiredFeaturesText(detail: RepresentationModelPackageDetail) {
  const features = detail.input_contract.required_features
  return features?.length ? features.join('、') : '未限定'
}

function acceptedDatasetsText(detail: RepresentationModelPackageDetail) {
  const accepted = detail.input_contract.accepted_datasets
  if (!accepted?.length) return '未限定数据集'
  return accepted.map(item => `${item.dataset_id}${item.version ? `@${item.version}` : ''}`).join('、')
}

function entityText(contract: RepresentationInputContract) {
  const entity = contract.entity
  return entity?.type ? `${entity.type} / ${entity.id_field ?? '—'}` : '—'
}

function featureNamesText(detail: RepresentationDataPackageDetail) {
  const features = detail.input_contract.features
  if (!features?.length) return detail.feature_names.join('、') || '—'
  return features.map(feature => {
    const shape = feature.shape?.length ? ` ${feature.shape.join('×')}` : ''
    return `${feature.name}${shape}`
  }).join('、')
}

function idOrderText(detail: RepresentationDataPackageDetail) {
  const idOrder = detail.input_contract.id_order
  if (!idOrder) return '按特征行顺序'
  return `${idOrder.path ?? '—'}${idOrder.column ? `（列 ${idOrder.column}）` : ''}`
}

function spatialText(detail: RepresentationDataPackageDetail) {
  if (!detail.has_geometry) return '未声明可用空间信息'
  const spatial = detail.input_contract.spatial
  if (!spatial?.path) return '已声明空间信息'
  return `${spatial.path}${spatial.crs ? `（${spatial.crs}）` : ''}`
}

function labelTasksText(detail: RepresentationDataPackageDetail) {
  if (!detail.label_tasks.length) return '未提供标签，仅可用于预测'
  return detail.label_tasks.map(taskId => taskLabel(detail.tasks, taskId)).join('、')
}

function trainingDataText(detail: RepresentationModelPackageDetail) {
  const refs = detail.training_data ?? []
  return refs.length ? refs.map(item => `${item.dataset_id}${item.version ? `@${item.version}` : ''}`).join('、') : '未声明训练数据引用'
}

function prettyJson(value: unknown) {
  return JSON.stringify(value, null, 2)
}

function runtimeMessage() {
  return policy.value?.runtime.message || '真实推理运行时尚未接入。'
}

function validateHintForModel(item: RepresentationModelPackage) {
  if (!policy.value?.runtime.available) return `${runtimeMessage()} 暂不可进入验证。`
  if (!item.compatible_data.length) return '暂无兼容的数据包，无法验证。'
  return '进入验证页，可选择兼容的数据包并运行评估。'
}

function validateHintForData(item: RepresentationDataPackage) {
  if (!policy.value?.runtime.available) return `${runtimeMessage()} 暂不可进入验证。`
  if (!item.compatible_models.length) return '暂无兼容的模型包，无法验证。'
  return '进入验证页，可选择兼容的模型包并运行评估。'
}

function detailKey(kind: 'model' | 'dataset', id: string) {
  return `${kind}:${id}`
}

function clearDetail() {
  expandedKey.value = ''
  detail.value = null
  detailError.value = ''
  detailLoading.value = ''
}

function closeNoticeOnNextAction() {
  notice.value = ''
}

async function loadAll(initial = false) {
  listController?.abort()
  const controller = new AbortController()
  listController = controller
  if (initial) loading.value = true
  else refreshing.value = true
  listError.value = ''
  try {
    const [policyResult, modelResult, dataResult] = await Promise.all([
      getRepresentationPackagePolicy(controller.signal),
      listRepresentationModelPackages(controller.signal),
      listRepresentationDataPackages(controller.signal),
    ])
    if (controller.signal.aborted) return
    policy.value = policyResult
    models.value = modelResult.items
    dataPackages.value = dataResult.items
    clearDetail()
  } catch (cause) {
    if (controller.signal.aborted) return
    listError.value = errorText(cause)
  } finally {
    if (listController === controller) {
      loading.value = false
      refreshing.value = false
      listController = null
    }
  }
}

async function onUploaded(result: RepresentationUploadResult) {
  const item = result.item
  notice.value = result.deduplicated
    ? `相同文件已登记，未重复存储：${item.name}（v${item.version}）`
    : `已登记${item.kind === 'model' ? '模型包' : '数据包'}：${item.name}（v${item.version}）`
  recentId.value = item.id
  await loadAll(false)
}

function askDelete(kind: 'model' | 'dataset', item: RepresentationModelPackage | RepresentationDataPackage) {
  closeNoticeOnNextAction()
  deleteError.value = ''
  pendingDelete.value = {
    kind,
    id: item.id,
    name: item.name,
    version: item.version,
    runCount: item.run_count ?? 0,
  }
}

function closeDeleteDialog() {
  if (deleteBusy.value) return
  pendingDelete.value = null
  deleteError.value = ''
}

async function confirmDelete() {
  const target = pendingDelete.value
  if (!target || deleteBusy.value) return
  deleteBusy.value = true
  deleteError.value = ''
  try {
    const result = target.kind === 'model'
      ? await deleteRepresentationModelPackage(target.id)
      : await deleteRepresentationDataPackage(target.id)
    pendingDelete.value = null
    if (expandedKey.value === detailKey(target.kind, target.id)) clearDetail()
    if (recentId.value === target.id) recentId.value = ''
    await loadAll(false)
    const label = target.kind === 'model' ? '模型包' : '数据包'
    const runs = result.deleted_runs > 0 ? `，同时删除 ${result.deleted_runs} 条运行记录` : ''
    const warnings = result.cleanup_warnings?.length ? `；部分文件清理失败：${result.cleanup_warnings.join('；')}` : ''
    notice.value = `已删除${label}：${target.name}（v${target.version}）${runs}${warnings}`
  } catch (cause) {
    deleteError.value = errorText(cause)
  } finally {
    deleteBusy.value = false
  }
}

async function toggleDetail(kind: 'model' | 'dataset', id: string) {
  const key = detailKey(kind, id)
  if (expandedKey.value === key) {
    clearDetail()
    return
  }
  expandedKey.value = key
  detail.value = null
  detailError.value = ''
  detailLoading.value = key
  closeNoticeOnNextAction()
  try {
    const loaded = kind === 'model'
      ? await getRepresentationModelPackage(id)
      : await getRepresentationDataPackage(id)
    if (expandedKey.value === key) detail.value = loaded
  } catch (cause) {
    if (expandedKey.value === key) detailError.value = errorText(cause)
  } finally {
    if (detailLoading.value === key) detailLoading.value = ''
  }
}

function refresh() {
  closeNoticeOnNextAction()
  clearDetail()
  void loadAll(false)
}

watch(() => props.active, active => {
  if (active) void loadAll(false)
})

onMounted(() => void loadAll(true))
onBeforeUnmount(() => {
  listController?.abort()
  listController = null
})
</script>

<template>
  <section class="management-panel" :aria-label="sectionTitle">
    <header class="management-head">
      <div>
        <h2>{{ sectionTitle }}</h2>
        <p>{{ sectionDescription }}</p>
      </div>
      <button type="button" class="refresh-registry" :disabled="refreshing || loading" title="刷新登记列表" @click="refresh">
        <RefreshCw :size="13" :class="{ spin: refreshing }" />
        <span>{{ refreshing ? '刷新中' : '刷新' }}</span>
      </button>
    </header>

    <div v-if="policy && !loading && !policy.runtime.available" class="runtime-notice" role="status">
      <CircleAlert :size="15" />
      <div>
        <strong>真实推理运行时未就绪</strong>
        <p>{{ policy.runtime.message }}</p>
      </div>
    </div>

    <p v-if="notice" class="management-notice" role="status">{{ notice }}</p>

    <div v-if="loading" class="state-block" role="status">
      <LoaderCircle :size="18" class="spin" />
      <span>{{ loadingText }}</span>
    </div>

    <div v-else-if="listError && !hasSectionItems" class="state-block error" role="alert">
      <CircleAlert :size="18" />
      <strong>无法读取登记列表</strong>
      <p>{{ listError }}</p>
      <button type="button" class="retry-button" @click="loadAll(true)">重试</button>
    </div>

    <template v-else>
      <p v-if="listError" class="stale-warning" role="alert">
        <CircleAlert :size="13" /><span>刷新失败，当前显示上次结果：{{ listError }}</span>
      </p>

      <section v-if="isModelSection" class="registry-section" aria-labelledby="registered-models-title">
        <div class="registry-head">
          <div class="registry-title">
            <Package :size="15" />
            <h3 id="registered-models-title">模型包</h3>
            <span class="count-pill">{{ models.length }}</span>
          </div>
          <p class="registry-subtitle">登记通过后可按输入契约与数据包配对；模型本身不绑定平台代码。</p>
        </div>

        <PackageUploadCard kind="model" :policy="policy" @uploaded="onUploaded" />

        <div v-if="!models.length" class="empty-registry">
          <p>还没有模型包。</p>
          <small>点击上方“模型注册与上传”，提交符合规范 v{{ policy?.schema_version || '1.0' }} 的 ZIP 包。</small>
        </div>
        <div v-else class="record-list">
          <article
            v-for="item in models"
            :key="item.id"
            class="record-card"
            :class="{ recent: recentId === item.id }"
          >
            <div class="record-head">
              <div class="record-title">
                <strong>{{ item.name }}</strong>
                <span class="version-badge">v{{ item.version }}</span>
              </div>
              <span class="status-pill success"><CircleCheck :size="11" />已登记</span>
            </div>
            <p v-if="item.description" class="record-desc">{{ item.description }}</p>
            <p class="record-id">模型 ID：<code>{{ item.model_id }}</code></p>
            <div class="tag-row">
              <span v-for="task in item.tasks" :key="task.id" class="meta-tag">{{ task.name }}</span>
              <span class="meta-tag schema-tag">输入：{{ item.input_schema }}</span>
            </div>
            <p class="compat-line" :class="{ linked: item.compatible_data.length > 0 }">
              <span class="line-dot" />
              <span v-if="item.compatible_data.length">契约兼容数据包：{{ refsText(item.compatible_data) }}</span>
              <span v-else>暂无兼容数据包</span>
            </p>
            <p class="runtime-line" :class="item.runtime.available ? 'ok' : 'pending'">
              <CircleCheck v-if="item.runtime.available" :size="12" />
              <CircleAlert v-else :size="12" />
              <span>{{ item.runtime.available ? '运行时可用' : '运行时未就绪' }} · {{ item.runtime.type }}{{ item.runtime.adapter ? ` / ${item.runtime.adapter}` : '' }}</span>
            </p>
            <div class="record-actions">
              <button
                type="button"
                class="detail-toggle"
                :aria-expanded="expandedKey === detailKey('model', item.id)"
                @click="toggleDetail('model', item.id)"
              >
                {{ expandedKey === detailKey('model', item.id) ? '收起详情' : '查看详情' }}
                <ChevronUp v-if="expandedKey === detailKey('model', item.id)" :size="13" />
                <ChevronDown v-else :size="13" />
              </button>
              <div class="record-action-buttons">
                <button type="button" class="validate-button" :disabled="!policy?.runtime.available || !item.compatible_data.length" :title="validateHintForModel(item)" @click="emit('verify', { kind: 'model', id: item.id })">去验证</button>
                <button type="button" class="delete-button" :aria-label="`删除模型包 ${item.name} ${item.version}`" :title="`删除模型包（含 ${item.run_count ?? 0} 条运行记录）`" @click="askDelete('model', item)"><Trash2 :size="12" />删除</button>
              </div>
            </div>

            <div v-if="expandedKey === detailKey('model', item.id)" class="record-detail">
              <div v-if="detailLoading === expandedKey" class="detail-state">
                <LoaderCircle :size="14" class="spin" /><span>正在读取模型包详情…</span>
              </div>
              <p v-else-if="detailError" class="detail-error" role="alert"><CircleAlert :size="13" /><span>{{ detailError }}</span></p>
              <template v-else-if="activeModelDetail">
                <h4>版本与文件</h4>
                <dl class="detail-grid">
                  <div><dt>模型 ID</dt><dd><code>{{ activeModelDetail.model_id }}</code> · v{{ activeModelDetail.version }}</dd></div>
                  <div><dt>清单名称</dt><dd>{{ textValue(activeModelDetail.manifest.name) }}</dd></div>
                  <div><dt>运行时</dt><dd>{{ activeModelDetail.runtime.type }}{{ activeModelDetail.runtime.adapter ? ` / ${activeModelDetail.runtime.adapter}` : '' }}</dd></div>
                  <div><dt>运行时状态</dt><dd>{{ activeModelDetail.runtime.available ? '可用' : activeModelDetail.runtime.message }}</dd></div>
                  <div><dt>输入 schema</dt><dd><code>{{ activeModelDetail.input_schema }}</code></dd></div>
                  <div><dt>源文件</dt><dd>{{ activeModelDetail.source_filename }} · {{ formatBytes(activeModelDetail.size_bytes) }}</dd></div>
                  <div><dt>登记时间</dt><dd>{{ formatDate(activeModelDetail.created_at) }}</dd></div>
                  <div><dt>归档 SHA-256</dt><dd><code class="hash" :title="activeModelDetail.archive_sha256">{{ shortHash(activeModelDetail.archive_sha256) }}</code></dd></div>
                </dl>

                <h4>任务</h4>
                <div class="tag-row detail-tags">
                  <span v-for="task in activeModelDetail.tasks" :key="task.id" class="meta-tag">
                    {{ task.name }} <small>{{ task.id }}{{ task.unit ? ` · ${task.unit}` : '' }}</small>
                  </span>
                </div>

                <h4>输入契约</h4>
                <dl class="detail-grid">
                  <div><dt>Schema</dt><dd><code>{{ activeModelDetail.input_schema }}</code></dd></div>
                  <div><dt>实体</dt><dd>{{ entityText(activeModelDetail.input_contract) }}</dd></div>
                  <div><dt>行数约束</dt><dd>{{ activeModelDetail.input_contract.row_count ? `${activeModelDetail.input_contract.row_count} 行` : '未限制' }}</dd></div>
                  <div><dt>所需特征</dt><dd>{{ requiredFeaturesText(activeModelDetail) }}</dd></div>
                  <div><dt>数据集范围</dt><dd>{{ acceptedDatasetsText(activeModelDetail) }}</dd></div>
                  <div><dt>训练数据</dt><dd>{{ trainingDataText(activeModelDetail) }}</dd></div>
                </dl>

                <h4>评估协议</h4>
                <ul class="plain-list">
                  <li v-for="(line, index) in protocolLines(activeModelDetail.evaluation_protocol)" :key="index">{{ line }}</li>
                </ul>

                <h4>契约兼容的数据包</h4>
                <div v-if="activeModelDetail.compatible_data.length" class="linked-list">
                  <span v-for="ref in activeModelDetail.compatible_data" :key="ref.id">
                    {{ ref.name }} <small>v{{ ref.version }} · {{ ref.row_count }} 行</small>
                  </span>
                </div>
                <p v-else class="detail-empty">暂无匹配数据包。契约兼容要求输入 schema、实体、行数与所需特征一致，并满足模型声明的数据集范围。</p>

                <h4 class="with-icon"><ShieldCheck :size="13" />校验结果</h4>
                <ul class="check-list">
                  <li v-for="check in activeModelDetail.validation.checks || []" :key="check.id || check.label">
                    <CircleCheck :size="12" />
                    <span>{{ check.label || check.id }}</span>
                    <small v-if="check.detail">{{ check.detail }}</small>
                  </li>
                </ul>
                <ul v-if="(activeModelDetail.validation.warnings || []).length" class="warning-list">
                  <li v-for="(warning, index) in activeModelDetail.validation.warnings" :key="index">
                    <CircleAlert :size="12" /><span>{{ warning }}</span>
                  </li>
                </ul>

                <details class="manifest-details">
                  <summary>查看原始 manifest.json</summary>
                  <pre>{{ prettyJson(activeModelDetail.manifest) }}</pre>
                </details>
              </template>
            </div>
          </article>
        </div>
      </section>

      <section v-if="!isModelSection" class="registry-section" aria-labelledby="registered-data-title">
        <div class="registry-head">
          <div class="registry-title">
            <Database :size="15" />
            <h3 id="registered-data-title">数据包</h3>
            <span class="count-pill">{{ dataPackages.length }}</span>
          </div>
          <p class="registry-subtitle">数据包提供输入与可选标签；是否支持评估由标签和模型评估协议共同决定。</p>
        </div>

        <PackageUploadCard kind="dataset" :policy="policy" @uploaded="onUploaded" />

        <div v-if="!dataPackages.length" class="empty-registry">
          <p>还没有数据包。</p>
          <small>点击上方“上传数据包”，提交符合规范 v{{ policy?.schema_version || '1.0' }} 的 ZIP 包。</small>
        </div>
        <div v-else class="record-list">
          <article
            v-for="item in dataPackages"
            :key="item.id"
            class="record-card"
            :class="{ recent: recentId === item.id }"
          >
            <div class="record-head">
              <div class="record-title">
                <strong>{{ item.name }}</strong>
                <span class="version-badge">v{{ item.version }}</span>
              </div>
              <span class="status-pill success"><CircleCheck :size="11" />已登记</span>
            </div>
            <p v-if="item.description" class="record-desc">{{ item.description }}</p>
            <p class="record-id">数据集 ID：<code>{{ item.dataset_id }}</code></p>
            <div class="tag-row">
              <span class="meta-tag">{{ item.row_count }} 行</span>
              <span class="meta-tag">{{ item.has_labels ? '含标签' : '无标签 · 仅预测' }}</span>
              <span class="meta-tag">{{ item.has_geometry ? '含空间信息' : '无空间信息' }}</span>
              <span class="meta-tag schema-tag">输入：{{ item.input_schema }}</span>
            </div>
            <p class="compat-line" :class="{ linked: item.compatible_models.length > 0 }">
              <span class="line-dot" />
              <span v-if="item.compatible_models.length">契约兼容模型：{{ refsText(item.compatible_models) }}</span>
              <span v-else>暂无兼容模型</span>
            </p>
            <p class="runtime-line" :class="policy?.runtime.available ? 'ok' : 'pending'">
              <CircleCheck v-if="policy?.runtime.available" :size="12" />
              <CircleAlert v-else :size="12" />
              <span>{{ policy?.runtime.available ? '运行时可进行验证' : '运行时未就绪 · 暂不可运行验证' }}</span>
            </p>
            <div class="record-actions">
              <button
                type="button"
                class="detail-toggle"
                :aria-expanded="expandedKey === detailKey('dataset', item.id)"
                @click="toggleDetail('dataset', item.id)"
              >
                {{ expandedKey === detailKey('dataset', item.id) ? '收起详情' : '查看详情' }}
                <ChevronUp v-if="expandedKey === detailKey('dataset', item.id)" :size="13" />
                <ChevronDown v-else :size="13" />
              </button>
              <div class="record-action-buttons">
                <button type="button" class="validate-button" :disabled="!policy?.runtime.available || !item.compatible_models.length" :title="validateHintForData(item)" @click="emit('verify', { kind: 'dataset', id: item.id })">去验证</button>
                <button type="button" class="delete-button" :aria-label="`删除数据包 ${item.name} ${item.version}`" :title="`删除数据包（含 ${item.run_count ?? 0} 条运行记录）`" @click="askDelete('dataset', item)"><Trash2 :size="12" />删除</button>
              </div>
            </div>

            <div v-if="expandedKey === detailKey('dataset', item.id)" class="record-detail">
              <div v-if="detailLoading === expandedKey" class="detail-state">
                <LoaderCircle :size="14" class="spin" /><span>正在读取数据包详情…</span>
              </div>
              <p v-else-if="detailError" class="detail-error" role="alert"><CircleAlert :size="13" /><span>{{ detailError }}</span></p>
              <template v-else-if="activeDataDetail">
                <h4>版本与文件</h4>
                <dl class="detail-grid">
                  <div><dt>数据集 ID</dt><dd><code>{{ activeDataDetail.dataset_id }}</code> · v{{ activeDataDetail.version }}</dd></div>
                  <div><dt>清单名称</dt><dd>{{ textValue(activeDataDetail.manifest.name) }}</dd></div>
                  <div><dt>输入 schema</dt><dd><code>{{ activeDataDetail.input_schema }}</code></dd></div>
                  <div><dt>行数</dt><dd>{{ activeDataDetail.row_count }} 行</dd></div>
                  <div><dt>源文件</dt><dd>{{ activeDataDetail.source_filename }} · {{ formatBytes(activeDataDetail.size_bytes) }}</dd></div>
                  <div><dt>登记时间</dt><dd>{{ formatDate(activeDataDetail.created_at) }}</dd></div>
                  <div><dt>归档 SHA-256</dt><dd><code class="hash" :title="activeDataDetail.archive_sha256">{{ shortHash(activeDataDetail.archive_sha256) }}</code></dd></div>
                </dl>

                <h4>任务与标签</h4>
                <dl class="detail-grid">
                  <div><dt>任务定义</dt><dd>{{ tasksText(activeDataDetail.tasks) }}</dd></div>
                  <div><dt>标签任务</dt><dd>{{ labelTasksText(activeDataDetail) }}</dd></div>
                  <div><dt>空间信息</dt><dd>{{ spatialText(activeDataDetail) }}</dd></div>
                </dl>

                <h4>输入契约</h4>
                <dl class="detail-grid">
                  <div><dt>Schema</dt><dd><code>{{ activeDataDetail.input_schema }}</code></dd></div>
                  <div><dt>实体</dt><dd>{{ entityText(activeDataDetail.input_contract) }}</dd></div>
                  <div><dt>行数</dt><dd>{{ activeDataDetail.row_count }} 行</dd></div>
                  <div><dt>特征</dt><dd>{{ featureNamesText(activeDataDetail) }}</dd></div>
                  <div><dt>行标识顺序</dt><dd>{{ idOrderText(activeDataDetail) }}</dd></div>
                </dl>

                <h4>契约兼容的模型包</h4>
                <div v-if="activeDataDetail.compatible_models.length" class="linked-list">
                  <span v-for="ref in activeDataDetail.compatible_models" :key="ref.id">
                    {{ ref.name }} <small>v{{ ref.version }}</small>
                  </span>
                </div>
                <p v-else class="detail-empty">暂无匹配模型包。契约兼容要求输入 schema、实体、行数与模型所需特征一致，并满足模型声明的数据集范围。</p>

                <h4 class="with-icon"><ShieldCheck :size="13" />校验结果</h4>
                <ul class="check-list">
                  <li v-for="check in activeDataDetail.validation.checks || []" :key="check.id || check.label">
                    <CircleCheck :size="12" />
                    <span>{{ check.label || check.id }}</span>
                    <small v-if="check.detail">{{ check.detail }}</small>
                  </li>
                </ul>
                <ul v-if="(activeDataDetail.validation.warnings || []).length" class="warning-list">
                  <li v-for="(warning, index) in activeDataDetail.validation.warnings" :key="index">
                    <CircleAlert :size="12" /><span>{{ warning }}</span>
                  </li>
                </ul>

                <details class="manifest-details">
                  <summary>查看原始 manifest.json</summary>
                  <pre>{{ prettyJson(activeDataDetail.manifest) }}</pre>
                </details>
              </template>
            </div>
          </article>
        </div>
      </section>

      <p class="management-footnote">
        <Info :size="13" />
        <span>已登记的版本不可覆盖；更新包内容时请提升 manifest 中的 version 后重新上传。删除模型包或数据包会同时移除其运行记录与结果文件；排队或执行中的运行会阻止删除。平台不执行包内的脚本或依赖，只使用受支持的运行时产物。</span>
      </p>
    </template>

    <ConfirmDialog
      v-if="pendingDelete"
      :title="`删除${pendingDelete.kind === 'model' ? '模型包' : '数据包'}？`"
      :confirm-label="`确认删除${pendingDelete.kind === 'model' ? '模型包' : '数据包'}`"
      :busy="deleteBusy"
      busy-label="正在删除…"
      :error="deleteError"
      @close="closeDeleteDialog"
      @confirm="confirmDelete"
    >
      <p>将删除“{{ pendingDelete.name }}” v{{ pendingDelete.version }} 的登记记录和已存储的包文件，此操作不可恢复。</p>
      <p v-if="pendingDelete.runCount > 0">该包已被 {{ pendingDelete.runCount }} 条运行记录引用；确认后这些运行记录及其结果文件会一并删除。</p>
      <p v-else>当前没有运行记录引用该包。</p>
      <p v-if="pendingDelete.runCount > 0">若有运行正在排队或执行，删除会被拒绝，请等待运行结束后重试。</p>
      <p>删除后如需再次使用，可重新上传同一个 ZIP 包。</p>
    </ConfirmDialog>
  </section>
</template>

<style scoped>
.management-panel { display: flex; flex-direction: column; gap: 12px; color: var(--text, #23384d); }
.management-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 10px; }
.management-head h2 { margin: 0; color: #253d54; font-size: 14px; font-weight: 650; letter-spacing: 0; }
.management-head p { margin: 5px 0 0; color: #6d8195; font-size: 11px; line-height: 1.65; }
.refresh-registry { display: inline-flex; align-items: center; gap: 5px; flex: 0 0 auto; min-height: 28px; padding: 4px 8px; color: #35618f; background: #f5f9fe; border: 1px solid #cbdcef; border-radius: 5px; font-size: 11px; white-space: nowrap; }
.refresh-registry:hover:not(:disabled) { background: #eaf3ff; border-color: #a9c3e3; }
.refresh-registry:disabled { cursor: wait; opacity: .65; }
.runtime-notice { display: flex; align-items: flex-start; gap: 7px; padding: 9px 10px; color: #7f5a1f; background: #fff9ea; border: 1px solid #f0d7a4; border-radius: 6px; font-size: 11px; line-height: 1.6; }
.runtime-notice > svg { flex: 0 0 auto; margin-top: 2px; }
.runtime-notice strong { display: block; margin-bottom: 2px; color: #6c4b17; font-size: 11px; font-weight: 650; }
.runtime-notice p { margin: 0; }
.management-notice { margin: 0; padding: 8px 10px; color: #286a5b; background: #f0faf6; border: 1px solid #c4e4d8; border-radius: 6px; font-size: 11px; line-height: 1.6; overflow-wrap: anywhere; }
.state-block { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 8px; padding: 24px 12px; color: #6b8095; background: #f8fbfe; border: 1px dashed #cfdae7; border-radius: 7px; font-size: 12px; line-height: 1.6; text-align: center; }
.state-block.error { color: #963f35; background: #fff8f6; border-color: #efccc5; }
.state-block strong { font-size: 12px; }
.state-block p { margin: 0; overflow-wrap: anywhere; }
.retry-button { margin-top: 2px; padding: 6px 12px; color: #275b8d; background: #f3f9ff; border: 1px solid #b8d0eb; border-radius: 5px; font-size: 11px; }
.stale-warning { display: flex; align-items: flex-start; gap: 6px; margin: 0; padding: 7px 9px; color: #8e5e1e; background: #fff9ed; border: 1px solid #f0d8aa; border-radius: 5px; font-size: 11px; line-height: 1.55; overflow-wrap: anywhere; }
.stale-warning svg { flex: 0 0 auto; margin-top: 2px; }
.registry-section { min-width: 0; }
.registry-section + .registry-section { padding-top: 14px; margin-top: 2px; border-top: 1px solid #e0e9f1; }
.registry-head { margin-bottom: 10px; }
.registry-title { display: flex; align-items: center; gap: 6px; color: #315775; }
.registry-title h3 { margin: 0; color: #2b455e; font-size: 13px; font-weight: 650; }
.registry-title > svg { color: #467fb2; }
.count-pill { min-width: 18px; padding: 1px 6px; color: #4e6c89; background: #eaf2fa; border-radius: 99px; font-size: 10px; line-height: 1.5; text-align: center; }
.registry-subtitle { margin: 5px 0 0; color: #7a8c9f; font-size: 11px; line-height: 1.55; }
.empty-registry { padding: 14px 10px; color: #657b90; background: #f7fafd; border: 1px dashed #cedbe8; border-radius: 6px; text-align: center; font-size: 12px; line-height: 1.65; }
.empty-registry p { margin: 0 0 3px; color: #4f677e; font-weight: 500; }
.empty-registry small { color: #8394a5; font-size: 10px; line-height: 1.6; }
.record-list { display: grid; gap: 8px; }
.record-card { min-width: 0; padding: 10px; background: #fbfdff; border: 1px solid #dbe6f0; border-radius: 7px; }
.record-card.recent { background: #f7fbff; border-color: #85a9dc; box-shadow: 0 0 0 2px #e8f1ff; }
.record-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
.record-title { display: flex; align-items: baseline; flex-wrap: wrap; gap: 6px; min-width: 0; }
.record-title strong { color: #253f58; font-size: 12px; font-weight: 650; line-height: 1.45; overflow-wrap: anywhere; }
.version-badge { color: #617c98; font-size: 10px; white-space: nowrap; }
.status-pill { display: inline-flex; align-items: center; gap: 3px; flex: 0 0 auto; padding: 2px 6px; border-radius: 99px; font-size: 10px; line-height: 1.5; white-space: nowrap; }
.status-pill.success { color: #277162; background: #eaf8f3; border: 1px solid #c7e7db; }
.record-desc { margin: 6px 0 0; color: #566e84; font-size: 11px; line-height: 1.6; white-space: pre-line; overflow-wrap: anywhere; }
.record-id { margin: 5px 0 0; color: #7b8d9f; font-size: 10px; line-height: 1.5; overflow-wrap: anywhere; }
.record-id code { color: #526b83; font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 10px; }
.tag-row { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 7px; }
.meta-tag { padding: 2px 5px; color: #486580; background: #edf4fa; border-radius: 4px; font-size: 10px; line-height: 1.5; overflow-wrap: anywhere; }
.meta-tag small { color: #7d91a5; font-size: 9px; }
.meta-tag.schema-tag { color: #466b91; background: #eaf2fd; }
.compat-line, .runtime-line { display: flex; align-items: flex-start; gap: 5px; margin: 7px 0 0; color: #7b8c9d; font-size: 10px; line-height: 1.55; overflow-wrap: anywhere; }
.compat-line .line-dot { flex: 0 0 auto; width: 5px; height: 5px; margin-top: 4px; background: #a9b8c7; border-radius: 50%; }
.compat-line.linked { color: #2d6b63; }
.compat-line.linked .line-dot { background: #37a391; }
.runtime-line { align-items: flex-start; color: #876425; }
.runtime-line > svg { flex: 0 0 auto; margin-top: 1px; }
.runtime-line.pending { color: #8a682b; }
.runtime-line.ok { color: #2a7a6c; }
.record-actions { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; margin-top: 9px; padding-top: 8px; border-top: 1px solid #e7eef5; }
.record-action-buttons { display: inline-flex; align-items: center; gap: 6px; flex: 0 0 auto; }
.detail-toggle { display: inline-flex; align-items: center; gap: 4px; padding: 3px 0; color: #2e65a6; background: transparent; border: 0; font-size: 11px; }
.detail-toggle:hover { color: #1d4c87; }
.validate-button { min-height: 26px; padding: 4px 9px; color: #758899; background: #f3f7fb; border: 1px solid #d4e0ec; border-radius: 4px; font-size: 11px; }
.validate-button:disabled { cursor: not-allowed; opacity: .78; }
.delete-button { display: inline-flex; align-items: center; gap: 4px; min-height: 26px; padding: 4px 8px; color: #a33b2e; background: #fff7f5; border: 1px solid #efc9c2; border-radius: 4px; font-size: 11px; white-space: nowrap; }
.delete-button:hover:not(:disabled) { color: #8c2f24; background: #ffefec; border-color: #e3a99f; }
.delete-button:disabled { cursor: not-allowed; opacity: .55; }
.record-detail { margin-top: 9px; padding-top: 9px; border-top: 1px solid #e1ebf3; }
.record-detail h4 { display: flex; align-items: center; gap: 4px; margin: 11px 0 5px; color: #365a79; font-size: 11px; font-weight: 650; }
.record-detail h4:first-child { margin-top: 0; }
.record-detail h4.with-icon svg { color: #4d8f8a; }
.detail-state { display: flex; align-items: center; gap: 6px; color: #73879b; font-size: 11px; padding: 4px 0; }
.detail-error { display: flex; align-items: flex-start; gap: 6px; margin: 0; color: #a53d2f; font-size: 11px; line-height: 1.6; overflow-wrap: anywhere; }
.detail-error svg { flex: 0 0 auto; margin-top: 2px; }
.detail-grid { display: grid; gap: 6px; margin: 0; }
.detail-grid > div { display: grid; grid-template-columns: 76px minmax(0, 1fr); gap: 7px; align-items: start; font-size: 10px; line-height: 1.6; }
.detail-grid dt { color: #8393a4; }
.detail-grid dd { min-width: 0; margin: 0; color: #40596f; overflow-wrap: anywhere; }
.detail-grid code { padding: 1px 3px; color: #49657e; background: #eef4f9; border-radius: 3px; font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 10px; }
.detail-grid code.hash { background: transparent; padding: 0; color: #607a92; }
.plain-list { margin: 0; padding-left: 16px; color: #435e76; font-size: 10px; line-height: 1.7; }
.plain-list li + li { margin-top: 2px; }
.linked-list { display: flex; flex-wrap: wrap; gap: 5px; }
.linked-list span { padding: 3px 6px; color: #2f695e; background: #eff9f5; border: 1px solid #cce7dc; border-radius: 4px; font-size: 10px; line-height: 1.5; overflow-wrap: anywhere; }
.linked-list small { color: #6f938d; font-size: 9px; }
.detail-empty { margin: 0; padding: 7px 8px; color: #788b9d; background: #f7fafd; border-radius: 4px; font-size: 10px; line-height: 1.65; }
.check-list, .warning-list { display: grid; gap: 4px; margin: 0; padding: 0; list-style: none; }
.check-list li, .warning-list li { display: flex; align-items: flex-start; flex-wrap: wrap; gap: 4px; color: #4c687f; font-size: 10px; line-height: 1.6; }
.check-list li > svg { flex: 0 0 auto; margin-top: 2px; color: #3b9a88; }
.check-list li > span { font-weight: 500; }
.check-list li > small { width: 100%; margin-left: 16px; color: #8798a8; font-size: 9px; }
.warning-list { margin-top: 6px; padding: 7px 8px; background: #fffaf0; border: 1px solid #f0debb; border-radius: 4px; }
.warning-list li { color: #866329; }
.warning-list li > svg { flex: 0 0 auto; margin-top: 2px; color: #c0903f; }
.manifest-details { margin-top: 10px; }
.manifest-details summary { cursor: pointer; color: #5e7c98; font-size: 10px; line-height: 1.6; }
.manifest-details summary:hover { color: #2e65a6; }
.manifest-details pre { max-height: 190px; margin: 6px 0 0; padding: 8px; overflow: auto; color: #4d647b; background: #f4f8fc; border: 1px solid #dfe9f2; border-radius: 5px; font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 9px; line-height: 1.55; white-space: pre; }
.management-footnote { display: flex; align-items: flex-start; gap: 6px; margin: 1px 0 0; padding-top: 10px; color: #8697a8; border-top: 1px solid #e3ebf3; font-size: 10px; line-height: 1.65; }
.management-footnote svg { flex: 0 0 auto; margin-top: 1px; }
.spin { animation: spin 1s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .spin { animation: none; } }
</style>
