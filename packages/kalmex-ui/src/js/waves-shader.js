// The moving wave background of the stage, copied from the main-screen HUD waves (shader unchanged;
// only comments and the violet-mode uniform name were cleaned up). Kept as its own file so the HUD
// session can compare it line by line with the original.
//
// One addition: the cyan and gold the lines are drawn in follow the kit's two lights.
// iCyanShift / iGoldShift turn each drawn color by the difference between the light now and the light
// the colors were drawn for (tokens.css --k-bg-cyan / --k-bg-cyan-drawn, the same for gold). With the
// shipped settings both are (0, 1, 1) and the colors are used exactly as drawn.

export const WAVES_VS = "attribute vec4 aVertexPosition;void main(){gl_Position=aVertexPosition;}";

export const WAVES_FS = `
  precision highp float;
  uniform vec2 iResolution;
  uniform float iFlow;
  uniform float iShineTime;
  uniform float iVoiceIntensity;
  uniform float iGold;            // 0 = cyan (command center), 1 = gold (original)
  uniform float iViolet;          // 0..1 violet mode: everything above mixed toward violet
  uniform float iAccents;         // gold lines and intermittent light along each line
  uniform float iOpacity;         // base field opacity when accents are enabled
  uniform float iCyanCount, iGoldCount, iWaveThickness, iWaveGlow, iShaderStrength;
  uniform float iWaveDefinition, iWaveAmplitude, iWaveSpread;
  uniform float iSparkleDensity, iSparkleBrightness;
  uniform float iDustAmount, iDustSize, iDustDistance, iDustSpeed;
  uniform float iWaveOrbRadius;   // measured orb radius in screen pixels
  uniform vec3  iCyanShift;       // hue turn, saturation factor, value factor of the cyan light (0,1,1 = as drawn)
  uniform vec3  iGoldShift;       // the same for the gold light
  // -- SYSTEM CHECK - radial waves ---
  // The waves must be MADE by the core, not faded up: the first ring sits close in and each one
  // that follows reaches further, until the horn throws one across the whole screen. Inert unless
  // a check is running (level and burst both 0 -> the rings term evaluates to nothing).
  uniform vec2  iWaveCenter;      // where the orb is, in uv
  uniform float iWaveLevel;       // 0..1 how far the field has reached
  uniform float iWaveBurst;       // 0..1 the horn, decaying across the call
  uniform float iWavePhase;       // accumulated ring travel
  uniform float iWaveActive;      // 1 while a check owns the field, 0 otherwise
  uniform float iWaveRing;       // ring strength - fades out across the settle, separate from the field
  uniform float iFieldOpen;      // 0..1 - the field handed back to normal across the settle

  const float overallSpeed    = 0.11;
  const float gridSmoothWidth = 0.015;
  const float axisWidth       = 0.05;
  const float majorLineWidth  = 0.025;
  const float minorLineWidth  = 0.0125;
  const float majorLineFreq   = 5.0;
  const float minorLineFreq   = 1.0;
  const float scale           = 5.0;
  const float minLineWidth    = 0.025;
  const float maxLineWidth    = 0.32;
  const float lineSpeed       = 1.0 * overallSpeed;
  const float baseAmplitude   = 0.65;
  const float lineFrequency   = 0.14;
  const float warpSpeed       = 0.3 * overallSpeed;
  const float warpFrequency   = 0.4;
  const float warpAmplitude   = 1.6;
  const float offsetFrequency = 0.45;
  const float offsetSpeed     = 1.1 * overallSpeed;
  const float minOffsetSpread = 0.7;
  const float maxOffsetSpread = 2.4;
  const int   linesPerGroup   = 24;

  // line colors are mixed per-frame from iGold (see main): cyan <-> gold

  #define drawCircle(pos, radius, coord) smoothstep(radius + gridSmoothWidth, radius, length(coord - (pos)))
  #define drawSmoothLine(pos, halfWidth, t) smoothstep(halfWidth, 0.0, abs(pos - (t)))
  #define drawCrispLine(pos, halfWidth, t) smoothstep(halfWidth + gridSmoothWidth, halfWidth, abs(pos - (t)))
  #define drawPeriodicLine(freq, width, t) drawCrispLine(freq / 2.0, width, abs(mod(t, freq) - (freq) / 2.0))

  vec3 rgb2hsv(vec3 c) {
    vec4 K = vec4(0.0, -1.0 / 3.0, 2.0 / 3.0, -1.0);
    vec4 p = mix(vec4(c.bg, K.wz), vec4(c.gb, K.xy), step(c.b, c.g));
    vec4 q = mix(vec4(p.xyw, c.r), vec4(c.r, p.yzx), step(p.x, c.r));
    float d = q.x - min(q.w, q.y);
    float e = 1.0e-10;
    return vec3(abs(q.z + (q.w - q.y) / (6.0 * d + e)), d / (q.x + e), q.x);
  }
  vec3 hsv2rgb(vec3 c) {
    vec3 p = abs(fract(c.xxx + vec3(1.0, 2.0 / 3.0, 1.0 / 3.0)) * 6.0 - 3.0);
    return c.z * mix(vec3(1.0), clamp(p - 1.0, 0.0, 1.0), c.y);
  }
  // a drawn color, turned to follow the kit light (exactly as drawn when the light is unchanged)
  vec3 follow(vec3 c, vec3 s) {
    if (s.x == 0.0 && s.y == 1.0 && s.z == 1.0) return c;
    vec3 h = rgb2hsv(c);
    return hsv2rgb(vec3(fract(h.x + s.x), clamp(h.y * s.y, 0.0, 1.0), h.z * s.z));
  }

  float hash(float n) {
    return fract(sin(n) * 43758.5453);
  }

  float random(float t) {
    return (cos(t) + cos(t * 1.3 + 1.3) + cos(t * 1.4 + 1.4)) / 3.0;
  }

  float getPlasmaY(float x, float horizontalFade, float offset, float amp) {
    return random(x * lineFrequency + iFlow * lineSpeed) * horizontalFade * amp + offset;
  }

  void main() {
    vec2 fragCoord = gl_FragCoord.xy;
    vec2 uv = fragCoord.xy / iResolution.xy;

    // Voice intensity - clearly reactive when Kalmex speaks (amplitude + brightness + flow)
    float voiceBoost = iVoiceIntensity;
    // the drawn cyan and gold, following the kit's lights
    vec3 cyLine = follow(vec3(0.06, 0.45, 0.55), iCyanShift), cyCool = follow(vec3(0.03, 0.28, 0.38), iCyanShift);
    vec3 cyShine = follow(vec3(0.20, 0.85, 1.0), iCyanShift), cyDust = follow(vec3(0.22, 0.83, 1.0), iCyanShift);
    vec3 cyGloss = follow(vec3(0.06, 0.42, 0.55), iCyanShift), cyRing = follow(vec3(0.05, 0.52, 0.70), iCyanShift);
    vec3 gdLine = follow(vec3(0.62, 0.40, 0.06), iGoldShift), gdCool = follow(vec3(0.42, 0.27, 0.04), iGoldShift);
    vec3 gdShine = follow(vec3(1.0, 0.72, 0.20), iGoldShift), gdDust = follow(vec3(1.0, 0.73, 0.27), iGoldShift);
    vec3 gdRing = follow(vec3(0.80, 0.52, 0.10), iGoldShift);
    vec4 lineColorBase = mix(mix(vec4(cyLine, 1.0), vec4(gdLine, 1.0), iGold), vec4(0.50, 0.20, 0.78, 1.0), iViolet);
    vec4 lineColorCool = mix(mix(vec4(cyCool, 1.0), vec4(gdCool, 1.0), iGold), vec4(0.26, 0.08, 0.50, 1.0), iViolet);
    float lineAmplitude = baseAmplitude * iWaveAmplitude * (1.0 + voiceBoost * 2.8);
    float brightnessBoost = (1.0 + voiceBoost * 2.2) * (1.0 + iViolet * 0.45);   // violet ribbons run brighter

    vec2 space = (fragCoord - iResolution.xy / 2.0) / iResolution.x * 2.0 * scale;

    float horizontalFade = 1.0 - (cos(uv.x * 6.28) * 0.5 + 0.5);
    float verticalFade   = 1.0 - (cos(uv.y * 6.28) * 0.5 + 0.5);

    // Warp
    space.y += random(space.x * warpFrequency + iFlow * warpSpeed) * warpAmplitude * iShaderStrength * (0.5 + horizontalFade);
    space.x += random(space.y * warpFrequency + iFlow * warpSpeed + 2.0) * warpAmplitude * iShaderStrength * horizontalFade;

    // -- Depth: radial darkening at center (orb area), gold edge glow --
    // UV-space distance from center
    vec2 centerUv = uv - vec2(0.5, 0.48);
    float centerDist = length(centerUv * vec2(1.0, iResolution.x / iResolution.y));
    // Center stays very dark; edges pick up warm gold
    float edgeGlow  = smoothstep(0.15, 0.55, centerDist);
    // Bottom vertical glow - ground-level warmth
    float bottomGlow = smoothstep(0.65, 0.0, uv.y) * 0.35;
    // Upper-corner vignette - slightly cooler/darker
    float cornerDark = smoothstep(0.4, 0.8, length((uv - vec2(0.5, 0.5)) * 1.6));

    // Background: near-pure black, barely warm at edges
    vec4 bgCenter = vec4(0.001, 0.002, 0.003, 1.0);
    vec4 bgEdge   = mix(mix(vec4(0.001, 0.006, 0.010, 1.0), vec4(0.009, 0.005, 0.001, 1.0), iGold), vec4(0.014, 0.004, 0.024, 1.0), iViolet);
    vec4 fragColor = mix(bgCenter, bgEdge, edgeGlow * 0.45 + bottomGlow * 0.6);
    fragColor *= verticalFade * 0.92 + 0.08;
    fragColor.a = 1.0;

    // -- Lines --
    vec4 lines = vec4(0.0);
    vec3 shineAcc = vec3(0.0);
    float shineMask = 0.0;
    vec3 dustAcc = vec3(0.0);
    float dustMask = 0.0;
    for (int l = 0; l < linesPerGroup; l++) {
      if (float(l) >= iCyanCount + iGoldCount) break;
      float normalizedIdx = float(l) / max(iCyanCount + iGoldCount, 1.0);
      float offsetTime     = iFlow * offsetSpeed;
      float offsetPos      = float(l) + space.x * offsetFrequency;
      float rand = random(offsetPos + offsetTime) * 0.5 + 0.5;
      float halfWidth = mix(minLineWidth, maxLineWidth, rand * horizontalFade) * iWaveThickness / 2.0;
      float offset    = random(offsetPos + offsetTime * (1.0 + normalizedIdx)) * mix(minOffsetSpread, maxOffsetSpread, horizontalFade) * iWaveSpread;
      float linePos   = getPlasmaY(space.x, horizontalFade, offset, lineAmplitude);
      float line = drawSmoothLine(linePos, halfWidth, space.y) / 2.0
                 + drawCrispLine(linePos, halfWidth * 0.15 / iWaveDefinition, space.y) * iWaveDefinition;

      if (iAccents < 0.5) {
        float circleX = mod(float(l) + iFlow * lineSpeed, 25.0) - 12.0;
        vec2 circlePos = vec2(circleX, getPlasmaY(circleX, horizontalFade, offset, lineAmplitude));
        line += drawCircle(circlePos, 0.01, space) * 4.0;
      }

      // Depth-tinted color: warmer near bottom, cooler near top-center
      float depthTint = uv.y * 0.4 + normalizedIdx * 0.3;
      vec4  lineColor = mix(lineColorCool, lineColorBase, depthTint);
      float goldLine = iAccents * ((iCyanCount == 7.0 && iGoldCount == 3.0) ? ((l == 1 || l == 5 || l == 8) ? 1.0 : 0.0) : floor((float(l) + 1.0) * iGoldCount / max(iCyanCount + iGoldCount, 1.0)) - floor(float(l) * iGoldCount / max(iCyanCount + iGoldCount, 1.0)));
      vec4 goldColor = mix(vec4(gdCool, 1.0), vec4(gdLine, 1.0), depthTint);
      vec4 violetColor = mix(vec4(0.26, 0.08, 0.50, 1.0), vec4(0.50, 0.20, 0.78, 1.0), depthTint);
      goldColor = mix(goldColor, violetColor, iViolet);
      lineColor = mix(lineColor, goldColor, goldLine);
      lines += line * lineColor * rand;

      if (iAccents > 0.5 && iOpacity > 0.0 && iSparkleDensity > 0.001) {
        // Separate clocks and positions make each line flash independently.
        float shineClock = iShineTime * (0.17 + mod(float(l), 3.0) * 0.012) * iSparkleDensity + float(l) * 0.47;
        float shineCycle = floor(shineClock);
        float shineLife = fract(shineClock);
        float shineOn = step(0.18, hash(shineCycle * 3.1 + float(l) * 9.7));
        float shineSide = hash(shineCycle * 1.7 + float(l) * 4.9) < 0.5 ? -1.0 : 1.0;
        float shineX = shineSide * mix(1.7, 2.8, hash(shineCycle + float(l) * 6.3));
        float px = 2.0 * scale / iResolution.x;
        float shineLen = mix(55.0, 90.0, hash(shineCycle * 2.3 + float(l))) * px;
        float along = (space.x - shineX) / shineLen;
        float shineTime = smoothstep(0.0, 0.08, shineLife) * (1.0 - smoothstep(0.28, 0.50, shineLife));
        float shine = exp(-along * along) * shineTime * shineOn;
        if (iSparkleDensity > 1.5) {
          float clock2 = iShineTime * (0.21 + mod(float(l), 4.0) * 0.013) * iSparkleDensity + float(l) * 0.73;
          float life2 = fract(clock2);
          float side2 = hash(floor(clock2) * 2.1 + float(l) * 6.7) < 0.5 ? -1.0 : 1.0;
          float x2 = side2 * mix(0.35, 2.7, hash(floor(clock2) + float(l) * 3.7));
          float along2 = (space.x - x2) / shineLen;
          shine += exp(-along2 * along2) * smoothstep(0.0, 0.08, life2) * (1.0 - smoothstep(0.24, 0.48, life2)) * min(1.0, iSparkleDensity - 1.5);
        }
        float lineDist = abs(linePos - space.y);
        float shineCore = smoothstep(2.2 * px, 0.0, lineDist);
        float shineGlow = smoothstep(12.0 * px, 0.0, lineDist) * 0.55;
        vec3 shineColor = mix(cyShine, gdShine, max(iGold, goldLine));
        shineColor = mix(shineColor, vec3(0.72, 0.40, 1.0), iViolet);
        shineAcc += (shineColor * shineGlow + mix(shineColor, vec3(1.0), 0.75) * shineCore) * shine * iSparkleBrightness;
        shineMask += (shineGlow + shineCore) * shine * iSparkleBrightness;
      }
      if (iAccents > 0.5 && iOpacity > 0.0 && iDustAmount > 0.0) {
        // Wave dust follows its own wave in every voice mode. Background star
        // points are drawn separately and stay independent of the orb.
        float dustPx = 2.0 * scale / iResolution.x;
        if (abs(space.y - linePos) > (iDustDistance + iDustSize * 5.0) * dustPx) continue;
        for (int d = 0; d < 3; d++) {
            float seed = float(l) * 17.13 + float(d) * 41.71;
            if (hash(seed + 2.4) * 100.0 >= iDustAmount) continue;
            float rate = 0.05 * iDustSpeed * mix(0.72, 1.28, hash(seed + 8.1));
            float dustX = (fract(hash(seed + 3.7) + iShineTime * rate) * 2.0 - 1.0) * scale;
            float side = hash(seed + 5.2) < 0.5 ? -1.0 : 1.0;
            float offsetY = side * hash(seed + 6.6) * iDustDistance * dustPx;
            float radius = max(0.5, iDustSize) * dustPx;
            if (abs(space.x - dustX) > radius * 5.0) continue;
            float dx = (space.x - dustX) / radius;
            float dy = (space.y - linePos - offsetY) / radius;
            float distance2 = dx * dx + dy * dy;
            float point = exp(-distance2 * 1.8);
            float halo = exp(-distance2 * 0.11) * 0.24;
            vec3 dustColor = mix(cyDust, gdDust, max(iGold, goldLine));
            dustColor = mix(dustColor, vec3(0.72, 0.40, 1.0), iViolet);
            dustAcc += (dustColor * halo + mix(dustColor, vec3(1.0), 0.68) * point);
            dustMask += halo + point;
        }
      }
    }

    // Very subtle glossy ring - barely visible
    float glossRing = smoothstep(0.38, 0.42, centerDist) * smoothstep(0.58, 0.42, centerDist);
    fragColor += mix(mix(vec4(cyGloss, 0.0), vec4(gdLine, 0.0), iGold), vec4(0.55, 0.25, 0.85, 0.0), iViolet) * glossRing * 0.03;

    // radial geometry, shared by the field mask and the rings
    float aspect = iResolution.x / max(iResolution.y, 1.0);
    float wdist = length((uv - iWaveCenter) * vec2(aspect, 1.0));

    // -- THE FIELD SPREADS OUT OF THE CORE ---
    // Fading the waves up gives them no origin: they simply appear, which is the one thing that
    // still showed. Masking them to a radius that GROWS from the orb gives them a start - the
    // field is pushed outward across the screen by the same energy that made everything else.
    float fieldMask = 1.0;
    if (iWaveActive > 0.5) {
      float rr = 0.05 + iWaveLevel * 1.55 + iWaveBurst * 0.55;
      fieldMask = mix(smoothstep(rr + 0.22, rr - 0.06, wdist), 1.0, iFieldOpen);
    }
    fragColor += lines * brightnessBoost * fieldMask * iWaveGlow * iShaderStrength;

    // -- RADIAL WAVES, leaving the core ---
    if (iWaveRing > 0.001 || iWaveBurst > 0.001) {
      float dist = wdist;
      // how far the field has got. The first ring is close in; the horn pushes the frontier out
      // past the corners of the screen.
      float reach = 0.10 + iWaveLevel * 0.85 + iWaveBurst * 1.35;
      float env = smoothstep(reach, reach * 0.30, dist);          // nothing exists beyond the front
      float ring = pow(max(sin(dist * 26.0 - iWavePhase * 3.6), 0.0), 3.0) * env;
      // the leading edge is brighter than the rings trailing it - that is what reads as travel
      ring += smoothstep(0.085, 0.0, abs(dist - reach * 0.93)) * (0.55 + iWaveBurst * 1.1);
      ring *= (0.30 + iWaveRing * 0.75 + iWaveBurst * 2.4) * min(1.0, iWaveRing * 3.0 + iWaveBurst);
      fragColor += mix(mix(vec4(cyRing, 0.0), vec4(gdRing, 0.0), iGold), vec4(0.62, 0.30, 0.95, 0.0), iViolet) * ring * 0.15 * iWaveGlow * iShaderStrength;
    }

    // the violet field takes over as this one fades away.
    float violetFade = 1.0 - iViolet;
    if (iAccents > 0.5) {
      // The base keeps its old opacity. Only light bursts gain opacity.
      float orbDistance = length(fragCoord - iWaveCenter * iResolution);
      float clearOfOrb = smoothstep(iWaveOrbRadius + 18.0, iWaveOrbRadius + 60.0, orbDistance);
      float burstMask = fieldMask * clearOfOrb * violetFade;
      vec3 field = fragColor.rgb * iOpacity * violetFade;
      float dustField = fieldMask * violetFade;
      float alpha = clamp(iOpacity + shineMask * burstMask * 0.78 + dustMask * dustField * 0.9, 0.0, 1.0);
      gl_FragColor = vec4(field + shineAcc * burstMask * 0.95 * iWaveGlow * iShaderStrength + dustAcc * dustField * iWaveGlow * iShaderStrength, alpha);
    } else {
      fragColor.rgb *= violetFade;
      gl_FragColor = fragColor;
    }
  }`;
