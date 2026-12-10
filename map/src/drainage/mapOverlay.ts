import {
  BoundingSphere, Cartesian2, Cartesian3, Color, ColorMaterialProperty, ConstantPositionProperty, ConstantProperty,
  CustomDataSource, HeadingPitchRange, HeightReference, LabelStyle, PolygonHierarchy, PolylineGlowMaterialProperty, PolylineArrowMaterialProperty, PolylineDashMaterialProperty,
} from 'cesium'
import type { Entity, Viewer } from 'cesium'
import type { GeometryDocument } from '../layers/types'
import type { DrainageFrame, DrainageModel, DrainageRun, SchemeId } from './types'
import { cumulativeLengths, locateProgress } from './flowPath.ts'
import { createDrainage3d } from './network3d.ts'
import type { DrainagePresentation } from './presentationScale.ts'
import { buildResultTour } from './resultTour.ts'
import { createResultTourPlayer, type ResultTourState } from './resultTourPlayer.ts'

const cyan = Color.fromCssColorString('#22d3ee')
const blue = Color.fromCssColorString('#38bdf8')
const amber = Color.fromCssColorString('#fb923c')
const purple = Color.fromCssColorString('#a78bfa')
const green = Color.fromCssColorString('#34d399')
const subnetworkColors = ['#22d3ee', '#facc15', '#f472b6', '#60a5fa', '#a3e635', '#fb7185'].map(value => Color.fromCssColorString(value))
const landColor = Color.fromCssColorString('#172b3c')
const polygonParts = (geometry: GeometryDocument) => geometry.type === 'MultiPolygon'
  ? geometry.coordinates as number[][][][] : [geometry.coordinates as number[][][]]
const ring = (geometry: GeometryDocument) => polygonParts(geometry)[0]![0]!
const positions = (coordinates: number[][], height = 1) => Cartesian3.fromDegreesArrayHeights(coordinates.flatMap(point => [point[0]!, point[1]!, height]))

export function createDrainageOverlay(viewer: Viewer) {
  const city = new CustomDataSource('排水演示 · 假设分区')
  const hydraulic = new CustomDataSource('排水演示 · 计算结果')
  let alive = true
  let active = true
  let presentation: DrainagePresentation = { mode: 'surface', columns: true }
  const spatial = createDrainage3d(viewer)
  const resultTour = createResultTourPlayer(viewer)
  void viewer.dataSources.add(city)
  void viewer.dataSources.add(hydraulic)
  let model: DrainageModel | undefined
  let scheme: SchemeId = 'centralized'
  let frame: DrainageFrame | undefined
  let selected = new Set<string>()
  const catchmentEntities = new Map<string, Entity[]>()
  const waterEntities = new Map<string, Entity[]>()
  let particles: { entity: Entity; pipeId: string; path: Cartesian3[]; lengths: number[]; fraction: number; speed: number; catchmentIds: string[] }[] = []
  const pipeEntities = new Map<string, { entity: Entity; catchmentIds: string[]; color: Color; connector: boolean }>()
  const outletEntities = new Map<string, Entity>()
  const junctionEntities = new Map<string, Entity>()
  const facilityEntities = new Map<string, Entity>()

  function polygon(source: CustomDataSource, id: string, coordinates: number[][], color: Color, height = 0.4, extrudedHeight?: number) {
    return source.entities.add({ id, polygon: { hierarchy: new PolygonHierarchy(positions(coordinates)),
      height, heightReference: HeightReference.RELATIVE_TO_TERRAIN, extrudedHeight,
      material: color, outline: true, outlineColor: color.withAlpha(.45) } })
  }

  function load(value: DrainageModel) {
    resultTour.stop('changed')
    model = value
    spatial.load(value)
    city.entities.removeAll()
    catchmentEntities.clear()
    waterEntities.clear()
    if (value.network && value.boundary) {
      polygonParts(value.boundary).forEach((part, index) => {
        city.entities.add({ id: `network-boundary-${index}`, name: '排水计算范围',
          description: '红线读取当前运行的实际边界；与管线使用同一坐标，无渲染平移。',
          polyline: { positions: positions(part[0]!, 1), width: 3, clampToGround: true,
            material: new PolylineDashMaterialProperty({ color: Color.fromCssColorString('#ff6b6b'), dashLength: 16 }) } })
      })
    }
    for (const item of value.catchments) {
      if (value.network) continue
      const coordinates = ring(item.geometry)
      catchmentEntities.set(item.id, polygonParts(item.geometry).map((part, index) =>
        polygon(city, `${item.id}-${index}`, part[0]!, cyan.withAlpha(.035), .7)))
      const west = Math.min(...coordinates.map(point => point[0]!))
      const east = Math.max(...coordinates.map(point => point[0]!))
      const south = Math.min(...coordinates.map(point => point[1]!))
      const north = Math.max(...coordinates.map(point => point[1]!))
      const waterParts = item.ponding_geometry ? polygonParts(item.ponding_geometry).map(part => part[0]!)
        : [[[west, south], [east, south], [east, south + (north - south) * .08], [west, south + (north - south) * .08]]]
      waterEntities.set(item.id, waterParts.map((part, index) => {
        const water = polygon(city, `${item.id}-water-${index}`, part, blue.withAlpha(.4), 1)
        water.show = false
        return water
      }))
      city.entities.add({ id: item.id + '-label', position: Cartesian3.fromDegrees(item.center[0]!, north + .00007, 5),
        label: { text: item.name.replace('演示', ''), font: '13px Microsoft YaHei', fillColor: Color.fromCssColorString('#bfe7f0'),
          style: LabelStyle.FILL_AND_OUTLINE, outlineColor: landColor, outlineWidth: 4, disableDepthTestDistance: Number.POSITIVE_INFINITY } })
    }
    rebuild()
    viewer.scene.requestRender()
  }

  function focus(topDown = false) {
    if (!model || !alive) return
    resultTour.stop('changed')
    const coordinates = polygonParts(model.boundary).flatMap(part => part[0]!)
    const bounds = BoundingSphere.fromPoints(positions(coordinates))
    if (model.network) {
      // Leave room for the left settings and bottom replay dock, including southern outfalls.
      const west = Math.min(...coordinates.map(point => point[0]!)), east = Math.max(...coordinates.map(point => point[0]!))
      const south = Math.min(...coordinates.map(point => point[1]!)), north = Math.max(...coordinates.map(point => point[1]!))
      bounds.center = Cartesian3.fromDegrees((west + east) / 2 - (east - west) * .12, (south + north) / 2 - (north - south) * .22)
    }
    viewer.camera.flyToBoundingSphere(bounds, { duration: 1.2,
      offset: new HeadingPitchRange(topDown ? 0 : .18, topDown ? -Math.PI / 2 : presentation.mode === 'surface' ? -.85 : -.62,
        Math.max(400, bounds.radius * (model.network ? 3.7 : 3.4))) })
  }

  function rebuild() {
    hydraulic.entities.removeAll()
    particles = []
    pipeEntities.clear()
    outletEntities.clear()
    junctionEntities.clear()
    facilityEntities.clear()
    const geometry = model?.schemes.find(item => item.id === scheme)
    if (!geometry) return
    for (const pipe of geometry.pipes) {
      const path = positions(pipe.geometry.coordinates, 7)
      const connector = !!pipe.is_proposed_connector
      const group = Number(pipe.subnetwork_id?.split('-').at(-1) ?? 1) - 1
      const color = connector ? purple : geometry.topology === 'distributed' ? subnetworkColors[group % subnetworkColors.length]! : cyan
      const entity = hydraulic.entities.add({ id: pipe.id, name: pipe.name,
        description: model?.network?.analysis_kind === 'planning' ? `规划假设；${connector ? '新增连接走廊' : '参考管线走廊'}；${pipe.subnetwork_id}；设计管径 ${pipe.design_diameter_m} m；不是现场核验的工程管线` : undefined,
        polyline: { positions: path, width: connector ? 4 : model?.network?.planning?.layout_basis === 'package_road_profile' ? (pipe.routing_weight_factor ?? 1) < 1 ? 6 : 3 : model?.network?.planning?.layout_basis === 'package_image_profile' ? (pipe.routing_weight_factor ?? 1) < 1 ? 8 : 4 : 7, clampToGround: true,
        material: connector ? new PolylineDashMaterialProperty({ color, dashLength: 14 }) : model?.network ? new PolylineArrowMaterialProperty(color.withAlpha(.8))
          : new PolylineGlowMaterialProperty({ glowPower: .22, color: cyan.withAlpha(.88) }) } })
      const catchmentIds = pipe.catchment_ids ?? model!.catchments.map(item => item.id)
      pipeEntities.set(pipe.id, { entity, catchmentIds, color, connector })
      const particleCount = model?.network?.analysis_kind === 'planning' ? 2 : 5
      for (let index = 0; index < particleCount; index++) {
        const entity = hydraulic.entities.add({ id: `flow-${pipe.id}-${index}`, position: path[0], point: { pixelSize: model?.network?.analysis_kind === 'planning' ? 3 : model?.network ? 5 : 4, color: Color.fromCssColorString('#dbfbff'), heightReference: HeightReference.CLAMP_TO_GROUND,
          disableDepthTestDistance: Number.POSITIVE_INFINITY } })
        particles.push({ entity, pipeId: pipe.id, path, lengths: cumulativeLengths(path), fraction: index / particleCount, speed: .18, catchmentIds })
      }
    }
    for (const node of model?.network?.nodes ?? []) {
      junctionEntities.set(node.id, hydraulic.entities.add({ id: 'junction-' + node.id,
        position: Cartesian3.fromDegrees(node.coordinate[0]!, node.coordinate[1]!, 1),
        point: { pixelSize: model?.network?.analysis_kind === 'planning' ? 3 : 5, color: blue, heightReference: HeightReference.CLAMP_TO_GROUND,
          disableDepthTestDistance: Number.POSITIVE_INFINITY } }))
    }
    for (const facility of geometry.facilities ?? []) {
      const facilityColor = facility.role === 'distributed_source_control' ? green : purple
      const radius = Math.max(8, Math.min(28, Math.cbrt(facility.capacity_m3) * 1.2))
      const entity = hydraulic.entities.add({ id: 'facility-' + facility.id,
        name: facility.name,
        description: facility.role === 'distributed_source_control' ? `方案假设；LID源头蓄存与入渗的分区代表位置，非外排口或实际设施边界；容量 ${facility.capacity_m3.toFixed(1)} m³` : `方案假设；节点 ${facility.node_id}；调蓄容量 ${facility.capacity_m3.toFixed(1)} m³；释放上限 ${facility.release_capacity_m3_s.toFixed(3)} m³/s`,
        position: Cartesian3.fromDegrees(facility.coordinate[0]!, facility.coordinate[1]!, 4),
        ellipse: { semiMajorAxis: radius, semiMinorAxis: radius, height: 3,
          heightReference: HeightReference.RELATIVE_TO_TERRAIN, material: facilityColor.withAlpha(.3),
          outline: true, outlineColor: facilityColor },
        point: { pixelSize: 9, color: facilityColor, outlineColor: Color.WHITE, outlineWidth: 1,
          heightReference: HeightReference.CLAMP_TO_GROUND, disableDepthTestDistance: Number.POSITIVE_INFINITY } })
      facilityEntities.set(facility.id, entity)
    }
    for (const outlet of geometry.outlets) {
      const point = Cartesian3.fromDegrees(outlet.coordinate[0]!, outlet.coordinate[1]!, 7)
      const entity = hydraulic.entities.add({ id: outlet.id, name: outlet.name, position: point,
        point: { pixelSize: 15, color: cyan, outlineColor: Color.WHITE, outlineWidth: 3,
          heightReference: HeightReference.CLAMP_TO_GROUND, disableDepthTestDistance: Number.POSITIVE_INFINITY },
        ellipse: { semiMajorAxis: 9, semiMinorAxis: 9, height: 6, heightReference: HeightReference.RELATIVE_TO_TERRAIN, material: cyan.withAlpha(.8) },
        label: { show: !model?.network || model.network.analysis_kind === 'planning', text: outlet.map_label?.replace('·规划', '') ?? outlet.name.replace('集中式', '').replace('分散式', ''), font: '12px Microsoft YaHei',
          pixelOffset: new Cartesian2(0, 24), fillColor: Color.fromCssColorString('#d3f5ff'),
          outlineColor: landColor, outlineWidth: 3, style: LabelStyle.FILL_AND_OUTLINE,
          disableDepthTestDistance: Number.POSITIVE_INFINITY } })
      outletEntities.set(outlet.id, entity)
    }
    paint()
  }

  function paint() {
    spatial.update(scheme, frame, [...selected])
    for (const item of model?.catchments ?? []) {
      for (const entity of catchmentEntities.get(item.id) ?? []) {
        if (entity.polygon) entity.polygon.material = new ColorMaterialProperty(cyan.withAlpha(!selected.size || selected.has(item.id) ? .035 : .01))
      }
      const node = frame?.nodes.find(value => value.catchment_ids.includes(item.id))
      for (const water of waterEntities.get(item.id) ?? []) {
        if (water.polygon) {
          water.show = !!node && node.storage_m3 > .1
          water.polygon.material = new ColorMaterialProperty((node?.over_capacity ? amber : blue).withAlpha(.4))
          water.polygon.height = new ConstantProperty(1 + Math.min(8, (node?.ponding_depth_m ?? 0) * 12))
        }
      }
    }
    for (const [id, entity] of outletEntities) {
      const node = frame?.nodes.find(value => value.outlet_id === id)
      entity.show = !selected.size || !!node
      if (entity.ellipse) entity.ellipse.material = new ColorMaterialProperty(node?.over_capacity ? amber : cyan)
    }
    const flowing = (frame?.outflow_m3_s ?? 0) > .00001
    const included = (ids: string[]) => !selected.size || ids.some(id => selected.has(id))
    const states = new Map(frame?.pipes?.map(value => [value.pipe_id, value]))
    for (const [id, pipe] of pipeEntities) {
      pipe.entity.show = included(pipe.catchmentIds)
      if (model?.network && pipe.entity.polyline) {
        const color = states.get(id)?.over_capacity ? amber : pipe.color.withAlpha(.8)
        pipe.entity.polyline.material = pipe.connector ? new PolylineDashMaterialProperty({ color, dashLength: 14 }) : new PolylineArrowMaterialProperty(color)
      }
    }
    for (const particle of particles) particle.entity.show = (frame?.pipes ? (states.get(particle.pipeId)?.outflow_m3_s ?? 0) > .00001 : flowing) && included(particle.catchmentIds)
    const junctions = new Map(frame?.junctions?.map(value => [value.node_id, value]))
    for (const [id, entity] of junctionEntities) {
      if (entity.point) entity.point.color = new ConstantProperty(junctions.get(id)?.over_capacity ? amber : blue)
    }
    const facilityStates = new Map(frame?.facilities?.map(value => [value.facility_id, value]))
    for (const [id, entity] of facilityEntities) {
      const fill = facilityStates.get(id)?.fill_fraction ?? 0
      const color = model?.network?.analysis_kind === 'planning' ? green : purple
      if (entity.ellipse) entity.ellipse.material = new ColorMaterialProperty(color.withAlpha(.18 + fill * .55))
      if (entity.point) entity.point.pixelSize = new ConstantProperty(8 + fill * 7)
    }
    viewer.scene.requestRender()
  }

  function update(nextScheme: SchemeId, nextFrame?: DrainageFrame, ids: string[] = []) {
    if (!alive) return
    resultTour.stop('changed')
    frame = nextFrame
    selected = new Set(ids)
    if (scheme !== nextScheme) { scheme = nextScheme; rebuild() }
    else paint()
  }

  function animate(seconds: number) {
    if (!alive || !frame) return
    if (presentation.mode !== 'surface') { spatial.animate(seconds); viewer.scene.requestRender(); return }
    for (const particle of particles) {
      if (!particle.entity.show) continue
      const progress = (seconds * particle.speed + particle.fraction) % 1
      const { index, ratio } = locateProgress(progress, particle.lengths)
      particle.entity.position = new ConstantPositionProperty(Cartesian3.lerp(particle.path[index]!, particle.path[index + 1]!, ratio, new Cartesian3()))
    }
    viewer.scene.requestRender()
  }

  function setActive(value: boolean) {
    if (!value) resultTour.stop('hidden')
    active = value
    city.show = active
    hydraulic.show = active && presentation.mode === 'surface'
    spatial.setActive(active)
    viewer.scene.requestRender()
  }

  function setPresentation(value: DrainagePresentation) {
    resultTour.stop('changed')
    presentation = { ...value }
    spatial.configure(presentation)
    hydraulic.show = active && presentation.mode === 'surface'
    spatial.setActive(active)
    spatial.update(scheme, frame, [...selected])
  }

  function destroy() {
    if (!alive) return
    alive = false
    resultTour.destroy()
    spatial.destroy()
    if (!viewer.isDestroyed()) {
      viewer.dataSources.remove(city, true)
      viewer.dataSources.remove(hydraulic, true)
    }
  }
  return {
    load, focus, update, animate, setActive, setPresentation,
    startTour(run: DrainageRun, nextScheme: SchemeId, changed: (state: ResultTourState) => void, reduceMotion = false) {
      if (!alive || !active || !model) return false
      const plan = buildResultTour(run, nextScheme)
      resultTour.stop('changed')
      scheme = nextScheme; selected = new Set(run.catchment_ids); rebuild()
      return resultTour.start(plan, value => { frame = value; paint() }, changed, reduceMotion, animate)
    },
    stopTour: resultTour.stop,
    inspect() { resultTour.stop('changed'); spatial.inspect() },
    destroy,
  }
}

export type DrainageOverlay = ReturnType<typeof createDrainageOverlay>
