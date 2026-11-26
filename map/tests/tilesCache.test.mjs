import { test } from 'node:test'
import assert from 'node:assert/strict'
import { tilesCacheSettings, tilesCacheBudget } from '../src/map/tilesCache.ts'

test('tiles cache limits are configurable and share the controller total', () => {
  const settings = tilesCacheSettings()
  assert.equal(tilesCacheBudget(settings, 1).cacheBytes, 1024 ** 3)
  assert.equal(tilesCacheBudget(settings, 4).cacheBytes, 512 * 1024 ** 2)
  assert.equal(tilesCacheBudget(settings, 4).maximumCacheOverflowBytes, 256 * 1024 ** 2)
  const larger = tilesCacheSettings({ VITE_TILES_CACHE_MIB: '2048', VITE_TILES_CACHE_TOTAL_MIB: '4096' })
  assert.equal(tilesCacheBudget(larger, 2).cacheBytes, 2 * 1024 ** 3)
  assert.equal(tilesCacheSettings({ VITE_TILES_CACHE_MIB: 'bad' }).model, 1024 ** 3)
})
