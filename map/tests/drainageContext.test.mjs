import { test } from 'node:test'
import assert from 'node:assert/strict'
import { restoreContextBuildings, topicLayerVisible } from '../src/drainage/sceneContext.ts'
import { RoadWaterMaterial } from '../src/drainage/roadWaterMaterial.ts'
import { roadWaterAppearance } from '../src/drainage/presentationScale.ts'

test('restoring real buildings retries their source, exits 2D and reports resolved load errors as failures', async () => {
  const buildings = [
    { id: 'good', type: '3dtiles', name: '广州CBD', visible: false, opacity: 0, status: 'error', asset_id: 'existing', asset_version: '1', tiles_height_offset_m: 12 },
    { id: 'bad', type: '3dtiles', name: '另一个模型', visible: false, opacity: 1, status: 'idle' },
    { id: 'pipe', type: 'geojson', visible: false },
  ]
  const modes = [], loads = [], appearances = []
  const result = await restoreContextBuildings({
    setMode: value => modes.push(value),
    load: async (layer, options) => { loads.push([layer.id, options]); layer.status = layer.id === 'bad' ? 'error' : 'ready'; layer.error = '瓦片不可读取' },
    appearance: layer => appearances.push(layer.id),
  }, buildings)
  assert.deepEqual(modes, [false])
  assert.deepEqual(loads.map(x => x[0]), ['good', 'bad'])
  assert.ok(loads.every(x => x[1].force))
  assert.deepEqual(appearances, ['good'])
  assert.equal(buildings[0].visible, true)
  assert.equal(buildings[0].opacity, 1)
  assert.equal(buildings[0].tiles_height_offset_m, 12)
  assert.equal(buildings[0].asset_id, 'existing')
  assert.equal(buildings[2].visible, false)
  assert.equal(result.count, 2)
  assert.match(result.failures[0], /另一个模型.*瓦片不可读取/)
})

test('a topic visibility choice survives a late source refresh without revealing reference pipes', () => {
  const layer = { id: 'building', map_visible: false, visible: false }
  const overrides = new Map([['building', true]])
  assert.equal(topicLayerVisible(layer, false, overrides), true)
  assert.equal(topicLayerVisible(layer, true, overrides), false)
  overrides.set('building', false)
  assert.equal(topicLayerVisible({ ...layer, map_visible: true }, false, overrides), false)
  assert.equal(layer.visible, false)
})

test('road water is a fixed finite display encoding that vanishes at zero and saturates safely', () => {
  assert.equal(roadWaterAppearance(0, 0).visible, false)
  assert.equal(roadWaterAppearance(NaN, Infinity).visible, false)
  assert.equal(roadWaterAppearance(-100, -100).visible, false)
  const low = roadWaterAppearance(8, 8), high = roadWaterAppearance(2000, 2000)
  assert.ok(low.visible && high.visible)
  assert.ok(low.width_m < high.width_m && low.lift_m < high.lift_m)
  assert.equal(high.width_m, 32)
  assert.ok(Math.abs(high.lift_m - .8) < 1e-9)
  assert.deepEqual(high, roadWaterAppearance(1e10, 1e10))
})

test('road water uses the bundled Water shader and preserves transparent, animated material semantics', () => {
  const water = new RoadWaterMaterial()
  let changes = 0
  water.definitionChanged.addEventListener(() => changes++)
  const before = water.getValue()
  water.setLevel(1)
  const after = water.getValue()
  assert.equal(water.getType(), 'Water')
  assert.equal(water.isConstant, false)
  assert.equal(changes, 1)
  assert.ok(after.baseWaterColor.alpha > before.baseWaterColor.alpha)
  assert.ok(after.baseWaterColor.alpha < 1)
  assert.equal(after.normalMap, '/cesium/Assets/Textures/waterNormalsSmall.jpg')
  assert.ok(water.equals(water) && !water.equals(new RoadWaterMaterial()))
})
