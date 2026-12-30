<script setup lang="ts">
import UiTooltip from '../common/UiTooltip.vue'
import { computed, ref, watch } from 'vue'
import {
  Layers,
  Plus,
  Search,
  X,
  ChevronRight,
  ChevronDown,
  PanelLeftClose,
  PanelLeftOpen,
  RefreshCw,
  Eye,
  EyeOff,
  Minus,
  FolderOpen,
  ScanLine,
  Trash2,
  ListChecks,
} from '@lucide/vue'
import LayerItem from './LayerItem.vue'
import ConfirmDialog from '../common/ConfirmDialog.vue'
import type { MapLayer } from '../../layers/types'
import { BUILDING_LAYER_CATEGORY, isEstimatedBuildingLayer, layerGroups, moveTarget, layerOrigin } from '../../layers/layerTree'
import { nestedThematicGroups } from '../../oem/oemState'
const props = defineProps<{
  layers: MapLayer[]
  open: boolean
  filter: 'ordinary' | 'simulation'
  backend: 'loading' | 'online' | 'offline'
  catalogError: string
  ordering: boolean
  orderError: string
  allowCalibration?: boolean
  focusTaskId?: string
  focusCategory?: string
  blockedTilesAsset?: string
}>()
const emit = defineEmits<{
  'update:open': [value: boolean]
  'update:filter': [value: 'ordinary' | 'simulation']
  add: []
  refresh: []
  toggle: [layer: MapLayer]
  load: [layer: MapLayer]
  locate: [layer: MapLayer]
  previewBuilding: [layer: MapLayer]
  remove: [layer: MapLayer]
  opacity: [layer: MapLayer, value: number]
  roadMaxLevel: [layer: MapLayer, value: number]
  calibrate: [layer: MapLayer]
  move: [layer: MapLayer, direction: number]
}>()
const search = ref('')
const folded = ref(new Set<string>())
const selected = ref(new Set<string>())
const confirmRemoval = ref(false)
const bulk = ref(false)
function toggleBulk() { bulk.value = !bulk.value; selected.value = new Set() }
const managedLayers = computed(() => props.layers.filter(layer => layer.id !== 'basemap' && layer.attached
  && layerOrigin(layer) === (props.filter === 'simulation' ? 'simulation' : 'ordinary')))
const visibleLayers = computed(() => managedLayers.value.filter(layer =>
  `${layer.name} ${groupCategory(layer)} ${layer.task_name ?? layer.group_name ?? ''}`.toLowerCase().includes(search.value.toLowerCase())))
function groupCategory(layer: MapLayer) {
  if (layer.group_id && props.filter === 'simulation') return '遥感解译'
  return isEstimatedBuildingLayer(layer) ? BUILDING_LAYER_CATEGORY : layer.category
}
function taskFolder(layer: MapLayer) {
  return layer.group_id ?? (isEstimatedBuildingLayer(layer) && layer.task_id ? `building:${layer.task_id}` : null)
}
const groups = computed(() => {
  const rows = props.filter === 'simulation'
    ? [...new Set(visibleLayers.value.map(groupCategory))]
      .map(category => ({ category, layers: visibleLayers.value.filter(layer => groupCategory(layer) === category) }))
    : layerGroups(visibleLayers.value)
  return rows.filter(group => group.layers.length).map(group => {
    const members = managedLayers.value.filter(layer => groupCategory(layer) === group.category)
    const count = members.filter(layer => layer.visible).length
    return { ...group, regions: nestedThematicGroups(group.layers, taskFolder, layer => layer.task_name ?? layer.group_name), visibility: count === 0 ? false : count === members.length ? true : 'mixed' as const }
  })
})
function toggleRegionVisibility(id: string) {
  const members = managedLayers.value.filter(layer => taskFolder(layer) === id)
  const visible = !members.some(layer => layer.visible)
  for (const layer of members) if (layer.visible !== visible) emit('toggle', layer)
}
function toggleGroupVisibility(category: string) {
  const members = managedLayers.value.filter(layer => groupCategory(layer) === category)
  const visible = !members.some(layer => layer.visible)
  for (const layer of members) if (layer.visible !== visible) emit('toggle', layer)
}
function selectMembers(layers: MapLayer[], value: boolean) {
  const next = new Set(selected.value)
  for (const layer of layers) value ? next.add(layer.id) : next.delete(layer.id)
  selected.value = next
}
function removeSelected() {
  for (const layer of managedLayers.value) if (selected.value.has(layer.id)) emit('remove', layer)
  selected.value = new Set(); confirmRemoval.value = false
}
watch([() => props.filter, search], () => { selected.value = new Set() })
watch([() => props.focusTaskId, () => props.layers], () => {
  if (!props.focusTaskId) return
  for (const layer of props.layers) {
    const folder = taskFolder(layer)
    if (layer.task_id === props.focusTaskId && folder) {
      folded.value.delete(groupCategory(layer))
      folded.value.delete(`region:${folder}`)
    }
  }
})
watch(() => props.focusCategory, category => {
  if (category) {
    search.value = ''
    folded.value.delete(category)
  }
})
function toggleGroup(category: string) {
  if (folded.value.has(category)) folded.value.delete(category)
  else folded.value.add(category)
}
</script>

<template>
  <Transition name="floating-panel"><aside v-if="open" class="layer-panel panel" :class="{ 'is-bulk': bulk }">
    <header class="panel-heading">
      <div>
        <Layers :size="18" />
        <h1>地图图层</h1>
        <span class="count">{{ visibleLayers.length }}</span>
      </div>
      <div class="panel-heading-actions">
      <UiTooltip :text="bulk ? '完成批量管理' : '批量管理'"><button class="icon-button" :aria-label="bulk ? '完成批量管理' : '批量管理图层'" :aria-pressed="bulk" @click="toggleBulk"><ListChecks :size="17" /></button></UiTooltip>
      <button class="primary-button add-data" aria-label="添加图层" @click="emit('add')"><Plus :size="16" aria-hidden="true" />添加</button>
      <UiTooltip text="收起图层面板"><button
        class="icon-button"
        aria-label="收起图层面板"
        @click="emit('update:open', false)"
      >
        <PanelLeftClose :size="18" />
      </button></UiTooltip>
      </div>
    </header>
    <div class="panel-body-top">
      <div class="search-field">
        <Search :size="15" /><input
          v-model="search"
          aria-label="搜索图层"
          placeholder="搜索图层名称或分类"
        /><UiTooltip text="清空搜索"><button
          v-if="search"
          class="icon-button"
          aria-label="清空搜索"
          @click="search = ''"
        >
          <X :size="14" />
        </button></UiTooltip>
      </div>
    </div>
    <div class="layer-tabs" role="tablist" aria-label="图层管理来源">
      <button role="tab" :aria-selected="filter !== 'simulation'" :class="{ active: filter !== 'simulation' }" @click="emit('update:filter', 'ordinary')">普通图层</button>
      <button role="tab" :aria-selected="filter === 'simulation'" :class="{ active: filter === 'simulation' }" @click="emit('update:filter', 'simulation')">仿真推演</button>
    </div>
    <div v-if="bulk" class="selection-bar"><span>已选 {{ selected.size }} 个图层</span><button v-if="selected.size" @click="confirmRemoval = true"><Trash2 :size="14" />移除所选图层</button><button @click="toggleBulk">完成批量</button></div>
    <div class="layer-scroll map-panel-scroll" role="region" aria-label="图层列表" tabindex="0">
      <div v-if="!visibleLayers.length" class="empty-state">
        <Layers :size="28" /><strong>{{
          search ? '没有匹配的图层' : '当前没有地图图层'
        }}</strong
        ><span>{{
          search ? '尝试其他名称或分类' : '点击添加图层，从示例或已有登记中选择'
        }}</span>
      </div>
      <section
        v-for="group in groups"
        :key="group.category"
        class="layer-group" :class="{ 'simulation-group': filter === 'simulation' }"
      >
        <div class="group-heading topic-heading">
        <input v-if="bulk" class="selection-checkbox" type="checkbox" :aria-label="`选择${group.category}匹配图层`" :checked="group.layers.every(layer => selected.has(layer.id))" :indeterminate="group.layers.some(layer => selected.has(layer.id)) && !group.layers.every(layer => selected.has(layer.id))" @change="selectMembers(group.layers, ($event.target as HTMLInputElement).checked)" />
        <button
          class="group-title"
          :aria-label="`折叠或展开${group.category}分类`"
          :aria-expanded="!folded.has(group.category)"
          @click="toggleGroup(group.category)"
        >
          <ChevronRight
            v-if="folded.has(group.category)"
            :size="14"
          /><ChevronDown v-else :size="14" /><ScanLine v-if="filter === 'simulation'" :size="15" aria-hidden="true" /><span>{{ group.category }}</span
          ><span>{{ group.layers.length }} {{ group.category === '遥感解译' && group.regions.length ? '类' : '层' }}</span>
        </button>
        <UiTooltip :text="group.visibility === 'mixed' ? '部分可见，点击隐藏整组' : group.visibility ? '隐藏整组' : '显示整组'">
          <button class="group-visibility icon-button" type="button"
            :aria-label="`${group.visibility ? '隐藏' : '显示'}${group.category}分类全部图层`"
            :aria-pressed="group.visibility" @click="toggleGroupVisibility(group.category)">
            <Minus v-if="group.visibility === 'mixed'" :size="16" aria-hidden="true" />
            <Eye v-else-if="group.visibility" :size="16" aria-hidden="true" />
            <EyeOff v-else :size="16" aria-hidden="true" />
          </button>
        </UiTooltip>
        </div>
        <div v-if="!folded.has(group.category)">
          <div v-for="layer in group.layers.filter(item => !taskFolder(item))" :key="layer.id" class="layer-select-row" :class="{ checked: selected.has(layer.id) }">
          <input v-if="bulk" class="selection-checkbox" type="checkbox" :aria-label="`选择图层${layer.name}`" :checked="selected.has(layer.id)" @change="selectMembers([layer], ($event.target as HTMLInputElement).checked)" />
          <LayerItem
            :layer="layer"
            :can-move-up="moveTarget(layers, layer, -1) !== null"
            :can-move-down="moveTarget(layers, layer, 1) !== null"
            :ordering="ordering"
            :allow-calibration="allowCalibration"
            :download-blocked="!!blockedTilesAsset && layer.asset_id === blockedTilesAsset"
            @toggle="emit('toggle', layer)"
            @load="emit('load', layer)"
            @locate="emit('locate', layer)"
            @preview-building="emit('previewBuilding', layer)"
            @remove="emit('remove', layer)"
            @opacity="emit('opacity', layer, $event)"
            @road-max-level="emit('roadMaxLevel', layer, $event)"
            @calibrate="emit('calibrate', layer)"
            @move="emit('move', layer, $event)"
          /></div>
          <section v-for="region in group.regions" :key="region.id" class="thematic-region">
            <div class="group-heading task-heading">
              <input v-if="bulk" class="selection-checkbox" type="checkbox" :aria-label="`选择${region.name}任务匹配图层`" :checked="region.layers.every(layer => selected.has(layer.id))" :indeterminate="region.layers.some(layer => selected.has(layer.id)) && !region.layers.every(layer => selected.has(layer.id))" @change="selectMembers(region.layers, ($event.target as HTMLInputElement).checked)" />
              <button class="group-title" :aria-label="`折叠或展开${region.name}任务`" :aria-expanded="!folded.has(`region:${region.id}`)" @click="toggleGroup(`region:${region.id}`)">
                <ChevronRight v-if="folded.has(`region:${region.id}`)" :size="14" /><ChevronDown v-else :size="14" />
                <FolderOpen :size="15" aria-hidden="true" /><span>{{ region.name }}</span><span>{{ region.layers.length }} {{ group.category === '遥感解译' ? '类' : '层' }}</span>
              </button>
              <button class="group-visibility icon-button" :aria-label="`${region.visibility ? '隐藏' : '显示'}${region.name}任务`" :aria-pressed="region.visibility" @click="toggleRegionVisibility(region.id)">
                <Minus v-if="region.visibility === 'mixed'" :size="16" /><Eye v-else-if="region.visibility" :size="16" /><EyeOff v-else :size="16" />
              </button>
            </div>
            <div v-if="!folded.has(`region:${region.id}`)">
              <div v-for="layer in region.layers" :key="layer.id" class="layer-select-row" :class="{ checked: selected.has(layer.id) }">
              <input v-if="bulk" class="selection-checkbox" type="checkbox" :aria-label="`选择图层${layer.name}`" :checked="selected.has(layer.id)" @change="selectMembers([layer], ($event.target as HTMLInputElement).checked)" />
              <LayerItem :layer="layer"
                :can-move-up="moveTarget(layers, layer, -1) !== null" :can-move-down="moveTarget(layers, layer, 1) !== null"
                :ordering="ordering" :allow-calibration="false"
                @toggle="emit('toggle', layer)" @load="emit('load', layer)" @locate="emit('locate', layer)"
                @preview-building="emit('previewBuilding', layer)"
                @remove="emit('remove', layer)" @opacity="emit('opacity', layer, $event)"
                @road-max-level="emit('roadMaxLevel', layer, $event)" @move="emit('move', layer, $event)" /></div>
            </div>
          </section>
        </div>
      </section>
    </div>
    <footer class="panel-footer">
      <p v-if="orderError" class="order-error" role="alert">{{ orderError }}</p>
      <div>
        <i :class="backend"></i
        ><span>{{
          backend === 'online'
            ? '图层服务已连接'
            : backend === 'loading'
              ? '正在连接图层服务'
              : '图层服务未连接'
        }}</span>
      </div>
      <UiTooltip class="footer-refresh" text="刷新后端图层"><button
        class="icon-button"
        aria-label="刷新后端图层"
        :disabled="backend === 'loading'"
        @click="emit('refresh')"
      >
        <RefreshCw :size="14" :class="{ spin: backend === 'loading' }" />
      </button></UiTooltip>
      <p v-if="backend === 'offline'">
        {{ catalogError }}。可继续浏览内置小样。
      </p>
    </footer>
  </aside></Transition>
  <ConfirmDialog v-if="confirmRemoval" title="移除所选图层？" confirm-label="确认移除" :busy="false" tone="primary" @close="confirmRemoval = false" @confirm="removeSelected">
    将从地图移除 {{ selected.size }} 个图层，任务、登记和资产文件保留，可在“我的数据”中重新加入。
  </ConfirmDialog>
  <UiTooltip v-if="!open" class="layer-reopen-slot" text="展开图层面板"><button
    class="panel-reopen panel icon-button"
    aria-label="展开图层面板"
    @click="emit('update:open', true)"
  >
    <PanelLeftOpen :size="20" />
  </button></UiTooltip>
</template>

<style scoped>
.group-heading { display: grid !important; grid-template-columns: 0 minmax(0, 1fr) 32px; min-height: 44px; padding: 0 8px !important; background: #eef1f6; }
.is-bulk .group-heading { grid-template-columns: 28px minmax(0, 1fr) 32px; }
.group-heading > input { grid-column: 1; justify-self: center; margin: 0 !important; }
.group-heading > .group-title { grid-column: 2; padding: 0 4px; font-size: 12px; color: #334155; justify-content: flex-start; }
.group-heading > :last-child { grid-column: 3; }
.group-title span:last-child { font-size: 12px !important; color: #52637b !important; }
.layer-panel .group-heading:hover, .layer-panel .layer-select-row:hover { background: #edf3ff; }
.layer-panel .layer-select-row { display: grid; grid-template-columns: 0 minmax(0, 1fr); padding: 0 8px; border-left: 0; }
.layer-panel.is-bulk .layer-select-row { grid-template-columns: 28px minmax(0, 1fr); }
.layer-panel .layer-select-row > input { grid-column: 1; justify-self: center; margin: 18px 0 0; }
.layer-panel .layer-select-row > :deep(article) { grid-column: 2; width: 100%; }
.layer-panel .thematic-region { margin-left: 0; border-left: 0; }
.layer-panel .task-heading { background: #f7f9fc; margin-top: 0; }
.layer-panel .task-heading .group-title { padding-left: 14px; }
.layer-panel .thematic-region .layer-select-row > :deep(article) { padding-left: 20px; }
.layer-panel .layer-select-row.checked { background: #e1ebff; box-shadow: inset 3px 0 var(--blue); }
.layer-panel .simulation-group > .topic-heading { background: #eef1f6; }
.layer-panel .layer-tabs button, .layer-panel .search-field input { font-size: 12px; }
.layer-panel .search-field input::placeholder { color: #64748b; }
.layer-select-row { display: flex; align-items: flex-start; padding-left: 8px; border-left: 2px solid transparent; }
.layer-select-row > :deep(article), .layer-select-row > :deep(.layer-item) { flex: 1; min-width: 0; }
.layer-select-row.checked { background: #e8efff; border-left-color: var(--blue); }
.layer-select-row > input { margin-top: 20px; flex-shrink: 0; }
.group-heading > input { margin-left: 7px; flex-shrink: 0; }
input[type="checkbox"] { width: 16px; height: 16px; accent-color: var(--blue); }
.simulation-group > .topic-heading { background: #e8efff; border-block: 1px solid #c7d8ff; }
.task-heading { background: #f1f5f9; border-block: 1px solid #d8e1ec; margin-top: 5px; }
.thematic-region { margin-left: 10px; border-left: 2px solid #bdcce0; }
.selection-bar { display: flex; align-items: center; gap: 8px; padding: 9px 12px; flex-wrap: wrap; background: #edf3ff; font-size: 12px; color: #1e3a70; }
.selection-bar button { display: inline-flex; align-items: center; gap: 4px; text-decoration: underline; }

.order-error { color: #a55145; }
.layer-panel {
  position: absolute;
  z-index: 3;
  left: 20px;
  top: 84px;
  width: 308px;
  max-height: calc(100svh - 128px);
  display: flex;
  flex-direction: column;
  overflow: hidden;
  animation: panel-in 0.25s ease-out;
}
.panel-heading {
  height: 56px;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 12px;
  border-bottom: 1px solid var(--line);
}
.panel-heading > div {
  display: flex;
  align-items: center;
  gap: 9px;
}
.panel-heading > div > svg {
  color: #5a6e8b;
}
.panel-heading h1 {
  font-size: 14px;
  font-weight: 600;
}
.count {
  font-size: 10px;
  color: #475569;
  background: #f1f4f8;
  min-width: 20px;
  text-align: center;
  padding: 2px 5px;
  border-radius: 4px;
}
.panel-body-top {
  padding: 10px 12px 0;
}
.panel-heading .panel-heading-actions { gap: 4px; }
.add-data {
  width: auto;
  height: 36px;
  padding-inline: 10px;
  gap: 4px;
  font-size: 12px;
}
.search-field {
  display: flex;
  align-items: center;
  background: #f6f8fb;
  color: #475569;
  border: 1px solid #edf0f4;
  border-radius: 5px;
  gap: 7px;
  padding: 0 10px;
  height: 36px;
}
.search-field input {
  background: transparent;
  border: 0;
  outline: 0;
  min-width: 0;
  width: 100%;
  color: #34455b;
  font-size: 11px;
}
.search-field input::placeholder {
  color: #9ba5b3;
}
.search-field:focus-within {
  border-color: #b9d0fa;
}
.search-field .icon-button {
  width: 18px;
  height: 18px;
}
.layer-tabs {
  display: flex;
  border-bottom: 1px solid var(--line);
  margin-top: 8px;
  padding: 0 16px;
  gap: 22px;
  flex-shrink: 0;
}
.layer-tabs button {
  position: relative;
  height: 42px;
  font-size: 11px;
  color: #475569;
  padding: 0 2px;
}
.layer-tabs button.active {
  color: var(--blue);
  font-weight: 550;
}
.layer-tabs button.active:after {
  content: '';
  position: absolute;
  bottom: 0;
  height: 2px;
  background: var(--blue);
  inset-inline: 0;
}
.layer-scroll {
  padding: 7px 4px 14px;
}
.layer-scroll:focus-visible { outline: 2px solid var(--blue); outline-offset: -2px; }
.group-heading { display: flex; align-items: center; padding-right: 8px; }
.group-visibility { width: 36px; height: 36px; color: #64748b; }
.group-visibility[aria-pressed="true"], .group-visibility[aria-pressed="mixed"] { color: var(--blue); }
.group-visibility:focus-visible, .group-title:focus-visible { outline: 2px solid var(--blue); outline-offset: -2px; }
.group-title {
  height: 37px;
  display: flex;
  flex: 1;
  min-width: 0;
  padding: 0 17px;
  gap: 7px;
  color: #748296;
  font-size: 10px;
  text-align: left;
}
.group-title span:last-child {
  margin-left: auto;
  font-size: 10px;
  color: #a7b0bd;
}
.panel-footer {
  padding: 9px 14px 9px 18px;
  border-top: 1px solid var(--line);
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  background: #fafbfd;
  font-size: 10px;
  color: #95a0af;
  flex-shrink: 0;
}
.panel-footer > div {
  display: flex;
  align-items: center;
  gap: 6px;
}
.panel-footer > div > i {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: #c3ccd8;
}
.panel-footer > div > i.online {
  background: #68a494;
}
.panel-footer > div > i.offline {
  background: #d79a5b;
}
.panel-footer > .footer-refresh { margin-left: auto; }
.panel-footer .icon-button {
  margin-left: auto;
  width: 25px;
  height: 25px;
}
.panel-footer p {
  font-size: 9px;
  width: 100%;
  line-height: 1.6;
  color: #ad865e;
  margin-top: 3px;
  overflow-wrap: anywhere;
}
.empty-state {
  padding: 40px 16px;
  color: #a0aaba;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  font-size: 10px;
}
.empty-state strong {
  font-size: 12px;
  font-weight: 500;
  color: #718097;
}
.panel-reopen {
  position: absolute;
  left: 20px;
  top: 84px;
  width: 42px;
  height: 42px;
  z-index: 3;
}
@media (min-width: 1500px) {
  .layer-panel {
    width: 322px;
  }
}
@media (max-width: 900px) {
  .layer-panel {
    width: 280px;
    left: 12px;
    top: 76px;
  }
  .panel-reopen {
    left: 12px;
    top: 76px;
  }
}
@media (max-width: 600px) {
  .layer-panel {
    width: min(280px, calc(100% - 72px));
    max-height: calc(100svh - 155px);
  }
}
@media (max-width: 767px) {
  .panel-heading :is(.add-data, .icon-button), .panel-footer .icon-button { min-width: 44px; min-height: 44px; }
  .group-visibility { min-width: 44px; min-height: 44px; }
}
@media (max-height: 560px) {
  .panel-heading { height: 43px; padding-inline: 12px; }
  .panel-body-top { display: flex; align-items: center; gap: 8px; padding: 8px 10px 0; }
  .add-data { height: 32px; padding-inline: 8px; }
  .search-field { flex: 1; min-width: 0; height: 32px; margin-top: 0; padding-inline: 7px; }
  .layer-tabs { margin-top: 4px; }
  .layer-tabs button { height: 30px; }
  .panel-footer { padding-block: 4px; }
}
</style>
