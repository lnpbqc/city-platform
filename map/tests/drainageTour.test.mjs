import { test } from 'node:test'
import assert from 'node:assert/strict'
import { Cartesian3, SceneMode } from 'cesium'
import { buildDrainageTour } from '../src/drainage/tourRoute.ts'
import { createDrainageCameraTour, createTourPlayback } from '../src/drainage/cameraTour.ts'

function model(offset = 0) {
  const coordinate = (x, y) => [113.31 + offset + x, 23.12 + y]
  const pipe = (id, x, y) => ({ id, name: id, length_m: 100, corridor_basis: 'osm_surface_road',
    source_properties: { road_names: ['花城大道'] }, catchment_ids: [],
    geometry: { type: 'LineString', coordinates: [coordinate(x, y), coordinate(x + .001, y)] } })
  const geometry = { id: 'centralized', pipes: [pipe('a', .002, .004), pipe('b', .005, .004), pipe('c', .008, .004)],
    outlets: [{ id: 'outlet', name: '南侧江边规划口（假设）', coordinate: coordinate(.004, 0) }] }
  return { boundary: { type: 'Polygon', coordinates: [[coordinate(0, 0), coordinate(.01, 0), coordinate(.01, .01), coordinate(0, .01), coordinate(0, 0)]] },
    schemes: [geometry, { ...geometry, id: 'distributed' }], catchments: [], network: { nodes: [] } }
}
const route = () => buildDrainageTour(model(), 'centralized')

test('tour is repeatable, uses this region and preserves source geometry and simulation parameters', () => {
  const input = model(), before = JSON.stringify(input)
  const shots = buildDrainageTour(input, 'centralized')
  assert.deepEqual(shots, buildDrainageTour(input, 'centralized'))
  assert.equal(shots.length, 7)
  assert.deepEqual(shots.map(shot => shot.id), ['overview', 'street', 'advance', 'city-first', 'city-second', 'outfall', 'return'])
  assert.equal(shots.reduce((sum, shot) => sum + shot.flight_s + shot.hold_s, 0), 40)
  for (const shot of shots) {
    assert.ok(shot.target.every(Number.isFinite))
    assert.ok(shot.target[0] >= 113.31 && shot.target[0] <= 113.32)
    assert.ok(shot.pitch <= -.9 && shot.pitch >= -Math.PI / 2)
    assert.ok(shot.range_m >= 750)
  }
  const moved = buildDrainageTour(model(7), 'centralized')
  assert.ok(Math.abs(moved[0].target[0] - shots[0].target[0] - 7) < 1e-9)
  assert.equal(JSON.stringify(input), before)
})

test('incomplete inputs do not create bogus stops and unsupported metadata does not crash routing', () => {
  const input = model()
  assert.deepEqual(buildDrainageTour(input, 'uploaded'), [])
  assert.deepEqual(buildDrainageTour({ ...input, boundary: { type: 'Point', coordinates: [0, 0] } }, 'centralized'), [])
  assert.deepEqual(buildDrainageTour({ ...input, boundary: { type: 'Polygon', coordinates: [[[0, 0], [0, 0], [0, 0]]] } }, 'centralized'), [])
  input.schemes[0].pipes[0].source_properties.road_names = 'unknown metadata'
  assert.ok(buildDrainageTour(input, 'centralized').length >= 2)
  input.schemes[0].pipes = []
  input.schemes[0].outlets = []
  assert.deepEqual(buildDrainageTour(input, 'centralized').map(shot => shot.id), ['overview', 'return'])
})

function playback(t) {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const flights = [], states = [], cancellations = []
  const player = createTourPlayback({
    fly: (shot, duration, complete, cancel) => flights.push({ shot, duration, complete, cancel }),
    cancel: () => cancellations.push(true),
  }, state => states.push(state))
  return { player, flights, states, cancellations }
}

test('flights run in order, dwell after arrival, finish once, and cannot restart after completion', t => {
  const { player, flights, states, cancellations } = playback(t)
  assert.ok(player.start(route()))
  assert.equal(flights.length, 1)
  for (let i = 0; i < 7; i++) {
    assert.equal(flights.at(-1).shot.id, route()[i].id)
    flights.at(-1).complete()
    t.mock.timers.tick(1999)
    assert.equal(flights.length, i + 1)
    t.mock.timers.tick(1)
  }
  assert.equal(flights.length, 7)
  assert.equal(states.at(-1).reason, 'completed')
  assert.equal(states.at(-1).running, false)
  assert.equal(cancellations.length, 0)
  flights.at(-1).complete()
  t.mock.timers.tick(10000)
  assert.equal(flights.length, 7)
})

test('stopping during flight or dwell cancels only owned work and ignores old completion callbacks', t => {
  const { player, flights, states, cancellations } = playback(t)
  player.start(route())
  const old = flights[0]
  player.stop('manual')
  assert.equal(cancellations.length, 1)
  old.complete()
  t.mock.timers.tick(10000)
  assert.equal(flights.length, 1)
  assert.equal(states.at(-1).reason, 'manual')
  player.start(route())
  flights.at(-1).complete()
  player.stop()
  assert.equal(cancellations.length, 1)
  t.mock.timers.tick(10000)
  assert.equal(flights.length, 2)
})

test('reduced motion uses settled shots, cancelled flights and thrown errors are not success', t => {
  const { player, flights, states } = playback(t)
  player.start(route(), true)
  assert.equal(flights[0].duration, 0)
  assert.equal(states.at(-1).estimated_s, 14)
  flights[0].cancel()
  assert.equal(states.at(-1).reason, 'interrupted')
  player.destroy()
  assert.equal(player.start(route()), false)
  const errors = []
  const broken = createTourPlayback({ fly() { throw new Error('map disposed') }, cancel() {} }, state => errors.push(state))
  broken.start(route())
  assert.equal(errors.at(-1).reason, 'error')
})

function viewer() {
  const document = new EventTarget()
  document.hidden = false
  const canvas = new EventTarget()
  canvas.ownerDocument = document
  canvas.clientWidth = 1280
  const flights = [], sources = []
  let cancels = 0
  const view = { canvas,
    scene: { canvas, mode: SceneMode.SCENE3D, globe: { getHeight: () => 20 }, requestRender() {}, morphTo3D() { this.mode = SceneMode.SCENE3D } },
    camera: { cancelFlight() { cancels++ }, flyToBoundingSphere: (sphere, options) => flights.push({ sphere, ...options }) },
    dataSources: { add(source) { sources.push(source); return Promise.resolve(source) }, remove() {} }, isDestroyed: () => false }
  return { view, flights, sources, canvas, document, cancels: () => cancels }
}

test('map input and Escape take over, old flight callbacks cannot clear newer camera ownership', t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const ctx = viewer(), states = []
  const tour = createDrainageCameraTour(ctx.view)
  assert.ok(tour.start(model(), 'centralized', state => states.push(state)))
  const old = ctx.flights[0]
  ctx.canvas.dispatchEvent(new Event('pointerdown'))
  assert.equal(states.at(-1).reason, 'manual')
  tour.start(model(), 'centralized', state => states.push(state))
  old.complete()
  const before = ctx.cancels()
  ctx.canvas.dispatchEvent(new Event('wheel'))
  assert.equal(ctx.cancels(), before + 1)
  assert.equal(states.at(-1).reason, 'manual')
  tour.start(model(), 'centralized', state => states.push(state))
  const escape = new Event('keydown'); escape.key = 'Escape'
  ctx.document.dispatchEvent(escape)
  assert.equal(states.at(-1).reason, 'manual')
  const count = states.length
  ctx.canvas.dispatchEvent(new Event('pointerdown'))
  assert.equal(states.length, count)
  tour.destroy()
})

test('hidden documents stop and release pending dwell; subsequent maps are not cancelled', t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const ctx = viewer(), states = []
  const tour = createDrainageCameraTour(ctx.view)
  tour.start(model(), 'centralized', state => states.push(state))
  ctx.flights[0].complete()
  const cancels = ctx.cancels()
  ctx.document.hidden = true
  ctx.document.dispatchEvent(new Event('visibilitychange'))
  assert.equal(states.at(-1).reason, 'hidden')
  t.mock.timers.tick(10000)
  assert.equal(ctx.flights.length, 1)
  tour.destroy()
  assert.equal(ctx.cancels(), cancels)
})

