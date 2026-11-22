import test from 'node:test'
import assert from 'node:assert/strict'
import { Cartesian3, Event } from 'cesium'
import { createMarkerOcclusion } from '../src/map/markerOcclusion.ts'
const tick = () => new Promise(resolve => setTimeout(resolve, 30))
function setup(models = true, extra = {}) {
  const events = { moveStart: new Event(), moveEnd: new Event(), changed: new Event() }
  const anchor = Cartesian3.fromDegrees(113, 23)
  const camera = Cartesian3.fromDegrees(113, 22.99, 500)
  const symbols = [{ id: 'first' }, { id: 'second' }]
  const calls = []
  let hit
  let renders = 0
  const scene = { mode: 3, camera: { ...events, positionWC: camera }, globe: { getHeight: () => 0, pick: () => undefined },
    canvas: { clientWidth: 800, clientHeight: 600 }, drawingBufferWidth: 800, drawingBufferHeight: 600,
    requestRender: () => renders++, pickFromRay: (ray, excluded) => { calls.push(excluded); return hit } }
  const guard = createMarkerOcclusion(scene, { hasModels: () => models, symbols: () => symbols, active: entity => symbols.includes(entity), ...extra })
  return { guard, scene, anchor, symbols, calls, events, setHit: value => { hit = value }, renders: () => renders }
}

test('hiding a queued map skips geometry readiness and ray picks until shown', async () => {
  let checks = 0
  const s = setup(true, { ready: () => { checks++; return true } })
  s.guard.allowed(s.symbols[0], s.anchor, true)
  s.scene.canvas.clientWidth = 0
  await tick()
  assert.equal(checks, 0)
  assert.equal(s.calls.length, 0)
  assert.equal(s.guard.allowed(s.symbols[0], s.anchor, true), false)
  s.scene.canvas.clientWidth = 800
  s.guard.allowed(s.symbols[0], s.anchor, true)
  await tick()
  assert.equal(s.calls.length, 1)
  assert.equal(s.guard.allowed(s.symbols[0], s.anchor, true), true)
  s.guard.destroy()
})
test('uncached symbols use zero bias, then keep the original anchor occlusion cached', async () => {
  const s = setup()
  assert.equal(s.guard.allowed(s.symbols[0], s.anchor, true), false)
  await tick()
  assert.equal(s.guard.allowed(s.symbols[0], s.anchor, true), true)
  assert.deepEqual(s.calls, [s.symbols], 'exclude every symbol from model picking')
  s.guard.allowed(s.symbols[0], s.anchor, true)
  await tick()
  assert.equal(s.calls.length, 1, 'cached callbacks perform no extra ray picks')
  s.setHit({ position: Cartesian3.lerp(s.anchor, s.scene.camera.positionWC, .02, new Cartesian3()) })
  s.guard.invalidate()
  assert.equal(s.guard.allowed(s.symbols[0], s.anchor, true), false)
  await tick()
  assert.equal(s.guard.allowed(s.symbols[0], s.anchor, true), false)
  s.guard.destroy()
})
test('terrain-only scenes skip GPU model picks and moving cameras keep bias off', async () => {
  const s = setup(false)
  s.guard.allowed(s.symbols[0], s.anchor, true)
  await tick()
  assert.equal(s.guard.allowed(s.symbols[0], s.anchor, true), true)
  assert.equal(s.calls.length, 0)
  s.events.moveStart.raiseEvent()
  assert.equal(s.guard.allowed(s.symbols[0], s.anchor, true), false)
  s.events.moveEnd.raiseEvent()
  s.guard.allowed(s.symbols[0], s.anchor, true)
  await tick()
  assert.equal(s.guard.allowed(s.symbols[0], s.anchor, true), true)
  s.guard.destroy()
})
test('removed entities and destroyed or invalidated work never execute stale picks', async () => {
  const s = setup()
  s.guard.allowed(s.symbols[0], s.anchor, true)
  s.symbols.splice(0, 1)
  await tick()
  assert.equal(s.calls.length, 0)
  s.guard.allowed(s.symbols[0], s.anchor, true)
  s.guard.invalidate()
  await tick()
  assert.equal(s.calls.length, 0)
  s.guard.allowed(s.symbols[0], s.anchor, true)
  s.guard.destroy()
  await tick()
  assert.equal(s.calls.length, 0)
})

test('geometry readiness delays picking and removed pending work stops readiness polling', async () => {
  let ready = false
  let checks = 0
  const s = setup(true, { ready: () => { checks++; s.guard.allowed(s.symbols[0], s.anchor, true); return ready } })
  s.guard.allowed(s.symbols[0], s.anchor, true)
  await tick()
  assert.equal(s.calls.length, 0)
  ready = true
  await tick()
  assert.equal(s.calls.length, 1, 'reentrant property evaluation does not duplicate scheduled batches')
  ready = false
  s.guard.invalidate()
  s.guard.allowed(s.symbols[0], s.anchor, true)
  s.symbols.length = 0
  await tick()
  const stoppedAt = checks
  await tick()
  assert.equal(checks, stoppedAt, 'no readiness timer survives removal of the last queued symbol')
  s.guard.destroy()
})
test('queued work does not run in 2D and picking failures keep the bias off', async () => {
  const s = setup()
  s.guard.allowed(s.symbols[0], s.anchor, true)
  s.scene.mode = 2
  await tick()
  assert.equal(s.calls.length, 0)
  s.scene.mode = 3
  s.scene.pickFromRay = () => { throw new Error('unsupported') }
  s.guard.invalidate()
  s.guard.allowed(s.symbols[0], s.anchor, true)
  await tick()
  assert.equal(s.guard.allowed(s.symbols[0], s.anchor, true), false)
  s.guard.destroy()
})
test('a batch checks at most four symbols and prioritizes the selected symbol', async () => {
  const s = setup()
  while (s.symbols.length < 7) s.symbols.push({ id: `symbol-${s.symbols.length}` })
  const positions = s.symbols.map((_, i) => Cartesian3.fromDegrees(113 + i * .001, 23))
  const directions = []
  s.scene.pickFromRay = ray => { directions.push(Cartesian3.clone(ray.direction)); return undefined }
  s.symbols.forEach((entity, i) => s.guard.allowed(entity, positions[i], true, i === 6))
  await new Promise(resolve => setTimeout(resolve, 0))
  assert.equal(directions.length, 4)
  const expected = Cartesian3.normalize(Cartesian3.subtract(positions[6], s.scene.camera.positionWC, new Cartesian3()), new Cartesian3())
  assert.ok(Cartesian3.equalsEpsilon(directions[0], expected, 1e-10))
  await tick()
  assert.equal(directions.length, 7)
  s.guard.destroy()
})
