import { test } from 'node:test'
import assert from 'node:assert/strict'
import { expandBounds, coversBounds, isBuilding, geometryBounds, intersectsBounds, featureMeasure } from '../src/map/buildingCache.ts'
test('building coverage has a margin and handles the antimeridian', () => {
  assert.deepEqual(expandBounds([0, 0, 4, 4]), [-1, -1, 5, 5])
  const expanded = expandBounds([179, 20, -179, 22])
  assert.ok(coversBounds(expanded, [179.5, 20.5, -179.5, 21.5]))
  assert.equal(coversBounds(expanded, [170, 20, 171, 21]), false)
  assert.equal(isBuilding({ geometry: { type: 'Polygon' }, properties: { map_extrude_height_m: 20 } }), true)
  assert.equal(isBuilding({ geometry: { type: 'Polygon' }, properties: { map_extrude_height_m: true } }), false)
  const wrapped = geometryBounds({ type: 'Polygon', coordinates: [[[179, 1], [-179, 1], [-179, 2], [179, 1]]] })
  assert.deepEqual(wrapped, [179, 1, -179, 2])
  assert.equal(intersectsBounds(wrapped, [179.5, 0, -179.5, 3]), true)
  assert.equal(intersectsBounds(wrapped, [-10, 0, 10, 3]), false)
})

test('geometry collections retain bounds and budgets for all members across the date line', () => {
  const geometry = { type: 'GeometryCollection', geometries: [
    { type: 'MultiPoint', coordinates: [[179, 1], [-179, 2]] },
    { type: 'MultiLineString', coordinates: [[[179.5, 0], [-179.5, 3]]] },
    { type: 'MultiPolygon', coordinates: [[[[179, 1], [-179, 1], [-179, 2], [179, 1]]]] },
  ] }
  const result = featureMeasure({ type: 'Feature', id: 'collection', geometry, properties: {} })
  assert.deepEqual(result.bounds, [179, 0, -179, 3])
  assert.equal(result.vertices, 8)
  assert.ok(result.bytes > 0)
  assert.ok(coversBounds(expandBounds([179, 0, -179, 3]), result.bounds))
})
