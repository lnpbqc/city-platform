import { test } from 'node:test'
import assert from 'node:assert/strict'
import { Cartesian3, Color, Event as CesiumEvent, GlobeTranslucency, JulianDate, NearFarScalar, Rectangle } from 'cesium'
import { createDrainageOverlay } from '../src/drainage/mapOverlay.ts'
import { largestStorageNodes, storageDisplayHeight } from '../src/drainage/presentationScale.ts'

const now = () => JulianDate.now()
function fixture() {
  const sources = [], removed = []
  let terrain = 10
  const globe = { translucency: new GlobeTranslucency(), getHeight: () => terrain, tileLoadProgressEvent: new CesiumEvent() }
  const viewer = { dataSources: { add(value) { sources.push(value); return Promise.resolve(value) }, remove(value) { removed.push(value) } },
    scene: { globe, requestRender() {} }, camera: { flyToBoundingSphere() {} }, isDestroyed: () => false }
  const coordinates = [[113.32, 23.12], [113.321, 23.1201], [113.321, 23.121]]
  const pipe = { id: 'p', name: '测试管线', design_diameter_m: .6, catchment_ids: ['area'], geometry: { type: 'LineString', coordinates } }
  const model = { boundary: { type: 'Polygon', coordinates: [[coordinates[0], [113.322, 23.12], coordinates[2], coordinates[0]]] },
    network: { nodes: [{ id: 'a', coordinate: coordinates[0] }] }, catchments: [],
    schemes: [{ id: 'centralized', pipes: [pipe], outlets: [] },
      { id: 'distributed', pipes: [{ ...pipe, geometry: { type: 'LineString', coordinates: coordinates.toReversed() } }], outlets: [] }] }
  const frame = { nodes: [], outflow_m3_s: 0, pipes: [{ pipe_id: 'p', outflow_m3_s: .08, over_capacity: false }],
    junctions: [{ node_id: 'a', storage_m3: 8, over_capacity: false }] }
  const overlay = createDrainageOverlay(viewer)
  overlay.setPresentation({ mode: 'raised', columns: true })
  overlay.load(model)
  overlay.update('centralized', frame, ['area'])
  const source = sources.find(source => source.name.includes('三维'))
  return { overlay, model, frame, source, sources, removed, globe, coordinates, terrain: value => { terrain = value } }
}

test('3D tube and moving flow preserve every bend and reverse with the selected scheme', () => {
  const ctx = fixture(), saved = JSON.stringify(ctx.model)
  const path = ctx.source.entities.getById('tube-p').polylineVolume.positions.getValue(now())
  assert.equal(path.length, 3)
  for (let i = 0; i < path.length; i++) assert.ok(Cartesian3.distance(path[i], Cartesian3.fromDegrees(...ctx.coordinates[i], 16)) < 1e-8)
  const particle = ctx.source.entities.getById('tube-flow-p-0')
  // Internal transport is shown even when the external outfall is dry.
  assert.equal(particle.show, true)
  ctx.overlay.animate(1)
  assert.ok(Cartesian3.distance(particle.position.getValue(now()), path[0]) > 1)
  const tube = ctx.source.entities.getById('tube-p')
  ctx.overlay.update('centralized', ctx.frame, ['area'])
  assert.equal(ctx.source.entities.getById('tube-p'), tube)
  ctx.overlay.update('distributed', ctx.frame, ['area'])
  ctx.overlay.animate(0)
  assert.ok(Cartesian3.distance(ctx.source.entities.getById('tube-flow-p-0').position.getValue(now()), path.at(-1)) < 1e-8)
  assert.equal(JSON.stringify(ctx.model), saved)
  ctx.overlay.destroy()
})

test('waiting volume is encoded at a fixed scale, changes with time and hides when dry or disabled', () => {
  const { overlay, source, frame } = fixture()
  const column = source.entities.getById('storage-column-a')
  assert.equal(column.cylinder.length.getValue(now()), 8)
  assert.match(column.description.getValue(now()), /不是地表积水深度/)
  overlay.update('centralized', { ...frame, junctions: [{ node_id: 'a', storage_m3: 64, over_capacity: true }] })
  assert.equal(column.cylinder.length.getValue(now()), 16)
  overlay.setPresentation({ mode: 'raised', columns: false })
  assert.equal(column.show, false)
  overlay.setPresentation({ mode: 'raised', columns: true })
  overlay.update('centralized', { ...frame, junctions: [{ node_id: 'a', storage_m3: 0, over_capacity: false }],
    pipes: [{ pipe_id: 'p', outflow_m3_s: 0, over_capacity: false }] })
  assert.equal(column.show, false)
  assert.equal(source.entities.getById('tube-flow-p-0').show, false)
  overlay.destroy()
})

test('capacity colors and facility fill follow the saved frame without adding water or changing the scheme', () => {
  const { overlay, source, frame, model, coordinates } = fixture()
  model.schemes[0].facilities = [{ id: 'lid', node_id: 'a', name: 'LID示意', role: 'distributed_source_control',
    coordinate: coordinates[0], capacity_m3: 100, release_capacity_m3_s: 0 }]
  overlay.load(model)
  const saved = JSON.stringify(model)
  overlay.update('centralized', { ...frame, pipes: [{ pipe_id: 'p', outflow_m3_s: .08, over_capacity: true }],
    facilities: [{ facility_id: 'lid', fill_fraction: .5, storage_m3: 50 }] })
  const color = source.entities.getById('tube-p').polylineVolume.material.color.getValue(now())
  assert.ok(Color.equals(color, Color.fromCssColorString('#fb923c').withAlpha(.42)))
  assert.equal(source.entities.getById('lid-tank-lid').cylinder.length.getValue(now()), 12)
  overlay.update('centralized', { ...frame, facilities: [{ facility_id: 'lid', fill_fraction: 0, storage_m3: 0 }] })
  assert.equal(source.entities.getById('lid-tank-lid').show, false)
  assert.equal(JSON.stringify(model), saved)
  overlay.destroy()
})

test('underground transparency is local, restores previous settings on hide, mode switch and destroy', () => {
  const { overlay, globe, source, removed } = fixture()
  const previous = { enabled: true, frontFaceAlpha: .7, backFaceAlpha: .8,
    rectangle: Rectangle.fromDegrees(112, 22, 114, 24), frontFaceAlphaByDistance: new NearFarScalar(1, .5, 1000, 1) }
  Object.assign(globe.translucency, previous)
  overlay.setPresentation({ mode: 'underground', columns: true })
  assert.equal(globe.translucency.frontFaceAlpha, .24)
  assert.ok(globe.translucency.rectangle.width < .01)
  const path = source.entities.getById('tube-p').polylineVolume.positions.getValue(now())
  assert.ok(Cartesian3.distance(path[0], Cartesian3.fromDegrees(113.32, 23.12, -8)) < 1e-8)
  overlay.setActive(false)
  assert.equal(source.show, false)
  assert.equal(globe.translucency.frontFaceAlpha, .7)
  assert.ok(NearFarScalar.equals(globe.translucency.frontFaceAlphaByDistance, previous.frontFaceAlphaByDistance))
  assert.ok(Rectangle.equals(globe.translucency.rectangle, previous.rectangle))
  overlay.setActive(true)
  assert.equal(globe.translucency.frontFaceAlpha, .24)
  overlay.setPresentation({ mode: 'surface', columns: true })
  assert.equal(globe.translucency.frontFaceAlpha, .7)
  assert.equal(source.show, false)
  overlay.setPresentation({ mode: 'underground', columns: true })
  overlay.destroy()
  assert.equal(globe.translucency.frontFaceAlpha, .7)
  assert.ok(removed.includes(source))
  assert.equal(globe.tileLoadProgressEvent.numberOfListeners, 0)
})

test('loaded terrain reanchors display only; an unloaded tile keeps its last known elevation', () => {
  const { overlay, globe, source, terrain, model } = fixture()
  const saved = JSON.stringify(model)
  terrain(25); globe.tileLoadProgressEvent.raiseEvent(0)
  const path = () => source.entities.getById('tube-p').polylineVolume.positions.getValue(now())
  assert.ok(Cartesian3.distance(path()[0], Cartesian3.fromDegrees(113.32, 23.12, 31)) < 1e-8)
  terrain(undefined); globe.tileLoadProgressEvent.raiseEvent(0)
  assert.ok(Cartesian3.distance(path()[0], Cartesian3.fromDegrees(113.32, 23.12, 31)) < 1e-8)
  assert.equal(JSON.stringify(model), saved)
  overlay.destroy()
})

test('top storage nodes are deterministic and bounded without changing or normalizing the data', () => {
  const nodes = Array.from({ length: 40 }, (_, i) => ({ node_id: String(i).padStart(2, '0'), storage_m3: i }))
  const saved = JSON.stringify(nodes)
  const largest = largestStorageNodes(nodes)
  assert.equal(largest.length, 32)
  assert.equal(largest[0].node_id, '39')
  assert.equal(JSON.stringify(nodes), saved)
  assert.equal(storageDisplayHeight(0), 0)
  assert.equal(storageDisplayHeight(Infinity), 0)
  assert.equal(storageDisplayHeight(-1), 0)
  assert.equal(storageDisplayHeight(1e10), 100)
})

test('road flood surfaces use declared road bends only, follow waiting volume and persist after rain stops', () => {
  const { overlay, source, model, frame } = fixture()
  model.network.planning = { layout_basis: 'package_road_profile' }
  const pipe = model.schemes[0].pipes[0]
  Object.assign(pipe, { corridor_basis: 'osm_surface_road', start_node_id: 'a', end_node_id: 'a' })
  model.schemes[0].pipes.push({ ...pipe, id: 'bank', is_proposed_connector: true },
    { ...pipe, id: 'footpath', corridor_basis: 'osm_ground_path' },
    { ...pipe, id: 'unknown', corridor_basis: undefined })
  const saved = JSON.stringify(model)
  overlay.load(model)
  overlay.setPresentation({ mode: 'road-water', columns: false })
  overlay.update('centralized', frame)
  const water = source.entities.getById('road-water-p')
  assert.equal(water.show, true)
  assert.equal(water.polyline.width.getValue(now()), 6)
  assert.equal(water.polyline.distanceDisplayCondition.getValue(now()).near, 1200)
  assert.equal(water.corridor.positions.getValue(now()).length, pipe.geometry.coordinates.length)
  assert.equal(source.entities.getById('road-water-bank'), undefined)
  assert.equal(source.entities.getById('road-water-footpath'), undefined)
  assert.equal(source.entities.getById('road-water-unknown'), undefined)
  assert.equal(source.entities.getById('tube-p').polylineVolume.show.getValue(now()), false)
  overlay.update('centralized', { ...frame, rain_mm_h: 0, junctions: [{ node_id: 'a', storage_m3: 64, over_capacity: false }] })
  assert.equal(water.show, true)
  overlay.update('centralized', { ...frame, junctions: [{ node_id: 'a', storage_m3: 0, over_capacity: false }] })
  assert.equal(water.show, false)
  overlay.setPresentation({ mode: 'raised', columns: false })
  assert.equal(source.entities.getById('road-water-p'), undefined)
  assert.equal(source.entities.getById('tube-p').polylineVolume.show.getValue(now()), true)
  assert.equal(JSON.stringify(model), saved)
  overlay.destroy()
})
