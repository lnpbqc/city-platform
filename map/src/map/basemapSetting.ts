export type LocalMapKind = 'dem' | 'rain' | 'slope'
export type BasemapKind = 'imagery' | 'vector' | 'relief' | LocalMapKind

export function localMap(kind: string | null | undefined): kind is LocalMapKind {
  return kind === 'dem' || kind === 'rain' || kind === 'slope'
}

export const basemapStorageKey = 'city.map.basemap.v1'
type BasemapStorage = Pick<Storage, 'getItem' | 'setItem'>

export function vectorBasemapConfigured(env: { VITE_TIANDITU_KEY?: string; VITE_BASEMAP_PROVIDER?: string }) {
  return !!env.VITE_TIANDITU_KEY?.trim()
}

export function readBasemap(storage: BasemapStorage | undefined, vectorAvailable: boolean, reliefAvailable = false, localMapsAvailable = false): BasemapKind {
  try {
    const saved = storage?.getItem(basemapStorageKey)
    if (localMapsAvailable && localMap(saved)) return saved
    if (vectorAvailable && (saved === 'vector' || (reliefAvailable && saved === 'relief'))) return saved
    return 'imagery'
  }
  catch { return 'imagery' }
}

export function saveBasemap(storage: BasemapStorage | undefined, kind: BasemapKind) {
  try { storage?.setItem(basemapStorageKey, kind) } catch { /* Browser storage may be disabled. */ }
}

export function readAnnotations(storage: BasemapStorage | undefined, kind: BasemapKind): boolean {
  try {
    const value = storage?.getItem(`city.map.annotations.${kind}.v1`)
    return value === '1' ? true : value === '0' ? false : kind === 'vector'
  } catch { return kind === 'vector' }
}

export function saveAnnotations(storage: BasemapStorage | undefined, kind: BasemapKind, enabled: boolean) {
  try { storage?.setItem(`city.map.annotations.${kind}.v1`, enabled ? '1' : '0') } catch { /* Browser storage may be disabled. */ }
}
