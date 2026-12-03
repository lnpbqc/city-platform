<script setup lang="ts">
import { computed, ref } from 'vue'
import type { OemClass } from './types'

const props = defineProps<{ statistics: OemClass[]; scope: string }>()
const expanded = ref(false)
const slices = computed(() => {
  const total = props.statistics.reduce((sum, item) => sum + (item.area_m2 ?? 0), 0)
  let offset = 0
  return props.statistics.filter(item => (item.area_m2 ?? 0) > 0).map(item => {
    const fraction = (item.area_m2 ?? 0) / total
    const start = offset * Math.PI * 2 - Math.PI / 2
    offset += fraction
    const end = offset * Math.PI * 2 - Math.PI / 2
    const path = fraction === 1
      ? 'M 100 10 A 90 90 0 1 1 100 190 A 90 90 0 1 1 100 10 Z'
      : `M 100 100 L ${100 + 90 * Math.cos(start)} ${100 + 90 * Math.sin(start)} A 90 90 0 ${fraction > .5 ? 1 : 0} 1 ${100 + 90 * Math.cos(end)} ${100 + 90 * Math.sin(end)} Z`
    return { ...item, path }
  })
})
function label(item: OemClass) {
  return `${item.name}：${((item.area_m2 ?? 0) / 1e6).toFixed(4)} km² · ${((item.ratio ?? 0) * 100).toFixed(1)}%`
}
</script>

<template>
  <details @toggle="expanded = ($event.target as HTMLDetailsElement).open">
    <summary>{{ scope === 'group' ? '图层组' : '所选结果' }}面积与占比</summary>
    <div v-if="expanded" class="area-statistics">
      <svg v-if="slices.length" class="area-pie" viewBox="0 0 200 200" role="img" aria-label="各类别面积占比饼图">
        <title>各类别面积占比</title>
        <path v-for="item in slices" :key="item.id" :d="item.path" :fill="item.color" stroke="#cbd5e1" stroke-width=".6">
          <title>{{ label(item) }}</title>
        </path>
      </svg>
      <p v-else class="empty-statistics">暂无有效面积数据</p>
      <div class="area-legend">
        <div v-for="item in statistics" :key="item.id" class="area-legend-item" :title="label(item)">
          <i :style="{ background: item.color }" />
          <span>{{ item.name }}<small>{{ ((item.area_m2 ?? 0) / 1e6).toFixed(4) }} km²</small></span>
          <small>{{ ((item.ratio ?? 0) * 100).toFixed(1) }}%</small>
        </div>
      </div>
    </div>
  </details>
</template>

<style scoped>
.area-statistics { padding-top: 10px; }
.area-pie { display: block; width: min(100%, 210px); margin: 0 auto 12px; overflow: visible; transform-origin: center; animation: area-pie-enter 550ms cubic-bezier(.2, .7, .2, 1) both; }
.area-legend { display: grid; gap: 8px; }
.area-legend-item { display: flex; align-items: center; gap: 8px; font-size: 12px; }
.area-legend-item i { width: 10px; height: 10px; border: 1px solid #cbd5e1; flex-shrink: 0; }
.area-legend-item span { display: grid; gap: 2px; }
.area-legend-item small { color: #64748b; }
.area-legend-item > small { margin-left: auto; }
.empty-statistics { color: #64748b; font-size: 12px; }
@keyframes area-pie-enter { from { opacity: 0; transform: scale(.75) rotate(-25deg); } to { opacity: 1; transform: scale(1) rotate(0); } }
@media (prefers-reduced-motion: reduce) { .area-pie { animation: none; } }
</style>
