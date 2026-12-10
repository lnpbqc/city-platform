import { Color, Event } from 'cesium'
import type { JulianDate, MaterialProperty } from 'cesium'

/** Cesium's built-in Water shader; its ripples are decoration, not flow velocity. */
export class RoadWaterMaterial implements MaterialProperty {
  readonly isConstant = false
  readonly definitionChanged = new Event()
  private level = 0
  setLevel(value: number) {
    if (this.level === value) return
    this.level = value
    this.definitionChanged.raiseEvent(this)
  }
  getType() { return 'Water' }
  getValue(_time?: JulianDate, result: Record<string, unknown> = {}) {
    result.baseWaterColor = new Color(.025, .52 + this.level * .1, .82, .64 + this.level * .25)
    result.blendColor = new Color(.02, .4, .62, .78)
    result.normalMap = '/cesium/Assets/Textures/waterNormalsSmall.jpg'
    result.frequency = 400
    result.animationSpeed = .012
    result.amplitude = 2
    result.specularIntensity = .4
    return result
  }
  equals(other?: MaterialProperty): boolean { return this === other }
}
