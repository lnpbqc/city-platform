import {
  Cesium3DTileStyle, CustomShader, CustomShaderTranslucencyMode, UniformType, type Cesium3DTileset,
} from 'cesium'

export function savedBrightness(tileset: Cesium3DTileset): number {
  const value = tileset.extras?.city_platform_brightness_percent
  return Number.isInteger(value) && value >= 50 && value <= 200 ? value : 100
}

export function clearBrightnessShader(tileset: Cesium3DTileset) {
  const shader = tileset.customShader
  if (!shader) return
  tileset.customShader = undefined
  shader.destroy()
}

export function applyTilesAppearance(tileset: Cesium3DTileset, opacity: number, percent: number) {
  if (percent === 100) {
    clearBrightnessShader(tileset)
    tileset.style = new Cesium3DTileStyle({ color: `color('white', ${opacity})` })
    return
  }

  // Cesium does not guarantee that a tile style and a custom shader compose.
  // Apply opacity here as well, rebuilding only when the render pass changes.
  const mode = opacity < 1 ? CustomShaderTranslucencyMode.TRANSLUCENT : CustomShaderTranslucencyMode.INHERIT
  if (tileset.customShader?.translucencyMode === mode) {
    tileset.customShader.setUniform('u_modelBrightness', percent / 100)
    tileset.customShader.setUniform('u_modelOpacity', opacity)
    return
  }
  clearBrightnessShader(tileset)
  tileset.style = undefined
  tileset.customShader = new CustomShader({
    translucencyMode: mode,
    uniforms: {
      u_modelBrightness: { type: UniformType.FLOAT, value: percent / 100 },
      u_modelOpacity: { type: UniformType.FLOAT, value: opacity },
    },
    fragmentShaderText: `
      void fragmentMain(FragmentInput fsInput, inout czm_modelMaterial material) {
        // Approximate a display-space brightness slider in linear material space.
        float gain = u_modelBrightness * u_modelBrightness;
        material.diffuse *= gain;
        material.emissive *= gain;
        material.alpha *= u_modelOpacity;
      }
    `,
  })
}
