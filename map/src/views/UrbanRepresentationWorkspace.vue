<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { ArrowLeft, Building2, Info, RefreshCw } from '@lucide/vue'
import MapCanvas from '../components/map/MapCanvas.vue'
import BasemapSwitcher from '../components/map/BasemapSwitcher.vue'
import ManagementPanel from '../components/representation/ManagementPanel.vue'
import RepresentationValidationPanel from '../components/representation/RepresentationValidationPanel.vue'
import UrbanErrorMiniMap from '../components/representation/UrbanErrorMiniMap.vue'
import type { MapController } from '../map/mapController'
import { mapLayer, type MapLayer } from '../layers/types'
import { getLayerCatalog } from '../api/api'
import type { RepresentationGridMapState } from '../api/urbanRepresentation'
import { defaultCampus } from '../map/campuses'

type SidebarTab = 'management' | 'package' | 'validation' | 'layers' | 'basemap'

const activeTab = ref<SidebarTab>('management')
const sidebarOpen = ref(true)
const controller = shallowRef<MapController>()
const notice = ref('')
const fatal = ref('')
const vectorAvailable = !!import.meta.env.VITE_TIANDITU_KEY
const mapLayers = ref<MapLayer[]>([])
const gridMapState = shallowRef<RepresentationGridMapState | null>(null)
const selectedGridId = ref<string | null>(null)
const validationModelId = ref('')
const validationDataId = ref('')
const catalogError = ref('')
const catalogLoading = ref(false)
const catalogRequest = new AbortController()
const backend = computed(() => catalogLoading.value ? 'loading' : catalogError.value ? 'offline' : 'online')

const sidebarTabs: Array<{ id: SidebarTab; label: string }> = [
  { id: 'management', label: '模型管理' },
  { id: 'package', label: '数据管理' },
  { id: 'validation', label: '验证' },
  { id: 'layers', label: '图层' },
  { id: 'basemap', label: '底图' },
]

function onMapReady(value: MapController) {
  controller.value = value
  value.setActive(true)
  value.resume()
  void refreshCatalog()
  applyGridSelection(false)
}

function loadThreeDimensionalModel() {
  activeTab.value = 'layers'
}

function openValidation(selection?: { kind: 'model' | 'dataset'; id: string }) {
  if (selection?.kind === 'model') validationModelId.value = selection.id
  if (selection?.kind === 'dataset') validationDataId.value = selection.id
  activeTab.value = 'validation'
}

async function refreshCatalog() {
  if (!controller.value || catalogLoading.value) return
  catalogLoading.value = true
  catalogError.value = ''
  try {
    const records = await getLayerCatalog(defaultCampus.key, catalogRequest.signal)
    const previous = new Map(mapLayers.value.map(layer => [layer.id, layer.visible]))
    for (const layer of mapLayers.value) if (layer.attached) controller.value.remove(layer)
    mapLayers.value = records
      .filter(record => !record.builtin && (record.map_attached || record.type === '3dtiles'))
      .map(record => {
        const layer = mapLayer(record)
        layer.visible = previous.get(layer.id) ?? (!!record.map_attached && layer.visible)
        return layer
      })
    for (const layer of mapLayers.value) if (layer.visible) void changeVisibility(layer)
  } catch (cause) {
    if (!catalogRequest.signal.aborted) catalogError.value = cause instanceof Error ? cause.message : '无法读取图层目录'
  } finally {
    catalogLoading.value = false
  }
}

async function changeVisibility(layer: MapLayer, locate = false) {
  const map = controller.value
  if (!map) return
  if (!layer.visible) { map.remove(layer); return }
  try {
    await map.load(layer, { force: !!layer.error })
    if (layer.visible && mapLayers.value.includes(layer)) {
      map.syncOrder(mapLayers.value)
      if (locate && layer.status !== 'error') void map.locate(layer)
    }
  } catch (cause) {
    layer.status = 'error'
    layer.error = cause instanceof Error ? cause.message : '图层加载失败'
  }
}

function toggleLayer(layer: MapLayer) {
  layer.visible = !layer.visible
  void changeVisibility(layer)
}

function locateLayer(layer: MapLayer) {
  layer.visible = true
  void changeVisibility(layer, true)
}

function layerStatus(layer: MapLayer) {
  if (layer.status === 'error') return layer.error || '加载失败'
  if (layer.status === 'loading') return '加载中…'
  if (!layer.visible) return '未显示'
  if (layer.status === 'ready') return '已加载'
  return layer.loadPhase || '加载中…'
}

function clearGridSelection() {
  selectedGridId.value = null
  controller.value?.setUrbanGridSelection(null)
}

function applyGridSelection(focus: boolean) {
  const map = controller.value
  if (!map) return
  const state = gridMapState.value
  const gridId = selectedGridId.value
  if (!state || !gridId) {
    map.setUrbanGridSelection(null)
    return
  }
  const cell = state.cells.find(item => item.gridId === gridId)
  if (!cell) {
    selectedGridId.value = null
    map.setUrbanGridSelection(null)
    return
  }
  map.setUrbanGridSelection({ gridId: cell.gridId, geometry: cell.geometry }, { focus })
}

function onGridState(state: RepresentationGridMapState | null) {
  const previous = gridMapState.value
  if (!state) {
    gridMapState.value = null
    clearGridSelection()
    return
  }
  const changed = !previous || previous.runId !== state.runId || previous.taskId !== state.taskId
  gridMapState.value = state
  if (changed) clearGridSelection()
  else if (selectedGridId.value) applyGridSelection(false)
}

function selectGrid(gridId: string | null) {
  if (!gridMapState.value) return
  if (!gridId || selectedGridId.value === gridId) {
    clearGridSelection()
    return
  }
  selectedGridId.value = gridId
  applyGridSelection(true)
}

watch(sidebarOpen, () => controller.value?.resume(), { flush: 'post' })
onBeforeUnmount(() => {
  catalogRequest.abort()
  controller.value?.setUrbanGridSelection(null)
  selectedGridId.value = null
  controller.value = undefined
})
</script>

<template>
  <section class="urban-workspace" aria-label="城市区域常态表征分析">
    <div class="urban-layout" :class="{ 'panel-open': sidebarOpen }">
      <div class="urban-map" aria-label="平台地图工作台">
        <MapCanvas @ready="onMapReady" @notice="notice = $event" @fatal="fatal = $event" />
        <UrbanErrorMiniMap
          v-if="gridMapState"
          :state="gridMapState"
          :selected-grid-id="selectedGridId"
          @select="selectGrid"
        />
        <div v-if="fatal || notice" class="urban-feedback" :class="{ failure: fatal }" role="status">
          <Info :size="15" /><span>{{ fatal || notice }}</span><button aria-label="关闭提示" @click="fatal = ''; notice = ''">×</button>
        </div>
      </div>

      <header class="urban-heading">
        <a class="back-topic" href="#/simulation"><ArrowLeft :size="16" />专题入口</a>
        <span class="topic-divider" />
        <div>
          <h1>城市区域常态表征分析</h1>
          <p>模型包与数据包登记 · 运行预测、留出评估与网格结果展示</p>
        </div>
        <button class="sidebar-layout-toggle" :aria-expanded="sidebarOpen" aria-controls="urban-sidebar" @click="sidebarOpen = !sidebarOpen">
          <ArrowLeft :size="16" :class="{ reversed: !sidebarOpen }" />{{ sidebarOpen ? '收起侧栏' : '展开侧栏' }}
        </button>
      </header>

      <div class="workspace-toolbar">
        <nav class="workspace-actions panel" aria-label="区域表征地图工具">
          <button type="button" @click="loadThreeDimensionalModel"><Building2 :size="15" />加载三维模型</button>
        </nav>
      </div>

      <aside v-show="sidebarOpen" id="urban-sidebar" class="urban-sidebar panel" aria-label="区域表征专题侧栏">
        <nav class="scene-tool-tabs sidebar-panel-tabs" aria-label="专题侧栏分类">
          <button v-for="tab in sidebarTabs" :key="tab.id" :aria-pressed="activeTab === tab.id" @click="activeTab = tab.id">{{ tab.label }}</button>
        </nav>

        <div v-show="activeTab === 'management'" class="sidebar-content map-panel-scroll">
          <ManagementPanel section="model" :active="activeTab === 'management'" @verify="openValidation" />
        </div>

        <div v-show="activeTab === 'package'" class="sidebar-content map-panel-scroll">
          <ManagementPanel section="dataset" :active="activeTab === 'package'" @verify="openValidation" />
        </div>

        <div v-show="activeTab === 'validation'" class="sidebar-content map-panel-scroll">
        <RepresentationValidationPanel :active="activeTab === 'validation'" :initial-model-id="validationModelId" :initial-data-id="validationDataId" @grid-state="onGridState" />
        </div>

        <div v-show="activeTab === 'layers'" class="sidebar-content map-panel-scroll">
          <div class="section-title"><h2>平台图层</h2><span>{{ backend === 'online' ? '在线目录' : '本地示例' }}</span></div>
          <p class="tool-description">显示平台图层目录中的三维模型和已加入地图的图层。勾选后加载，定位只作用于当前专题地图。</p>
          <div class="layer-list">
            <div v-for="layer in mapLayers" :key="layer.id" class="layer-row">
              <label><input type="checkbox" :checked="layer.attached && layer.visible" @change="toggleLayer(layer)" /><span class="layer-type">{{ layer.type === '3dtiles' ? '3D' : '矢量' }}</span><span>{{ layer.name }}</span></label>
              <div class="layer-meta"><span>{{ layerStatus(layer) }}</span><button v-if="layer.status === 'ready'" type="button" @click="locateLayer(layer)">定位</button></div>
            </div>
            <p v-if="!mapLayers.length" class="empty-state">暂无可加载图层。可先在地图工作台登记或加入数据。</p>
          </div>
          <p v-if="catalogError" class="catalog-error">{{ catalogError }}</p>
          <button class="refresh-button" type="button" @click="refreshCatalog"><RefreshCw :size="14" />刷新图层目录</button>
        </div>

        <div v-show="activeTab === 'basemap'" class="sidebar-content map-panel-scroll">
          <div class="section-title"><h2>底图切换</h2><span>平台底图服务</span></div>
          <p class="tool-description">选择影像或矢量底图。底图切换沿用平台现有 Cesium 与天地图服务配置。</p>
          <BasemapSwitcher v-if="controller" :controller="controller" :vector-available="vectorAvailable" :persist="false" docked />
          <p v-else class="empty-state">地图初始化后可切换底图。</p>
        </div>
      </aside>
    </div>
  </section>
</template>

<style scoped>
.urban-workspace { position: absolute; inset: 80px 16px 16px; overflow: hidden; background: transparent; color: var(--text); --cyan: var(--blue); font-size: 14px; }
.urban-layout { position: absolute; inset: 0; display: grid; grid-template-columns: var(--panel-width) minmax(0, 1fr); grid-template-rows: auto minmax(0, 1fr); grid-template-areas: 'heading heading' 'scenario stage'; gap: 12px; pointer-events: none; --panel-width: clamp(270px, 25vw, 320px); }
.urban-layout:not(.panel-open) { grid-template-columns: minmax(0, 1fr); grid-template-areas: 'heading' 'stage'; }
.urban-layout > * { min-width: 0; min-height: 0; }
.urban-map { grid-area: stage; position: relative; overflow: hidden; border: 1px solid #d5dfeb; border-radius: 9px; background: #d4e0e4; pointer-events: auto; isolation: isolate; }
.urban-map :deep(.map-canvas) { inset: 0; }
.urban-map :deep(.cesium-viewer-bottom) { max-width: calc(100% - 12px); }
.urban-heading { grid-area: heading; display: flex; align-items: center; gap: 15px; padding: 0 4px 2px; min-height: 58px; pointer-events: auto; }
.back-topic { display: flex; align-items: center; gap: 7px; padding: 8px 12px; color: var(--text); font-size: 14px; white-space: nowrap; border-radius: 5px; }
.back-topic:hover { background: #edf3ff; color: var(--blue); }
.topic-divider { display: none; height: 28px; width: 1px; background: var(--line); }
.urban-heading h1 { font-size: 20px; font-weight: 650; letter-spacing: 0; }
.urban-heading p { margin-top: 5px; color: #64748b; font-size: 12px; line-height: 1.6; }
.sidebar-layout-toggle { display: inline-flex; align-items: center; gap: 5px; margin-left: auto; padding: 8px 10px; color: #475569; font-size: 12px; border: 1px solid #bdcce0; border-radius: 5px; background: white; white-space: nowrap; }
.sidebar-layout-toggle:hover { background: #edf3ff; }.sidebar-layout-toggle .reversed { transform: rotate(180deg); }
.urban-sidebar { grid-area: scenario; z-index: 3; overflow: hidden; display: flex; flex-direction: column; pointer-events: auto; }
.scene-tool-tabs { display: grid; gap: 3px; padding: 6px; border-bottom: 1px solid var(--line); flex-shrink: 0; }.sidebar-panel-tabs { grid-template-columns: repeat(5, minmax(0, 1fr)); }
.scene-tool-tabs button { min-height: 36px; padding: 8px 3px; color: #64748b; font-size: 12px; border-radius: 5px; white-space: nowrap; }.scene-tool-tabs button[aria-pressed=true] { color: var(--blue); background: #edf3ff; }
.sidebar-panel-tabs button { padding: 8px 1px; font-size: 11px; }
.sidebar-content { flex: 1 1 0; min-width: 0; min-height: 0; overflow-x: hidden; overflow-y: auto; overflow-wrap: anywhere; padding: 16px 16px 24px; scrollbar-width: thin; scrollbar-gutter: stable; scrollbar-color: #a1adbd transparent; }
.section-title { display: flex; align-items: center; justify-content: space-between; gap: 7px; margin-bottom: 11px; }.section-title h2 { font-size: 13px; font-weight: 500; }.section-title > span { color: #64748b; font-size: 11px; }
.tool-description { color: #475569; font-size: 12px; line-height: 1.7; margin: 0 0 12px; }
.validation-pending { display: flex; align-items: flex-start; gap: 9px; margin-bottom: 12px; padding: 12px; color: #50697f; background: #f7fafd; border: 1px dashed #cbdbe9; border-radius: 7px; }
.validation-pending > svg { flex: 0 0 auto; margin-top: 2px; color: #4a86b8; }
.validation-pending strong { display: block; margin-bottom: 5px; color: #2e4d68; font-size: 12px; font-weight: 650; }
.validation-pending p { margin: 5px 0 0; font-size: 11px; line-height: 1.7; }
.layer-list { display: grid; gap: 0; }.layer-row { padding: 10px 0; border-bottom: 1px solid var(--line); }.layer-row label { display: flex; align-items: flex-start; gap: 7px; color: #334a60; font-size: 13px; line-height: 1.45; }.layer-row input { margin-top: 3px; flex: 0 0 auto; accent-color: var(--blue); }.layer-type { min-width: 30px; padding: 1px 4px; color: #2453c0; background: #eaf2ff; border-radius: 3px; font-size: 10px; text-align: center; }.layer-meta { display: flex; justify-content: space-between; align-items: center; gap: 8px; padding-left: 23px; margin-top: 5px; color: #64748b; font-size: 11px; }.layer-meta button { padding: 2px 6px; color: var(--blue); font-size: 11px; }.empty-state { color: #64748b; font-size: 12px; line-height: 1.6; }.catalog-error { color: #b42318; font-size: 11px; }.refresh-button { display: inline-flex; align-items: center; gap: 6px; margin-top: 14px; padding: 7px 10px; color: var(--blue); background: #edf3ff; border: 1px solid #bdcdf3; border-radius: 5px; font-size: 12px; }
.workspace-toolbar { grid-area: stage; align-self: start; margin: 12px; max-height: min(140px, 22vh); z-index: 3; pointer-events: none; }.workspace-toolbar > * { pointer-events: auto; }.workspace-actions { display: flex; align-items: center; gap: 3px; max-width: 100%; overflow-x: auto; padding: 5px; background: var(--surface); border: 1px solid #d5dfeb; border-radius: 8px; box-shadow: 0 2px 10px #1c355514; }.workspace-actions button { display: inline-flex; align-items: center; gap: 6px; flex-shrink: 0; min-height: 34px; padding: 7px 9px; color: #475569; border-radius: 5px; font-size: 12px; white-space: nowrap; }.workspace-actions button:hover { background: #edf3ff; color: var(--blue); }
.urban-feedback { position: absolute; top: 12px; left: 50%; z-index: 5; display: flex; align-items: flex-start; gap: 8px; max-width: min(460px, calc(100% - 24px)); padding: 9px 12px; color: #475569; background: #eaf2ff; border: 1px solid #bdcdf3; border-radius: 7px; transform: translateX(-50%); font-size: 12px; line-height: 1.6; }.urban-feedback span { flex: 1; overflow-wrap: anywhere; }.urban-feedback button { padding: 0 2px; color: #475569; }.urban-feedback.failure { color: #b42318; background: #fff0ee; border-color: #fecaca; }
@media (max-width: 700px) { .urban-workspace { inset: 76px 8px 8px; overflow: auto; }.urban-layout { grid-template-columns: minmax(0, 1fr); grid-template-areas: 'heading' 'stage'; gap: 8px; }.urban-heading { flex-wrap: wrap; min-height: 52px; padding: 0 2px; gap: 6px 10px; }.urban-heading h1 { font-size: 17px; }.urban-heading p { font-size: 11px; }.topic-divider { display: none; }.back-topic { padding: 5px 0; font-size: 12px; }.urban-sidebar { grid-area: stage; width: min(320px, calc(100% - 24px)); margin: 76px 12px 12px; z-index: 4; }.workspace-toolbar { margin: 8px; }.sidebar-layout-toggle { margin-left: auto; padding: 6px 8px; font-size: 11px; }.sidebar-content { padding: 12px; }.scene-tool-tabs { padding: 4px; }.workspace-actions button { padding: 6px 8px; }.urban-layout.panel-open .urban-map { min-height: 520px; }.urban-layout.panel-open .urban-sidebar { max-height: 50vh; } }
@media (max-height: 480px) { .urban-heading { min-height: 38px; padding: 0 4px; }.urban-heading p { display: none; }.urban-sidebar { margin-block: 0; }.workspace-toolbar { margin: 6px; } }
</style>
