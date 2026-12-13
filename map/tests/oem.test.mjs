import { test } from 'node:test'
import assert from 'node:assert/strict'
import { captureSize, nestedThematicGroups, oemRoute, sameFrustum } from '../src/oem/oemState.ts'
import * as imageryCapture from '../src/oem/imageryCapture.ts'
const { capturePlan, captureTiles } = imageryCapture
import { WebMercatorTilingScheme, GeographicTilingScheme } from 'cesium'

test('pixel thresholds use exact agreed limits', () => {
  assert.equal(captureSize(4000, 4000).warning, false)
  assert.equal(captureSize(4001, 4000).warning, true)
  assert.equal(captureSize(8000, 8000).blocked, false)
  assert.equal(captureSize(8001, 8000).blocked, true)
})

test('thematic groups use stable IDs instead of arbitrary display names', () => {
  const layers = [{ id: 'a', group_id: '1', group_name: '同名', visible: true },
    { id: 'b', group_id: '1', group_name: '同名', visible: false },
    { id: 'c', group_id: '2', group_name: '同名', visible: false }]
  const groups = nestedThematicGroups(layers)
  assert.equal(groups.length, 2)
  assert.equal(groups[0].visibility, 'mixed')
  assert.equal(groups[1].visibility, false)
  assert.deepEqual(groups[0].layers.map(layer => layer.id), ['a', 'b'])
})

test('subpages preserve task and batch identity without changing main page', () => {
  assert.deepEqual(oemRoute('#/simulation/oem/task-1/compare/batch-2'),
    { page: 'compare', taskId: 'task-1', batchId: 'batch-2' })
  assert.deepEqual(oemRoute('#/simulation/oem/task-1/select'), { page: 'select', taskId: 'task-1' })
  assert.equal(oemRoute('#/simulation').page, 'home')
  assert.equal(oemRoute('#/simulation/oem').page, 'tasks')
})

test('capture preserves the active source projection and original tile coordinates', () => {
  const geometry = { type: 'Polygon', coordinates: [[[113.3, 23], [113.301, 23], [113.301, 23.001], [113.3, 23]]] }
  for (const [crs, tilingScheme] of [['EPSG:3857', new WebMercatorTilingScheme()], ['EPSG:4326', new GeographicTilingScheme()]]) {
    const provider = { tileWidth: 256, tileHeight: 256, minimumLevel: 1, maximumLevel: 18, tilingScheme }
    const result = capturePlan({ provider, crs, id: 'current source' }, geometry, .6)
    assert.equal(result.crs, crs)
    assert.equal(result.source.provider, 'current source')
    assert.ok(result.level <= 18)
    assert.equal(result.width * result.height, result.pixels)
    assert.ok(result.tiles.length > 0)
    assert.ok(result.bounds[2] > result.bounds[0])
    const [width, height] = result.selectedPixels
    assert.ok(width > 0 && width < result.width)
    assert.ok(height > 0 && height < result.height)
    const reduced = capturePlan({ provider, crs, id: 'current source' }, geometry, .6, result.level - 1)
    assert.equal(reduced.geometry, geometry)
    assert.equal(reduced.level, result.level - 1)
    assert.deepEqual(reduced.selectedPixels, [Math.ceil(width / 2), Math.ceil(height / 2)])
  }
})

test('capture rejects provider-discarded placeholders before exporting or uploading any tile', async t => {
  const previousDocument = globalThis.document
  t.after(() => { if (previousDocument === undefined) delete globalThis.document; else globalThis.document = previousDocument })
  globalThis.document = { createElement() { assert.fail('a discarded image must never reach canvas export') } }
  const placeholder = { width: 1, height: 1 }, requests = [], progress = []
  const source = { provider: {
    requestImage: async (...args) => { requests.push(args); return placeholder },
    tileDiscardPolicy: { isReady: () => true, shouldDiscardImage: image => image === placeholder },
  } }
  const plan = { blocked: false, level: 19, tiles: [{ tileX: 10, tileY: 20, x: 0, y: 0, width: 256, height: 256 }] }
  await assert.rejects(captureTiles(source, plan, new AbortController().signal, (done, total) => progress.push([done, total])),
    /选区内无可用卫星影像/)
  assert.deepEqual(requests, [[10, 20, 19]], 'capture must not silently request a lower level')
  assert.deepEqual(progress, [])
})

test('capture rejects fully transparent images even without a discard policy', async t => {
  const previousDocument = globalThis.document
  t.after(() => { if (previousDocument === undefined) delete globalThis.document; else globalThis.document = previousDocument })
  globalThis.document = { createElement() { return { getContext: () => ({ drawImage() {}, getImageData: () => ({ data: new Uint8ClampedArray(16) }) }),
    toBlob() { assert.fail('a fully transparent tile must not be exported') } } } }
  const source = { provider: { requestImage: async () => ({ width: 2, height: 2 }) } }
  const plan = { blocked: false, level: 19, tiles: [{ tileX: 10, tileY: 20, x: 0, y: 0, width: 2, height: 2 }] }
  await assert.rejects(captureTiles(source, plan, new AbortController().signal, () => assert.fail('empty tile cannot count as prepared')),
    /选区内无可用卫星影像/)
})

test('available capture uses real parent tiles and publishes their actual plan without upscaling', async t => {
  const previousDocument = globalThis.document
  t.after(() => { if (previousDocument === undefined) delete globalThis.document; else globalThis.document = previousDocument })
  const discarded = {}, real = {}, requests = [], progress = []
  globalThis.document = { createElement() { return { width: 0, height: 0,
    getContext: () => ({ drawImage(image) { assert.equal(image, real) }, getImageData: () => ({ data: new Uint8ClampedArray([1, 2, 3, 255]) }) }),
    toBlob(done) { done(new Blob(['actual parent tile'])) } } } }
  const source = { id: 'same provider', crs: 'EPSG:3857', provider: { tileWidth: 256, tileHeight: 256,
    minimumLevel: 1, maximumLevel: 20, tilingScheme: new WebMercatorTilingScheme(),
    requestImage: async (x, y, level) => { requests.push([x, y, level]); return level === 19 ? discarded : real },
    tileDiscardPolicy: { isReady: () => true, shouldDiscardImage: image => image === discarded },
  } }
  const geometry = { type: 'Polygon', coordinates: [[[113.3, 23], [113.30001, 23], [113.30001, 23.00001], [113.3, 23]]] }
  const initial = capturePlan(source, geometry, .4)
  assert.equal(initial.level, 19)
  const { plan, form } = await imageryCapture.captureAvailableTiles(source, initial, new AbortController().signal,
    (done, total, candidate) => progress.push([done, total, candidate.level]))
  assert.equal(plan.level, 18)
  assert.equal(plan.source.level, 18)
  assert.equal(plan.source.provider, source.id)
  assert.deepEqual(plan.geometry, geometry)
  assert.equal(plan.metersPerPixel / initial.metersPerPixel, 2)
  assert.deepEqual(JSON.parse(form.get('manifest')), plan)
  assert.equal(form.getAll('files').length, plan.tiles.length)
  assert.deepEqual(requests.filter(row => row[2] === 18), plan.tiles.map(tile => [tile.tileX, tile.tileY, 18]))
  assert.equal(progress.at(-1)[2], 18)
})

test('available capture does not treat network or permission errors as missing levels', async () => {
  const error = new Error('request denied'), requests = []
  const source = { provider: { minimumLevel: 1, requestImage: async (...args) => { requests.push(args); throw error } } }
  const initial = { blocked: false, level: 19, tiles: [{ tileX: 10, tileY: 20, x: 0, y: 0, width: 256, height: 256 }] }
  await assert.rejects(imageryCapture.captureAvailableTiles(source, initial, new AbortController().signal, () => {}), value => value === error)
  assert.equal(requests.length, 1)
})

test('available capture stops at the provider minimum if every level is empty', async () => {
  const placeholder = {}, levels = []
  const source = { id: 'same provider', crs: 'EPSG:3857', provider: { tileWidth: 256, tileHeight: 256,
    minimumLevel: 18, maximumLevel: 20, tilingScheme: new WebMercatorTilingScheme(),
    requestImage: async (_x, _y, level) => { levels.push(level); return placeholder },
    tileDiscardPolicy: { isReady: () => true, shouldDiscardImage: () => true },
  } }
  const geometry = { type: 'Polygon', coordinates: [[[113.3, 23], [113.30001, 23], [113.30001, 23.00001], [113.3, 23]]] }
  await assert.rejects(imageryCapture.captureAvailableTiles(source, capturePlan(source, geometry, .4), new AbortController().signal, () => {}),
    /此范围内没有可用影像/)
  assert.deepEqual(levels, [19, 18])
})

test('cancelling available capture cannot start another level', async () => {
  const abort = new AbortController(), levels = []
  const source = { provider: { minimumLevel: 1,
    requestImage: async (_x, _y, level) => { levels.push(level); abort.abort(); return {} },
    tileDiscardPolicy: { isReady: () => true, shouldDiscardImage: () => true },
  } }
  const initial = { blocked: false, level: 19, tiles: [{ tileX: 10, tileY: 20, x: 0, y: 0, width: 256, height: 256 }] }
  await assert.rejects(imageryCapture.captureAvailableTiles(source, initial, abort.signal, () => {}), { name: 'AbortError' })
  assert.deepEqual(levels, [19])
})

for (const kind of ['bitmap', 'image', 'image without ImageBitmap support']) test(`capture keeps north-up tile pixels and seams for ${kind}`, async t => {
  class Bitmap {
    constructor(rows) { this.rows = rows }
    close() { throw new Error('capture must not close a shared bitmap') }
  }
  const previousDocument = globalThis.document, previousBitmap = globalThis.ImageBitmap
  t.after(() => {
    if (previousDocument === undefined) delete globalThis.document; else globalThis.document = previousDocument
    if (previousBitmap === undefined) delete globalThis.ImageBitmap; else globalThis.ImageBitmap = previousBitmap
  })
  if (kind === 'image without ImageBitmap support') delete globalThis.ImageBitmap
  else globalThis.ImageBitmap = Bitmap
  globalThis.document = { createElement(tag) {
    assert.equal(tag, 'canvas')
    let rows, offset = 0, scale = 1
    return { width: 0, height: 0, getContext(type) {
      assert.equal(type, '2d')
      return {
        translate(_x, y) { offset += y },
        scale(_x, y) { scale *= y },
        drawImage(image) {
          rows = []
          for (const [y, row] of image.rows.entries()) rows[offset + scale * (y + .5) - .5] = [...row]
        },
        getImageData() { return { data: new Uint8ClampedArray([0, 0, 0, 255]) } },
      }
    }, toBlob(done) { done(new Blob([JSON.stringify(rows)])) } }
  } }
  // Four 2x3 tiles form a non-square image with distinct pixels across every seam.
  const expected = Array.from({ length: 6 }, (_, y) => Array.from({ length: 4 }, (_, x) => y * 4 + x))
  const tiles = [], images = []
  for (let y = 0; y < 2; y++) for (let x = 0; x < 2; x++) {
    tiles.push({ tileX: x + 10, tileY: y + 20, x: x * 2, y: y * 3, width: 2, height: 3 })
    const rows = expected.slice(y * 3, y * 3 + 3).map(row => row.slice(x * 2, x * 2 + 2))
    images.push(kind === 'bitmap' ? new Bitmap(rows.toReversed()) : { rows })
  }
  const snapshots = images.map(image => structuredClone(image.rows)), requests = [], progress = []
  const source = { provider: { tileDiscardPolicy: kind === 'image' ? { isReady: () => true, shouldDiscardImage: () => false } : undefined, requestImage(x, y, level) {
    requests.push([x, y, level]); return Promise.resolve(images[(y - 20) * 2 + x - 10])
  } } }
  const plan = { blocked: false, level: 18, width: 4, height: 6, tiles }
  const form = await captureTiles(source, plan, new AbortController().signal, (done, total) => progress.push([done, total]))
  const actual = Array.from({ length: 6 }, () => Array(4))
  for (const [index, file] of form.getAll('files').entries()) {
    const rows = JSON.parse(await file.text()), tile = tiles[index]
    for (const [y, row] of rows.entries()) actual[tile.y + y].splice(tile.x, 2, ...row)
  }
  assert.deepEqual(actual, expected)
  assert.deepEqual(JSON.parse(form.get('manifest')), plan)
  assert.deepEqual(requests, tiles.map(tile => [tile.tileX, tile.tileY, 18]))
  assert.deepEqual(progress, [[1, 4], [2, 4], [3, 4], [4, 4]])
  assert.deepEqual(images.map(image => image.rows), snapshots)
})

test('2D zoom must synchronize even when the camera position does not move', () => {
  assert.equal(sameFrustum({ left: -10, right: 10, top: 5, bottom: -5 },
    { left: -20, right: 20, top: 10, bottom: -10 }), false)
  assert.equal(sameFrustum({ width: 50 }, { width: 100 }), false)
  assert.equal(sameFrustum({ width: 50 }, { width: 50 }), true)
})
