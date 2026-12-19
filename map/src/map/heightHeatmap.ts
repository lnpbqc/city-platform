export interface HeightHeatmap {
  bounds: [number, number, number, number] | null
  width: number
  height: number
  heights: (number | null)[]
  alpha?: number[]
  cell_size_m: number
  building_count: number
  height_stats?: { min_m: number; median_m: number; max_m: number; above_200_count: number } | null
}

export const heightStops = [
  { value: 0, color: '#253494', label: '0 米' },
  { value: 5, color: '#225ea8', label: '5 米' },
  { value: 15, color: '#41b6c4', label: '15 米' },
  { value: 40, color: '#ffff8c', label: '40 米' },
  { value: 100, color: '#fd8d3c', label: '100 米' },
  { value: 200, color: '#e75b35', label: '200 米' },
  { value: 500, color: '#bd0026', label: '500 米以上' },
]
const rgb = (hex: string) => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16))
const colors = heightStops.map(stop => rgb(stop.color))
const maxHeight = heightStops[heightStops.length - 1]!.value

export function heightScalePosition(value: number): number {
  return Math.log1p(Math.max(0, Math.min(value, maxHeight))) / Math.log1p(maxHeight)
}

const positions = heightStops.map(stop => heightScalePosition(stop.value))

export function heightColor(value: number): number[] {
  const index = heightStops.findIndex(stop => stop.value >= value)
  if (index < 0) return colors[colors.length - 1]!
  if (index === 0) return colors[0]!
  const a = positions[index - 1]!, b = positions[index]!
  const t = (heightScalePosition(value) - a) / (b - a)
  return colors[index - 1]!.map((v, channel) => Math.round(v + (colors[index]![channel]! - v) * t))
}

export function heatmapPixels(grid: HeightHeatmap, scale = Math.max(1, Math.min(4, Math.floor(2048 / Math.max(grid.width, grid.height))))) {
  const width = grid.width * scale, height = grid.height * scale
  const pixels = new Uint8ClampedArray(width * height * 4)
  for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) {
    // Interpolate coverage and coverage-weighted heights before mapping colors.
    const sx = Math.max(0, Math.min(grid.width - 1, (x + .5) / scale - .5))
    const sy = Math.max(0, Math.min(grid.height - 1, (y + .5) / scale - .5))
    const x0 = Math.floor(sx), y0 = Math.floor(sy), tx = sx - x0, ty = sy - y0
    let sum = 0, weight = 0
    for (const [xx, yy, w] of [[x0, y0, (1 - tx) * (1 - ty)], [Math.min(x0 + 1, grid.width - 1), y0, tx * (1 - ty)],
      [x0, Math.min(y0 + 1, grid.height - 1), (1 - tx) * ty], [Math.min(x0 + 1, grid.width - 1), Math.min(y0 + 1, grid.height - 1), tx * ty]]) {
      const index = yy! * grid.width + xx!
      const value = grid.heights[index]
      if (value != null) {
        const covered = w! * (grid.alpha?.[index] ?? 1)
        sum += value * covered
        weight += covered
      }
    }
    if (weight) pixels.set([...heightColor(sum / weight), Math.round(weight * 255)], (y * width + x) * 4)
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
