import { test } from 'node:test'
import assert from 'node:assert/strict'
import { eligible, findRoute } from '../src/flood/floodRoute.ts'
const street = (id, nodes, coordinates, extra = {}) => ({ id, geometry: { coordinates }, properties: { nodes, name: id, oneway: 'no', access: 'yes', pending: false, depth_m: 0.1, peak_m: 0.2, ...extra } })
const streets = (extra = {}) => [street('start', ['a','b'], [[114,22],[114.001,22]], extra), street('end', ['b','c'], [[114.001,22],[114.002,22]])]
test('flood eligibility excludes uncertain, deep and restricted streets', () => {
  assert.equal(eligible(streets()[0]), true)
  for (const extra of [{ pending: true }, { peak_m: 0.3 }, { access: 'private' }, { oneway: 'unknown' }])
    assert.equal(eligible(streets(extra)[0]), false)
})
test('flood routes respect direction and disconnected roads', () => {
  assert.ok(findRoute(streets(), 'start', 'end').length)
  assert.ok(findRoute(streets(), 'end', 'start').length)
  assert.ok(findRoute(streets({ oneway: 'yes' }), 'start', 'end').length)
  assert.deepEqual(findRoute(streets({ oneway: 'yes' }), 'end', 'start'), [])
  assert.deepEqual(findRoute(streets({ oneway: '-1' }), 'start', 'end'), [])
  assert.ok(findRoute(streets({ oneway: '-1' }), 'end', 'start').length)
  assert.deepEqual(findRoute(streets({ pending: true }), 'start', 'end'), [])
  assert.deepEqual(findRoute(streets(), 'start', 'missing'), [])
})
