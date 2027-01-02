import { displayKind, objectDisplayKind, pointCell, pointWeight, normalizeGeometry } from './displayRules.ts'
import { v4 as randomUUID } from 'uuid'
import {
  Viewer,
  Math as CesiumMath,
  EasingFunction,
  Cartesian2,
  Cartesian3,
  Plane,
  IntersectionTests,
  Cartographic,
  Color,
  GeoJsonDataSource,
  Cesium3DTileset,
  Resource as CesiumResource,
  ColorMaterialProperty,
  PolylineOutlineMaterialProperty,
  ConstantProperty,
  PropertyBag,
  CallbackProperty,
  BillboardGraphics,
  ConstantPositionProperty,
  VerticalOrigin,
  HorizontalOrigin,
  LabelStyle,
  HeightReference,
  ScreenSpaceEventHandler,
  ScreenSpaceEventType,
  Entity,
  SceneMode,
  HeadingPitchRange,
  BoundingSphere,
  ClassificationType,
  Credit,
  EllipsoidGeodesic,
  Ellipsoid,
  Matrix3,
  Matrix4,
  PerspectiveFrustum,
  Quaternion,
  sampleTerrainMostDetailed,
  LabelGraphics,
  ImageMaterialProperty,
  Rectangle,
} from 'cesium'
import { tilesPlacement, type MapLayer, type Selection, type GeometryDocument, type ObjectRecord, type MapViewportFeature, type TilesGroundAnchor, type TilesPlacement } from '../layers/types.ts'
import type { Cesium3DTile, PolygonGraphics, TerrainProvider } from 'cesium'
import type { RegionTarget } from './regions'
import { fetchRegionBoundary, type BoundaryState } from './regionBoundary.ts'
import { createBasemapSwitcher, initializeBasemap } from './basemap.ts'
import { ionTerrainConfigured } from './terrainSetting.ts'
import { sampleBuildingTerrain, type TerrainBounds } from './buildingTerrain.ts'
import { ApiError, getAssetVersion, getMapViewport, pickMapRoad, getRenderStatus, getRoadGroups } from '../api/api.ts'
import type { TileViewport } from './tileViewport'
import type { RenderDescriptor } from '../layers/types'
import { fetchMapGeoJSON, mapLoadError, planarGeoJSON } from './mapResource.ts'
import { validCamera, scaleForDistance, visibleMapCenter, type NavigationInsets, type CameraState, type NavigationReading } from './mapNavigation.ts'
import { objectIdentity, identifyFeatures } from './objectIdentity.ts'
import type { TimeSeriesRecord } from '../temporal/temporalTypes'
import { temporalColor } from '../temporal/temporal.ts'
import { createMarkerOcclusion } from './markerOcclusion.ts'
import { tilesCacheSettings, tilesCacheBudget } from './tilesCache.ts'
import { keepLowerViewportTiles } from './tilesLowerGuard.ts'
import { isEstimatedBuildingLayer } from '../layers/layerTree.ts'
import { featureMeasure, coversBounds, expandBounds, intersectsBounds, type Bounds } from './buildingCache.ts'
import { markerEyeOffset, circleMarkerImage } from './markerDepth.ts'
import { poiCategory, poiIcon, poiName, pointStyle, roadLevel, roadDisplayLevel } from './poi.ts'
import { layoutPois, type PoiPlacement } from './poiLayout.ts'
import { calibrationFrame, calibrationMatrix } from './tilesCalibration.ts'
import { applyTilesAppearance, clearBrightnessShader, savedBrightness } from './tilesBrightness.ts'
import type { TilesCalibrationChanges } from '../api/api.ts'
import type { TilesCalibrationOffsets } from './tilesCalibrationTypes.ts'
import type { DrainageOverlay } from '../drainage/mapOverlay.ts'
import { heatmapCanvas, type HeightHeatmap } from './heightHeatmap.ts'
import { request } from '../api/api.ts'

type Resource = GeoJsonDataSource | Cesium3DTileset
type ModelPick = {
  layer: MapLayer
  tile?: Cesium3DTile
  feature?: { target: { color: Color }; original?: Color; tint?: Color }
  marker?: Entity
  cancelMarker?: () => void
}
type Building = { polygon: PolygonGraphics; height: number; bounds?: Map<TerrainProvider, Promise<TerrainBounds>> }
type BuildingPlacement = {
  items: Building[]
  // Terrain samples per provider, so switching back and forth does not request them again.
  placed?: TerrainProvider
}
type Entry = { version: number; resource?: Resource; abort: AbortController; cleanup: (() => void)[]; objectIds?: string[]; temporal?: TimeSeriesRecord | null; buildings?: BuildingPlacement
  tilesPlacement?: { original: Matrix4; center: Cartographic | undefined; revision: number; aligned: boolean; sampling: boolean; terrainHeight?: number }
  viewport?: boolean; viewAbort?: AbortController; viewVersion?: number; viewPending?: boolean; weights?: Map<string, number>
  bounds?: { west: number; south: number; east: number; north: number } | null
  viewportVisible?: boolean
  viewportKey?: string
  renderRequest?: Promise<void>
  sourceKey?: string; loading?: Promise<void>; tilesReady?: boolean
  diagnostic?: { generation: number; loaded: number; unloaded: number; last: number }
  featureCache?: Map<string, CachedFeature>; coverage?: { bounds: Bounds; key: string; complete: boolean }; buildingsOnly?: boolean; featureUse?: number
  tiles?: TileViewport; render?: RenderDescriptor | null; tileGroups?: Map<string, string>
  styles?: Map<string, MapViewportFeature['__display']>; sources?: Map<string, string[]>
}
type CachedFeature = ReturnType<typeof featureMeasure> & {
  feature: MapViewportFeature; entities: Entity[]; buildings: Building[]; used: number; outsideSince?: number
}

export interface MapPoint {
  longitude: number
  latitude: number
}

export interface UrbanGridHover {
  gridId: string
  prediction: number | null
  reference: number | null
  error: number | null
  x: number
  y: number
}

export interface UrbanGridSelection {
  gridId: string
  geometry: GeoJSON.Geometry
}

type CalibrationCallbacks = {
  moved: (east: number, north: number) => void
  invalidated: () => void
  notice: (message: string) => void
}

type TilesCalibration = {
  layer: MapLayer
  tileset: Cesium3DTileset
  brightness: number
  baseline: Matrix4
  coordinates: ReturnType<typeof calibrationFrame>
  marker: Entity
  position: ConstantPositionProperty
  callbacks: CalibrationCallbacks
  offsets: TilesCalibrationOffsets
  terrain: boolean
  initialGround: Cartesian3
  initialGroundHeight?: number
  ground: Cartesian3
  groundHeight?: number
  picking?: 'pivot' | 'ground'
  drag?: { plane: Plane; start: Cartesian3; east: number; north: number; previousInputs: boolean }
}

function tilesetOrigin(transform: Matrix4 | undefined): TilesGroundAnchor | null {
  if (!transform || transform[3] !== 0 || transform[7] !== 0 || transform[11] !== 0 || transform[15] !== 1
    || !Array.from({ length: 16 }, (_, index) => transform[index]).every(Number.isFinite)) return null
  const origin = Cartographic.fromCartesian(Matrix4.getTranslation(transform, new Cartesian3()))
  if (!origin || ![origin.longitude, origin.latitude, origin.height].every(Number.isFinite)
    || Math.abs(origin.height) > 100_000) return null
  return {
    longitude: CesiumMath.toDegrees(origin.longitude),
    latitude: CesiumMath.toDegrees(origin.latitude),
    height: origin.height,
  }
}

export interface MapControllerOptions {
  /** Show ion world terrain when it is available; defaults to true. */
  terrain?: boolean
  projectImageryUrl?: string
  onGroundClick?: (point: MapPoint) => void
  onCameraMove?: () => void
}

export function createMapController(
  container: HTMLElement,
  onPick: (selection: Selection | null) => void,
  onNotice: (message: string) => void,
  onBoundaryState: (state: BoundaryState) => void = () => {},
  onNavigation: (state: NavigationReading, settled: boolean) => void = () => {},
  options: MapControllerOptions = {},
) {
  const viewer = new Viewer(container, {
    baseLayer: false,
    baseLayerPicker: false,
    geocoder: false,
    homeButton: false,
    sceneModePicker: false,
    navigationHelpButton: false,
    animation: false,
    timeline: false,
    fullscreenButton: false,
    infoBox: false,
    selectionIndicator: false,
    requestRenderMode: true,
    maximumRenderTimeChange: Infinity,
    depthPlaneEllipsoidOffset: -100,
    contextOptions: { webgl: { alpha: false } },
  })
  viewer.scene.globe.baseColor = Color.fromCssColorString('#d4e0e4')
  viewer.scene.backgroundColor = Color.fromCssColorString('#0b1728')
  viewer.scene.globe.depthTestAgainstTerrain = true
  viewer.scene.screenSpaceCameraController.minimumZoomDistance = 30
  // A viewer created without terrain starts on the flat WGS84 ellipsoid.
  const flatTerrain = viewer.terrainProvider
  let worldTerrain: TerrainProvider | undefined
  let terrainEnabled = options.terrain ?? true
  const entries = new Map<MapLayer, Entry>()
  let alive = true
  let imageOverlay: Entity | undefined
  let imageControlPoints: Entity[] = []
  async function setImageOverlay(url: string | null, bounds?: number[], opacity = .65) {
    if (!alive) return
    if (imageOverlay) viewer.entities.remove(imageOverlay)
    imageOverlay = url && bounds ? viewer.entities.add({ rectangle: {
      coordinates: Rectangle.fromDegrees(bounds[0]!, bounds[1]!, bounds[2]!, bounds[3]!),
      material: new ImageMaterialProperty({ image: url, transparent: true, color: Color.WHITE.withAlpha(opacity) }),
    } }) : undefined
    viewer.scene.requestRender()
  }
  function setImageControlPoints(points: (MapPoint & { label: string })[]) {
    for (const entity of imageControlPoints) viewer.entities.remove(entity)
    imageControlPoints = points.map(point => viewer.entities.add({
      position: Cartesian3.fromDegrees(point.longitude, point.latitude),
      point: { pixelSize: 12, color: Color.fromCssColorString('#2453db'), outlineColor: Color.WHITE, outlineWidth: 2, disableDepthTestDistance: Number.POSITIVE_INFINITY },
      label: { text: point.label, font: 'bold 15px sans-serif', fillColor: Color.WHITE,
        outlineColor: Color.fromCssColorString('#173b8c'), outlineWidth: 4, style: LabelStyle.FILL_AND_OUTLINE,
        pixelOffset: new Cartesian2(0, -18), disableDepthTestDistance: Number.POSITIVE_INFINITY },
    }))
    viewer.scene.requestRender()
  }
  let active = true
  const drainageOverlays = new Set<DrainageOverlay>()
  let activityVersion = 0
  const tileCache = tilesCacheSettings(import.meta.env ?? {})
  let tileGeneration = 0

  const sourceKey = (layer: MapLayer) => JSON.stringify([layer.id, layer.type, layer.url, layer.asset_id, layer.asset_version, layer.tiles_revision ?? 0, layer.campus, layer.building_display])
  function rebalanceTiles() {
    const models = [...entries.values()].map(entry => entry.resource).filter(resource => resource instanceof Cesium3DTileset)
    const budget = tilesCacheBudget(tileCache, models.length)
    for (const model of models) Object.assign(model, budget)
  }
  function diagnoseTiles(layer: MapLayer, entry: Entry, event: string, force = false) {
    const diagnostic = entry.diagnostic
    if (!diagnostic || !force && performance.now() - diagnostic.last < 10_000) return
    diagnostic.last = performance.now()
    console.debug('[3dtiles]', { layer: layer.id, event, generation: diagnostic.generation,
      asset: layer.asset_id, version: layer.asset_version, revision: layer.tiles_revision ?? 0,
      loaded: diagnostic.loaded, unloaded: diagnostic.unloaded,
      bytes: (entry.resource as Cesium3DTileset | undefined)?.totalMemoryUsageInBytes ?? 0 })
  }
  let boundaryVersion = 0
  let boundaryAbort: AbortController | undefined
  let boundary: GeoJsonDataSource | undefined
  let pointMarker: Entity | undefined
  let pointPicking: ((point: MapPoint) => void) | undefined
  let selectedOverlay: Entity | undefined
  let selectedRoad: GeoJsonDataSource | undefined
  let overlayVersion = 0
  let selectedOverlayLayer: string | undefined
  let selectedOverlayObject: ObjectRecord | undefined
  let pickVersion = 0
  let roadPickAbort: AbortController | undefined
  const poiHistory = new Map<string, PoiPlacement>()
  let displayMpp: number | undefined
  let releaseTimer: ReturnType<typeof setInterval> | undefined
  const labelCanvas = container.ownerDocument?.createElement('canvas')
  const labelContext = labelCanvas?.getContext?.('2d')
  if (labelContext) labelContext.font = '12px sans-serif'
  let pointer: NavigationReading['pointer'] = null
  let pointerPosition: Cartesian2 | undefined
  let urbanHoverHandler: ((value: UrbanGridHover | null) => void) | null = null
  let urbanHoverActive = false
  let urbanSelection: UrbanGridSelection | null = null
  let urbanSelectionCanvas: HTMLCanvasElement | undefined
  let urbanSelectionRenderRemover: (() => void) | undefined
  let navigationInsets: NavigationInsets = {}
  let homeRegion: RegionTarget | undefined
  let homeResource: Resource | undefined
  let autoFrame = true
  let areaMode: 'box' | 'polygon' | null = null
  let areaPoints: MapPoint[] = []
  let areaClickStarts: number[] = []
  let areaCallback: ((geometry: GeometryDocument) => void) | undefined
  let areaCancelled: (() => void) | undefined
  let boxStart: Cartesian2 | undefined
  let previousInputs = true
  let areaSurface: HTMLDivElement | undefined
  let areaHandler: ScreenSpaceEventHandler | undefined
  const draftEntities: Entity[] = []
  let highlightLayerId: string | null = null
  let highlightIds = new Set<string>()
  let activeObjectId: string | undefined
  let modelPick: ModelPick | undefined
  let tilesCalibration: TilesCalibration | undefined
  const highlightRestorers: (() => void)[] = []

  const symbolEntities = () => [...viewer.entities.values, ...[...entries.values()].flatMap(entry =>
    entry.resource instanceof GeoJsonDataSource ? entry.resource.entities.values : [])]
    .filter(entity => entity.billboard || entity.point || entity.label)
  const markerOcclusion = createMarkerOcclusion(viewer.scene, {
    symbols: symbolEntities,
    ready: () => viewer.dataSourceDisplay.update(viewer.clock.currentTime),
    active: entity => viewer.entities.values.includes(entity) || [...entries.values()].some(entry =>
      entry.resource instanceof GeoJsonDataSource && entry.resource.entities.values.includes(entity)),
    hasModels: () => [...entries].some(([layer, entry]) => layer.attached && layer.visible &&
      (entry.resource instanceof Cesium3DTileset || entry.resource instanceof GeoJsonDataSource && !!entry.buildings?.items.length)),
  })
  const circleSymbols = new WeakMap<Entity, { size: number; stroke: string; outline: number }>()
  function prepareMarker(entity: Entity) {
    const time = viewer.clock.currentTime
    if (entity.point) {
      const value = <T,>(property: { getValue?: (time: typeof viewer.clock.currentTime) => T } | T | undefined, fallback: T): T =>
        (property && typeof property === 'object' && 'getValue' in property ? property.getValue?.(time) : property) as T ?? fallback
      const size = value(entity.point.pixelSize, 1)
      const outline = value(entity.point.outlineWidth, 0)
      const stroke = value(entity.point.outlineColor, Color.BLACK).toCssColorString()
      circleSymbols.set(entity, { size, stroke, outline })
      entity.billboard = new BillboardGraphics({
        image: circleMarkerImage(size, value(entity.point.color, Color.WHITE).toCssColorString(), stroke, outline),
        width: size + outline * 2, height: size + outline * 2,
        heightReference: value(entity.point.heightReference, HeightReference.NONE),
        verticalOrigin: VerticalOrigin.CENTER, horizontalOrigin: HorizontalOrigin.CENTER,
      })
      entity.point = undefined
    }
    if (!entity.billboard) return
    const billboard = entity.billboard
    billboard.disableDepthTestDistance = new ConstantProperty(0)
    billboard.eyeOffset = new CallbackProperty((time, result: Cartesian3 | undefined) => {
      const position = entity.position?.getValue(time)
      result ??= new Cartesian3()
      if (!position || !markerOcclusion.allowed(entity, position,
        billboard.heightReference?.getValue(time) === HeightReference.CLAMP_TO_TERRAIN,
        entity === selectedOverlay || entity === pointMarker || entity === tilesCalibration?.marker))
        return Cartesian3.clone(Cartesian3.ZERO, result)
      const size = Math.max(billboard.width?.getValue(time) ?? 1, billboard.height?.getValue(time) ?? 1)
      return markerEyeOffset(viewer.scene, position, size,
        billboard.heightReference?.getValue(time) === HeightReference.CLAMP_TO_TERRAIN, result)
    }, false)
    if (entity.label) {
      entity.label.eyeOffset = billboard.eyeOffset
      entity.label.disableDepthTestDistance = new ConstantProperty(0)
    }
  }
  function addEntity(options: NonNullable<ConstructorParameters<typeof Entity>[0]>) {
    const entity = viewer.entities.add(options)
    prepareMarker(entity)
    return entity
  }

  function restoreHighlights() {
    for (const restore of highlightRestorers) restore()
    highlightRestorers.length = 0
  }
  function changeHighlight(target: object, key: string, value: unknown) {
    const properties = target as Record<string, unknown>
    const previous = properties[key]
    highlightRestorers.push(() => { properties[key] = previous })
    properties[key] = value
  }
  function paintModelFeature(pick: ModelPick) {
    const feature = pick.feature
    if (!feature || Color.equals(feature.target.color, feature.tint)) return
    feature.original = Color.clone(feature.target.color)
    const tileset = entries.get(pick.layer)?.resource
    const shaderAppliesOpacity = tileset instanceof Cesium3DTileset && tileset.customShader
    feature.target.color = Color.fromCssColorString('#f59e0b').withAlpha(shaderAppliesOpacity ? 1 : pick.layer.opacity)
    // Cesium stores feature colors as bytes, so compare against the color it actually applied.
    feature.tint = Color.clone(feature.target.color)
  }
  function restoreModelFeature(pick: ModelPick) {
    const feature = pick.feature
    if (feature?.original && Color.equals(feature.target.color, feature.tint)) feature.target.color = feature.original
    pick.feature = undefined
  }
  function clearModelPick() {
    if (!modelPick) return
    restoreModelFeature(modelPick)
    modelPick.cancelMarker?.()
    if (modelPick.marker) viewer.entities.remove(modelPick.marker)
    modelPick = undefined
    viewer.scene.requestRender()
  }
  function markModelSurface(pick: ModelPick, hit: unknown, position: Cartesian2) {
    const scene = viewer.scene
    // The next frame invalidates depth cached by pointer tracking at the same pixel.
    const stop = scene.postRender.addEventListener(() => {
      stop()
      pick.cancelMarker = undefined
      queueMicrotask(() => {
        if (modelPick !== pick || scene.pick(position, 1, 1) !== hit) return
        const previous = scene.pickTranslucentDepth
        let surface: Cartesian3 | undefined
        try {
          scene.pickTranslucentDepth = true
          surface = scene.pickPosition(position)
        } finally {
          scene.pickTranslucentDepth = previous
        }
        if (!surface) return
        pick.marker = addEntity({
          position: surface,
          point: { pixelSize: 10, color: Color.fromCssColorString('#f59e0b'), outlineColor: Color.WHITE, outlineWidth: 2 },
        })
        scene.requestRender()
      })
    })
    pick.cancelMarker = stop
  }
  function entityObjectId(entry: Entry | undefined, entity: Entity) {
    if (!entry?.objectIds) return undefined
    const id = entity.id?.split('_')[0] ?? ''
    return entry?.objectIds?.includes(id) ? id : undefined
  }
  function paintEntity(entity: Entity, colorText: string, opacity: number, remember = true) {
    const set = remember ? changeHighlight : (target: object, key: string, value: unknown) => { (target as Record<string, unknown>)[key] = value }
    const color = Color.fromCssColorString(colorText)
    if (entity.polygon) set(entity.polygon, 'material', new ColorMaterialProperty(color.withAlpha(opacity * (entity.polygon.extrudedHeight ? 1 : 0.7))))
    if (entity.polyline) {
      set(entity.polyline, 'material', new ColorMaterialProperty(color.withAlpha(opacity)))
      set(entity.polyline, 'width', new ConstantProperty(remember ? 6 : 4))
    }
    if (entity.point) set(entity.point, 'color', new ConstantProperty(color.withAlpha(opacity)))
    if (entity.billboard) {
      const circle = circleSymbols.get(entity)
      set(entity.billboard, 'image', new ConstantProperty(circle
        ? circleMarkerImage(circle.size, colorText, circle.stroke, circle.outline)
        : `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9" fill="${colorText}" stroke="white" stroke-width="3"/></svg>`)}`))
      set(entity.billboard, 'color', new ConstantProperty(Color.WHITE.withAlpha(opacity)))
    }
  }
  function applyTemporal(layer: MapLayer, entry: Entry) {
    if (!(entry.resource instanceof GeoJsonDataSource) || entry.temporal === undefined) return
    const values = new Map(entry.temporal?.items.map(item => [item.object_id, item]) ?? [])
    for (const entity of entry.resource.entities.values) {
      const item = values.get(entityObjectId(entry, entity) ?? '')
      entity.show = !!item && !item.missing
      if (item && !item.missing && item.value !== null) paintEntity(entity, temporalColor(item.value, entry.temporal!.unit), layer.opacity, false)
    }
  }
  function showTemporal(layer: MapLayer, value: TimeSeriesRecord | null) {
    const entry = entries.get(layer)
    if (!entry || !alive || layer.static !== false) return
    restoreHighlights()
    entry.temporal = value
    applyTemporal(layer, entry)
    paintHighlights()
    viewer.scene.requestRender()
  }
  function paintHighlights() {
    restoreHighlights()
    if (!alive || !highlightLayerId) return
    const match = [...entries].find(([layer]) => layer.id === highlightLayerId)
    if (!match) return
    const [layer, entry] = match
    const resource = entry.resource
    if (resource instanceof GeoJsonDataSource) {
      for (const entity of resource.entities.values) {
        const id = entity.id?.split('_')[0] ?? ''
        const sources = entry.sources?.get(id) ?? [id]
        if (sources.some(source => highlightIds.has(source))) paintEntity(entity, activeObjectId && sources.includes(activeObjectId) ? '#f59e0b' : '#22c3ee', layer.opacity)
      }
    }
    viewer.scene.requestRender()
  }
  let roadHighlightsAbort: AbortController | undefined
  async function resolveRoadHighlights(layer: MapLayer, entry: Entry) {
    roadHighlightsAbort?.abort()
    if (!entry.tileGroups?.size || !entry.render?.key || !highlightIds.size || highlightLayerId !== layer.id) return
    const abort = new AbortController()
    roadHighlightsAbort = abort
    const selected = highlightIds
    const representatives = new Map([...entry.tileGroups].map(([id, group]) => [group, id]))
    const ids = [...selected]
    try {
      for (let start = 0; start < ids.length; start += 2000) {
        const response = await getRoadGroups({ layer_id: layer.id, asset_id: layer.asset_id!, version: layer.asset_version!,
          render_key: entry.render.key, object_ids: ids.slice(start, start + 2000), ...(layer.campus ? { campus: layer.campus } : {}) },
          AbortSignal.any([abort.signal, entry.abort.signal]))
        if (abort.signal.aborted || !entryCurrent(layer, entry) || highlightIds !== selected) return
        for (const group of response.groups) {
          const id = representatives.get(group.group_id)
          if (id) {
            entry.sources ??= new Map()
            entry.sources.set(id, [...new Set([...(entry.sources.get(id) ?? [id]), ...group.object_ids])])
          }
        }
        paintHighlights()
      }
    } catch (error) {
      if (!abort.signal.aborted && entryCurrent(layer, entry) && highlightIds === selected)
        onNotice(`道路选择高亮未完成：${mapLoadError(error).message}`)
    }
  }
  function highlightObjects(layerId: string | null, ids: string[], activeId?: string) {
    clearModelPick()
    roadHighlightsAbort?.abort()
    if (!layerId) { pickVersion++; roadPickAbort?.abort() }
    if (selectedOverlayObject && (selectedOverlayLayer !== layerId || selectedOverlayObject.object_id !== activeId)) clearSelectedOverlay()
    highlightLayerId = layerId
    highlightIds = new Set(ids)
    activeObjectId = activeId
    paintHighlights()
    const match = [...entries].find(([layer]) => layer.id === layerId)
    if (match) void resolveRoadHighlights(...match)
    declutterPois()
  }
  async function focusObject(layerId: string, object: ObjectRecord) {
    stopAutoFrame()
    const match = [...entries].find(([layer]) => layer.id === layerId)
    if (!alive || !match) { onNotice('所选图层尚未加载，暂时无法定位对象。'); return }
    const [layer, entry] = match
    if (layer.type === '3dtiles' && !entry.resource) { onNotice('所选图层尚未加载，暂时无法定位对象。'); return }
    if (entry.resource instanceof Cesium3DTileset) { await locate(layer); return }
    if (entry.temporal === undefined && ['poi', 'point'].includes(objectDisplayKind(object)) && object.coordinates?.length) {
      showSelectedPoi(layerId, object)
      if (!selectedOverlay) return
      await viewer.flyTo(selectedOverlay, { duration: 0.8, offset: new HeadingPitchRange(0, CesiumMath.toRadians(-55), 400) })
      viewer.scene.requestRender()
      return
    }
    if (entry.tileGroups?.size && object.geometry && ['LineString', 'MultiLineString'].includes(object.geometry.type)) {
      await showSelectedRoad(layer, object)
      if (selectedRoad) await viewer.flyTo(selectedRoad, { duration: 0.8 })
      return
    }
    const entities = entry.resource?.entities.values.filter(entity => entityObjectId(entry, entity) === object.object_id
      || entry.sources?.get(entity.id?.split('_')[0] ?? '')?.includes(object.object_id)) ?? []
    try {
      const offset = new HeadingPitchRange(0, CesiumMath.toRadians(-55), object.type === 'point' ? 400 : 0)
      if (entities.length) {
        if (!await viewer.flyTo(entities, { duration: 0.8, offset }) && alive) onNotice('对象定位失败，请重试或定位所属图层。')
        navigation(true)
        return
      }
      const positions: Cartesian3[] = []
      function addCoordinates(coordinates: unknown) {
        if (!Array.isArray(coordinates)) return
        const [longitude, latitude, height] = coordinates
        if (typeof longitude === 'number' && typeof latitude === 'number') {
          positions.push(Cartesian3.fromDegrees(longitude, latitude, typeof height === 'number' ? height : 0))
        } else {
          coordinates.forEach(addCoordinates)
        }
      }
      function addGeometry(geometry: GeometryDocument) {
        addCoordinates(geometry.coordinates)
        geometry.geometries?.forEach(addGeometry)
      }
      if (object.geometry) addGeometry(object.geometry)
      if (!positions.length) { onNotice('对象未提供可定位的几何。'); return }
      const sphere = BoundingSphere.fromPoints(positions)
      sphere.radius = Math.max(30, sphere.radius)
      viewer.camera.flyToBoundingSphere(sphere, { duration: 0.8, offset, complete: () => navigation(true) })
    } catch { if (alive) onNotice('对象定位失败，请重试或定位所属图层。') }
  }

  function clearSelectedOverlay() {
    overlayVersion++
    if (selectedOverlay) viewer.entities.remove(selectedOverlay)
    if (selectedRoad) viewer.dataSources.remove(selectedRoad, true)
    selectedRoad = undefined
    selectedOverlay = undefined
    selectedOverlayLayer = undefined
    selectedOverlayObject = undefined
    declutterPois()
  }

  async function showSelectedRoad(layer: MapLayer, object: ObjectRecord) {
    clearSelectedOverlay()
    const version = overlayVersion
    selectedOverlayLayer = layer.id
    selectedOverlayObject = object
    let pending: GeoJsonDataSource | undefined
    const current = () => alive && version === overlayVersion && layer.attached && layer.visible
    try {
      pending = await GeoJsonDataSource.load({ type: 'Feature', id: object.object_id, geometry: object.geometry, properties: {} },
        { clampToGround: true, stroke: Color.fromCssColorString('#f59e0b'), strokeWidth: 7 })
      if (!current()) return
      await viewer.dataSources.add(pending)
      if (!current()) return
      selectedRoad = pending
      viewer.scene.requestRender()
    } catch (error) {
      if (current()) onNotice(`所选路段高亮失败：${mapLoadError(error).message}`)
    } finally {
      if (pending && pending !== selectedRoad && alive) viewer.dataSources.remove(pending, true)
    }
  }

  function showSelectedPoi(layerId: string | null, object: ObjectRecord | null) {
    clearSelectedOverlay()
    const layer = [...entries.keys()].find(item => item.id === layerId)
    if (!alive || !layer?.attached || !layer.visible || !object?.coordinates?.length
      || entries.get(layer)?.temporal !== undefined
      || !['poi', 'point'].includes(objectDisplayKind(object))
      || layer.asset_id !== object.asset.asset_id || layer.asset_version !== object.asset.version) return
    selectedOverlayLayer = layerId!
    selectedOverlayObject = object
    selectedOverlay = addEntity({
      id: `selected-poi-${object.object_id}`,
      position: Cartesian3.fromDegrees(object.coordinates[0]!, object.coordinates[1]!, 0),
      point: { pixelSize: 15, color: Color.fromCssColorString('#f59e0b'), outlineColor: Color.WHITE, outlineWidth: 3,
        heightReference: HeightReference.CLAMP_TO_TERRAIN, disableDepthTestDistance: 0 },
    })
    declutterPois()
    viewer.scene.requestRender()
  }

  function declutterPois() {
    if (!alive) return
    const candidates: Parameters<typeof layoutPois>[0] = []
    const entities = new Map<string, Entity>()
    let mpp: number | undefined
    for (const [layer, entry] of entries) {
      if (entry.temporal !== undefined || !(entry.resource instanceof GeoJsonDataSource)) continue
      for (const entity of entry.resource.entities.values) {
        if (!entity.billboard && !entity.point) continue
        const objectId = entityObjectId(entry, entity) ?? entity.id
        const properties = entity.properties?.getValue?.(viewer.clock.currentTime) ?? {}
        const kind = entry.styles?.get(objectId)?.kind ?? displayKind({ type: 'Point' }, properties)
        if (kind === 'point' || selectedOverlayObject?.object_id === objectId && selectedOverlayLayer === layer.id) {
          entity.show = false
          continue
        }
        mpp ??= stableMetersPerPixel()
        const style = pointStyle(properties, kind, mpp)
        if (!style.eligible) { entity.show = false; continue }
        if (!layer.attached || !layer.visible) { entity.show = false; continue }
        const position = entity.position?.getValue(viewer.clock.currentTime)
        const screen = position && viewer.scene.cartesianToCanvasCoordinates?.(position)
        if (!screen || screen.x < 0 || screen.y < 0 || screen.x > viewer.scene.canvas.clientWidth || screen.y > viewer.scene.canvas.clientHeight) { entity.show = false; continue }
        const id = `${layer.id}:${entity.id}`
        const text = style.name
        candidates.push({ id, x: screen.x, y: screen.y, text, weight: entry.weights?.get(objectId) ?? pointWeight(properties),
          priority: style.priority, selected: objectId === activeObjectId && layer.id === highlightLayerId, iconSize: 16 })
        entities.set(id, entity)
      }
    }
    const cells = new Map<string, typeof candidates[number]>()
    for (const candidate of [...candidates].sort((a, b) => Number(!!b.selected) - Number(!!a.selected)
      || Number(!!poiHistory.get(b.id)?.visible) - Number(!!poiHistory.get(a.id)?.visible)
      || b.weight - a.weight || b.priority - a.priority || a.id.localeCompare(b.id))) {
      const entity = entities.get(candidate.id)!
      const position = entity.position?.getValue(viewer.clock.currentTime)
      const coordinate = position && Cartographic.fromCartesian(position)
      const cell = coordinate ? pointCell(CesiumMath.toDegrees(coordinate.longitude), CesiumMath.toDegrees(coordinate.latitude), mpp ?? 1) : candidate.id
      if (!cells.has(cell) || candidate.selected) cells.set(cell, candidate)
      entity.show = false
    }
    const layout = layoutPois([...cells.values()], poiHistory, text => labelContext?.measureText(text).width ?? text.length * 12)
    const present = new Set([...entries].flatMap(([layer, entry]) => entry.resource instanceof GeoJsonDataSource
      ? entry.resource.entities.values.map(entity => `${layer.id}:${entity.id}`) : []))
    for (const id of poiHistory.keys()) if (!present.has(id)) poiHistory.delete(id)
    for (const item of layout) {
      const entity = entities.get(item.id)!
      entity.show = item.visible
      if (entity.label) {
        entity.label.show = new ConstantProperty(item.visible && item.labelVisible)
        entity.label.pixelOffset = new ConstantProperty(new Cartesian2(item.anchor === 'right' ? 12 : item.anchor === 'left' ? -12 : 0, item.anchor === 'top' ? -12 : 0))
        entity.label.horizontalOrigin = new ConstantProperty(item.anchor === 'right' ? HorizontalOrigin.LEFT : item.anchor === 'left' ? HorizontalOrigin.RIGHT : HorizontalOrigin.CENTER)
        entity.label.verticalOrigin = new ConstantProperty(item.anchor === 'top' ? VerticalOrigin.BOTTOM : VerticalOrigin.CENTER)
      }
      poiHistory.set(item.id, item)
    }
    viewer.scene.requestRender()
  }

  function clearDraft() {
    for (const entity of draftEntities) viewer.entities.remove(entity)
    draftEntities.length = 0
  }
  function drawDraft(points: MapPoint[]) {
    clearDraft()
    const positions = points.map(point => Cartesian3.fromDegrees(point.longitude, point.latitude))
    if (positions.length > 1) draftEntities.push(addEntity({ polyline: {
      positions, width: 3, clampToGround: true, material: Color.fromCssColorString('#f5a400'),
    } }))
    for (const position of positions) draftEntities.push(addEntity({ position,
      point: { pixelSize: 6, color: Color.fromCssColorString('#f5a400'), heightReference: HeightReference.CLAMP_TO_TERRAIN, disableDepthTestDistance: 0 } }))
    viewer.scene.requestRender()
  }
  function setAreaPreview(geometry: GeometryDocument | null) {
    if (!alive || areaMode) return
    clearDraft()
    if (geometry?.type === 'Polygon') {
      const ring = (geometry.coordinates as number[][][])[0]!
      const positions = ring.map(([lon, lat]) => Cartesian3.fromDegrees(lon!, lat!))
      const color = Color.fromCssColorString('#f5a400')
      draftEntities.push(addEntity({
        polyline: { positions, width: 3, clampToGround: true, material: color },
        polygon: { hierarchy: positions.slice(0, -1), material: color.withAlpha(0.16) },
      }))
    }
    viewer.scene.requestRender()
  }
  function groundPoint(position: Cartesian2): MapPoint | null {
    const target = groundAt(position)
    if (!target) return null
    const coordinates = Cartographic.fromCartesian(target)
    return { longitude: CesiumMath.toDegrees(coordinates.longitude), latitude: CesiumMath.toDegrees(coordinates.latitude) }
  }
  function cancelAreaSelection() {
    if (!areaMode) return
    areaMode = null
    areaPoints = []
    areaClickStarts = []
    boxStart = undefined
    areaCallback = undefined
    areaHandler?.destroy()
    areaHandler = undefined
    areaSurface?.remove()
    areaSurface = undefined
    viewer.scene.screenSpaceCameraController.enableInputs = previousInputs
    clearDraft()
    const cancelled = areaCancelled
    areaCancelled = undefined
    cancelled?.()
    if (alive) viewer.scene.requestRender()
  }
  function beginAreaSelection(mode: 'box' | 'polygon', callback: (geometry: GeometryDocument) => void, cancelled?: () => void) {
    if (!alive) return
    if (tilesCalibration) endTilesCalibration(true)
    cancelAreaSelection()
    cancelPointPicking()
    stopAutoFrame()
    areaMode = mode
    areaCallback = callback
    areaCancelled = cancelled
    previousInputs = viewer.scene.screenSpaceCameraController.enableInputs
    viewer.scene.screenSpaceCameraController.enableInputs = false
    // Keep drawing events off the camera canvas, including the final mouse-up.
    areaSurface = container.ownerDocument.createElement('div')
    Object.assign(areaSurface.style, { position: 'absolute', inset: '0', zIndex: '1', cursor: 'crosshair', touchAction: 'none' })
    areaSurface.setAttribute('aria-label', '地面范围绘制')
    container.appendChild(areaSurface)
    areaHandler = new ScreenSpaceEventHandler(areaSurface)
    for (const type of [ScreenSpaceEventType.LEFT_CLICK, ScreenSpaceEventType.LEFT_DOWN, ScreenSpaceEventType.LEFT_UP, ScreenSpaceEventType.MOUSE_MOVE])
      areaHandler.setInputAction(handler.getInputAction(type), type)
    areaHandler.setInputAction((event: { position: Cartesian2 }) => {
      if (!alive || areaMode !== 'polygon') return
      // Cesium emits two single clicks before a double-click, possibly a few pixels apart.
      areaPoints.length = areaClickStarts[0] ?? areaPoints.length
      areaClickStarts = []
      const point = groundPoint(event.position)
      if (point) areaPoints.push(point)
      drawDraft(areaPoints)
      finishAreaSelection()
    }, ScreenSpaceEventType.LEFT_DOUBLE_CLICK)
  }
  function finishAreaSelection() {
    if (!alive || !areaMode) return false
    if (new Set(areaPoints.map(point => `${point.longitude},${point.latitude}`)).size < 3) {
      onNotice('选择范围至少需要三个不同的地面点。')
      return false
    }
    const coordinates = areaPoints.map(point => [point.longitude, point.latitude])
    coordinates.push([...coordinates[0]!])
    const callback = areaCallback
    cancelAreaSelection()
    callback?.({ type: 'Polygon', coordinates: [coordinates] })
    return true
  }
  function boxPoints(end: Cartesian2) {
    if (!boxStart || boxStart.x === end.x || boxStart.y === end.y) return null
    const left = Math.min(boxStart.x, end.x), right = Math.max(boxStart.x, end.x)
    const top = Math.min(boxStart.y, end.y), bottom = Math.max(boxStart.y, end.y)
    const points = [new Cartesian2(left, top), new Cartesian2(right, top), new Cartesian2(right, bottom), new Cartesian2(left, bottom)].map(groundPoint)
    return points.every(point => point !== null) ? points as MapPoint[] : null
  }

  function getCamera(): CameraState {
    const position = viewer.camera.positionCartographic
    return { longitude: CesiumMath.toDegrees(position.longitude), latitude: CesiumMath.toDegrees(position.latitude),
      height: position.height, heading: viewer.camera.heading, pitch: viewer.camera.pitch, roll: viewer.camera.roll,
      scene_mode: viewer.scene.mode === SceneMode.SCENE2D ? '2d' : '3d' }
  }
  function groundAt(position: Cartesian2) {
    const ray = viewer.camera.getPickRay(position)
    return (ray && viewer.scene.globe.pick(ray, viewer.scene))
      ?? viewer.camera.pickEllipsoid(position, viewer.scene.globe.ellipsoid)
  }
  function getDisplayRegionExtent() {
    const { clientWidth: width, clientHeight: height } = viewer.scene.canvas
    if (!alive || !width || !height || viewer.scene.mode === SceneMode.MORPHING) return null
    const center = groundAt(new Cartesian2(width / 2, height / 2))
    if (!center) return null
    const left = groundAt(new Cartesian2(width / 4, height / 2))
    const right = groundAt(new Cartesian2(width * 3 / 4, height / 2))
    if (!left || !right) return null
    const radius_m = Cartesian3.distance(left, right)
    if (radius_m <= 0 || radius_m >= 25_000) return null
    const point = Cartographic.fromCartesian(center)
    return point ? { longitude: CesiumMath.toDegrees(point.longitude), latitude: CesiumMath.toDegrees(point.latitude), radius_m } : null
  }
  function getWeatherPoint(): MapPoint | null {
    const extent = getDisplayRegionExtent()
    return extent ? { longitude: extent.longitude, latitude: extent.latitude } : null
  }
  function navigation(settled = false) {
    if (!alive || viewer.scene.mode === SceneMode.MORPHING) return
    const target = pointerPosition ? (viewer.scene.pickPositionSupported ? viewer.scene.pickPosition(pointerPosition) : undefined) ?? groundAt(pointerPosition) : undefined
    const position = target ? Cartographic.fromCartesian(target) : undefined
    pointer = position ? { longitude: CesiumMath.toDegrees(position.longitude), latitude: CesiumMath.toDegrees(position.latitude), height: position.height } : null
    const canvas = viewer.scene.canvas
    const visibleCenter = visibleMapCenter(canvas.clientWidth, canvas.clientHeight, navigationInsets)
    const centerGround = visibleCenter ? groundAt(new Cartesian2(visibleCenter.x, visibleCenter.y)) : undefined
    const centerPosition = centerGround ? Cartographic.fromCartesian(centerGround) : undefined
    const center = centerPosition ? { longitude: CesiumMath.toDegrees(centerPosition.longitude), latitude: CesiumMath.toDegrees(centerPosition.latitude), height: centerPosition.height } : null
    const y = canvas.clientHeight - 40
    const first = groundAt(new Cartesian2(canvas.clientWidth / 2 - 50, y))
    const second = groundAt(new Cartesian2(canvas.clientWidth / 2 + 50, y))
    let scale = null
    if (first && second) {
      const start = Cartographic.fromCartesian(first), end = Cartographic.fromCartesian(second)
      scale = scaleForDistance(new EllipsoidGeodesic(start, end, viewer.scene.globe.ellipsoid).surfaceDistance)
    }
    onNavigation({ camera: getCamera(), pointer, center, scale }, settled && !displayFlight)
  }
  let displayFlight: symbol | undefined
  let zoomMotion: { position: Cartesian3; updated?: number; adjusting: boolean } | undefined
  let buttonZoom: { started: number; distance: number; applied: number } | undefined
  let zoomCameraChanged = false
  function stopAutoFrame() {
    autoFrame = false
    zoomMotion = undefined
    buttonZoom = undefined
    zoomCameraChanged = false
  }
  function markZoom(zoomingOut: boolean) {
    if (!zoomingOut || viewer.scene.mode !== SceneMode.SCENE3D || !viewer.scene.screenSpaceCameraController.enableInputs) {
      stopAutoFrame()
      return
    }
    autoFrame = false
    buttonZoom = undefined
    zoomMotion ??= { position: Cartesian3.clone(viewer.camera.positionWC), adjusting: false }
  }
  function frameGlobeDuringZoom(elapsed: number) {
    const { camera, scene } = viewer
    const { frustum } = camera
    if (scene.mode !== SceneMode.SCENE3D || camera.positionCartographic.height < 100_000
      || !(frustum instanceof PerspectiveFrustum)) return false
    const { canvas } = scene
    const { aspectRatio, fovy } = frustum
    if (!canvas.clientWidth || !canvas.clientHeight || !aspectRatio || !fovy) return false

    const destination = Cartesian3.clone(camera.positionWC)
    const distance = Cartesian3.magnitude(destination)
    const towardEarth = Cartesian3.divideByScalar(destination, -distance, new Cartesian3())
    const angularRadius = Math.asin(Math.min(1, Ellipsoid.WGS84.maximumRadius / distance))
    const halfHeight = Math.tan(fovy / 2)
    const fit = Math.atan(0.9 * halfHeight * Math.min(1, aspectRatio))
    // Fade the regional framing allowance out as the globe fits the shorter edge.
    const regionalWeight = Math.max(0, Math.min(1, (angularRadius / fit - 1) / 0.5))
    if (regionalWeight === 1 && camera.pickEllipsoid(new Cartesian2(canvas.clientWidth / 2, canvas.clientHeight / 3))) return false
    const limit = Math.max(0, angularRadius - Math.atan(halfHeight / 3))
      * regionalWeight ** 2 * (3 - 2 * regionalWeight)
    const direction = camera.directionWC
    const up = camera.upWC
    const offset = Cartesian3.angleBetween(direction, towardEarth)
    const correction = offset - limit
    if (correction <= 1e-6) return false
    const cross = Cartesian3.cross(direction, towardEarth, new Cartesian3())
    const axis = Cartesian3.magnitudeSquared(cross) > 1e-16 ? Cartesian3.normalize(cross, cross) : up
    // Keep part of the globe in view even when a single zoom step is very large.
    const visibleLimit = angularRadius + Math.atan(0.6 * halfHeight * Math.min(1, aspectRatio))
    const turn = correction < Math.PI / 900 ? correction
      : Math.max(offset - visibleLimit, correction * (1 - Math.exp(-elapsed / 45)))
    const rotation = Matrix3.fromQuaternion(Quaternion.fromAxisAngle(axis, turn))
    camera.setView({ destination, orientation: {
      direction: Matrix3.multiplyByVector(rotation, direction, new Cartesian3()),
      up: Matrix3.multiplyByVector(rotation, up, new Cartesian3()),
    } })
    scene.requestRender()
    return true
  }

  function updateZoomFrame() {
    const motion = zoomMotion
    if (!motion) return
    const now = performance.now()
    if (buttonZoom) {
      const progress = Math.min(1, (now - buttonZoom.started) / 220)
      const distance = buttonZoom.distance * (1 - (1 - progress) ** 2)
      viewer.camera.zoomOut(distance - buttonZoom.applied)
      buttonZoom.applied = distance
      if (progress === 1) buttonZoom = undefined
      viewer.scene.requestRender()
    }
    const position = viewer.camera.positionWC
    if (Cartesian3.distance(motion.position, position) > 0.01 || motion.adjusting) {
      Cartesian3.clone(position, motion.position)
      motion.adjusting = frameGlobeDuringZoom(Math.min(40, now - (motion.updated ?? now - 16)))
      motion.updated = now
    }
    if (zoomCameraChanged) {
      zoomCameraChanged = false
      navigation()
    }
  }
  function onWheel(event: WheelEvent) {
    if (event.deltaY) {
      cancelDisplayFlight()
      markZoom(event.deltaY > 0)
    }
  }
  function onPointerDown() {
    cancelDisplayFlight()
    stopAutoFrame()
  }
  // Cesium applies wheel, pinch and inertia before postUpdate, then draws the frame.
  const navigationCleanup = [viewer.scene.postUpdate.addEventListener(updateZoomFrame),
    viewer.camera.changed.addEventListener(() => { if (zoomMotion) zoomCameraChanged = true; else navigation() }),
    viewer.camera.moveEnd.addEventListener(() => {
      if (buttonZoom || zoomMotion?.adjusting) return
      zoomMotion = undefined
      zoomCameraChanged = false
      navigation(true)
      refreshViewports()
    }),
    viewer.scene.morphComplete.addEventListener(() => {
      syncTerrainDepth()
      navigation(true)
      refreshViewports()
    })]
  if (options.onCameraMove) navigationCleanup.push(viewer.camera.moveStart.addEventListener(options.onCameraMove))

  function useCameraProjection(mode: CameraState['scene_mode']) {
    if (mode === '2d' && tilesCalibration) endTilesCalibration(true)
    if (viewer.scene.mode === SceneMode.MORPHING) viewer.scene.completeMorph()
    if (mode === '2d' && viewer.scene.mode !== SceneMode.SCENE2D) viewer.scene.morphTo2D(0)
    if (mode === '3d' && viewer.scene.mode !== SceneMode.SCENE3D) viewer.scene.morphTo3D(0)
  }

  function setCamera(camera: CameraState) {
    if (!alive || !validCamera(camera)) return false
    stopAutoFrame()
    displayFlight = undefined
    viewer.camera.cancelFlight()
    useCameraProjection(camera.scene_mode)
    viewer.camera.setView({ destination: Cartesian3.fromDegrees(camera.longitude, camera.latitude, camera.height),
      orientation: { heading: camera.heading, pitch: camera.pitch, roll: camera.roll } })
    viewer.scene.requestRender()
    navigation(true)
    return true
  }

  function cancelDisplayFlight() {
    if (displayFlight) viewer.camera.cancelFlight()
  }

  function flyToCamera(camera: CameraState) {
    if (!alive || !validCamera(camera)) return false
    if (typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return setCamera(camera)

    stopAutoFrame()
    const flight = displayFlight = Symbol()
    viewer.camera.cancelFlight()
    options.onCameraMove?.()
    useCameraProjection(camera.scene_mode)
    const start = getCamera()
    const distance = Cartesian3.distance(
      Cartesian3.fromDegrees(start.longitude, start.latitude),
      Cartesian3.fromDegrees(camera.longitude, camera.latitude),
    )
    const far = distance >= 1_000
    const height = Math.max(start.height, camera.height)
    // Raise local views above both endpoints. A view already at regional scale can descend directly.
    const maximumHeight = far && height < 50_000
      ? height + Math.min(500_000, Math.max(300, distance * 0.22))
      : undefined
    const settle = () => {
      if (!alive || flight !== displayFlight) return
      displayFlight = undefined
      navigation(true)
      refreshViewports()
    }
    viewer.camera.flyTo({
      destination: Cartesian3.fromDegrees(camera.longitude, camera.latitude, camera.height),
      orientation: { heading: camera.heading, pitch: camera.pitch, roll: camera.roll },
      duration: far ? 1.8 : 1.1, easingFunction: EasingFunction.CUBIC_IN_OUT, maximumHeight,
      complete: settle, cancel: settle,
    })
    viewer.scene.requestRender()
    return true
  }

  function north() { setCamera({ ...getCamera(), heading: 0, roll: 0 }) }
  function clearPointer() {
    pointerPosition = undefined
    navigation()
    if (urbanHoverActive) {
      urbanHoverActive = false
      urbanHoverHandler?.(null)
    }
  }

  function updateUrbanHover(position: Cartesian2) {
    const callback = urbanHoverHandler
    if (!callback) return
    let properties: Record<string, unknown> | undefined
    for (const picked of viewer.scene.drillPick(position, 8) ?? []) {
      const entity = picked?.id
      if (!(entity instanceof Entity)) continue
      const values = entity.properties?.getValue(viewer.clock.currentTime) as Record<string, unknown> | undefined
      if (values && values.urban_grid_id !== undefined) {
        properties = values
        break
      }
    }
    if (!properties) {
      if (urbanHoverActive) {
        urbanHoverActive = false
        callback(null)
      }
      return
    }
    const numeric = (value: unknown) => typeof value === 'number' && Number.isFinite(value) ? value : null
    const bounds = viewer.scene.canvas.getBoundingClientRect()
    urbanHoverActive = true
    callback({
      gridId: String(properties.urban_grid_id),
      prediction: numeric(properties.urban_prediction),
      reference: numeric(properties.urban_reference),
      error: numeric(properties.urban_error),
      x: bounds.left + position.x,
      y: bounds.top + position.y,
    })
  }
  viewer.scene.canvas.addEventListener?.('pointerdown', onPointerDown)
  viewer.scene.canvas.addEventListener?.('wheel', onWheel)
  viewer.scene.canvas.addEventListener?.('mouseleave', clearPointer)

  function cancelPointPicking() {
    pointPicking = undefined
    if (!alive) return
    if (pointMarker) viewer.entities.remove(pointMarker)
    pointMarker = undefined
    viewer.scene.requestRender()
  }

  function showPoint(point: MapPoint) {
    if (pointMarker) viewer.entities.remove(pointMarker)
    pointMarker = addEntity({
      position: Cartesian3.fromDegrees(point.longitude, point.latitude, 0),
      point: {
        pixelSize: 16,
        color: Color.fromCssColorString('#f59e0b'),
        outlineColor: Color.WHITE,
        outlineWidth: 3,
        heightReference: HeightReference.CLAMP_TO_TERRAIN,
      },
    })
    viewer.scene.requestRender()
  }

  function beginPointPicking(callback: (point: MapPoint) => void) {
    if (!alive) return
    if (tilesCalibration) endTilesCalibration(true)
    cancelAreaSelection()
    cancelPointPicking()
    pointPicking = callback
    onPick(null)
  }

  function goToPoint(point: MapPoint) {
    if (!alive) return
    stopAutoFrame()
    cancelAreaSelection()
    pointPicking = undefined
    showPoint(point)
    if (viewer.scene.mode !== SceneMode.SCENE3D) viewer.scene.morphTo3D(0)
    viewer.camera.flyToBoundingSphere(
      new BoundingSphere(
        Cartesian3.fromDegrees(point.longitude, point.latitude, 0),
        1,
      ),
      {
        offset: new HeadingPitchRange(0, CesiumMath.toRadians(-60), 1000),
        duration: 1.2,
        complete: () => navigation(true),
      },
    )
  }

  async function setRegionBoundary(id: string | null, frame = false) {
    if (!alive) return
    const version = ++boundaryVersion
    boundaryAbort?.abort()
    if (boundary) viewer.dataSources.remove(boundary, true)
    boundary = undefined
    viewer.scene.requestRender()
    if (!id || id === 'demo' || id.startsWith('demo-')) {
      onBoundaryState({ status: 'idle' })
      return
    }
    const abort = new AbortController()
    boundaryAbort = abort
    const current = () => alive && version === boundaryVersion
    onBoundaryState({ status: 'loading' })
    let pending: GeoJsonDataSource | undefined
    try {
      const data = await fetchRegionBoundary(
        id,
        AbortSignal.any([abort.signal, AbortSignal.timeout(20_000)]),
      )
      if (!current()) return
      pending = await GeoJsonDataSource.load(data, {
        clampToGround: true,
        stroke: Color.fromCssColorString('#38bdff'),
        strokeWidth: 3,
      })
      if (!current()) return
      for (const entity of pending.entities.values) {
        if (entity.polyline)
          entity.polyline.classificationType = new ConstantProperty(
            ClassificationType.TERRAIN,
          )
      }
      await viewer.dataSources.add(pending)
      if (!current()) {
        if (alive) viewer.dataSources.remove(pending, true)
        return
      }
      boundary = pending
      onBoundaryState({ status: 'ready' })
      viewer.scene.requestRender()
      if (frame)
        void viewer
          .flyTo(pending, {
            duration: 1.1,
            offset: new HeadingPitchRange(0, CesiumMath.toRadians(-90), 0),
          })
          .catch(() => {
            if (current()) onNotice('边界已显示，可使用缩放控件调整视野。')
          })
    } catch (error) {
      if (!current()) return
      if (pending) viewer.dataSources.remove(pending, true)
      onBoundaryState({
        status: 'error',
        error: error instanceof Error ? error.message : '未知错误',
      })
    }
  }
  let renderNoticeShown = false
  viewer.scene.renderError.addEventListener((_scene, error) => {
    if (!renderNoticeShown) {
      renderNoticeShown = true
      onNotice(`地图渲染异常：${error.message}`)
    }
  })

  function goToRegion(region: RegionTarget) {
    if (!alive) return
    cancelAreaSelection()
    stopAutoFrame()
    homeRegion = region
    homeResource = undefined
    cancelPointPicking()
    if (viewer.scene.mode !== SceneMode.SCENE3D) viewer.scene.morphTo3D(0)
    viewer.camera.flyToBoundingSphere(
      new BoundingSphere(
        Cartesian3.fromDegrees(region.longitude, region.latitude, 0),
        1,
      ),
      {
        offset: new HeadingPitchRange(
          0,
          CesiumMath.toRadians(region.pitch),
          region.range,
        ),
        duration: 1.2,
        complete: () => navigation(true),
      },
    )
  }

  function syncTerrainDepth() {
    // An ellipsoid at zero height can cut through correctly placed photogrammetry.
    const flat3D = viewer.scene.mode === SceneMode.SCENE3D && viewer.terrainProvider === flatTerrain
    const visibleTiles = flat3D && [...entries].some(([layer, { resource }]) =>
      resource instanceof Cesium3DTileset && !resource.isDestroyed() && resource.show && layer.opacity > 0)
    viewer.scene.globe.depthTestAgainstTerrain = !visibleTiles
  }

  function applyTerrain() {
    const target = terrainEnabled && worldTerrain ? worldTerrain : flatTerrain
    if (!alive || viewer.terrainProvider === target) return false
    viewer.terrainProvider = target
    syncTerrainDepth()
    markerOcclusion.invalidate()
    viewer.scene.requestRender()
    return true
  }
  const basemapEnv = {
    projectImageryUrl: options.projectImageryUrl,
    VITE_BASEMAP_PROVIDER: import.meta.env?.VITE_BASEMAP_PROVIDER,
    VITE_TIANDITU_KEY: import.meta.env?.VITE_TIANDITU_KEY,
    VITE_TIANDITU_MAX_LEVEL: import.meta.env?.VITE_TIANDITU_MAX_LEVEL,
    VITE_CESIUM_ION_TOKEN: import.meta.env?.VITE_CESIUM_ION_TOKEN,
  }
  const basemapSwitcher = createBasemapSwitcher(viewer, basemapEnv, () => alive, onNotice)
  const basemapReady = initializeBasemap(viewer, basemapEnv, () => alive, onNotice, basemapSwitcher).then((terrain) => {
    worldTerrain = terrain
    applyTerrain()
  })

  function entryCurrent(layer: MapLayer, entry: Entry) {
    return alive && entries.get(layer) === entry && entry.version === 0
  }
  // Keep terrain samples for when terrain is displayed again.
  const tileTerrainHeights = new Map<string, Promise<number>>()
  function sampleTileTerrain(longitude: number, latitude: number) {
    if (!worldTerrain) throw new Error('地形服务不可用')
    const key = `${longitude},${latitude}`
    let sample = tileTerrainHeights.get(key)
    if (!sample) {
      sample = sampleTerrainMostDetailed(worldTerrain, [Cartographic.fromDegrees(longitude, latitude)], true)
        .then(([result]) => {
          if (!result || !Number.isFinite(result.height)) throw new Error('地形高程缺失')
          return result.height
        })
      tileTerrainHeights.set(key, sample)
      sample.catch(() => tileTerrainHeights.delete(key))
    }
    return sample
  }

  async function refreshTilesPlacement(layer: MapLayer, entry: Entry) {
    const tileset = entry.resource
    if (!(tileset instanceof Cesium3DTileset) || !entryCurrent(layer, entry)) return
    if (tilesCalibration?.layer === layer) return
    const baked = layer.tiles_calibrated ? layer.tiles_terrain_anchor : null
    if (layer.tiles_calibrated && !baked) return
    const { tiles_height_offset_m: offset, tiles_ground_anchor: manual, tiles_align_to_terrain: align } = tilesPlacement(layer, true)
    const anchor = baked ?? (align ? manual ?? layer.tilesModelOrigin : null)
    layer.tilesTerrainNotice = align && !anchor ? '无法识别模型原点，按源模型高程显示。' : ''
    if (!offset && !anchor && !entry.tilesPlacement) return
    const placement = entry.tilesPlacement ??= {
      original: Matrix4.clone(tileset.modelMatrix),
      center: Cartographic.fromCartesian(tileset.boundingSphere.center),
      revision: 0,
      aligned: false,
      sampling: false,
    }
    const revision = ++placement.revision
    placement.sampling = false
    const current = () => terrainEnabled && entryCurrent(layer, entry) && placement.revision === revision
    const point = anchor ? Cartographic.fromDegrees(anchor.longitude, anchor.latitude) : placement.center
    const apply = (delta: number) => {
      let matrix = placement.original
      if (point && delta) {
        const up = Ellipsoid.WGS84.geodeticSurfaceNormalCartographic(point)
        const translation = Matrix4.fromTranslation(Cartesian3.multiplyByScalar(up, delta, up))
        matrix = Matrix4.multiply(translation, placement.original, translation)
      }
      if (modelPick?.layer === layer && modelPick.marker && !Matrix4.equals(tileset.modelMatrix, matrix)) {
        viewer.entities.remove(modelPick.marker)
        modelPick.marker = undefined
      }
      tileset.modelMatrix = matrix
      markerOcclusion.invalidate()
      viewer.scene.requestRender()
    }
    if (baked) {
      if (terrainEnabled) {
        placement.sampling = true
        await basemapReady
        if (!current()) return
        placement.sampling = false
      }
      placement.terrainHeight = terrainEnabled && worldTerrain ? baked.height : 0
      apply(placement.terrainHeight - baked.height)
      return
    }
    if (!anchor) {
      placement.aligned = false
      placement.terrainHeight = undefined
      apply(offset)
      return
    }
    if (!terrainEnabled) {
      apply(offset - anchor.height)
      placement.aligned = true
      placement.terrainHeight = 0
      return
    }
    if (!placement.aligned) apply(offset)
    placement.sampling = true
    layer.tilesTerrainNotice = '正在采样地形…'
    const report = (reason: string) => {
      layer.tilesTerrainNotice = `${reason}，${placement.aligned ? '已保留上次校正高度' : '当前使用原始高度加手动偏移'}。`
      if (manual) onNotice(`${layer.name ?? '3D Tiles'}：${layer.tilesTerrainNotice}`)
    }
    try {
      await basemapReady
      if (!current()) return
      if (!worldTerrain) { report('地形服务不可用'); return }
      const height = await sampleTileTerrain(anchor.longitude, anchor.latitude)
      if (!current()) return
      apply(height - anchor.height + offset)
      placement.aligned = true
      placement.terrainHeight = height
      layer.tilesTerrainNotice = ''
    } catch {
      if (current()) report('地形采样失败')
    } finally {
      if (placement.revision === revision) placement.sampling = false
    }
  }

  function beginTilesCalibration(layer: MapLayer, callbacks: CalibrationCallbacks) {
    const entry = entries.get(layer)
    const tileset = entry?.resource
    if (!alive || !(tileset instanceof Cesium3DTileset) || !layer.attached || !layer.visible) {
      callbacks.notice('请先加载并显示模型。')
      return false
    }
    if (viewer.scene.mode !== SceneMode.SCENE3D) {
      callbacks.notice('请切换到三维地图后校准。')
      return false
    }
    if (entry?.tilesPlacement?.sampling) {
      callbacks.notice('请等待地形采样完成后再校准。')
      return false
    }
    endTilesCalibration()
    const baseline = Matrix4.clone(tileset.modelMatrix)
    const baked = layer.tiles_calibrated ? layer.tiles_terrain_anchor : null
    const sourceAnchor = baked ?? layer.tiles_ground_anchor ?? layer.tilesModelOrigin
    const groundHeight = entry?.tilesPlacement?.terrainHeight ?? sourceAnchor?.height
    const root = tileset.root?.transform
    const pivot = layer.tilesModelOrigin && root
      ? Matrix4.multiplyByPoint(baseline, Matrix4.getTranslation(root, new Cartesian3()), new Cartesian3())
      : tileset.boundingSphere.center
    if (!Number.isFinite(Cartesian3.magnitude(pivot)) || Cartesian3.magnitude(pivot) < 1) {
      callbacks.notice('无法确定模型的旋转中心。')
      return false
    }
    const ground = sourceAnchor ? Matrix4.multiplyByPoint(baseline,
      Cartesian3.fromDegrees(sourceAnchor.longitude, sourceAnchor.latitude, sourceAnchor.height), new Cartesian3()) : Cartesian3.clone(pivot)
    viewer.camera.cancelFlight()
    cancelAreaSelection()
    cancelPointPicking()
    highlightObjects(null, [])
    onPick(null)
    const position = new ConstantPositionProperty(pivot)
    const marker = addEntity({
      position,
      point: { pixelSize: 15, color: Color.fromCssColorString('#1676e8'), outlineColor: Color.WHITE,
        outlineWidth: 3 },
    })
    tilesCalibration = { layer, tileset, baseline, position, marker, callbacks, coordinates: calibrationFrame(pivot),
      brightness: savedBrightness(tileset),
      offsets: { east: 0, north: 0, up: 0, yaw: 0, pitch: 0, roll: 0 }, terrain: terrainEnabled,
      initialGround: ground, initialGroundHeight: groundHeight, ground, groundHeight }
    viewer.scene.requestRender()
    return true
  }

  function updateTilesCalibration(offsets: TilesCalibrationOffsets): number[] | null {
    const editing = tilesCalibration
    if (!editing || editing.picking) return null
    const matrix = calibrationMatrix(editing.coordinates, editing.baseline, offsets)
    if (!matrix) return null
    editing.offsets = { ...offsets }
    editing.tileset.modelMatrix = matrix
    markerOcclusion.invalidate()
    editing.position.setValue(Matrix4.multiplyByPoint(editing.coordinates.frame,
      new Cartesian3(offsets.east, offsets.north, offsets.up), new Cartesian3()))
    viewer.scene.requestRender()
    return Matrix4.pack(matrix, [])
  }

  function updateTilesCalibrationBrightness(percent: number) {
    const editing = tilesCalibration
    if (!editing || editing.picking || !Number.isInteger(percent) || percent < 50 || percent > 200) return
    editing.brightness = percent
    applyTilesAppearance(editing.tileset, editing.layer.opacity, percent)
    viewer.scene.requestRender()
  }

  function pickTilesCalibrationPivot(kind: 'pivot' | 'ground' = 'pivot') {
    const editing = tilesCalibration
    if (!editing || (kind === 'pivot' && calibrationTransformChanged(editing))) return
    editing.picking = kind
    editing.marker.show = false
    editing.callbacks.notice(kind === 'pivot' ? '请点击当前模型表面选择旋转中心。' : '请点击当前模型应贴合地面的点。')
    viewer.scene.requestRender()
  }

  function calibrationTransformChanged(editing: TilesCalibration) {
    return Matrix4.pack(editing.tileset.modelMatrix, []).some((value, index) =>
      Math.abs(value - editing.baseline[index]!) > (index >= 12 && index < 15 ? 1e-5 : 1e-12))
  }

  function calibrationGroundChanged(editing: TilesCalibration) {
    return Cartesian3.distance(editing.ground, editing.initialGround) > 1e-5
  }

  function hasTilesCalibrationChanges() {
    const editing = tilesCalibration
    return !!editing && !editing.picking && (editing.brightness !== savedBrightness(editing.tileset)
      || calibrationTransformChanged(editing) || calibrationGroundChanged(editing))
  }

  function pickCalibrationPoint(editing: TilesCalibration, screen: Cartesian2) {
    const scene = viewer.scene
    const picked = scene.pick(screen, 1, 1)
    const belongs = picked?.primitive === editing.tileset || picked?.tileset === editing.tileset
      || picked?.content?.tileset === editing.tileset
    let point: Cartesian3 | undefined
    if (belongs && scene.pickPositionSupported) {
      const previous = scene.pickTranslucentDepth
      try {
        scene.pickTranslucentDepth = true
        point = scene.pickPosition(screen)
      } finally { scene.pickTranslucentDepth = previous }
    }
    if (!point || !Number.isFinite(Cartesian3.magnitude(point)) || Cartesian3.magnitude(point) < 1) {
      editing.callbacks.notice('未拾取到当前模型表面，请换一个位置重试。')
      return
    }
    if (editing.picking === 'ground') {
      const inverse = Matrix4.inverseTransformation(editing.tileset.modelMatrix, new Matrix4())
      const toBaseline = Matrix4.multiply(editing.baseline, inverse, new Matrix4())
      editing.ground = Matrix4.multiplyByPoint(toBaseline, point, new Cartesian3())
      editing.groundHeight = calibrationGroundChanged(editing)
        ? Cartographic.fromCartesian(editing.ground).height - (editing.layer.tiles_height_offset_m ?? 0)
        : editing.initialGroundHeight
    } else {
      editing.coordinates = calibrationFrame(point)
      editing.position.setValue(point)
    }
    editing.marker.show = true
    editing.picking = undefined
    editing.callbacks.notice('')
    viewer.scene.requestRender()
  }

  async function prepareTilesCalibration(): Promise<TilesCalibrationChanges | null> {
    const editing = tilesCalibration
    if (!editing || editing.picking) return null
    const brightnessChanged = editing.brightness !== savedBrightness(editing.tileset)
    if (brightnessChanged && !calibrationTransformChanged(editing) && !calibrationGroundChanged(editing)) {
      return { brightness_percent: editing.brightness }
    }
    const preview = Matrix4.clone(editing.tileset.modelMatrix)
    const ground = editing.ground
    const inverse = Matrix4.inverseTransformation(editing.baseline, new Matrix4())
    const adjustment = Matrix4.multiply(preview, inverse, new Matrix4())
    const point = Cartographic.fromCartesian(Matrix4.multiplyByPoint(adjustment, ground, new Cartesian3()))
    const longitude = CesiumMath.toDegrees(point.longitude)
    const latitude = CesiumMath.toDegrees(point.latitude)
    let height: number
    let sourceHeight: number
    try {
      await basemapReady
      if (worldTerrain || ionTerrainConfigured(basemapEnv)) {
        const origin = Cartographic.fromCartesian(ground)
        const destination = sampleTileTerrain(longitude, latitude)
        const sameLocation = Math.abs(origin.longitude - point.longitude) < 1e-12
          && Math.abs(origin.latitude - point.latitude) < 1e-12
        const source = editing.groundHeight ?? (!editing.terrain ? 0 : sameLocation ? destination
          : sampleTileTerrain(CesiumMath.toDegrees(origin.longitude), CesiumMath.toDegrees(origin.latitude)))
        const samples = await Promise.all([destination, source])
        height = samples[0]!
        sourceHeight = samples[1]!
      } else {
        height = 0
        sourceHeight = calibrationGroundChanged(editing) ? editing.groundHeight ?? 0 : 0
      }
    } catch {
      throw new Error('地形采样失败，请重试。')
    }
    if (tilesCalibration !== editing || editing.picking || editing.ground !== ground || !Matrix4.equals(editing.tileset.modelMatrix, preview)) return null
    const delta = height - sourceHeight
    if (delta) {
      const up = Ellipsoid.WGS84.geodeticSurfaceNormalCartographic(point)
      const translation = Matrix4.fromTranslation(Cartesian3.multiplyByScalar(up, delta, up))
      Matrix4.multiply(translation, preview, preview)
    }
    return { matrix: Matrix4.pack(preview, []), terrain_anchor: { longitude, latitude, height },
      ...(brightnessChanged ? { brightness_percent: editing.brightness } : {}) }
  }

  function beginCalibrationDrag(screen: Cartesian2) {
    const editing = tilesCalibration
    if (!editing || editing.picking || viewer.scene.pick(screen)?.id !== editing.marker) return
    const position = editing.position.getValue(viewer.clock.currentTime)
    const ray = viewer.camera.getPickRay(screen)
    if (!position || !ray) return
    const normal = Matrix4.multiplyByPointAsVector(editing.coordinates.frame, Cartesian3.UNIT_Z, new Cartesian3())
    const plane = Plane.fromPointNormal(position, normal)
    const point = IntersectionTests.rayPlane(ray, plane)
    if (!point) return
    const camera = viewer.scene.screenSpaceCameraController
    editing.drag = { plane, start: Matrix4.multiplyByPoint(editing.coordinates.inverse, point, new Cartesian3()),
      east: editing.offsets.east, north: editing.offsets.north, previousInputs: camera.enableInputs }
    camera.enableInputs = false
  }

  function moveCalibrationDrag(screen: Cartesian2) {
    const editing = tilesCalibration
    const drag = editing?.drag
    if (!editing || !drag) return
    const ray = viewer.camera.getPickRay(screen)
    const point = ray && IntersectionTests.rayPlane(ray, drag.plane)
    if (!point) return
    const local = Matrix4.multiplyByPoint(editing.coordinates.inverse, point, new Cartesian3())
    editing.callbacks.moved(drag.east + local.x - drag.start.x, drag.north + local.y - drag.start.y)
  }

  function stopCalibrationDrag() {
    const editing = tilesCalibration
    if (!editing?.drag) return
    viewer.scene.screenSpaceCameraController.enableInputs = editing.drag.previousInputs
    editing.drag = undefined
  }

  function endTilesCalibration(invalidated = false) {
    const editing = tilesCalibration
    if (!editing) return
    stopCalibrationDrag()
    tilesCalibration = undefined
    editing.tileset.modelMatrix = editing.baseline
    const original = savedBrightness(editing.tileset)
    if (editing.brightness !== original) applyTilesAppearance(editing.tileset, editing.layer.opacity, original)
    markerOcclusion.invalidate()
    viewer.entities.remove(editing.marker)
    if (alive) viewer.scene.requestRender()
    const entry = entries.get(editing.layer)
    if (entry && editing.terrain !== terrainEnabled) void refreshTilesPlacement(editing.layer, entry)
    if (invalidated) editing.callbacks.invalidated()
  }
  /** Places white models on the active terrain, sampling again if terrain changes meanwhile. */
  async function placeBuildings(buildings: BuildingPlacement, current: () => boolean) {
    while (current()) {
      const terrain = viewer.terrainProvider
      if (buildings.placed === terrain) return false
      const missing = buildings.items.filter(item => !item.bounds?.has(terrain))
      if (missing.length) {
        const sampling = sampleBuildingTerrain(missing.map(item => item.polygon), terrain, viewer.clock.currentTime)
        missing.forEach((building, index) => {
          const result = sampling.then(bounds => bounds[index]!)
          building.bounds ??= new Map()
          building.bounds.set(terrain, result)
          result.catch(() => { if (building.bounds?.get(terrain) === result) building.bounds.delete(terrain) })
        })
      }
      const bounds = await Promise.all(buildings.items.map(item => item.bounds!.get(terrain)!))
      if (!current()) return false
      if (viewer.terrainProvider !== terrain) continue
      for (const [index, { polygon, height }] of buildings.items.entries()) {
        // Explicit ellipsoid elevations avoid live single-point ground offsets.
        polygon.height = new ConstantProperty(bounds[index]!.maximum + height)
        polygon.extrudedHeight = new ConstantProperty(bounds[index]!.minimum - 0.1)
        polygon.heightReference = new ConstantProperty(HeightReference.NONE)
        polygon.extrudedHeightReference = new ConstantProperty(HeightReference.NONE)
        polygon.perPositionHeight = new ConstantProperty(false)
        polygon.closeTop = new ConstantProperty(true)
        polygon.closeBottom = new ConstantProperty(true)
      }
      buildings.placed = terrain
      markerOcclusion.invalidate()
      return true
    }
    return false
  }
  /** Re-places an attached white model layer after a terrain switch; keeps the model on failure. */
  async function refreshEntryBuildings(layer: MapLayer, entry: Entry) {
    const buildings = entry.buildings
    if (!entry.resource || !buildings) return
    const current = () => entryCurrent(layer, entry)
    try {
      if (await placeBuildings(buildings, current)) viewer.scene.requestRender()
    } catch (error) {
      if (!current()) return
      const cause = mapLoadError(error)
      layer.status = 'error'
      layer.error = `地形切换后白模高度更新失败：${cause.message}`
      layer.traceId = cause.traceId
      layer.errorCode = cause.code
    }
  }
  async function refreshBuildingHeights() {
    await Promise.all([...entries].map(([layer, entry]) => refreshEntryBuildings(layer, entry)))
  }
  async function setTerrain(enabled: boolean) {
    markerOcclusion.invalidate()
    const changed = terrainEnabled !== enabled
    terrainEnabled = enabled
    if (enabled) await basemapReady
    if (!alive || terrainEnabled !== enabled) return
    const surfaceChanged = applyTerrain()
    await Promise.all([
      surfaceChanged && refreshBuildingHeights(),
      changed && Promise.all([...entries].map(([layer, entry]) => refreshTilesPlacement(layer, entry))),
    ])
  }

  function disposeResource(resource: Resource) {
    if (resource instanceof GeoJsonDataSource)
      viewer.dataSources.remove(resource, true)
    else if (
      !resource.isDestroyed() &&
      !viewer.scene.primitives.remove(resource)
    )
      resource.destroy()
  }

  function appearance(layer: MapLayer) {
    markerOcclusion.invalidate()
    const viewportEntry = entries.get(layer)
    if (!layer.visible && tilesCalibration?.layer === layer) endTilesCalibration(true)
    if (!layer.visible && modelPick?.layer === layer) { highlightObjects(null, []); onPick(null) }
    if (viewportEntry?.viewport && viewportEntry.viewportVisible !== layer.visible) {
      const wasVisible = viewportEntry.viewportVisible
      viewportEntry.viewportVisible = layer.visible
      if (wasVisible === false && layer.visible) void refreshViewport(layer, viewportEntry)
      if (!layer.visible) { viewportEntry.viewAbort?.abort(); void refreshViewport(layer, viewportEntry); if (selectedOverlayLayer === layer.id) clearSelectedOverlay() }
    }
    restoreHighlights()
    if (layer.id === 'basemap') {
      paintHighlights()
      return
    }
    const resource = entries.get(layer)?.resource
    if (!resource || !alive) { paintHighlights(); return }
    resource.show = layer.visible
    if (resource instanceof Cesium3DTileset) {
      syncTerrainDepth()
      const percent = tilesCalibration?.tileset === resource ? tilesCalibration.brightness : savedBrightness(resource)
      applyTilesAppearance(resource, layer.opacity, percent)
    } else {
      const color = Color.fromCssColorString(layer.color)
      for (const entity of resource.entities.values) {
        if (entity.rectangle?.material instanceof ImageMaterialProperty && layer.building_display === 'heatmap')
          entity.rectangle.material.color = new ConstantProperty(Color.WHITE.withAlpha(layer.opacity))
        if (entity.label) {
          entity.label.fillColor = new ConstantProperty(Color.fromCssColorString('#304459').withAlpha(layer.opacity))
          entity.label.outlineColor = new ConstantProperty(Color.WHITE.withAlpha(layer.opacity))
        }
        if (entity.point) {
          entity.point.color = new ConstantProperty(
            color.withAlpha(layer.opacity),
          )
          entity.point.outlineColor = new ConstantProperty(
            Color.WHITE.withAlpha(layer.opacity),
          )
        }
        if (entity.billboard)
          entity.billboard.color = new ConstantProperty(
            Color.WHITE.withAlpha(layer.opacity),
          )
        if (entity.polyline) {
          const properties = entity.properties?.getValue?.(viewer.clock.currentTime) ?? {}
          if ((entries.get(layer)?.styles?.get(entity.id?.split('_')[0] ?? '')?.kind ?? displayKind({ type: 'LineString' }, properties)) === 'road')
            styleRoad(entity, layer, entries.get(layer)?.styles?.get(entity.id?.split('_')[0] ?? '')?.road_rank)
          else entity.polyline.material = new ColorMaterialProperty(color.withAlpha(layer.opacity))
        }
        if (entity.polygon && !layer.id?.startsWith('urban-grid-')) {
          const surfaceColor = entity.polygon.extrudedHeight && isEstimatedBuildingLayer(layer)
            ? Color.fromCssColorString('#dce6f3') : color
          entity.polygon.material = new ColorMaterialProperty(
            surfaceColor.withAlpha(
              layer.opacity * (entity.polygon.extrudedHeight ? 1 : 0.36),
            ),
          )
        }
      }
    }
    const entry = entries.get(layer)
    if (entry) applyTemporal(layer, entry)
    viewer.scene.requestRender()
    paintHighlights()
    if (selectedOverlayLayer === layer.id && selectedOverlay && !layer.visible) clearSelectedOverlay()
    declutterPois()
  }

  function styleRoad(entity: Entity, layer: MapLayer, rank?: number) {
    if (!entity.polyline) return
    const level = roadLevel(entity.properties?.getValue?.(viewer.clock.currentTime) ?? {})
    const resolved = rank ?? (/^(motorway|trunk|primary)/.test(level) ? 0 : /^(secondary|tertiary)/.test(level) ? 1 : /^(residential|unclassified|living_street)$/.test(level) ? 2 : 3)
    entity.polyline.width = new ConstantProperty([6, 4, 2.5, 1.5][resolved] ?? 2.5)
    entity.polyline.material = new PolylineOutlineMaterialProperty({
      color: Color.fromCssColorString(resolved === 0 ? '#efce80' : resolved === 1 ? '#fff5d7' : '#f7fafc').withAlpha(layer.opacity),
      outlineColor: Color.fromCssColorString('#718096').withAlpha(layer.opacity * 0.75), outlineWidth: 1,
    })
  }
  function syncOrder(layers: MapLayer[]) {
    if (!alive) return
    for (const layer of [...layers].sort((left, right) => (right.order ?? 0) - (left.order ?? 0))) {
      const resource = entries.get(layer)?.resource
      if (!layer.orderable || !(resource instanceof GeoJsonDataSource)) continue
      for (const entity of resource.entities.values) {
        if (entity.rectangle && layer.building_display === 'heatmap') entity.rectangle.zIndex = new ConstantProperty(-(layer.order ?? 0))
        if (entity.polyline) entity.polyline.zIndex = new ConstantProperty(-(layer.order ?? 0))
        if (entity.polygon && !entity.polygon.height && !entity.polygon.extrudedHeight
          && !entity.polygon.perPositionHeight?.getValue(viewer.clock.currentTime))
          entity.polygon.zIndex = new ConstantProperty(-(layer.order ?? 0))
      }
      viewer.dataSources.raiseToTop(resource)
    }
    viewer.scene.requestRender()
  }

  function remove(layer: MapLayer, reason = 'remove') {
    markerOcclusion.invalidate()
    if (tilesCalibration?.layer === layer) endTilesCalibration(true)
    if (selectedOverlayLayer === layer.id) clearSelectedOverlay()
    if (highlightLayerId === layer.id) { highlightObjects(null, []); onPick(null) }
    const entry = entries.get(layer)
    if (entry) {
      diagnoseTiles(layer, entry, `destroy:${reason}`, true)
      entry.version++
      entry.abort.abort()
      entry.viewAbort?.abort()
      for (const cleanup of entry.cleanup) cleanup()
      if (entry.resource) disposeResource(entry.resource)
      entries.delete(layer)
      if (alive && entry.resource instanceof Cesium3DTileset) syncTerrainDepth()
      for (const id of poiHistory.keys()) if (id.startsWith(`${layer.id}:`)) poiHistory.delete(id)
      rebalanceTiles()
    }
    layer.attached = false
    layer.status = 'idle'
    layer.error = ''
    layer.progress = null
    layer.loadPhase = ''
    layer.traceId = ''
    layer.errorCode = ''
    layer.tilesModelOrigin = undefined
    layer.tilesTerrainNotice = ''
    if (layer.id === 'basemap') appearance(layer)
    if (alive) viewer.scene.requestRender()
  }

  async function createGeoResource(layer: MapLayer, entry: Entry, data: unknown, current: () => boolean, attach = true) {
    const styles = new Map((data as { features?: MapViewportFeature[] })?.features?.map(feature => [feature.id, feature.__display]) ?? [])
    const urbanGrid = layer.id?.startsWith('urban-grid-')
    const rawUrbanFeatures = (data as { features?: Array<{ properties?: Record<string, unknown> }> })?.features ?? []
    const urbanMode = urbanGrid ? String(rawUrbanFeatures.find(feature => feature.properties?.urban_display_layer)?.properties?.urban_display_layer ?? 'boundary') : 'boundary'
    const urbanValues = urbanGrid
      ? rawUrbanFeatures.map(feature => Number(feature.properties?.urban_value)).filter(Number.isFinite)
      : []
    const urbanMinimum = urbanValues.length ? Math.min(...urbanValues) : 0
    const urbanMaximum = urbanValues.length ? Math.max(...urbanValues) : 1
    const urbanStroke = Color.fromCssColorString('#6686a6').withAlpha(urbanMode === 'boundary' ? 0.72 : 0.58)
    const urbanBoundaryFill = Color.fromCssColorString('#9bb7d1').withAlpha(0.025)
    const urbanResultFill = Color.fromCssColorString('#eef2f6').withAlpha(0.78)
    const errorPalette = {
      negative: Color.fromCssColorString('#1f5fa8'),
      negativeMid: Color.fromCssColorString('#7db7dc'),
      neutral: Color.fromCssColorString('#eef2f6'),
      positiveMid: Color.fromCssColorString('#f1a36b'),
      positive: Color.fromCssColorString('#b8321e'),
    }
    const urbanResultColor = (value: number) => {
      const range = Math.max(urbanMaximum - urbanMinimum, 1e-9)
      let color: Color
      if (urbanMode === 'error') {
        const score = Math.max(-1, Math.min(1, value))
        if (score <= -0.5) color = Color.lerp(errorPalette.negative, errorPalette.negativeMid, (score + 1) / 0.5, new Color())
        else if (score <= 0) color = Color.lerp(errorPalette.negativeMid, errorPalette.neutral, (score + 0.5) / 0.5, new Color())
        else if (score <= 0.5) color = Color.lerp(errorPalette.neutral, errorPalette.positiveMid, score / 0.5, new Color())
        else color = Color.lerp(errorPalette.positiveMid, errorPalette.positive, (score - 0.5) / 0.5, new Color())
      } else {
        color = Color.lerp(Color.fromCssColorString('#d9edf4'), Color.fromCssColorString('#2474bd'), Math.max(0, Math.min(1, (value - urbanMinimum) / range)), new Color())
      }
      return color.withAlpha(urbanMode === 'error' ? 0.78 : 0.38)
    }
    if (!entry.viewport && data && typeof data === 'object' && 'features' in data) {
      const summary = { poi: 0, road: 0, point: 0, geometry: 0, empty: 0, normalized: 0 }
      for (const feature of (data as { features: { geometry?: GeometryDocument | null; properties?: Record<string, unknown> }[] }).features) {
        const normalized = normalizeGeometry(feature.geometry)
        feature.geometry = normalized.geometry
        summary.normalized += normalized.normalized
        summary[displayKind(feature.geometry, feature.properties)]++
      }
      if (summary.normalized) onNotice(`已处理 ${summary.normalized} 个空几何成员，属性仍可查询。`)
      layer.display_summary = summary
    }
    const pending = await GeoJsonDataSource.load(data, {
      clampToGround: true,
      stroke: urbanGrid ? urbanStroke : Color.fromCssColorString(layer.color),
      strokeWidth: urbanGrid ? 1.5 : 4,
      fill: urbanGrid ? (urbanMode === 'boundary' ? urbanBoundaryFill : urbanResultFill) : Color.fromCssColorString(layer.color).withAlpha(0.36),
      credit: /OSM|OpenStreetMap/.test(layer.source)
        ? new Credit(
            '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap contributors · ODbL</a>',
            true,
          )
        : undefined,
    })
    if (!current()) return
    const buildings: Building[] = []
    for (const entity of pending.entities.values) {
      const properties = entity.properties?.getValue?.(viewer.clock.currentTime) ?? {}
      if (entity.billboard) {
        const isPoi = (styles.get(entity.id?.split('_')[0] ?? '')?.kind ?? displayKind({ type: 'Point' }, properties)) === 'poi'
        const style = styles.get(entity.id?.split('_')[0] ?? '')
        entity.billboard.image = new ConstantProperty(
          isPoi ? poiIcon(style?.poi_category ?? poiCategory(properties)) : `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="8" fill="${layer.color}" stroke="white" stroke-width="3"/></svg>`)}`,
        )
        entity.billboard.width = new ConstantProperty(isPoi ? 16 : 20)
        entity.billboard.height = new ConstantProperty(isPoi ? 16 : 20)
        entity.billboard.verticalOrigin = new ConstantProperty(VerticalOrigin.CENTER)
        entity.billboard.heightReference = new ConstantProperty(HeightReference.CLAMP_TO_TERRAIN)
        entity.billboard.disableDepthTestDistance = new ConstantProperty(0)
        const name = isPoi && (style?.name ?? poiName(properties))
        if (name) entity.label = new LabelGraphics({
          text: name, font: '12px sans-serif', showBackground: false,
          fillColor: Color.fromCssColorString('#304459'), outlineColor: Color.WHITE, outlineWidth: 2, style: LabelStyle.FILL_AND_OUTLINE,
          heightReference: HeightReference.CLAMP_TO_TERRAIN,
          pixelOffset: new Cartesian2(12, 0), horizontalOrigin: HorizontalOrigin.LEFT, verticalOrigin: VerticalOrigin.CENTER,
        })
      }
      prepareMarker(entity)
      if (entity.polyline) {
        if ((styles.get(entity.id?.split('_')[0] ?? '')?.kind ?? displayKind({ type: 'LineString' }, properties)) === 'road')
          styleRoad(entity, layer, styles.get(entity.id?.split('_')[0] ?? '')?.road_rank)
        entity.polyline.clampToGround = new ConstantProperty(true)
        entity.polyline.classificationType = new ConstantProperty(
          ClassificationType.TERRAIN,
        )
      }
      if (entity.polygon) {
        if (urbanGrid) {
          entity.polygon.outline = new ConstantProperty(true)
          const isResult = urbanMode !== 'boundary'
          entity.polygon.outlineColor = new ConstantProperty(isResult ? Color.WHITE.withAlpha(0.85) : urbanStroke)
          entity.polygon.outlineWidth = new ConstantProperty(1)
          const colorValue = Number(properties.urban_color ?? properties.urban_value)
          if (!isResult) entity.polygon.material = new ColorMaterialProperty(urbanBoundaryFill)
          else if (Number.isFinite(colorValue)) entity.polygon.material = new ColorMaterialProperty(urbanResultColor(colorValue))
        } else entity.polygon.outline = new ConstantProperty(false)
        entity.polygon.classificationType = new ConstantProperty(
          ClassificationType.TERRAIN,
        )
        const estimatedLayer = isEstimatedBuildingLayer(layer)
        const height = estimatedLayer && layer.flatBuildingPreview ? undefined
          : entity.properties?.map_extrude_height_m?.getValue(viewer.clock.currentTime)
            ?? (estimatedLayer ? properties.model_height_estimate_m : undefined)
        if (
          typeof height === 'number' &&
          Number.isFinite(height) &&
          height > 0 &&
          height <= 1000
        ) {
          buildings.push({ polygon: entity.polygon, height })
        }
      }
    }
    let placement: BuildingPlacement | undefined
    if (buildings.length) {
      placement = { items: buildings }
      await basemapReady
      if (!current()) return
      await placeBuildings(placement, current)
      if (!current()) return
    }
    if (!attach) return { resource: pending, buildings: placement }
    entry.buildings = placement
    await viewer.dataSources.add(pending)
    if (!current()) {
      if (alive) viewer.dataSources.remove(pending, true)
      return
    }
    return { resource: pending, buildings: placement }
  }

  function viewportBounds(): [number, number, number, number] {
    const rectangle = viewer.camera.computeViewRectangle?.(viewer.scene.globe.ellipsoid)
    return rectangle ? [CesiumMath.toDegrees(rectangle.west), CesiumMath.toDegrees(rectangle.south),
      CesiumMath.toDegrees(rectangle.east), CesiumMath.toDegrees(rectangle.north)] : [-180, -90, 180, 90]
  }

  function metersPerPixel() {
    const canvas = viewer.scene.canvas
    const y = canvas.clientHeight * 0.6
    const first = groundAt(new Cartesian2(canvas.clientWidth / 2 - 50, y))
    const second = groundAt(new Cartesian2(canvas.clientWidth / 2 + 50, y))
    if (first && second) {
      const distance = new EllipsoidGeodesic(Cartographic.fromCartesian(first), Cartographic.fromCartesian(second), viewer.scene.globe.ellipsoid).surfaceDistance
      if (Number.isFinite(distance) && distance > 0) return distance / 100
    }
    const fovy = (viewer.camera.frustum as { fovy?: number } | undefined)?.fovy ?? Math.PI / 3
    return Math.max(0.01, 2 * viewer.camera.positionCartographic.height * Math.tan(fovy / 2) / Math.max(canvas.clientHeight, 1))
  }

  function stableMetersPerPixel() {
    const measured = metersPerPixel()
    if (displayMpp === undefined || measured < displayMpp * .8 || measured > displayMpp * 1.2) displayMpp = measured
    return displayMpp
  }

  function coverageKey(layer: MapLayer, entry: Entry, mpp: number) {
    return JSON.stringify([sourceKey(layer), entry.render?.key, entry.render?.status, entry.render?.url,
      layer.road_max_level ?? 2, entry.buildingsOnly ? null : mpp])
  }

  function trackOutside(entry: Entry, protection: Bounds) {
    const now = performance.now()
    for (const item of entry.featureCache?.values() ?? []) {
      if (intersectsBounds(item.bounds, protection)) item.outsideSince = undefined
      else item.outsideSince ??= now
    }
  }

  async function refreshViewport(layer: MapLayer, entry: Entry) {
    if (!entryCurrent(layer, entry) || (entry.sourceKey && entry.sourceKey !== sourceKey(layer))) return
    if (!active || !layer.visible) {
      if (!entry.resource && layer.status !== 'error') {
        layer.status = 'idle'
        layer.progress = null
        layer.loadPhase = active ? '显示图层后读取当前视野' : '返回地图后读取当前视野'
      }
      return
    }
    const visibleBounds = viewportBounds()
    const protection = expandBounds(visibleBounds)
    const mpp = layer.static === false ? metersPerPixel() : stableMetersPerPixel()
    trackOutside(entry, protection)
    const cachedKey = coverageKey(layer, entry, mpp)
    if (layer.static !== false && entry.coverage?.key === cachedKey && coversBounds(entry.coverage.bounds, visibleBounds)) {
      if (entry.viewPending) {
        entry.viewAbort?.abort()
        entry.viewVersion = (entry.viewVersion ?? 0) + 1
        entry.viewPending = false
        entry.viewportKey = undefined
        layer.loadPhase = entry.coverage.complete ? '当前视野已就绪' : '当前视野较密，请放大地图查看更多'
      }
      return
    }
    if (layer.static === false) entry.render = null
    const request = { layer_id: layer.id, asset_id: layer.asset_id!, version: layer.asset_version!,
      ...(layer.campus ? { campus: layer.campus } : {}), bbox: layer.static === false ? visibleBounds : protection, meters_per_pixel: mpp,
      width: Math.min(16384, Math.max(1, Math.round(viewer.scene.canvas.clientWidth * (layer.static === false ? 1 : 1.5)))),
      height: Math.min(16384, Math.max(1, Math.round(viewer.scene.canvas.clientHeight * (layer.static === false ? 1 : 1.5)))),
      road_max_level: layer.road_max_level ?? 2 }
    const key = JSON.stringify([request, entry.render?.key, entry.render?.status, entry.render?.url])
    if (entry.viewportKey === key && !entry.viewAbort?.signal.aborted) return
    entry.viewportKey = key
    entry.viewAbort?.abort()
    const abort = new AbortController()
    entry.viewAbort = abort
    const version = (entry.viewVersion ?? 0) + 1
    entry.viewVersion = version
    entry.viewPending = true
    const current = () => active && entryCurrent(layer, entry) && (!entry.sourceKey || entry.sourceKey === sourceKey(layer)) && entry.viewVersion === version && !abort.signal.aborted
    let pending: GeoJsonDataSource | undefined
    try {
      if (!entry.resource) layer.status = 'loading'
      layer.loadPhase = '正在读取当前视野'
      let data: import('../layers/types').MapViewportResult | undefined
      let usedTiles = false
      let tileFailure = ''
      if (!isEstimatedBuildingLayer(layer) && entry.render?.status === 'succeeded' && entry.render.recipe === 'geojson-v6' && entry.render.url && typeof Worker !== 'undefined') {
        try {
          if (!entry.tiles) {
            const { TileViewport: Client } = await import('./tileViewport.ts')
            if (!current()) return
            entry.tiles = new Client()
            entry.cleanup.push(() => entry.tiles?.destroy())
          }
          data = await entry.tiles.load(entry.render, { ...request, bbox: request.bbox as [number, number, number, number] }, abort.signal)
          usedTiles = true
        } catch (error) {
          if (!current()) return
          tileFailure = error instanceof Error ? error.message : '瓦片不可用'
        }
      }
      data ??= await getMapViewport(request, abort.signal)
      if (!current()) return
      if (layer.static !== false) {
        const reused = await reuseViewport(layer, entry, data, visibleBounds, protection, cachedKey, current)
        if (!reused || !current()) return
        data = reused
        pending = entry.resource as GeoJsonDataSource
        entry.buildingsOnly = data.buildings_only === true
        entry.coverage = { bounds: request.bbox, key: coverageKey(layer, entry, mpp), complete: !data.truncated }
      } else pending = (await createGeoResource(layer, entry, data, current))?.resource
      if (!current() || !pending) return
      restoreHighlights()
      const previous = entry.resource
      entry.resource = pending
      indexViewport(entry, data.features, usedTiles)
      if (previous && previous !== pending) disposeResource(previous)
      layer.status = 'ready'; layer.progress = 100; layer.error = ''
      layer.loadPhase = data.truncated ? '当前视野较密，请放大地图查看更多' : '当前视野已就绪'
      if (tileFailure) layer.loadPhase = `已使用视野数据 · ${tileFailure}`
      else if (entry.render && entry.render.status !== 'succeeded') layer.loadPhase += ` · ${entry.render.stage || '等待切片'}`
      syncOrder([...entries.keys()])
      appearance(layer)
      if (highlightLayerId === layer.id) void resolveRoadHighlights(layer, entry)
    } catch (error) {
      if (!current()) return
      entry.viewportKey = undefined
      const cause = mapLoadError(error)
      layer.status = entry.resource ? 'ready' : 'error'; layer.error = `视野数据加载失败：${cause.message}`
      layer.traceId = cause.traceId; layer.errorCode = cause.code
    } finally {
      if (entry.viewVersion === version) entry.viewPending = false
      if (pending && pending !== entry.resource) disposeResource(pending)
    }
  }

  async function reuseViewport(layer: MapLayer, entry: Entry, data: import('../layers/types').MapViewportResult,
    visible: Bounds, protection: Bounds, key: string, current: () => boolean) {
    const previous = entry.featureCache ?? new Map<string, CachedFeature>()
    const selected = new Map(previous)
    const used = (entry.featureUse ?? 0) + 1
    const incoming = data.features
    const ids = new Set(incoming.map(feature => feature.__object.object_id))
    if (entry.coverage && entry.coverage.key !== key)
      for (const [id, item] of selected) if (!ids.has(id) && intersectsBounds(item.bounds, protection)) selected.delete(id)
    for (const feature of incoming) {
      const id = feature.__object.object_id
      const measure = featureMeasure(feature)
      const old = previous.get(id)
      selected.set(id, old?.signature === measure.signature ? { ...old, ...measure, feature, used }
        : { ...measure, feature, used, entities: [], buildings: [] })
    }
    let bytes = 0, vertices = 0
    for (const item of selected.values()) { bytes += item.bytes; vertices += item.vertices }
    const excess = () => selected.size > 2000 || bytes > 10 * 1024 ** 2 || vertices > 100_000
    const candidates = [...selected.entries()].filter(([, item]) => !intersectsBounds(item.bounds, protection)).sort((a, b) => a[1].used - b[1].used)
    candidates.push(...[...selected.entries()].filter(([, item]) => intersectsBounds(item.bounds, protection) && !intersectsBounds(item.bounds, visible)).sort((a, b) => a[1].used - b[1].used))
    candidates.push(...[...selected.entries()].filter(([id, item]) => intersectsBounds(item.bounds, visible)
      && (previous.get(id)?.signature !== item.signature || previous.get(id)?.bytes !== item.bytes)).reverse())
    for (const [id, item] of candidates) {
      if (!excess()) break
      selected.delete(id); bytes -= item.bytes; vertices -= item.vertices
      const old = previous.get(id)
      if (old && intersectsBounds(old.bounds, visible)) { selected.set(id, old); bytes += old.bytes; vertices += old.vertices }
    }
    const changed = [...selected].filter(([id, item]) => previous.get(id)?.signature !== item.signature)
    const features = changed.map(([, item]) => item.feature)
    const prepared = features.length || !entry.resource ? await createGeoResource(layer, entry, { ...data, features }, current, false) : undefined
    if (!current() || features.length && !prepared) return
    for (const [, item] of changed) {
      item.entities = prepared!.resource.entities.values.filter(entity => entity.id === item.feature.id || entity.id.startsWith(`${item.feature.id}_`))
      item.buildings = prepared!.buildings?.items.filter(building => item.entities.some(entity => entity.polygon === building.polygon)) ?? []
    }
    const old = entry.resource instanceof GeoJsonDataSource ? entry.resource : undefined
    const resource = old ?? prepared?.resource
    if (!resource) return
    restoreHighlights()
    const retained = new Set([...selected.values()].flatMap(item => item.entities))
    if (old) {
      old.entities.suspendEvents()
      try {
        for (const entity of [...old.entities.values]) if (!retained.has(entity)) old.entities.remove(entity)
        for (const entity of retained) if (!old.entities.contains(entity)) {
          prepared?.resource.entities.remove(entity)
          old.entities.add(entity)
        }
      } finally { old.entities.resumeEvents() }
    } else {
      await viewer.dataSources.add(resource)
      if (!current()) { if (alive) viewer.dataSources.remove(resource, true); return }
    }
    for (const [id, item] of selected) if (previous.get(id)?.signature === item.signature
      && JSON.stringify(previous.get(id)?.feature.properties) !== JSON.stringify(item.feature.properties)) {
      for (const entity of item.entities) {
        entity.properties = new PropertyBag(item.feature.properties)
        if (entity.billboard) {
          const style = pointStyle(item.feature.properties, item.feature.__display?.kind ?? displayKind(item.feature.geometry, item.feature.properties), displayMpp ?? metersPerPixel())
          if (style.name) {
            entity.billboard.image = new ConstantProperty(poiIcon(style.category))
            entity.label ??= new LabelGraphics({ font: '12px sans-serif', style: LabelStyle.FILL_AND_OUTLINE, outlineWidth: 2,
              heightReference: HeightReference.CLAMP_TO_TERRAIN, disableDepthTestDistance: 0 })
            entity.label.text = new ConstantProperty(style.name)
            entity.label.eyeOffset = entity.billboard.eyeOffset
          } else if (entity.label) entity.label.text = new ConstantProperty('')
        }
      }
    }
    const placed = (!entry.buildings || entry.buildings.placed === viewer.terrainProvider)
      && (!prepared?.buildings || prepared.buildings.placed === viewer.terrainProvider)
    entry.resource = resource
    entry.featureCache = selected
    if (selected.size) releaseTimer ??= setInterval(releaseOutside, 15_000)
    entry.featureUse = used
    trackOutside(entry, protection)
    entry.buildings = { items: [...selected.values()].flatMap(item => item.buildings), placed: placed ? viewer.terrainProvider : undefined }
    if (!placed) void refreshEntryBuildings(layer, entry)
    const complete = incoming.every(feature => selected.get(feature.__object.object_id)?.feature === feature)
    return { ...data, features: [...selected.values()].map(item => item.feature), truncated: data.truncated || !complete }
  }

  function indexViewport(entry: Entry, features: MapViewportFeature[], usedTiles: boolean) {
    entry.objectIds = features.map(feature => feature.__object.object_id)
    entry.weights = new Map(features.map(feature => [feature.__object.object_id, feature.__object.weight]))
    entry.styles = new Map(features.map(feature => [feature.id, feature.__display]))
    entry.sources = new Map(features.filter(feature => feature.__object.source_object_ids?.length)
      .map(feature => [feature.id, feature.__object.source_object_ids!]))
    entry.tileGroups = usedTiles ? new Map(features.filter(feature => typeof feature.properties.display_group_id === 'string')
      .map(feature => [feature.id, String(feature.properties.display_group_id)])) : undefined
  }

  function releaseOutside() {
    if (!alive || !active) return
    const protection = expandBounds(viewportBounds())
    let changed = false
    for (const [layer, entry] of entries) {
      if (!entry.featureCache || !(entry.resource instanceof GeoJsonDataSource)) continue
      trackOutside(entry, protection)
      const expired = [...entry.featureCache].filter(([, item]) => item.outsideSince !== undefined && performance.now() - item.outsideSince >= 120_000)
      if (!expired.length) continue
      if (entry.viewPending) {
        entry.viewAbort?.abort()
        entry.viewVersion = (entry.viewVersion ?? 0) + 1
        entry.viewPending = false
        entry.viewportKey = undefined
      }
      restoreHighlights()
      entry.resource.entities.suspendEvents()
      try {
        for (const [id, item] of expired) {
          entry.featureCache.delete(id)
          for (const entity of item.entities) {
            entry.resource.entities.remove(entity)
            poiHistory.delete(`${layer.id}:${entity.id}`)
          }
          if (entry.coverage && intersectsBounds(item.bounds, entry.coverage.bounds)) {
            entry.coverage = undefined
            entry.viewportKey = undefined
          }
        }
      } finally { entry.resource.entities.resumeEvents() }
      const retained = [...entry.featureCache.values()]
      if (entry.buildings) entry.buildings.items = retained.flatMap(item => item.buildings)
      indexViewport(entry, retained.map(item => item.feature), entry.tileGroups !== undefined)
      changed = true
    }
    if (changed) { markerOcclusion.invalidate(); paintHighlights(); declutterPois() }
  }

  function refreshViewports() {
    if (!active) return
    for (const [layer, entry] of entries) if (entry.viewport && layer.attached && layer.visible) void refreshViewport(layer, entry)
    declutterPois()
  }

  async function pollRender(layer: MapLayer, entry: Entry, force = false) {
    if (entry.buildingsOnly) return
    const activity = activityVersion
    if (entry.renderRequest) {
      if (!force) return
      await entry.renderRequest
    }
    if (!active || activity !== activityVersion || !entryCurrent(layer, entry) || !layer.visible) return
    const request = getRenderStatus(layer.asset_id!, layer.asset_version!, layer.category, entry.abort.signal).then(render => {
      if (!active || activity !== activityVersion || !entryCurrent(layer, entry)) return
      const changed = render?.key !== entry.render?.key || render?.status !== entry.render?.status || render?.url !== entry.render?.url
      entry.render = render; layer.render = render
      if (changed && layer.visible) void refreshViewport(layer, entry)
    }).catch(() => { /* Keep the current viewport available during a service outage. */ })
    entry.renderRequest = request
    try { await request } finally { if (entry.renderRequest === request) entry.renderRequest = undefined }
  }

  function setActive(value: boolean) {
    if (!alive || active === value) return
    active = value
    for (const overlay of drainageOverlays) overlay.setActive(value)
    viewer.useDefaultRenderLoop = active
    ++activityVersion
    if (active) releaseOutside()
    for (const [layer, entry] of entries) {
      if (!entry.viewport) continue
      if (!active) {
        entry.viewAbort?.abort()
        entry.viewportKey = undefined
      } else if (layer.attached && layer.visible) {
        if (layer.static !== false) void pollRender(layer, entry, true)
        void refreshViewport(layer, entry)
      }
    }
  }

  function load(layer: MapLayer, options: { force?: boolean } = {}): Promise<void> {
    const existing = entries.get(layer)
    if ((layer.type === '3dtiles' || layer.static !== false) && !options.force && existing?.sourceKey === sourceKey(layer)
      && (existing.loading || existing.resource instanceof GeoJsonDataSource || existing.resource instanceof Cesium3DTileset && !existing.resource.isDestroyed()))
      return existing.loading ?? (existing.viewport && layer.error ? refreshViewport(layer, existing) : Promise.resolve())
    const loading = loadResource(layer, options.force ? 'explicit-retry' : 'source-changed')
    const entry = entries.get(layer)
    if (entry && (layer.type === '3dtiles' || layer.static !== false)) {
      entry.loading = loading
      const settled = () => { if (entries.get(layer) === entry) entry.loading = undefined }
      void loading.then(settled, settled)
    }
    return loading
  }

  async function loadUrbanRepresentationGeoJson(layer: MapLayer, data: unknown, shouldLocate = false) {
    if (!alive) return
    remove(layer, 'urban-representation-refresh')
    layer.attached = true
    layer.visible = true
    layer.status = 'loading'
    layer.progress = null
    layer.loadPhase = '正在解析网格结果'
    const entry: Entry = { version: 0, abort: new AbortController(), cleanup: [], sourceKey: `urban-representation:${layer.id}` }
    entries.set(layer, entry)
    const current = () => alive && entryCurrent(layer, entry)
    try {
      const created = await createGeoResource(layer, entry, data, current)
      if (!current() || !created?.resource) return
      entry.resource = created.resource
      entry.buildings = created.buildings
      layer.status = 'ready'
      layer.progress = 100
      layer.loadPhase = '网格结果已加载'
      appearance(layer)
      syncOrder([layer])
      if (shouldLocate) void locate(layer)
    } catch (error) {
      if (!current()) return
      layer.status = 'error'
      layer.error = error instanceof Error ? error.message : '网格结果加载失败'
      layer.loadPhase = '加载失败'
    }
  }

  async function loadResource(layer: MapLayer, reason: string) {
    remove(layer, reason)
    layer.attached = true
    layer.status = 'loading'
    layer.visible = true
    layer.progress = null
    layer.loadPhase = '正在解析资产版本'
    const entry: Entry = { version: 0, abort: new AbortController(), cleanup: [], temporal: layer.static === false ? null : undefined }
    if (layer.type === '3dtiles' || layer.static !== false) entry.sourceKey = sourceKey(layer)
    entries.set(layer, entry)
    const current = () => entryCurrent(layer, entry) && (!entry.sourceKey || entry.sourceKey === sourceKey(layer))
    let pending: Resource | undefined
    try {
      if (layer.id === 'basemap') {
        await basemapReady
        if (current()) { layer.status = 'ready'; layer.progress = 100; layer.loadPhase = '底图已就绪'; appearance(layer) }
        return
      }
      let url = layer.url
      if (layer.building_display === 'heatmap') {
        layer.loadPhase = '正在计算高度热图'
        const grid = layer.heightHeatmap ?? await request<HeightHeatmap>('/api/map/building-height-heatmap', {
          method: 'POST', signal: entry.abort.signal, headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ layer_id: layer.id, asset_id: layer.asset_id, version: layer.asset_version }),
        })
        if (!current()) return
        if (!grid.building_count || !grid.bounds) throw new Error('没有有效估高，无法显示高度热图')
        const surface = new GeoJsonDataSource(layer.name)
        surface.entities.add({ rectangle: {
          coordinates: Rectangle.fromDegrees(...grid.bounds),
          material: new ImageMaterialProperty({ image: heatmapCanvas(grid), transparent: true, color: Color.WHITE.withAlpha(layer.opacity) }),
          classificationType: ClassificationType.TERRAIN,
        } })
        pending = surface
        await viewer.dataSources.add(surface)
        if (!current()) { disposeResource(surface); return }
        entry.resource = surface
        const [west, south, east, north] = grid.bounds
        entry.bounds = { west, south, east, north }
        layer.status = 'ready'; layer.progress = 100; layer.loadPhase = '高度热图已加载'
        appearance(layer)
        syncOrder([...entries.keys()])
        return
      }
      if (layer.asset_id && layer.asset_version) {
        const version = await getAssetVersion(layer.asset_id, layer.asset_version, entry.abort.signal)
        if (!current()) return
        if (version.status !== 'ready' || !version.entry_url)
          throw new ApiError('资产版本不可用', 409, { status: version.status }, 'ASSET_UNAVAILABLE', `client-${randomUUID()}`)
        url = version.entry_url
        entry.bounds = version.bounds
        if (layer.type === '3dtiles' && version.tiles_calibrated !== undefined) {
          layer.tiles_calibrated = version.tiles_calibrated
          layer.tiles_terrain_anchor = version.tiles_terrain_anchor
          layer.tiles_revision = version.revision
        }
        if (layer.type === '3dtiles' || layer.static !== false) entry.sourceKey = sourceKey(layer)
        if (layer.static !== false) {
          const render = layer.render ?? version.render
          entry.render = render ?? null
        }
      }
      if (layer.type === 'geojson' && layer.asset_id && layer.asset_version && layer.object_count != null
        && (url.startsWith('/data-files/') || url.startsWith('/samples/') || url.startsWith('/api/assets/'))) {
        entry.viewport = true
        if (layer.static !== false) {
          const poll = setInterval(() => { void pollRender(layer, entry) }, 5000)
          entry.cleanup.push(() => clearInterval(poll))
        }
        await refreshViewport(layer, entry)
        if (current() && autoFrame && (!layer.builtin || layer.id === 'campus-buildings')) {
          autoFrame = false
          if (entry.resource) homeResource = entry.resource
          void locate(layer)
        }
        return
      }
      layer.loadPhase = '正在下载入口'
      if (layer.type === 'geojson') {
        let data = await fetchMapGeoJSON(url, entry.abort.signal, (loaded, total) => {
          if (!current()) return
          layer.progress = total > 0 ? Math.min(100, loaded / total * 100) : null
          layer.loadPhase = `已传输 ${loaded.toLocaleString()} 字节${total > 0 ? ` / ${total.toLocaleString()}` : ''}`
        })
        if (!current()) return
        if (layer.orderable === undefined && (layer.asset_source_kind === 'upload' || layer.asset_source_kind === 'default'))
          layer.orderable = planarGeoJSON(data)
        if (layer.asset_id && layer.asset_version && layer.object_count != null) {
          const identified = await identifyFeatures(data, layer.asset_id, layer.asset_version)
          data = identified.data
          entry.objectIds = identified.ids
          if (!current()) return
        }
        layer.loadPhase = '正在解析与贴地'
        pending = (await createGeoResource(layer, entry, data, current))?.resource
        if (!current() || !pending) return
      } else {
        entry.sourceKey = sourceKey(layer)
        if (layer.asset_id && layer.asset_version && layer.object_count != null)
          entry.objectIds = [await objectIdentity(layer.asset_id, layer.asset_version, -1)]
        if (!current()) return
        const source = layer.asset_source_kind === 'upload' && layer.tiles_revision
          ? new CesiumResource({ url, queryParameters: { revision: layer.tiles_revision } })
          : url
        pending = await Cesium3DTileset.fromUrl(source, {
          maximumScreenSpaceError: 16,
          ...tilesCacheBudget(tileCache, [...entries.values()].filter(item => item.resource instanceof Cesium3DTileset).length + 1),
          skipLevelOfDetail: false, cullRequestsWhileMoving: false, foveatedScreenSpaceError: false,
          preloadWhenHidden: false,
        })
        if (!current()) {
          pending.destroy()
          return
        }
        keepLowerViewportTiles(pending)
        const tileset = pending
        entry.cleanup.push(() => clearBrightnessShader(tileset))
        layer.tilesModelOrigin = tilesetOrigin(pending.root?.transform)
        entry.diagnostic = { generation: ++tileGeneration, loaded: 0, unloaded: 0, last: performance.now() }
        diagnoseTiles(layer, entry, 'create', true)
        viewer.scene.primitives.add(pending)
        entry.cleanup.push(pending.tileFailed.addEventListener((error) => {
          if (current()) {
            const cause = mapLoadError(error)
            layer.error = `部分三维瓦片加载失败：${cause.message}`
            layer.traceId = cause.traceId
            layer.errorCode = cause.code
          }
        }), pending.loadProgress.addEventListener((requests, processing) => {
          if (!current()) return
          layer.progress = entry.tilesReady ? 100 : null
          markerOcclusion.invalidate()
          layer.loadPhase = requests || processing ? `${entry.tilesReady ? '正在补充细节 · ' : ''}待下载 ${requests}，处理中 ${processing}` : '当前视野内容已就绪'
          if (!requests && !processing && entry.tilesReady) layer.progress = 100
          diagnoseTiles(layer, entry, `requests=${requests},processing=${processing}`)
        }), pending.initialTilesLoaded.addEventListener(() => {
          if (!current()) return
          entry.tilesReady = true
          markerOcclusion.invalidate()
          layer.status = 'ready'; layer.progress = 100; layer.loadPhase = '当前视野内容已就绪'
        }))
        if (pending.tileLoad) entry.cleanup.push(pending.tileLoad.addEventListener(() => { entry.diagnostic!.loaded++; markerOcclusion.invalidate() }))
        entry.cleanup.push(pending.tileVisible.addEventListener((tile: Cesium3DTile) => {
          if (modelPick?.layer === layer && modelPick.tile === tile) paintModelFeature(modelPick)
        }), pending.tileUnload.addEventListener((tile: Cesium3DTile) => {
          entry.diagnostic!.unloaded++
          diagnoseTiles(layer, entry, 'unload')
          markerOcclusion.invalidate()
          const pick = modelPick
          if (!pick || pick.layer !== layer || pick.tile !== tile) return
          restoreModelFeature(pick)
          // The feature is still live here; remove the marker after Cesium finishes traversing the tileset.
          queueMicrotask(() => {
            if (modelPick === pick) { highlightObjects(null, []); onPick(null) }
          })
        }))
        layer.loadPhase = '正在加载当前视野瓦片'
      }
      entry.resource = pending
      if (layer.type === '3dtiles') rebalanceTiles()
      syncOrder([...entries.keys()])
      if (pending instanceof GeoJsonDataSource) { layer.status = 'ready'; layer.progress = 100; layer.loadPhase = '已加载' }
      appearance(layer)
      // Terrain may have switched while the data source was being inserted.
      if (entry.buildings && entry.buildings.placed !== viewer.terrainProvider) void refreshEntryBuildings(layer, entry)
      if (layer.type === '3dtiles') void refreshTilesPlacement(layer, entry)
      if (layer.id === 'campus-buildings' && layer.builtin && homeRegion?.sampleKey
        && (!layer.campus || layer.campus === homeRegion.sampleKey)) homeResource = pending
      if (autoFrame && (!layer.builtin || layer.id === 'campus-buildings')) {
        autoFrame = false
        homeResource = pending
        void locate(layer)
      }
    } catch (error) {
      if (current()) {
        if (pending) disposeResource(pending)
        if (pending instanceof Cesium3DTileset) syncTerrainDepth()
        const cause = mapLoadError(error)
        layer.status = 'error'
        layer.error = `数据加载失败：${cause.message}`
        layer.traceId = cause.traceId
        layer.errorCode = cause.code
      }
    }
  }

  async function locate(layer: MapLayer) {
    const entry = entries.get(layer)
    const resource = entry?.resource
    if (!resource || !alive) return
    stopAutoFrame()
    try {
      if ((entry.viewport || layer.building_display === 'heatmap') && entry.bounds) {
        const bounds = entry.bounds
        const longitude = (bounds.west + bounds.east) / 2, latitude = (bounds.south + bounds.north) / 2
        const radius = Math.max(100, 111320 * Math.hypot((bounds.east - bounds.west) * Math.cos(latitude * Math.PI / 180), bounds.north - bounds.south) / 2)
        viewer.camera.flyToBoundingSphere(new BoundingSphere(Cartesian3.fromDegrees(longitude, latitude, 0), radius), {
          duration: 1.1, offset: new HeadingPitchRange(0, CesiumMath.toRadians(-48), radius * 2.5), complete: () => { navigation(true); refreshViewports() },
        })
        return
      }
      if (resource instanceof Cesium3DTileset) {
        viewer.camera.flyToBoundingSphere(resource.boundingSphere, {
          duration: 1.1, offset: new HeadingPitchRange(0, CesiumMath.toRadians(-48), Math.max(resource.boundingSphere.radius * 2.5, 50)),
          complete: () => navigation(true),
        })
        return
      }
      await viewer.flyTo(resource, {
        duration: 1.1,
        offset: new HeadingPitchRange(0, CesiumMath.toRadians(-48), 0),
      })
      navigation(true)
    } catch {
      if (alive) onNotice('该图层没有可定位的有效空间范围。')
    }
  }

  const handler = new ScreenSpaceEventHandler(viewer.scene.canvas)
  viewer.scene.canvas.addEventListener?.('pointercancel', stopCalibrationDrag)
  // Cesium 1.146 emits distance and angle/height motion, unlike its declared event shape.
  handler.setInputAction((event: ScreenSpaceEventHandler.TwoPointMotionEvent | { distance: { startPosition: Cartesian2; endPosition: Cartesian2 } }) => {
    if (!('distance' in event)) return
    const change = event.distance.endPosition.y - event.distance.startPosition.y
    if (change) markZoom(change < 0)
  }, ScreenSpaceEventType.PINCH_MOVE)
  handler.setInputAction((event: { endPosition: Cartesian2 }) => {
    if (!alive) return
    if (tilesCalibration?.drag) { moveCalibrationDrag(event.endPosition); return }
    if (areaMode === 'box' && boxStart) {
      const points = boxPoints(event.endPosition)
      if (points) drawDraft([...points, points[0]!])
    } else if (areaMode === 'polygon' && areaPoints.length) {
      const point = groundPoint(event.endPosition)
      if (point) drawDraft([...areaPoints, point])
    }
    pointerPosition = event.endPosition
    navigation()
    updateUrbanHover(event.endPosition)
  }, ScreenSpaceEventType.MOUSE_MOVE)
  handler.setInputAction((event: { position: Cartesian2 }) => {
    if (!alive) return
    if (tilesCalibration) {
      if (tilesCalibration.picking) pickCalibrationPoint(tilesCalibration, event.position)
      return
    }
    const requestVersion = ++pickVersion
    roadPickAbort?.abort()
    if (areaMode) {
      if (areaMode === 'polygon') {
        areaClickStarts.push(areaPoints.length)
        if (areaClickStarts.length > 2) areaClickStarts.shift()
        const point = groundPoint(event.position)
        if (point) { areaPoints.push(point); drawDraft(areaPoints) }
        else onNotice('此处没有可选择的地面，请在地面添加顶点。')
      }
      return
    }
    if (pointPicking) {
      const ray = viewer.camera.getPickRay(event.position)
      const target =
        (ray && viewer.scene.globe.pick(ray, viewer.scene)) ??
        viewer.camera.pickEllipsoid(event.position, viewer.scene.globe.ellipsoid)
      if (!target) {
        onNotice('此处没有可选择的地面，请点击地面重新选择。')
        return
      }
      const coordinates = Cartographic.fromCartesian(target)
      const point = {
        longitude: CesiumMath.toDegrees(coordinates.longitude),
        latitude: CesiumMath.toDegrees(coordinates.latitude),
      }
      const callback = pointPicking
      pointPicking = undefined
      showPoint(point)
      callback(point)
      return
    }
    const picked = viewer.scene.pick(event.position)
    if (modelPick?.marker && picked?.id === modelPick.marker) return
    if (!picked || (pointMarker && picked.id === pointMarker)) {
      highlightObjects(null, [])
      onPick(null)
      const point = groundPoint(event.position)
      if (point) options.onGroundClick?.(point)
      return
    }
    if ((selectedOverlay && picked.id === selectedOverlay || selectedRoad?.entities.contains(picked.id)) && selectedOverlayObject) {
      const layer = [...entries.keys()].find(item => item.id === selectedOverlayLayer)
      if (layer) onPick({ title: selectedOverlayObject.name ?? 'POI', layerName: layer.name,
        layerId: layer.id, objectId: selectedOverlayObject.object_id, object: selectedOverlayObject,
        asset: selectedOverlayObject.asset, properties: selectedOverlayObject.properties, resourceType: layer.type })
      return
    }
    if (picked.id instanceof Entity) {
      const entity = picked.id as Entity
      if (boundary?.entities.contains(entity)) {
        highlightObjects(null, [])
        onPick(null)
        const point = groundPoint(event.position)
        if (point) options.onGroundClick?.(point)
        return
      }
      const layer = [...entries].find(
        ([, entry]) =>
          entry.resource instanceof GeoJsonDataSource &&
          entry.resource.entities.contains(entity),
      )?.[0]
      const entry = layer ? entries.get(layer) : undefined
      const sourceIds = entry?.sources?.get(entity.id?.split('_')[0] ?? '')
      const groupId = entry?.tileGroups?.get(entity.id?.split('_')[0] ?? '')
      if (layer && entry && (groupId || sourceIds && sourceIds.length > 1)) {
        const point = groundPoint(event.position)
        if (!point) { onNotice('此处没有可确定的地面位置，请重新点击道路。'); return }
        roadPickAbort = new AbortController()
        void pickMapRoad({ layer_id: layer.id, asset_id: layer.asset_id!, version: layer.asset_version!,
          ...(layer.campus ? { campus: layer.campus } : {}),
          ...(groupId ? { display_group_id: groupId, render_key: entry.render!.key } : { object_ids: sourceIds }), ...point }, roadPickAbort.signal).then(object => {
          if (!alive || requestVersion !== pickVersion || !entryCurrent(layer, entry)) return
          const representative = entity.id?.split('_')[0] ?? ''
          const known = entry.sources?.get(representative) ?? [representative]
          entry.sources ??= new Map()
          entry.sources.set(representative, [...new Set([...known, object.object_id])])
          highlightObjects(layer.id, [object.object_id], object.object_id)
          if (groupId) void showSelectedRoad(layer, object)
          onPick({ title: object.name ?? '道路', layerName: layer.name, layerId: layer.id, resourceType: layer.type,
            objectId: object.object_id, asset: object.asset, properties: object.properties, object })
        }).catch(cause => {
          if (alive && requestVersion === pickVersion && cause?.name !== 'AbortError') onNotice(`道路拾取失败：${mapLoadError(cause).message}`)
        })
        return
      }
      const properties =
        entity.properties?.getValue(viewer.clock.currentTime) ?? {}
      delete properties.map_extrude_height_m
      const objectId = entityObjectId(layer ? entries.get(layer) : undefined, entity)
      if (layer && objectId) highlightObjects(layer.id, [objectId], objectId)
      else {
        highlightObjects(layer?.id ?? null, [])
        paintEntity(entity, '#f59e0b', layer?.opacity ?? 1)
      }
      onPick({
        title: String(properties['名称'] ?? properties.name ?? entity.name ?? '矢量对象'),
        layerName: layer?.name ?? '矢量图层',
        properties,
        ...(objectId ? { objectId } : {}),
        ...(layer ? { layerId: layer.id, resourceType: layer.type } : {}),
        ...(layer?.asset_id && layer.asset_version ? { asset: { asset_id: layer.asset_id, version: layer.asset_version } } : {}),
      })
    } else {
      const layer = [...entries].find(
        ([, entry]) =>
          entry.resource instanceof Cesium3DTileset && (entry.resource === picked.tileset ||
          entry.resource === picked.primitive ||
          entry.resource === picked.content?.tileset),
      )?.[0]
      const properties: Record<string, unknown> = {}
      if (typeof picked.getPropertyIds === 'function')
        for (const id of picked.getPropertyIds())
          properties[id] = picked.getProperty(id)
      const objectId = layer ? entries.get(layer)?.objectIds?.[0] : undefined
      highlightObjects(layer?.id ?? null, [])
      if (layer) {
        modelPick = { layer, tile: picked.content?.tile }
        if (picked.color instanceof Color) {
          modelPick.feature = { target: picked }
          paintModelFeature(modelPick)
        } else if (viewer.scene.pickPositionSupported) {
          markModelSurface(modelPick, picked, new Cartesian2(event.position.x, event.position.y))
        }
        viewer.scene.requestRender()
      }
      onPick({
        title: '三维对象',
        layerName: layer?.name ?? '3D Tiles',
        properties,
        ...(objectId ? { objectId } : {}),
        ...(layer ? { layerId: layer.id, resourceType: layer.type } : {}),
        ...(layer?.asset_id && layer.asset_version ? { asset: { asset_id: layer.asset_id, version: layer.asset_version } } : {}),
      })
    }
  }, ScreenSpaceEventType.LEFT_CLICK)
  handler.setInputAction((event: { position: Cartesian2 }) => {
    if (!alive) return
    if (tilesCalibration) beginCalibrationDrag(event.position)
    else if (areaMode === 'box') boxStart = event.position
  }, ScreenSpaceEventType.LEFT_DOWN)
  handler.setInputAction((event: { position: Cartesian2 }) => {
    if (tilesCalibration) { stopCalibrationDrag(); return }
    if (!alive || areaMode !== 'box') return
    const points = boxPoints(event.position)
    if (!points) { onNotice('框选范围需要覆盖有效地面，请重新拖动。'); return }
    areaPoints = points
    finishAreaSelection()
  }, ScreenSpaceEventType.LEFT_UP)

  function zoom(direction: number) {
    cancelDisplayFlight()
    const remaining = buttonZoom ? buttonZoom.distance - buttonZoom.applied : 0
    markZoom(direction < 0)
    const distance = Math.max(
      viewer.camera.positionCartographic.height * 0.4,
      30,
    )
    if (direction > 0) viewer.camera.zoomIn(distance)
    else if (zoomMotion) buttonZoom = { started: performance.now(), distance: remaining + distance, applied: 0 }
    else viewer.camera.zoomOut(distance)
    viewer.scene.requestRender()
  }
  function setMode(twoD: boolean) {
    if (twoD && tilesCalibration) endTilesCalibration(true)
    cancelDisplayFlight()
    stopAutoFrame()
    options.onCameraMove?.()
    const center = twoD ? groundAt(new Cartesian2(viewer.scene.canvas.clientWidth / 2, viewer.scene.canvas.clientHeight / 2)) : undefined
    const height = viewer.camera.positionCartographic.height
    if (twoD) viewer.scene.morphTo2D(0)
    else viewer.scene.morphTo3D(0)
    if (center) {
      const point = Cartographic.fromCartesian(center)
      viewer.camera.setView({ destination: Cartesian3.fromDegrees(CesiumMath.toDegrees(point.longitude), CesiumMath.toDegrees(point.latitude), height) })
    }
    viewer.scene.requestRender()
    navigation(true)
  }
  function tilt() {
    stopAutoFrame()
    if (viewer.scene.mode !== SceneMode.SCENE3D) return
    const center = new Cartesian2(
      viewer.scene.canvas.clientWidth / 2,
      viewer.scene.canvas.clientHeight / 2,
    )
    const ray = viewer.camera.getPickRay(center)
    const target =
      (ray && viewer.scene.globe.pick(ray, viewer.scene)) ??
      viewer.camera.pickEllipsoid(center, viewer.scene.globe.ellipsoid)
    if (!target) {
      onNotice('画面中心没有可定位的地面，请先将目标移到画面中心。')
      return
    }
    viewer.camera.flyToBoundingSphere(new BoundingSphere(target, 1), {
      offset: new HeadingPitchRange(
        viewer.camera.heading,
        CesiumMath.toRadians(
          viewer.camera.pitch < CesiumMath.toRadians(-45) ? -30 : -65,
        ),
        Math.max(Cartesian3.distance(viewer.camera.positionWC, target), 30),
      ),
      duration: 0.6,
    })
    viewer.scene.requestRender()
  }
  type UrbanSelectionPolygon = number[][][]

  function urbanSelectionPolygons(geometry: GeoJSON.Geometry): UrbanSelectionPolygon[] {
    if (geometry.type === 'Polygon') return [geometry.coordinates as UrbanSelectionPolygon]
    if (geometry.type === 'MultiPolygon') return geometry.coordinates as UrbanSelectionPolygon[]
    return []
  }

  function projectUrbanSelectionRing(ring: number[][]): Cartesian2[] | null {
    const points: Cartesian2[] = []
    for (const coordinate of ring) {
      const longitude = Number(coordinate[0])
      const latitude = Number(coordinate[1])
      if (!Number.isFinite(longitude) || !Number.isFinite(latitude)) continue
      const height = viewer.scene.globe.getHeight(Cartographic.fromDegrees(longitude, latitude)) ?? 0
      const screen = viewer.scene.cartesianToCanvasCoordinates(
        Cartesian3.fromDegrees(longitude, latitude, height + 2),
        new Cartesian2(),
      )
      if (!screen) return null
      points.push(screen)
    }
    return points.length >= 3 ? points : null
  }

  function urbanSelectionInView(): boolean {
    const selection = urbanSelection
    if (!selection) return false
    const points: Cartesian2[] = []
    for (const polygon of urbanSelectionPolygons(selection.geometry)) {
      for (const ring of polygon) {
        const projected = projectUrbanSelectionRing(ring)
        if (!projected) return false
        points.push(...projected)
      }
    }
    if (!points.length) return false
    const canvas = viewer.scene.canvas
    const centerX = points.reduce((total, point) => total + point.x, 0) / points.length
    const centerY = points.reduce((total, point) => total + point.y, 0) / points.length
    const marginX = Math.max(40, canvas.clientWidth * 0.07)
    const marginTop = Math.max(76, canvas.clientHeight * 0.09)
    const marginBottom = Math.max(48, canvas.clientHeight * 0.07)
    return centerX >= marginX && centerX <= canvas.clientWidth - marginX
      && centerY >= marginTop && centerY <= canvas.clientHeight - marginBottom
  }

  function focusUrbanSelection() {
    const selection = urbanSelection
    if (!selection || !alive) return
    const corners: Cartesian3[] = []
    for (const polygon of urbanSelectionPolygons(selection.geometry)) {
      for (const ring of polygon) {
        for (const coordinate of ring) {
          const longitude = Number(coordinate[0])
          const latitude = Number(coordinate[1])
          if (!Number.isFinite(longitude) || !Number.isFinite(latitude)) continue
          const height = viewer.scene.globe.getHeight(Cartographic.fromDegrees(longitude, latitude)) ?? 0
          corners.push(Cartesian3.fromDegrees(longitude, latitude, height))
        }
      }
    }
    if (!corners.length) return
    const sphere = BoundingSphere.fromPoints(corners)
    if (!Number.isFinite(sphere.radius) || sphere.radius <= 0) return
    const range = Math.max(sphere.radius * 6, 1400)
    viewer.camera.flyToBoundingSphere(sphere, {
      duration: 0.9,
      offset: new HeadingPitchRange(viewer.camera.heading, viewer.camera.pitch, range),
    })
  }

  function traceUrbanSelectionRing(ctx: CanvasRenderingContext2D, ring: Cartesian2[]) {
    ring.forEach((point, index) => {
      if (index === 0) ctx.moveTo(point.x, point.y)
      else ctx.lineTo(point.x, point.y)
    })
    ctx.closePath()
  }

  function extendUrbanCorner(ctx: CanvasRenderingContext2D, from: Cartesian2, toward: Cartesian2, length: number) {
    const deltaX = toward.x - from.x
    const deltaY = toward.y - from.y
    const distance = Math.hypot(deltaX, deltaY)
    if (!Number.isFinite(distance) || distance < 1) return
    const ratio = Math.min(1, length / distance)
    ctx.lineTo(from.x + deltaX * ratio, from.y + deltaY * ratio)
  }

  function positionUrbanSelectionCanvas(canvas: HTMLCanvasElement) {
    const sceneCanvas = viewer.scene.canvas
    const canvasRect = sceneCanvas.getBoundingClientRect()
    const parentRect = canvas.parentElement?.getBoundingClientRect()
    if (!parentRect) return
    const width = sceneCanvas.clientWidth
    const height = sceneCanvas.clientHeight
    if (width <= 0 || height <= 0) return
    Object.assign(canvas.style, {
      left: `${canvasRect.left - parentRect.left}px`,
      top: `${canvasRect.top - parentRect.top}px`,
      width: `${width}px`,
      height: `${height}px`,
    })
    const dpr = Math.min(window.devicePixelRatio || 1, 2)
    const backingWidth = Math.max(1, Math.round(width * dpr))
    const backingHeight = Math.max(1, Math.round(height * dpr))
    if (canvas.width !== backingWidth) canvas.width = backingWidth
    if (canvas.height !== backingHeight) canvas.height = backingHeight
  }

  function drawUrbanSelection() {
    const canvas = urbanSelectionCanvas
    if (!canvas || !alive) return
    const sceneCanvas = viewer.scene.canvas
    const width = sceneCanvas.clientWidth
    const height = sceneCanvas.clientHeight
    const ctx = canvas.getContext('2d')
    if (!ctx || width <= 0 || height <= 0) return
    positionUrbanSelectionCanvas(canvas)
    const dpr = canvas.width / width
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, width, height)
    const selection = urbanSelection
    if (!selection) return
    const rings: Cartesian2[][] = []
    for (const polygon of urbanSelectionPolygons(selection.geometry)) {
      for (const ring of polygon) {
        const projected = projectUrbanSelectionRing(ring)
        if (projected) rings.push(projected)
      }
    }
    if (!rings.length) return
    ctx.save()
    ctx.lineJoin = 'round'
    ctx.lineCap = 'round'
    for (const ring of rings) {
      ctx.beginPath()
      traceUrbanSelectionRing(ctx, ring)
      ctx.fillStyle = 'rgba(56, 189, 248, 0.10)'
      ctx.fill()
    }
    ctx.save()
    ctx.shadowColor = 'rgba(37, 99, 235, 0.9)'
    ctx.shadowBlur = 12
    ctx.strokeStyle = 'rgba(56, 189, 248, 0.95)'
    ctx.lineWidth = 3.2
    for (const ring of rings) {
      ctx.beginPath()
      traceUrbanSelectionRing(ctx, ring)
      ctx.stroke()
    }
    ctx.restore()
    ctx.strokeStyle = 'rgba(255, 255, 255, 0.98)'
    ctx.lineWidth = 1.8
    for (const ring of rings) {
      ctx.beginPath()
      traceUrbanSelectionRing(ctx, ring)
      ctx.stroke()
    }
    ctx.save()
    ctx.strokeStyle = '#ffffff'
    ctx.lineWidth = 3
    ctx.shadowColor = 'rgba(37, 99, 235, 0.95)'
    ctx.shadowBlur = 9
    for (const ring of rings) {
      if (ring.length > 12) continue
      for (let index = 0; index < ring.length; index++) {
        const current = ring[index]
        const previous = ring[(index - 1 + ring.length) % ring.length]
        const next = ring[(index + 1) % ring.length]
        ctx.beginPath()
        ctx.moveTo(current.x, current.y)
        extendUrbanCorner(ctx, current, previous, 16)
        ctx.moveTo(current.x, current.y)
        extendUrbanCorner(ctx, current, next, 16)
        ctx.stroke()
      }
    }
    ctx.restore()
    ctx.restore()
  }

  function clearUrbanSelectionCanvas() {
    const canvas = urbanSelectionCanvas
    if (!canvas) return
    const ctx = canvas.getContext('2d')
    if (ctx) ctx.clearRect(0, 0, canvas.width, canvas.height)
    canvas.style.display = 'none'
  }

  function ensureUrbanSelectionCanvas() {
    if (!alive) return
    if (!urbanSelectionCanvas) {
      const canvas = document.createElement('canvas')
      canvas.className = 'urban-grid-selection-overlay'
      Object.assign(canvas.style, {
        position: 'absolute',
        display: 'block',
        pointerEvents: 'none',
        zIndex: '2',
      })
      viewer.container.appendChild(canvas)
      urbanSelectionCanvas = canvas
    }
    if (!urbanSelectionRenderRemover) {
      urbanSelectionRenderRemover = viewer.scene.postRender.addEventListener(() => drawUrbanSelection())
    }
  }

  function setUrbanGridSelection(selection: UrbanGridSelection | null, options: { focus?: boolean } = {}) {
    if (!alive) return
    urbanSelection = selection
    if (!selection) {
      urbanSelectionRenderRemover?.()
      urbanSelectionRenderRemover = undefined
      clearUrbanSelectionCanvas()
      viewer.scene.requestRender()
      return
    }
    ensureUrbanSelectionCanvas()
    if (urbanSelectionCanvas) urbanSelectionCanvas.style.display = 'block'
    drawUrbanSelection()
    viewer.scene.requestRender()
    if (options.focus && !urbanSelectionInView()) focusUrbanSelection()
  }

  function destroy() {
    if (!alive) return
    for (const overlay of drainageOverlays) overlay.destroy()
    drainageOverlays.clear()
    endTilesCalibration(true)
    stopAutoFrame()
    cancelAreaSelection()
    highlightObjects(null, [])
    cancelPointPicking()
    imageControlPoints = []
    alive = false
    clearInterval(releaseTimer)
    markerOcclusion.destroy()
    cancelDisplayFlight()
    pickVersion++
    roadPickAbort?.abort()
    boundaryVersion++
    boundaryAbort?.abort()
    for (const [layer, entry] of entries) { diagnoseTiles(layer, entry, 'destroy:map-destroy', true); entry.version++; entry.abort.abort(); entry.viewAbort?.abort(); for (const cleanup of entry.cleanup) cleanup() }
    for (const cleanup of navigationCleanup) cleanup()
    viewer.scene.canvas.removeEventListener?.('pointerdown', onPointerDown)
    viewer.scene.canvas.removeEventListener?.('wheel', onWheel)
    viewer.scene.canvas.removeEventListener?.('mouseleave', clearPointer)
    viewer.scene.canvas.removeEventListener?.('pointercancel', stopCalibrationDrag)
    entries.clear()
    poiHistory.clear()
    urbanHoverHandler = null
    urbanHoverActive = false
    urbanSelection = null
    urbanSelectionRenderRemover?.()
    urbanSelectionRenderRemover = undefined
    urbanSelectionCanvas?.remove()
    urbanSelectionCanvas = undefined
    basemapSwitcher.destroy()
    handler.destroy()
    viewer.destroy()
  }
  return {
    async createDrainageOverlay() {
      const { createDrainageOverlay } = await import('../drainage/mapOverlay.ts')
      if (!alive) throw new Error('地图已关闭，请重新进入排水专题')
      const overlay = createDrainageOverlay(viewer)
      overlay.setActive(active)
      drainageOverlays.add(overlay)
      return overlay
    },
    setImageOverlay,
    setImageControlPoints,
    setImageOverlayOpacity(value: number) {
      if (imageOverlay?.rectangle?.material instanceof ImageMaterialProperty)
        imageOverlay.rectangle.material.color = new ConstantProperty(Color.WHITE.withAlpha(Math.max(0, Math.min(1, value))))
      viewer.scene.requestRender()
    },
    setActive,
    resume() {
      if (alive) {
        viewer.resize()
        viewer.scene.requestRender()
      }
    },
    load,
    loadUrbanRepresentationGeoJson,
    setUrbanGridHover(handler: ((value: UrbanGridHover | null) => void) | null) {
      const previous = urbanHoverHandler
      urbanHoverHandler = handler
      if (!handler) urbanHoverActive = false
      if (previous && previous !== handler) previous(null)
    },
    setUrbanGridSelection,
    async setTilesPlacement(layer: MapLayer, value: TilesPlacement) {
      if (layer.tiles_calibrated || tilesCalibration?.layer === layer) return
      Object.assign(layer, tilesPlacement(value))
      const entry = entries.get(layer)
      if (entry) await refreshTilesPlacement(layer, entry)
    },
    beginTilesCalibration,
    updateTilesCalibration,
    getTilesCalibrationBrightness: () => tilesCalibration?.brightness ?? 100,
    updateTilesCalibrationBrightness,
    pickTilesCalibrationPivot,
    prepareTilesCalibration,
    hasTilesCalibrationChanges,
    endTilesCalibration,
    setRoadMaxLevel(layer: MapLayer, level: number) {
      layer.road_max_level = Math.max(1, Math.min(4, Math.trunc(level)))
      const entry = entries.get(layer)
      if (entry?.viewport && layer.attached && layer.visible) {
        entry.viewportKey = undefined
        void refreshViewport(layer, entry)
      } else if (entry?.resource instanceof GeoJsonDataSource) {
        for (const entity of entry.resource.entities.values) {
          if (entity.polyline) {
            const properties = entity.properties?.getValue(viewer.clock.currentTime) ?? {}
            if (displayKind({ type: 'LineString' }, properties) !== 'road') continue
            entity.show = roadDisplayLevel(properties) <= layer.road_max_level
          }
        }
        viewer.scene.requestRender()
      }
    },
    remove,
    appearance,
    highlightObjects,
    focusObject,
    showSelectedPoi,
    showTemporal,
    syncOrder,
    locate,
    goToRegion,
    initialize(region: RegionTarget, camera?: CameraState) {
      homeRegion = region
      if (camera && setCamera(camera)) return
      goToRegion(region)
      autoFrame = true
    },
    home() {
      if (!alive) return
      if (homeResource && [...entries.values()].some(entry => entry.resource === homeResource)) {
        if (viewer.scene.mode !== SceneMode.SCENE3D) viewer.scene.morphTo3D(0)
        const layer = [...entries].find(([, entry]) => entry.resource === homeResource)?.[0]
        if (layer) void locate(layer)
      } else if (homeRegion) goToRegion(homeRegion)
    },
    getCamera,
    setNavigationInsets(insets: NavigationInsets) { navigationInsets = { ...insets }; navigation() },
    getDisplayRegionExtent,
    getWeatherPoint,
    setCamera,
    flyToCamera,
    north,
    beginPointPicking,
    beginAreaSelection,
    finishAreaSelection,
    cancelAreaSelection,
    setAreaPreview,
    cancelPointPicking,
    goToPoint,
    clearPoint: cancelPointPicking,
    setRegionBoundary,
    setTerrain,
    setBasemap: basemapSwitcher.setBasemap,
    getImagerySource: basemapSwitcher.getImagerySource,
    getImageryMetersPerPixel() {
      const latitude = viewer.camera.positionCartographic.latitude
      const height = viewer.camera.positionCartographic.height
      const fovy = viewer.camera.frustum instanceof PerspectiveFrustum ? viewer.camera.frustum.fovy ?? Math.PI / 3 : Math.PI / 3
      return Math.max(.01, 2 * height * Math.tan(fovy / 2) / Math.max(1, viewer.canvas.clientHeight) / Math.max(.1, Math.cos(latitude)))
    },
    zoom,
    setMode,
    tilt,
    destroy,
  }
}
export type MapController = ReturnType<typeof createMapController>
