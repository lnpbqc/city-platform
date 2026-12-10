import type { MapLayer } from '../layers/types.ts'
import type { MapController } from '../map/mapController.ts'

export function topicLayerVisible(layer: MapLayer, hiddenReference: boolean, overrides: Map<string, boolean>) {
  return !hiddenReference && (overrides.get(layer.id) ?? layer.map_visible ?? layer.visible)
}

/** Retry real, already joined model assets; never replace them with generated buildings. */
export async function restoreContextBuildings(map: Pick<MapController, 'setMode' | 'load' | 'appearance'>, layers: MapLayer[]) {
  map.setMode(false)
  const buildings = layers.filter(layer => layer.type === '3dtiles')
  const outcomes = await Promise.allSettled(buildings.map(async layer => {
    layer.visible = true
    if (layer.opacity <= 0) layer.opacity = 1
    await map.load(layer, { force: true })
    if (layer.status === 'error') throw new Error(layer.error || '模型加载失败')
    layer.visible = true
    map.appearance(layer)
  }))
  return { count: buildings.length, failures: outcomes.flatMap((result, index) => result.status === 'rejected'
    ? [buildings[index]!.name + '：' + (result.reason instanceof Error ? result.reason.message : '模型加载失败')] : []) }
}
