import { test } from 'node:test'
import assert from 'node:assert/strict'
import { isBuildingsRoute, isDrainageRoute, readWorkspacePage } from '../src/router/workspaceRoute.ts'

test('workspace routes distinguish map, direct data entry, and unknown hashes', () => {
  assert.equal(readWorkspacePage('#/map'), 'map')
  assert.equal(readWorkspacePage('#/data'), 'data')
  assert.equal(readWorkspacePage('#/simulation'), 'simulation')
  assert.equal(readWorkspacePage(''), 'map')
  assert.equal(readWorkspacePage('#unknown'), 'map')
})

test('building topic uses a separate route from OEM and drainage', () => {
  assert.equal(readWorkspacePage('#/simulation/buildings'), 'simulation')
  assert.equal(isBuildingsRoute('#/simulation/buildings'), true)
  assert.equal(isBuildingsRoute('#/simulation/buildings/'), true)
  assert.equal(isBuildingsRoute('#/simulation/buildings-preview'), false)
  assert.equal(isBuildingsRoute('#/simulation/oem'), false)
  assert.equal(isBuildingsRoute('#/simulation/drainage'), false)
})

test('drainage topic has an independent entry and does not capture OEM or similar paths', () => {
  for (const hash of ['#/simulation/drainage', '#/simulation/drainage/'])
    assert.equal(isDrainageRoute(hash), true)
  for (const hash of ['#/simulation', '#/simulation/oem', '#/simulation/oem/task-1', '#/simulation/drainage-other', '#/map'])
    assert.equal(isDrainageRoute(hash), false)
})
