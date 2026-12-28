export type Street = {
  id: string
  geometry: { coordinates: number[][] }
  properties: { nodes: string[]; name: string; oneway: string; access: string; pending: boolean; estimate_only?: boolean; depth_m: number | null; peak_m: number | null }
}
type Edge = { from: string; to: string; a: number[]; b: number[]; name: string; length: number; cost: number }
const meters = (a: number[], b: number[]) => 111320 * Math.hypot((a[0]!-b[0]!)*Math.cos((a[1]!+b[1]!)*Math.PI/360), a[1]!-b[1]!)
export function eligible(s: Street) {
  const p = s.properties
  return !p.pending && !p.estimate_only && p.depth_m != null && p.peak_m != null && p.peak_m < .30 && ['yes','permissive','designated'].includes(p.access)
    && ['no','0','false','yes','1','true','-1'].includes(p.oneway)
}
export function findRoute(streets: Street[], start: string, end: string) {
  const graph = new Map<string, Edge[]>()
  const add = (edge: Edge) => {
    const bucket = graph.get(edge.from)
    if (bucket) bucket.push(edge)
    else graph.set(edge.from, [edge])
  }
  for (const street of streets) {
    if (!eligible(street) || street.properties.depth_m == null) continue
    const p = street.properties
    const coords = street.geometry.coordinates
    const nodes = p.nodes
    const depth = street.properties.depth_m * 1000
    const speed = .0009*depth*depth - .5529*depth + 86.9448
    function connect(from: string, to: string, a: number[], b: number[]) {
      const length = meters(a,b)
      const edge = {from,to,a,b,length,cost:length/speed,name:p.name}
      if (p.oneway !== '-1') add(edge)
      if (['-1','no','0','false'].includes(p.oneway)) add({...edge, from:to,to:from,a:b,b:a})
    }
    for (let i=1;i<coords.length;i++) {
      const a=coords[i-1]!, b=coords[i]!
      if ((street.id===start || street.id===end) && i===Math.ceil((coords.length-1)/2)) {
        const anchor=[(a[0]!+b[0]!)/2,(a[1]!+b[1]!)/2]
        connect(nodes[i-1]!,street.id,a,anchor)
        connect(street.id,nodes[i]!,anchor,b)
      } else connect(nodes[i-1]!,nodes[i]!,a,b)
    }
  }
  const distances = new Map([[start,0]])
  const previous = new Map<string, Edge>()
  const queue = [{node:start, cost:0}]
  while (queue.length) {
    const current = queue.pop()!
    if (current.cost !== distances.get(current.node)) continue
    if (current.node === end) break
    for (const edge of graph.get(current.node) ?? []) {
      const cost = current.cost + edge.cost
      if (cost >= (distances.get(edge.to) ?? Infinity)) continue
      distances.set(edge.to,cost)
      previous.set(edge.to,edge)
      let low=0, high=queue.length
      while(low<high) {
        const mid=(low+high)>>>1
        if(queue[mid]!.cost>cost) low=mid+1
        else high=mid
      }
      queue.splice(low,0,{node:edge.to,cost})
    }
  }
  const path: Edge[] = []
  for (let node=end;previous.has(node);) {
    const edge=previous.get(node)!
    path.push(edge)
    node=edge.from
  }
  return path.reverse()
}
