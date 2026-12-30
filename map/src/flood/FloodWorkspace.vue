<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { ConstantProperty, Cartesian2, PolylineArrowMaterialProperty, LabelStyle, Cartesian3, Cartographic, BoundingSphere, HeadingPitchRange, EllipsoidTerrainProvider, createWorldTerrainAsync, HeightReference, type TerrainProvider, Color, Rectangle, ScreenSpaceEventType, Viewer } from 'cesium'
import BasemapSwitcher from '../components/map/BasemapSwitcher.vue'
import futianMaps from './futian-maps.json'
import dem from './hk-dem.json'
import rain from './hk-rain.json'
import slopeMap from './hk-slope.json'
import { GeographicTilingScheme, UrlTemplateImageryProvider } from 'cesium'
import { vectorBasemapConfigured, localMap, type LocalMapKind, type BasemapKind } from '../map/basemapSetting'
import { createBasemapSwitcher } from '../map/basemap'
import { eligible, findRoute } from './floodRoute'
import MapToolbar from '../components/map/MapToolbar.vue'
import { useTerrainSetting } from '../composables/useTerrainSetting'
import { Search } from '@lucide/vue'
import wongTaiSin from './wong-tai-sin.json'
import hkDesign from './hk-design.json'
import { createHkLayer } from './hkDesign'

import kwunTong from './kwun-tong.json'
import mongKok from './mong-kok.json'
import diamondHill from './diamond-hill.json'

import fullExtent from './full-extent.json'
import futianSource from './futian.json'
import { createFutianLayer } from './specialRoads'
import hkContext from './hk-context.json'

const futian = createFutianLayer(futianSource)
const layer = createHkLayer(hkDesign)
const scenarios = [
  { region: '香港 · 水深覆盖区', data: layer('full-extent', fullExtent), key: 'full-extent' },
  { region: '香港 · 黄大仙', data: layer('wong-tai-sin', wongTaiSin), key: 'wong-tai-sin' },
  { region: '香港 · 观塘', data: layer('kwun-tong', kwunTong), key: 'kwun-tong' },
  { region: '香港 · 旺角', data: layer('mong-kok', mongKok), key: 'mong-kok' },
  { region: '香港 · 钻石山', data: layer('diamond-hill', diamondHill), key: 'diamond-hill' },
  { region: '深圳 · 福田区', data: futian, key: 'futian' },
] as const
const current = shallowRef<(typeof scenarios)[number]>(scenarios[0])
const data = computed(() => current.value.data)
const labels = ['很低', '低', '中', '高', '很高']
const colors = ['#5cbac5', '#a1d76a', '#ffdc65', '#ff9345', '#ec4562']
const host = ref<HTMLDivElement>()
const selected = ref('')
const road = computed(() => data.value.features.find(f => f.id === selected.value)?.properties)
const isDesign = computed(() => current.value.key !== 'futian')
const specialReason = computed(() => road.value?.specialReason)
const estimateOnly = computed(() => {
  const p = road.value
  return p && 'estimate_only' in p && p.estimate_only
})
const depthPending = computed(() => {
  const p = road.value
  return p && 'depth_pending' in p && p.depth_pending
})
const missingReason = computed(() => {
  const p = road.value
  return p && 'missing_reason' in p ? p.missing_reason : ''
})
const isFutian = computed(() => current.value.key === 'futian')
const local = computed(() => isFutian.value
  ? futian.features.find(f => f.id === selected.value)?.properties.context
  : undefined)
const slopes: Record<string, Record<string, number>> = hkContext.slopes
const slope = computed(() => local.value?.slope ?? slopes[current.value.key]?.[selected.value])
const explanation = computed(() => {
  const p = road.value
  if (p?.level && depthPending.value) {
    return (missingReason.value || '模拟高值尚未得到核实。') + '保留相对风险等级，具体水深待核验。'
  }
  if (!p || p.pending || p.depth_m == null) return '地表网格不能可靠反映这里的路面积水，因此暂不评级。'
  if (estimateOnly.value) return '以下为情景模拟值。地形或道路资料有限，实际路面水深尚未核实。'
  const depth = p.depth_m * 100
  const depthText = depth === 0 ? '为零' : depth < 0.1 ? '不足 0.1 厘米' : '约 ' + depth.toFixed(1) + ' 厘米'
  const relative = local.value?.relative
  const terrain = relative == null ? '' : relative <= -0.5
    ? '沿线地势比周边低，雨水可能向这里汇集。'
    : relative >= 0.5 ? '沿线地势比周边高，雨水可能流向较低处。' : '沿线与周边平均高差不到半米。'
  const comparison = p.level >= 4 ? '高于' : '未超过'
  const terrainNote = terrain || (slope.value != null && slope.value < 1 ? '周边地表较平缓。' : '')
  return terrainNote + '沿线平均水深' + depthText + '，乘以道路权重后，指数' + comparison
    + '本区高风险分界值。'
})
const point = computed(() => data.value.observations.find(p => 'survey-'+p.id === selected.value))
const showPoints = ref(false)
const notice = ref('')
let viewer: Viewer | undefined
const basemap = shallowRef<ReturnType<typeof createBasemapSwitcher>>()
const vectorAvailable = vectorBasemapConfigured({ VITE_TIANDITU_KEY: import.meta.env.VITE_TIANDITU_KEY })
const heading = ref(0)
const searching = ref(false)
const query = ref('')
const { terrainEnabled, terrainAvailable } = useTerrainSetting()
let terrain: Promise<TerrainProvider> | undefined
const results = computed(() => {
  const text = query.value.trim().toLocaleLowerCase()
  return data.value.features.filter(f => [f.properties.name, ...f.properties.aliases, f.id]
    .some(name => name.toLocaleLowerCase().includes(text)))
})
const resultLimit = ref(50)
watch([query, current], () => { resultLimit.value = 50 })
function riskLabel(level: number, structure: string) {
  if (structure === 'bridge') return '桥面水深待核验'
  if (structure === 'tunnel') return '隧道水深待核验'
  return level === 0 ? '路面水深待核验' : labels[level - 1] + '风险'
}
function riskColor(level: number) {
  return level === 0 ? '#A3B4BC' : colors[level - 1]!
}
const specialCount = computed(() => data.value.features.filter(({ properties: p }) =>
  p.specialReason).length)
const pendingCount = computed(() => data.value.features.filter(f => f.properties.level === 0).length)
function locate(id: string) {
  const feature = data.value.features.find(item => item.id === id)
  if (!viewer || !feature) return
  if (overview.value) center()
  selected.value = id
  searching.value = false

  const positions = Cartesian3.fromDegreesArray(feature.geometry.coordinates.flat())
  const lengths = positions.slice(1).map((end, i) => Cartesian3.distance(positions[i]!, end))
  const length = lengths.reduce((sum, edge) => sum + edge, 0)
  let remaining = length / 2
  let midpoint = positions[0]!
  for (const [i, edge] of lengths.entries()) {
    if (remaining <= edge && edge > 0) {
      midpoint = Cartesian3.lerp(positions[i]!, positions[i + 1]!, remaining / edge, new Cartesian3())
      break
    }
    remaining -= edge
  }
  const ground = Cartographic.fromCartesian(midpoint)
  const height = viewer.scene.globe.getHeight(ground) ?? 0
  const focus = Cartesian3.fromRadians(ground.longitude, ground.latitude, height)
  const range = Math.min(420, Math.max(240, length * 1.4))
  viewer.camera.cancelFlight()
  viewer.camera.flyToBoundingSphere(new BoundingSphere(focus, 1), {
    duration: 0.7,
    offset: new HeadingPitchRange(0, -Math.PI / 3, range),
  })
}
function zoom(direction: number) {
  if (!viewer) return
  const camera = viewer.camera
  camera.cancelFlight()
  const distance = Math.max(1, camera.positionCartographic.height * 0.4)
  if (direction > 0) camera.zoomIn(distance)
  else camera.zoomOut(distance)
  viewer.scene.requestRender()
}
function north() {
  if (!viewer) return
  const camera = viewer.camera
  camera.cancelFlight()
  camera.setView({orientation:{heading:0, pitch:camera.pitch, roll:0}})
  viewer.scene.requestRender()
}
async function applyTerrain() {
  const map = viewer
  if (!map || !terrainAvailable) return
  try {
    if (terrainEnabled.value) {
      terrain ??= createWorldTerrainAsync()
      const provider = await terrain
      if (viewer !== map || !terrainEnabled.value) return
      map.terrainProvider = provider
    } else map.terrainProvider = new EllipsoidTerrainProvider()
    map.scene.requestRender()
  } catch {
    terrain = undefined
    if (viewer === map && terrainEnabled.value) {
      terrainEnabled.value = false
      notice.value = '地形加载失败，可重新开启地形重试。'
    }
  }
}
watch(terrainEnabled, applyTerrain)
const origin = ref('')
const destination = ref('')
const routeInfo = ref('')
const showRoutePanel = ref(false)
const routeEntities: string[] = []
const streetNames = computed(() => new Map(data.value.features.map(f => [f.id,f.properties.name])))
function clearRoute() {
  for (const id of routeEntities.splice(0)) viewer?.entities.removeById(id)
  routeInfo.value = ''

  viewer?.scene.requestRender()
}
function endpoint(which: 'start' | 'end') {
  clearRoute()
  showRoutePanel.value = true
  if (which === 'start') origin.value = selected.value
  else destination.value = selected.value
  selected.value = ''
  if (!origin.value || !destination.value || !viewer) return
  if (origin.value === destination.value) { routeInfo.value = '请选择两个不同街段。'; return }
  const path = findRoute(data.value.features, origin.value, destination.value)
  if (!path.length) { routeInfo.value = '当前区域没有符合条件的路线。已避开' + (specialCount.value ? '特殊道路、' : '') + '待核验街段和局部峰值水深达到 0.30 米的街段。'; return }
  const positions = Cartesian3.fromDegreesArray([path[0]!.a,...path.map(e=>e.b)].flat())
  const line = viewer.entities.add({polyline:{positions,clampToGround:true,width:9,zIndex:4,material:Color.fromCssColorString('#087dc0')}})
  routeEntities.push(line.id)
  let sinceArrow=Infinity
  let lastName=''
  for(const e of path) {
    const newName=e.name!==lastName
    sinceArrow+=e.length
    if(newName || sinceArrow>=85) {
      const segment=Cartesian3.fromDegreesArray([...e.a,...e.b])
      const mark=viewer.entities.add({position:segment[0],polyline:{positions:segment,width:13,zIndex:5,clampToGround:true,
        material:new PolylineArrowMaterialProperty(Color.fromCssColorString('#82e7ff'))},
        label:newName ? {text:e.name,font:'bold 14px sans-serif',style:LabelStyle.FILL_AND_OUTLINE,outlineWidth:3,
          pixelOffset:new Cartesian2(0,-18),heightReference:HeightReference.CLAMP_TO_GROUND,disableDepthTestDistance:Infinity}:undefined})
      routeEntities.push(mark.id)
      sinceArrow=0
    }

    lastName=e.name
  }
  for(const [text,pos] of [['起',positions[0]!],['终',positions[positions.length-1]!]] as const) {
    const pin=viewer.entities.add({position:pos,label:{text,font:'bold 20px sans-serif',showBackground:true,
      backgroundColor:Color.fromCssColorString(text==='起'?'#14724d':'#b12f40'),pixelOffset:new Cartesian2(0,14),
      heightReference:HeightReference.CLAMP_TO_GROUND,disableDepthTestDistance:Infinity}})
    routeEntities.push(pin.id)
  }
  routeInfo.value = '情景绕行 · '+Math.round(path.reduce((sum,e)=>sum+e.length,0))+' 米'
  viewer.camera.flyToBoundingSphere(BoundingSphere.fromPoints(positions),{duration:.7,offset:new HeadingPitchRange(0,-Math.PI/2,Math.max(180,BoundingSphere.fromPoints(positions).radius*4))})
}
function resetEndpoints() {
  showRoutePanel.value = false
  clearRoute()
  origin.value = ''
  destination.value = ''
}
const hkMaps = { dem, rain, slope: slopeMap }
const activeMap = ref<LocalMapKind>()
const thematic = computed(() => activeMap.value
  ? (isFutian.value ? futianMaps.layers : hkMaps)[activeMap.value] : undefined)
const isSlope = computed(() => activeMap.value === 'slope')
const isRain = computed(() => activeMap.value === 'rain')
const ticks = computed(() => {
  if (isFutian.value && activeMap.value) return futianMaps.layers[activeMap.value].ticks
  if (isSlope.value) return [0, 15, 30, 45, slopeMap.maximum]
  if (isRain.value) return [rain.minimum, 250, 450, 650, rain.maximum]
  return [dem.minimum, 200, 450, 700, dem.maximum]
})
const mapTitle = computed(() => isSlope.value ? '地表坡度（°）' : isRain.value ? '累计降雨（毫米）' : '地面高程（米）')
const overview = ref(false)
const mapScope = () => isFutian.value ? 'futian' : 'hk'
const mapExtent = computed(() => {
  const [w,s,e,n] = isFutian.value ? futianMaps.bounds : dem.bounds
  return Rectangle.fromDegrees(w!, s!, e!, n!)
})
function createLocal(kind: LocalMapKind) {
  const source = isFutian.value ? futianMaps : hkMaps[kind]
  return new UrlTemplateImageryProvider({
    url: import.meta.env.BASE_URL + 'flood/' + mapScope() + '-' + kind + '/{z}-{x}-{y}.png',
    tilingScheme: new GeographicTilingScheme({
      rectangle: mapExtent.value, numberOfLevelZeroTilesX: 1, numberOfLevelZeroTilesY: 1,
    }),
    rectangle: mapExtent.value, tileWidth: source.width, tileHeight: source.height,
    maximumLevel: source.maxLevel, hasAlphaChannel: false, enablePickFeatures: false,
    credit: isFutian.value ? 'LarNO · 深圳福田研究区' : kind === 'rain' ? '雨量 © 香港土力工程处 · 陆地范围 © 香港规划署' : '高程 © 香港地政总署 · 陆地范围 © 香港规划署',
  })
}
function onMapChange(kind: BasemapKind) {
  activeMap.value = localMap(kind) ? kind : undefined
  if (overview.value && !thematic.value) center()
}
function showOverview() {
  if (!viewer) return
  viewer.camera.cancelFlight()
  searching.value = showRoutePanel.value = false
  selected.value = ''
  overview.value = true
  viewer.entities.show = false
  viewer.camera.setView({destination: mapExtent.value})
  viewer.scene.requestRender()
}
function center() {
  overview.value = false
  if (viewer) viewer.entities.show = true
  viewer?.camera.cancelFlight()
  const [w,s,e,n] = data.value.bbox
  viewer?.camera.setView({destination: Rectangle.fromDegrees(w,s,e,n)})
}
function draw() {
  if (!viewer) return
  viewer.entities.removeAll()
  selected.value = ''
  for (const f of data.value.features) {
    viewer.entities.add({id:f.id, polyline:{
      positions:Cartesian3.fromDegreesArray(f.geometry.coordinates.flat()), width: f.properties.specialReason ? 4 : 5, clampToGround:true,
      material:Color.fromCssColorString(riskColor(f.properties.level))
    }})
  }
  for (const p of data.value.observations) {
    viewer.entities.add({id:'survey-'+p.id, show:showPoints.value, position:Cartesian3.fromDegrees(p.lon,p.lat),
      point:{heightReference:HeightReference.CLAMP_TO_GROUND,pixelSize:11,color:Color.WHITE,outlineColor:Color.BLACK,outlineWidth:2,disableDepthTestDistance:Infinity}})
  }
  center()
  viewer.scene.requestRender()
}
const selectionBorderId = 'selected-street-border'
watch(selected, (id, previous) => {
  if (!viewer) return
  viewer.entities.removeById(selectionBorderId)
  const oldLine = viewer.entities.getById(previous)?.polyline
  if (oldLine) oldLine.zIndex = new ConstantProperty(0)
  const line = viewer.entities.getById(id)?.polyline
  if (line) {
    // Stack the original risk line above a wider ground-clamped stroke.
    line.zIndex = new ConstantProperty(2)
    viewer.entities.add({ id: selectionBorderId, polyline: {
      positions: line.positions, width: 10, clampToGround: true, zIndex: 1,
      material: Color.fromCssColorString(road.value?.level === 0 ? '#B87820' : '#fff5d7'),
    } })
  }
  viewer.scene.requestRender()
})
watch(current, (next, previous) => {
  const cityChanged = (next.key === 'futian') !== (previous.key === 'futian')
  if (cityChanged && activeMap.value) void basemap.value?.setBasemap(activeMap.value)
  resetEndpoints()
  query.value = ''
  searching.value = false
  draw()
})
watch(showPoints, visible => {
  for (const p of data.value.observations) {
    const entity = viewer?.entities.getById('survey-'+p.id)
    if (entity) entity.show = visible
  }
  if (!visible && point.value) selected.value = ''
  viewer?.scene.requestRender()
})
onMounted(() => {
  try {
    viewer = new Viewer(host.value!, {baseLayer:false, baseLayerPicker:false, animation:false, timeline:false,
      geocoder:false, homeButton:false, sceneModePicker:false, navigationHelpButton:false, fullscreenButton:false,
      infoBox:false, selectionIndicator:false, requestRenderMode:true})
    viewer.scene.globe.baseColor = Color.fromCssColorString('#344452')
    // Cesium stretches the bottom imagery layer to the globe. Put a solid backdrop
    // under regional rasters so their pixels stay inside the georeferenced rectangle.
    const backdrop = document.createElement('canvas')
    backdrop.width = backdrop.height = 16
    const brush = backdrop.getContext('2d')!
    brush.fillStyle = '#e7edf2'
    brush.fillRect(0, 0, 16, 16)
    viewer.imageryLayers.addImageryProvider(new UrlTemplateImageryProvider({
      url: backdrop.toDataURL(), maximumLevel: 0, enablePickFeatures: false,
      tileWidth: 16, tileHeight: 16, tilingScheme: new GeographicTilingScheme(),
    }))
    viewer.screenSpaceEventHandler.setInputAction((event: {position: Cartesian2}) => {
      searching.value = false
      const picked = viewer?.scene.pick(event.position)?.id?.id ?? ''
      if (picked !== selectionBorderId) selected.value = picked
    }, ScreenSpaceEventType.LEFT_CLICK)
    draw()
    basemap.value = createBasemapSwitcher(viewer, {...import.meta.env, VITE_BASEMAP_PROVIDER:import.meta.env.VITE_BASEMAP_PROVIDER}, () => !!viewer, msg => notice.value = msg, createLocal, mapScope, 1)
    viewer.camera.changed.addEventListener(() => { heading.value = viewer?.camera.heading ?? 0 })
    void basemap.value.setBasemap('imagery').then(applyTerrain).catch(() => notice.value = '底图加载失败，仍可查看街段。')
  } catch (error) { notice.value = '地图加载失败：' + String(error) }
})
onBeforeUnmount(() => { basemap.value?.destroy(); viewer?.destroy(); viewer = undefined })
</script>
<template>
  <section class="flood-workspace">
  <header class="flood-heading"><a href="#/simulation">← 专题入口</a><h1>内涝风险</h1></header>
  <div class="layout">
    <aside class="panel">
      <label for="flood-region">区域</label>
      <select id="flood-region" v-model="current"><option v-for="s in scenarios" :key="s.region" :value="s">{{ s.region }}</option></select>
      <section v-if="thematic" class="dem-legend" :aria-label="mapTitle">
        <header><strong>{{ mapTitle }}</strong>
          <button @click="overview ? center() : showOverview()">{{ overview ? '返回所选区域' : isFutian ? '查看研究区' : '查看全港' }}</button>
        </header>
        <div class="dem-scale" :style="{background: 'linear-gradient(to right,' + thematic.colors.join(',') + ')'}"></div>
        <div class="dem-labels">
          <span v-for="tick in ticks" :key="tick"
            :style="{left: (tick - thematic.minimum) * 100 / (thematic.maximum - thematic.minimum) + '%'}">{{ isSlope && tick === thematic.maximum ? '≥' : '' }}{{ tick }}</span>
        </div>
        <template v-if="isFutian">
          <b class="rain-period">{{ isRain ? '第 ' + futianMaps.event + ' 场降雨 · 6 小时累计' : isSlope ? '地表坡度 · 非道路纵坡' : '模型地表高程 · 基准待核验' }}</b>
          <small>LarNO 福田研究区 · {{ futianMaps.gridMetres }} 米网格，灰色为无数据区域。位置配准待核验。</small>
        </template>
        <template v-else-if="isRain">
          <b class="rain-period">2023 年 9 月 7–8 日 · 两日累计</b>
          <small>香港土力工程处 · {{ rain.stationCount }} 站历史雨量插值。街段风险仍按 60 分钟 {{ hkDesign.scenario.rainMm }} 毫米设计暴雨计算。</small>
        </template>
        <small v-else-if="isSlope">香港地政总署 · 5 米高程网格计算。颜色越深，地表越陡。街段详情显示周边平均坡度。</small>
        <small v-else>香港地政总署 · 5 米网格 · 香港主水平基准</small>
      </section>
      <p v-if="overview">{{ isFutian ? '福田研究区' : '全港' }}{{ isSlope ? '坡度' : isRain ? '降雨' : '高程' }}概览，已暂时隐藏街段和调查点。</p>
      <template v-else>
      <h3>街段风险等级</h3>
      <p v-if="isFutian">福田部分街段的降雨情景预测，位置配准待核验。仅供研究展示，不能用于实时导航。</p>
      <p v-else>设计暴雨模拟 · {{ hkDesign.scenario.rainMinutes }} 分钟降雨 {{ hkDesign.scenario.rainMm }} 毫米。仅供情景展示，不代表实时路况。</p>
      <p>按沿线长度计算平均{{ isFutian ? '预测' : '模拟' }}水深，乘以道路等级权重，按{{ isFutian ? '福田历史降雨模拟样本' : '香港水深覆盖区' }}的自然断点分级。</p>
      <div v-for="(label,i) in labels" :key="label" class="legend"><i :style="{background:colors[i]}"></i><b>{{ label }}</b><span>{{ i === 4 ? '> ' + data.limits[3] : (i ? '(' + data.limits[i-1] : '[0') + ', ' + data.limits[i] + ']' }}</span></div>
      <div v-if="specialCount" class="legend"><i class="pending-swatch" :style="{background:riskColor(0)}"></i><b>特殊道路</b><span>{{ specialCount }} 段</span></div>
      <div v-if="pendingCount > specialCount" class="legend"><i class="pending-swatch" :style="{background:riskColor(0)}"></i><b>路面水深待核验</b><span>{{ pendingCount - specialCount }} 段</span></div>
      <p>{{ isFutian ? '共' : '当前显示' }} {{ data.features.length }} 段，其中 {{ data.features.length - pendingCount }} 段参与评级。</p>
      <p v-if="current.key === 'full-extent'">可评级街段中，沿线模拟水深全为零的也参与分级，归入“很低”。</p>
      <label v-if="data.observations.length"><input v-model="showPoints" type="checkbox"> {{ isDesign ? '显示历史调查记录' : '显示调查记录' }}（{{ data.observations.length }} 条）</label>

      <section v-if="point"><h3>调查记录 {{ point.id }}</h3><p>调查水深 {{ point.observed }} 米<template v-if="!isDesign"><br>模拟水深 {{ point.simulated }} 米</template><template v-else><br>历史暴雨记录，与当前设计降雨不同。</template></p></section>
      <p v-if="!road && !point">点击彩色街段可查看风险等级和水深。</p>
      <small>路网 © OpenStreetMap contributors ·
        <template v-if="isFutian">基于 <a href="https://doi.org/10.6084/m9.figshare.30529031" target="_blank" rel="noopener">LarNO</a> 的水深预测</template>
        <template v-else>CADDIES 地表模拟 · 香港地政总署、规划署、渠务署及运输署 · Copernicus DEM · <a href="https://zenodo.org/records/15226732" target="_blank" rel="noopener">历史调查 · CC BY 4.0</a></template>
      </small>
      </template>
      <p v-if="notice" role="status">{{ notice }}</p>
    </aside>
    <div class="map panel">
      <div ref="host" class="canvas-host" aria-label="街段内涝风险地图"></div>
      <BasemapSwitcher :controller="basemap" :vector-available="vectorAvailable" relief local-maps :grid-metres="isFutian ? futianMaps.gridMetres : 5" storage-prefix="flood." @changed="onMapChange" />
      <div class="query-toggle">
        <button class="panel" @click="overview && center(); showRoutePanel = searching || !!road || !showRoutePanel; searching = false; selected = ''">车辆避险路线</button>
        <button class="panel" :aria-expanded="searching" @click="searching = !searching"><Search :size="17"/>对象查询</button>
      </div>
      <MapToolbar navigation-only :heading="heading" :is2-d="false" @north="north" @zoom="zoom" @home="center" />
      <section v-if="searching" class="road-detail panel" aria-label="街道查询">
        <header><strong>街道查询</strong><button aria-label="关闭查询" @click="searching = false">×</button></header>
        <input v-model="query" aria-label="搜索街道" placeholder="输入街道名称或街段编号" @keydown.esc="searching = false">
        <p>{{ results.length ? '匹配街段：' + results.length : '当前区域没有匹配的街段' }}</p>
        <button v-for="f in results.slice(0, resultLimit)" :key="f.id" class="street-result" @click="locate(f.id)">
          <strong>{{ f.properties.name }}</strong> · {{ f.properties.specialReason ? '特殊道路' : riskLabel(f.properties.level, f.properties.structure) }}
          <small>{{ f.id }}</small>
        </button>
        <button v-if="results.length > resultLimit" @click="resultLimit += 50">显示更多街段</button>
      </section>
      <section v-else-if="road" class="road-detail panel" aria-labelledby="road-detail-title">
        <header><strong>街段详情</strong><button type="button" aria-label="关闭街段详情" @click="selected = ''">×</button></header>
        <h2 id="road-detail-title">{{ road.name }}</h2>
        <template v-if="specialReason">
          <p>{{ current.region }} · 特殊道路</p>
          <p class="reason">{{ specialReason }}该街段不参与洪涝风险评级。</p>
        </template>
        <template v-else>
          <p>{{ current.region }} · {{ isFutian ? '情景预测' : '情景模拟' }}</p>
          <p class="reason">{{ explanation }}</p>
          <div v-if="eligible(data.features.find(f => f.id === selected)!)">
            <button @click="endpoint('start')">设为起点</button>
            <button @click="endpoint('end')">设为终点</button>
          </div>
          <p v-else-if="estimateOnly">该街段暂不纳入车辆避险路线。</p>
          <p v-else>该街段不满足本情景的车辆通行条件。</p>
          <dl>
            <div><dt>风险等级</dt><dd><i :class="{ 'pending-swatch': road.level === 0 }" :style="{ background: riskColor(road.level) }"></i>{{ riskLabel(road.level, road.structure) }}</dd></div>
            <div v-if="road.level === 0"><dt>核验原因</dt><dd>{{ [missingReason, road.structure === 'bridge' ? '桥面与地表高程不同' : road.structure === 'tunnel' ? '地下通道' : road.structure === 'layer' ? '非零道路层级' : '', road.cover_type === 'limited' ? '部分覆盖结构' : road.cover_type === 'yes' ? '有覆盖结构' : '', road.post_event ? (isFutian ? '道路日期晚于暴雨（' : '道路日期待核验（') + road.post_event + '）' : '', road.audit_flag ? '极值复核名单' : ''].filter(Boolean).join('、') }}</dd></div>
            <template v-if="depthPending">
              <div><dt>长度加权平均水深</dt><dd>待核验</dd></div>
              <div><dt>局部模拟峰值水深</dt><dd>待核验</dd></div>
            </template>
            <div v-if="road.depth_m != null"><dt>{{ road.level ? '长度加权平均水深' : '原始格网沿线平均水深' }}</dt><dd>{{ road.depth_m.toFixed(3) }} 米</dd></div>
            <div v-if="road.peak_m != null"><dt>{{ road.level ? (isFutian ? '局部预测峰值水深' : '局部模拟峰值水深') : '原始格网局部峰值' }}</dt><dd>{{ road.peak_m.toFixed(3) }} 米</dd></div>
            <template v-if="local">
              <div><dt>沿线 6 小时累计雨量</dt><dd>{{ local.rainTotal.toFixed(1) }} 毫米</dd></div>
              <div><dt>沿线最强 1 小时雨量</dt><dd>{{ local.rainHour.toFixed(1) }} 毫米</dd></div>
              <div><dt>与周边平均地势相比</dt><dd>{{ Math.abs(local.relative) < 0.05 ? '基本持平' : (local.relative < 0 ? '低 ' : '高 ') + Math.abs(local.relative).toFixed(1) + ' 米' }}</dd></div>
            </template>
            <div v-else-if="isDesign"><dt>{{ hkDesign.scenario.rainMinutes }} 分钟设计雨量</dt><dd>{{ hkDesign.scenario.rainMm }} 毫米</dd></div>
            <div v-if="slope != null"><dt>周边地表平均坡度</dt><dd>{{ slope.toFixed(1) }}°</dd></div>
            <div><dt>道路权重</dt><dd>{{ road.weight }}</dd></div>
            <div v-if="road.level && !depthPending"><dt>街段风险指数</dt><dd>{{ road.score }}</dd></div>
          </dl>
          <small>{{ isFutian ? '雨量取沿线网格平均值。地势与周边 220 米范围的平均高程比较。' : '采用均匀设计降雨，排水能力为估算值。' }}地表坡度与路面坡度可能不同。</small>
        </template>
      </section>
      <section v-else-if="showRoutePanel" class="road-detail panel" aria-label="车辆避险路线">
        <header><strong>车辆避险路线</strong><button aria-label="关闭路线详情" @click="showRoutePanel = false">×</button></header>
        <p v-if="!origin || !destination">点击或查询街段，在详情中设置起点和终点。</p>
        <dl>
          <div><dt>起点</dt><dd>{{ streetNames.get(origin) || '待选择' }}</dd></div>
          <div><dt>终点</dt><dd>{{ streetNames.get(destination) || '待选择' }}</dd></div>
        </dl>
        <p v-if="routeInfo" role="status">{{ routeInfo }}</p>
        <button v-if="origin || destination" @click="resetEndpoints">清除路线</button>
      </section>
    </div>
  </div>
  </section>
</template>
<style scoped>
.flood-workspace { position: absolute; inset: 80px 16px 16px; display: flex; flex-direction: column; gap: 12px; color: var(--text); font-size: 14px; }
.flood-heading { display: flex; align-items: center; gap: 18px; flex-shrink: 0; padding: 0 4px; }
.flood-heading h1 { margin: 0; font-size: 20px; font-weight: 650; }
button { min-height: 40px; padding: 8px 12px; gap: 6px; border-radius: 5px; }
input, select { width: 100%; min-width: 0; min-height: 40px; border: 1px solid var(--line); border-radius: 5px; padding: 8px 10px; color: var(--text); background: white; font: inherit; }
label { display: block; font-size: 12px; margin: 12px 0 6px; }
button:focus-visible, input:focus-visible, select:focus-visible { outline: 2px solid var(--blue); outline-offset: 2px; }
@media(max-width:650px) { .flood-workspace { inset: 76px 8px 8px; overflow: auto; } }

.layout{display:flex;flex:1;gap:12px;min-height:0}.map{position:relative;flex:1;min-width:0;overflow:hidden}aside{width:min(320px,36%);padding:18px;overflow:auto;background:white}p,small{line-height:1.6;color:#475569}.legend{display:flex;align-items:center;gap:10px;margin:8px 0}.legend i{width:22px;height:5px;border-radius:3px}.legend span{margin-left:auto;font-variant-numeric:tabular-nums}aside input[type=checkbox]{width:auto;min-height:0}.flood-heading a{color:#2655ab}aside button{background:#edf3ff;color:#234781}
@media(max-width:650px){.layout{flex-direction:column}aside{width:auto;max-height:35vh}.map{min-height:320px}}
.canvas-host { position: absolute; inset: 0; }
.dem-legend { margin: 14px 0; padding: 12px; border: 1px solid #dbe4ed; background: #f7faff; border-radius: 9px; }
.dem-legend header { display:flex; align-items:center; justify-content:space-between; }
.dem-legend button { background:white; border:1px solid #c8d8f7; border-radius:6px; color:var(--blue); font-size:12px; padding:4px 7px; }
.dem-scale { height:12px; border-radius:3px; margin:12px 0 4px; }
.dem-labels { position:relative; height:16px; font:12px system-ui; font-variant-numeric:tabular-nums; margin-bottom:6px; }
.dem-labels span { position:absolute; transform:translateX(-50%); }
.dem-labels span:first-child { transform:none; }
.dem-labels span:last-child { transform:translateX(-100%); }
.rain-period { display:block; font-size:12px; margin:5px 0 2px; color:#205595; }
.dem-legend small { font-size:11px; color:#536780; }
.map .basemap-switcher { --basemap-bottom: 28px; right: 12px; }
@media (min-width: 900px) { .map .road-detail { right: 124px; } }
@media (max-width: 899px) { .map:has(.road-detail) .basemap-switcher:not(.expanded) { z-index: 2; } }
.road-detail { position: absolute; top: 62px; right: 74px; width: min(340px, calc(100% - 86px)); max-height: calc(100% - 74px); z-index: 3; box-sizing: border-box; overflow: auto; padding: 16px; background: white; }
.road-detail header, .road-detail dl div { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.road-detail button { color: #475569; background: transparent; font-size: 20px; }
.road-detail h2 { margin: 12px 0 4px; font-size: 19px; }
.road-detail p { margin: 0 0 12px; }
.road-detail .reason { padding: 8px 10px; background: #f2f7ff; border-radius: 6px; font-size: 14px; color: #27446b; }
.road-detail dl { margin: 0; }
.road-detail dl div { padding: 10px 0; border-top: 1px solid var(--line); }
.road-detail dt { color: #475569; }
.road-detail dd { margin: 0; font-variant-numeric: tabular-nums; }
.road-detail dd i { display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 6px; }
.pending-swatch { box-shadow: 0 0 0 1px #94a3b8; }
.query-toggle button { display:flex; align-items:center; background:white; color:#2456b7; }
.query-toggle { gap:6px; position:absolute; top:12px; right:12px; display:flex; align-items:center; background:white; color:#2456b7; }
.street-result { display:block; width:100%; text-align:left; border-top:1px solid var(--line); background:white; }
.street-result:hover, .street-result:focus-visible { background:#edf3ff; }
.street-result small { display:block; }
</style>
