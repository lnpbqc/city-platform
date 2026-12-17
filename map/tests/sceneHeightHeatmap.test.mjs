import { test, mock } from 'node:test'
import assert from 'node:assert/strict'
import { mapLayer } from '../src/layers/types.ts'

mock.module('../src/api/api.ts', { exports: {
  ApiError: class extends Error {},
  getAssetVersion: async (asset_id, version) => ({ asset_id, version, type: 'geojson', status: 'ready', entry_url: '/data.geojson', source_kind: 'upload' }),
  getLayerTimes: async () => [], getObjects: async () => ({ total: 2 }),
} })
const { captureLayers, prepareSceneLayers } = await import('../src/workspace/sceneLayers.ts')

test('a saved heatmap restores its presentation and legend even without the original catalog layer', async () => {
  const layer = mapLayer({ id: 'heat', type: 'geojson', url: '/data.geojson', name: '高度热图', category: '建筑轮廓与高度', source: '模型',
    asset_id: 'asset', asset_version: '1.0.0', building_display: 'heatmap', map_attached: true, map_opacity: .6 })
  const states = captureLayers([layer])
  const [restored] = await prepareSceneLayers(states, [])
  assert.equal(restored.building_display, 'heatmap')
  assert.equal(restored.opacity, .6)
  assert.equal(restored.unit, '米')
  assert.equal(restored.legend.at(-2).label, '200 米以上')
})
