<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { ConstantProperty, Cartesian2, PolylineArrowMaterialProperty, LabelStyle, Cartesian3, Cartographic, BoundingSphere, HeadingPitchRange, EllipsoidTerrainProvider, createWorldTerrainAsync, HeightReference, type TerrainProvider, Color, Rectangle, ScreenSpaceEventType, Viewer } from 'cesium'
import { createBasemapSwitcher } from '../map/basemap'
import { eligible, findRoute } from './floodRoute'
import MapToolbar from '../components/map/MapToolbar.vue'
import { useTerrainSetting } from '../composables/useTerrainSetting'
import { Search } from '@lucide/vue'
import pilot from './wong-tai-sin.json'

import kwunTong from './kwun-tong.json'
import mongKok from './mong-kok.json'
import diamondHill from './diamond-hill.json'

import fullExtent from './full-extent.json'

const scenarios = [
  { region: '香港 · 水深覆盖区', data: fullExtent },
  { region: '香港 · 黄大仙', data: pilot },
  { region: '香港 · 观塘', data: kwunTong },
  { region: '香港 · 旺角', data: mongKok },
  { region: '香港 · 钻石山', data: diamondHill },
]
const current = shallowRef(scenarios[0]!)
const data = computed(() => current.value.data)
const labels = ['很低', '低', '中', '高', '很高']
const colors = ['#5cbac5', '#a1d76a', '#ffdc65', '#ff9345', '#ec4562']
const host = ref<HTMLDivElement>()
const selected = ref('')
const road = computed(() => data.value.features.find(f => f.id === selected.value)?.properties)
const point = computed(() => data.value.observations.find(p => 'survey-'+p.id === selected.value))
const showPoints = ref(false)
const notice = ref('')
let viewer: Viewer | undefined
let basemap: ReturnType<typeof createBasemapSwitcher> | undefined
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
  return level === 0 ? '#808995' : colors[level - 1]!
}
const pendingCount = computed(() => data.value.features.filter(f => f.properties.level === 0).length)
function locate(id: string) {
  const feature = data.value.features.find(item => item.id === id)
  if (!viewer || !feature) return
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
  if (!path.length) { routeInfo.value = '当前区域没有符合条件的路线。已避开待核验街段和局部模拟峰值水深达到 0.30 米的街段。'; return }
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
function center() {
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
      positions:Cartesian3.fromDegreesArray(f.geometry.coordinates.flat()), width:5, clampToGround:true,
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
      material: Color.fromCssColorString('#fff5d7'),
    } })
  }
  viewer.scene.requestRender()
})
watch(current, () => { resetEndpoints(); query.value = ''; searching.value = false; draw() })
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
    viewer.screenSpaceEventHandler.setInputAction((event: {position: Cartesian2}) => {
      searching.value = false
      const picked = viewer?.scene.pick(event.position)?.id?.id ?? ''
      if (picked !== selectionBorderId) selected.value = picked
    }, ScreenSpaceEventType.LEFT_CLICK)
    draw()
    basemap = createBasemapSwitcher(viewer, {...import.meta.env, VITE_BASEMAP_PROVIDER:import.meta.env.VITE_BASEMAP_PROVIDER}, () => !!viewer, msg => notice.value = msg)
    viewer.camera.changed.addEventListener(() => { heading.value = viewer?.camera.heading ?? 0 })
    void basemap.setBasemap('imagery').then(applyTerrain).catch(() => notice.value = '底图加载失败，仍可查看街段。')
  } catch (error) { notice.value = '地图加载失败：' + String(error) }
})
onBeforeUnmount(() => { basemap?.destroy(); viewer?.destroy(); viewer = undefined })
</script>
<template>
  <section class="flood-workspace">
  <header class="flood-heading"><a href="#/simulation">← 专题入口</a><h1>内涝风险</h1></header>
  <div class="layout">
    <aside class="panel">
      <label for="flood-region">区域</label>
      <select id="flood-region" v-model="current"><option v-for="s in scenarios" :key="s.region" :value="s">{{ s.region }}</option></select>
      <h3>街段风险等级</h3>
      <p>本次暴雨情景下的相对风险等级</p>
      <p>按沿线长度计算平均模拟水深，乘以道路等级权重，各区域统一采用水深覆盖区的自然断点分级。</p>
      <div v-for="(label,i) in labels" :key="label" class="legend"><i :style="{background:colors[i]}"></i><b>{{ label }}</b><span>{{ i === 4 ? '> ' + data.limits[3] : (i ? '(' + data.limits[i-1] : '[0') + ', ' + data.limits[i] + ']' }}</span></div>
      <div class="legend"><i :style="{background:riskColor(0)}"></i><b>路面水深待核验</b><span>{{ pendingCount }} 段</span></div>
      <p>共 {{ data.features.length }} 段，其中 {{ data.features.length - pendingCount }} 段参与评级。</p>
      <p v-if="current.data === fullExtent">可评级街段中，沿线模拟水深全为零的也参与分级，归入“很低”。</p>
      <label><input v-model="showPoints" type="checkbox"> 显示调查记录（{{ data.observations.length }} 条）</label>

      <section v-if="point"><h3>调查记录 {{ point.id }}</h3><p>调查水深 {{ point.observed }} 米<br>模拟水深 {{ point.simulated }} 米</p></section>
      <p v-if="!road && !point">点击彩色街段可查看风险等级和水深。</p>
      <small>路网 © OpenStreetMap contributors · 水深及调查数据 <a href="https://zenodo.org/records/15226732" target="_blank" rel="noopener">Zenodo · CC BY 4.0</a></small>
      <p v-if="notice" role="status">{{ notice }}</p>
    </aside>
    <div class="map panel">
      <div ref="host" class="canvas-host" aria-label="街段内涝风险地图"></div>
      <div class="query-toggle">
        <button class="panel" @click="showRoutePanel = searching || !!road || !showRoutePanel; searching = false; selected = ''">车辆避险路线</button>
        <button class="panel" :aria-expanded="searching" @click="searching = !searching"><Search :size="17"/>对象查询</button>
      </div>
      <MapToolbar navigation-only :heading="heading" :is2-d="false" @north="north" @zoom="zoom" @home="center" />
      <section v-if="searching" class="road-detail panel" aria-label="街道查询">
        <header><strong>街道查询</strong><button aria-label="关闭查询" @click="searching = false">×</button></header>
        <input v-model="query" aria-label="搜索街道" placeholder="输入街道名称或街段编号" @keydown.esc="searching = false">
        <p>{{ results.length ? '匹配街段：' + results.length : '当前区域没有匹配的街段' }}</p>
        <button v-for="f in results.slice(0, resultLimit)" :key="f.id" class="street-result" @click="locate(f.id)">
          <strong>{{ f.properties.name }}</strong> · {{ riskLabel(f.properties.level, f.properties.structure) }}
          <small>{{ f.id }}</small>
        </button>
        <button v-if="results.length > resultLimit" @click="resultLimit += 50">显示更多街段</button>
      </section>
      <section v-else-if="road" class="road-detail panel" aria-labelledby="road-detail-title">
        <header><strong>街段详情</strong><button type="button" aria-label="关闭街段详情" @click="selected = ''">×</button></header>
        <h2 id="road-detail-title">{{ road.name }}</h2>
        <p>{{ current.region }}</p>
        <div v-if="eligible(data.features.find(f => f.id === selected)!)">
          <button @click="endpoint('start')">设为起点</button>
          <button @click="endpoint('end')">设为终点</button>
        </div>
        <p v-else>该街段不满足本情景的车辆通行条件。</p>
        <dl>
          <div><dt>风险等级</dt><dd><i :style="{ background: riskColor(road.level) }"></i>{{ riskLabel(road.level, road.structure) }}</dd></div>
          <div v-if="road.level === 0"><dt>核验原因</dt><dd>{{ [road.structure === 'bridge' ? '桥面与地表高程不同' : road.structure === 'tunnel' ? '地下通道' : road.structure === 'layer' ? '非零道路层级' : '', road.cover_type === 'limited' ? '部分覆盖结构' : road.cover_type === 'yes' ? '有覆盖结构' : '', road.post_event ? '道路日期晚于暴雨（' + road.post_event + '）' : '', road.audit_flag ? '极值复核名单' : ''].filter(Boolean).join('、') }}</dd></div>
          <div><dt>{{ road.level ? '长度加权平均水深' : '原始格网沿线平均水深' }}</dt><dd>{{ road.depth_m.toFixed(3) }} 米</dd></div>
          <div><dt>{{ road.level ? '局部模拟峰值水深' : '原始格网局部峰值' }}</dt><dd>{{ road.peak_m.toFixed(3) }} 米</dd></div>
          <div><dt>道路权重</dt><dd>{{ road.weight }}</dd></div>
          <div v-if="road.level"><dt>街段风险指数</dt><dd>{{ road.score }}</dd></div>
        </dl>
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
.road-detail { position: absolute; top: 62px; right: 74px; width: min(340px, calc(100% - 86px)); max-height: calc(100% - 74px); z-index: 3; box-sizing: border-box; overflow: auto; padding: 16px; background: white; }
.road-detail header, .road-detail dl div { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.road-detail button { color: #475569; background: transparent; font-size: 20px; }
.road-detail h2 { margin: 12px 0 4px; font-size: 19px; }
.road-detail p { margin: 0 0 12px; }
.road-detail dl { margin: 0; }
.road-detail dl div { padding: 10px 0; border-top: 1px solid var(--line); }
.road-detail dt { color: #475569; }
.road-detail dd { margin: 0; font-variant-numeric: tabular-nums; }
.road-detail dd i { display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 6px; }
.query-toggle button { display:flex; align-items:center; background:white; color:#2456b7; }
.query-toggle { gap:6px; position:absolute; top:12px; right:12px; display:flex; align-items:center; background:white; color:#2456b7; }
.street-result { display:block; width:100%; text-align:left; border-top:1px solid var(--line); background:white; }
.street-result:hover, .street-result:focus-visible { background:#edf3ff; }
.street-result small { display:block; }
</style>
