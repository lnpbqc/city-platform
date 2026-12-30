import { test, mock } from 'node:test'
import assert from 'node:assert/strict'

mock.module('../src/api/api.ts', { namedExports: {
  ApiError: class extends Error {},
  getAssetVersion: async (asset_id, version) => ({ asset_id, version, type: 'geojson', status: 'ready', entry_url: '/data.geojson', source_kind: 'upload' }),
  getLayerTimes: async () => [], getObjects: async () => ({ total: 2 }),
} })
const { prepareSceneLayers } = await import('../src/workspace/sceneLayers.ts')

test('a saved heatmap restores its presentation and legend even without the original catalog layer', async () => {
  const [restored] = await prepareSceneLayers([{
    layer_id: 'heat', name: '高度热图', category: '建筑轮廓与高度',
    asset: { asset_id: 'asset', version: '1.0.0' }, building_display: 'heatmap',
    map_attached: true, map_visible: true, map_opacity: .6, road_max_level: 2, order: 0,
  }], [])
  assert.equal(restored.building_display, 'heatmap')
  assert.equal(restored.opacity, .6)
  assert.equal(restored.unit, '米')
  assert.equal(restored.legend.at(-2).label, '500 米以上')
})
