import { test } from 'node:test'
import assert from 'node:assert/strict'
import { heightColor, heightStops, heatmapPixels } from '../src/map/heightHeatmap.ts'

test('height colors use a fixed scale with a saturated upper end', () => {
  assert.deepEqual(heightColor(200), heightColor(1000))
  for (const stop of heightStops)
    assert.deepEqual(heightColor(stop.value), [1, 3, 5].map(i => parseInt(stop.color.slice(i, i + 2), 16)))
  assert.notDeepEqual(heightColor(10), heightColor(60))
})

test('smooth raster preserves empty cells and north-to-south row order', () => {
  const grid = { width: 2, height: 2, heights: [10, null, 100, 200] }
  const { width, height, pixels } = heatmapPixels(grid, 4)
  assert.equal(width, 8); assert.equal(height, 8)
  assert.deepEqual([...pixels.slice(0, 3)], heightColor(10))
  assert.deepEqual([...pixels.slice(-4, -1)], heightColor(200))
  for (let y = 0; y < 4; y++) for (let x = 4; x < 8; x++) assert.equal(pixels[(y * width + x) * 4 + 3], 0)
  assert.equal(pixels[(7 * width + 7) * 4 + 3], 255)
})

test('interpolation leaves a constant field unchanged', () => {
  const { pixels } = heatmapPixels({ width: 2, height: 2, heights: [30, 30, 30, 30] }, 4)
  for (let i = 0; i < pixels.length; i += 4) assert.deepEqual([...pixels.slice(i, i + 4)], [...heightColor(30), 255])
})
