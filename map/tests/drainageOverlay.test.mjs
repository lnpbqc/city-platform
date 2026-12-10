import { test } from 'node:test'
import assert from 'node:assert/strict'
import { Cartesian3, JulianDate, PolylineArrowMaterialProperty, PolylineDashMaterialProperty } from 'cesium'
import { createDrainageOverlay } from '../src/drainage/mapOverlay.ts'

function fixture(coordinates) {
  const collections = []
  const flights = []
  const viewer = { dataSources: { add(value) { collections.push(value); return Promise.resolve(value) }, remove() {} },
    scene: { requestRender() {} }, camera: { flyToBoundingSphere(sphere, options) { flights.push({ sphere, options }) } }, isDestroyed: () => false }
  const overlay = createDrainageOverlay(viewer)
  const frame = { outflow_m3_s: 0, storage_m3: 10, nodes: [], pipes: [{ pipe_id: 'actual-pipe', outflow_m3_s: .08, over_capacity: false }], junctions: [] }
  const model = { network: { nodes: [] }, catchments: [], schemes: [{ id: 'uploaded', pipes: [{ id: 'actual-pipe',
    geometry: { type: 'LineString', coordinates }, catchment_ids: [] }], outlets: [] }] }
  overlay.load(model)
  overlay.update('uploaded', frame)
  return { overlay, city: collections[0], hydraulic: collections[1], flights, frame, model }
}

test('uploaded boundary renders from exact run coordinates and plan view preserves its location', () => {
  const { overlay, city, hydraulic, flights, frame, model } = fixture([[113.3100, 23.1160], [113.3237, 23.1150]])
  const ring = [[113.31, 23.132], [113.33, 23.129], [113.324, 23.115], [113.31, 23.116], [113.31, 23.132]]
  model.boundary = { type: 'Polygon', coordinates: [ring] }
  overlay.load(model)
  overlay.update('uploaded', frame)
  const boundary = city.entities.getById('network-boundary-0').polyline
  assert.equal(boundary.clampToGround.getValue(JulianDate.now()), true)
  const points = boundary.positions.getValue(JulianDate.now())
  assert.equal(points.length, ring.length)
  for (let i = 0; i < ring.length; i++) assert.ok(Cartesian3.distance(points[i], Cartesian3.fromDegrees(...ring[i], 1)) < 1e-8)
  overlay.focus(true)
  assert.equal(flights.length, 1)
  assert.equal(flights[0].options.offset.heading, 0)
  assert.equal(flights[0].options.offset.pitch, -Math.PI / 2)
  // Camera framing does not alter either the boundary or the network coordinates.
  assert.deepEqual(boundary.positions.getValue(JulianDate.now()), points)
  const vertices = hydraulic.entities.getById('actual-pipe').polyline.positions.getValue(JulianDate.now())
  assert.ok(Cartesian3.distance(vertices[0], Cartesian3.fromDegrees(113.3100, 23.1160, 7)) < 1e-8)
  overlay.destroy()
})

test('image-designed routes preserve bank labels and emphasize only preferred central corridors', () => {
  const { overlay, hydraulic, frame, model } = fixture([[113.321, 23.116], [113.321, 23.112]])
  model.network.planning = { layout_basis: 'package_image_profile' }
  model.schemes[0].pipes[0].routing_weight_factor = .35
  model.schemes[0].outlets = [{ id: 'bank', name: '南侧珠江 S04（图示规划）', map_label: 'S04·总口（假设）',
    coordinate: [113.321, 23.112], catchment_ids: [] }]
  overlay.load(model)
  overlay.update('uploaded', { ...frame, nodes: [{ outlet_id: 'bank', outflow_m3_s: 0, storage_m3: 0 }] })
  const now = JulianDate.now()
  assert.equal(hydraulic.entities.getById('actual-pipe').polyline.width.getValue(now), 8)
  assert.equal(hydraulic.entities.getById('bank').label.text.getValue(now), 'S04·总口（假设）')
  model.schemes[0].pipes[0].routing_weight_factor = 1
  overlay.load(model)
  overlay.update('uploaded', frame)
  assert.equal(hydraulic.entities.getById('actual-pipe').polyline.width.getValue(now), 4)
  overlay.destroy()
})

test('road-designed pipe retains street bends while bank connector is visibly separate', () => {
  const coords = [[113.3157, 23.1219], [113.3158, 23.12195], [113.3159, 23.1218], [113.31585, 23.1205]]
  const { overlay, hydraulic, frame, model } = fixture(coords)
  model.network.analysis_kind = 'planning'
  model.network.planning = { layout_basis: 'package_road_profile' }
  const road = model.schemes[0].pipes[0]
  road.routing_weight_factor = .35
  model.schemes[0].pipes.push({ ...road, id: 'bank-connection', routing_weight_factor: 1, is_proposed_connector: true,
    geometry: { type: 'LineString', coordinates: [coords.at(-1), [113.31585, 23.1204]] } })
  overlay.load(model)
  overlay.update('uploaded', frame)
  const now = JulianDate.now()
  const rendered = hydraulic.entities.getById('actual-pipe').polyline
  assert.equal(rendered.positions.getValue(now).length, 4)
  for (let i = 0; i < coords.length; i++) assert.ok(Cartesian3.distance(rendered.positions.getValue(now)[i], Cartesian3.fromDegrees(...coords[i], 7)) < 1e-8)
  assert.equal(rendered.width.getValue(now), 6)
  assert.ok(hydraulic.entities.getById('bank-connection').polyline.material instanceof PolylineDashMaterialProperty)
  overlay.destroy()
})

test('actual pipe vertices render unchanged and moving particles follow bent segments', () => {
  const coordinates = [[121.56, 25.03], [121.561, 25.0302], [121.561, 25.031]]
  const { overlay, hydraulic } = fixture(coordinates)
  const line = hydraulic.entities.getById('actual-pipe')
  const now = JulianDate.now()
  assert.ok(line.polyline.material instanceof PolylineArrowMaterialProperty)
  const vertices = line.polyline.positions.getValue(now)
  assert.equal(vertices.length, coordinates.length)
  for (let i = 0; i < vertices.length; i++) {
    assert.ok(Cartesian3.distance(vertices[i], Cartesian3.fromDegrees(...coordinates[i], 7)) < 1e-8)
  }
  const particle = hydraulic.entities.getById('flow-actual-pipe-0')
  // Internal transport remains visible even when there is no external outfall flow.
  assert.equal(particle.show, true)
  overlay.animate(0)
  assert.ok(Cartesian3.distance(particle.position.getValue(now), vertices[0]) < 1e-8)
  overlay.animate(1)
  const moved = particle.position.getValue(now)
  assert.ok(Cartesian3.distance(moved, vertices[0]) > 1)
  const a = vertices[0], b = vertices[1]
  const ab = Cartesian3.subtract(b, a, new Cartesian3())
  const ratio = Cartesian3.dot(Cartesian3.subtract(moved, a, new Cartesian3()), ab) / Cartesian3.dot(ab, ab)
  assert.ok(ratio > 0 && ratio < 1)
  assert.ok(Cartesian3.distance(moved, Cartesian3.lerp(a, b, ratio, new Cartesian3())) < 1e-7)
  overlay.destroy()
})

test('switching schemes replaces assumed facilities while preserving real pipe geometry', () => {
  const coordinates = [[121.56, 25.03], [121.561, 25.031]]
  const { overlay, hydraulic, frame, model } = fixture(coordinates)
  const base = model.schemes[0]
  const facility = { id: 'central', node_id: 'downstream', coordinate: coordinates[1], capacity_m3: 100,
    release_capacity_m3_s: .1, name: '集中调蓄点（假设）', basis: 'scenario_assumption' }
  model.schemes = [{ ...base, id: 'centralized', facilities: [facility] },
    { ...base, id: 'distributed', facilities: [{ ...facility, id: 'distributed', node_id: 'upstream', coordinate: coordinates[0] }] }]
  overlay.load(model)
  overlay.update('centralized', { ...frame, facilities: [{ facility_id: 'central', storage_m3: 50, fill_fraction: .5 }] })
  const central = hydraulic.entities.getById('facility-central')
  assert.ok(central)
  assert.equal(central.point.pixelSize.getValue(JulianDate.now()), 11.5)
  assert.ok(central.description.getValue(JulianDate.now()).includes('方案假设'))
  const before = hydraulic.entities.getById('actual-pipe').polyline.positions.getValue(JulianDate.now())
  overlay.update('distributed', { ...frame, facilities: [{ facility_id: 'distributed', storage_m3: 25, fill_fraction: .25 }] })
  assert.equal(hydraulic.entities.getById('facility-central'), undefined)
  assert.ok(hydraulic.entities.getById('facility-distributed'))
  assert.deepEqual(hydraulic.entities.getById('actual-pipe').polyline.positions.getValue(JulianDate.now()), before)
  overlay.destroy()
})

test('reversed geometry reverses particle start, dry pipes hide particles, active state hides both sources', () => {
  const coordinates = [[121.56, 25.03], [121.561, 25.031]]
  const { overlay, hydraulic, frame } = fixture(coordinates.toReversed())
  const particle = hydraulic.entities.getById('flow-actual-pipe-0')
  overlay.animate(0)
  assert.ok(Cartesian3.distance(particle.position.getValue(JulianDate.now()), Cartesian3.fromDegrees(...coordinates[1], 7)) < 1e-8)
  overlay.update('uploaded', { ...frame, pipes: [{ pipe_id: 'actual-pipe', outflow_m3_s: 0, over_capacity: false }] })
  assert.equal(particle.show, false)
  overlay.setActive(false)
  assert.equal(hydraulic.show, false)
  overlay.destroy()
})

test('planning switches actual forests and outfalls; connectors remain dashed and LID is separate', () => {
  const coordinates = [[121.56, 25.03], [121.561, 25.031]]
  const { overlay, hydraulic, frame, model } = fixture(coordinates)
  const now = JulianDate.now()
  model.network.analysis_kind = 'planning'
  const base = model.schemes[0].pipes[0]
  const outlet = { id: 'out-1', name: '规划排口（假设）', coordinate: coordinates[1], catchment_ids: [] }
  const facility = { id: 'lid-1', role: 'distributed_source_control', coordinate: coordinates[0], capacity_m3: 100,
    release_capacity_m3_s: 0, name: 'LID代表点（假设）' }
  model.schemes = [
    { id: 'centralized', topology: 'centralized', pipes: [{ ...base, is_proposed_connector: true }], outlets: [outlet] },
    { id: 'distributed', topology: 'distributed', pipes: [{ ...base, id: 'partition-pipe', subnetwork_id: 'subnetwork-2' }],
      outlets: [outlet, { ...outlet, id: 'out-2', coordinate: coordinates[0] }] },
    { id: 'distributed_lid', topology: 'distributed', pipes: [], outlets: [outlet], facilities: [facility] },
  ]
  overlay.load(model)
  overlay.update('centralized', { ...frame, nodes: [{ outlet_id: 'out-1' }] })
  assert.ok(hydraulic.entities.getById('actual-pipe').polyline.material instanceof PolylineDashMaterialProperty)
  assert.equal(hydraulic.entities.getById('out-1').label.show.getValue(now), true)
  overlay.update('distributed', { ...frame, nodes: [{ outlet_id: 'out-1' }, { outlet_id: 'out-2' }] })
  assert.equal(hydraulic.entities.getById('actual-pipe'), undefined)
  assert.ok(hydraulic.entities.getById('partition-pipe'))
  assert.ok(hydraulic.entities.getById('out-2'))
  overlay.update('distributed_lid', { ...frame, nodes: [{ outlet_id: 'out-1' }], facilities: [{ facility_id: 'lid-1', fill_fraction: .5 }] })
  assert.equal(hydraulic.entities.getById('out-2'), undefined)
  assert.equal(hydraulic.entities.getById('partition-pipe'), undefined)
  assert.ok(hydraulic.entities.getById('facility-lid-1').description.getValue(now).includes('非外排口'))
  overlay.destroy()
})
