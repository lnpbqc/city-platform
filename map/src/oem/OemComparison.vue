<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Cartesian3, Color, Rectangle, UrlTemplateImageryProvider, Viewer } from 'cesium'
import type { OemComparison } from './types'
import { sameFrustum } from './oemState'

const props = defineProps<{ comparison: OemComparison | null }>()
const left = ref<HTMLElement>(), right = ref<HTMLElement>()
const error = ref('')
let viewers: Viewer[] = [], cleanups: (() => void)[] = []
function reset() {
  if (!props.comparison) return
  const bounds = props.comparison.bounds
  for (const viewer of viewers) viewer.camera.setView({ destination: Rectangle.fromDegrees(bounds[0]!, bounds[1]!, bounds[2]!, bounds[3]!) })
}
function zoom(direction: number) {
  const viewer = viewers[0]
  if (!viewer) return
  if (direction > 0) viewer.camera.zoomIn(viewer.camera.positionCartographic.height * .35)
  else viewer.camera.zoomOut(viewer.camera.positionCartographic.height * .35)
  viewer.scene.requestRender()
}
function paint() {
  if (viewers.length !== 2) return
  error.value = ''
  for (const [index, viewer] of viewers.entries()) {
    viewer.imageryLayers.removeAll()
    const url = index === 0 ? props.comparison?.original_url : props.comparison?.result_url
    if (url) {
      const provider = new UrlTemplateImageryProvider({ url, maximumLevel: 22 })
      cleanups.push(provider.errorEvent.addEventListener(() => { error.value = '对比影像加载失败，请检查服务后重新打开结果' }))
      viewer.imageryLayers.addImageryProvider(provider)
    }
    viewer.scene.requestRender()
  }
  reset()
}
onMounted(async () => {
  await nextTick()
  try {
    viewers = [left.value!, right.value!].map(element => {
      const viewer = new Viewer(element, { baseLayer: false, baseLayerPicker: false, geocoder: false,
        homeButton: false, sceneModePicker: false, navigationHelpButton: false, animation: false,
        timeline: false, fullscreenButton: false, infoBox: false, selectionIndicator: false,
        requestRenderMode: true, maximumRenderTimeChange: Infinity })
      viewer.scene.globe.baseColor = Color.fromCssColorString('#edf2f7')
      viewer.scene.morphTo2D(0)
      viewer.camera.percentageChanged = .001
      return viewer
    })
    for (const [index, viewer] of viewers.entries()) cleanups.push(viewer.camera.changed.addEventListener(() => {
      const target = viewers[1-index]!
      if (Cartesian3.equalsEpsilon(viewer.camera.position, target.camera.position, 1e-10, .001)
        && Cartesian3.equalsEpsilon(viewer.camera.direction, target.camera.direction, 1e-10, .000001)
        && Cartesian3.equalsEpsilon(viewer.camera.up, target.camera.up, 1e-10, .000001)
        && sameFrustum(viewer.camera.frustum, target.camera.frustum)) return
      target.camera.position = viewer.camera.position.clone()
      target.camera.direction = viewer.camera.direction.clone()
      target.camera.up = viewer.camera.up.clone()
      target.camera.right = viewer.camera.right.clone()
      const from = viewer.camera.frustum, to = target.camera.frustum
      if ('width' in from && 'width' in to) to.width = from.width
      if ('left' in from && 'left' in to) { to.left = from.left; to.right = from.right; to.top = from.top; to.bottom = from.bottom }
      target.scene.requestRender()
    }))
    paint()
  } catch (failure) { error.value = '无法初始化对比地图：' + String(failure) }
})
watch(() => props.comparison, paint)
onBeforeUnmount(() => { cleanups.forEach(cleanup => cleanup()); viewers.forEach(viewer => viewer.destroy()); viewers = [] })
</script>

<template>
  <section class="comparison" aria-label="卫星影像与分类结果同步对比">
    <div class="compare-tools"><span>两侧联动缩放与平移</span><button @click="zoom(1)">放大</button><button @click="zoom(-1)">缩小</button><button @click="reset">复位</button></div>
    <p v-if="error" class="compare-error" role="alert">{{ error }}</p>
    <div class="compare-panes">
      <div class="compare-pane"><strong>原始卫星影像</strong><div ref="left" class="compare-map" aria-label="原始卫星影像地图" /></div>
      <div class="compare-pane"><strong>FasterSeg 分割结果</strong><div ref="right" class="compare-map" aria-label="分类结果地图" /><p v-if="!comparison?.result_url" class="waiting">提交识别后，结果将显示在这里</p></div>
    </div>
  </section>
</template>

<style scoped>
.comparison { display: flex; flex-direction: column; height: 100%; min-height: 380px; position: relative; }
.compare-tools { display: flex; align-items: center; gap: 8px; padding: 8px 12px; background: white; border-bottom: 1px solid var(--line); flex-wrap: wrap; }
.compare-tools span { margin-right: auto; color: #64748b; font-size: 12px; }
.compare-tools button { min-height: 36px; padding: 6px 12px; border: 1px solid var(--line); border-radius: 5px; }
.compare-panes { flex: 1; display: grid; grid-template-columns: 1fr 1fr; min-height: 0; }
.compare-pane { position: relative; min-width: 0; border-right: 1px solid var(--line); overflow: hidden; }
.compare-pane strong { position: absolute; top: 12px; left: 12px; z-index: 2; padding: 8px 12px; background: #fffE; border-radius: 5px; font-size: 13px; box-shadow: 0 2px 8px #15264014; }
.compare-map { width: 100%; height: 100%; min-height: 340px; }
.waiting { position: absolute; top: 50%; left: 12px; right: 12px; text-align: center; background: #fffd; padding: 16px; color: #64748b; }
.compare-error { margin: 0; padding: 8px; color: #b42318; }
@media(max-width: 650px) { .compare-panes { grid-template-columns: 1fr; grid-template-rows: 1fr 1fr; } .compare-map { min-height: 240px; } .comparison { min-height: 560px; } }
</style>
