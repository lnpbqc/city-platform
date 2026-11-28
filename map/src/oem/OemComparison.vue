<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Check, LoaderCircle } from '@lucide/vue'
import { Cartesian3, Color, Rectangle, UrlTemplateImageryProvider, Viewer } from 'cesium'
import type { OemComparison, OemComparisonPane } from './types'
import { sameFrustum } from './oemState'

const props = defineProps<{ original: OemComparison | null; results: OemComparisonPane[]; selectedResultId: string; busy: boolean }>()
const emit = defineEmits<{ select: [id: string]; choose: [id: string]; retry: [] }>()
const panes = computed<OemComparisonPane[]>(() => [{ id: 'original', title: '原始卫星影像', url: props.original?.original_url ?? null }, ...props.results])
const paneErrors = ref<Record<string, string>>({}), loading = ref<Record<string, boolean>>({})
type PaneState = { viewer: Viewer; url: string | null; revision: number; imageryCleanup?: () => void; cleanups: (() => void)[] }
const states = new Map<string, PaneState>(), hosts = new Map<string, HTMLElement>()
const viewers: Viewer[] = []
let paintedBounds: number[] | undefined, generation = 0, alive = true, syncing = false
function setHost(id: string, host: HTMLElement | null) { if (host) hosts.set(id, host); else hosts.delete(id) }
function copyCamera(source: Viewer, target: Viewer) {
  if (source === target) return
  const from = source.camera, to = target.camera
  if (Cartesian3.equalsEpsilon(from.position, to.position, 1e-10, .001)
    && Cartesian3.equalsEpsilon(from.direction, to.direction, 1e-10, .000001)
    && Cartesian3.equalsEpsilon(from.up, to.up, 1e-10, .000001) && sameFrustum(from.frustum, to.frustum)) return
  to.position = from.position.clone(); to.direction = from.direction.clone()
  to.up = from.up.clone(); to.right = from.right.clone()
  const a = from.frustum, b = to.frustum
  if ('width' in a && 'width' in b) b.width = a.width
  if ('left' in a && 'left' in b) { b.left = a.left; b.right = a.right; b.top = a.top; b.bottom = a.bottom }
  target.scene.requestRender()
}
function reset() {
  if (!props.original) return
  const bounds = props.original.bounds
  syncing = true
  try {
    for (const viewer of viewers) {
      viewer.resize()
      viewer.camera.setView({ destination: Rectangle.fromDegrees(bounds[0]!, bounds[1]!, bounds[2]!, bounds[3]!) })
      viewer.scene.requestRender()
    }
  }
  finally { syncing = false }
}
function zoom(direction: number) {
  const viewer = viewers[0]
  if (!viewer) return
  if (direction > 0) viewer.camera.zoomIn(viewer.camera.positionCartographic.height * .35)
  else viewer.camera.zoomOut(viewer.camera.positionCartographic.height * .35)
  viewer.scene.requestRender()
}
function remove(id: string, state: PaneState) {
  state.revision++; state.imageryCleanup?.(); state.cleanups.forEach(cleanup => cleanup())
  states.delete(id); state.viewer.destroy()
  delete paneErrors.value[id]; delete loading.value[id]
}
async function paint() {
  const current = ++generation
  await nextTick()
  if (!alive || current !== generation) return
  const present = new Set(panes.value.map(pane => pane.id))
  for (const [id, state] of states) if (!present.has(id)) remove(id, state)
  for (const pane of panes.value) {
    let state = states.get(pane.id)
    try {
      if (!state) {
        const host = hosts.get(pane.id)
        if (!host) continue
        const viewer = new Viewer(host, { baseLayer: false, baseLayerPicker: false, geocoder: false,
          homeButton: false, sceneModePicker: false, navigationHelpButton: false, animation: false,
          timeline: false, fullscreenButton: false, infoBox: false, selectionIndicator: false,
          requestRenderMode: true, maximumRenderTimeChange: Infinity })
        viewer.scene.globe.baseColor = Color.fromCssColorString('#edf2f7')
        viewer.scene.morphTo2D(0); viewer.camera.percentageChanged = .001
        const source = states.values().next().value?.viewer
        if (source) copyCamera(source, viewer)
        state = { viewer, url: null, revision: 0, cleanups: [] }
        states.set(pane.id, state)
        state.cleanups.push(viewer.camera.changed.addEventListener(() => {
          if (syncing) return
          syncing = true
          try { for (const target of states.values()) copyCamera(viewer, target.viewer) }
          finally { syncing = false }
        }))
        state.cleanups.push(viewer.scene.globe.tileLoadProgressEvent.addEventListener((count: number) => {
          loading.value[pane.id] = !!states.get(pane.id)?.url && count > 0
        }))
      }
      if (state.url === pane.url) continue
      const revision = ++state.revision, owner = state
      state.imageryCleanup?.(); state.imageryCleanup = undefined
      paneErrors.value[pane.id] = ''; loading.value[pane.id] = !!pane.url
      state.viewer.imageryLayers.removeAll()
      state.url = pane.url
      if (pane.url) {
        const provider = new UrlTemplateImageryProvider({ url: pane.url, maximumLevel: 22 })
        state.imageryCleanup = provider.errorEvent.addEventListener(() => {
          if (!alive || states.get(pane.id) !== owner || owner.revision !== revision) return
          paneErrors.value[pane.id] = '影像加载失败，请重试'; loading.value[pane.id] = false
        })
        state.viewer.imageryLayers.addImageryProvider(provider)
      }
      state.viewer.scene.requestRender()
    } catch (error) { paneErrors.value[pane.id] = '无法加载对比地图：' + String(error); loading.value[pane.id] = false }
  }
  viewers.splice(0, viewers.length, ...panes.value.flatMap(pane => states.has(pane.id) ? [states.get(pane.id)!.viewer] : []))
  const bounds = props.original?.bounds
  if (bounds && (!paintedBounds || bounds.some((value, index) => value !== paintedBounds![index]))) reset()
  paintedBounds = bounds?.slice()
}
function retry(id: string) { const state = states.get(id); if (state) state.url = null; void paint() }
onMounted(paint)
watch(panes, paint, { flush: 'post' })
onBeforeUnmount(() => { alive = false; generation++; for (const [id, state] of states) remove(id, state); viewers.length = 0 })
</script>

<template>
  <section class="comparison" aria-label="卫星影像与分类结果同步对比">
    <div class="compare-tools"><span>{{ results.length > 1 ? '三栏' : '两侧' }}联动缩放与平移</span><button @click="zoom(1)">放大</button><button @click="zoom(-1)">缩小</button><button @click="reset">复位</button></div>
    <div class="compare-panes" :style="{ gridTemplateColumns: 'repeat(' + panes.length + ', minmax(0, 1fr))' }">
      <section v-for="pane in panes" :key="pane.id" class="compare-pane" :class="{ selected: pane.id === selectedResultId }" :aria-label="pane.title">
        <header class="pane-heading">
          <strong v-if="pane.id === 'original'">{{ pane.title }}</strong>
          <button v-else class="pane-title" :aria-pressed="pane.id === selectedResultId" :title="pane.title + '，点击查看统计和下载'" @click="emit('select', pane.id)"><Check v-if="pane.id === selectedResultId" :size="15" /><span><small v-if="pane.label">{{ pane.label }}</small>{{ pane.title }}</span></button>
          <button v-if="pane.choice" class="keep-result" :disabled="busy" @click="emit('choose', pane.id)">{{ pane.choice }}</button>
        </header>
        <div :ref="element => setHost(pane.id, element as HTMLElement | null)" class="compare-map" :aria-label="pane.title + '地图'" />
        <p v-if="pane.error || paneErrors[pane.id]" class="pane-error" role="alert">{{ pane.error || paneErrors[pane.id] }}<button @click="pane.error ? emit('retry') : retry(pane.id)">重试</button></p>
        <p v-else-if="loading[pane.id]" class="pane-loading" role="status"><LoaderCircle :size="14" class="spin" />加载影像…</p>
        <p v-else-if="!pane.url" class="waiting">{{ pane.id === 'original' ? '正在准备原始影像' : '识别完成后，结果将显示在这里' }}</p>
      </section>
    </div>
  </section>
</template>

<style scoped>
.comparison { display: flex; flex-direction: column; height: 100%; min-height: 380px; }
.compare-tools { display: flex; align-items: center; gap: 8px; padding: 8px 12px; background: white; border-bottom: 1px solid var(--line); flex-wrap: wrap; }
.compare-tools span { margin-right: auto; color: #475569; font-size: 12px; }
.compare-tools button { min-height: 36px; padding: 6px 12px; border: 1px solid var(--line); border-radius: 5px; }
.compare-panes { flex: 1; display: grid; min-height: 0; }
.compare-pane { position: relative; min-width: 0; border-right: 1px solid #cbd5e1; overflow: hidden; display: flex; flex-direction: column; }
.pane-heading { min-height: 62px; display: flex; align-items: center; gap: 6px; padding: 6px 10px; background: #f5f7fa; border-bottom: 2px solid #dbe3ee; flex-shrink: 0; }
.pane-heading strong { font-size: 13px; padding: 6px 2px; }
.pane-title { display: flex; align-items: center; gap: 5px; flex: 1; text-align: left; min-width: 0; color: #334155; font-size: 13px; font-weight: 600; }
.pane-title span { min-width: 0; overflow-wrap: anywhere; }.pane-title small { display: block; font-size: 12px; font-weight: 400; margin-bottom: 3px; }
.selected .pane-heading { background: #eaf1ff; border-bottom-color: #2453db; }.selected .pane-title { color: #173fa5; }
.pane-heading .keep-result { border: 1px solid #b6c8ed; border-radius: 5px; background: white; color: #234ec5; min-height: 34px; padding: 5px 8px; font-size: 12px; white-space: nowrap; }
.pane-title:hover, .keep-result:hover:not(:disabled), .compare-tools button:hover { background: #e1ebff; }
.comparison button:focus-visible { outline: 2px solid #2563eb; outline-offset: 2px; }
.compare-map { flex: 1; width: 100%; min-height: 0; }
.waiting { position: absolute; top: 50%; left: 12px; right: 12px; text-align: center; background: #fffd; padding: 16px; color: #475569; font-size: 13px; }
.pane-error, .pane-loading { position: absolute; bottom: 12px; left: 12px; right: 12px; margin: 0; padding: 8px 10px; border-radius: 5px; font-size: 12px; display: flex; align-items: center; gap: 6px; }
.pane-error { background: #fff0ee; color: #a52b20; }.pane-error button { margin-left: auto; text-decoration: underline; }.pane-loading { background: #ffffffed; color: #334155; pointer-events: none; }
@media(max-width: 650px) { .compare-panes { display: flex; flex-direction: column; overflow: auto; }.compare-pane { min-height: 300px; flex: 1; }.comparison { min-height: 650px; } }
</style>
