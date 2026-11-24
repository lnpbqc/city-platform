import { beforeEach, mock, test } from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import {
  BillboardGraphics, CallbackProperty, Cartesian3 as Vector, Cartographic as Wgs84Cartographic, Color, EasingFunction, Ellipsoid, IntersectionTests, Resource,
  Math as Wgs84Math, Matrix3, Matrix4 as RootMatrix, PerspectiveFrustum, Plane, Quaternion, Ray, Transforms,
} from 'cesium'

const deferred = () => {
  let resolve
  let reject
  const promise = new Promise((yes, no) => {
    resolve = yes
    reject = no
  })
  return { promise, resolve, reject }
}
let geoRequest, tileRequest, viewer, addGate, click, move, down, up, geoSource, tileSource
let frameTime
beforeEach(t => {
  t.mock.method(globalThis, 'fetch', async () => new Response('{"type":"FeatureCollection","features":[]}'))
  basemapTerrain = undefined
  terrainSamples = []
  tilesSamples = []
  wgs84TilesNormals = false
  sampleTilesHeight = async () => 32
  frameTime = 0
  t.mock.method(performance, 'now', () => frameTime)
})
function runFrame(time) {
  frameTime = time
  viewer.scene.postUpdate.fire()
}
const event = () => {
  const listeners = new Set()
  return { addEventListener(fn) { listeners.add(fn); return () => listeners.delete(fn) }, fire(...args) { for (const fn of listeners) fn(...args) } }
}
let terrainBounds, terrainGate, terrainStarted, terrainError, terrainSamples
mock.module('../src/map/buildingTerrain.ts', {
  exports: {
    sampleBuildingTerrain: async (polygons, terrain) => {
      terrainSamples.push(terrain)
      terrainStarted.resolve()
      if (terrainGate) await terrainGate.promise
      if (terrainError) throw terrainError
      return polygons.map(() => terrain?.bounds ?? terrainBounds)
    },
  },
})
// The initial ellipsoid reports `terrainBounds`; world terrain carries its own sampled heights.
const flatTerrain = { name: 'ellipsoid' }
const worldTerrain = { name: 'world', bounds: { minimum: 2, maximum: 30 } }
let basemapTerrain
const basemapChoices = []
let tilesSamples, sampleTilesHeight, wgs84TilesNormals
mock.module('../src/map/basemap.ts', {
  exports: { initializeBasemap: async () => basemapTerrain,
    createBasemapSwitcher: () => ({ setBasemap: async kind => { basemapChoices.push(kind); return true }, destroy() {} }) },
})
class GeoJsonDataSource {
  static load(source) {
    geoSource = source
    return geoRequest.promise
  }
  entities = { values: [], contains: () => false }
}
class Cesium3DTileset {
  static fromUrl(source) {
    tileSource = source
    return tileRequest.promise
  }
  destroyed = false
  tileFailed = event()
  loadProgress = event()
  initialTilesLoaded = event()
  tileVisible = event()
  tileUnload = event()
  boundingSphere = { center: { longitude: 113, latitude: 23, height: 0 }, radius: 500 }
  modelMatrix = { height: 5 }
  isDestroyed() {
    return this.destroyed
  }
  destroy() {
    this.destroyed = true
  }
}
class Viewer {
  clock = { currentTime: 0 }
  terrainProvider = flatTerrain
  resources = new Set()
  canvasEvents = new Map()
  scene = {
    mode: 3,
    canvas: { clientWidth: 800, clientHeight: 600,
      addEventListener: (name, callback) => this.canvasEvents.set(name, callback),
      removeEventListener: name => this.canvasEvents.delete(name),
    },
    globe: { pick: () => undefined, ellipsoid: {} },
    pick: () => undefined,
    morphTo3D: () => { this.scene.mode = 3; this.scene.morphComplete.fire() },
    morphTo2D: () => { this.scene.mode = 2; this.scene.morphComplete.fire() },
    completeMorph: () => { this.scene.mode = 3; this.scene.morphComplete.fire() },
    morphComplete: event(),
    postUpdate: event(),
    postRender: event(),
    backgroundColor: null,
    renderError: { addEventListener() {} },
    screenSpaceCameraController: { enableInputs: true },
    requestRender() {},
    primitives: {
      add: (resource) => this.resources.add(resource),
      remove: (resource) => {
        const found = this.resources.delete(resource)
        if (found) resource.destroy()
        return found
      },
    },
  }
  camera = {
    changed: event(),
    moveStart: event(),
    moveEnd: event(),
    positionCartographic: { longitude: 113, latitude: 23, height: 900 },
    roll: 0,
    pitch: -52,
    heading: 0.4,
    positionWC: { x: 0, y: 0, z: 100 },
    getPickRay: (center) => ({ center }),
    pickEllipsoid: () => undefined,
    lookUp: () => {
      this.lookedUp = true
    },
    flyToBoundingSphere: (sphere, options) => {
      this.lastFlight = { sphere, options }
    },
    flyTo: (options) => { this.lastFlight = { options, mode: this.scene.mode } },
    cancelFlight: () => {
      const previous = this.lastFlight
      this.lastFlight = undefined
      previous?.options.cancel?.()
    },
    setView: (options) => {
      this.lastView = options
      if (options.orientation.direction) {
        this.camera.directionWC = options.orientation.direction
        this.camera.upWC = options.orientation.up
      } else {
        this.camera.positionCartographic = options.destination
        Object.assign(this.camera, options.orientation)
      }
    },
  }
  imageryLayers = { addImageryProvider() {} }
  entities = {
    values: [],
    add: (options) => {
      const entity = Object.assign(new Noop(), options)
      this.entities.values.push(entity)
      return entity
    },
    remove: (entity) => {
      const index = this.entities.values.indexOf(entity)
      if (index !== -1) this.entities.values.splice(index, 1)
    },
  }
  dataSources = {
    raiseToTop: (resource) => { this.raisedSources ??= []; this.raisedSources.push(resource) },
    add: async (resource) => {
      this.resources.add(resource)
      if (addGate) await addGate.promise
      return resource
    },
    remove: (resource) => this.resources.delete(resource),
  }
  constructor() {
    this.scene.camera = this.camera
    viewer = this
  }
  async flyTo(resource, options) {
    this.lastResourceFlight = { resource, options }
    return true
  }
  destroy() {
    for (const resource of this.resources) resource.destroy?.()
    this.resources.clear()
  }
}
class Noop {}
class Cartesian2 {
  constructor(x, y) {
    Object.assign(this, { x, y })
  }
}
class ConstantProperty {
  constructor(value) {
    this.value = value
  }
  getValue() {
    return this.value
  }
}
class ConstantPositionProperty extends ConstantProperty {
  setValue(value) { this.value = value }
}
class ColorMaterialProperty {
  constructor(value) {
    this.color = value
  }
}
class BoundingSphere {
  constructor(center, radius) {
    this.center = center
    this.radius = radius
  }
  static fromPoints(positions) { return new BoundingSphere(positions[0], 20) }
}
class HeadingPitchRange {
  constructor(heading, pitch, range) {
    Object.assign(this, { heading, pitch, range })
  }
}
class Handler {
  constructor(target) { this.target = target; viewer.handlers ??= []; viewer.handlers.push(this) }
  actions = new Map()
  getInputAction(type) { return this.actions.get(type) }
  setInputAction(action, type) { this.actions.set(type, action); if (type === 1) click = action; else if (type === 2) move = action; else if (type === 3) down = action; else if (type === 4) up = action }
  destroy() { this.destroyed = true }
}
mock.module('cesium', {
  exports: {
    Viewer,
    Resource,
    EasingFunction,
    IntersectionTests,
    Ray,
    Plane,
    Transforms,
    Ion: {},
    Math: { toRadians: (value) => value, toDegrees: (value) => value },
    Cartographic: {
      fromCartesian: (value) => {
        if (!(value instanceof Vector)) return value
        const point = Wgs84Cartographic.fromCartesian(value)
        return point && { longitude: Wgs84Math.toDegrees(point.longitude), latitude: Wgs84Math.toDegrees(point.latitude), height: point.height }
      },
      fromDegrees: (longitude, latitude) => ({ longitude, latitude }),
    },
    Ellipsoid: { WGS84: { maximumRadius: 6378137, geodeticSurfaceNormalCartographic: point => wgs84TilesNormals
      ? Ellipsoid.WGS84.geodeticSurfaceNormalCartographic(Wgs84Cartographic.fromDegrees(point.longitude, point.latitude)) : 1 } },
    Matrix3,
    PerspectiveFrustum,
    Quaternion,
    Matrix4: class extends RootMatrix {
      static clone(matrix) { return matrix instanceof RootMatrix ? RootMatrix.clone(matrix) : { ...matrix } }
      static equals(left, right) { return left instanceof RootMatrix ? RootMatrix.equals(left, right) : left.height === right.height }
      static fromTranslation(value) { return value instanceof Vector ? RootMatrix.fromTranslation(value) : { height: value } }
      static multiply(left, right, result) {
        if (left instanceof RootMatrix) return RootMatrix.multiply(left, right, result)
        if (right instanceof RootMatrix)
          return RootMatrix.multiply(RootMatrix.fromTranslation(new Vector(0, 0, left.height)), right, new RootMatrix())
        return Object.assign(result, { height: left.height + right.height })
      }
    },
    sampleTerrainMostDetailed: async (terrain, [point]) => {
      tilesSamples.push({ terrain, ...point })
      return [{ ...point, height: await sampleTilesHeight(point) }]
    },
    EllipsoidGeodesic: class { surfaceDistance = 350 },
    Cartesian2,
    Cartesian3: class extends Vector {
      static multiplyByScalar(value, scale, result) {
        return typeof value === 'number' ? value * scale : Vector.multiplyByScalar(value, scale, result)
      }
      static distance(a, b) {
        if (a.longitude !== undefined && b.longitude !== undefined)
          return Vector.distance(Vector.fromDegrees(a.longitude, a.latitude), Vector.fromDegrees(b.longitude, b.latitude))
        return Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z)
      }
      static fromDegrees(longitude, latitude, height) {
        return wgs84TilesNormals ? Vector.fromDegrees(longitude, latitude, height) : { longitude, latitude, height }
      }
    },
    Color,
    GeoJsonDataSource,
    Cesium3DTileset,
    Cesium3DTileStyle: Noop,
    ColorMaterialProperty,
    PolylineOutlineMaterialProperty: class { constructor(options) { Object.assign(this, options) } },
    ConstantProperty,
    BillboardGraphics,
    CallbackProperty,
    DistanceDisplayCondition: class { constructor(near, far) { Object.assign(this, { near, far }) } },
    LabelGraphics: class { constructor(options) { Object.assign(this, options); if (options.text) this.text = new ConstantProperty(options.text) } },
    ConstantPositionProperty,
    Credit: Noop,
    VerticalOrigin: { BOTTOM: 1, CENTER: 0 },
    HorizontalOrigin: { LEFT: -1, CENTER: 0, RIGHT: 1 },
    LabelStyle: { FILL_AND_OUTLINE: 2 },
    HeightReference: {
      NONE: 0,
      CLAMP_TO_TERRAIN: 3,
      RELATIVE_TO_TERRAIN: 4,
      RELATIVE_TO_GROUND: 2,
    },
    ClassificationType: { TERRAIN: 0 },
    ScreenSpaceEventHandler: Handler,
    ScreenSpaceEventType: { LEFT_CLICK: 1, MOUSE_MOVE: 2, LEFT_DOWN: 3, LEFT_UP: 4, PINCH_MOVE: 5 },
    Entity: Noop,
    SceneMode: { SCENE3D: 3, SCENE2D: 2, MORPHING: 0 },
    createWorldImageryAsync() {},
    createWorldTerrainAsync() {},
    TileMapServiceImageryProvider: {
      fromUrl: async () => ({ errorEvent: { addEventListener() {} } }),
    },
    WebMapTileServiceImageryProvider: Noop,
    WebMercatorTilingScheme: Noop,
    buildModuleUrl: (path) => path,
    HeadingPitchRange,
    BoundingSphere,
  },
})
const { createMapController } = await import('../src/map/mapController.ts')

test('legacy basemap visibility, opacity and removal do not override the selected base imagery', async () => {
  const { controller } = setup()
  const layer = { id: 'basemap', attached: true, visible: true, opacity: 1 }
  await controller.load(layer)
  const imagery = [{ show: true, alpha: 1 }, { show: true, alpha: 1 }]
  Object.assign(viewer.imageryLayers, { length: 2, get: index => imagery[index] })
  layer.opacity = 0.35
  layer.visible = false
  controller.appearance(layer)
  assert.ok(imagery.every(value => value.show && value.alpha === 1))
  layer.visible = true
  controller.appearance(layer)
  assert.ok(imagery.every(value => value.show))
  controller.remove(layer)
  assert.ok(imagery.every(value => value.show && value.alpha === 1))
  await controller.load(layer)
  assert.ok(imagery.every(value => value.show && value.alpha === 1))
  const terrain = viewer.terrainProvider
  const camera = { ...viewer.camera.positionCartographic }
  assert.equal(await controller.setBasemap('vector'), true)
  assert.equal(basemapChoices.at(-1), 'vector')
  assert.equal(viewer.terrainProvider, terrain)
  assert.deepEqual(viewer.camera.positionCartographic, camera)
  controller.destroy()
})

for (const sample of [
  { name: 'local planar polygons', kind: 'upload', geometry: { type: 'Polygon', coordinates: [[[113, 23], [114, 23], [114, 24], [113, 23]]] }, expected: true },
  { name: 'local XYZ polygon', kind: 'upload', geometry: { type: 'Polygon', coordinates: [[[113, 23, 0], [114, 23, 0], [114, 24, 0], [113, 23, 0]]] }, expected: false },
  { name: 'extruded local polygon', kind: 'default', height: 20, geometry: { type: 'Polygon', coordinates: [[[113, 23], [114, 23], [114, 24], [113, 23]]] }, expected: false },
  { name: 'point height attribute', kind: 'upload', height: 20, geometry: { type: 'Point', coordinates: [113, 23] }, expected: true },
  { name: 'external planar data', kind: 'external', geometry: { type: 'Point', coordinates: [113, 23] }, expected: undefined },
  { name: 'existing catalog restriction', kind: 'upload', orderable: false, geometry: { type: 'Point', coordinates: [113, 23] }, expected: false },
]) test(`scene order restoration checks actual pinned geometry: ${sample.name}`, async t => {
  const { controller, layer } = setup()
  Object.assign(layer, { asset_source_kind: sample.kind, order: 3 })
  if ('orderable' in sample) layer.orderable = sample.orderable
  t.mock.method(globalThis, 'fetch', async () => new Response(JSON.stringify({ type: 'FeatureCollection',
    features: [{ type: 'Feature', geometry: sample.geometry, properties: { map_extrude_height_m: sample.height } }] })))
  const source = new GeoJsonDataSource()
  const loading = controller.load(layer)
  geoRequest.resolve(source)
  await loading
  assert.equal(layer.orderable, sample.expected)
  controller.syncOrder([layer])
  assert.equal(viewer.raisedSources?.includes(source) ?? false, sample.expected === true)
  controller.destroy()
})

function setup(type = 'geojson', onBoundaryState = () => {}, onNavigation = () => {}, options) {
  geoRequest = deferred()
  tileRequest = deferred()
  addGate = undefined
  terrainBounds = { minimum: -8, maximum: 12 }
  terrainGate = undefined
  terrainStarted = deferred()
  terrainError = undefined
  const notices = []
  const picks = []
  const controller = createMapController(
    { ownerDocument: { createElement: () => ({ style: {}, setAttribute() {}, remove() { this.removed = true } }) },
      appendChild(element) { element.parent = this } },
    (selection) => picks.push(selection),
    (message) => notices.push(message),
    onBoundaryState,
    onNavigation,
    options,
  )
  const layer = {
    type,
    url: '/test',
    color: '#347af0',
    opacity: 1,
    visible: true,
    attached: false,
    status: 'idle',
    error: '',
  }
  return { controller, layer, notices, picks }
}

test('HTTP model loading leaves the entry phase and exposes failures without secure crypto APIs', async (t) => {
  const original = Object.getOwnPropertyDescriptor(globalThis, 'crypto')
  const getRandomValues = crypto.getRandomValues.bind(crypto)
  Object.defineProperty(globalThis, 'crypto', { configurable: true, value: { getRandomValues } })
  t.after(() => Object.defineProperty(globalThis, 'crypto', original))
  t.mock.method(globalThis, 'fetch', async () => Response.json({ status: 'ready', entry_url: '/data-files/model/tileset.json' }))
  const { controller, layer } = setup('3dtiles')
  t.after(() => controller.destroy())
  Object.assign(layer, { asset_id: 'model', asset_version: '1.0.0', object_count: 1 })
  const tile = new Cesium3DTileset()
  tileRequest.resolve(tile)
  await controller.load(layer)
  assert.equal(tileSource, '/data-files/model/tileset.json')
  assert.equal(layer.loadPhase, '正在加载当前视野瓦片')
  tile.initialTilesLoaded.fire()
  assert.equal(layer.status, 'ready')
  tileRequest = deferred()
  tileRequest.reject(new Error('模型入口不可用'))
  await controller.load(layer)
  assert.equal(layer.status, 'error')
  assert.match(layer.error, /模型入口不可用/)
  assert.match(layer.traceId, /^client-[0-9a-f-]{36}$/)
})

function zoomCamera(height, angle = 75, aspect = 4 / 3) {
  const radians = angle * Math.PI / 180
  const { camera } = viewer
  camera.frustum = new PerspectiveFrustum({ fov: Math.PI / 3, aspectRatio: aspect })
  camera.directionWC = new Vector(-Math.cos(radians), 0, Math.sin(radians))
  camera.upWC = new Vector(-Math.sin(radians), 0, -Math.cos(radians))
  camera.positionWC = new Vector(6378137 + height, 0, 0)
  camera.positionCartographic.height = height
  camera.zoomOut = (distance = 500) => {
    camera.positionCartographic.height += distance
    camera.positionWC.x += distance
  }
  camera.zoomIn = () => { camera.positionWC.x -= 500 }
  return camera
}

test('a large wheel step keeps the Earth in view before the first zoom frame is drawn', () => {
  const { controller } = setup()
  const camera = zoomCamera(300_000)
  viewer.canvasEvents.get('wheel')({ deltaY: 120 })
  camera.positionWC.x = 36_378_137
  camera.positionCartographic.height = 30_000_000
  runFrame(16)
  const offset = Vector.angleBetween(camera.directionWC, new Vector(-1, 0, 0))
  const radius = Math.asin(6378137 / camera.positionWC.x)
  assert.ok(offset - radius < camera.frustum.fovy / 2, 'the first rendered frame still shows the Earth')
  assert.equal(camera.positionWC.x, 36_378_137)
  controller.destroy()
})

test('the minus button zooms and turns toward Earth in the same frames', () => {
  const settled = []
  const { controller } = setup('geojson', undefined, (value, done) => { if (done) settled.push(value) })
  const camera = zoomCamera(300_000)
  const towardEarth = new Vector(-1, 0, 0)
  const original = Vector.angleBetween(camera.directionWC, towardEarth)
  controller.zoom(-1)
  runFrame(16)
  const firstHeight = camera.positionCartographic.height
  const firstAngle = Vector.angleBetween(camera.directionWC, towardEarth)
  assert.ok(firstHeight > 300_000 && firstHeight < 420_000)
  assert.ok(firstAngle < original)
  runFrame(32)
  assert.ok(camera.positionCartographic.height > firstHeight)
  assert.ok(Vector.angleBetween(camera.directionWC, towardEarth) < firstAngle)
  for (let time = 48; time <= 480; time += 16) runFrame(time)
  const afterZoom = camera.positionWC.clone()
  assert.ok(Math.abs(camera.positionCartographic.height - 420_000) < 1e-6)
  assert.deepEqual(viewer.lastView.destination, afterZoom)
  const radius = Math.asin(6378137 / afterZoom.x)
  const upperThird = Math.atan(Math.tan(camera.frustum.fovy / 2) / 3)
  const edge = radius - Vector.angleBetween(camera.directionWC, towardEarth)
  assert.ok(Math.abs(edge - upperThird) < 1e-7)
  camera.moveEnd.fire()
  assert.ok(Math.abs(settled.at(-1).camera.height - 420_000) < 1e-6)
  controller.destroy()
})

test('wheel and pinch zoom out center a fitting globe on a wide or narrow canvas', () => {
  for (const aspect of [2, 0.55]) {
    const { controller } = setup()
    const camera = zoomCamera(30_000_000, 25, aspect)
    const zoomOut = aspect > 1
      ? () => viewer.canvasEvents.get('wheel')({ deltaY: 120 })
      : () => viewer.handlers[0].getInputAction(5)({ distance: { startPosition: { y: 40 }, endPosition: { y: 20 } } })
    const original = camera.directionWC.clone()
    zoomOut()
    camera.zoomOut()
    runFrame(frameTime + 16)
    const firstTurn = Vector.angleBetween(camera.directionWC, original)
    assert.ok(firstTurn > 0)
    zoomOut()
    camera.zoomOut()
    runFrame(frameTime + 16)
    assert.ok(Vector.angleBetween(camera.directionWC, original) > firstTurn)
    for (let step = 0; step < 22; step++) runFrame(frameTime + 16)
    assert.ok(Vector.angleBetween(camera.directionWC, new Vector(-1, 0, 0)) < 1e-7)
    camera.moveEnd.fire()
    controller.destroy()
  }
})

test('zoom framing leaves near, 2D and programmatic views alone and stops on reversed input', () => {
  const { controller } = setup()
  let camera = zoomCamera(50_000)
  controller.zoom(-1)
  runFrame(250)
  camera.moveEnd.fire()
  assert.equal(viewer.lastView, undefined)
  camera = zoomCamera(300_000, 40)
  camera.pickEllipsoid = () => new Vector(6378137, 0, 0)
  controller.zoom(-1)
  runFrame(500)
  camera.moveEnd.fire()
  assert.equal(viewer.lastView, undefined, 'the upper third already shows Earth')
  camera = zoomCamera(20_000_000, 25)
  camera.pickEllipsoid = () => undefined
  controller.setMode(true)
  controller.zoom(-1)
  runFrame(516)
  camera.moveEnd.fire()
  assert.equal(viewer.lastView, undefined)
  controller.setMode(false)
  controller.zoom(-1)
  runFrame(532)
  assert.ok(viewer.lastView.orientation.direction)
  viewer.canvasEvents.get('wheel')({ deltaY: -120 })
  const lastFramedView = viewer.lastView
  const interruptedHeight = camera.positionCartographic.height
  runFrame(548)
  assert.equal(viewer.lastView, lastFramedView)
  assert.equal(camera.positionCartographic.height, interruptedHeight)
  controller.zoom(-1)
  controller.setCamera({ longitude: 113, latitude: 23, height: 20_000_000, heading: 0, pitch: -0.2, roll: 0, scene_mode: '3d' })
  const restored = viewer.lastView
  runFrame(564)
  camera.moveEnd.fire()
  assert.equal(viewer.lastView, restored)
  controller.zoom(-1)
  viewer.canvasEvents.get('pointerdown')()
  runFrame(580)
  camera.moveEnd.fire()
  assert.equal(viewer.lastView, restored)
  controller.destroy()
  assert.equal(viewer.canvasEvents.has('wheel'), false)
})

test('opening a saved camera cancels the previous region flight', () => {
  const { controller } = setup()
  controller.goToRegion({ latitude: 32, longitude: 103, range: 9000000, pitch: -90 })
  assert.ok(viewer.lastFlight)
  assert.equal(controller.setCamera({ longitude: 113, latitude: 23, height: 3200, heading: 0, pitch: -1, roll: 0, scene_mode: '3d' }), true)
  assert.equal(viewer.lastFlight, undefined)
})

test('display-region flights use an eased arc and settle only at the exact saved pose', () => {
  const events = []
  const { controller } = setup('geojson', undefined, (value, settled) => events.push({ value, settled }), {
    onCameraMove: () => events.push('moving'),
  })
  const from = controller.getCamera()
  const far = { ...from, longitude: 114.2, latitude: 22.3, height: 2100, heading: 0.9, pitch: -0.7, roll: 0.12 }
  assert.equal(controller.flyToCamera(far), true)
  const { options, mode } = viewer.lastFlight
  assert.equal(mode, 3)
  assert.equal(options.duration, 1.8)
  assert.ok(options.maximumHeight > far.height)
  assert.equal(options.easingFunction, EasingFunction.CUBIC_IN_OUT)
  assert.deepEqual(options.destination, { longitude: far.longitude, latitude: far.latitude, height: far.height })
  assert.deepEqual(options.orientation, { heading: far.heading, pitch: far.pitch, roll: far.roll })
  viewer.scene.morphComplete.fire()
  viewer.camera.moveEnd.fire()
  assert.equal(events[0], 'moving')
  assert.ok(events.slice(1).every(event => !event.settled))
  viewer.camera.setView(options)
  options.complete()
  assert.deepEqual(events.at(-1), { value: { camera: far, pointer: null, center: null, scale: null }, settled: true })

  const near = { ...far, longitude: 114.2001, scene_mode: '2d' }
  assert.equal(controller.flyToCamera(near), true)
  const flat = viewer.lastFlight
  assert.equal(flat.mode, 2)
  assert.equal(flat.options.duration, 1.1)
  assert.equal(flat.options.maximumHeight, undefined)
  assert.ok(events.slice(events.lastIndexOf('moving') + 1).every(event => !event.settled))
  viewer.camera.setView(flat.options)
  flat.options.complete()
  assert.deepEqual(controller.getCamera(), near)

  controller.flyToCamera({ ...near, latitude: near.latitude + 0.05 })
  assert.equal(viewer.lastFlight.mode, 2, 'a saved 2D view also flies from an existing 2D view')
})

test('the latest display flight wins and map input cancels it without applying the target', t => {
  const events = []
  const { controller } = setup('geojson', undefined, (value, settled) => { if (settled) events.push(value.camera) })
  const from = controller.getCamera()
  controller.flyToCamera({ ...from, longitude: 114 })
  const old = viewer.lastFlight.options
  controller.flyToCamera({ ...from, longitude: 115 })
  old.complete()
  assert.deepEqual(events, [])
  viewer.canvasEvents.get('pointerdown')()
  assert.equal(viewer.lastFlight, undefined)
  assert.deepEqual(events, [from])
  controller.flyToCamera({ ...from, longitude: 116 })
  viewer.canvasEvents.get('wheel')({ deltaY: -100 })
  assert.equal(viewer.lastFlight, undefined)
  assert.deepEqual(controller.getCamera(), from)

  const previous = globalThis.window
  t.after(() => { if (previous === undefined) delete globalThis.window; else globalThis.window = previous })
  globalThis.window = { matchMedia: query => ({ matches: query === '(prefers-reduced-motion: reduce)' }) }
  const flat = { ...from, scene_mode: '2d', longitude: 110, height: 1500 }
  assert.equal(controller.flyToCamera(flat), true)
  assert.equal(viewer.lastFlight, undefined)
  assert.deepEqual(controller.getCamera(), flat)
})

test('automatic weather samples the center ground only at a local scale', () => {
  let moves = 0
  const { controller } = setup('geojson', undefined, undefined, { onCameraMove: () => moves++ })
  let metersPerPixel = 30
  viewer.scene.globe.pick = ({ center: { x, y } }) => {
    assert.equal(y, 300)
    return new Vector(6378137, (x - 400) * metersPerPixel, 0)
  }
  viewer.camera.moveStart.fire()
  assert.equal(moves, 1)
  assert.deepEqual(controller.getWeatherPoint(), { longitude: 0, latitude: 0 })
  assert.deepEqual(controller.getDisplayRegionExtent(), { longitude: 0, latitude: 0, radius_m: 12000 })
  metersPerPixel = 100
  assert.equal(controller.getWeatherPoint(), null)
  viewer.scene.globe.pick = () => undefined
  assert.equal(controller.getWeatherPoint(), null)
  controller.destroy()
  viewer.camera.moveStart.fire()
  assert.equal(moves, 1)
})

test('empty ground clicks query nearby POIs without changing existing object picking', () => {
  const nearby = []
  const { controller, picks } = setup('geojson', undefined, undefined, { onGroundClick: point => nearby.push(point) })
  viewer.camera.pickEllipsoid = () => ({ longitude: 113.4, latitude: 23.1 })
  click({ position: new Cartesian2(200, 200) })
  assert.deepEqual(nearby, [{ longitude: 113.4, latitude: 23.1 }])
  assert.equal(picks.at(-1), null)
  controller.destroy()
})

test('indexed local GeoJSON loads the viewport and preserves server object IDs', async t => {
  const { controller, layer } = setup()
  Object.assign(layer, { id: 'local-poi', name: 'POI', category: 'POI', source: '', asset_id: 'asset', asset_version: '1', object_count: 500000,
    asset_source_kind: 'upload', url: '/data-files/asset/data.geojson' })
  const requests = []
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    requests.push({ url, options })
    if (url.includes('/api/assets/')) return Response.json({ status: 'ready', entry_url: layer.url })
    return Response.json({ type: 'FeatureCollection', features: [{ type: 'Feature', id: 'original-object',
      geometry: { type: 'Point', coordinates: [113, 23] }, properties: { name: '地点' },
      __object: { object_id: 'original-object', feature_index: 45678, asset: { asset_id: 'asset', version: '1' }, weight: 20 } }], truncated: true })
  })
  geoRequest.resolve(new GeoJsonDataSource())
  await controller.load(layer)
  assert.ok(requests.some(request => request.url === '/api/map/viewport'))
  assert.ok(requests.every(request => !request.url.startsWith('/data-files/')))
  assert.equal(geoSource.features[0].id, 'original-object')
  assert.match(layer.loadPhase, /放大/)
  controller.destroy()
})

test('viewport refresh discards stale requests and selected POIs survive display filtering', async t => {
  const { controller, layer } = setup()
  Object.assign(layer, { id: 'poi', name: 'POI', category: 'POI', source: '', asset_id: 'asset', asset_version: '1',
    object_count: 10000, builtin: true, url: '/data-files/asset/data.geojson' })
  const stale = deferred()
  let views = 0
  const response = id => Response.json({ type: 'FeatureCollection', features: [{ type: 'Feature', id,
    geometry: { type: 'Point', coordinates: [113, 23] }, properties: {},
    __object: { object_id: id, feature_index: 40, asset: { asset_id: 'asset', version: '1' }, weight: 0 } }], truncated: false })
  t.mock.method(globalThis, 'fetch', async url => {
    if (url.includes('/api/assets/')) return Response.json({ status: 'ready', entry_url: layer.url })
    views++
    return views === 2 ? stale.promise : response(views === 1 ? 'initial' : 'latest')
  })
  t.mock.method(GeoJsonDataSource, 'load', async data => { geoSource = data; return new GeoJsonDataSource() })
  await controller.load(layer)
  const [initialResource] = viewer.resources
  assert.ok(initialResource)
  controller.showSelectedPoi(layer.id, { object_id: 'initial', coordinates: [113, 23], asset: { asset_id: 'asset', version: '1' }, properties: {} })
  const bounds = { west: 112, south: 22, east: 114, north: 24 }
  viewer.camera.computeViewRectangle = () => bounds
  viewer.camera.moveEnd.fire()
  viewer.scene.morphComplete.fire()
  assert.equal(views, 2, 'a duplicate event must share the in-flight request')
  assert.ok(viewer.resources.has(initialResource), 'keep the previous layer while the next viewport loads')
  bounds.east = 115
  viewer.camera.moveEnd.fire()
  await flush()
  stale.resolve(response('stale'))
  await flush()
  assert.equal(geoSource.features[0].id, 'latest')
  assert.ok(!viewer.resources.has(initialResource), 'replace the previous layer once the new one is ready')
  viewer.camera.moveEnd.fire()
  assert.equal(views, 3, 'a completed viewport stays current')
  assert.ok(viewer.entities.values.some(entity => entity.id === 'selected-poi-initial'))
  controller.highlightObjects(null, [])
  assert.ok(viewer.entities.values.every(entity => entity.id !== 'selected-poi-initial'))
  controller.destroy()
})

test('POI markers avoid overlap across layers using server weights', async t => {
  const { controller, layer } = setup()
  Object.assign(layer, { id: 'low', name: 'POI', category: 'POI', source: '', asset_id: 'asset', asset_version: '1',
    object_count: 10000, builtin: true, url: '/data-files/asset/data.geojson' })
  const other = { ...layer, id: 'high', attached: false }
  viewer.scene.cartesianToCanvasCoordinates = position => position
  const resources = []
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    if (url.includes('/api/assets/')) return Response.json({ status: 'ready', entry_url: layer.url })
    const { layer_id } = JSON.parse(options.body)
    return Response.json({ type: 'FeatureCollection', features: [{ type: 'Feature', id: layer_id,
      geometry: { type: 'Point', coordinates: [113, 23] }, properties: { name: layer_id, amenity: 'cafe' },
      __object: { object_id: layer_id, feature_index: 0, asset: { asset_id: 'asset', version: '1' }, weight: layer_id === 'high' ? 20 : 1 } }], truncated: false })
  })
  t.mock.method(GeoJsonDataSource, 'load', async data => {
    const resource = new GeoJsonDataSource()
    resource.entities.values = data.features.map(feature => Object.assign(new Noop(), { id: feature.id, billboard: {},
      position: { getValue: () => ({ x: 100, y: 100 }) }, properties: { getValue: () => feature.properties } }))
    resources.push(resource)
    return resource
  })
  await controller.load(layer)
  await controller.load(other)
  assert.equal(resources[0].entities.values[0].show, false)
  assert.equal(resources[1].entities.values[0].show, true)
  controller.remove(other)
  controller.appearance(layer)
  assert.equal(resources[0].entities.values[0].show, true)
  controller.destroy()
})

test('merged display roads resolve the clicked original segment and preserve source highlighting', async t => {
  const { controller, layer, picks } = setup()
  Object.assign(layer, { id: 'roads', name: 'Roads', category: '道路', source: '', asset_id: 'asset', asset_version: '1',
    object_count: 2, builtin: true, url: '/data-files/asset/data.geojson' })
  let pickBody
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    if (url.includes('/api/assets/')) return Response.json({ status: 'ready', entry_url: layer.url })
    if (url === '/api/map/road-pick') {
      pickBody = JSON.parse(options.body)
      return Response.json({ object_id: 'part-two', asset: { asset_id: 'asset', version: '1' }, name: 'Road', type: 'line',
        properties: { highway: 'primary' }, geometry: { type: 'LineString', coordinates: [[113.01,23],[113.02,23]] } })
    }
    assert.ok(JSON.parse(options.body).meters_per_pixel > 0)
    return Response.json({ type: 'FeatureCollection', features: [{ type: 'Feature', id: 'part-one',
      geometry: { type: 'LineString', coordinates: [[113,23],[113.02,23]] }, properties: { highway: 'primary' },
      __object: { object_id: 'part-one', feature_index: 0, asset: { asset_id: 'asset', version: '1' }, weight: 0, source_object_ids: ['part-one','part-two'] },
      __display: { road_class: 'primary', road_rank: 0 } }], truncated: false })
  })
  const entity = Object.assign(new Noop(), { id: 'part-one', polyline: {}, properties: { getValue: () => ({ highway: 'primary' }) } })
  const data = new GeoJsonDataSource()
  data.entities.values = [entity]; data.entities.contains = candidate => candidate === entity
  geoRequest.resolve(data)
  await controller.load(layer)
  viewer.camera.pickEllipsoid = () => ({ longitude: 113.019, latitude: 23 })
  viewer.scene.pick = () => ({ id: entity })
  click({ position: new Cartesian2(400,300) })
  await flush()
  assert.deepEqual(pickBody.object_ids, ['part-one','part-two'])
  assert.equal(picks.at(-1).objectId, 'part-two')
  assert.equal(entity.polyline.width.getValue(), 6)
  controller.destroy()
})

test('tiles sample the model origin by default without blocking the initial load', async () => {
  basemapTerrain = worldTerrain
  const { controller, layer } = setup('3dtiles')
  layer.tiles_height_offset_m = 2
  const gate = deferred()
  sampleTilesHeight = () => gate.promise
  const tile = new Cesium3DTileset()
  tile.root = { transform: RootMatrix.fromTranslation(Vector.fromDegrees(113.366746, 23.043612, 16)) }
  tileRequest.resolve(tile)
  await controller.load(layer)
  assert.equal(tile.modelMatrix.height, 7)
  assert.ok(Math.abs(layer.tilesModelOrigin.longitude - 113.366746) < 1e-8)
  assert.ok(Math.abs(tilesSamples[0].latitude - 23.043612) < 1e-8)
  assert.ok(Math.abs(layer.tilesModelOrigin.height - 16) < 1e-6)
  gate.resolve(32)
  await flush()
  assert.ok(Math.abs(tile.modelMatrix.height - 23) < 1e-6)
  await controller.setTerrain(false)
  assert.ok(Math.abs(tile.modelMatrix.height - (-9)) < 1e-6)
  await controller.setTerrain(true)
  assert.ok(Math.abs(tile.modelMatrix.height - 23) < 1e-6)
  assert.equal(tilesSamples.length, 1)
  const anchor = { longitude: 113.4, latitude: 23.1, height: 20 }
  await controller.setTilesPlacement(layer, { tiles_height_offset_m: 2, tiles_ground_anchor: anchor })
  assert.equal(tilesSamples[1].longitude, 113.4)
  assert.equal(tile.modelMatrix.height, 19)
  await controller.setTilesPlacement(layer, { tiles_height_offset_m: 2, tiles_ground_anchor: anchor, tiles_align_to_terrain: false })
  assert.equal(tile.modelMatrix.height, 7)
  assert.equal(tilesSamples.length, 2)
  controller.destroy()
})

test('tiles calibration previews the same rigid matrix it returns for publication and restores the baseline', async () => {
  const { controller, layer } = setup('3dtiles', undefined, undefined, { terrain: false })
  layer.tiles_align_to_terrain = false
  const tile = new Cesium3DTileset()
  const point = Vector.fromDegrees(113.37, 23.04, 35)
  const frame = Transforms.eastNorthUpToFixedFrame(point)
  tile.root = { transform: RootMatrix.fromTranslation(point) }
  tile.boundingSphere.center = point
  tile.modelMatrix = RootMatrix.fromTranslation(new Vector(2, 3, 5))
  const baseline = RootMatrix.clone(tile.modelMatrix)
  tileRequest.resolve(tile)
  await controller.load(layer)
  const moved = [], invalidations = [], messages = []
  const options = { moved: (...value) => moved.push(value), invalidated: () => invalidations.push(true), notice: value => messages.push(value) }
  assert.equal(controller.beginTilesCalibration(layer, options), true)
  const handle = viewer.entities.values.at(-1)
  const offsets = { east: 10, north: 20, up: 4, yaw: 35, pitch: 11, roll: -9 }
  const serialized = controller.updateTilesCalibration(offsets)
  assert.deepEqual(serialized, RootMatrix.pack(tile.modelMatrix, []))
  const adjustedPivot = RootMatrix.multiplyByPoint(tile.modelMatrix, point, new Vector())
  const placed = RootMatrix.multiplyByPoint(baseline, point, new Vector())
  const applied = Vector.subtract(adjustedPivot, placed, new Vector())
  const expected = RootMatrix.multiplyByPointAsVector(frame, new Vector(10, 20, 4), new Vector())
  assert.ok(Vector.distance(applied, expected) < 0.001)
  assert.equal(controller.updateTilesCalibration({ ...offsets, up: NaN }), null)
  viewer.scene.pick = () => ({ id: handle })
  const dragFrame = Transforms.eastNorthUpToFixedFrame(placed)
  const normal = RootMatrix.multiplyByPointAsVector(dragFrame, Vector.UNIT_Z, new Vector())
  const at = (x, y, h) => RootMatrix.multiplyByPoint(dragFrame, new Vector(x, y, h), new Vector())
  viewer.camera.getPickRay = ({ x, y }) => new Ray(at(x, y, 100), Vector.negate(normal, new Vector()))
  down({ position: { x: 10, y: 20 } })
  assert.equal(viewer.scene.screenSpaceCameraController.enableInputs, false)
  move({ endPosition: { x: 25, y: 17 } })
  assert.ok(Math.abs(moved[0][0] - 25) < 1e-5 && Math.abs(moved[0][1] - 17) < 1e-5)
  viewer.canvasEvents.get('pointercancel')()
  assert.equal(viewer.scene.screenSpaceCameraController.enableInputs, true)
  controller.endTilesCalibration()
  assert.deepEqual(tile.modelMatrix, baseline)
  assert.ok(!viewer.entities.values.includes(handle))
  assert.equal(controller.beginTilesCalibration(layer, options), true)
  controller.remove(layer)
  assert.deepEqual(invalidations, [true])
  assert.deepEqual(messages, [])
  controller.destroy()
})

test('tiles calibration samples the moved anchor and keeps the same relative height on flat ground', async () => {
  basemapTerrain = worldTerrain
  wgs84TilesNormals = true
  const { controller, layer } = setup('3dtiles')
  const gate = deferred()
  sampleTilesHeight = () => gate.promise
  const tile = new Cesium3DTileset()
  const location = Vector.fromDegrees(113.37, 23.04, 16)
  tile.root = { transform: RootMatrix.fromTranslation(location) }
  tile.boundingSphere.center = location
  tile.modelMatrix = RootMatrix.clone(RootMatrix.IDENTITY)
  tileRequest.resolve(tile)
  await controller.load(layer)
  const notices = []
  const options = { moved() {}, invalidated() {}, notice: message => notices.push(message) }
  assert.equal(controller.beginTilesCalibration(layer, options), false)
  assert.match(notices[0], /等待/)
  gate.resolve(32)
  await flush()
  const baseline = RootMatrix.clone(tile.modelMatrix)
  assert.equal(controller.beginTilesCalibration(layer, options), true)
  assert.deepEqual(controller.updateTilesCalibration({ east: 0, north: 0, up: 0, yaw: 0, pitch: 0, roll: 0 }),
    RootMatrix.pack(baseline, []))
  sampleTilesHeight = async () => { throw new Error('offline') }
  controller.updateTilesCalibration({ east: 100, north: 0, up: 8, yaw: 0, pitch: 0, roll: 0 })
  const preview = RootMatrix.clone(tile.modelMatrix)
  await assert.rejects(controller.prepareTilesCalibration(), /地形/)
  assert.deepEqual(tile.modelMatrix, preview)
  sampleTilesHeight = async () => 43
  const saved = await controller.prepareTilesCalibration()
  assert.ok(saved.terrain_anchor.longitude > 113.37)
  assert.equal(saved.terrain_anchor.height, 43)
  const actual = RootMatrix.multiplyByPoint(RootMatrix.fromArray(saved.matrix), location, new Vector())
  assert.ok(Math.abs(Wgs84Cartographic.fromCartesian(actual).height - 51) < 0.01)
  await controller.setTerrain(false)
  assert.deepEqual(tile.modelMatrix, preview)
  controller.endTilesCalibration()
  assert.notDeepEqual(tile.modelMatrix, baseline)
  assert.equal(controller.beginTilesCalibration(layer, options), true)
  controller.updateTilesCalibration({ east: 100, north: 0, up: 8, yaw: 0, pitch: 0, roll: 0 })
  const fromFlat = await controller.prepareTilesCalibration()
  const bakedFromFlat = RootMatrix.multiplyByPoint(RootMatrix.fromArray(fromFlat.matrix), location, new Vector())
  assert.ok(Vector.distance(actual, bakedFromFlat) < 0.01)
  controller.endTilesCalibration()

  layer.tiles_calibrated = true
  layer.tiles_terrain_anchor = saved.terrain_anchor
  layer.tiles_revision = 4
  layer.asset_source_kind = 'upload'
  tileRequest = deferred()
  const baked = new Cesium3DTileset()
  baked.root = tile.root
  baked.modelMatrix = RootMatrix.clone(RootMatrix.IDENTITY)
  tileRequest.resolve(baked)
  await controller.load(layer)
  assert.equal(tileSource.queryParameters.revision, 4)
  assert.equal(tileSource.getDerivedResource({ url: 'sub/tileset.json' }).queryParameters.revision, 4)
  const flat = RootMatrix.multiplyByPoint(baked.modelMatrix, actual, new Vector())
  assert.ok(Math.abs(Wgs84Cartographic.fromCartesian(flat).height - 8) < 0.01)
  await controller.setTerrain(true)
  assert.deepEqual(baked.modelMatrix, RootMatrix.IDENTITY)
  controller.destroy()
})

for (const terrain of [true, false]) test(`a tileset without a georeferenced root saves yaw-only preview with terrain ${terrain}`, async () => {
  basemapTerrain = worldTerrain
  wgs84TilesNormals = true
  const { controller, layer } = setup('3dtiles', undefined, undefined, { terrain })
  const tile = new Cesium3DTileset()
  const center = Vector.fromDegrees(113.37, 23.04, 75)
  tile.root = { transform: RootMatrix.IDENTITY }
  tile.boundingSphere.center = center
  tile.modelMatrix = RootMatrix.clone(RootMatrix.IDENTITY)
  tileRequest.resolve(tile)
  await controller.load(layer)
  assert.equal(controller.beginTilesCalibration(layer, { moved() {}, invalidated() {}, notice() {} }), true)
  const preview = controller.updateTilesCalibration({ east: 0, north: 0, up: 0, yaw: 6, pitch: 0, roll: 0 })
  const saved = await controller.prepareTilesCalibration()
  assert.ok(Math.abs(saved.terrain_anchor.longitude - 113.37) < 1e-6)
  assert.equal(saved.terrain_anchor.height, 32)
  if (terrain) assert.deepEqual(saved.matrix, preview)
  else {
    const point = RootMatrix.multiplyByPoint(RootMatrix.fromArray(saved.matrix), center, new Vector())
    assert.ok(Math.abs(Wgs84Cartographic.fromCartesian(point).height - 107) < 0.01)
  }
  controller.destroy()
})

test('a tileset without a georeferenced root can supply a separate ground point', async () => {
  basemapTerrain = worldTerrain
  wgs84TilesNormals = true
  const { controller, layer } = setup('3dtiles', undefined, undefined, { terrain: false })
  const tile = new Cesium3DTileset()
  const ground = Vector.fromDegrees(113.375, 23.05, 5)
  tile.root = { transform: RootMatrix.IDENTITY }
  tile.boundingSphere.center = Vector.fromDegrees(113.37, 23.04, 75)
  tile.modelMatrix = RootMatrix.clone(RootMatrix.IDENTITY)
  tileRequest.resolve(tile)
  await controller.load(layer)
  controller.beginTilesCalibration(layer, { moved() {}, invalidated() {}, notice() {} })
  controller.updateTilesCalibration({ east: 10, north: 20, up: 6, yaw: 0, pitch: 0, roll: 0 })
  const previewGround = RootMatrix.multiplyByPoint(tile.modelMatrix, ground, new Vector())
  controller.pickTilesCalibrationPivot('ground')
  viewer.scene.pickPositionSupported = true
  viewer.scene.pick = () => ({ primitive: tile })
  viewer.scene.pickPosition = () => previewGround
  click({ position: { x: 10, y: 11 } })
  const saved = await controller.prepareTilesCalibration()
  assert.ok(saved.terrain_anchor.longitude > 113.375)
  const point = RootMatrix.multiplyByPoint(RootMatrix.fromArray(saved.matrix), ground, new Vector())
  assert.ok(Math.abs(Wgs84Cartographic.fromCartesian(point).height - 38) < 0.01)
  controller.destroy()
})

for (const aligned of [false, true]) test(`calibration preserves relative height or honors the newly picked ground point (aligned=${aligned})`, async () => {
  basemapTerrain = worldTerrain
  wgs84TilesNormals = true
  sampleTilesHeight = async point => point.longitude > 113.371 ? 500 : 30
  const { controller, layer } = setup('3dtiles')
  const tile = new Cesium3DTileset()
  const center = Vector.fromDegrees(113.37, 23.04, 75)
  const base = Vector.fromDegrees(113.37, 23.04, 30)
  tile.root = { transform: aligned ? RootMatrix.fromTranslation(base) : RootMatrix.IDENTITY }
  tile.boundingSphere.center = center
  tile.modelMatrix = RootMatrix.clone(RootMatrix.IDENTITY)
  tileRequest.resolve(tile)
  await controller.load(layer)
  await flush()
  assert.equal(controller.beginTilesCalibration(layer, { moved() {}, invalidated() {}, notice() {} }), true)
  const zero = { east: 0, north: 0, up: 0, yaw: 0, pitch: 0, roll: 0 }
  controller.updateTilesCalibration({ ...zero, yaw: 360 })
  assert.equal(controller.hasTilesCalibrationChanges(), false)
  controller.updateTilesCalibration(zero)
  if (aligned) {
    controller.pickTilesCalibrationPivot('ground')
    viewer.scene.pickPositionSupported = true
    viewer.scene.pick = () => ({ primitive: tile })
    viewer.scene.pickPosition = () => base
    click({ position: { x: 10, y: 11 } })
    assert.equal(controller.hasTilesCalibrationChanges(), false)
    controller.pickTilesCalibrationPivot('ground')
    viewer.scene.pickPosition = () => center
    click({ position: { x: 10, y: 11 } })
    assert.equal(controller.hasTilesCalibrationChanges(), true)
  }
  controller.updateTilesCalibration({ ...zero, east: 200, up: 6 })
  const saved = await controller.prepareTilesCalibration()
  assert.equal(saved.terrain_anchor.height, 500)
  const point = RootMatrix.multiplyByPoint(RootMatrix.fromArray(saved.matrix), center, new Vector())
  assert.ok(Math.abs(Wgs84Cartographic.fromCartesian(point).height - (aligned ? 506 : 551)) < 0.02)
  controller.destroy()
})

test('flat deployment still saves yaw-only calibration with a zero terrain reference', async () => {
  basemapTerrain = undefined
  wgs84TilesNormals = true
  const { controller, layer } = setup('3dtiles')
  const tile = new Cesium3DTileset()
  tile.root = { transform: RootMatrix.IDENTITY }
  tile.boundingSphere.center = Vector.fromDegrees(113.37, 23.04, 75)
  tile.modelMatrix = RootMatrix.clone(RootMatrix.IDENTITY)
  tileRequest.resolve(tile)
  await controller.load(layer)
  assert.equal(controller.beginTilesCalibration(layer, { moved() {}, invalidated() {}, notice() {} }), true)
  const preview = controller.updateTilesCalibration({ east: 0, north: 0, up: 0, yaw: 6, pitch: 0, roll: 0 })
  assert.deepEqual((await controller.prepareTilesCalibration()).matrix, preview)
  assert.equal((await controller.prepareTilesCalibration()).terrain_anchor.height, 0)
  controller.destroy()
})

test('a calibration pivot must be picked on the edited model, even when its opacity is reduced', async () => {
  const { controller, layer } = setup('3dtiles', undefined, undefined, { terrain: false })
  layer.tiles_align_to_terrain = false
  const tile = new Cesium3DTileset()
  const origin = Vector.fromDegrees(113.37, 23.04, 35)
  const picked = Vector.fromDegrees(113.375, 23.05, 41)
  tile.root = { transform: RootMatrix.fromTranslation(origin) }
  tile.boundingSphere.center = origin
  tile.modelMatrix = RootMatrix.clone(RootMatrix.IDENTITY)
  tileRequest.resolve(tile)
  await controller.load(layer)
  const notices = []
  controller.beginTilesCalibration(layer, { moved() {}, invalidated() {}, notice: message => notices.push(message) })
  controller.pickTilesCalibrationPivot()
  viewer.scene.pickPositionSupported = true
  viewer.scene.pickTranslucentDepth = false
  viewer.scene.pick = () => ({ primitive: {} })
  viewer.scene.pickPosition = () => {
    assert.equal(viewer.scene.pickTranslucentDepth, true)
    return picked
  }
  click({ position: { x: 10, y: 11 } })
  assert.match(notices.at(-1), /未拾取/)
  viewer.scene.pick = () => ({ primitive: tile })
  click({ position: { x: 10, y: 11 } })
  assert.equal(notices.at(-1), '')
  assert.equal(viewer.scene.pickTranslucentDepth, false)
  const adjustment = controller.updateTilesCalibration({ east: 0, north: 0, up: 0, yaw: 41, pitch: -8, roll: 5 })
  assert.ok(Vector.distance(RootMatrix.multiplyByPoint(RootMatrix.fromArray(adjustment), picked, new Vector()), picked) < 1e-5)
  controller.destroy()
})

test('tiles describe missing origins and missing terrain while preserving the offset', async () => {
  const { controller, layer } = setup('3dtiles')
  layer.tiles_height_offset_m = -3
  const tile = new Cesium3DTileset()
  tile.root = { transform: RootMatrix.IDENTITY }
  tileRequest.resolve(tile)
  await controller.load(layer)
  assert.equal(tile.modelMatrix.height, 2)
  assert.equal(layer.tilesModelOrigin, null)
  assert.match(layer.tilesTerrainNotice, /模型原点/)
  tileRequest = deferred()
  const next = new Cesium3DTileset()
  next.root = { transform: RootMatrix.fromTranslation(Vector.fromDegrees(113.570902, 23.310314, 55)) }
  tileRequest.resolve(next)
  await controller.load(layer)
  await flush()
  assert.match(layer.tilesTerrainNotice, /地形服务不可用/)
  assert.equal(next.modelMatrix.height, 2)
  assert.equal(tilesSamples.length, 0)
  controller.destroy()
})

test('tiles use the original WGS84 height from the campus manifests and GridMaster matrix', async () => {
  const cases = [
    ['university-town', [113.366746, 23.043612, 16]],
    ['huangpu', [113.570902, 23.310314, 55]],
    [null, [94.3790795643, 29.6267108305, 2962.4180433]],
  ]
  for (const [campus, [longitude, latitude, height]] of cases) {
    const { controller, layer } = setup('3dtiles')
    const tile = new Cesium3DTileset()
    const transform = campus
      ? RootMatrix.fromArray(JSON.parse(await readFile(new URL(`../public/samples/${campus}/buildings/tileset.json`, import.meta.url), 'utf8')).root.transform)
      : RootMatrix.fromTranslation(new Vector(-423877.3019, 5535198.0823, 3135935.9247))
    tile.root = { transform }
    tileRequest.resolve(tile)
    await controller.load(layer)
    assert.ok(Math.abs(layer.tilesModelOrigin.longitude - longitude) < 1e-8)
    assert.ok(Math.abs(layer.tilesModelOrigin.latitude - latitude) < 1e-8)
    assert.ok(Math.abs(layer.tilesModelOrigin.height - height) < 1e-5)
    controller.destroy()
  }
})

test('manual tile anchors use the displayed surface and reuse the terrain sample', async () => {
  basemapTerrain = worldTerrain
  const { controller, layer } = setup('3dtiles', undefined, undefined, { terrain: false })
  const tile = new Cesium3DTileset()
  tileRequest.resolve(tile)
  await controller.load(layer)
  assert.equal(tile.modelMatrix.height, 5)
  await controller.setTilesPlacement(layer, { tiles_height_offset_m: 10, tiles_ground_anchor: null })
  assert.equal(tile.modelMatrix.height, 15)
  await controller.setTilesPlacement(layer, { tiles_height_offset_m: -6, tiles_ground_anchor: null })
  assert.equal(tile.modelMatrix.height, -1)
  const anchor = { longitude: 113.4, latitude: 23.1, height: 20 }
  await controller.setTilesPlacement(layer, { tiles_height_offset_m: -6, tiles_ground_anchor: anchor })
  assert.equal(tile.modelMatrix.height, -21)
  assert.equal(viewer.terrainProvider, flatTerrain)
  assert.deepEqual(tilesSamples, [])
  await Promise.all([controller.setTerrain(true), controller.setTerrain(false), controller.setTerrain(true)])
  assert.equal(viewer.terrainProvider, worldTerrain)
  assert.equal(tile.modelMatrix.height, 11)
  assert.deepEqual(tilesSamples, [{ terrain: worldTerrain, longitude: 113.4, latitude: 23.1 }])
  controller.remove(layer)
  tileRequest = deferred()
  const another = new Cesium3DTileset()
  tileRequest.resolve(another)
  await controller.load(layer)
  await flush()
  assert.equal(another.modelMatrix.height, 11)
  assert.equal(tilesSamples.length, 1)
  controller.destroy()
})

test('disabling terrain moves lz down 2983 metres immediately and ignores a late terrain sample', async () => {
  const provider = deferred()
  basemapTerrain = provider.promise
  const { controller, layer } = setup('3dtiles')
  layer.tiles_height_offset_m = -3
  const tile = new Cesium3DTileset()
  const original = tile.modelMatrix.height
  tile.root = { transform: RootMatrix.fromTranslation(Vector.fromDegrees(94.3790795643, 29.6267108305, 2980)) }
  tileRequest.resolve(tile)
  await controller.load(layer)
  assert.equal(tile.modelMatrix.height, original - 3)
  const firstDisable = controller.setTerrain(false)
  assert.ok(Math.abs(tile.modelMatrix.height - original + 2983) < 1e-5)
  provider.resolve(worldTerrain)
  await firstDisable
  await flush()
  assert.deepEqual(tilesSamples, [])

  const sample = deferred()
  sampleTilesHeight = () => sample.promise
  const enabling = controller.setTerrain(true)
  await flush()
  assert.equal(tilesSamples.length, 1)
  assert.ok(Math.abs(tile.modelMatrix.height - original + 2983) < 1e-5)
  await controller.setTerrain(false)
  sample.resolve(3010)
  await enabling
  assert.ok(Math.abs(tile.modelMatrix.height - original + 2983) < 1e-5)
  await controller.setTerrain(true)
  assert.ok(Math.abs(tile.modelMatrix.height - original - 27) < 1e-5)
  assert.equal(tilesSamples.length, 1)
  controller.destroy()
})

test('tiles retain the last effective position on failure and ignore superseded samples', async () => {
  basemapTerrain = worldTerrain
  const { controller, layer, notices } = setup('3dtiles')
  const tile = new Cesium3DTileset()
  const placement = (longitude, offset) => ({
    tiles_height_offset_m: offset, tiles_ground_anchor: { longitude, latitude: 23, height: 20 },
  })
  sampleTilesHeight = async () => { throw new Error('offline') }
  Object.assign(layer, placement(113, 2))
  tileRequest.resolve(tile)
  await controller.load(layer)
  await flush()
  assert.equal(tile.modelMatrix.height, 7)
  assert.match(notices.at(-1), /地形采样失败/)
  await controller.setTerrain(false)
  assert.equal(tile.modelMatrix.height, -13)
  await controller.setTerrain(true)
  assert.equal(tile.modelMatrix.height, -13)
  assert.match(notices.at(-1), /已保留上次校正高度/)
  sampleTilesHeight = async () => 30
  await controller.setTerrain(false)
  await controller.setTerrain(true)
  assert.equal(tile.modelMatrix.height, 17)
  sampleTilesHeight = async () => { throw new Error('offline') }
  await controller.setTilesPlacement(layer, placement(114, 4))
  assert.equal(tile.modelMatrix.height, 17)
  const slow = deferred()
  sampleTilesHeight = ({ longitude }) => longitude === 114 ? slow.promise : Promise.resolve(44)
  const superseded = controller.setTilesPlacement(layer, placement(114, 4))
  await controller.setTilesPlacement(layer, placement(115, -2))
  slow.resolve(60)
  await superseded
  assert.equal(tile.modelMatrix.height, 27)
  controller.destroy()
})

test('tiles remain available at distance and respect manual visibility', async () => {
  const { controller, layer } = setup('3dtiles')
  const resource = new Cesium3DTileset()
  viewer.camera.positionWC.z = 3000
  tileRequest.resolve(resource)
  await controller.load(layer)
  assert.equal(resource.show, true, 'distance must not prevent the model from loading')
  layer.visible = false
  controller.appearance(layer)
  assert.equal(resource.show, false)
  layer.visible = true
  controller.appearance(layer)
  assert.equal(resource.show, true, 'manually showing the model works at any distance')
  controller.remove(layer)
  assert.equal(resource.destroyed, true)
  controller.destroy()
})

test('time updates reuse dynamic entities, preserve zero, hide missing and keep opacity/highlighting coherent', async t => {
  const { controller, layer } = setup()
  const objectId = '2f3982d2-41e0-519a-ad92-23346a334ed2'
  Object.assign(layer, { id: 'dynamic', static: false, source: '', asset_id: 'asset-one', asset_version: '1.0.0', object_count: 1 })
  const data = { type: 'FeatureCollection', features: [{ type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: [113, 23] } }] }
  t.mock.method(globalThis, 'fetch', async url => new Response(JSON.stringify(String(url).includes('/versions/') ? { status: 'ready', entry_url: '/pinned' } : data)))
  const source = new GeoJsonDataSource()
  const entity = Object.assign(new Noop(), { id: objectId, point: {} })
  source.entities.values = [entity]
  geoRequest.resolve(source)
  await controller.load(layer)
  assert.equal(entity.show, false, 'pending values hide the static sample value')
  const frame = value => ({ layer_id: layer.id, asset: { asset_id: 'asset-one', version: '1.0.0' }, time: '2026-10-25T00:00:00Z', resolution: 'hour', unit: 'cm',
    items: [{ object_id: objectId, geometry: value === null ? null : { type: 'Point', coordinates: [113, 23] }, value, missing: value === null }] })
  controller.showTemporal(layer, frame(0))
  assert.equal(entity.show, true)
  await controller.focusObject(layer.id, { object_id: objectId, type: 'point', display_kind: 'point', coordinates: [113, 23],
    asset: { asset_id: 'asset-one', version: '1.0.0' }, properties: {} })
  assert.deepEqual(viewer.lastResourceFlight?.resource, [entity], 'temporal points retain entity-based camera focus')
  assert.equal(viewer.entities.values.length, 0, 'temporal data keeps its own marker and missing-value rules')
  controller.highlightObjects(layer.id, [objectId], objectId)
  controller.showTemporal(layer, frame(null))
  assert.equal(entity.show, false, 'highlight does not turn missing into a value')
  controller.highlightObjects(null, [])
  controller.showTemporal(layer, frame(20))
  layer.opacity = 0.4
  controller.appearance(layer)
  assert.equal(entity.show, true)
  assert.equal(entity.billboard.color.value.alpha, 0.4)
  assert.equal(source.entities.values[0], entity)
  assert.equal(viewer.resources.size, 1)
  controller.showTemporal(layer, null)
  assert.equal(entity.show, false)
  controller.destroy()
})

test('navigation publishes the completed scene mode and skips intermediate morph cameras', () => {
  const readings = []
  const { controller } = setup('geojson', () => {}, value => readings.push(value))
  const count = readings.length
  viewer.scene.mode = 0
  viewer.camera.changed.fire()
  viewer.camera.moveEnd.fire()
  assert.equal(readings.length, count)
  viewer.scene.mode = 2
  viewer.scene.morphComplete.fire()
  assert.equal(readings.at(-1).camera.scene_mode, '2d')
  controller.destroy()
})

test('point picking prioritizes terrain, adds a marker and returns WGS84 coordinates once', () => {
  const { controller, picks } = setup()
  const points = []
  viewer.scene.globe.pick = () => ({ longitude: 113.315959, latitude: 23.121995 })
  viewer.camera.pickEllipsoid = () => { throw new Error('terrain should take precedence') }
  controller.beginPointPicking((point) => points.push(point))
  click({ position: new Cartesian2(100, 200) })
  assert.deepEqual(points, [{ longitude: 113.315959, latitude: 23.121995 }])
  assert.equal(viewer.entities.values.length, 1)
  assert.deepEqual(viewer.entities.values[0].position, {
    longitude: 113.315959, latitude: 23.121995, height: 0,
  })
  assert.deepEqual(picks, [null])
  click({ position: new Cartesian2(100, 200) })
  assert.equal(points.length, 1)
  assert.deepEqual(picks, [null, null])
  controller.destroy()
})

test('simulation overlay uses result edges, maps road and cross picks to the formal ID, and cleans old entities', () => {
  const { controller, picks } = setup()
  const network = { nodes: [{ id: 'S', coordinates: [113, 23] }, { id: 'T', coordinates: [114, 23] }],
    edges: [{ id: 'S-T', source: 'S', target: 'T' }] }
  const selected = []
  controller.showSimulation(network, ['S-T'], {
    baseline: { reachable: true, path: ['S', 'T'] }, blocked: { reachable: false, path: [] },
  }, id => selected.push(id))
  const route = viewer.entities.values.find(entity => entity.properties?.simulation_role === 'baseline')
  assert.deepEqual(route.polyline.positions.map(position => [position.longitude, position.latitude]), [[113, 23], [114, 23]])
  const cross = viewer.entities.values.find(entity => entity.properties?.simulation_role === 'blocked_edge')
  assert.equal(cross.label.text, '×')
  viewer.scene.pick = () => ({ id: cross })
  click({ position: new Cartesian2(20, 30) })
  assert.deepEqual(selected, ['S-T'])
  assert.deepEqual(picks, [])
  const previous = [...viewer.entities.values]
  controller.showSimulation(network)
  assert.ok(previous.every(entity => !viewer.entities.values.includes(entity)))
  assert.equal(viewer.entities.values.length, 3)
  controller.showSimulation(null)
  assert.equal(viewer.entities.values.length, 0)
  controller.destroy()
})

test('simulation draws each calculated route continuously and only labels important nodes', () => {
  const { controller } = setup()
  const network = { nodes: [{ id: 'S', coordinates: [113, 23] }, { id: 'A', coordinates: [113.01, 23] }, { id: 'T', coordinates: [113.02, 23] }],
    edges: [{ id: 'S-A', source: 'S', target: 'A' }, { id: 'A-T', source: 'A', target: 'T' }] }
  controller.showSimulation(network, [], { baseline: { reachable: true, path: ['S', 'A', 'T'] }, blocked: { reachable: false, path: [] } })
  const paths = viewer.entities.values.filter(entity => entity.properties?.simulation_role === 'baseline')
  assert.equal(paths.length, 1)
  assert.equal(paths[0].polyline.positions.length, 3)
  const names = viewer.entities.values.filter(entity => entity.label?.text).map(entity => entity.label.text)
  assert.deepEqual(names.sort(), ['S', 'T'])
  controller.destroy()
})

test('replay updates two existing map markers and removes them on reset and destroy', () => {
  const { controller, picks } = setup()
  controller.showReplay({ baseline: [113, 23], blocked: [114, 24] })
  assert.equal(viewer.entities.values.length, 2)
  const [baseline, blocked] = viewer.entities.values
  assert.equal(baseline.properties.simulation_role, 'replay_baseline')
  for (let index = 0; index < 100; index++)
    controller.showReplay({ baseline: [113 + index / 100, 23], blocked: [114, 24] })
  assert.equal(viewer.entities.values.length, 2)
  assert.equal(viewer.entities.values[0], baseline)
  assert.deepEqual(baseline.position.getValue(), { longitude: 113.99, latitude: 23, height: 0 })
  viewer.scene.pick = () => ({ id: blocked })
  click({ position: new Cartesian2(20, 30) })
  assert.deepEqual(picks, [], 'a replay marker is not a source object')
  controller.showReplay({ baseline: null, blocked: [114, 24] })
  assert.deepEqual(viewer.entities.values, [blocked])
  controller.destroy()
  assert.equal(viewer.entities.values.length, 0)
})

test('point picking falls back to the ellipsoid and intercepts object selection', () => {
  const { controller, picks } = setup()
  viewer.scene.pick = () => { throw new Error('property picking must be paused') }
  viewer.camera.pickEllipsoid = () => ({ longitude: 114, latitude: 24 })
  let selected
  controller.beginPointPicking((point) => { selected = point })
  click({ position: new Cartesian2(10, 20) })
  assert.deepEqual(selected, { longitude: 114, latitude: 24 })
  assert.deepEqual(picks, [null])
  controller.destroy()
})

test('a sky click keeps point picking active and cancellation restores normal picking', () => {
  const { controller, notices, picks } = setup()
  let count = 0
  controller.beginPointPicking(() => { count++ })
  click({ position: new Cartesian2(10, 20) })
  assert.equal(count, 0)
  assert.match(notices[0], /地面/)
  assert.equal(viewer.entities.values.length, 0)
  viewer.camera.pickEllipsoid = () => ({ longitude: 114, latitude: 24 })
  click({ position: new Cartesian2(10, 20) })
  assert.equal(count, 1)
  assert.equal(viewer.entities.values.length, 1)
  controller.beginPointPicking(() => { count++ })
  assert.equal(viewer.entities.values.length, 0)
  controller.cancelPointPicking()
  const entity = Object.assign(new Noop(), { name: '普通对象' })
  viewer.scene.pick = () => ({ id: entity })
  click({ position: new Cartesian2(10, 20) })
  assert.equal(count, 1)
  assert.equal(picks.at(-1).title, '普通对象')
  controller.destroy()
})

test('point navigation enters 3D with a marker and fixed camera, and region navigation clears it', () => {
  const { controller } = setup()
  viewer.scene.mode = 2
  controller.goToPoint({ longitude: 113, latitude: 23 })
  assert.equal(viewer.scene.mode, 3)
  assert.deepEqual(viewer.lastFlight.sphere.center, { longitude: 113, latitude: 23, height: 0 })
  assert.deepEqual(viewer.lastFlight.options.offset, new HeadingPitchRange(0, -60, 1000))
  assert.equal(viewer.entities.values.length, 1)
  controller.clearPoint()
  assert.equal(viewer.entities.values.length, 0)
  controller.goToPoint({ longitude: 114, latitude: 24 })
  controller.goToRegion({ longitude: 115, latitude: 25, pitch: -90, range: 25000 })
  assert.equal(viewer.entities.values.length, 0)
  controller.destroy()
})

test('destroy cancels point picking and removes its marker', () => {
  const { controller } = setup()
  controller.goToPoint({ longitude: 113, latitude: 23 })
  controller.destroy()
  assert.equal(viewer.entities.values.length, 0)
  controller.beginPointPicking(() => { throw new Error('destroyed controller cannot pick') })
  assert.equal(viewer.entities.values.length, 0)
})

test('ordinary 3D feature picking still reads properties with no bookmark marker', () => {
  const { controller, picks } = setup()
  viewer.scene.pick = () => ({
    getPropertyIds: () => ['name'],
    getProperty: () => '三维楼宇',
  })
  click({ position: new Cartesian2(10, 20) })
  assert.deepEqual(picks, [{
    title: '三维对象', layerName: '3D Tiles', properties: { name: '三维楼宇' },
  }])
  controller.goToPoint({ longitude: 113, latitude: 23 })
  viewer.scene.pick = () => ({ id: viewer.entities.values[0] })
  click({ position: new Cartesian2(10, 20) })
  assert.equal(picks.at(-1), null)
  controller.destroy()
})

test('point markers respect depth instead of rendering through solid buildings', async () => {
  const { controller, layer } = setup()
  const data = new GeoJsonDataSource()
  const entity = { id: 'point', billboard: {} }
  data.entities.values = [entity]
  const loading = controller.load(layer)
  geoRequest.resolve(data)
  await loading
  assert.equal(entity.billboard.disableDepthTestDistance.getValue(), 0)
  assert.equal(entity.billboard.verticalOrigin.getValue(), 0)
  assert.equal(entity.point, undefined)
  layer.opacity = 0.4
  controller.appearance(layer)
  assert.equal(entity.billboard.color.getValue().alpha, 0.4)
  controller.destroy()
})

test('ordinary static points stay hidden and a selected POI has exactly one centered marker', async t => {
  const { controller, layer } = setup()
  t.after(() => controller.destroy())
  Object.assign(layer, { id: 'mixed', asset_id: 'asset', asset_version: '1', source: '' })
  const data = new GeoJsonDataSource()
  const entity = (id, properties) => Object.assign(new Noop(), { id, billboard: {}, position: { getValue: () => ({ x: 100, y: 100 }) },
    properties: { getValue: () => properties } })
  const ordinary = entity('ordinary', { weight: 1000 })
  const poi = entity('place', { name: '咖啡', amenity: 'cafe' })
  data.entities.values = [ordinary, poi]
  viewer.scene.cartesianToCanvasCoordinates = position => position
  t.mock.method(globalThis, 'fetch', async url => Response.json(url.includes('/api/assets/')
    ? { status: 'ready', entry_url: '/pinned' } : { type: 'FeatureCollection', features: [
      { type: 'Feature', id: 'ordinary', geometry: { type: 'Point', coordinates: [113, 23] }, properties: { weight: 1000 } },
      { type: 'Feature', id: 'place', geometry: { type: 'Point', coordinates: [113, 23] }, properties: { name: '咖啡', amenity: 'cafe' } },
    ] }))
  geoRequest.resolve(data)
  await controller.load(layer)
  assert.equal(ordinary.show, false)
  assert.equal(poi.show, true, 'hidden ordinary points cannot consume the POI density cell')
  controller.highlightObjects(layer.id, ['place'], 'place')
  controller.showSelectedPoi(layer.id, { object_id: 'place', display_kind: 'poi', coordinates: [113, 23],
    asset: { asset_id: 'asset', version: '1' }, properties: { amenity: 'cafe' } })
  assert.equal(poi.show, false, 'hide the original glyph while the centered selected marker is shown')
  assert.equal(viewer.entities.values.length, 1)
  controller.showSelectedPoi(null, null)
  assert.equal(viewer.entities.values.length, 0)
  assert.equal(poi.show, true)
  controller.showSelectedPoi(layer.id, { object_id: 'ordinary', display_kind: 'point', coordinates: [113, 23],
    asset: { asset_id: 'asset', version: '1' }, properties: {} })
  assert.equal(viewer.entities.values.length, 1)
  assert.equal(ordinary.show, false)
  layer.visible = false
  controller.appearance(layer)
  assert.equal(viewer.entities.values.length, 0)
  layer.visible = true
  controller.appearance(layer)
  assert.equal(ordinary.show, false)
  assert.equal(poi.show, true)
})

test('tilt orbits the visible ground target and keeps its distance and heading', () => {
  const { controller } = setup()
  const target = { x: 0, y: 0, z: 0 }
  viewer.scene.globe.pick = (ray) => {
    assert.deepEqual(ray.center, new Cartesian2(400, 300))
    return target
  }
  controller.tilt()
  assert.deepEqual(viewer.lastFlight.sphere.center, target)
  assert.equal(viewer.lastFlight.options.offset.range, 100)
  assert.equal(viewer.lastFlight.options.offset.heading, 0.4)
  assert.equal(viewer.lastFlight.options.offset.pitch, -30)
  assert.equal(viewer.lookedUp, undefined)
  viewer.camera.pitch = -30
  controller.tilt()
  assert.equal(viewer.lastFlight.options.offset.pitch, -65)
  controller.destroy()
})

test('tilt falls back to the ellipsoid; a sky-only center keeps the current camera', () => {
  const { controller, notices } = setup()
  viewer.scene.globe.pick = () => undefined
  const target = { x: 0, y: 0, z: 0 }
  viewer.camera.pickEllipsoid = () => target
  controller.tilt()
  assert.deepEqual(viewer.lastFlight.sphere.center, target)
  viewer.lastFlight = undefined
  viewer.camera.pickEllipsoid = () => undefined
  controller.tilt()
  assert.equal(viewer.lastFlight, undefined)
  assert.equal(notices.length, 1)
  controller.destroy()
})

test('removing a pending GeoJSON prevents late attachment', async () => {
  const { controller, layer } = setup()
  const loading = controller.load(layer)
  controller.remove(layer)
  geoRequest.resolve(new GeoJsonDataSource())
  await loading
  assert.equal(viewer.resources.size, 0)
  assert.equal(layer.status, 'idle')
  controller.destroy()
})

test('removing a white model during terrain sampling prevents late attachment', async () => {
  const { controller, layer } = setup()
  terrainGate = deferred()
  const data = new GeoJsonDataSource()
  data.entities.values = [{ polygon: {}, properties: { map_extrude_height_m: new ConstantProperty(9) } }]
  const loading = controller.load(layer)
  geoRequest.resolve(data)
  await terrainStarted.promise
  controller.remove(layer)
  terrainGate.resolve()
  await loading
  assert.equal(viewer.resources.size, 0)
  assert.equal(layer.status, 'idle')
  controller.destroy()
})

test('terrain sampling failure reports a retryable layer error without attaching a model', async () => {
  const { controller, layer } = setup()
  terrainError = new Error('白模地形采样不完整')
  const data = new GeoJsonDataSource()
  data.entities.values = [{ polygon: {}, properties: { map_extrude_height_m: new ConstantProperty(9) } }]
  const loading = controller.load(layer)
  geoRequest.resolve(data)
  await loading
  assert.equal(layer.status, 'error')
  assert.match(layer.error, /地形采样不完整/)
  assert.equal(viewer.resources.size, 0)
  controller.destroy()
})

test('terrain occludes geometry instead of drawing underground faces on top of imagery', () => {
  const { controller } = setup()
  assert.equal(viewer.scene.globe.depthTestAgainstTerrain, true)
  controller.destroy()
})

test('explicit building height extrudes above terrain while ordinary or invalid polygons stay flat', async () => {
  const { controller, layer } = setup()
  const data = new GeoJsonDataSource()
  const entities = [21, undefined, -3, '30', Infinity, 1001].map((height) => ({
    polygon: {},
    properties: { map_extrude_height_m: new ConstantProperty(height) },
  }))
  data.entities.values = entities
  const loading = controller.load(layer)
  geoRequest.resolve(data)
  await loading
  const building = entities[0].polygon
  assert.equal(building.height.getValue(), 33)
  assert.equal(building.extrudedHeight.getValue(), -8.1)
  assert.equal(building.heightReference.getValue(), 0)
  assert.equal(building.extrudedHeightReference.getValue(), 0)
  assert.equal(building.closeTop.getValue(), true)
  assert.equal(building.closeBottom.getValue(), true)
  assert.equal(building.perPositionHeight.getValue(), false)
  for (const entity of entities.slice(1))
    assert.equal(entity.polygon.extrudedHeight, undefined)
  layer.opacity = 0.4
  layer.visible = false
  controller.appearance(layer)
  assert.equal(data.show, false)
  assert.equal(building.height.getValue(), 33)
  assert.equal(building.extrudedHeight.getValue(), -8.1)
  assert.equal(building.material.color.alpha, 0.4)
  assert.equal(entities[1].polygon.material.color.alpha, 0.4 * 0.36)
  controller.destroy()
})

function buildingSource(height = 21) {
  const data = new GeoJsonDataSource()
  data.entities.values = [{ polygon: {}, properties: { map_extrude_height_m: new ConstantProperty(height) } }]
  return { data, polygon: data.entities.values[0].polygon }
}

test('ion world terrain is shown only while the terrain switch is on', async () => {
  basemapTerrain = worldTerrain
  const { controller } = setup('geojson', undefined, undefined, { terrain: false })
  await flush()
  assert.equal(viewer.terrainProvider, flatTerrain)
  await controller.setTerrain(true)
  assert.equal(viewer.terrainProvider, worldTerrain)
  await controller.setTerrain(false)
  assert.equal(viewer.terrainProvider, flatTerrain)
  // Rapid switching settles on the last request.
  await Promise.all([controller.setTerrain(true), controller.setTerrain(false)])
  assert.equal(viewer.terrainProvider, flatTerrain)
  controller.destroy()
  const defaults = setup()
  await flush()
  assert.equal(viewer.terrainProvider, worldTerrain)
  defaults.controller.destroy()
})

test('without ion terrain the switch keeps the ellipsoid and never resamples white models', async () => {
  const { controller, layer } = setup()
  const { data, polygon } = buildingSource()
  const loading = controller.load(layer)
  geoRequest.resolve(data)
  await loading
  assert.deepEqual(terrainSamples, [flatTerrain])
  await controller.setTerrain(false)
  await controller.setTerrain(true)
  assert.equal(viewer.terrainProvider, flatTerrain)
  assert.deepEqual(terrainSamples, [flatTerrain])
  assert.equal(polygon.height.getValue(), 33)
  controller.destroy()
})

test('switching terrain re-places loaded white models and reuses cached samples', async () => {
  basemapTerrain = worldTerrain
  const { controller, layer } = setup()
  const { data, polygon } = buildingSource()
  const loading = controller.load(layer)
  geoRequest.resolve(data)
  await loading
  assert.equal(viewer.terrainProvider, worldTerrain)
  assert.equal(polygon.height.getValue(), 51)
  assert.equal(polygon.extrudedHeight.getValue(), 1.9)
  await controller.setTerrain(false)
  assert.equal(viewer.terrainProvider, flatTerrain)
  assert.equal(polygon.height.getValue(), 33)
  assert.equal(polygon.extrudedHeight.getValue(), -8.1)
  assert.equal(polygon.heightReference.getValue(), 0)
  await controller.setTerrain(true)
  assert.equal(polygon.height.getValue(), 51)
  await controller.setTerrain(false)
  assert.equal(polygon.height.getValue(), 33)
  assert.deepEqual(terrainSamples, [worldTerrain, flatTerrain])
  assert.equal(layer.status, 'ready')
  controller.destroy()
})

test('a terrain switch during white model sampling places the model on the latest terrain', async () => {
  basemapTerrain = worldTerrain
  const { controller, layer } = setup('geojson', undefined, undefined, { terrain: false })
  terrainGate = deferred()
  const { data, polygon } = buildingSource()
  const loading = controller.load(layer)
  geoRequest.resolve(data)
  await terrainStarted.promise
  await controller.setTerrain(true)
  terrainGate.resolve()
  await loading
  assert.deepEqual(terrainSamples, [flatTerrain, worldTerrain])
  assert.equal(polygon.height.getValue(), 51)
  assert.equal(layer.status, 'ready')
  assert.ok(viewer.resources.has(data))
  controller.destroy()
})

test('a terrain switch while the model is being attached is applied after attachment', async () => {
  basemapTerrain = worldTerrain
  const { controller, layer } = setup()
  addGate = deferred()
  const { data, polygon } = buildingSource()
  const loading = controller.load(layer)
  geoRequest.resolve(data)
  // Wait until the model is placed on world terrain and is waiting inside dataSources.add.
  while (!viewer.resources.has(data)) await flush()
  assert.equal(polygon.height.getValue(), 51)
  await controller.setTerrain(false)
  addGate.resolve()
  await loading
  await flush()
  assert.equal(polygon.height.getValue(), 33)
  assert.equal(layer.status, 'ready')
  controller.destroy()
})

test('a failed height update after a terrain switch keeps the model and marks the layer retryable', async () => {
  basemapTerrain = worldTerrain
  const { controller, layer } = setup('geojson', undefined, undefined, { terrain: false })
  const { data, polygon } = buildingSource()
  const loading = controller.load(layer)
  geoRequest.resolve(data)
  await loading
  assert.equal(polygon.height.getValue(), 33)
  terrainError = new Error('地形瓦片请求失败')
  await controller.setTerrain(true)
  assert.equal(layer.status, 'error')
  assert.match(layer.error, /地形切换后白模高度更新失败：地形瓦片请求失败/)
  assert.ok(layer.traceId)
  assert.ok(viewer.resources.has(data))
  assert.equal(polygon.height.getValue(), 33)
  // Failed samples are not cached, so the next switch samples again.
  terrainError = undefined
  await controller.setTerrain(false)
  await controller.setTerrain(true)
  assert.equal(polygon.height.getValue(), 51)
  assert.deepEqual(terrainSamples, [flatTerrain, worldTerrain, worldTerrain])
  controller.remove(layer)
  assert.equal(viewer.resources.size, 0)
  controller.destroy()
})

test('removing during asynchronous collection insertion removes the late resource', async () => {
  const { controller, layer } = setup()
  addGate = deferred()
  const loading = controller.load(layer)
  geoRequest.resolve(new GeoJsonDataSource())
  await Promise.resolve()
  controller.remove(layer)
  addGate.resolve()
  await loading
  assert.equal(viewer.resources.size, 0)
  assert.equal(layer.attached, false)
  controller.destroy()
})

test('reloading discards an older tileset result and destroys it', async () => {
  const { controller, layer } = setup('3dtiles')
  const oldRequest = tileRequest
  const oldLoad = controller.load(layer)
  tileRequest = deferred()
  const newLoad = controller.load(layer)
  const oldTile = new Cesium3DTileset()
  const newTile = new Cesium3DTileset()
  oldRequest.resolve(oldTile)
  tileRequest.resolve(newTile)
  await Promise.all([oldLoad, newLoad])
  assert.equal(oldTile.destroyed, true)
  assert.deepEqual([...viewer.resources], [newTile])
  newTile.initialTilesLoaded.fire()
  assert.equal(layer.status, 'ready')
  controller.destroy()
})

test('destroying the map discards pending loads without adding to a dead viewer', async () => {
  const { controller, layer } = setup('3dtiles')
  const loading = controller.load(layer)
  controller.destroy()
  const tile = new Cesium3DTileset()
  tileRequest.resolve(tile)
  await loading
  assert.equal(tile.destroyed, true)
  assert.equal(viewer.resources.size, 0)
})

test('region navigation uses the selected target and preserves loaded layers', async () => {
  const { controller, layer } = setup()
  const loading = controller.load(layer)
  geoRequest.resolve(new GeoJsonDataSource())
  await loading
  controller.goToRegion({
    id: '440106',
    label: '广东省 · 广州市 · 天河区',
    longitude: 113.33,
    latitude: 23.14,
    range: 25000,
    pitch: -90,
  })
  assert.equal(viewer.lastFlight.sphere.center.longitude, 113.33)
  assert.equal(viewer.lastFlight.sphere.center.latitude, 23.14)
  assert.equal(viewer.lastFlight.options.offset.range, 25000)
  assert.equal(layer.status, 'ready')
  assert.equal(viewer.resources.size, 1)
  controller.destroy()
})

const boundaryData = (id) => ({
  type: 'FeatureCollection',
  features: [
    {
      properties: { adcode: id },
      geometry: {
        type: 'Polygon',
        coordinates: [
          [
            [113, 23],
            [114, 23],
            [114, 24],
            [113, 23],
          ],
        ],
      },
    },
  ],
})
const response = (id) => ({ ok: true, json: async () => boundaryData(id) })
const flush = () => new Promise(setImmediate)

test('inactive map pauses render polling and viewport refresh and resumes without overlapping requests', async t => {
  t.mock.method(GeoJsonDataSource, 'load', async () => new GeoJsonDataSource())
  t.mock.timers.enable({ apis: ['setInterval'] })
  const { controller, layer } = setup()
  t.after(() => controller.destroy())
  Object.assign(layer, { asset_id: 'asset', asset_version: '1', object_count: 0, category: 'POI', url: '/data-files/asset/data.geojson' })
  let polls = 0, views = 0
  const waiting = deferred()
  t.mock.method(globalThis, 'fetch', async url => {
    if (url.includes('/render?')) { polls++; return waiting.promise }
    if (url === '/api/map/viewport') { views++; return Response.json({ type: 'FeatureCollection', features: [] }) }
    return Response.json({ status: 'ready', entry_url: layer.url })
  })
  await controller.load(layer)
  assert.equal(views, 1)
  t.mock.timers.tick(5000)
  assert.equal(polls, 1)
  t.mock.timers.tick(10000)
  assert.equal(polls, 1, 'one render request per layer may be pending')
  controller.setActive(false)
  controller.setRoadMaxLevel(layer, 1)
  waiting.resolve(Response.json({ status: 'succeeded', key: 'ready', url: '/map.pmtiles' }))
  await flush()
  t.mock.timers.tick(10000)
  assert.equal(polls, 1)
  assert.equal(views, 1, 'hidden responses and settings changes do not reload the viewport')
  t.mock.method(globalThis, 'fetch', async url => {
    if (url.includes('/render?')) { polls++; return Response.json(null) }
    if (url === '/api/map/viewport') { views++; return Response.json({ type: 'FeatureCollection', features: [] }) }
    throw Error(url)
  })
  controller.setActive(true)
  controller.setActive(true)
  await flush()
  assert.equal(polls, 2, 'returning immediately queries status once')
  assert.equal(views, 2)
  t.mock.timers.tick(5000)
  await flush()
  assert.equal(polls, 3)
})

test('a map initialized inactive waits until activation before loading its viewport', async t => {
  t.mock.method(GeoJsonDataSource, 'load', async () => new GeoJsonDataSource())
  const { controller, layer } = setup()
  t.after(() => controller.destroy())
  Object.assign(layer, { asset_id: 'asset', asset_version: '1', object_count: 0, category: 'POI', url: '/data-files/asset/data.geojson' })
  let views = 0
  t.mock.method(globalThis, 'fetch', async url => {
    if (url.includes('/render?')) return Response.json(null)
    if (url === '/api/map/viewport') { views++; return Response.json({ type: 'FeatureCollection', features: [] }) }
    return Response.json({ status: 'ready', entry_url: layer.url })
  })
  controller.setActive(false)
  await controller.load(layer)
  assert.equal(views, 0)
  controller.setActive(true)
  await flush()
  assert.equal(views, 1)
})

test('a viewport response arriving while inactive is discarded and activation reloads it', async t => {
  let sources = 0, views = 0
  t.mock.method(GeoJsonDataSource, 'load', async () => { sources++; return new GeoJsonDataSource() })
  const { controller, layer } = setup()
  t.after(() => controller.destroy())
  Object.assign(layer, { asset_id: 'asset', asset_version: '1', object_count: 0, category: 'POI', url: '/data-files/asset/data.geojson' })
  const pending = deferred()
  const data = { type: 'FeatureCollection', features: [] }
  t.mock.method(globalThis, 'fetch', async url => {
    if (url.includes('/render?')) return Response.json(null)
    if (url === '/api/map/viewport') return ++views === 1 ? pending.promise : Response.json(data)
    return Response.json({ status: 'ready', entry_url: layer.url })
  })
  const loading = controller.load(layer)
  await flush()
  controller.setActive(false)
  pending.resolve(Response.json(data))
  await loading
  assert.equal(sources, 0)
  controller.setActive(true)
  await flush()
  assert.equal(views, 2)
  assert.equal(sources, 1)
})

test('switching regions aborts and discards old boundaries while preserving user layers', async (t) => {
  const states = []
  const { controller, layer } = setup('geojson', (state) =>
    states.push(state.status),
  )
  const userLayer = new GeoJsonDataSource()
  const loading = controller.load(layer)
  geoRequest.resolve(userLayer)
  await loading
  geoRequest = deferred()
  const oldFetch = deferred()
  let oldSignal
  t.mock.method(globalThis, 'fetch', (url, { signal }) => {
    if (url.includes('440000')) {
      oldSignal = signal
      return oldFetch.promise
    }
    return Promise.resolve(response('440106'))
  })
  const old = controller.setRegionBoundary('440000')
  const latest = controller.setRegionBoundary('440106')
  await flush()
  const boundary = new GeoJsonDataSource()
  geoRequest.resolve(boundary)
  await latest
  oldFetch.resolve(response('440000'))
  await old
  assert.equal(oldSignal.aborted, true)
  assert.deepEqual([...viewer.resources], [userLayer, boundary])
  assert.deepEqual(states, ['loading', 'loading', 'ready'])
  await controller.setRegionBoundary('demo')
  assert.deepEqual([...viewer.resources], [userLayer])
  assert.equal(states.at(-1), 'idle')
  controller.destroy()
})

test('hiding the boundary during collection insertion removes the late resource', async (t) => {
  const states = []
  const { controller } = setup('geojson', (state) => states.push(state.status))
  t.mock.method(globalThis, 'fetch', async () => response('440106'))
  addGate = deferred()
  const loading = controller.setRegionBoundary('440106')
  await flush()
  geoRequest.resolve(new GeoJsonDataSource())
  await flush()
  await controller.setRegionBoundary(null)
  addGate.resolve()
  await loading
  assert.equal(viewer.resources.size, 0)
  assert.deepEqual(states, ['loading', 'idle'])
  controller.destroy()
})

test('boundary failures clear old outlines, report an error and allow retry', async (t) => {
  const states = []
  const { controller } = setup('geojson', (state) => states.push(state))
  const fetchMock = t.mock.method(globalThis, 'fetch', async () =>
    response('440106'),
  )
  geoRequest.resolve(new GeoJsonDataSource())
  await controller.setRegionBoundary('440106')
  assert.equal(viewer.resources.size, 1)
  fetchMock.mock.mockImplementation(async () => ({ ok: false, status: 503 }))
  await controller.setRegionBoundary('440100')
  assert.equal(viewer.resources.size, 0)
  assert.equal(states.at(-1).status, 'error')
  assert.match(states.at(-1).error, /503/)
  fetchMock.mock.mockImplementation(async () => response('440100'))
  geoRequest = deferred()
  geoRequest.resolve(new GeoJsonDataSource())
  await controller.setRegionBoundary('440100')
  assert.equal(viewer.resources.size, 1)
  assert.equal(states.at(-1).status, 'ready')
  controller.destroy()
})

test('destroying the map aborts boundary loading and prevents late updates', async (t) => {
  const states = []
  const { controller } = setup('geojson', (state) => states.push(state.status))
  t.mock.method(globalThis, 'fetch', async () => response('440106'))
  const loading = controller.setRegionBoundary('440106')
  await flush()
  controller.destroy()
  geoRequest.resolve(new GeoJsonDataSource())
  await loading
  assert.equal(viewer.resources.size, 0)
  assert.deepEqual(states, ['loading'])
})

test('region selection frames the boundary extent, while toggling keeps the camera unchanged', async (t) => {
  const { controller } = setup()
  t.mock.method(globalThis, 'fetch', async () => response('440106'))
  const boundary = new GeoJsonDataSource()
  geoRequest.resolve(boundary)
  await controller.setRegionBoundary('440106', true)
  assert.equal(viewer.lastResourceFlight.resource, boundary)
  assert.equal(viewer.lastResourceFlight.options.offset.range, 0)
  assert.equal(viewer.lastResourceFlight.options.offset.pitch, -90)
  viewer.lastResourceFlight = undefined
  await controller.setRegionBoundary(null)
  geoRequest = deferred()
  geoRequest.resolve(new GeoJsonDataSource())
  await controller.setRegionBoundary('440106')
  assert.equal(viewer.lastResourceFlight, undefined)
  controller.destroy()
})

test('campus sample targets clear administrative outlines without requesting campus boundaries', async (t) => {
  const states = []
  const { controller } = setup('geojson', (state) => states.push(state.status))
  const fetching = t.mock.method(globalThis, 'fetch', async () => {
    throw new Error('No administrative campus boundary should be requested')
  })
  await controller.setRegionBoundary('demo-university-town')
  await controller.setRegionBoundary('demo-huangpu')
  assert.equal(fetching.mock.callCount(), 0)
  assert.deepEqual(states, ['idle', 'idle'])
  controller.destroy()
})

test('asset version loading uses the pinned entry and leaves unavailable versions traceable', async (t) => {
  const { controller, layer } = setup()
  Object.assign(layer, { asset_id: 'asset-one', asset_version: '1.0.0', url: '/stale' })
  const requests = []
  t.mock.method(globalThis, 'fetch', async url => {
    requests.push(url)
    return new Response(JSON.stringify(String(url).includes('/versions/')
      ? { status: 'ready', entry_url: '/pinned.geojson' }
      : { type: 'FeatureCollection', features: [] }))
  })
  geoRequest.resolve(new GeoJsonDataSource())
  await controller.load(layer)
  assert.deepEqual(requests, ['/api/assets/asset-one/versions/1.0.0', '/pinned.geojson'])
  assert.equal(geoSource.type, 'FeatureCollection')
  assert.equal(layer.progress, 100)
  t.mock.method(globalThis, 'fetch', async () => new Response(JSON.stringify({ code: 'ASSET_VERSION_NOT_FOUND', message: '版本不存在', trace_id: 'version-trace' }), { status: 404 }))
  await controller.load(layer)
  assert.equal(layer.status, 'error')
  assert.equal(layer.traceId, 'version-trace')
  assert.match(layer.error, /ASSET_VERSION_NOT_FOUND/)
  controller.destroy()
})

test('tiles report pending work and complete only after visible content; late events cannot resurrect removed layers', async () => {
  const { controller, layer } = setup('3dtiles')
  const resource = new Cesium3DTileset()
  tileRequest.resolve(resource)
  await controller.load(layer)
  assert.equal(tileSource, '/test')
  assert.equal(layer.status, 'loading')
  resource.loadProgress.fire(4, 2)
  assert.match(layer.loadPhase, /4.*2/)
  assert.equal(layer.progress, null)
  resource.initialTilesLoaded.fire()
  assert.equal(layer.status, 'ready')
  controller.remove(layer)
  resource.loadProgress.fire(1, 1)
  resource.initialTilesLoaded.fire()
  assert.equal(layer.status, 'idle')
  assert.equal(resource.destroyed, true)
  controller.destroy()
})

test('camera restore preserves 2D mode and north reset preserves position and pitch', () => {
  const readings = []
  const { controller } = setup('geojson', () => {}, (value, settled) => readings.push({ ...value, settled }))
  const camera = { longitude: 114, latitude: 22, height: 1500, heading: 0.6, pitch: -0.7, roll: 0.1, scene_mode: '2d' }
  assert.equal(controller.setCamera(camera), true)
  assert.equal(viewer.scene.mode, 2)
  assert.deepEqual(controller.getCamera(), camera)
  controller.north()
  assert.equal(viewer.lastView.orientation.heading, 0)
  assert.equal(viewer.lastView.orientation.pitch, camera.pitch)
  assert.equal(readings.at(-1).settled, true)
  assert.deepEqual(viewer.lastView.destination, { longitude: 114, latitude: 22, height: 1500 })
  assert.equal(controller.setCamera({ ...camera, latitude: 200 }), false)
  controller.destroy()
})

test('navigation falls back to the uncovered map center after the pointer leaves', () => {
  const readings = []
  const { controller } = setup('geojson', () => {}, value => readings.push(value))
  viewer.scene.globe.pick = ({ center }) => ({ longitude: center.x / 100, latitude: center.y / 100, height: 0 })
  controller.setNavigationInsets({ left: 200 })
  assert.deepEqual(readings.at(-1).center, { longitude: 5, latitude: 3, height: 0 })
  assert.equal(readings.at(-1).pointer, null)
  move({ endPosition: new Cartesian2(100, 100) })
  assert.deepEqual(readings.at(-1).pointer, { longitude: 1, latitude: 1, height: 0 })
  viewer.canvasEvents.get('mouseleave')()
  assert.equal(readings.at(-1).pointer, null)
  assert.deepEqual(readings.at(-1).center, { longitude: 5, latitude: 3, height: 0 })
  viewer.scene.globe.pick = () => undefined
  controller.setNavigationInsets({})
  assert.equal(readings.at(-1).center, null)
  controller.destroy()
})

test('pointer readings prefer visible depth, use measured ground scale and clear over sky', () => {
  const readings = []
  const { controller } = setup('geojson', () => {}, value => readings.push(value))
  viewer.scene.pickPositionSupported = true
  viewer.scene.pickPosition = () => ({ longitude: 113.4, latitude: 23.2, height: 28 })
  viewer.scene.globe.pick = () => ({ longitude: 113.4, latitude: 23.2, height: 0 })
  move({ endPosition: new Cartesian2(100, 100) })
  assert.deepEqual(readings.at(-1).pointer, { longitude: 113.4, latitude: 23.2, height: 28 })
  assert.equal(readings.at(-1).scale.label, '200 m')
  viewer.scene.pickPosition = () => undefined
  viewer.scene.globe.pick = () => undefined
  move({ endPosition: new Cartesian2(100, 100) })
  assert.equal(readings.at(-1).pointer, null)
  assert.equal(readings.at(-1).scale, null)
  controller.destroy()
})

test('a stationary pointer has no idle timeout and a sky pointer keeps the current ground center', t => {
  t.mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_790_000_000_000 })
  const readings = []
  const { controller } = setup('geojson', () => {}, value => readings.push(value))
  let offset = 0
  viewer.scene.globe.pick = ({ center }) => center.x < 50 ? undefined
    : { longitude: offset + center.x / 100, latitude: center.y / 100, height: 0 }
  controller.setNavigationInsets({ left: 200, bottom: 100 })
  move({ endPosition: new Cartesian2(100, 100) })
  t.mock.timers.tick(60_000)
  assert.deepEqual(readings.at(-1).pointer, { longitude: 1, latitude: 1, height: 0 })
  move({ endPosition: new Cartesian2(10, 10) })
  assert.equal(readings.at(-1).pointer, null)
  assert.deepEqual(readings.at(-1).center, { longitude: 5, latitude: 2.5, height: 0 })
  offset = 10
  viewer.camera.changed.fire()
  assert.deepEqual(readings.at(-1).center, { longitude: 15, latitude: 2.5, height: 0 })
  controller.destroy()
  assert.equal(viewer.canvasEvents.has('mouseleave'), false)
})

test('restored camera is not overwritten by a late asset and flight completion publishes settled state', async () => {
  const readings = []
  const { controller, layer } = setup('3dtiles', () => {}, (_state, settled) => readings.push(settled))
  Object.assign(layer, { id: 'campus-buildings', builtin: true, campus: 'university-town' })
  controller.initialize({ id: 'demo-university-town', sampleKey: 'university-town', longitude: 113, latitude: 23, pitch: -52, range: 2300 },
    { longitude: 114, latitude: 22, height: 1500, heading: 0.6, pitch: -0.7, roll: 0.1, scene_mode: '3d' })
  const resource = new Cesium3DTileset()
  tileRequest.resolve(resource)
  await controller.load(layer)
  assert.equal(viewer.lastFlight, undefined)
  controller.home()
  assert.equal(viewer.lastFlight.sphere, resource.boundingSphere)
  controller.goToRegion({ longitude: 113, latitude: 23, pitch: -52, range: 2300 })
  viewer.lastFlight.options.complete()
  assert.equal(readings.at(-1), true)
  controller.destroy()
})

test('2D ordering changes ground zIndex and source draw order while preserving 3D depth', async () => {
  const { controller, layer } = setup()
  Object.assign(layer, { order: 4, orderable: true })
  const source = new GeoJsonDataSource()
  source.entities.values = [{ polygon: {}, polyline: {} }]
  geoRequest.resolve(source)
  await controller.load(layer)
  assert.equal(source.entities.values[0].polygon.zIndex.getValue(), -4)
  assert.equal(source.entities.values[0].polyline.zIndex.getValue(), -4)
  assert.equal(viewer.raisedSources.at(-1), source)
  layer.order = 1
  controller.syncOrder([layer])
  assert.equal(source.entities.values[0].polygon.zIndex.getValue(), -1)
  source.entities.values[0].polygon.perPositionHeight = new ConstantProperty(true)
  layer.order = 0
  controller.syncOrder([layer])
  assert.equal(source.entities.values[0].polygon.zIndex.getValue(), -1, 'XYZ surface keeps its 3D depth')
  assert.equal(viewer.scene.globe.depthTestAgainstTerrain, true)
  layer.orderable = false
  const before = viewer.raisedSources.length
  controller.syncOrder([layer])
  assert.equal(viewer.raisedSources.length, before)
  controller.destroy()
})

test('polygon selection collects a closed ground footprint and restores camera controls', () => {
  const { controller } = setup()
  viewer.scene.globe.pick = ray => ({ longitude: 113 + ray.center.x / 1000, latitude: 23 + ray.center.y / 1000 })
  viewer.scene.pick = () => { throw new Error('normal picking must pause while drawing') }
  const results = []
  controller.beginAreaSelection('polygon', geometry => results.push(geometry))
  assert.equal(viewer.scene.screenSpaceCameraController.enableInputs, false)
  click({ position: new Cartesian2(10, 10) })
  click({ position: new Cartesian2(20, 10) })
  assert.equal(controller.finishAreaSelection(), false)
  click({ position: new Cartesian2(20, 20) })
  assert.equal(controller.finishAreaSelection(), true)
  assert.deepEqual(results, [{ type: 'Polygon', coordinates: [[[113.01, 23.01], [113.02, 23.01], [113.02, 23.02], [113.01, 23.01]]] }])
  assert.equal(viewer.scene.screenSpaceCameraController.enableInputs, true)
  assert.equal(viewer.entities.values.length, 0)
  controller.destroy()
})

test('drawing gestures use a separate surface so the camera never receives the drag', () => {
  const { controller } = setup()
  controller.beginAreaSelection('box', () => {})
  const drawingHandler = viewer.handlers.at(-1)
  assert.notEqual(drawingHandler.target, viewer.scene.canvas)
  assert.equal(drawingHandler.target.style.touchAction, 'none')
  controller.cancelAreaSelection()
  assert.equal(drawingHandler.destroyed, true)
  assert.equal(drawingHandler.target.removed, true)
  assert.equal(viewer.scene.screenSpaceCameraController.enableInputs, true)
  controller.destroy()
})

test('box selection uses all four screen corners; cancellation and sky keep results empty', () => {
  const { controller } = setup()
  viewer.scene.globe.pick = ray => ({ longitude: 113 + ray.center.x / 1000, latitude: 23 + ray.center.y / 1000 })
  const results = []
  controller.beginAreaSelection('box', geometry => results.push(geometry))
  down({ position: new Cartesian2(10, 10) })
  move({ endPosition: new Cartesian2(30, 20) })
  up({ position: new Cartesian2(30, 20) })
  assert.deepEqual(results[0].coordinates[0], [[113.01, 23.01], [113.03, 23.01], [113.03, 23.02], [113.01, 23.02], [113.01, 23.01]])
  controller.beginAreaSelection('polygon', geometry => results.push(geometry))
  viewer.scene.globe.pick = () => undefined
  click({ position: new Cartesian2(10, 10) })
  assert.equal(controller.finishAreaSelection(), false)
  controller.cancelAreaSelection()
  assert.equal(results.length, 1)
  assert.equal(viewer.scene.screenSpaceCameraController.enableInputs, true)
  controller.destroy()
})

test('multipart features share backend ID, highlight all parts and restore current opacity', async (t) => {
  const { controller, layer, picks } = setup()
  const objectId = '2f3982d2-41e0-519a-ad92-23346a334ed2'
  Object.assign(layer, { id: 'layer-one', name: '多部件', source: '', asset_id: 'asset-one', asset_version: '1.0.0', object_count: 1 })
  const data = { type: 'FeatureCollection', features: [{ type: 'Feature', id: 'native', properties: { name: '原始对象' }, geometry: { type: 'MultiPolygon', coordinates: [] } }] }
  t.mock.method(globalThis, 'fetch', async url => new Response(JSON.stringify(String(url).includes('/versions/') ? { status: 'ready', entry_url: '/pinned' } : data)))
  const source = new GeoJsonDataSource()
  const parts = [objectId, `${objectId}_2`].map(id => Object.assign(new Noop(), { id, polygon: {}, properties: { getValue: () => ({ name: '原始对象' }) } }))
  source.entities.values = parts
  source.entities.contains = entity => parts.includes(entity)
  geoRequest.resolve(source)
  await controller.load(layer)
  const originalMaterials = parts.map(part => part.polygon.material)
  assert.equal(geoSource.features[0].id, objectId)
  assert.equal(data.features[0].id, 'native')
  viewer.scene.pick = () => ({ id: parts[1] })
  click({ position: new Cartesian2(10, 10) })
  assert.equal(picks.at(-1).objectId, objectId)
  assert.equal(picks.at(-1).layerId, 'layer-one')
  assert.notEqual(parts[0].polygon.material, originalMaterials[0])
  assert.notEqual(parts[1].polygon.material, originalMaterials[1])
  layer.opacity = 0.4
  controller.appearance(layer)
  controller.highlightObjects(null, [])
  assert.equal(parts[0].polygon.material.color.alpha, 0.4 * 0.36)
  controller.highlightObjects(layer.id, [objectId], objectId)
  await controller.focusObject('layer-one', { object_id: objectId, type: 'area', geometry: { type: 'MultiPolygon', coordinates: [] } })
  await controller.focusObject('layer-one', { object_id: 'offscreen', type: 'area',
    geometry: { type: 'MultiPolygon', coordinates: [[[[108, 21], [108.01, 21], [108, 21.01], [108, 21]]]] } })
  assert.equal(viewer.lastFlight.sphere.center.longitude, 108)
  assert.deepEqual(viewer.lastResourceFlight.resource, parts)
  controller.remove(layer)
  assert.equal(picks.at(-1), null)
  controller.destroy()
})

test('merged 3D model picking marks only the clicked surface and keeps the asset index', async (t) => {
  const { controller, layer, picks } = setup('3dtiles')
  Object.assign(layer, { id: 'model-layer', name: '几何模型', asset_id: 'asset-one', asset_version: '1.0.0', object_count: 1 })
  t.mock.method(globalThis, 'fetch', async () => new Response('{"status":"ready","entry_url":"/model/tileset.json"}'))
  await controller.load({ id: 'basemap', visible: true, opacity: 1 })
  const resource = new Cesium3DTileset()
  tileRequest.resolve(resource)
  await controller.load(layer)
  const previous = resource.style
  const tile = {}
  const model = { content: { tileset: resource, tile } }
  viewer.scene.pick = () => model
  viewer.scene.pickPositionSupported = true
  const surface = new Vector(100, 200, 300)
  viewer.scene.pickTranslucentDepth = false
  let cachedDepth = true
  viewer.scene.pickPosition = () => viewer.scene.pickTranslucentDepth && !cachedDepth ? surface : new Vector(1, 2, 3)
  const rendered = async () => { cachedDepth = false; viewer.scene.postRender.fire(); await Promise.resolve() }
  click({ position: new Cartesian2(10, 10) })
  await rendered()
  assert.equal(picks.at(-1).objectId, '0bdeee8a-0109-5520-8e8c-2e0d09a945d8')
  assert.deepEqual(picks.at(-1).properties, {})
  assert.equal(picks.at(-1).resourceType, '3dtiles')
  assert.equal(resource.style, previous)
  assert.deepEqual(viewer.entities.values.map(entity => entity.position), [surface])
  assert.equal(viewer.scene.pickTranslucentDepth, false)
  const marker = viewer.entities.values[0]
  resource.tileUnload.fire({})
  assert.equal(viewer.entities.values[0], marker, 'unrelated tiles leave the current marker alone')
  viewer.scene.pick = () => ({ id: marker })
  click({ position: new Cartesian2(10, 10) })
  assert.equal(viewer.entities.values[0], marker, 'the marker does not replace the picked model')
  controller.highlightObjects(null, [])
  assert.equal(viewer.entities.values.length, 0)
  viewer.scene.pick = () => model
  viewer.scene.pickPosition = () => undefined
  click({ position: new Cartesian2(10, 10) })
  await rendered()
  assert.equal(picks.at(-1).resourceType, '3dtiles')
  assert.equal(viewer.entities.values.length, 0)
  viewer.scene.pickPosition = () => surface
  viewer.scene.pick = (_position, width) => width === 1 ? undefined : model
  click({ position: new Cartesian2(10, 10) })
  await rendered()
  assert.equal(picks.at(-1).resourceType, '3dtiles')
  assert.equal(viewer.entities.values.length, 0, 'a nearby hit must not mark an unrelated surface under the cursor')
  viewer.scene.pick = () => model
  click({ position: new Cartesian2(10, 10) })
  await rendered()
  resource.tileUnload.fire(tile)
  await Promise.resolve()
  assert.equal(viewer.entities.values.length, 0)
  assert.equal(picks.at(-1), null)
  click({ position: new Cartesian2(10, 10) })
  controller.highlightObjects(null, [])
  await rendered()
  assert.equal(viewer.entities.values.length, 0, 'a cleared selection must not add a marker after rendering')
  click({ position: new Cartesian2(10, 10) })
  await rendered()
  assert.equal(viewer.entities.values.length, 1)
  await controller.setTilesPlacement(layer, { tiles_height_offset_m: 2 })
  assert.equal(viewer.entities.values.length, 0, 'a marker at the old elevation is no longer on the model')
  assert.equal(picks.at(-1).resourceType, '3dtiles')
  controller.destroy()
})

test('3D picking highlights only the current feature in an indexed tileset', async t => {
  const { controller, layer, picks } = setup('3dtiles')
  Object.assign(layer, { id: 'model-layer', asset_id: 'asset-one', asset_version: '1.0.0', object_count: 1 })
  t.mock.method(globalThis, 'fetch', async () => new Response('{"status":"ready","entry_url":"/model/tileset.json"}'))
  const resource = new Cesium3DTileset()
  tileRequest.resolve(resource)
  await controller.load(layer)
  const initialStyle = resource.style
  const firstTile = {}, secondTile = {}
  const feature = (tile, name, original) => ({
    content: { tileset: resource, tile }, color: original, getPropertyIds: () => ['name'], getProperty: () => name,
  })
  const first = feature(firstTile, '第一栋', Color.WHITE)
  const second = feature(secondTile, '第二栋', Color.BLUE)
  const tint = Color.fromCssColorString('#f59e0b')
  viewer.scene.pick = () => first
  click({ position: new Cartesian2(10, 10) })
  assert.deepEqual(first.color, tint)
  assert.deepEqual(second.color, Color.BLUE)
  assert.equal(resource.style, initialStyle)
  const id = picks.at(-1).objectId
  viewer.scene.pick = () => second
  click({ position: new Cartesian2(10, 10) })
  assert.equal(picks.at(-1).objectId, id, 'detail still uses the shared asset index')
  assert.equal(picks.at(-1).properties.name, '第二栋')
  assert.deepEqual(first.color, Color.WHITE)
  assert.deepEqual(second.color, tint)
  assert.equal(resource.style, initialStyle)
  resource.tileUnload.fire(firstTile)
  assert.deepEqual(second.color, tint)
  layer.opacity = 0.4
  controller.appearance(layer)
  const restyled = Color.WHITE.withAlpha(0.4)
  first.color = restyled
  second.color = restyled
  resource.tileVisible.fire(secondTile)
  assert.deepEqual(first.color, restyled)
  assert.deepEqual(second.color, tint.withAlpha(0.4))
  layer.visible = false
  controller.appearance(layer)
  assert.deepEqual(second.color, restyled)
  assert.equal(picks.at(-1), null)
  controller.destroy()
})

test('unindexed tile highlighting restores its original color before tile content unloads', async () => {
  const { controller, layer, picks } = setup('3dtiles')
  Object.assign(layer, { id: 'external-model', object_count: null })
  const resource = new Cesium3DTileset()
  tileRequest.resolve(resource)
  await controller.load(layer)
  const tile = {}
  const original = Color.BLUE
  const feature = { content: { tileset: resource, tile }, color: original, getPropertyIds: () => [] }
  viewer.scene.pick = () => feature
  click({ position: new Cartesian2(10, 10) })
  assert.notEqual(feature.color, original)
  resource.tileUnload.fire(tile)
  assert.deepEqual(feature.color, original)
  await Promise.resolve()
  assert.equal(picks.at(-1), null)
  controller.destroy()
})


test('road ceiling changes reload the same viewport, abort older levels and ignore late data', async t => {
  const { controller, layer } = setup()
  t.after(() => controller.destroy())
  Object.assign(layer, { id: 'roads', name: 'Roads', category: '道路', source: '', asset_id: 'asset', asset_version: '1',
    object_count: 10, builtin: true, url: '/data-files/asset/data.geojson' })
  const requests = []
  const stale = deferred()
  const response = id => Response.json({ type: 'FeatureCollection', features: [{ type: 'Feature', id,
    geometry: { type: 'LineString', coordinates: [[113, 23], [113.01, 23]] }, properties: { highway: 'primary' },
    __object: { object_id: id, feature_index: 0, asset: { asset_id: 'asset', version: '1' }, weight: 0 } }], truncated: false })
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    if (url.includes('/api/assets/')) return Response.json({ status: 'ready', entry_url: layer.url })
    requests.push({ body: JSON.parse(options.body), signal: options.signal })
    return requests.length === 2 ? stale.promise : response(requests.length === 1 ? 'initial' : 'latest')
  })
  t.mock.method(GeoJsonDataSource, 'load', async data => { geoSource = data; return new GeoJsonDataSource() })
  await controller.load(layer)
  assert.equal(requests[0].body.road_max_level, 2)
  const initial = [...viewer.resources][0]
  // Catalog persistence assigns the field before asking the controller to refresh.
  layer.road_max_level = 3
  controller.setRoadMaxLevel(layer, 3)
  assert.equal(requests.length, 2)
  assert.equal(requests[1].body.road_max_level, 3)
  assert.deepEqual(requests[1].body.bbox, requests[0].body.bbox)
  assert.ok(viewer.resources.has(initial), 'retain existing roads until replacement is ready')
  controller.setRoadMaxLevel(layer, 1)
  assert.equal(requests.length, 3)
  assert.equal(requests[1].signal.aborted, true)
  assert.equal(requests[2].body.road_max_level, 1)
  await flush()
  stale.resolve(response('stale-level-three'))
  await flush()
  assert.equal(geoSource.features[0].id, 'latest')
  assert.ok(!viewer.resources.has(initial))
  viewer.camera.moveEnd.fire()
  assert.equal(requests.length, 3, 'the current viewport and level remain deduplicated')
})

test('grouped tile roads pick original segments using the fixed render key', async t => {
  const { controller, layer, picks } = setup()
  const previousWorker = globalThis.Worker
  t.after(() => { controller.destroy(); globalThis.Worker = previousWorker })
  Object.assign(layer, { id: 'roads', name: 'Roads', category: '道路', source: '', asset_id: 'asset', asset_version: '1',
    object_count: 2, builtin: true, url: '/data-files/asset/data.geojson',
    render: { status: 'succeeded', recipe: 'geojson-v5', profile: 'roads', key: 'a'.repeat(64), url: '/archive.pmtiles' } })
  let pickBody, hideBackground = false, selectedResource, selectedFeature
  const tileData = () => hideBackground ? {type:'FeatureCollection',features:[],truncated:false} : ({
    type: 'FeatureCollection', features: [{ type: 'Feature', id: 'displaygroup',
      geometry: { type: 'LineString', coordinates: [[113,23],[113.02,23]] },
      properties: { highway: 'primary', display_group_id: 'road-group-one' },
      __object: { object_id: 'displaygroup', feature_index: 0, asset: { asset_id: 'asset', version: '1' }, weight: 0 },
      __display: { road_class: 'primary', road_rank: 0 } }], truncated: false })
  globalThis.Worker = class {
    postMessage(message) {
      if (!message.cancel) queueMicrotask(() => this.onmessage?.({ data: { id: message.id, data: tileData() } }))
    }
    terminate() {}
  }
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    if (url.includes('/api/assets/')) return Response.json({ status: 'ready', entry_url: layer.url })
    if (url === '/api/map/road-groups') return Response.json({ groups: [{ group_id: 'road-group-one', object_ids: JSON.parse(options.body).object_ids }] })
    if (url === '/api/map/road-pick') {
      pickBody = JSON.parse(options.body)
      return Response.json({ object_id: 'original-segment', asset: { asset_id: 'asset', version: '1' }, name: 'Road', type: 'line',
        properties: { highway: 'primary' }, geometry: { type: 'LineString', coordinates: [[113,23],[113.02,23]] } })
    }
    assert.fail(`Unexpected request: ${url}`)
  })
  const entity = Object.assign(new Noop(), { id: 'displaygroup', polyline: {}, properties: { getValue: () => ({ highway: 'primary' }) } })
  const data = new GeoJsonDataSource()
  data.entities.values = [entity]; data.entities.contains = candidate => candidate === entity
  t.mock.method(GeoJsonDataSource, 'load', async feature => {
    if (feature.type === 'Feature') {
      selectedFeature = feature; selectedResource = new GeoJsonDataSource(); return selectedResource
    }
    return feature.features.length ? data : new GeoJsonDataSource()
  })
  await controller.load(layer)
  controller.highlightObjects(layer.id, ['original-segment'])
  await flush()
  assert.equal(entity.polyline.width.getValue(), 6, 'bulk selection resolves nonrepresentative source segments')
  controller.highlightObjects(null, [])
  viewer.camera.pickEllipsoid = () => ({ longitude: 113.019, latitude: 23 })
  viewer.scene.pick = () => ({ id: entity })
  click({ position: new Cartesian2(400,300) })
  await flush()
  assert.deepEqual(pickBody, { layer_id: 'roads', asset_id: 'asset', version: '1',
    display_group_id: 'road-group-one', render_key: 'a'.repeat(64), longitude: 113.019, latitude: 23 })
  assert.equal(picks.at(-1).objectId, 'original-segment')
  assert.equal(entity.polyline.width.getValue(), 6, 'the original nonrepresentative segment highlights its group')
  assert.equal(selectedFeature.id, 'original-segment')
  assert.deepEqual(selectedFeature.geometry.coordinates, [[113,23],[113.02,23]])
  assert.ok(viewer.resources.has(selectedResource))
  hideBackground = true
  controller.setRoadMaxLevel(layer, 1)
  await flush()
  assert.ok(!viewer.resources.has(data), 'filtered background is replaced')
  assert.ok(viewer.resources.has(selectedResource), 'the exact original selected segment survives level filtering')
  layer.visible = false
  controller.appearance(layer)
  assert.ok(!viewer.resources.has(selectedResource), 'hiding the layer clears the selected overlay')
})

for (const reason of ['obsolete-recipe', 'tile-budget']) {
  test(`road geometry uses faithful viewport data after ${reason}`, async t => {
    const { controller, layer } = setup()
    const previousWorker = globalThis.Worker
    t.after(() => { controller.destroy(); if (previousWorker === undefined) delete globalThis.Worker; else globalThis.Worker = previousWorker })
    Object.assign(layer, { id: 'roads', name: 'Roads', category: '道路', source: '', asset_id: 'asset', asset_version: '1',
      object_count: 1, builtin: true, url: '/data-files/asset/data.geojson',
      render: { status: 'succeeded', profile: 'roads', recipe: reason === 'obsolete-recipe' ? 'geojson-v1' : 'geojson-v5',
        key: 'a'.repeat(64), url: '/archive.pmtiles' } })
    let workers = 0, views = 0
    globalThis.Worker = class {
      constructor() { workers++ }
      postMessage(message) { if (!message.cancel) queueMicrotask(() => this.onmessage?.({ data: { id: message.id, error: '道路瓦片超出保真显示预算' } })) }
      terminate() {}
    }
    const coordinates = [[113,23],[113.01,23.01],[113.02,23]]
    t.mock.method(globalThis, 'fetch', async (url, options) => {
      if (url.includes('/api/assets/')) return Response.json({ status: 'ready', entry_url: layer.url })
      assert.equal(url, '/api/map/viewport'); views++
      assert.equal(JSON.parse(options.body).road_max_level, 2)
      return Response.json({ type: 'FeatureCollection', features: [{ type: 'Feature', id: 'original',
        geometry: { type: 'LineString', coordinates }, properties: { highway: 'primary' },
        __object: { object_id: 'original', feature_index: 0, asset: { asset_id: 'asset', version: '1' }, weight: 0 },
        __display: { road_rank: 0 } }], truncated: false })
    })
    t.mock.method(GeoJsonDataSource, 'load', async data => { geoSource = data; return new GeoJsonDataSource() })
    await controller.load(layer)
    assert.equal(views, 1)
    assert.equal(workers, reason === 'obsolete-recipe' ? 0 : 1)
    assert.deepEqual(geoSource.features[0].geometry.coordinates, coordinates)
  })
}

test('selected and editing circles use finite camera bias without changing their coordinates', async () => {
  const { controller } = setup()
  controller.goToPoint({ longitude: 113, latitude: 23 })
  const marker = viewer.entities.values[0]
  assert.equal(marker.point, undefined)
  assert.ok(marker.billboard)
  assert.equal(marker.billboard.width.getValue(), 22)
  assert.equal(marker.billboard.disableDepthTestDistance.getValue(), 0)
  assert.ok(marker.billboard.eyeOffset)
  assert.deepEqual(marker.position, { longitude: 113, latitude: 23, height: 0 })
  controller.clearPoint()
  assert.equal(viewer.entities.values.length, 0)
  controller.destroy()
})

test('POI labels share their icon depth bias and retain the label layout', async () => {
  const { controller, layer } = setup()
  const data = new GeoJsonDataSource()
  const entity = { id: 'named', billboard: {}, properties: { getValue: () => ({ name: '咖啡', amenity: 'cafe' }) } }
  data.entities.values = [entity]
  const loading = controller.load(layer)
  geoRequest.resolve(data)
  await loading
  assert.equal(entity.label.eyeOffset, entity.billboard.eyeOffset)
  assert.equal(entity.label.disableDepthTestDistance.getValue(), 0)
  assert.deepEqual(entity.label.pixelOffset, new Cartesian2(12, 0))
  controller.destroy()
})
