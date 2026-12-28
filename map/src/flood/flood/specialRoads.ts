import type futian from './futian.json'

// A reviewed covered street with a grade keeps it even if its depth is withheld.
export function specialReason(level: number, structure: string, cover: string, check?: string) {
  if (level !== 0) return ''
  if (structure === 'bridge') return '该街段位于桥梁或高架道路上，地表水深无法可靠反映桥面积水。'
  if (structure === 'tunnel') return '该街段位于隧道内，地表水深无法可靠反映隧道内积水。'
  if (structure === 'layer') return '该街段与地表处于不同层级，地表水深难以反映路面积水。'
  if (cover === 'yes') return '该街段上方有覆盖结构，难以确定实际降雨和排水情况。'
  if (cover === 'limited') return '该街段上方有部分覆盖结构，难以确定实际降雨和排水情况。'
  if (check === 'underpass') return '该街段涉及隧道或下穿道路，地表模拟难以反映地下排水和积水情况。'
  if (check === 'level_mismatch') return '该街段的道路层级可能与模拟地表不一致，难以确定实际路面积水。'
  if (check === 'layered_basin') return '该街段位于多层道路重叠的低洼区域，模拟积水可能出现在其他层级。'
  return ''
}

export function createFutianLayer(base: typeof futian) {
  return {
    ...base,
    features: base.features.map(f => {
      const p = f.properties
      return { ...f, properties: { ...p, specialReason: specialReason(p.level, p.structure, p.cover_type) } }
    }),
  }
}
