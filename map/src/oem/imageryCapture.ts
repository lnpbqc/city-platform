import type { ImageryProvider } from 'cesium'
import { Cartographic, Rectangle } from 'cesium'
import type { GeometryDocument } from '../layers/types'
import { captureSize } from './oemState.ts'

export interface ImagerySource { provider: ImageryProvider; id: string; crs: 'EPSG:3857' | 'EPSG:4326' }
export function capturePlan(source: ImagerySource, geometry: GeometryDocument, metersPerPixel: number, maximumLevel?: number) {
  const ring = (geometry.coordinates as number[][][])[0]!
  const longitudes = ring.map(point => point[0]!), latitudes = ring.map(point => point[1]!)
  const west = Math.min(...longitudes), east = Math.max(...longitudes), south = Math.min(...latitudes), north = Math.max(...latitudes)
  if (east - west >= 180 || south <= -85 || north >= 85) throw new Error('当前范围跨越日期变更线或超出支持的影像纬度，请调整选区')
  const provider = source.provider, scheme = provider.tilingScheme
  const minimum = provider.minimumLevel ?? 0, maximum = Math.min(provider.maximumLevel ?? 18, maximumLevel ?? Infinity)
  const level = Math.max(minimum, Math.min(maximum, Math.ceil(Math.log2(40075016.6856 / provider.tileWidth / metersPerPixel))))
  const point = (longitude: number, latitude: number) => Cartographic.fromDegrees(longitude, latitude)
  const northwest = point(west, north), southeast = point(east, south)
  if (provider.rectangle && (!Rectangle.contains(provider.rectangle, northwest) || !Rectangle.contains(provider.rectangle, southeast)))
    throw new Error('选区超出当前影像服务范围')
  const topLeft = scheme.positionToTileXY(northwest, level)
  const bottomRight = scheme.positionToTileXY(southeast, level)
  if (!topLeft || !bottomRight) throw new Error('选区超出当前影像服务范围')
  const width = (bottomRight.x - topLeft.x + 1) * provider.tileWidth
  const height = (bottomRight.y - topLeft.y + 1) * provider.tileHeight
  const size = captureSize(width, height)
  const left = scheme.tileXYToNativeRectangle(topLeft.x, topLeft.y, level)
  const right = scheme.tileXYToNativeRectangle(bottomRight.x, bottomRight.y, level)
  const selectedWidth = source.crs === 'EPSG:4326' ? east - west
    : scheme.projection.project(southeast).x - scheme.projection.project(northwest).x
  const selectedHeight = source.crs === 'EPSG:4326' ? north - south
    : scheme.projection.project(northwest).y - scheme.projection.project(southeast).y
  const selectedPixels = [Math.ceil(selectedWidth * width / (right.east - left.west)),
    Math.ceil(selectedHeight * height / (left.north - right.south))] as const
  const tiles = []
  for (let y = topLeft.y; y <= bottomRight.y; y++) for (let x = topLeft.x; x <= bottomRight.x; x++)
    tiles.push({ tileX: x, tileY: y, x: (x-topLeft.x)*provider.tileWidth, y: (y-topLeft.y)*provider.tileHeight,
      width: provider.tileWidth, height: provider.tileHeight })
  return { ...size, geometry, crs: source.crs, width, height, selectedPixels, tiles, level,
    bounds: [left.west, right.south, right.east, left.north],
    metersPerPixel: 40075016.6856 * Math.cos((north+south)/2 * Math.PI/180) / scheme.getNumberOfXTilesAtLevel(level) / provider.tileWidth,
    source: { provider: source.id, level, credit: provider.credit?.html ?? '' } }
}

class EmptyImageryTileError extends Error {}

export async function captureAvailableTiles(source: ImagerySource, initial: ReturnType<typeof capturePlan>, signal: AbortSignal,
  progress: (done: number, total: number, plan: ReturnType<typeof capturePlan>) => void) {
  let plan = initial
  while (true) {
    signal.throwIfAborted()
    progress(0, plan.tiles.length, plan)
    try {
      const form = await captureTiles(source, plan, signal, (done, total) => progress(done, total, plan))
      return { form, plan }
    } catch (error) {
      signal.throwIfAborted()
      if (!(error instanceof EmptyImageryTileError)) throw error
      if (plan.level <= (source.provider.minimumLevel ?? 0))
        throw new Error('当前影像源在此范围内没有可用影像，请调整范围或检查影像源')
      plan = capturePlan(source, plan.geometry, plan.metersPerPixel, plan.level - 1)
    }
  }
}

export async function captureTiles(source: ImagerySource, plan: ReturnType<typeof capturePlan>, signal: AbortSignal,
  progress: (done: number, total: number) => void) {
  if (plan.blocked) throw new Error('单批超过 6400 万像素，请缩小范围后分批添加')
  const form = new FormData()
  form.append('manifest', JSON.stringify(plan))
  for (const [index, tile] of plan.tiles.entries()) {
    signal.throwIfAborted()
    let image: Awaited<ReturnType<ImageryProvider['requestImage']>>
    for (let attempt = 0; attempt < 80; attempt++) {
      signal.throwIfAborted()
      image = await source.provider.requestImage(tile.tileX, tile.tileY, plan.level)
      if (image) break
      await new Promise(resolve => setTimeout(resolve, 100))
    }
    if (!image) throw new Error('影像瓦片缺失，请稍后重试')
    const discardPolicy = source.provider.tileDiscardPolicy
    if (discardPolicy?.isReady() && discardPolicy.shouldDiscardImage(image as HTMLImageElement))
      throw new EmptyImageryTileError('选区内无可用卫星影像')
    const canvas = document.createElement('canvas')
    canvas.width = tile.width; canvas.height = tile.height
    const context = canvas.getContext('2d')
    if (!context) throw new Error('浏览器无法读取影像')
    let hasValidPixels = false
    try {
      // Cesium flips ImageBitmap pixels for WebGL; Canvas exports need north-up rows.
      if (typeof ImageBitmap !== 'undefined' && image instanceof ImageBitmap) {
        context.translate(0, canvas.height)
        context.scale(1, -1)
      }
      context.drawImage(image as CanvasImageSource, 0, 0)
      const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data
      for (let offset = 3; offset < pixels.length; offset += 4) {
        if (pixels[offset]) { hasValidPixels = true; break }
      }
      if (hasValidPixels) {
        const blob = await new Promise<Blob>((resolve, reject) => canvas.toBlob(value => value ? resolve(value) : reject(new Error('影像瓦片不可读取')), 'image/png'))
        form.append('files', blob, `tile-${index}.png`)
      }
    } catch (error) { throw new Error('当前影像源不允许读取瓦片，请检查源配置：' + String(error)) }
    if (!hasValidPixels) throw new EmptyImageryTileError('选区内无可用卫星影像')
    progress(index + 1, plan.tiles.length)
  }
  signal.throwIfAborted()
  return form
}
