<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, shallowRef, watch } from 'vue'
import { ArrowLeft, BoxSelect, CloudRain, Download, History, Layers, LocateFixed, Pause, Play, RefreshCw, Waves, X } from '@lucide/vue'
import MapCanvas from '../components/map/MapCanvas.vue'
import BasemapSwitcher from '../components/map/BasemapSwitcher.vue'
import WeatherEffect from '../components/map/WeatherEffect.vue'
import DrainageAssessmentPanel from '../drainage/DrainageAssessmentPanel.vue'

import type { MapController } from '../map/mapController'
import type { GeometryDocument, MapLayer } from '../layers/types'
import { readMapView, type CameraState } from '../map/mapNavigation'
import type { DrainageOverlay } from '../drainage/mapOverlay'
import type { DrainageInput, DrainageModel, DrainageRun, DrainageSummary, SchemeId, DrainagePackage, DrainageRepairAudit, DrainageComparisonOptions, DrainagePlanningOptions, DrainageAssessmentOptions } from '../drainage/types'
import { ApiError } from '../api/api'
import { createDrainageRun, getDrainageModel, getDrainageRun, getDrainageRuns, getDrainagePackages, uploadDrainagePackage } from '../drainage/api'
import { validateDrainageParameters, drainageParameterError, revealDrainageParameter, clearDrainageParameter } from '../drainage/parameterValidation'
import type { DrainageViewMode } from '../drainage/presentationScale'
import { restoreContextBuildings, topicLayerVisible } from '../drainage/sceneContext'
import type { ResultTourState } from '../drainage/resultTourPlayer'

const props = defineProps<{ active: boolean; backend: string; layers: MapLayer[]; initialCamera?: CameraState | null }>()
const controller = shallowRef<MapController>()
const model = shallowRef<DrainageModel>()
const run = shallowRef<DrainageRun>()
const history = ref<DrainageSummary[]>([])
const showHistory = ref(false)
const sidebarOpen = ref(true)
const toolsOpen = ref(false)
const activeTool = ref<'assessment' | 'layers' | 'basemap' | 'legend'>('layers')
const toolTabs = [{ id: 'assessment', label: '全寿命评价' }, { id: 'layers', label: '图层' }, { id: 'basemap', label: '底图' }, { id: 'legend', label: '尺度说明' }] as const
const workspaceElement = ref<HTMLElement>()
const mapElement = ref<HTMLElement>()
const stageElement = ref<HTMLElement>()
const toolbarElement = ref<HTMLElement>()
const replayElement = ref<HTMLElement>()
let panelObserver: ResizeObserver | undefined
let layoutAnimation: number | undefined
let navigationLayout = ''
const comparisonResults = ref<HTMLElement>()
const scenarioFields = ref<HTMLElement>()
const busy = ref(false)
const error = ref('')
const notice = ref('')
const fatal = ref('')
const drawing = ref(false)
const selectedGeometry = shallowRef<GeometryDocument | null>(null)
const contextLayers = ref<MapLayer[]>([])
const scheme = ref<SchemeId>('centralized')
const frameIndex = ref(0)
const playing = ref(false)
const speed = ref(1)
const viewMode = ref<DrainageViewMode>('road-water')
const showStorageColumns = ref(false)
const tourState = shallowRef<ResultTourState>()
const tourStarting = ref(false)
const replayExpanded = ref(false)
const buildingBusy = ref(false)
const topicVisibility = new Map<string, boolean>()
const buildingLayers = computed(() => contextLayers.value.filter(layer => layer.type === '3dtiles'))
const buildingStatus = computed(() => !buildingLayers.value.length ? '建筑未接入'
  : buildingLayers.value.some(layer => layer.status === 'error') ? '建筑加载异常'
    : buildingLayers.value.every(layer => !layer.visible) ? '建筑已隐藏'
      : buildingLayers.value.some(layer => layer.visible && layer.status !== 'ready') ? '建筑加载中' : '建筑已显示')
const input = reactive({ peak_rain_mm_h: 100, rain_duration_min: 60, runoff_coefficient: .75, analysis_years: 80 })
const networkMode = ref(true)
const demonstrationMode = ref('assessment')
const comparisonMode = computed(() => demonstrationMode.value === 'comparison')
const planningMode = computed(() => networkMode.value && ['planning', 'assessment'].includes(demonstrationMode.value))
const assessmentMode = computed(() => networkMode.value && demonstrationMode.value === 'assessment')
const assessmentOptions = reactive<DrainageAssessmentOptions>({ annual_event_count: 12, infiltration_value_cny_m3: 8,
  carbon_value_cny_tonne: 100, pipe_material_kgco2e_equiv_m: 80, pipe_maintenance_kgco2e_equiv_m_year: 1.2,
  outfall_material_kgco2e_each: 3000, outfall_maintenance_kgco2e_each_year: 50,
  lid_material_kgco2e_m2: 20, lid_maintenance_kgco2e_m2_year: .3, transport_construction_fraction: .2,
  end_of_life_fraction: .05, sensitivity_fraction: .2, factor_source: '平台示意因子；非论文清单、实测数据或EPD' })
const carbonFields = [
  { key: 'pipe_material_kgco2e_equiv_m', label: '管材碳因子（kg/等效m）', max: 100000, step: 1 },
  { key: 'pipe_maintenance_kgco2e_equiv_m_year', label: '管线年维护碳（kg/等效m）', max: 10000, step: .1 },
  { key: 'outfall_material_kgco2e_each', label: '排口材料碳（kg/处）', max: 10000000, step: 100 },
  { key: 'outfall_maintenance_kgco2e_each_year', label: '排口年维护碳（kg/处）', max: 1000000, step: 1 },
  { key: 'lid_material_kgco2e_m2', label: 'LID材料碳（kg/m²）', max: 100000, step: 1 },
  { key: 'lid_maintenance_kgco2e_m2_year', label: 'LID年维护碳（kg/m²）', max: 10000, step: .1 },
  { key: 'transport_construction_fraction', label: '运输施工碳/材料碳比例', max: 2, step: .05 },
  { key: 'end_of_life_fraction', label: '拆除碳/材料碳比例', max: 2, step: .05 },
  { key: 'sensitivity_fraction', label: '敏感性扰动比例', max: .8, step: .05 },
] as const
const infrastructure = ref<'GREI' | 'LID-GREI'>('GREI')
const planningOptions = reactive<DrainagePlanningOptions>({ distributed_outlet_count: 3, design_rain_mm_h: 100,
  design_runoff_coefficient: .75, capacity_safety_factor: 1.15, assumed_slope: .003, assumed_manning_n: .013,
  pipe_cost_300_cny_m: 1200, outfall_cost_cny: 180000, maintenance_fraction: .018, discount_rate: .03,
  disposal_fraction: .05, lid_coverage_fraction: .3, lid_storage_mm: 20, lid_infiltration_mm_h: 5, lid_unit_cost_cny_m2: 250 })
const comparisonOptions = reactive<DrainageComparisonOptions>({ storage_depth_mm: 20, distributed_sites_per_component: 3,
  release_fraction: .35, centralized_unit_cost_cny_m3: 1400, distributed_unit_cost_cny_m3: 1900,
  centralized_fixed_cost_cny: 150000, distributed_fixed_cost_cny: 30000 })
const inputSource = ref<'package' | 'layers'>('package')
const packageId = ref('')
const packages = ref<DrainagePackage[]>([])
const selectedPackage = computed(() => packages.value.find(item => item.id === packageId.value))
const planningProfile = computed(() => inputSource.value === 'package' ? selectedPackage.value?.manifest.planning_profile : undefined)
const roadAligned = computed(() => displayedNetwork.value?.planning?.layout_basis === 'package_road_profile')
function selectPackage() {
  wholeNetwork.value = true
  failedPreparation.value = null
  const profile = planningProfile.value
  if (profile) {
    planningOptions.distributed_outlet_count = profile.distributed_outfall_node_ids.length
    notice.value = `已采用图示规划：集中总口 ${profile.central_outfall_node_id}，分散式默认 ${profile.distributed_outfall_node_ids.length} 个水边排口。请计算；位置与流向为规划假设。`
  }
}
const failedPreparation = shallowRef<{ repair: DrainageRepairAudit; unresolved: string[] } | null>(null)
const repairAudit = computed(() => failedPreparation.value?.repair ?? selectedPackage.value?.report.repair)
const auditValue = (value: unknown) => JSON.stringify(value, null, 2)
const pipeToken = ref('')
const nodeToken = ref('')
const flowDirection = ref<'source_order' | 'reverse_order'>('source_order')
const pipeCapacity = ref(.08)
const wholeNetwork = ref(true)
const assetToken = (layer: MapLayer) => layer.asset_id && layer.asset_version ? `${layer.asset_id}/${layer.asset_version}` : ''
const assetRef = (token: string) => { const [asset_id, version] = token.split('/'); return asset_id && version ? { asset_id, version } : null }
let overlay: DrainageOverlay | undefined
let requestAbort: AbortController | undefined
let requestVersion = 0
let animation: number | undefined
let previous = 0
let elapsed = 0
let particleTime = 0
let disposed = false
let loadedContextSignature = ''
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)')
const body = computed<DrainageInput>(() => {
  if (!networkMode.value) return { model_id: 'selected-area-drainage-v2', selection: selectedGeometry.value, ...input }
  const common = { model_id: assessmentMode.value ? 'uploaded-network-assessment-v6' as const : planningMode.value ? 'uploaded-network-planning-v5' as const : comparisonMode.value ? 'uploaded-network-comparison-v4' as const : 'uploaded-network-drainage-v3' as const,
    selection: wholeNetwork.value ? null : selectedGeometry.value, ...input,
    ...(planningMode.value ? { planning_options: { ...planningOptions }, ...(assessmentMode.value ? { assessment_options: { ...assessmentOptions } } : {}) } : comparisonMode.value ? { comparison_options: { ...comparisonOptions } } : {}) }
  return inputSource.value === 'package' ? { ...common, package_id: packageId.value || null, flow_direction: 'source_order' }
    : { ...common, pipe_asset: assetRef(pipeToken.value), node_asset: assetRef(nodeToken.value),
      flow_direction: planningMode.value ? 'source_order' : flowDirection.value, pipe_capacity_m3_s: pipeCapacity.value }
})
const sourceLayers = computed(() => props.layers.filter(layer => !layer.builtin && (layer.map_attached ?? layer.attached)))
const vectorLayers = computed(() => sourceLayers.value.filter(layer => layer.type === 'geojson' && assetToken(layer)))
const contextSignature = computed(() => JSON.stringify(sourceLayers.value.map(layer => [layer.id, layer.url, layer.asset_id, layer.asset_version,
  layer.tiles_revision, layer.map_visible, layer.visible, layer.opacity, layer.tiles_ground_anchor, layer.tiles_height_offset_m])))
const vectorAvailable = !!import.meta.env.VITE_TIANDITU_KEY
const dirty = computed(() => {
  if (!run.value) return false
  const saved = run.value.input
  const extra = saved.model_id === 'uploaded-network-assessment-v6' ? { planning_options: { ...planningOptions, ...saved.planning_options }, assessment_options: { ...assessmentOptions, ...saved.assessment_options } }
    : saved.model_id === 'uploaded-network-planning-v5' ? { planning_options: { ...planningOptions, ...saved.planning_options } }
    : saved.model_id === 'uploaded-network-comparison-v4' ? { comparison_options: saved.comparison_options } : {}
  if ((body.value.model_id.startsWith('uploaded-network') || saved.model_id.startsWith('uploaded-network'))
    && (body.value.package_id || saved.package_id)) return JSON.stringify(body.value) !== JSON.stringify({ model_id: saved.model_id, selection: saved.selection,
      peak_rain_mm_h: saved.peak_rain_mm_h, rain_duration_min: saved.rain_duration_min,
      runoff_coefficient: saved.runoff_coefficient, analysis_years: saved.analysis_years,
      ...extra, package_id: saved.package_id ?? null, flow_direction: saved.flow_direction ?? 'source_order' })
  if (body.value.model_id.startsWith('uploaded-network') || saved.model_id.startsWith('uploaded-network'))
    return JSON.stringify(body.value) !== JSON.stringify({ model_id: saved.model_id, selection: saved.selection,
      peak_rain_mm_h: saved.peak_rain_mm_h, rain_duration_min: saved.rain_duration_min,
      runoff_coefficient: saved.runoff_coefficient, analysis_years: saved.analysis_years,
      ...extra, pipe_asset: saved.pipe_asset ?? null, node_asset: saved.node_asset ?? null,
      flow_direction: saved.flow_direction ?? 'source_order', pipe_capacity_m3_s: saved.pipe_capacity_m3_s ?? .08 })
  return JSON.stringify(body.value) !== JSON.stringify({ model_id: 'selected-area-drainage-v2', selection: saved.selection ?? run.value.model.boundary,
    peak_rain_mm_h: saved.peak_rain_mm_h, rain_duration_min: saved.rain_duration_min,
    runoff_coefficient: saved.runoff_coefficient, analysis_years: saved.analysis_years })
})
const currentScheme = computed(() => {
  const item = dirty.value ? undefined : run.value?.schemes.find(item => item.id === scheme.value)
  return item && run.value?.model.network?.analysis_kind === 'comparison'
    ? { ...item, name: item.id === 'centralized' ? '下游调蓄' : '多点调蓄' } : item
})
const frames = computed(() => currentScheme.value?.frames ?? [])
const frame = computed(() => tourState.value?.running ? tourState.value.frame : frames.value[frameIndex.value])
const minutes = computed(() => (frame.value?.elapsed_s ?? 0) / 60)
const maxMinutes = computed(() => (frames.value.at(-1)?.elapsed_s ?? 0) / 60)
const stormStage = computed(() => !frame.value ? '准备情景' : frame.value.rain_mm_h === 0 ? '雨停 · 排水恢复' : frame.value.rain_mm_h >= (run.value?.input.peak_rain_mm_h ?? 100) * .9 ? '强降雨阶段' : '降雨进行中')
const format = (value = 0, digits = 0) => value.toLocaleString('zh-CN', { maximumFractionDigits: digits, minimumFractionDigits: digits })
const cost = (value = 0) => format(value / 10000, 1)
const date = (value: string) => new Date(value).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
const isComparison = computed(() => !dirty.value && run.value?.model.network?.analysis_kind === 'comparison')
const isPlanning = computed(() => !dirty.value && run.value?.model.network?.analysis_kind === 'planning')
const isNetworkComparison = computed(() => isPlanning.value || isComparison.value)
const visibleSchemes = computed(() => run.value?.schemes.filter(item => !isPlanning.value || item.infrastructure === infrastructure.value)
  .map(item => isComparison.value ? { ...item, name: item.id === 'centralized' ? '下游调蓄' : '多点调蓄' } : item) ?? [])
const chartStorage = (value: import('../drainage/types').DrainageFrame) => isNetworkComparison.value ? value.uncontrolled_storage_m3 ?? 0 : value.storage_m3
const resultMax = computed(() => Math.max(1, ...run.value?.schemes.flatMap(item => item.frames.map(chartStorage)) ?? []))
const curves = computed(() => visibleSchemes.value.map(item => ({ id: item.id, name: item.name,
  points: item.frames.map((value, index) => `${12 + index / Math.max(1, item.frames.length - 1) * 276},${77 - chartStorage(value) / resultMax.value * 61}`).join(' ') })) ?? [])
const displayFrameIndex = computed(() => tourState.value?.running ? tourState.value.frame_index : frameIndex.value)
const graphX = computed(() => 12 + displayFrameIndex.value / Math.max(1, frames.value.length - 1) * 276)
const currentMass = computed(() => currentScheme.value?.metrics)
const canRun = computed(() => (networkMode.value ? !!(inputSource.value === 'package' ? packageId.value : pipeToken.value) && (wholeNetwork.value || !!selectedGeometry.value)
  : !!selectedGeometry.value) && !busy.value && props.backend === 'online')
const displayedNetwork = computed(() => !dirty.value ? run.value?.model.network : undefined)

function toggleTool(tool: typeof activeTool.value) {
  toolsOpen.value = !toolsOpen.value || activeTool.value !== tool
  activeTool.value = tool
  sidebarOpen.value = false
}
function showScenario() { toolsOpen.value = false; sidebarOpen.value = true }
function toggleSidebar() {
  if (sidebarOpen.value || toolsOpen.value) { sidebarOpen.value = false; toolsOpen.value = false }
  else showScenario()
}
function queueLayoutReading() {
  if (layoutAnimation !== undefined) cancelAnimationFrame(layoutAnimation)
  layoutAnimation = requestAnimationFrame(() => {
    layoutAnimation = undefined
    if (!controller.value || !props.active || !mapElement.value || !stageElement.value) return
    // Floating controls reserve camera framing space without shrinking the map canvas.
    const bounds = mapElement.value.getBoundingClientRect(), stage = stageElement.value.getBoundingClientRect()
    const toolbar = toolbarElement.value?.getClientRects().length ? toolbarElement.value.getBoundingClientRect() : undefined
    const replay = replayElement.value?.getClientRects().length ? replayElement.value.getBoundingClientRect() : undefined
    const insets = { left: Math.max(0, stage.left - bounds.left), right: Math.max(0, bounds.right - stage.right),
      top: Math.max(0, stage.top - bounds.top, toolbar ? toolbar.bottom + 8 - bounds.top : 0),
      bottom: Math.max(0, bounds.bottom - stage.bottom, replay ? bounds.bottom - replay.top + 8 : 0) }
    // Keep Cesium's attribution above the playback bar.
    mapElement.value.style.setProperty('--replay-clearance', `${Math.ceil(insets.bottom + 4)}px`)
    stageElement.value.style.setProperty('--toolbar-clearance', `${Math.ceil(insets.top + 4)}px`)
    stageElement.value.style.setProperty('--replay-clearance', `${Math.ceil(insets.bottom + 4)}px`)
    workspaceElement.value?.style.setProperty('--map-toolbar-clearance', `${Math.ceil(insets.top + 4)}px`)
    workspaceElement.value?.style.setProperty('--map-replay-clearance', `${Math.ceil(insets.bottom + 4)}px`)
    const key = JSON.stringify(insets)
    if (key !== navigationLayout && stage.width > 0 && stage.height > 0) {
      navigationLayout = key
      controller.value.setNavigationInsets(insets)
    }
  })
}

function pause() {
  playing.value = false
  if (animation !== undefined) cancelAnimationFrame(animation)
  animation = undefined
  previous = 0
}

function paint() {
  overlay?.update(scheme.value, frame.value, run.value?.catchment_ids)
  overlay?.setActive(props.active && !dirty.value)
  overlay?.animate(particleTime)
}

function advance(time: number) {
  animation = undefined
  if (!playing.value || !props.active) return
  const delta = previous ? Math.min(.2, (time - previous) / 1000) : 0
  previous = time
  elapsed += delta * speed.value
  particleTime += delta
  if (elapsed >= .6) {
    const next = Math.min(frames.value.length - 1, frameIndex.value + Math.floor(elapsed / .6))
    elapsed %= .6
    frameIndex.value = next
    if (next >= frames.value.length - 1) { pause(); return }
  }
  if (!reducedMotion.matches) overlay?.animate(particleTime)
  animation = requestAnimationFrame(advance)
}

function play() {
  overlay?.stopTour('changed')
  if (!frames.value.length || busy.value || dirty.value) return
  if (playing.value) { pause(); return }
  if (frameIndex.value >= frames.value.length - 1) frameIndex.value = 0
  elapsed = 0
  playing.value = true
  animation = requestAnimationFrame(advance)
}

function seek(value: number) { overlay?.stopTour('changed'); pause(); frameIndex.value = value }
async function toggleResultTour() {
  if (tourStarting.value) return
  if (tourState.value?.running) { overlay?.stopTour('stopped'); overlay?.focus(); return }
  if (!overlay || !run.value || busy.value || dirty.value) return
  tourStarting.value = true
  pause()
  controller.value?.cancelAreaSelection()
  drawing.value = false
  controller.value?.setMode(false)
  sidebarOpen.value = false
  toolsOpen.value = false
  replayExpanded.value = false
  viewMode.value = roadAligned.value ? 'road-water' : 'surface'
  showStorageColumns.value = false
  // Let display-mode watchers settle before the tour owns camera and water time.
  await nextTick()
  if (disposed || !props.active || dirty.value || !run.value || !overlay) { tourStarting.value = false; return }
  try {
    const started = overlay.startTour(run.value, scheme.value, state => {
      tourState.value = state
      if (!state.running) {
        frameIndex.value = state.frame_index
        if (state.reason === 'error') error.value = '漫游中断，请确认三维场景已加载后重试。'
      }
    }, reducedMotion.matches)
    if (!started) notice.value = '当前场景无法开始漫游，请确认页面可见并已加载三维结果。'
  } catch (cause) { error.value = cause instanceof Error ? cause.message : '无法生成结果漫游。' }
  finally { tourStarting.value = false }
}
function locateContextLayer(layer: MapLayer) {
  overlay?.stopTour('changed')
  void controller.value?.locate(layer)
}
function selectAssessmentScheme(value: SchemeId) {
  infrastructure.value = value.endsWith('_lid') ? 'LID-GREI' : 'GREI'
  scheme.value = value
}
function focus(topDown = false) {
  overlay?.stopTour('changed')
  controller.value?.setMode(false)
  controller.value?.cancelAreaSelection()
  drawing.value = false
  if (run.value && !dirty.value) overlay?.focus(topDown)
  else if (networkMode.value) {
    const layer = contextLayers.value.find(item => assetToken(item) === pipeToken.value)
    if (layer) void controller.value?.locate(layer)
  }
  else if (contextLayers.value[0]?.status === 'ready') void controller.value?.locate(contextLayers.value[0])
}

function syncContext() {
  const map = controller.value
  if (!map || !props.active) return
  if (loadedContextSignature === contextSignature.value) return
  loadedContextSignature = contextSignature.value
  for (const previousLayer of contextLayers.value) map.remove(previousLayer)
  contextLayers.value = sourceLayers.value.map(layer => ({ ...layer, attached: false, status: 'idle', error: '',
    visible: topicLayerVisible(layer, planningMode.value && isReferenceNetwork(layer), topicVisibility), opacity: layer.map_opacity ?? layer.opacity }))
  for (const layer of contextLayers.value) void map.load(layer).then(() => {
    // The generic layer loader enables newly loaded assets; restore topic visibility.
    const source = sourceLayers.value.find(item => item.id === layer.id)
    if (!contextLayers.value.includes(layer)) return
    layer.visible = topicLayerVisible(source ?? layer, planningMode.value && isReferenceNetwork(layer), topicVisibility)
    map.appearance(layer)
  })
}

function changeContextVisibility(layer: MapLayer) {
  topicVisibility.set(layer.id, layer.visible)
  controller.value?.appearance(layer)
}

async function restoreBuildings() {
  overlay?.stopTour('changed')
  if (!controller.value || buildingBusy.value) return
  if (!buildingLayers.value.length) { notice.value = '请先在地图工作台将三维建筑加入地图。'; return }
  buildingBusy.value = true
  error.value = ''
  for (const layer of buildingLayers.value) topicVisibility.set(layer.id, true)
  try {
    const report = await restoreContextBuildings(controller.value, contextLayers.value)
    if (disposed) return
    if (report.failures.length) error.value = report.failures.join('；')
    else notice.value = '已重新启用' + report.count + '个三维建筑图层，可从图层面板查看加载状态。'
  } catch (cause) { if (!disposed) error.value = cause instanceof Error ? cause.message : '建筑恢复失败' }
  finally { buildingBusy.value = false }
}

function isReferenceNetwork(layer: MapLayer) {
  return layer.type === 'geojson' && (/雨水|排水|检查井|檢查井|人孔|manhole|stormwater|drainage/i.test(layer.name)
    || [pipeToken.value, nodeToken.value].filter(Boolean).includes(assetToken(layer)))
}

function syncReferenceVisibility() {
  for (const layer of contextLayers.value) {
    if (!isReferenceNetwork(layer)) continue
    const source = sourceLayers.value.find(item => item.id === layer.id)
    layer.visible = topicLayerVisible(source ?? layer, planningMode.value, topicVisibility)
    controller.value?.appearance(layer)
  }
}

function restoreContextCamera(value: MapController) {
  let saved: CameraState | undefined
  try { saved = readMapView(window.localStorage)?.camera } catch { /* Storage is optional. */ }
  const camera = props.initialCamera ?? saved
  if (camera) value.setCamera(camera)
  else value.setCamera({ longitude: 113.3225, latitude: 23.1145, height: 1600, heading: 0,
    pitch: -.9, roll: 0, scene_mode: '3d' })
}

async function ready(value: MapController) {
  controller.value = value
  restoreContextCamera(value)
  if (viewMode.value !== 'surface') value.setMode(false)
  syncContext()
  try {
    const display = await value.createDrainageOverlay()
    if (disposed) { display.destroy(); return }
    overlay = display
    overlay.setPresentation({ mode: viewMode.value, columns: showStorageColumns.value })
    navigationLayout = ''
    queueLayoutReading()
    if (run.value) { overlay.load(run.value.model); paint(); if (run.value.model.network) overlay.focus() }
  } catch (cause) { if (!disposed) fatal.value = cause instanceof Error ? cause.message : '演示场景初始化失败' }
}

function applyRun(result: DrainageRun) {
  pause()
  if (viewMode.value === 'road-water' && result.model.network?.planning?.layout_basis !== 'package_road_profile') viewMode.value = 'raised'
  model.value = result.model
  overlay?.load(result.model)
  Object.assign(input, {
    peak_rain_mm_h: result.input.peak_rain_mm_h,
    rain_duration_min: result.input.rain_duration_min,
    runoff_coefficient: result.input.runoff_coefficient,
    analysis_years: result.input.analysis_years,
  })
  networkMode.value = result.input.model_id.startsWith('uploaded-network')
  demonstrationMode.value = result.input.model_id === 'uploaded-network-assessment-v6' ? 'assessment'
    : result.input.model_id === 'uploaded-network-planning-v5' ? 'planning'
    : result.input.model_id === 'uploaded-network-comparison-v4' ? 'comparison' : 'single'
  infrastructure.value = 'GREI'
  if (planningMode.value && result.input.planning_options) Object.assign(planningOptions, result.input.planning_options)
  if (assessmentMode.value && result.input.assessment_options) Object.assign(assessmentOptions, result.input.assessment_options)
  if (comparisonMode.value && result.input.comparison_options) Object.assign(comparisonOptions, result.input.comparison_options)
  if (networkMode.value) {
    packageId.value = result.input.package_id ?? ''
    inputSource.value = packageId.value ? 'package' : 'layers'
    pipeToken.value = result.input.pipe_asset ? `${result.input.pipe_asset.asset_id}/${result.input.pipe_asset.version}` : ''
    nodeToken.value = result.input.node_asset ? `${result.input.node_asset.asset_id}/${result.input.node_asset.version}` : ''
    flowDirection.value = result.input.flow_direction ?? 'source_order'
    pipeCapacity.value = result.input.pipe_capacity_m3_s ?? .08
    wholeNetwork.value = !result.input.selection
  }
  scheme.value = result.schemes[0]!.id
  selectedGeometry.value = result.input.selection ?? result.model.boundary
  run.value = result
  frameIndex.value = Math.max(0, result.schemes[0]!.frames.findIndex(value => value.rain_mm_h >= result.input.peak_rain_mm_h * .99))
  paint()
  if (result.model.network) overlay?.focus()
  if (result.model.network?.analysis_kind)
    void nextTick(() => comparisonResults.value?.scrollIntoView({ block: 'nearest' }))
}

async function calculate(autoplay = true) {
  overlay?.stopTour('changed')
  pause()
  error.value = ''
  notice.value = ''
  const invalid = validateDrainageParameters(scenarioFields.value)
  if (invalid) {
    error.value = invalid.message
    revealDrainageParameter(invalid.field)
    return
  }
  busy.value = true
  const version = ++requestVersion
  requestAbort?.abort()
  requestAbort = new AbortController()
  const submitted = JSON.parse(JSON.stringify(body.value)) as DrainageInput
  try {
    const result = await createDrainageRun(submitted, requestAbort.signal)
    if (version !== requestVersion) return
    applyRun(result)
    history.value = [result, ...history.value.filter(item => item.id !== result.id)].slice(0, 20)
    if (autoplay && props.active) { frameIndex.value = 0; busy.value = false; play() }
  } catch (cause) {
    if (version === requestVersion && !(cause instanceof Error && cause.name === 'AbortError')) {
      const issue = drainageParameterError(cause, scenarioFields.value)
      error.value = issue.message
      busy.value = false
      await nextTick()
      revealDrainageParameter(issue.field)
    }
  } finally { if (version === requestVersion) busy.value = false }
}

async function load() {
  if (busy.value || model.value) return
  busy.value = true
  error.value = ''
  const version = ++requestVersion
  requestAbort = new AbortController()
  try {
    const [value, records, imported] = await Promise.all([getDrainageModel(requestAbort.signal), getDrainageRuns(requestAbort.signal), getDrainagePackages(requestAbort.signal)])
    if (version !== requestVersion) return
    model.value = value
    history.value = records
    packages.value = imported
    packageId.value = imported[0]?.id ?? ''
    const recent = records.find(item => networkMode.value ? item.input.model_id.startsWith('uploaded-network')
      && (packageId.value ? item.input.package_id === packageId.value : inputSource.value === 'layers' && `${item.input.pipe_asset?.asset_id}/${item.input.pipe_asset?.version}` === pipeToken.value)
      : item.input.model_id === 'selected-area-drainage-v2')
    if (recent) {
      const result = await getDrainageRun(recent.id, requestAbort.signal)
      if (version === requestVersion) {
        applyRun(result)
        if (['uploaded-network-drainage-v3', 'uploaded-network-comparison-v4', 'uploaded-network-planning-v5'].includes(result.input.model_id)) {
          demonstrationMode.value = 'assessment'
          input.analysis_years = 80
          notice.value = '原数据包可直接复用；点击「计算并播放」生成四情景全寿命评价。新增环境与收益因子为演示假设，旧记录仍可回放。'
        }
      }
    } else selectPackage()
  } catch (cause) {
    if (version === requestVersion && !(cause instanceof Error && cause.name === 'AbortError')) error.value = cause instanceof Error ? cause.message : '演示数据加载失败'
  } finally { if (version === requestVersion) busy.value = false }
}

async function importPackage(event: Event) {
  const element = event.target as HTMLInputElement
  const file = element.files?.[0]
  if (!file || busy.value) return
  overlay?.stopTour('changed')
  element.value = ''
  if (file.size > 20 * 1024 * 1024) { error.value = '排水数据包不能超过20MiB'; return }
  pause()
  failedPreparation.value = null
  busy.value = true
  error.value = ''
  notice.value = ''
  requestAbort?.abort()
  requestVersion++
  requestAbort = new AbortController()
  try {
    const value = await uploadDrainagePackage(file, requestAbort.signal)
    if (disposed) return
    packages.value = [value, ...packages.value.filter(item => item.id !== value.id)]
    packageId.value = value.id
    inputSource.value = 'package'
    networkMode.value = true
    demonstrationMode.value = 'assessment'
    wholeNetwork.value = true
    notice.value = `校验通过：${value.report.pipe_count}条管线、${value.report.node_count}个节点；有依据的修复${value.report.repair?.changes.length ?? 0}项。点击计算并播放。`
    if (planningProfile.value) selectPackage()
  } catch (cause) {
    if (!disposed) {
      packageId.value = ''
      error.value = cause instanceof Error ? cause.message : '数据包导入失败'
      if (cause instanceof ApiError && cause.detail && typeof cause.detail === 'object' && 'repair' in cause.detail)
        failedPreparation.value = cause.detail as { repair: DrainageRepairAudit; unresolved: string[] }
    }
  }
  finally { if (!disposed) busy.value = false }
}

async function openRun(id: string) {
  if (busy.value) return
  overlay?.stopTour('changed')
  pause()
  busy.value = true
  error.value = ''
  try { applyRun(await getDrainageRun(id)); showHistory.value = false }
  catch (cause) { error.value = cause instanceof Error ? cause.message : '记录读取失败' }
  finally { busy.value = false }
}

function startDrawing() {
  overlay?.stopTour('changed')
  if (!controller.value || busy.value) return
  pause()
  drawing.value = true
  notice.value = networkMode.value ? '拖出矩形，计算与此范围相交的上传管段；管线完整保留。' : '在当前影像上按住鼠标左键拖出矩形，系统将按这个边界生成假设排水方案。'
  controller.value.beginAreaSelection('box', geometry => {
    selectedGeometry.value = geometry
    wholeNetwork.value = false
    drawing.value = false
    notice.value = networkMode.value ? '范围已更新，点击「计算并播放」沿选中的实际管线演绎。' : '选区已更新，点击「计算并播放」生成本片区的假设分区、管线和排口。'
  }, () => { drawing.value = false })
}

function reuseArea() {
  controller.value?.cancelAreaSelection()
  drawing.value = false
  selectedGeometry.value = run.value?.model.boundary ?? null
  wholeNetwork.value = false
  notice.value = run.value ? '已选择上次计算范围。' : '请先在地图上框选演示范围。'
}

watch([frameIndex, scheme], paint)
watch([viewMode, showStorageColumns], () => {
  if (viewMode.value !== 'surface') controller.value?.setMode(false)
  overlay?.setPresentation({ mode: viewMode.value, columns: showStorageColumns.value })
  overlay?.animate(particleTime)
})
watch(infrastructure, value => {
  if (!isPlanning.value) return
  const topology = scheme.value.startsWith('distributed') ? 'distributed' : 'centralized'
  scheme.value = value === 'LID-GREI' ? `${topology}_lid` : topology
})
watch(body, () => { if (dirty.value) { pause(); overlay?.stopTour('changed') }; paint() }, { deep: true })
watch(assessmentMode, value => { if (!value && input.analysis_years > 50) input.analysis_years = 50 })
watch(vectorLayers, layers => {
  if (!pipeToken.value) {
    const pipe = layers.find(layer => /雨水.*(管线|管線|管网|管網)|排水.*管|stormwater.*pipe/i.test(layer.name))
    if (pipe) pipeToken.value = assetToken(pipe)
  }
  if (!nodeToken.value) {
    const node = layers.find(layer => /检查井|檢查井|人孔|人手孔|manhole/i.test(layer.name))
    if (node) nodeToken.value = assetToken(node)
  }
}, { immediate: true })
watch(contextSignature, syncContext)
watch(toolsOpen, open => { if (open) sidebarOpen.value = false })
watch(sidebarOpen, open => { if (open) toolsOpen.value = false })
watch([sidebarOpen, toolsOpen, replayExpanded, () => tourState.value?.running, () => props.active], () => { void nextTick(queueLayoutReading) })
watch(planningMode, syncReferenceVisibility)
watch(() => props.initialCamera, camera => {
  if (camera && props.active) { overlay?.stopTour('changed'); controller.value?.flyToCamera(camera) }
})
watch(() => props.active, active => {
  controller.value?.setActive(active)
  overlay?.setActive(active && !dirty.value)
  if (!active) { overlay?.stopTour('changed'); pause(); controller.value?.cancelAreaSelection(); drawing.value = false }
  else syncContext()
})
onMounted(() => {
  void load()
  panelObserver = new ResizeObserver(queueLayoutReading)
  if (workspaceElement.value) panelObserver.observe(workspaceElement.value)
  if (mapElement.value) panelObserver.observe(mapElement.value)
  if (stageElement.value) panelObserver.observe(stageElement.value)
  if (toolbarElement.value) panelObserver.observe(toolbarElement.value)
  if (replayElement.value) panelObserver.observe(replayElement.value)
  queueLayoutReading()
})
onBeforeUnmount(() => { disposed = true; panelObserver?.disconnect(); if (layoutAnimation !== undefined) cancelAnimationFrame(layoutAnimation); pause(); requestVersion++; requestAbort?.abort(); overlay?.destroy() })
</script>

<template>
  <section ref="workspaceElement" class="drainage-workspace" :class="{ touring: tourState?.running }" aria-label="排水方案比选">
    <div class="drainage-layout" :class="{ 'scenario-collapsed': !sidebarOpen, 'tools-collapsed': !toolsOpen, 'panel-open': sidebarOpen || toolsOpen }">
    <div ref="mapElement" class="drainage-map">
      <MapCanvas @ready="ready" @fatal="fatal = $event" @notice="notice = $event" />
      <div class="storm-effect" :style="{ opacity: frame?.rain_mm_h ? .22 + frame.rain_mm_h / 260 : 0 }"><WeatherEffect :effect="(playing || tourState?.running) && frame?.rain_mm_h ? 'rain' : 'none'" /></div>
    </div>
    <header class="drainage-heading">
      <a href="#/simulation" class="back-topic"><ArrowLeft :size="16" />专题入口</a>
      <span class="topic-divider" />
      <div><h1>城市暴雨 · 排水方案比选</h1><p>{{ networkMode ? assessmentMode ? '论文评价框架 · 四情景 · 环境 / 成本 / 收益' : planningMode ? '论文概念演示 · 单排口 / 多子网外排 · 灰绿对比' : comparisonMode ? '旧版 · 下游/多点调蓄演示' : '源管网 · 单方案输送回放' : '平台影像与三维图层 · 选区排水演示' }}</p></div>
      <span class="demo-label">模拟演示</span>
      <button class="sidebar-layout-toggle" :aria-expanded="sidebarOpen || toolsOpen" @click="toggleSidebar"><ArrowLeft :size="16" :class="{ reversed: !sidebarOpen && !toolsOpen }" />{{ sidebarOpen || toolsOpen ? '收起侧栏' : '展开侧栏' }}</button>
    </header>

    <div ref="toolbarElement" class="workspace-toolbar">
    <nav class="workspace-actions" aria-label="排水工作区面板与地图工具">
      <button :aria-expanded="sidebarOpen" @click="sidebarOpen = !sidebarOpen"><CloudRain :size="15" />降雨情景</button>
      <span class="action-divider" />
      <button v-if="run?.assessment && !dirty" :aria-pressed="toolsOpen && activeTool === 'assessment'" @click="toggleTool('assessment')">全寿命评价</button>
      <button :aria-pressed="toolsOpen && activeTool === 'layers'" @click="toggleTool('layers')"><Layers :size="15" />平台图层 {{ contextLayers.length }}</button>
      <button :aria-pressed="toolsOpen && activeTool === 'basemap'" @click="toggleTool('basemap')">底图</button>
      <button :aria-pressed="toolsOpen && activeTool === 'legend'" @click="toggleTool('legend')">尺度说明</button>
      <span class="action-divider" />
      <button @click="focus()"><LocateFixed :size="15" />定位片区</button>
      <button v-if="displayedNetwork" class="range-check" @click="focus(true)">俯视核对范围</button>
      <button :disabled="!frame || dirty" @click="overlay?.inspect()">近看管网</button>
      <button :disabled="buildingBusy || !buildingLayers.length" @click="restoreBuildings">{{ buildingBusy ? '建筑恢复中…' : '恢复建筑' }}</button>
    </nav>
      <div v-if="error || fatal || notice" class="drainage-feedback" :class="{ failure: error || fatal }" :role="error || fatal ? 'alert' : 'status'"><span>{{ error || fatal || notice }}</span><button v-if="error && !model" @click="load">重试</button><button aria-label="关闭提示" @click="error = ''; notice = ''; fatal = ''"><X :size="16" /></button></div>
    </div>

    <aside v-show="sidebarOpen" class="drainage-sidebar" aria-label="降雨情景与方案结果">
      <button class="sidebar-toggle" :aria-expanded="sidebarOpen" @click="sidebarOpen = !sidebarOpen"><CloudRain :size="18" />{{ sidebarOpen ? '降雨情景' : '展开情景面板' }}<X v-if="sidebarOpen" :size="15" /></button>
      <nav class="scene-tool-tabs sidebar-panel-tabs" aria-label="专题侧栏分类">
        <button aria-pressed="true" @click="showScenario">降雨</button>
        <button v-for="tab in toolTabs" :key="tab.id" :aria-label="tab.label" aria-pressed="false" :disabled="tab.id === 'assessment' && (!run?.assessment || dirty)" @click="toggleTool(tab.id)">{{ tab.id === 'assessment' ? '评价' : tab.id === 'legend' ? '说明' : tab.label }}</button>
      </nav>
      <div v-if="sidebarOpen" class="sidebar-content">
        <section ref="scenarioFields" class="scenario-fields" @input="clearDrainageParameter">
          <label class="network-field">管网来源<select v-model="networkMode" aria-label="管网来源" :disabled="busy"><option :value="true">上传管网 · 几何参考</option><option :value="false">规则生成 · 两套假设方案</option></select></label>
          <div v-if="networkMode" class="network-inputs">
            <label class="network-field">演示方式<select v-model="demonstrationMode" aria-label="管网演示方式" :disabled="busy"><option value="assessment">论文评价框架 · 四情景全寿命评价</option><option value="planning">v5 · 单排口 / 多排口规划</option><option value="single">源管网 · 单方案回放</option><option value="comparison">旧版 · 下游 / 多点调蓄</option></select></label>
            <label class="network-field">数据接入<select v-model="inputSource" aria-label="管网数据接入方式" :disabled="busy"><option value="package">标准数据包 · 一次上传 ZIP</option><option value="layers">兼容已有分文件图层</option></select></label>
            <template v-if="inputSource === 'package'">
              <label class="package-upload">{{ busy ? '正在校验数据…' : '导入排水数据包 ZIP' }}<input aria-label="导入排水数据包" type="file" accept=".zip" :disabled="busy" @change="importPackage" /></label>
              <p class="network-note">一个 ZIP 内包含 manifest.json、pipes.geojson、nodes.geojson、area.geojson。先诊断并按依据修复，原包保留；未解决的问题会说明原因。</p>
              <label class="network-field">已导入数据包<select v-model="packageId" aria-label="选择排水数据包" :disabled="busy" @change="selectPackage"><option value="">请导入数据包</option><option v-for="item in packages" :key="item.id" :value="item.id">{{ item.name }} · {{ item.version }}</option></select></label>
              <p v-if="planningProfile" class="comparison-basis">{{ planningProfile.basis === 'road_aligned_scenario_design' ? '沿道路规划' : '图示规划' }} · 集中总口 {{ planningProfile.central_outfall_node_id }}；分散式 {{ planningProfile.distributed_outfall_node_ids.length }} 个水边候选。采用整区运行，排水流向未实测。</p>
              <div v-if="selectedPackage" class="package-receipt" role="status"><strong>校验通过 · {{ selectedPackage.report.pipe_count }} 条管线</strong><p>{{ selectedPackage.report.node_count }} 个节点 · {{ selectedPackage.report.outfall_count }} 个指定出口</p><p>流向：from_node → to_node（{{ selectedPackage.flow_basis === 'assumed' ? '包内声明为假设' : '来源提供、待校核' }}）</p><p v-for="warning in selectedPackage.report.warnings" :key="warning">{{ warning }}</p><details><summary>来源与参数假设</summary><p>{{ selectedPackage.manifest.source }}</p><p>{{ selectedPackage.manifest.license }}</p><p v-for="assumption in selectedPackage.manifest.assumptions" :key="assumption">{{ assumption }}</p></details><div class="package-downloads"><a :href="`/api/drainage/packages/${selectedPackage.id}/download`">下载原包</a><a :href="`/api/drainage/packages/${selectedPackage.id}/prepared-download`">下载处理后数据包</a></div></div>
              <details v-if="repairAudit" class="repair-audit"><summary>诊断与修复记录 · {{ repairAudit.changes.length }} 项修改</summary><p v-if="!repairAudit.changes.length">没有符合依据规则的修复；数据不被随意改写。</p><article v-for="(change, index) in repairAudit.changes" :key="index"><strong>{{ change.description }}</strong><p>{{ change.file }} · {{ change.object_id }} · {{ change.field }}</p><pre>原值：{{ auditValue(change.before) }}
处理后：{{ auditValue(change.after) }}
依据：{{ auditValue(change.evidence) }}</pre></article><p v-for="(note, index) in repairAudit.notes" :key="index">{{ note.object_id }}：{{ note.reason }}</p><p v-for="reason in failedPreparation?.unresolved ?? []" :key="reason" class="repair-unresolved">尚未解决：{{ reason }}</p></details>
            </template>
            <template v-else>
            <label class="network-field">雨水管线<select v-model="pipeToken" aria-label="雨水管线图层" :disabled="busy"><option value="">请选择已加入地图的线图层</option><option v-if="pipeToken && !vectorLayers.some(layer => assetToken(layer) === pipeToken)" :value="pipeToken">历史管线资产 {{ pipeToken }}</option><option v-for="layer in vectorLayers" :key="layer.id" :value="assetToken(layer)">{{ layer.name }}</option></select></label>
            <label class="network-field">检查井（可选）<select v-model="nodeToken" aria-label="检查井图层" :disabled="busy"><option value="">仅使用管线端点</option><option v-if="nodeToken && !vectorLayers.some(layer => assetToken(layer) === nodeToken)" :value="nodeToken">历史检查井资产 {{ nodeToken }}</option><option v-for="layer in vectorLayers" :key="layer.id" :value="assetToken(layer)">{{ layer.name }}</option></select></label>
            <label v-if="!planningMode" class="network-field">流向设定<select v-model="flowDirection" aria-label="管网流向设定" :disabled="busy"><option value="source_order">按文件折线顺序（假设）</option><option value="reverse_order">反向流动（假设）</option></select></label>
            <label v-if="!planningMode" class="coefficient">单管容量（演示 m³/s）<input v-model.number="pipeCapacity" name="pipe_capacity_m3_s" aria-label="演示单管容量" type="number" min="0.001" max="100" step="0.01" :disabled="busy" /></label>
            <p class="network-note">管线位置来自上传数据。实际上下游、管径单位和高程待核验；不据此计算真实积水深度。</p>
            </template>
            <button class="network-extent" :disabled="busy || !(inputSource === 'package' ? packageId : pipeToken)" @click="wholeNetwork = true; notice = '已选择全部上传管线，点击计算并播放。'">使用全部管线范围</button>
            <div v-if="assessmentMode" class="comparison-config">
              <h2 class="assessment-config-title">全寿命评价参数</h2>
              <p class="network-note">对照论文的环境、成本和水文收益评价链。环境当前为碳足迹筛查；下列数值均为假设，来源和结果随运行保存。</p>
              <div class="numeric-fields"><label>同类事件（次/年）<input v-model.number="assessmentOptions.annual_event_count" name="assessment_options.annual_event_count" aria-label="年同类降雨次数" type="number" min="0" max="365" step="1" :disabled="busy" /></label><label>入渗收益（元/m³）<input v-model.number="assessmentOptions.infiltration_value_cny_m3" name="assessment_options.infiltration_value_cny_m3" aria-label="入渗收益单价" type="number" min="0" max="1000" step="1" :disabled="busy" /></label><label>碳外部费（元/t CO₂e）<input v-model.number="assessmentOptions.carbon_value_cny_tonne" name="assessment_options.carbon_value_cny_tonne" aria-label="碳外部费用单价" type="number" min="0" max="10000" step="10" :disabled="busy" /></label></div>
              <p class="network-note">年次数是独立事件重复的情景假设，非真实年降雨；只计已入渗体积，不把节点暂存或余水计作积涝损失减免。</p>
              <details class="comparison-prices"><summary>生命周期碳因子与来源（演示）</summary><div class="numeric-fields"><label v-for="field in carbonFields" :key="field.key">{{ field.label }}<input v-model.number="assessmentOptions[field.key]" :name="'assessment_options.' + field.key" :aria-label="field.label" type="number" min="0" :max="field.max" :step="field.step" :disabled="busy" /></label></div><label class="network-field">因子来源说明<input v-model="assessmentOptions.factor_source" aria-label="评价因子来源说明" maxlength="500" :disabled="busy" /></label><p class="network-note">碳因子均以CO₂当量计；管线代理量＝管长×(D/0.3)²。评价期内假设设施持续服务、维护恒定，尚未计更换和退化。</p></details>
            </div>
            <div v-if="planningMode" class="comparison-config">
              <p class="network-note">集中式：所有节点汇向1个规划排口。分散式：划分独立子网，各自向边界排口排水。参考管线只作候选走廊，新增连接和流向均为规划假设。</p>
              <div class="numeric-fields"><label>分散式排口数<input v-model.number="planningOptions.distributed_outlet_count" name="planning_options.distributed_outlet_count" aria-label="分散式排口数" type="number" min="2" :max="planningProfile?.distributed_outfall_node_ids.length ?? 12" :disabled="busy" /></label><label>设计雨强（mm/h）<input v-model.number="planningOptions.design_rain_mm_h" name="planning_options.design_rain_mm_h" aria-label="规划设计雨强" aria-describedby="design-rain-help" type="number" min="10" max="300" step="any" :disabled="busy" /></label></div>
              <p id="design-rain-help" class="network-note">设计雨强允许10–300 mm/h，用于选管径；下方峰值雨强允许0–200 mm/h，用于模拟降雨，两者可分别设置。</p>
              <details class="comparison-prices"><summary>灰绿配置与统一设计、费用假设</summary>
                <div class="numeric-fields">
                  <label>LID覆盖比例<input v-model.number="planningOptions.lid_coverage_fraction" name="planning_options.lid_coverage_fraction" aria-label="LID覆盖比例" type="number" min="0" max="1" step="0.05" :disabled="busy" /></label>
                  <label>LID蓄存（mm）<input v-model.number="planningOptions.lid_storage_mm" name="planning_options.lid_storage_mm" aria-label="LID蓄存深度" type="number" min="0" max="100" :disabled="busy" /></label>
                  <label>LID入渗（mm/h）<input v-model.number="planningOptions.lid_infiltration_mm_h" name="planning_options.lid_infiltration_mm_h" aria-label="LID入渗速率" type="number" min="0" max="100" :disabled="busy" /></label>
                  <label>设计径流系数<input v-model.number="planningOptions.design_runoff_coefficient" name="planning_options.design_runoff_coefficient" aria-label="规划径流系数" type="number" min="0.1" max="1" step="0.05" :disabled="busy" /></label>
                  <label>容量安全系数<input v-model.number="planningOptions.capacity_safety_factor" name="planning_options.capacity_safety_factor" aria-label="容量安全系数" type="number" min="1" max="2" step="0.05" :disabled="busy" /></label>
                  <label>假设坡度（m/m）<input v-model.number="planningOptions.assumed_slope" name="planning_options.assumed_slope" aria-label="假设管坡" type="number" min="0.0001" max="0.1" step="0.001" :disabled="busy" /></label>
                  <label>Manning糙率<input v-model.number="planningOptions.assumed_manning_n" name="planning_options.assumed_manning_n" aria-label="假设糙率" type="number" min="0.005" max="0.1" step="0.001" :disabled="busy" /></label>
                  <label>300mm管基价（元/m）<input v-model.number="planningOptions.pipe_cost_300_cny_m" name="planning_options.pipe_cost_300_cny_m" aria-label="规划管基价" type="number" min="0" max="100000" :disabled="busy" /></label>
                  <label>每处排口建设（元）<input v-model.number="planningOptions.outfall_cost_cny" name="planning_options.outfall_cost_cny" aria-label="规划排口单价" type="number" min="0" max="10000000" :disabled="busy" /></label>
                  <label>LID建设（元/m²）<input v-model.number="planningOptions.lid_unit_cost_cny_m2" name="planning_options.lid_unit_cost_cny_m2" aria-label="LID建设单价" type="number" min="0" max="10000" :disabled="busy" /></label>
                  <label>年维护比例<input v-model.number="planningOptions.maintenance_fraction" name="planning_options.maintenance_fraction" aria-label="年维护比例" type="number" min="0" max="0.2" step="0.001" :disabled="busy" /></label>
                  <label>年折现率<input v-model.number="planningOptions.discount_rate" name="planning_options.discount_rate" aria-label="年折现率" type="number" min="0" max="0.2" step="0.01" :disabled="busy" /></label>
                  <label>期末拆除比例<input v-model.number="planningOptions.disposal_fraction" name="planning_options.disposal_fraction" aria-label="期末拆除比例" type="number" min="0" max="1" step="0.01" :disabled="busy" /></label>
                </div>
                <p class="network-note">设计雨强用于统一选管径；下方峰值雨强用于测试同一设计。GREI为灰色管网，LID-GREI增加同覆盖率的源头蓄存与入渗；未复现论文具体布网算法和环境LCA。</p>
              </details>
            </div>
            <div v-if="comparisonMode" class="comparison-config">
              <div class="numeric-fields"><label>等效调蓄深度（mm）<input v-model.number="comparisonOptions.storage_depth_mm" name="comparison_options.storage_depth_mm" aria-label="等效调蓄深度" type="number" min="0" max="100" step="5" :disabled="busy" /></label><label>每片区分散布点<input v-model.number="comparisonOptions.distributed_sites_per_component" name="comparison_options.distributed_sites_per_component" aria-label="每片区分散布点" type="number" min="1" max="6" step="1" :disabled="busy" /></label></div>
              <label class="coefficient">总释放预算比例<input v-model.number="comparisonOptions.release_fraction" name="comparison_options.release_fraction" aria-label="调蓄释放比例" type="number" min="0" max="1" step="0.05" :disabled="busy" /></label>
              <p class="network-note">两套共用管线、方向和排口，采用相同总调蓄量及释放预算。集中布在各连通片区下游，分散布在内部节点；新增调蓄设施为假设。</p>
              <details class="comparison-prices"><summary>演示费用参数</summary><div class="numeric-fields"><label>集中单价（元/m³）<input v-model.number="comparisonOptions.centralized_unit_cost_cny_m3" name="comparison_options.centralized_unit_cost_cny_m3" aria-label="集中调蓄单价" type="number" min="0" max="100000" :disabled="busy" /></label><label>分散单价（元/m³）<input v-model.number="comparisonOptions.distributed_unit_cost_cny_m3" name="comparison_options.distributed_unit_cost_cny_m3" aria-label="分散调蓄单价" type="number" min="0" max="100000" :disabled="busy" /></label><label>集中每处固定费（元）<input v-model.number="comparisonOptions.centralized_fixed_cost_cny" name="comparison_options.centralized_fixed_cost_cny" aria-label="集中设施固定费" type="number" min="0" max="10000000" :disabled="busy" /></label><label>分散每处固定费（元）<input v-model.number="comparisonOptions.distributed_fixed_cost_cny" name="comparison_options.distributed_fixed_cost_cny" aria-label="分散设施固定费" type="number" min="0" max="10000000" :disabled="busy" /></label></div></details>
            </div>
          </div>
          <div class="section-title"><h2>在真实场景上选择范围</h2><span>{{ networkMode && wholeNetwork ? '全部管线' : selectedGeometry ? '已框选' : '等待框选' }}</span></div>
          <div class="scope-actions"><button :disabled="busy || !controller" :class="{ selected: drawing }" @click="startDrawing"><BoxSelect :size="15" />{{ drawing ? '正在框选…' : '地图框选' }}</button><button :disabled="busy || !run" @click="reuseArea">上次范围</button></div>
          <p v-if="networkMode && wholeNetwork" class="area-reading">范围：全部上传管线（也可重新框选小区域）</p>
          <p v-if="displayedNetwork" class="network-summary" role="status">参考 {{ displayedNetwork.pipe_count }} 条管段 · {{ displayedNetwork.node_count }} 个节点<br />流向：{{ isPlanning ? '按规划排口重新组织（假设）' : displayedNetwork.package_id ? '包内 from_node → to_node' : displayedNetwork.direction === 'reverse_order' ? '反向（假设）' : '文件顺序（假设）' }}</p>
          <p v-else-if="run && !dirty" class="area-reading">选区 {{ format(run.area_m2 / 10000, 1) }} 公顷 · {{ run.catchment_ids.length }} 个假设分区</p>
          <p v-else-if="!run" class="area-reading">沿用地图工作台的图层，在任意街区框选后开始演示。</p>
          <label class="rain-slider" for="rain-peak"><span>峰值雨强 <strong>{{ input.peak_rain_mm_h }}<small> mm/h</small></strong></span><input id="rain-peak" v-model.number="input.peak_rain_mm_h" name="peak_rain_mm_h" type="range" min="0" max="200" step="10" :disabled="busy" /></label>
          <div class="numeric-fields"><label for="rain-duration">降雨时长<select id="rain-duration" v-model.number="input.rain_duration_min" name="rain_duration_min" :disabled="busy"><option :value="30">30 分钟</option><option :value="60">60 分钟</option><option :value="90">90 分钟</option><option :value="120">120 分钟</option></select></label><label for="analysis-years">评价年限<select id="analysis-years" v-model.number="input.analysis_years" name="analysis_years" :disabled="busy"><option :value="10">10 年</option><option :value="20">20 年</option><option :value="30">30 年</option><option :value="50">50 年</option><option v-if="assessmentMode" :value="80">80 年</option><option v-if="assessmentMode" :value="100">100 年</option></select></label></div>
          <label class="coefficient" for="runoff-coefficient">径流系数<input id="runoff-coefficient" v-model.number="input.runoff_coefficient" name="runoff_coefficient" type="number" min="0.1" max="1" step="0.05" :disabled="busy" /></label>
          <button class="calculate-button" :disabled="!canRun" @click="calculate()"><RefreshCw v-if="busy" :size="17" class="spin" /><Play v-else :size="17" />{{ busy ? '正在计算…' : '计算并播放' }}</button>
          <p v-if="dirty" class="changed-message" role="status">参数已修改，请重新计算。</p>
        </section>

        <section v-if="run && !dirty" ref="comparisonResults" class="comparison-results">
          <div class="section-title"><h2>{{ isPlanning ? '单排口 / 多子网外排' : isComparison ? '旧版 · 两种调蓄布点' : displayedNetwork ? '上传管网 · 输送演示' : '同场降雨 · 两套方案' }}</h2><span>本次计算结果</span></div>
          <div v-if="isPlanning" class="infrastructure-switch" role="group" aria-label="选择灰绿配置"><button :aria-pressed="infrastructure === 'GREI'" @click="infrastructure = 'GREI'">GREI · 灰色管网</button><button :aria-pressed="infrastructure === 'LID-GREI'" @click="infrastructure = 'LID-GREI'">LID-GREI · 灰绿结合</button></div>
          <p v-if="isPlanning" class="comparison-basis">同场降雨 · 同一设计标准 · {{ infrastructure }}<br /><template v-if="roadAligned">沿OSM道路完整折线布设；岸边短连接以紫色虚线单列。源步道仅用于接入水边口，集中式粗线为偏好主干，分散子网分色。道路不是已测排水管。</template><template v-else-if="displayedNetwork?.planning?.layout_basis === 'package_image_profile'">图示设计的水边排口与走廊；集中式粗线表示偏好主干，分散子网分色，绿色点为LID代表位置。</template><template v-else>规划连接以紫色虚线显示；分散子网分色，绿色点为LID代表位置。</template>参考雨水/检查井图层默认隐藏，可从「平台图层」叠加。</p>
          <p v-if="isComparison" class="comparison-basis">{{ displayedNetwork?.component_count }} 个连通片区 · 每套调蓄总量 {{ format(displayedNetwork?.comparison?.equal_storage_budget_m3) }} m³ · 原排口共用</p>
          <div class="comparison-options" :class="{ single: !!displayedNetwork && !isNetworkComparison }" role="group" aria-label="选择排水方案">
            <button v-for="item in visibleSchemes" :key="item.id" :aria-pressed="scheme === item.id" :class="[item.topology ?? item.id, { active: scheme === item.id }]" @click="scheme = item.id">
              <span class="scheme-top"><i /><strong>{{ item.name }}</strong><small>{{ isPlanning ? `${item.outlets.length} 个规划排口` : isComparison ? `${item.facilities?.length ?? 0} 处调蓄` : `${item.outlets.length} 个${displayedNetwork ? '拓扑末端' : '排口'}` }}</small></span>
              <span v-if="displayedNetwork && !isNetworkComparison" class="scheme-cost">{{ format(item.pipes.reduce((sum, pipe) => sum + pipe.length_m, 0)) }}<small> 米参考管长</small></span>
              <span v-else class="scheme-cost">{{ cost(item.metrics.lifecycle_cost_cny) }}<small> 万元</small></span>
              <span v-if="isPlanning" class="scheme-depth">规划 {{ format(item.metrics.planned_pipe_length_m) }} m · 新连管 {{ item.metrics.proposed_connector_count }} 条</span>
              <span v-if="isNetworkComparison" class="scheme-depth">节点暂存峰值 {{ format(item.metrics.max_uncontrolled_storage_m3) }} m³</span>
              <span v-else-if="displayedNetwork" class="scheme-depth">最大节点暂存 {{ format(item.metrics.max_storage_m3) }} m³（演示）</span>
              <span v-else class="scheme-depth">最大示意水深 {{ format(item.metrics.max_ponding_depth_m * 100, 1) }} cm</span>
              <span v-if="isNetworkComparison" class="scheme-depth">超出演示容量 {{ format(item.metrics.over_capacity_minutes) }} 分钟</span>
              <span v-if="isPlanning" class="scheme-depth">累计入渗 {{ format(item.metrics.infiltrated_volume_m3) }} m³</span>
              <span v-if="isPlanning && item.metrics.undersized_element_count" class="scheme-depth">{{ item.metrics.undersized_element_count }} 处超过最大演示管径能力</span>
            </button>
          </div>
          <div class="storage-graph" :aria-label="displayedNetwork ? '管网节点暂存水量曲线' : '两种方案的暂存水量曲线'">
            <div class="graph-heading"><span>{{ isNetworkComparison ? '节点待排水量' : '暂存水量' }} <small>m³</small></span><span>{{ format(resultMax) }}</span></div>
            <svg viewBox="0 0 300 90" role="img" :aria-label="displayedNetwork ? '管网节点暂存水量随时间变化，竖线为当前时刻' : '集中式和分散式暂存水量随时间变化，竖线为当前时刻'">
              <line x1="12" y1="77" x2="288" y2="77" stroke="#cbd5e1" />
              <line x1="12" y1="16" x2="288" y2="16" stroke="#e2e8f0" stroke-dasharray="3 4" />
              <polyline v-for="curve in curves" :key="curve.id" :points="curve.points" fill="none" :stroke="curve.id.startsWith('centralized') ? '#c26714' : '#2563eb'" stroke-width="2" />
              <line :x1="graphX" y1="12" :x2="graphX" y2="82" stroke="#64748b" stroke-width="1" />
            </svg>
            <div class="graph-foot"><span>5 min</span><span>{{ maxMinutes }} min</span></div>
          </div>
          <p class="recommendation"><Waves :size="17" /><span>{{ run.recommendation.text }}<small>{{ run.recommendation.rule }}</small></span></p>
          <details class="cost-details"><summary>计算依据与费用明细</summary><p>{{ run.model.source }}。</p><p>{{ run.model.assumptions.method }}。</p><p>{{ run.model.assumptions.cost_basis }}。</p><p v-if="isComparison">{{ displayedNetwork?.comparison?.placement_note }}。现状管线保持原走向，调蓄点为方案假设；节点待排量不等于地表积水深度。</p><template v-if="isPlanning"><p><a :href="displayedNetwork?.planning?.reference_doi" target="_blank" rel="noreferrer">2023年论文概念来源</a> · 仅依据公开摘要及引言；布网算法和参数为演示设计，未进行环境LCA。</p><p>{{ displayedNetwork?.planning?.network_generation }}</p><p>{{ displayedNetwork?.planning?.sizing }}</p><p>管线建设 {{ cost(currentMass?.pipe_construction_cny) }} 万元 · 排口建设 {{ cost(currentMass?.outfall_construction_cny) }} 万元 · LID建设 {{ cost(currentMass?.lid_construction_cny) }} 万元。</p><p>期末拆除费现值 {{ cost(currentMass?.disposal_npv_cny) }} 万元 · 累计外排 {{ format(currentMass?.outflow_volume_m3) }} m³ · 累计入渗 {{ format(currentMass?.infiltrated_volume_m3) }} m³ · 末时剩余 {{ format(currentMass?.end_storage_m3) }} m³。</p></template><p v-if="!displayedNetwork">地图水面高度放大 12 倍，仅用于查看演绎。</p><p>当前方案建设估算 {{ cost(currentMass?.construction_cny) }} 万元，维护费现值 {{ cost(currentMass?.maintenance_npv_cny) }} 万元。</p><p>模型 {{ run.model_version }} · 水量平衡误差 {{ format(Math.abs(currentMass?.mass_balance_error_m3 ?? 0), 6) }} m³。</p></details>
        </section>
        <div class="history-actions"><button :disabled="busy" @click="showHistory = !showHistory"><History :size="15" />运行记录 {{ history.length }}</button><a v-if="run" :href="`/api/drainage/runs/${run.id}/download`" download><Download :size="15" />导出结果</a></div>
        <div v-if="showHistory" class="run-history"><button v-for="item in history" :key="item.id" :disabled="busy" @click="openRun(item.id)"><span>{{ date(item.created_at) }} · {{ item.input.peak_rain_mm_h }} mm/h</span><small>{{ item.input.model_id.endsWith('v6') ? '四情景全寿命评价' : item.input.model_id.endsWith('v5') ? '论文概念规划' : item.input.model_id.endsWith('v4') ? '旧版调蓄布点' : '输送演示' }} · {{ format(item.area_m2 / 10000, 1) }} 公顷 · {{ item.input.rain_duration_min }} 分钟</small></button><p v-if="!history.length">暂无运行记录</p></div>
      </div>
    </aside>

    <div ref="stageElement" class="map-stage" aria-label="地图可视区域">
      <div class="scene-status"><span class="live-dot" /><div><span>{{ stormStage }}</span><strong>{{ format(frame?.rain_mm_h) }}<small> mm/h</small></strong></div></div>

    </div>

    <aside v-show="toolsOpen" class="scene-tools" aria-label="场景详情工具栏">
      <header class="scene-tools-heading"><div><span>场景详情</span><strong>{{ toolTabs.find(tab => tab.id === activeTool)?.label }}</strong></div><button aria-label="收起场景详情" @click="toolsOpen = false"><X :size="17" /></button></header>
      <nav class="scene-tool-tabs sidebar-panel-tabs" aria-label="专题侧栏分类"><button aria-pressed="false" @click="showScenario">降雨</button><button v-for="tab in toolTabs" :key="tab.id" :aria-label="tab.label" :aria-pressed="activeTool === tab.id" :disabled="tab.id === 'assessment' && (!run?.assessment || dirty)" @click="activeTool = tab.id">{{ tab.id === 'assessment' ? '评价' : tab.id === 'legend' ? '说明' : tab.label }}</button></nav>
      <div class="scene-tools-body">
        <DrainageAssessmentPanel v-if="run?.assessment && !dirty" v-show="activeTool === 'assessment'" :run="run" :selected="scheme" docked @select="selectAssessmentScheme" @close="toolsOpen = false" />
        <p v-else-if="activeTool === 'assessment'" class="tool-description">请完成当前参数的四情景分析后查看评价。</p>
        <section v-show="activeTool === 'layers'" aria-label="平台图层列表"><p class="tool-description">与地图工作台同步。显隐和定位只影响场景显示。</p><div class="context-list"><p v-if="!contextLayers.length">在地图工作台将数据「加入地图」后，这里同步显示。</p><div v-for="layer in contextLayers" :key="layer.id"><label><input v-model="layer.visible" type="checkbox" @change="changeContextVisibility(layer)" />{{ layer.name }}</label><span>{{ layer.status === 'error' ? layer.error : layer.status === 'ready' ? '已加载' : '加载中…' }}</span><button v-if="layer.status === 'ready'" @click="locateContextLayer(layer)">定位</button></div></div></section>
        <section v-show="activeTool === 'basemap'" aria-label="底图设置"><p class="tool-description">选择底图与道路、地名注记。选项在工具栏内展开。</p><BasemapSwitcher v-if="controller" :controller="controller" :vector-available="vectorAvailable" docked /></section>
      <div v-show="activeTool === 'legend'" class="tool-help">
        <p>道路淹水仅沿包内已声明的地面道路走廊显示，假设接岸连接与步道不铺水。相邻节点待排体积均值映射为固定展示强度，水面随时间扩大或收缩；雨停后仍有待排时保留水面。宽12–32m、抬升0.08–0.8m均为五档视觉假设，未使用DEM或道路高程，不是地表积水求解。水波纹不代表真实流速。</p>
        <p>白色粒子沿原折线与规划方向移动，流量为零时隐藏；橙色管段表示超出演示容量，紫色虚线仍表示假设连接。四种视图共用同一结果与时间。“恢复建筑”重新加载已接入的模型并切回3D，不生成替代房屋。</p>
        <p>水柱最多显示待排量最大的32个节点，仅前三处标注m³。固定柱高编码＝4×体积立方根，上限100m；蓝色为待排，橙色表示节点超容量。绿色柱表示设施蓄存比例。</p>
        <p>管道显示直径放大6倍并限制显示尺寸；地下18m、地上6m为视觉分层，不是管底高程或设计坡度。使用已加载地形高度，未取得时按椭球面0m示意。水平路线、原始数据与计算参数不随视图改变。</p>
      </div>
      </div>
    </aside>

    <section ref="replayElement" class="replay-dock" :class="{ 'readings-expanded': replayExpanded }" aria-label="排水过程回放">
      <div class="spatial-toolbar" role="group" aria-label="排水三维视图">
        <span class="spatial-title">三维演绎</span>
        <div class="spatial-modes">
          <button :disabled="!roadAligned" :aria-pressed="viewMode === 'road-water'" @click="viewMode = 'road-water'">道路淹水</button>
          <button :aria-pressed="viewMode === 'surface'" @click="viewMode = 'surface'">地表流线</button>
          <button :aria-pressed="viewMode === 'raised'" @click="viewMode = 'raised'">立体管网</button>
          <button :aria-pressed="viewMode === 'underground'" @click="viewMode = 'underground'">地下透视</button>
        </div>
        <label class="compact-view-select">视图<select v-model="viewMode" aria-label="排水显示模式"><option value="road-water" :disabled="!roadAligned">道路淹水</option><option value="surface">地表流线</option><option value="raised">立体管网</option><option value="underground">地下透视</option></select></label>
        <label><input v-model="showStorageColumns" type="checkbox" :disabled="viewMode === 'surface'" />待排水柱</label>
        <button class="result-tour-button" :class="{ running: tourState?.running }" :disabled="!frame || dirty || busy || tourStarting || !controller" :aria-pressed="!!tourState?.running" @click="toggleResultTour">{{ tourState?.running ? '退出漫游' : '一键漫游' }}</button>
        <button :aria-expanded="replayExpanded" @click="replayExpanded = !replayExpanded">{{ replayExpanded ? '收起读数' : '展开读数' }}</button>
      </div>
      <div v-show="replayExpanded" class="replay-readings"><div><span>当前方案{{ isPlanning ? ` · ${infrastructure}` : '' }}</span><strong>{{ currentScheme?.name ?? '准备中' }}</strong></div><div><span>当前外排</span><strong>{{ format(frame?.outflow_m3_s, 2) }}<small> m³/s</small></strong></div><div><span>{{ isNetworkComparison ? '当前节点待排' : '当前暂存' }}</span><strong>{{ format(isNetworkComparison ? frame?.uncontrolled_storage_m3 : frame?.storage_m3) }}<small> m³</small></strong></div><div><span>{{ isPlanning ? 'LID蓄存 / 本步入渗' : isComparison ? '当前设施调蓄' : '雨停后继续排水' }}</span><strong>{{ isPlanning ? `${format(frame?.facility_storage_m3)} / ${format(frame?.infiltration_m3)}` : isComparison ? format(frame?.facility_storage_m3) : '120' }}<small> {{ isNetworkComparison ? 'm³' : '分钟' }}</small></strong></div></div>
      <div class="replay-details">
      <div v-if="tourState?.running" class="result-tour-status">
        <div class="result-tour-stage"><strong>{{ tourState.stage }}</strong><span>{{ Math.floor(tourState.seconds) }} / {{ tourState.duration }} s</span></div>
        <div class="result-tour-location"><span>{{ tourState.hotspot.name }}</span><small>模拟 {{ format(minutes, 1) }} min · {{ tourState.hotspot.basis === 'flow' ? '按管内流量选择' : tourState.hotspot.basis === 'dry' ? '未出现明显待排' : `热点参考待排 ${format(tourState.local_m3)} m³` }}</small></div>
        <p>{{ tourState.caption }}<span>拖动地图、滚轮或 Esc 可接管 · 水面为模拟示意</span></p>
        <progress :value="tourState.seconds" :max="tourState.duration" aria-label="漫游进度" />
      </div>
      <div v-else-if="tourState?.reason === 'completed'" class="result-tour-completed" role="status">漫游已结束，停在末时刻总览。<button aria-label="关闭漫游提示" @click="tourState = undefined">×</button></div>
      <p v-if="viewMode !== 'surface'" class="spatial-note"><span class="building-state">{{ buildingStatus }}</span> · {{ viewMode === 'road-water' ? '道路水面示意，非实测水深' : viewMode === 'underground' ? '地下透视示意' : '立体管网示意' }}<template v-if="showStorageColumns"> · 水柱＝待排体积</template></p>

      <div v-show="replayExpanded" class="replay-caption"><span><i class="legend-flow" />{{ isPlanning ? '规划流向 · 子网分色' : displayedNetwork ? '源管线上的设定流向' : '假设排水流向' }} <template v-if="isPlanning"><i class="legend-connector" />假设连管 <i class="legend-lid" />LID示意</template><template v-else><i v-if="isComparison" class="legend-facility" /><i v-else class="legend-water" />{{ isComparison ? '方案调蓄点' : displayedNetwork ? '管网端点' : '示意积存' }}</template> <i class="legend-excess" />超出容量</span><span>{{ isPlanning ? '单排口 / 多子网外排 · 规划假设 · 5 分钟步长' : isComparison ? '共用源管网 · 设施与费用为假设 · 5 分钟步长' : networkMode ? '真实管线几何 · 假设方向与容量 · 5 分钟步长' : '真实地图背景 · 假设管网与费用 · 5 分钟步长' }}</span></div>
      </div>
      <div class="replay-controls"><button class="play-control" :disabled="!frame || busy || dirty" :aria-label="playing ? '暂停演绎' : '播放演绎'" @click="play"><Pause v-if="playing" :size="19" /><Play v-else :size="19" /></button><span class="time-reading">{{ format(minutes, 1) }}<small> / {{ maxMinutes }} min</small></span><input aria-label="仿真进度" type="range" min="0" :max="Math.max(0, frames.length - 1)" :value="displayFrameIndex" :disabled="!frame || busy" @input="seek(Number(($event.target as HTMLInputElement).value))" /><select v-model.number="speed" aria-label="播放速度"><option :value="1">1×</option><option :value="2">2×</option><option :value="4">4×</option></select></div>
    </section>
    </div>
  </section>
</template>

<style scoped src="../drainage/drainage.css"></style>




