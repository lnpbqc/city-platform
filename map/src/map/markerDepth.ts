import { Cartesian3, Cartographic, Ellipsoid, BoundingSphere, SceneMode, type Scene } from 'cesium'

/** Move only the symbol in eye space; the geographic anchor and depth test stay intact. */
export function markerDepthOffset(size: number, metersPerPixel: number, incidence: number) {
  const cosine = Math.min(1, Math.max(0.15, Math.abs(incidence)))
  return metersPerPixel * (1 + size / 2 * Math.sqrt(1 - cosine * cosine) / cosine)
}

export function circleMarkerImage(size: number, fill: string, stroke: string, outline: number) {
  const diameter = size + outline * 2
  return `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="${diameter}" height="${diameter}" viewBox="0 0 ${diameter} ${diameter}"><circle cx="${diameter / 2}" cy="${diameter / 2}" r="${(size + outline) / 2}" fill="${fill}" stroke="${stroke}" stroke-width="${outline}"/></svg>`)}`
}

export function markerEyeOffset(scene: Scene, position: Cartesian3, size: number, clamped: boolean, result = new Cartesian3()) {
  const width = scene.drawingBufferWidth
  const height = scene.drawingBufferHeight
  if (scene.mode !== SceneMode.SCENE3D || !(scene.canvas.clientWidth > 0 && scene.canvas.clientHeight > 0 && width > 0 && height > 0))
    return Cartesian3.clone(Cartesian3.ZERO, result)
  const coordinate = Cartographic.fromCartesian(position)
  if (!coordinate) return Cartesian3.clone(Cartesian3.ZERO, result)
  if (clamped) coordinate.height = scene.globe.getHeight(coordinate) ?? coordinate.height
  const anchor = Cartesian3.fromRadians(coordinate.longitude, coordinate.latitude, coordinate.height)
  const direction = Cartesian3.normalize(Cartesian3.subtract(scene.camera.positionWC, anchor, new Cartesian3()), new Cartesian3())
  const normal = Ellipsoid.WGS84.geodeticSurfaceNormalCartographic(coordinate)
  const mpp = scene.camera.getPixelSize(new BoundingSphere(anchor, 0), width, height)
  result.x = 0
  result.y = 0
  result.z = -markerDepthOffset(size, mpp, Cartesian3.dot(direction, normal))
  return result
}
