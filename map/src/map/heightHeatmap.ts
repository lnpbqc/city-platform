export interface HeightHeatmap {
  bounds: [number, number, number, number] | null
  width: number
  height: number
  heights: (number | null)[]
  cell_size_m: number
  building_count: number
}

export const heightStops = [
  { value: 0, color: '#253494', label: '0 米' },
  { value: 10, color: '#225ea8', label: '10 米' },
  { value: 30, color: '#41b6c4', label: '30 米' },
  { value: 60, color: '#ffff8c', label: '60 米' },
  { value: 100, color: '#fd8d3c', label: '100 米' },
  { value: 200, color: '#bd0026', label: '200 米以上' },
]
const rgb = (hex: string) => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16))
const colors = heightStops.map(stop => rgb(stop.color))

export function heightColor(value: number): number[] {
  const index = heightStops.findIndex(stop => stop.value >= value)
  if (index < 0) return colors[colors.length - 1]!
  if (index === 0) return colors[0]!
  const a = heightStops[index - 1]!, b = heightStops[index]!
  const t = (value - a.value) / (b.value - a.value)
  return colors[index - 1]!.map((v, channel) => Math.round(v + (colors[index]![channel]! - v) * t))
}

export function heatmapPixels(grid: HeightHeatmap, scale = Math.max(1, Math.min(4, Math.floor(2048 / Math.max(grid.width, grid.height))))) {
  const width = grid.width * scale, height = grid.height * scale
  const pixels = new Uint8ClampedArray(width * height * 4)
  for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) {
    // Keep the original no-data mask; interpolate heights before mapping colors.
    if (grid.heights[Math.floor(y / scale) * grid.width + Math.floor(x / scale)] == null) continue
    const sx = Math.max(0, Math.min(grid.width - 1, (x + .5) / scale - .5))
    const sy = Math.max(0, Math.min(grid.height - 1, (y + .5) / scale - .5))
    const x0 = Math.floor(sx), y0 = Math.floor(sy), tx = sx - x0, ty = sy - y0
    let sum = 0, weight = 0
    for (const [xx, yy, w] of [[x0, y0, (1 - tx) * (1 - ty)], [Math.min(x0 + 1, grid.width - 1), y0, tx * (1 - ty)],
      [x0, Math.min(y0 + 1, grid.height - 1), (1 - tx) * ty], [Math.min(x0 + 1, grid.width - 1), Math.min(y0 + 1, grid.height - 1), tx * ty]]) {
      const value = grid.heights[yy! * grid.width + xx!]
      if (value != null) { sum += value * w!; weight += w! }
    }
    if (weight) pixels.set([...heightColor(sum / weight), 255], (y * width + x) * 4)
  }
  return { width, height, pixels }
}

export function heatmapCanvas(grid: HeightHeatmap) {
  const { width, height, pixels } = heatmapPixels(grid)
  const canvas = document.createElement('canvas')
  canvas.width = width; canvas.height = height
  const context = canvas.getContext('2d')
  if (!context) throw new Error('浏览器无法绘制高度热图')
  context.putImageData(new ImageData(pixels, width, height), 0, 0)
  return canvas
}
