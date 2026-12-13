<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Check, Crosshair, MapPin, MousePointer2, RotateCcw, Trash2, Upload, LoaderCircle } from '@lucide/vue'
import { createMapController, type MapController } from '../map/mapController'
import { readMapView } from '../map/mapNavigation'
import type { GeometryDocument } from '../layers/types'
import { prepareUploadedImage, previewPlacement } from './api'
import type { ControlPoint, ImagePlacement, OemBatch, PlacementPreview } from './types'

const props = defineProps<{
  batch: Pick<OemBatch, 'id' | 'image_url' | 'image_info' | 'georeference'>
  active: boolean
  previewImage?: (placement: ImagePlacement) => Promise<PlacementPreview>
  confirmImage?: (placement: ImagePlacement) => Promise<void>
}>()
const emit = defineEmits<{ prepared: [batch: OemBatch] }>()
type DraftPoint = { x: number; y: number; longitude: number | null; latitude: number | null }
const info = computed(() => props.batch.image_info!)
const mapHost = ref<HTMLElement>(), sourceImage = ref<HTMLImageElement>()
const mode = ref<ImagePlacement['mode']>(props.batch.image_info?.has_georeference ? 'embedded' : 'control_points')
const points = ref<DraftPoint[]>(props.batch.georeference?.points?.map(point => ({ ...point })) ?? [])
const selected = ref(-1), replaceSource = ref(-1), geometry = ref<GeometryDocument | null>(null)
const drawing = ref(false), opacity = ref(.65), busy = ref(false), error = ref(''), notice = ref('')
const result = ref<PlacementPreview | null>(null)
let controller: MapController | undefined, generation = 0, alive = true, firstPreview = true
const completePoints = computed(() => points.value.every(point => typeof point.longitude === 'number' && Number.isFinite(point.longitude) && typeof point.latitude === 'number' && Number.isFinite(point.latitude)))
const canPreview = computed(() => mode.value === 'embedded' || (points.value.length >= 3 && completePoints.value))
function payload(): ImagePlacement {
  return { mode: mode.value, points: mode.value === 'control_points' ? points.value as ControlPoint[] : [], geometry: geometry.value }
}
function renderMarkers() {
  controller?.setImageControlPoints(points.value.flatMap((point, index) => point.longitude != null && point.latitude != null
    && Number.isFinite(point.longitude) && Number.isFinite(point.latitude)
    ? [{ longitude: point.longitude, latitude: point.latitude, label: String(index + 1) }] : []))
}
function pickMap(index: number) {
  selected.value = index; error.value = ''
  notice.value = `在地图上选择与原图 ${index + 1} 号点对应的位置，也可在下方输入经纬度。`
  controller?.beginPointPicking(point => {
    if (!points.value[index]) return
    Object.assign(points.value[index]!, point)
    notice.value = `已定位 ${index + 1} 号点。`
  })
}
function pickImage(event: MouseEvent) {
  if (mode.value !== 'control_points' || busy.value || !sourceImage.value) return
  const rectangle = sourceImage.value.getBoundingClientRect()
  const point = { x: Math.max(0, Math.min(info.value.width, (event.clientX - rectangle.left) / rectangle.width * info.value.width)),
    y: Math.max(0, Math.min(info.value.height, (event.clientY - rectangle.top) / rectangle.height * info.value.height)) }
  if (replaceSource.value >= 0 && points.value[replaceSource.value]) {
    Object.assign(points.value[replaceSource.value]!, point); selected.value = replaceSource.value; replaceSource.value = -1
  } else { points.value.push({ ...point, longitude: null, latitude: null }); selected.value = points.value.length - 1 }
  pickMap(selected.value)
}
function removePoint(index: number) {
  controller?.cancelPointPicking(); points.value.splice(index, 1); selected.value = -1; replaceSource.value = -1
}
function focusImage() {
  if (!result.value || !controller) return
  const [west, south, east, north] = result.value.bounds as [number, number, number, number]
  const latitude = (south + north) / 2
  controller.setCamera({ longitude: (west + east) / 2, latitude,
    height: Math.max((north - south) * 111320, (east - west) * 111320 * Math.cos(latitude * Math.PI / 180), 100) * 1.8,
    heading: 0, pitch: -Math.PI / 2, roll: 0, scene_mode: '3d' })
}
async function preview() {
  if (!canPreview.value || busy.value) return
  const current = generation
  busy.value = true; error.value = ''; notice.value = ''
  try {
    const value = props.previewImage ? await props.previewImage(payload()) : await previewPlacement(props.batch.id, payload())
    if (!alive || current !== generation) return
    result.value = value
    await controller?.setImageOverlay(value.overlay_url, value.overlay_bounds, opacity.value)
    if (firstPreview) { focusImage(); firstPreview = false }
  } catch (cause) { if (alive) error.value = cause instanceof Error ? cause.message : '配准预览失败' }
  finally { if (alive) busy.value = false }
}
function selectRange() {
  drawing.value = true
  controller?.beginAreaSelection('polygon', value => { drawing.value = false; geometry.value = value }, () => { drawing.value = false })
}
async function prepare() {
  if (!result.value || busy.value) return
  busy.value = true; error.value = ''
  try {
    if (props.confirmImage) await props.confirmImage(payload())
    else {
      const value = await prepareUploadedImage(props.batch.id, payload())
      if (alive) emit('prepared', value)
    }
  } catch (cause) { if (alive) error.value = cause instanceof Error ? cause.message : '准备识别影像失败' }
  finally { if (alive) busy.value = false }
}
watch([points, mode, geometry], () => {
  generation++; result.value = null; renderMarkers()
  void controller?.setImageOverlay(null)
}, { deep: true })
watch(opacity, value => controller?.setImageOverlayOpacity(value))
watch(() => props.active, value => { controller?.setActive(value); if (value) controller?.resume() })
onMounted(async () => {
  await nextTick()
  if (!mapHost.value) return
  controller = createMapController(mapHost.value, () => {}, value => { notice.value = value }, undefined, undefined, { terrain: false })
  let camera
  try { camera = readMapView(localStorage)?.camera } catch { /* browser storage can be disabled */ }
  controller.setCamera(camera ?? { longitude: 113.36, latitude: 23.04, height: 10000, heading: 0, pitch: -Math.PI / 2, roll: 0, scene_mode: '3d' })
  controller.setActive(props.active); renderMarkers()
  if (info.value.has_georeference) void preview()
})
onBeforeUnmount(() => { alive = false; generation++; controller?.destroy() })
</script>

<template>
  <section class="image-registration" aria-label="上传影像定位">
    <header><div><Upload :size="19" /><strong>确认上传影像的位置</strong><span>{{ info.width.toLocaleString() }} × {{ info.height.toLocaleString() }} 像素</span></div>
      <select v-model="mode" aria-label="影像定位方式" :disabled="busy"><option v-if="info.has_georeference" value="embedded">使用文件自带坐标</option><option value="control_points">配对控制点定位</option></select>
    </header>
    <p class="registration-hint">{{ mode === 'embedded' ? '已读取地理坐标，检查地图上的叠加位置后确认。' : '先点原图，再点地图上的同一位置。至少三对不共线点，建议四对以上；也可输入经纬度。' }}</p>
    <p v-if="error" role="alert" class="registration-error">{{ error }}</p><p v-if="notice" role="status" class="registration-hint">{{ notice }}</p>
    <div class="registration-panes">
      <div class="source-pane"><strong>原始上传影像</strong><div class="source-scroll"><div class="image-frame" :class="{ picking: mode === 'control_points' }">
        <img ref="sourceImage" :src="batch.image_url" alt="上传影像，点击选择原图控制点" draggable="false" @click="pickImage" />
        <button v-for="(point, index) in points" :key="index" class="image-point" :class="{ active: index === selected }" :style="{ left: `${point.x / info.width * 100}%`, top: `${point.y / info.height * 100}%` }" :aria-label="`选择控制点${index + 1}`" @click.stop="pickMap(index)">{{ index + 1 }}</button>
      </div></div></div>
      <div class="map-pane"><strong>卫星地图与配准预览</strong><div ref="mapHost" class="registration-map" aria-label="配准参考地图" /></div>
    </div>
    <div v-if="mode === 'control_points'" class="points-list"><p v-if="!points.length">在左侧原图点击第一个控制点。</p>
      <div v-for="(point, index) in points" :key="index" class="point-row" :class="{ active: selected === index }">
        <b>{{ index + 1 }}</b><span class="pixel-label">原图 {{ point.x.toFixed(1) }}, {{ point.y.toFixed(1) }}</span>
        <span v-if="result?.errors_m[index] != null">误差 {{ result.errors_m[index]!.toFixed(2) }} 米</span>
        <label>经度<input v-model.number="point.longitude" type="number" step="any" min="-180" max="180" :aria-label="`控制点${index + 1}经度`" :disabled="busy" /></label>
        <label>纬度<input v-model.number="point.latitude" type="number" step="any" min="-85" max="85" :aria-label="`控制点${index + 1}纬度`" :disabled="busy" /></label>
        <button :disabled="busy" @click="pickMap(index)"><MapPin :size="14" />选地图点</button>
        <button :disabled="busy" @click="replaceSource = index; notice = `请重新点选原图 ${index + 1} 号点`"><MousePointer2 :size="14" />重选原图点</button>
        <button :aria-label="`删除控制点${index + 1}`" :disabled="busy" @click="removePoint(index)"><Trash2 :size="14" /></button>
      </div>
    </div>
    <footer><button class="secondary-button" :disabled="busy || !canPreview" @click="preview"><LoaderCircle v-if="busy" :size="15" class="spin" /><Crosshair v-else :size="15" />预览定位</button>
      <template v-if="result"><span v-if="mode === 'control_points'">拟合误差 {{ result.rmse_m.toFixed(2) }} 米<span v-if="points.length === 3">（三点不能独立验证精度）</span></span>
        <button @click="focusImage"><MapPin :size="15" />定位影像</button><label class="opacity-label">叠加透明度<input v-model.number="opacity" type="range" min="0" max="1" step=".05" aria-label="配准预览透明度" /></label>
        <button v-if="!drawing" :disabled="busy" @click="selectRange">圈选内部范围</button>
      </template>
      <template v-if="drawing"><button @click="controller?.finishAreaSelection()">完成选区</button><button @click="controller?.cancelAreaSelection()">取消圈选</button></template>
      <button v-if="geometry" :disabled="busy" @click="geometry = null"><RotateCcw :size="15" />恢复整图</button>
      <button class="primary-button" :disabled="busy || !result || drawing" @click="prepare"><Check :size="15" />确认位置并准备识别</button>
    </footer>
  </section>
</template>

<style scoped>
.image-registration { display: flex; flex-direction: column; min-height: 100%; color: #1e293b; }
header, footer { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; padding: 12px 16px; border-bottom: 1px solid #d8e1ec; background: white; }
header > div { display: flex; align-items: center; gap: 8px; flex: 1; }
header span { font-size: 12px; color: #475569; }
select { border: 1px solid #bdcce0; padding: 7px; border-radius: 5px; }
.registration-hint, .registration-error { margin: 0; padding: 9px 16px; font-size: 12px; color: #334155; background: #f1f5f9; }
.registration-error { color: #a52b2b; background: #fff1f0; }
.registration-panes { display: grid; grid-template-columns: 1fr 1fr; height: clamp(330px, 42vh, 520px); flex-shrink: 0; }
.source-pane, .map-pane { position: relative; border-right: 1px solid #cbd5e1; min-width: 0; }
.source-pane > strong, .map-pane > strong { position: absolute; z-index: 2; top: 9px; left: 9px; padding: 7px; background: #fffffff0; border-radius: 5px; font-size: 12px; }
.source-scroll { position: absolute; inset: 0; display: block; text-align: center; overflow: auto; padding: 42px 18px 18px; background: #e7edf3; }
.image-frame { display: inline-block; position: relative; width: 100%; max-width: 1024px; line-height: 0; }
.image-frame img { display: block; max-width: 100%; width: 100%; height: auto; }
.image-frame.picking { cursor: crosshair; }
.image-point { position: absolute; transform: translate(-50%, -50%); width: 26px; height: 26px; border: 2px solid white; border-radius: 50%; background: #2453db; color: white; font-size: 12px; font-weight: bold; line-height: 1; box-shadow: 0 1px 5px #172b5f; }
.image-point.active { background: #a43e11; }
.registration-map { position: absolute; inset: 0; }
.points-list { max-height: 210px; overflow: auto; background: #f8fafc; border-top: 1px solid #d8e1ec; }
.point-row { display: flex; align-items: center; gap: 8px; padding: 9px 14px; flex-wrap: wrap; border-bottom: 1px solid #e2e8f0; font-size: 12px; }
.point-row.active { background: #e8efff; border-left: 3px solid var(--blue); }
.point-row label { display: flex; align-items: center; gap: 4px; }
.point-row input { width: 120px; padding: 6px; border: 1px solid #bdcce0; border-radius: 4px; background: white; }
.point-row button, footer button { display: inline-flex; align-items: center; gap: 4px; min-height: 34px; }
.pixel-label { color: #475569; min-width: 110px; }
footer { border-top: 1px solid #d8e1ec; font-size: 12px; }
.opacity-label { display: inline-flex; align-items: center; gap: 8px; }
.opacity-label input { width: 100px; }
@media(max-width: 850px) { .registration-panes { grid-template-columns: 1fr; grid-template-rows: 300px 300px; height: 600px; } .point-row button, footer button { min-height: 44px; } }
</style>
