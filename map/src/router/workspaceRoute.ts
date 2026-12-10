export type WorkspacePage = 'map' | 'data' | 'simulation'
export const isDrainageRoute = (hash: string) => /^#\/simulation\/drainage\/?(?:\?.*)?$/.test(hash)
export function readWorkspacePage(hash: string): WorkspacePage {
  return hash === '#/data' ? 'data' : hash.startsWith('#/simulation') ? 'simulation' : 'map'
}
