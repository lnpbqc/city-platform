import assert from 'node:assert/strict'
import { test } from 'node:test'
import { Cartesian3, Cesium3DTilePass, PerspectiveFrustum, SceneMode } from 'cesium'
import { keepLowerViewportTiles } from '../src/map/tilesLowerGuard.ts'

function setup() {
  const frustum = new PerspectiveFrustum({ fov: Math.PI / 3, aspectRatio: 4 / 3, near: 1, far: 1000 })
  const camera = { frustum, positionWC: Cartesian3.ZERO, directionWC: Cartesian3.UNIT_X, upWC: Cartesian3.UNIT_Z }
  const volume = frustum.computeCullingVolume(camera.positionWC, camera.directionWC, camera.upWC)
  const frame = { mode: SceneMode.SCENE3D, camera, cullingVolume: volume }
  const calls = []
  const tileset = { show: true, updateForPass(_frame, pass) {
    calls.push(pass.cullingVolume?.planes.map(plane => plane.clone()))
  } }
  keepLowerViewportTiles(tileset)
  return { frame, tileset, calls, volume, frustum }
}

test('render and ordinary pick extend only the lower tile selection plane', () => {
  const { frame, tileset, calls, volume, frustum } = setup()
  const pickFrustum = new PerspectiveFrustum({ fov: .02, aspectRatio: 1, near: 1, far: 1000 })
  const pickVolume = pickFrustum.computeCullingVolume(frame.camera.positionWC, frame.camera.directionWC, frame.camera.upWC)
  const render = { pass: Cesium3DTilePass.RENDER }
  const pick = { pass: Cesium3DTilePass.PICK, cullingVolume: pickVolume }
  const original = volume.planes.map(plane => plane.clone())
  tileset.updateForPass(frame, render)
  tileset.updateForPass(frame, pick)

  assert.deepEqual(calls[0], calls[1])
  const expanded = calls[0]
  for (const index of [0, 1, 3, 4, 5]) assert.deepEqual(expanded[index], original[index])
  const bottomSlope = plane => plane.x / plane.z
  assert.ok(Math.abs(bottomSlope(expanded[2]) / bottomSlope(original[2]) - 1.75) < 1e-12)
  assert.deepEqual(volume.planes, original)
  assert.equal(frustum.fov, Math.PI / 3)
  assert.equal(render.cullingVolume, undefined)
  assert.equal(pick.cullingVolume, pickVolume)
})

test('nonperspective views, hidden tilesets, and other passes keep Cesium culling', () => {
  const { frame, tileset, calls, volume } = setup()
  for (const pass of [Cesium3DTilePass.SHADOW, Cesium3DTilePass.PRELOAD_FLIGHT, Cesium3DTilePass.MOST_DETAILED_PICK]) {
    tileset.updateForPass(frame, { pass, cullingVolume: volume })
  }
  const render = { pass: Cesium3DTilePass.RENDER, cullingVolume: volume }
  tileset.updateForPass({ ...frame, mode: SceneMode.SCENE2D }, render)
  tileset.updateForPass({ ...frame, camera: { ...frame.camera, frustum: {} } }, render)
  tileset.show = false
  tileset.updateForPass(frame, render)
  assert.equal(calls.length, 6)
  for (const planes of calls) assert.deepEqual(planes, volume.planes)
})
