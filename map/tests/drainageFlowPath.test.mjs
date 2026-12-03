import { test } from 'node:test'
import assert from 'node:assert/strict'
import { cumulativeLengths, locateProgress } from '../src/drainage/flowPath.ts'

test('unequal bent pipe segments use physical progress and retain bends', () => {
  const path = [{ x: 0, y: 0, z: 0 }, { x: 9, y: 0, z: 0 }, { x: 9, y: 1, z: 0 }]
  assert.deepEqual(cumulativeLengths(path), [0, 9, 10])
  assert.deepEqual(locateProgress(.5, cumulativeLengths(path)), { index: 0, ratio: 5 / 9 })
  assert.equal(locateProgress(.95, cumulativeLengths(path)).index, 1)
  const reversed = cumulativeLengths(path.toReversed())
  assert.equal(locateProgress(.05, reversed).index, 0)
  assert.equal(locateProgress(.5, reversed).index, 1)
})

test('repeated vertices and exact endpoints stay finite', () => {
  const lengths = [0, 0, 10]
  assert.deepEqual(locateProgress(0, lengths), { index: 1, ratio: 0 })
  assert.deepEqual(locateProgress(1, lengths), { index: 1, ratio: 1 })
})
