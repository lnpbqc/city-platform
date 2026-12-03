import {
  BoundingSphere, Cartesian2, Cartesian3, Cartographic, Color, ColorMaterialProperty, ConstantPositionProperty,
  ConstantProperty, CornerType, CustomDataSource, DistanceDisplayCondition, HeadingPitchRange, HeightReference, LabelStyle,
  PolylineDashMaterialProperty, PolylineGlowMaterialProperty, PolylineOutlineMaterialProperty, Rectangle,
} from 'cesium'
import type { Entity, Viewer } from 'cesium'
import type { DrainageFrame, DrainageModel, SchemeId } from './types'
import type { DrainagePresentation } from './presentationScale.ts'
import { largestStorageNodes, pipeDisplayRadius, storageDisplayHeight, roadWaterAppearance, PIPE_LIFT_M, SCHEMATIC_DEPTH_M } from './presentationScale.ts'
import { cumulativeLengths, locateProgress } from './flowPath.ts'
import { RoadWaterMaterial } from './roadWaterMaterial.ts'

const blue = Color.fromCssColorString('#38bdf8')
const amber = Color.fromCssColorString('#fb923c')
const green = Color.fromCssColorString('#34d399')
const purple = Color.fromCssColorString('#a78bfa')
const colors = ['#22d3ee', '#facc15', '#f472b6', '#60a5fa', '#a3e635', '#fb7185'].map(value => Color.fromCssColorString(value))
const material = (color: Color, alpha: number) => new ColorMaterialProperty(color.withAlpha(alpha))
const circle = (radius: number) => Array.from({ length: 12 }, (_, i) =>
  new Cartesian2(Math.cos(i * Math.PI / 6) * radius, Math.sin(i * Math.PI / 6) * radius))
type Located = { coordinate: number[]; ground: number }

/** Consumes a saved result; never edits source coordinates, capacities or water balances. */
export function createDrainage3d(viewer: Viewer) {
  let options: DrainagePresentation = { mode: 'surface', columns: true }
  let source: CustomDataSource | undefined
  let model: DrainageModel | undefined
  let scheme: SchemeId = 'centralized'
  let frame: DrainageFrame | undefined
  let active = true, alive = true
  let selected = new Set<string>()
  const pipes = new Map<string, { entity: Entity; color: Color; ids: string[] }>()
  const columns = new Map<string, Located & { entity: Entity }>()
  const tanks = new Map<string, Located & { entity: Entity; radius: number }>()
  const outfalls = new Map<string, { entity: Entity; shaft: Entity }>()
  const roadWater = new Map<string, { entity: Entity; material: RoadWaterMaterial; start?: string; end?: string; width: number; height: number }>()
  const particles: { entity: Entity; pipeId: string; path: Cartesian3[]; lengths: number[]; phase: number }[] = []
  const grounds = new Map<string, number>()
  let globeSnapshot: { enabled: boolean; frontFaceAlpha: number; backFaceAlpha: number; rectangle: Rectangle;
    frontFaceAlphaByDistance: typeof viewer.scene.globe.translucency.frontFaceAlphaByDistance;
    backFaceAlphaByDistance: typeof viewer.scene.globe.translucency.backFaceAlphaByDistance } | undefined

  function ground(coordinate: number[]) {
    const key = coordinate[0] + ',' + coordinate[1]
    if (!grounds.has(key)) {
      const value = viewer.scene.globe?.getHeight?.(Cartographic.fromDegrees(coordinate[0]!, coordinate[1]!))
      grounds.set(key, Number.isFinite(value) ? value! : 0)
    }
    return grounds.get(key)!
  }
  const point = (coordinate: number[], offset: number) => Cartesian3.fromDegrees(coordinate[0]!, coordinate[1]!, ground(coordinate) + offset)
  function restoreGlobe() {
    if (!globeSnapshot || viewer.isDestroyed()) return
    Object.assign(viewer.scene.globe.translucency, globeSnapshot)
    globeSnapshot = undefined
  }
  function syncVisibility() {
    if (source) source.show = active && options.mode !== 'surface'
    if (!alive || !active || options.mode !== 'underground' || !model?.boundary) { restoreGlobe(); return }
    const translucency = viewer.scene.globe?.translucency
    if (!translucency) return
    if (!globeSnapshot) globeSnapshot = {
      enabled: translucency.enabled, frontFaceAlpha: translucency.frontFaceAlpha, backFaceAlpha: translucency.backFaceAlpha,
      rectangle: Rectangle.clone(translucency.rectangle),
      frontFaceAlphaByDistance: translucency.frontFaceAlphaByDistance,
      backFaceAlphaByDistance: translucency.backFaceAlphaByDistance,
    }
    const rings = model.boundary.type === 'MultiPolygon' ? model.boundary.coordinates as number[][][][]
      : [model.boundary.coordinates as number[][][]]
    const coordinates = rings.flatMap(part => part[0] ?? [])
    translucency.rectangle = Rectangle.fromCartesianArray(coordinates.map(coordinate => point(coordinate, 0)))
    // Cesium documents undefined here, although its generated types omit it.
    translucency.frontFaceAlphaByDistance = translucency.backFaceAlphaByDistance = undefined!
    translucency.frontFaceAlpha = .24
    translucency.backFaceAlpha = .24
    translucency.enabled = true
  }

  function rebuild() {
    if (!alive || options.mode === 'surface') { syncVisibility(); return }
    if (!source) { source = new CustomDataSource('排水演示 · 三维剖视'); void viewer.dataSources.add(source) }
    source.entities.removeAll()
    pipes.clear(); columns.clear(); tanks.clear(); outfalls.clear(); roadWater.clear(); particles.length = 0
    const geometry = model?.schemes.find(item => item.id === scheme)
    if (!geometry) { syncVisibility(); return }
    const waterView = options.mode === 'road-water'
    const offset = waterView ? 1 : options.mode === 'underground' ? -SCHEMATIC_DEPTH_M : PIPE_LIFT_M
    source.entities.suspendEvents()
    try {
      for (const pipe of geometry.pipes) {
        const path = pipe.geometry.coordinates.map(coordinate => point(coordinate, offset))
        const group = Math.max(0, Number(pipe.subnetwork_id?.split('-').at(-1) ?? 1) - 1)
        const color = pipe.is_proposed_connector ? purple : geometry.topology === 'distributed' ? colors[group % colors.length]! : colors[0]!
        const entity = source.entities.add({ id: 'tube-' + pipe.id, name: pipe.name,
          description: '管网三维示意；水平位置沿运行折线，管径放大，埋深与坡度未实测。实际设计管径：' + (pipe.design_diameter_m ?? '待核验') + ' m。',
          polylineVolume: { show: !waterView, positions: path, shape: circle(pipeDisplayRadius(pipe.design_diameter_m)),
            cornerType: CornerType.BEVELED, material: material(color, .42) },
          polyline: { positions: path, width: pipe.is_proposed_connector ? 3 : waterView ? 1 : 7, clampToGround: false,
            material: pipe.is_proposed_connector ? new PolylineDashMaterialProperty({ color, dashLength: 14 })
              : new PolylineOutlineMaterialProperty({ color, outlineColor: Color.fromCssColorString('#062438'), outlineWidth: 2 }) } })
        pipes.set(pipe.id, { entity, color, ids: pipe.catchment_ids ?? [] })
        if (waterView && model?.network?.planning?.layout_basis === 'package_road_profile' && pipe.corridor_basis === 'osm_surface_road' && !pipe.is_proposed_connector) {
          const waterMaterial = new RoadWaterMaterial()
          const water = source.entities.add({ id: 'road-water-' + pipe.id, show: false,
            name: '道路淹水示意', description: '沿已声明的道路走廊显示；宽度与水面抬升为视觉假设，不是实际积水边界或水深。',
            corridor: { positions: pipe.geometry.coordinates.map(coordinate => point(coordinate, 0)),
              width: 12, height: .08, heightReference: HeightReference.RELATIVE_TO_TERRAIN,
              extrudedHeight: 0, extrudedHeightReference: HeightReference.RELATIVE_TO_TERRAIN,
              cornerType: CornerType.BEVELED, material: waterMaterial, outline: false },
            polyline: { positions: path, width: 6, clampToGround: false,
              distanceDisplayCondition: new DistanceDisplayCondition(1200, Number.POSITIVE_INFINITY),
              material: new PolylineGlowMaterialProperty({ color: Color.fromCssColorString('#1dc9f2').withAlpha(.75), glowPower: .2 }) } })
          roadWater.set(pipe.id, { entity: water, material: waterMaterial, start: pipe.start_node_id, end: pipe.end_node_id, width: 12, height: .08 })
        }
        const particleCount = waterView ? 1 : 2
        for (let i = 0; i < particleCount; i++) {
          const particle = source.entities.add({ id: 'tube-flow-' + pipe.id + '-' + i, position: path[0],
            point: { pixelSize: waterView ? 2 : 4, color: Color.WHITE.withAlpha(waterView ? .65 : 1), heightReference: HeightReference.NONE, disableDepthTestDistance: 0 } })
          particles.push({ entity: particle, pipeId: pipe.id, path, lengths: cumulativeLengths(path), phase: i / particleCount })
        }
      }
      const nodes = model?.network?.nodes ?? geometry.outlets.map(outlet => ({ id: outlet.id, coordinate: outlet.coordinate }))
      for (const node of nodes) {
        const entity = source.entities.add({ id: 'storage-column-' + node.id, show: false, position: point(node.coordinate, .5),
          cylinder: { length: 1, topRadius: 6, bottomRadius: 6, slices: 12, material: material(blue, .55),
            outline: true, outlineColor: blue },
          label: { show: false, text: '', font: '12px Microsoft YaHei', fillColor: Color.WHITE,
            style: LabelStyle.FILL_AND_OUTLINE, outlineColor: Color.fromCssColorString('#062438'), outlineWidth: 3,
            pixelOffset: new Cartesian2(0, -18) } })
        columns.set(node.id, { entity, coordinate: node.coordinate, ground: ground(node.coordinate) })
      }
      for (const facility of geometry.facilities ?? []) {
        const radius = Math.max(8, Math.min(24, Math.cbrt(Math.max(0, facility.capacity_m3))))
        const entity = source.entities.add({ id: 'lid-tank-' + facility.id, position: point(facility.coordinate, .5),
          name: '源头蓄水设施（示意）', description: '绿色代表设施蓄存；形状、高度与位置为显示示意，不是设施实测边界。',
          cylinder: { length: 1, topRadius: radius, bottomRadius: radius, slices: 16,
            material: material(green, .45), outline: true, outlineColor: green } })
        tanks.set(facility.id, { entity, coordinate: facility.coordinate, ground: ground(facility.coordinate), radius })
      }
      for (const outlet of geometry.outlets) {
        const shaft = source.entities.add({ id: 'outfall-shaft-' + outlet.id, position: point(outlet.coordinate, offset / 2),
          cylinder: { length: Math.abs(offset), topRadius: 4, bottomRadius: 4, slices: 12,
            material: material(colors[0]!, .6) } })
        const entity = source.entities.add({ id: 'outfall-3d-' + outlet.id, position: point(outlet.coordinate, 3),
          name: outlet.name, point: { pixelSize: 10, color: colors[0]!, outlineColor: Color.WHITE, outlineWidth: 2 },
          label: { text: outlet.map_label?.replace('·规划', '') ?? outlet.name, font: '12px Microsoft YaHei',
            fillColor: Color.WHITE, outlineColor: Color.fromCssColorString('#062438'), outlineWidth: 3,
            style: LabelStyle.FILL_AND_OUTLINE, pixelOffset: new Cartesian2(0, 20) } })
        outfalls.set(outlet.id, { entity, shaft })
      }
    } finally { source.entities.resumeEvents() }
    syncVisibility()
    paint()
  }

  function paint() {
    if (!alive || !source || options.mode === 'surface') return
    const states = new Map(frame?.pipes?.map(state => [state.pipe_id, state]))
    for (const [id, pipe] of pipes) {
      pipe.entity.show = !selected.size || !pipe.ids.length || pipe.ids.some(id => selected.has(id))
      const color = states.get(id)?.over_capacity ? amber : pipe.color
      if (pipe.entity.polylineVolume) pipe.entity.polylineVolume.material = material(color, .42)
      if (pipe.entity.polyline) {
        if (!(pipe.entity.polyline.material instanceof PolylineDashMaterialProperty))
          pipe.entity.polyline.material = new PolylineOutlineMaterialProperty({
            color: options.mode === 'road-water' && !states.get(id)?.over_capacity ? Color.fromCssColorString('#d7f5ff').withAlpha(.28) : color,
            outlineColor: Color.fromCssColorString('#062438').withAlpha(.8), outlineWidth: options.mode === 'road-water' ? 0 : 2 })
      }
    }
    for (const particle of particles) particle.entity.show = !!pipes.get(particle.pipeId)?.entity.show
      && (frame?.pipes ? (states.get(particle.pipeId)?.outflow_m3_s ?? 0) > .00001 : (frame?.outflow_m3_s ?? 0) > .00001)
    const storage = frame?.junctions ?? frame?.nodes.map(node => ({ node_id: node.outlet_id, storage_m3: node.storage_m3, over_capacity: node.over_capacity })) ?? []
    const storageById = new Map(storage.map(node => [node.node_id, node.storage_m3]))
    for (const [id, water] of roadWater) {
      const state = roadWaterAppearance(storageById.get(water.start ?? ''), storageById.get(water.end ?? ''))
      water.entity.show = state.visible && !!pipes.get(id)?.entity.show
      // Keep the same mesh between five display bands instead of rebuilding
      // every road corridor for every tiny change in waiting volume.
      if (state.visible && water.width !== state.width_m) {
        water.entity.corridor!.width = new ConstantProperty(state.width_m)
        water.width = state.width_m
      }
      if (state.visible && water.height !== state.lift_m) {
        water.entity.corridor!.height = new ConstantProperty(state.lift_m)
        water.height = state.lift_m
      }
      water.material.setLevel(state.intensity)
    }
    // Rank only located nodes, so an absent coordinate cannot hide a valid column.
    const largest = largestStorageNodes(storage.filter(node => columns.has(node.node_id)))
    const visible = new Map(largest.map((node, index) => [node.node_id, { ...node, index }]))
    for (const [id, column] of columns) {
      const state = visible.get(id), height = storageDisplayHeight(state?.storage_m3 ?? 0)
      column.entity.show = options.columns && !!state
      if (!state) continue
      column.entity.position = new ConstantPositionProperty(Cartesian3.fromDegrees(column.coordinate[0]!, column.coordinate[1]!, column.ground + 1 + height / 2))
      column.entity.cylinder!.length = new ConstantProperty(height)
      column.entity.cylinder!.material = material(state.over_capacity ? amber : blue, .55)
      column.entity.label!.show = new ConstantProperty(state.index < 3)
      column.entity.label!.text = new ConstantProperty(Math.round(state.storage_m3).toLocaleString('zh-CN') + ' m³')
      column.entity.description = '节点待排体积：' + state.storage_m3.toFixed(2) + ' m³。柱高为立方根缩放，上限100米；不是地表积水深度。'
    }
    const facilityStates = new Map(frame?.facilities?.map(state => [state.facility_id, state]))
    for (const [id, tank] of tanks) {
      const fill = Math.max(0, Math.min(1, facilityStates.get(id)?.fill_fraction ?? 0))
      const height = Math.max(.5, fill * 24)
      tank.entity.show = fill > .001
      tank.entity.position = new ConstantPositionProperty(Cartesian3.fromDegrees(tank.coordinate[0]!, tank.coordinate[1]!, tank.ground + 1 + height / 2))
      tank.entity.cylinder!.length = new ConstantProperty(height)
    }
    for (const [id, outlet] of outfalls) {
      const state = frame?.nodes.find(node => node.outlet_id === id)
      outlet.shaft.show = (state?.outflow_m3_s ?? 0) > .00001
      if (outlet.shaft.cylinder) outlet.shaft.cylinder.material = material(state?.over_capacity ? amber : colors[0]!, .6)
      outlet.entity.description = '当前外排：' + (state?.outflow_m3_s ?? 0).toFixed(3) + ' m³/s；连接竖井为三维显示示意，位置与流向仍按当前规划假设。'
    }
    viewer.scene.requestRender()
  }

  function refreshGround() {
    if (!alive || !active || options.mode === 'surface') return
    // Re-anchor only when a cached terrain height actually changes.
    let changed = false
    for (const [key, value] of grounds) {
      const coordinate = key.split(',').map(Number)
      const next = viewer.scene.globe?.getHeight?.(Cartographic.fromDegrees(coordinate[0]!, coordinate[1]!))
      // Unloading a tile is not evidence that its surface height became zero.
      if (Number.isFinite(next) && Math.abs(next! - value) > .2) { grounds.set(key, next!); changed = true }
    }
    if (changed) rebuild()
  }
  const removeGroundListener = viewer.scene.globe?.tileLoadProgressEvent?.addEventListener((pending: number) => {
    if (!pending) refreshGround()
  })
  return {
    load(value: DrainageModel) { model = value; grounds.clear(); rebuild() },
    update(nextScheme: SchemeId, value?: DrainageFrame, ids: string[] = []) {
      frame = value; selected = new Set(ids)
      if (nextScheme !== scheme) { scheme = nextScheme; rebuild() } else paint()
    },
    configure(value: DrainagePresentation) {
      const changed = value.mode !== options.mode
      options = { ...value }
      if (changed) rebuild(); else paint()
      syncVisibility()
      viewer.scene.requestRender()
    },
    animate(seconds: number) {
      if (!alive || !active || options.mode === 'surface') return
      for (const particle of particles) {
        if (!particle.entity.show) continue
        const { index, ratio } = locateProgress((seconds * .18 + particle.phase) % 1, particle.lengths)
        particle.entity.position = new ConstantPositionProperty(Cartesian3.lerp(particle.path[index]!, particle.path[index + 1]!, ratio, new Cartesian3()))
      }
    },
    inspect() {
      const top = largestStorageNodes(frame?.junctions ?? []).find(node => columns.has(node.node_id))
      const coordinate = top ? columns.get(top.node_id)!.coordinate : model?.schemes.find(item => item.id === scheme)?.pipes[0]?.geometry.coordinates[0]
      if (!coordinate) return
      // Keep the target above the replay dock. A steeper CBD view also avoids
      // placing the camera behind a foreground tower at ground level.
      const narrow = (viewer.canvas?.clientWidth ?? 1024) < 700
      const aim = [coordinate[0]! - (narrow ? 20 : 100) / (111320 * Math.max(.1, Math.cos(coordinate[1]! * Math.PI / 180))),
        coordinate[1]! - 100 / 111320]
      viewer.camera.flyToBoundingSphere(new BoundingSphere(point(aim, 20), 90),
        { duration: 1.2, offset: new HeadingPitchRange(.3, -.95, 700) })
    },
    setActive(value: boolean) {
      const resume = value && !active
      active = value
      if (resume) refreshGround()
      syncVisibility()
    },
    destroy() {
      if (!alive) return
      restoreGlobe(); alive = false; removeGroundListener?.()
      if (source && !viewer.isDestroyed()) viewer.dataSources.remove(source, true)
      grounds.clear(); pipes.clear(); columns.clear(); tanks.clear(); outfalls.clear(); roadWater.clear(); particles.length = 0
    },
  }
}
