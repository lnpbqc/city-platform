import * as Cesium from 'cesium'
import type { Camera, Cesium3DTileset, CullingVolume, SceneMode } from 'cesium'

// Cesium exports the pass enum and the update hook at runtime, but omits them from its public types.
type TilesPass = { pass: number; cullingVolume?: CullingVolume; camera?: Camera }
type FrameState = { mode: SceneMode; cullingVolume: CullingVolume; camera: Camera }
type TilesetWithPass = Cesium3DTileset & { updateForPass?(frame: FrameState, pass: TilesPass): void }
const lowerPlane = 2

export function keepLowerViewportTiles(tileset: Cesium3DTileset) {
  const target: TilesetWithPass = tileset
  const original = target.updateForPass
  const passes = (Cesium as typeof Cesium & { Cesium3DTilePass?: { RENDER: number; PICK: number } }).Cesium3DTilePass
  if (!original || !passes) return

  const wider = new Cesium.PerspectiveFrustum()
  const volume = new Cesium.CullingVolume()
  target.updateForPass = function (frame, pass) {
    const camera = pass.camera ?? frame.camera
    const frustum = camera.frustum
    const pick = pass.pass === passes.PICK
    if (!this.show || frame.mode !== Cesium.SceneMode.SCENE3D || !(frustum instanceof Cesium.PerspectiveFrustum) ||
        frustum.fov === undefined || (!pick && pass.pass !== passes.RENDER)) {
      return original.call(this, frame, pass)
    }

    const { positionWC, directionWC, upWC } = camera
    const previous = pass.cullingVolume
    // A point pick still uses its own screen rectangle. Use the camera volume to select candidate tiles.
    const base = pick ? frustum.computeCullingVolume(positionWC, directionWC, upWC) : previous ?? frame.cullingVolume
    frustum.clone(wider)
    wider.fov = 2 * Math.atan(Math.tan(frustum.fov / 2) * 1.75)
    volume.planes = base.planes.slice()
    volume.planes[lowerPlane] = wider.computeCullingVolume(positionWC, directionWC, upWC).planes[lowerPlane]!

    pass.cullingVolume = volume
    try { return original.call(this, frame, pass) }
    finally { pass.cullingVolume = previous }
  }
}
