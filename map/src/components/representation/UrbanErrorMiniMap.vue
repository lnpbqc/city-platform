<script setup lang="ts">
import { computed, ref } from 'vue'
import { ChevronDown, ChevronUp } from '@lucide/vue'
import type { RepresentationGridCell, RepresentationGridMapState } from '../../api/urbanRepresentation'

interface MiniCell {
  gridId: string
  path: string
  prediction: number | null
  reference: number | null
  error: number | null
  score: number | null
}

interface HoverState {
  gridId: string
  prediction: number | null
  reference: number | null
  error: number | null
  x: number
  y: number
}

type PolygonRings = number[][][]

const props = defineProps<{ state: RepresentationGridMapState; selectedGridId: string | null }>()
const emit = defineEmits<{ select: [gridId: string | null] }>()

const palette: Array<{ stop: number; rgb: [number, number, number] }> = [
  { stop: -1, rgb: [31, 95, 168] },
  { stop: -0.5, rgb: [125, 183, 220] },
  { stop: 0, rgb: [238, 242, 246] },
  { stop: 0.5, rgb: [241, 163, 107] },
  { stop: 1, rgb: [184, 50, 30] },
]

const expanded = ref(true)
const hover = ref<HoverState | null>(null)
const plotEl = ref<HTMLElement | null>(null)

function geometryPolygons(geometry: RepresentationGridCell['geometry']): PolygonRings[] {
  if (geometry.type === 'Polygon') return [geometry.coordinates as PolygonRings]
  if (geometry.type === 'MultiPolygon') return geometry.coordinates as PolygonRings[]
  return []
}

const projection = computed(() => {
  let minLon = Infinity
  let maxLon = -Infinity
  let minLat = Infinity
  let maxLat = -Infinity
  for (const cell of props.state.cells) {
    for (const polygon of geometryPolygons(cell.geometry)) {
      for (const ring of polygon) {
        for (const coordinate of ring) {
          const longitude = Number(coordinate[0])
          const latitude = Number(coordinate[1])
          if (!Number.isFinite(longitude) || !Number.isFinite(latitude)) continue
          minLon = Math.min(minLon, longitude)
          maxLon = Math.max(maxLon, longitude)
          minLat = Math.min(minLat, latitude)
          maxLat = Math.max(maxLat, latitude)
        }
      }
    }
  }
  if (![minLon, maxLon, minLat, maxLat].every(Number.isFinite)) {
    minLon = 0
    maxLon = 1
    minLat = 0
    maxLat = 1
  }
  const meanLatitude = (minLat + maxLat) / 2
  const longitudeScale = Math.max(Math.cos(meanLatitude * Math.PI / 180), 0.2)
  const dataWidth = Math.max((maxLon - minLon) * longitudeScale, 1e-9)
  const dataHeight = Math.max(maxLat - minLat, 1e-9)
  const width = 320
  const height = Math.max(150, Math.min(300, width / (dataWidth / dataHeight)))
  const padding = 14
  const scale = Math.min((width - padding * 2) / dataWidth, (height - padding * 2) / dataHeight)
  const offsetX = (width - dataWidth * scale) / 2
  const offsetY = (height - dataHeight * scale) / 2
  return {
    width,
    height,
    project(longitude: number, latitude: number) {
      return {
        x: offsetX + (longitude - minLon) * longitudeScale * scale,
        y: offsetY + (maxLat - latitude) * scale,
      }
    },
  }
})

const cells = computed<MiniCell[]>(() => {
  const { project } = projection.value
  const result: MiniCell[] = []
  for (const cell of props.state.cells) {
    const subpaths: string[] = []
    for (const polygon of geometryPolygons(cell.geometry)) {
      for (const ring of polygon) {
        if (ring.length < 3) continue
        const points = ring
          .map(coordinate => project(Number(coordinate[0]), Number(coordinate[1])))
          .filter(point => Number.isFinite(point.x) && Number.isFinite(point.y))
        if (points.length < 3) continue
        subpaths.push(points.map((point, index) => `${index === 0 ? 'M' : 'L'}${point.x.toFixed(2)} ${point.y.toFixed(2)}`).join(' ') + ' Z')
      }
    }
    if (!subpaths.length) continue
    result.push({
      gridId: cell.gridId,
      path: subpaths.join(' '),
      prediction: cell.prediction,
      reference: cell.reference,
      error: cell.error,
      score: cell.score,
    })
  }
  return result
})

const selectedCell = computed(() => cells.value.find(cell => cell.gridId === props.selectedGridId) ?? null)
const scopeText = computed(() => /个网格/.test(props.state.scope) ? props.state.scope : `${props.state.scope} · ${props.state.count} 个网格`)

function errorFill(score: number | null): string {
  if (score === null || !Number.isFinite(score)) return 'rgb(238, 242, 246)'
  const value = Math.max(-1, Math.min(1, score))
  let left = palette[0]
  let right = palette[palette.length - 1]
  for (let index = 0; index < palette.length - 1; index++) {
    if (value >= palette[index].stop && value <= palette[index + 1].stop) {
      left = palette[index]
      right = palette[index + 1]
      break
    }
  }
  const ratio = (value - left.stop) / Math.max(right.stop - left.stop, 1e-9)
  const rgb = left.rgb.map((channel, index) => Math.round(channel + (right.rgb[index] - channel) * ratio))
  return `rgb(${rgb[0]}, ${rgb[1]}, ${rgb[2]})`
}

function errorTick(value: number): string {
  if (!Number.isFinite(value)) return '—'
  const abs = Math.abs(value)
  if (abs === 0) return '0'
  const sign = value < 0 ? '-' : ''
  const trim = (text: string) => text.replace(/\.0+$/, '').replace(/(\.\d*?)0+$/, '$1')
  if (abs >= 1e8) return `${sign}${trim((abs / 1e8).toFixed(abs >= 1e9 ? 0 : 1))}亿`
  if (abs >= 1e4) return `${sign}${trim((abs / 1e4).toFixed(abs >= 1e6 ? 0 : 1))}万`
  if (abs >= 1000) return `${sign}${Math.round(abs).toLocaleString('zh-CN')}`
  if (abs >= 1) return `${sign}${trim(abs.toFixed(1))}`
  return `${sign}${trim(abs.toFixed(2))}`
}

const formatNumber = (value: unknown) => typeof value === 'number' && Number.isFinite(value)
  ? value.toLocaleString('zh-CN', { maximumFractionDigits: 2 })
  : '—'

const tooltipStyle = computed(() => {
  const current = hover.value
  if (!current) return {}
  const width = 168
  const height = 98
  const offset = 10
  const plotWidth = plotEl.value?.clientWidth ?? 240
  const plotHeight = plotEl.value?.clientHeight ?? 170
  let left = current.x + offset
  let top = current.y + offset
  if (left + width > plotWidth - 5) left = Math.max(5, current.x - width - offset)
  if (top + height > plotHeight - 5) top = Math.max(5, current.y - height - offset)
  return { left: `${Math.round(left)}px`, top: `${Math.round(top)}px` }
})

function positionFromEvent(event: PointerEvent) {
  const rect = plotEl.value?.getBoundingClientRect()
  if (!rect) return { x: 0, y: 0 }
  return { x: event.clientX - rect.left, y: event.clientY - rect.top }
}

function hoverCell(cell: MiniCell, event: PointerEvent) {
  const position = positionFromEvent(event)
  hover.value = {
    gridId: cell.gridId,
    prediction: cell.prediction,
    reference: cell.reference,
    error: cell.error,
    ...position,
  }
}

function clearHover() {
  hover.value = null
}

function toggleExpanded() {
  expanded.value = !expanded.value
  if (!expanded.value) clearHover()
}
</script>

<template>
  <section class="urban-error-mini" :class="{ collapsed: !expanded }" aria-label="误差网格小窗">
    <header class="mini-head">
      <div class="mini-heading">
        <strong>误差网格 · {{ state.task }}</strong>
        <span v-if="expanded">{{ scopeText }} · P90(|误差|) ≈ {{ errorTick(state.errorScale) }}</span>
      </div>
      <button
        type="button"
        class="mini-toggle"
        :aria-expanded="expanded"
        :aria-label="expanded ? '收起误差网格小窗' : '展开误差网格小窗'"
        :title="expanded ? '收起' : '展开'"
        @click="toggleExpanded"
      >
        <ChevronDown v-if="expanded" :size="15" />
        <ChevronUp v-else :size="15" />
      </button>
    </header>

    <template v-if="expanded">
      <div ref="plotEl" class="mini-plot" @pointerleave="clearHover">
        <svg
          class="mini-svg"
          :viewBox="`0 0 ${projection.width} ${projection.height}`"
          :style="{ aspectRatio: `${projection.width} / ${projection.height}` }"
          preserveAspectRatio="xMidYMid meet"
          role="img"
          :aria-label="`误差网格二维视图，共 ${cells.length} 个网格`"
        >
          <rect
            :width="projection.width"
            :height="projection.height"
            rx="10"
            fill="#e6edf5"
            @click="emit('select', null)"
          />
          <path
            v-for="cell in cells"
            :key="cell.gridId"
            :d="cell.path"
            class="mini-cell"
            :class="{ hovered: hover?.gridId === cell.gridId }"
            :fill="errorFill(cell.score)"
            fill-rule="evenodd"
            @pointerenter="hoverCell(cell, $event)"
            @pointermove="hoverCell(cell, $event)"
            @pointerleave="clearHover"
            @click.stop="emit('select', cell.gridId)"
          />
          <template v-if="selectedCell">
            <path :d="selectedCell.path" class="mini-selection-halo" fill="none" fill-rule="evenodd" />
            <path :d="selectedCell.path" class="mini-selection-ring" fill="none" fill-rule="evenodd" />
          </template>
        </svg>

        <div v-if="hover" class="mini-tooltip" :style="tooltipStyle" role="tooltip">
          <strong>网格 {{ hover.gridId }}</strong>
          <dl>
            <div><dt>预测值</dt><dd>{{ formatNumber(hover.prediction) }}</dd></div>
            <div><dt>参考值</dt><dd>{{ formatNumber(hover.reference) }}</dd></div>
            <div><dt>误差</dt><dd>{{ formatNumber(hover.error) }}</dd></div>
          </dl>
        </div>
      </div>

      <div class="mini-legend" aria-hidden="true">
        <div class="mini-ramp" />
        <div class="mini-ticks">
          <span
            v-for="stop in state.stops"
            :key="stop.position"
            :style="{ left: `${((stop.position + 1) / 2) * 100}%` }"
          >{{ errorTick(stop.error) }}</span>
        </div>
      </div>

      <div class="mini-foot">
        <template v-if="selectedGridId">
          <span>已选网格 <b>{{ selectedGridId }}</b></span>
          <button type="button" class="mini-clear" @click="emit('select', null)">清除</button>
        </template>
        <span v-else class="mini-hint">悬停查看数值 · 点击在三维中框选</span>
      </div>
    </template>
  </section>
</template>

<style scoped>
.urban-error-mini {
  position: absolute;
  right: 12px;
  bottom: 12px;
  z-index: 4;
  display: grid;
  gap: 0;
  width: min(252px, calc(100% - 24px));
  padding: 8px 10px 7px;
  color: #334a60;
  background: rgba(255, 255, 255, .97);
  border: 1px solid #cbd7e4;
  border-radius: 9px;
  box-shadow: 0 4px 20px #1c355526;
  font-size: 11px;
  line-height: 1.45;
  pointer-events: auto;
}
.urban-error-mini.collapsed { width: auto; max-width: min(252px, calc(100% - 24px)); padding-bottom: 8px; }
.mini-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; min-width: 0; }
.mini-heading { display: grid; gap: 2px; min-width: 0; }
.mini-heading strong { overflow: hidden; color: #2453c0; font-size: 12px; font-weight: 650; text-overflow: ellipsis; white-space: nowrap; }
.mini-heading span { overflow: hidden; color: #64748b; font-size: 9px; line-height: 1.45; text-overflow: ellipsis; white-space: nowrap; }
.mini-toggle { display: inline-flex; align-items: center; justify-content: center; flex: 0 0 auto; width: 22px; height: 22px; margin: -2px -3px 0 0; color: #64748b; border-radius: 5px; }
.mini-toggle:hover { color: #2453c0; background: #edf3ff; }
.mini-plot { position: relative; isolation: isolate; margin-top: 6px; overflow: hidden; background: #e6edf5; border-radius: 6px; box-shadow: inset 0 0 0 1px #d7e1ec; }
.mini-svg { display: block; width: 100%; height: auto; user-select: none; touch-action: manipulation; }
.mini-cell { cursor: pointer; stroke: rgba(255, 255, 255, .95); stroke-width: 1; stroke-linejoin: round; vector-effect: non-scaling-stroke; transition: filter .12s ease, stroke-width .12s ease; }
.mini-cell.hovered { filter: brightness(1.06) saturate(1.06); stroke: #ffffff; stroke-width: 1.6; }
.mini-selection-halo, .mini-selection-ring { pointer-events: none; stroke-linejoin: round; vector-effect: non-scaling-stroke; }
.mini-selection-halo { stroke: rgba(255, 255, 255, .98); stroke-width: 4.6; }
.mini-selection-ring { stroke: #1d4ed8; stroke-width: 2; }
.mini-tooltip { position: absolute; z-index: 2; width: 168px; padding: 7px 9px; color: #334a60; background: rgba(255, 255, 255, .98); border: 1px solid #bdcce0; border-radius: 6px; box-shadow: 0 5px 16px #1c355530; font-size: 10px; line-height: 1.45; pointer-events: none; }
.mini-tooltip strong { display: block; margin-bottom: 3px; color: #2453c0; font-size: 11px; font-weight: 650; }
.mini-tooltip dl { display: grid; gap: 2px; margin: 0; }
.mini-tooltip dl > div { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; }
.mini-tooltip dt { color: #64748b; }
.mini-tooltip dd { margin: 0; color: #253f58; font-weight: 600; font-variant-numeric: tabular-nums; white-space: nowrap; }
.mini-legend { display: grid; gap: 1px; margin-top: 6px; }
.mini-ramp { display: block; width: 100%; height: 7px; border-radius: 4px; background: linear-gradient(90deg, #1f5fa8 0%, #7db7dc 25%, #eef2f6 50%, #f1a36b 75%, #b8321e 100%); }
.mini-ticks { position: relative; height: 13px; color: #64748b; font-size: 8.5px; line-height: 13px; }
.mini-ticks span { position: absolute; top: 0; transform: translateX(-50%); font-variant-numeric: tabular-nums; white-space: nowrap; }
.mini-ticks span:first-child { transform: none; }
.mini-ticks span:last-child { transform: translateX(-100%); }
.mini-foot { display: flex; align-items: center; justify-content: space-between; gap: 8px; min-height: 15px; margin-top: 4px; color: #64748b; font-size: 9.5px; }
.mini-foot b { color: #253f58; font-weight: 600; font-variant-numeric: tabular-nums; }
.mini-hint { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mini-clear { flex: 0 0 auto; padding: 2px 5px; color: #2453c0; border-radius: 4px; font-size: 10px; }
.mini-clear:hover { background: #edf3ff; }
@media (max-width: 700px) {
  .urban-error-mini { right: 8px; bottom: 8px; width: min(230px, calc(100% - 16px)); }
  .urban-error-mini.collapsed { max-width: calc(100% - 16px); }
}
@media (prefers-reduced-motion: reduce) {
  .mini-cell { transition: none; }
}
</style>
