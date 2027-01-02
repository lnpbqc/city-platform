export type WorkspacePage = 'map' | 'data' | 'simulation'
export const isDrainageRoute = (hash: string) => /^#\/simulation\/drainage\/?(?:\?.*)?$/.test(hash)
export const isBuildingsRoute = (hash: string) => /^#\/simulation\/buildings\/?(?:\?.*)?$/.test(hash)
export function buildingTaskPath(id?: string) {
  return '#/simulation/buildings' + (id ? '?task=' + encodeURIComponent(id) : '')
}
export function buildingTaskId(hash: string) {
  return isBuildingsRoute(hash) ? new URLSearchParams(hash.split('?')[1]).get('task') ?? '' : ''
}
export function readWorkspacePage(hash: string): WorkspacePage {
  return hash === '#/data' ? 'data' : hash.startsWith('#/simulation') ? 'simulation' : 'map'
}

export const isFloodRoute = (hash: string) => /^#\/simulation\/flood\/?(?:\?.*)?$/.test(hash)
export const isUrbanRepresentationRoute = (hash: string) => /^#\/simulation\/urban-representation\/?(?:\?.*)?$/.test(hash)
export const isOemRoute = (hash: string) => /^#\/simulation\/oem(?:[/?]|$)/.test(hash)
