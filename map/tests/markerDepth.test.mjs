import test from 'node:test'
import assert from 'node:assert/strict'
import { markerDepthOffset, circleMarkerImage } from '../src/map/markerDepth.ts'

test('marker bias scales with screen size and view angle while retaining finite depth', () => {
  assert.equal(markerDepthOffset(20, 1, 1), 1)
  assert.ok(markerDepthOffset(20, 1, 0.4) > 20)
  assert.equal(markerDepthOffset(20, 2, 0.4), 2 * markerDepthOffset(20, 1, 0.4))
  assert.ok(Number.isFinite(markerDepthOffset(20, 1, 0)))
})
test('circle image retains the original fill diameter and outline', () => {
  const svg = decodeURIComponent(circleMarkerImage(16, '#f59e0b', 'white', 3).split(',')[1])
  assert.match(svg, /width="22" height="22"/)
  assert.match(svg, /r="9.5"/)
  assert.match(svg, /stroke-width="3"/)
})

import { Cartesian3, Camera, PerspectiveFrustum } from 'cesium'
import { markerEyeOffset } from '../src/map/markerDepth.ts'

test('2D symbols need no perspective depth bias', () => {
  const result = markerEyeOffset({ mode: 2, globe: { getHeight: () => 0 }, camera: { positionWC: Cartesian3.fromDegrees(113, 22.99, 500), getPixelSize: () => 1 }, canvas: { clientWidth: 800, clientHeight: 600 } }, Cartesian3.fromDegrees(113, 23), 22, true)
  assert.deepEqual(result, Cartesian3.ZERO)
})

function sceneForPixels() {
  const calls = []
  const position = Cartesian3.fromDegrees(113, 23)
  const frustum = new PerspectiveFrustum({ fov: Math.PI / 3, aspectRatio: 4 / 3, near: 1, far: 10000 })
  const camera = { positionWC: Cartesian3.fromDegrees(113, 22.99, 500), frustum, _scene: { pixelRatio: 2 },
    distanceToBoundingSphere: () => 1000,
    getPixelSize(...args) { calls.push(args.slice(1)); return Camera.prototype.getPixelSize.apply(this, args) } }
  const scene = { mode: 3, globe: { getHeight: () => 0 }, camera,
    canvas: { clientWidth: 800, clientHeight: 600 }, drawingBufferWidth: 1600, drawingBufferHeight: 1200 }
  return { scene, position, calls }
}

for (const [owner, field] of [['canvas', 'clientWidth'], ['canvas', 'clientHeight'], ['scene', 'drawingBufferWidth'], ['scene', 'drawingBufferHeight']]) {
  test(`hidden or zero-buffer maps skip marker projection: ${field}`, () => {
    const { scene, position, calls } = sceneForPixels()
    const target = owner === 'canvas' ? scene.canvas : scene
    const previous = target[field]
    target[field] = 0
    assert.deepEqual(markerEyeOffset(scene, position, 22, true, new Cartesian3(1, 2, 3)), Cartesian3.ZERO)
    assert.equal(calls.length, 0)
    target[field] = previous
    assert.ok(markerEyeOffset(scene, position, 22, true).z < 0, 'showing the map restores projection')
  })
}

test('marker projection uses the actual drawing buffer on high-DPI screens', () => {
  const { scene, position, calls } = sceneForPixels()
  assert.ok(Number.isFinite(markerEyeOffset(scene, position, 22, true).z))
  assert.deepEqual(calls, [[1600, 1200]])
})
