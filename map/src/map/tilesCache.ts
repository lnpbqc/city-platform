type CacheEnv = Record<string, string | boolean | undefined>

export function tilesCacheSettings(env: CacheEnv = {}) {
  const read = (name: string, fallback: number) => {
    const value = Number(env[name] ?? fallback)
    return Number.isSafeInteger(value) && value > 0 ? value * 1024 ** 2 : fallback * 1024 ** 2
  }
  return {
    model: read('VITE_TILES_CACHE_MIB', 1024),
    overflow: read('VITE_TILES_CACHE_OVERFLOW_MIB', 512),
    total: read('VITE_TILES_CACHE_TOTAL_MIB', 2048),
    totalOverflow: read('VITE_TILES_CACHE_TOTAL_OVERFLOW_MIB', 1024),
  }
}

export function tilesCacheBudget(settings: ReturnType<typeof tilesCacheSettings>, count: number) {
  return { cacheBytes: Math.floor(Math.min(settings.model, settings.total / Math.max(1, count))),
    maximumCacheOverflowBytes: Math.floor(Math.min(settings.overflow, settings.totalOverflow / Math.max(1, count))) }
}
