<script setup lang="ts">
import { displayKind } from "../../map/displayRules"
import { computed } from 'vue'
import { X, Info } from '@lucide/vue'
import UiTooltip from '../common/UiTooltip.vue'
import type { Selection } from '../../layers/types'
import { timeLabel } from '../../temporal/temporal'
import { poiAddress, poiCategory, poiName, propertyText, roadLevel } from '../../map/poi'
const props = defineProps<{ selection: Selection | null; embedded?: boolean; category?: string; source?: string }>()
const emit = defineEmits<{ close: [] }>()
const object = computed(() => props.selection?.object)
const sourceLabels: Record<string, string> = { geometry_model: '几何模型', OSM: 'OpenStreetMap', manual: '人工', synthetic: '合成演示', dataset: '数据集' }
const isModel = computed(() => props.selection?.resourceType === '3dtiles')
const modelNameKeys = ['name', '名称', '名稱', 'name:zh']
const modelProperties = computed(() => props.selection?.properties ?? {})
const modelTitle = computed(() => propertyText(modelProperties.value, ...modelNameKeys) || object.value?.name || props.selection?.title || '三维对象')
const modelFields = computed(() => Object.entries(modelProperties.value).filter(([key, value]) =>
  !modelNameKeys.includes(key) || typeof value !== 'string' || value.trim() !== modelTitle.value))
const properties = computed(() => object.value?.properties && Object.keys(object.value.properties).length ? object.value.properties : props.selection?.properties ?? {})
const modelHeight = computed(() => {
  if (!Object.hasOwn(properties.value, 'model_height_estimate_m')) return undefined
  const value = properties.value.model_height_estimate_m
  return typeof value === 'number' && value > 0 && value <= 1000 ? value : null
})
const kind = computed(() => object.value?.display_kind ?? displayKind(object.value?.geometry, properties.value))
const isPoi = computed(() => kind.value === 'poi')
const isRoad = computed(() => kind.value === 'road')
const featureSource = computed(() => propertyText(properties.value, 'source', '来源', '資料來源', '数据来源') ||
  (object.value?.semantic_source === 'manual' ? '人工' : props.source) ||
  (object.value && sourceLabels[object.value.semantic_source]))
function valueText(value: unknown) {
  return value === null
    ? '未提供'
    : typeof value === 'object'
      ? JSON.stringify(value)
      : String(value)
}
</script>

<template>
  <aside v-if="selection" class="inspector" :class="{ embedded, panel: !embedded }" aria-label="对象详情">
    <header v-if="!embedded">
      <span class="eyebrow">对象详情</span>
      <UiTooltip text="关闭属性面板"><button
        class="icon-button"
        aria-label="关闭属性面板"
        @click="emit('close')"
      >
        <X :size="17" />
      </button></UiTooltip>
    </header>
    <span v-if="!embedded" class="inspector-type">对象属性</span>
    <h2>{{ isModel ? modelTitle : isPoi ? poiName(properties) || selection.title : isRoad ? object?.name || propertyText(properties, 'name', '名称', '名稱', 'name:zh') || selection.title : object?.name ?? selection.title }}</h2>
    <p v-if="modelHeight !== undefined" class="estimated-height">
      模型估高 <strong>{{ modelHeight === null ? '暂无有效值' : modelHeight.toFixed(1) + ' 米' }}</strong>
    </p>
    <template v-if="isModel">
      <dl class="object-fields">
        <template v-if="object">
          <div><dt>类型</dt><dd>{{ object.type }}</dd></div>
          <div><dt>高度</dt><dd>{{ object.height_m == null ? '未提供' : `${object.height_m} m` }}</dd></div>
        </template>
        <div><dt>所属图层</dt><dd>{{ selection.layerName }}</dd></div>
        <template v-if="object">
          <div><dt>来源</dt><dd>{{ sourceLabels[object.semantic_source] ?? object.semantic_source }}</dd></div>
          <div><dt>等级</dt><dd>{{ object.level ?? '未提供' }}</dd></div>
          <div><dt>置信度</dt><dd>{{ object.confidence == null ? '未提供' : `${object.confidence * 100}%` }}</dd></div>
          <div><dt>WGS84坐标</dt><dd>{{ object.coordinates?.map(value => value.toFixed(6)).join(', ') ?? '未提供' }}</dd></div>
          <div><dt>资产版本</dt><dd>{{ object.asset.asset_id }}@{{ object.asset.version }}</dd></div>
          <div><dt>原始几何</dt><dd>{{ object.geometry?.type ?? '未提供' }}</dd></div>
          <div><dt>object_id</dt><dd>{{ object.object_id }}</dd></div>
        </template>
      </dl>
    </template>
    <p v-else class="inspector-source">{{ selection.layerName }}</p>
    <p v-if="selection.detailLoading" role="status">正在读取原始对象详情…</p>
    <p v-if="selection.detailError" class="detail-error" role="alert">{{ selection.detailError }}</p>
    <section v-if="!isModel && object?.temporal" class="temporal-value" aria-label="当前时次属性">
      <span>{{ timeLabel(object.temporal.time, object.temporal.resolution) }} · {{ object.temporal.resolution === 'day' ? '日均' : '小时' }} · 北京时间</span>
      <strong>{{ object.temporal.missing ? '该时次缺测 / 未覆盖' : `${object.temporal.value?.toLocaleString('zh-CN', { maximumFractionDigits: 2 })} ${object.temporal.unit}` }}</strong>
    </section>
    <dl v-if="!isModel && (isPoi || isRoad)" class="object-fields">
      <div v-if="isPoi"><dt>类别</dt><dd>{{ poiCategory(properties) }}</dd></div>
      <div v-if="isPoi"><dt>地址</dt><dd>{{ poiAddress(properties) || '未提供' }}</dd></div>
      <div v-if="isRoad"><dt>道路等级</dt><dd>{{ roadLevel(properties) || object?.level || '未提供' }}</dd></div>
      <div><dt>来源</dt><dd>{{ featureSource || '未提供' }}</dd></div>
    </dl>
    <dl v-if="!isModel && object" class="object-fields">
      <div><dt>object_id</dt><dd>{{ object.object_id }}</dd></div>
      <div><dt>类型</dt><dd>{{ object.type }}</dd></div>
      <div><dt>名称</dt><dd>{{ object.name ?? '未提供' }}</dd></div>
      <div><dt>高度</dt><dd>{{ object.height_m == null ? '未提供' : `${object.height_m} m` }}</dd></div>
      <div><dt>等级</dt><dd>{{ object.level ?? '未提供' }}</dd></div>
      <div><dt>来源</dt><dd>{{ sourceLabels[object.semantic_source] ?? object.semantic_source }}</dd></div>
      <div><dt>置信度</dt><dd>{{ object.confidence == null ? '未提供' : `${object.confidence * 100}%` }}</dd></div>
      <div><dt>WGS84坐标</dt><dd>{{ object.coordinates?.map(value => value.toFixed(6)).join(', ') ?? '未提供' }}</dd></div>
      <div><dt>资产版本</dt><dd>{{ object.asset.asset_id }}@{{ object.asset.version }}</dd></div>
      <div><dt>原始几何</dt><dd>{{ object.geometry?.type ?? '未提供' }}</dd></div>
    </dl>
    <p v-if="!isModel && object?.type === 'model' && !Object.keys(properties).length" class="no-properties">该瓦片未携带语义属性，来源：几何模型</p>
    <p v-else-if="!isModel && !Object.keys(properties).length && !selection.detailLoading" class="no-properties">该对象未提供语义属性。</p>
    <p v-if="!selection.objectId && !selection.detailLoading" class="no-properties">该资源尚无本地对象索引，以下为原始可读属性。</p>
    <details v-if="isModel ? modelFields.length : Object.keys(properties).length" class="raw-properties">
      <summary>原始属性</summary>
      <dl :aria-label="isModel ? '模型属性' : '原始属性'">
        <div v-for="[key, value] in isModel ? modelFields : Object.entries(properties)" :key="key">
          <dt>{{ key }}</dt><dd>{{ valueText(value) }}</dd>
        </div>
      </dl>
    </details>
    <p v-if="isModel && !Object.keys(modelProperties).length" class="no-properties">该瓦片未携带语义属性，来源：几何模型</p>
    <footer><Info :size="13" />属性来自图层原始数据</footer>
  </aside>
</template>

<style scoped>
.inspector.embedded { position: static; width: auto; max-height: none; overflow: visible; padding: 0; border: 0; box-shadow: none; background: transparent; animation: none; }
.inspector.embedded dl { max-height: none; overflow: visible; }
.detail-error { color: #a55145; font-size: 14px; line-height: 1.7; overflow-wrap: anywhere; }
.temporal-value { display: grid; gap: 8px; padding: 12px; margin-top: 14px; background: #f2f7ff; border-radius: 5px; }
.temporal-value span { font-size: 12px; color: #475569; }
.temporal-value strong { color: #1d4ed8; font-size: 13px; font-weight: 550; }
.inspector {
  color: #1e293b;
  font-size: 14px;
  max-height: calc(100svh - 160px);
  overflow-y: auto;
  scrollbar-width: thin;
  position: absolute;
  top: 134px;
  right: 78px;
  width: 286px;
  z-index: 3;
  padding: 16px 20px;
  animation: panel-in 0.2s ease-out;
}
.inspector header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: -5px -5px 14px 0;
}
.inspector-type {
  font-size: 12px;
  color: #1d4ed8;
  display: block;
  margin-bottom: 7px;
}
.raw-properties { margin-top: 16px; }
.raw-properties summary { cursor: pointer; color: #1d4ed8; padding: 8px 0; font-size: 14px; }
.raw-properties summary:focus-visible { outline: 2px solid #1d4ed8; outline-offset: 3px; }
.inspector h2 {
  overflow-wrap: anywhere;
  font-size: 18px;
  font-weight: 550;
  line-height: 1.6;
}
.estimated-height { padding: 7px 9px; border-radius: 5px; background: #eef4ff; color: #1e3a70; }
.inspector-source {
  font-size: 12px;
  color: #475569;
  margin-top: 5px;
}
.inspector dl {
  margin: 20px 0 15px;

}
.inspector dl > div {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 15px;
  padding: 11px 0;
  border-top: 1px solid var(--line);
  font-size: 14px;
}
.inspector dt {
  color: #475569;
  flex-shrink: 0;
  max-width: 45%;
  overflow-wrap: anywhere;
}
.inspector dd {
  margin: 0;
  text-align: right;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  min-width: 0;
  line-height: 1.5;
}
.inspector footer {
  display: flex;
  gap: 6px;
  align-items: center;
  color: #475569;
  font-size: 12px;
  margin-top: 20px;
}
.no-properties {
  font-size: 14px;
  line-height: 1.8;
  color: #475569;
  margin-top: 20px;
}
@media (max-width: 900px) {
  .inspector {
    right: 64px;
    top: 125px;
    width: 250px;
  }
}
@media (max-width: 600px) {
  .inspector {
    right: 64px;
    left: 12px;
    top: auto;
    bottom: 80px;
    width: auto;
    z-index: 5;
  }
  .inspector:not(.embedded) { max-height: calc(100svh - 180px); }
  .inspector header {
    margin-bottom: 4px;
  }
  .raw-properties { margin-top: 16px; }
.raw-properties summary { cursor: pointer; color: #1d4ed8; padding: 8px 0; font-size: 14px; }
.raw-properties summary:focus-visible { outline: 2px solid #1d4ed8; outline-offset: 3px; }
.inspector h2 {
  overflow-wrap: anywhere;
    font-size: 16px;
  }
}
</style>
