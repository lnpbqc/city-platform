import {
  Ion,
  createWorldImageryAsync,
  createWorldTerrainAsync,
  TileMapServiceImageryProvider,
  WebMapTileServiceImageryProvider,
  WebMercatorTilingScheme,
  buildModuleUrl,
  Credit,
  type TerrainProvider,
  type Viewer,
  type ImageryLayer,
  type ImageryProvider,
} from 'cesium'
import { ionTerrainConfigured } from './terrainSetting.ts'
import { localMap, type BasemapKind, type LocalMapKind } from './basemapSetting.ts'

type BasemapEnvironment = {
  projectImageryUrl?: string
  VITE_BASEMAP_PROVIDER?: string
  VITE_TIANDITU_KEY?: string
  VITE_CESIUM_ION_TOKEN?: string
  VITE_TIANDITU_MAX_LEVEL?: string
}

/** Owns only base imagery; overlays and terrain are independent of map style. */
export function createBasemapSwitcher(
  viewer: Viewer,
  env: BasemapEnvironment,
  alive: () => boolean,
  onNotice: (message: string) => void,
  createLocal?: (kind: LocalMapKind) => ImageryProvider,
  localScope: () => string = () => '',
  firstLayerIndex = 0,
) {
  let revision = 0
  let activeKind: BasemapKind | undefined
  let active: { layer: ImageryLayer; unsubscribe?: () => void }[] = []
  const cached = new Map<string, typeof active[number]>()
  let disposed = false
  const projectImageryUrl = env.projectImageryUrl?.trim()
  const tianditu = env.VITE_BASEMAP_PROVIDER === 'tianditu'
  const key = env.VITE_TIANDITU_KEY?.trim()
  const token = tianditu ? undefined : env.VITE_CESIUM_ION_TOKEN
  const level = Number(env.VITE_TIANDITU_MAX_LEVEL)
  const maximumLevel = Number.isInteger(level) && level >= 1 && level <= 18 ? level : 18
  type TilePromise = NonNullable<ReturnType<ImageryProvider['requestImage']>>
  const tiles = new Map<string, TilePromise>()
  const pending = new Map<string, TilePromise>()
  let moving = false, settleAt = 0, batchAt = 0, batchCount = 0
  let wakeTimer: ReturnType<typeof setTimeout> | undefined
  let wakeAt = Infinity
  function wake(delay: number) {
    if (!alive() || disposed) return
    const target = Date.now() + delay
    if (wakeTimer !== undefined && wakeAt <= target) return
    clearTimeout(wakeTimer)
    wakeAt = target
    wakeTimer = setTimeout(() => {
      wakeTimer = undefined
      wakeAt = Infinity
      if (alive() && !disposed) viewer.scene.requestRender()
    }, delay)
  }
  const movementCleanup: (() => void)[] = []

  function wmts(layer: string) {
    if (!movementCleanup.length) movementCleanup.push(
      viewer.camera.moveStart.addEventListener(() => { moving = true }),
      viewer.camera.moveEnd.addEventListener(() => { moving = false; settleAt = Date.now() + 180; wake(180) }),
    )
    const provider = new WebMapTileServiceImageryProvider({
      url: `https://t{s}.tianditu.gov.cn/${layer}_w/wmts?tk=${encodeURIComponent(key!)}`,
      layer,
      style: 'default',
      format: 'tiles',
      tileMatrixSetID: 'w',
      tileMatrixLabels: Array.from({ length: 19 }, (_, level) => String(level)),
      tilingScheme: new WebMercatorTilingScheme(),
      minimumLevel: 1,
      maximumLevel: layer === 'ter' || layer === 'cta' ? Math.min(14, maximumLevel) : maximumLevel,
      subdomains: ['0', '1', '2', '3', '4', '5', '6', '7'],
      credit: new Credit('<a href="https://www.tianditu.gov.cn/" target="_blank" rel="noopener">天地图</a>', true),
    })
    const requestImage = provider.requestImage.bind(provider)
    provider.requestImage = (x, y, level, request) => {
      if (!alive() || disposed) return undefined
      const id = `${layer}/${level}/${x}/${y}`
      const cachedTile = tiles.get(id)
      if (cachedTile) {
        tiles.delete(id)
        tiles.set(id, cachedTile)
        return cachedTile
      }
      if (pending.has(id)) return pending.get(id)
      // Return undefined so Cesium retries only tiles that are still needed.
      if (moving || !viewer.canvas.clientWidth || !viewer.canvas.clientHeight) return undefined
      const now = Date.now()
      if (now < settleAt) { wake(settleAt - now); return undefined }
      if (now - batchAt >= 200) { batchAt = now; batchCount = 0 }
      if (batchCount >= 4) { wake(batchAt + 200 - now); return undefined }
      if (pending.size >= 4) return undefined
      const result = requestImage(x, y, level, request)
      if (!result) return undefined
      batchCount++
      const tile = result.then(image => {
        if (image && alive() && !disposed) {
          tiles.set(id, tile)
          if (tiles.size > 128) tiles.delete(tiles.keys().next().value!)
        }
        return image
      }).finally(() => { pending.delete(id); wake(0) })
      pending.set(id, tile)
      return tile
    }
    return provider
  }

  async function setBasemap(kind: BasemapKind, options?: { annotations?: boolean }): Promise<boolean> {
    const request = ++revision
    if (!alive() || disposed) return false
    const local = localMap(kind)
    if (local && !createLocal) return false
    const annotations = !local && (options?.annotations ?? kind === 'vector')
    if ((kind === 'vector' || kind === 'relief' || annotations) && !key) {
      onNotice(`尚未配置 VITE_TIANDITU_KEY，${kind === 'relief' ? '地形晕渲' : kind === 'vector' ? '矢量底图' : '影像注记'}不可用。`)
      return false
    }
    const ids = [kind, ...(annotations ? [kind === 'relief' ? 'cta' : kind === 'vector' ? 'cva' : 'cia'] : [])]
    // Capture the region before comparing layers so two cities never reuse the same raster.
    const scope = local ? localScope() : ''
    const cacheKey = (id: string) => scope ? scope + '/' + id : id
    if (activeKind === kind && active.length === ids.length && ids.every(id => active.includes(cached.get(cacheKey(id))!))) return true
    const current = () => alive() && !disposed && request === revision
    const added = new Map<string, typeof active[number]>()
    try {
      if (token) Ion.defaultAccessToken = token
      for (const id of ids) {
        if (cached.has(cacheKey(id))) continue
        let provider: ImageryProvider
        if (localMap(id)) provider = createLocal!(id)
        else if (id === 'vector') provider = wmts('vec')
        else if (id === 'relief') provider = wmts('ter')
        else if (id === 'cia' || id === 'cva' || id === 'cta') provider = wmts(id)
        else if (projectImageryUrl) provider = await TileMapServiceImageryProvider.fromUrl(projectImageryUrl)
        else if (tianditu && key) provider = wmts('img')
        else provider = token
          ? await createWorldImageryAsync()
          : await TileMapServiceImageryProvider.fromUrl(buildModuleUrl('Assets/Textures/NaturalEarthII'))
        if (!current()) return false
        // Keep all owned imagery below business overlays, including hidden bases.
        const layer = viewer.imageryLayers.addImageryProvider(provider, firstLayerIndex + cached.size + added.size)
        layer.show = false
        const entry: typeof active[number] = { layer }
        added.set(cacheKey(id), entry)
        entry.unsubscribe = provider.errorEvent.addEventListener(() => {
          if (alive() && !disposed && active.includes(entry)) onNotice(local ? '专题瓦片加载失败，请检查本地图层文件。'
            : id === 'imagery' && projectImageryUrl
            ? '项目正射影像瓦片加载失败，请检查瓦片服务和网络。'
            : id !== 'imagery' || tianditu
            ? '天地图瓦片加载失败，请检查 Key 和网络；专题图层仍可操作。'
            : '影像瓦片加载失败，请检查网络或 ion 权限；专题图层仍可操作。')
        })
      }
      for (const [id, entry] of added) cached.set(id, entry)
      for (const entry of active) entry.layer.show = false
      active = ids.map(id => cached.get(cacheKey(id))!)
      for (const entry of active) entry.layer.show = true
      activeKind = kind
      if (kind === 'imagery' && !projectImageryUrl && !token && !(tianditu && key)) onNotice(tianditu
        ? '尚未配置 VITE_TIANDITU_KEY，当前使用内置低分辨率地球影像与椭球地表。'
        : '尚未配置 ion Token，当前使用内置低分辨率地球影像与椭球地表。')
      viewer.scene.requestRender()
      return true
    } catch {
      for (const entry of added.values()) {
        entry.unsubscribe?.()
        if (alive()) viewer.imageryLayers.remove(entry.layer, true)
      }
      if (current()) onNotice(local ? '专题底图不可用，请检查本地文件。'
        : kind === 'imagery' && projectImageryUrl
        ? '项目正射影像不可用，请检查 TMS 地址。'
        : kind !== 'imagery' || tianditu
        ? '天地图底图不可用，请检查 Key、网络或本地底图资源；当前保留原底图。'
        : 'ion 影像不可用，请检查 Token、网络和资源权限；当前保留原底图。')
      return false
    }
  }
  return { setBasemap, getImagerySource() {
    if (activeKind !== 'imagery') throw new Error('请先切换到卫星影像底图')
    const provider = cached.get('imagery')?.layer.imageryProvider
    if (!provider) throw new Error('卫星影像尚未就绪')
    if (!projectImageryUrl && !token && !(tianditu && key)) throw new Error('当前为内置低分辨率地球图，请配置可用的卫星影像源')
    return { provider, id: projectImageryUrl ? '项目正射影像' : tianditu ? '天地图卫星影像' : 'Cesium 世界影像',
      crs: provider.tilingScheme instanceof WebMercatorTilingScheme ? 'EPSG:3857' as const : 'EPSG:4326' as const }
  }, destroy() {
    disposed = true
    revision++
    clearTimeout(wakeTimer)
    movementCleanup.forEach(cleanup => cleanup())
    tiles.clear()
    pending.clear()
    for (const entry of cached.values()) {
      entry.unsubscribe?.()
      viewer.imageryLayers.remove(entry.layer, true)
    }
    cached.clear()
    active = []
  } }
}

/** Resolves world terrain independently from subsequent base imagery switches. */
export async function initializeBasemap(
  viewer: Viewer,
  env: BasemapEnvironment,
  alive: () => boolean,
  onNotice: (message: string) => void,
  switching = createBasemapSwitcher(viewer, env, alive, onNotice),
): Promise<TerrainProvider | undefined> {
  await switching.setBasemap('imagery')
  if (!ionTerrainConfigured(env) || !alive()) return undefined
  try {
    const terrain = await createWorldTerrainAsync()
    if (!alive()) return undefined
    terrain.errorEvent.addEventListener(() => {
      if (alive()) onNotice('地形瓦片加载失败，请检查网络和 ion 权限。')
    })
    return terrain
  } catch {
    if (alive())
      onNotice('ion 地形不可用，当前使用椭球地表；请检查网络和资源权限。')
    return undefined
  }
}
