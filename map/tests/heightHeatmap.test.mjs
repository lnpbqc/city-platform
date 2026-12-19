import { test } from 'node:test'
import assert from 'node:assert/strict'
import { heightColor, heightStops, heatmapPixels } from '../src/map/heightHeatmap.ts'

test('height colors use a fixed logarithmic scale ending at 500 metres', () => {
  assert.deepEqual(heightStops.map(stop => stop.value), [0, 5, 15, 40, 100, 200, 500])
  assert.deepEqual(heightColor(500), heightColor(1000))
  assert.notDeepEqual(heightColor(200), heightColor(500))
  for (const stop of heightStops)
    assert.deepEqual(heightColor(stop.value), [1, 3, 5].map(i => parseInt(stop.color.slice(i, i + 2), 16)))
  const logMidpoint = Math.sqrt(6 * 16) - 1
  assert.deepEqual(heightColor(logMidpoint), heightColor(5).map((v, i) => Math.round((v + heightColor(15)[i]) / 2)))
})

test('smooth raster interpolates edge alpha while preserving no-data and north-to-south order', () => {
  const grid = { width: 2, height: 2, heights: [10, null, 100, 200], alpha: [1, 0, 1, 1] }
  const { width, height, pixels } = heatmapPixels(grid, 4)
  assert.equal(width, 8); assert.equal(height, 8)
  assert.deepEqual([...pixels.slice(0, 3)], heightColor(10))
  assert.deepEqual([...pixels.slice(-4, -1)], heightColor(200))
  assert.equal(pixels[(width - 1) * 4 + 3], 0)
  assert.ok(pixels[4 * 4 + 3] > 0 && pixels[4 * 4 + 3] < 255)
  assert.equal(pixels[(7 * width + 7) * 4 + 3], 255)
})

test('interpolation fades coverage without mixing transparent pixels into the height', () => {
  const { width, pixels } = heatmapPixels({ width: 3, height: 1, heights: [30, 30, null], alpha: [1, .5, 0] }, 4)
  const opacity = Array.from({ length: width }, (_, x) => pixels[x * 4 + 3])
  assert.equal(opacity[0], 255)
  assert.equal(opacity.at(-1), 0)
  assert.ok(opacity[5] > 128 && opacity[5] < 255)
  assert.ok(opacity[6] > 0 && opacity[6] < 128)
  assert.deepEqual(opacity, [...opacity].sort((a, b) => b - a))
  for (let x = 0; x < width; x++) if (opacity[x]) assert.deepEqual([...pixels.slice(x * 4, x * 4 + 3)], heightColor(30))
})

test('interpolation leaves a constant field unchanged', () => {
  const { pixels } = heatmapPixels({ width: 2, height: 2, heights: [30, 30, 30, 30] }, 4)
  for (let i = 0; i < pixels.length; i += 4) assert.deepEqual([...pixels.slice(i, i + 4)], [...heightColor(30), 255])
})
