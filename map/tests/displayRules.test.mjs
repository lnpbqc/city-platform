import { test } from 'node:test'
import assert from 'node:assert/strict'
import { displayKind, normalizeGeometry, objectDisplayKind, pointCell, pointWeight, poiName } from '../src/map/displayRules.ts'
import { pointStyle } from '../src/map/poi.ts'
import fixtures from './fixtures/displayKinds.json' with { type: 'json' }

test('browser uses the same display-kind contract as indexing and tiling', () => {
  for (const item of fixtures) assert.equal(displayKind(item.geometry, item.properties), item.kind, JSON.stringify(item))
})

test('geometry and semantic content select display kind independently of directory naming', () => {
  const point = { type: 'Point', coordinates: [121, 24] }
  const line = { type: 'LineString', coordinates: [[121, 24], [122, 24]] }
  assert.equal(displayKind(point, { highway: 'traffic_signals' }), 'point')
  assert.equal(displayKind(point, { highway: 'crossing' }), 'point')
  assert.equal(displayKind(point, { highway: 'bus_stop', name: '市政府' }), 'poi')
  assert.equal(displayKind(point, { amenity: 'cafe' }), 'point')
  assert.equal(displayKind(point, { object_type: 'poi', category: '自定义地点' }), 'point')
  assert.equal(displayKind(point, { category: 'motel', name: '河畔旅馆' }), 'poi')
  assert.equal(displayKind(line, { highway: 'primary' }), 'road')
  assert.equal(displayKind(line, { object_type: 'road' }), 'road')
  assert.equal(displayKind(line, { category: '道路' }), 'geometry')
  assert.equal(displayKind(point, { category: '道路' }), 'point')
  assert.equal(objectDisplayKind({ coordinates: [121, 24], properties: {} }), 'point')
})

test('empty normalization preserves valid coordinates and rejects a missing exterior ring', () => {
  const first = [[121, 24], [122, 25]]
  const source = { type: 'MultiLineString', coordinates: [[], first, []] }
  const result = normalizeGeometry(source)
  assert.deepEqual(result, { geometry: { type: 'MultiLineString', coordinates: [first] }, normalized: 2 })
  assert.equal(source.coordinates.length, 3)
  assert.equal(normalizeGeometry({ type: 'MultiLineString', coordinates: [[], []] }).geometry, null)
  assert.throws(() => normalizeGeometry({ type: 'Polygon', coordinates: [[], [[0, 0], [1, 0], [1, 1], [0, 0]]] }), /外环/)
  assert.throws(() => normalizeGeometry({ type: 'Unknown', coordinates: [] }), /几何类型/)
  assert.throws(() => normalizeGeometry({ type: 'Point', coordinates: [], crs: {} }), /crs/)
})

test('ordinary points remain eligible while POI scales, finite weights and wrapped cells are deterministic', () => {
  assert.equal(pointStyle({}, 'point', 10000).eligible, true)
  assert.equal(pointStyle({ amenity: 'cafe', name: '咖啡馆' }, 'poi', 10).eligible, false)
  assert.equal(pointStyle({ amenity: 'cafe', name: '咖啡馆' }, 'poi', 2).eligible, true)
  assert.equal(pointWeight({ importance: Infinity, weight: 5 }), 5)
  assert.equal(pointWeight({ importance: true, weight: '6' }), 6)
  assert.equal(pointWeight({ importance: ' ', weight: '6' }), 6)
  assert.equal(pointWeight({ importance: [], weight: '6' }), 6)
  assert.equal(displayKind({ type: 'Point', coordinates: [121, 24] }, { fclass: 'restaurant' }), 'point')
  assert.equal(pointCell(-180, 24, 10), pointCell(180, 24, 10))
  assert.equal(pointCell(121, 24, 10), pointCell(121, 24, 10))
})

test('POI names skip invalid earlier fields and require place semantics', () => {
  assert.equal(poiName({ 'name:zh': '未命名 POI', '名称': ' ', name: 'Go Vegan' }), 'Go Vegan')
  const geometry = { type: 'MultiPoint', coordinates: [[121, 24]] }
  assert.equal(displayKind(geometry, { amenity: 'cafe', name: '  ' }), 'point')
  assert.equal(displayKind(geometry, { amenity: 'cafe', name: 'Go Vegan' }), 'poi')
  assert.equal(displayKind(geometry, { name: 'Go Vegan' }), 'point')
})

test('structured highway properties do not become scalar place or road tags', () => {
  const point = { type: 'Point', coordinates: [121, 24] }
  const line = { type: 'LineString', coordinates: [[121, 24], [122, 24]] }
  assert.equal(displayKind(point, { highway: ['bus_stop'], name: '站点' }), 'point')
  assert.equal(displayKind(line, { highway: ['primary'] }), 'geometry')
})
