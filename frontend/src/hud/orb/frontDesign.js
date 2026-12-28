// The orb's shipped look (sizes, speeds, amounts), copied from the current main screen's design store
// (lib/frontDesign.js) with its default values unchanged. The owner's live tuning window (FrontDesignWindow:
// sliders saved per browser, "copy numbers" for the developer) is not part of Core 0: the look is the
// default, and colors are kit settings. Same names as the original so the copied orb code reads the same.

export const FRONT_DESIGN_DEFAULTS = Object.freeze({
  particleSize: 1, particleAmount: 1200, particleGlow: 1, particleSpread: 1, coreLight: 0,
  particleIdleSpeed: 1, particleListeningSpeed: 1, particleSpeakingSpeed: 1,
  particleDirection: 'outward',
  orbDiameter: 310, orbThickness: 2.5, orbGlow: 1, orbInnerGlow: 0, orbTraceStrength: 1, orbAxisStrength: 0,
  cyanWaves: 7, goldWaves: 3, waveThickness: 1, waveGlow: 1,
  waveDefinition: 1, waveAmplitude: 1, waveSpread: 1, waveSparkleDensity: 1, waveSparkleBrightness: 1,
  waveDustAmount: 0, waveDustSize: 1.5, waveDustDistance: 0, waveDustSpeed: 1,
  waveIdleSpeed: 1, waveListeningSpeed: 1, waveSpeakingSpeed: 1,
  backgroundLuminance: 1, shaderStrength: 1, backgroundStars: 0, backgroundStarSpread: 1, backgroundHaze: 0
})

export const getFrontDesign = () => FRONT_DESIGN_DEFAULTS
export const useFrontDesign = () => FRONT_DESIGN_DEFAULTS
