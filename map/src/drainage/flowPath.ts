/** Distance-based progress preserves all bends and skips zero-length segments. */
export function cumulativeLengths(path: { x: number; y: number; z: number }[]) {
  const result = [0]
  for (let index = 1; index < path.length; index++) {
    const a = path[index - 1]!, b = path[index]!
    result.push(result[index - 1]! + Math.hypot(b.x - a.x, b.y - a.y, b.z - a.z))
  }
  return result
}

export function locateProgress(fraction: number, lengths: number[]) {
  const target = Math.max(0, Math.min(1, fraction)) * (lengths.at(-1) ?? 0)
  for (let index = 0; index < lengths.length - 1; index++) {
    const segment = lengths[index + 1]! - lengths[index]!
    if (segment > 0 && target <= lengths[index + 1]!) return { index, ratio: (target - lengths[index]!) / segment }
  }
  return { index: Math.max(0, lengths.length - 2), ratio: 1 }
}
