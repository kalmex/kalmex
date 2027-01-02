// The drawing of the moving waves behind every screen (background.js runs it).
//
// The cyan and gold the lines are drawn in follow the kit's two lights: iCyanShift / iGoldShift turn each drawn color
// by the difference between the light now and the light the colors were drawn for (tokens.css --k-bg-cyan /
// --k-bg-cyan-drawn, the same for gold). With the shipped settings both are (0, 1, 1): the colors as drawn.

export const WAVES_VS = "attribute vec4 aVertexPosition;void main(){gl_Position=aVertexPosition;}";

export const WAVES_FS = `
  precision highp float;
  uniform vec2 iResolution;
  uniform float iFlow;            // the lines' own time
  uniform float iShineTime;       // seconds, for the light bursts along the lines
  uniform float iOpacity;         // the field's opacity; only light bursts are stronger
  uniform float iCyanCount, iGoldCount;
  uniform vec2  iOrbCenter;       // where the orb is, in uv, and its radius in screen pixels: no burst shines over it
  uniform float iOrbRadius;
  uniform vec3  iCyanShift;       // hue turn, saturation factor, value factor of the cyan light (0,1,1 = as drawn)
  uniform vec3  iGoldShift;       // the same for the gold light

  const float overallSpeed    = 0.11;
  const float gridSmoothWidth = 0.015;
  const float scale           = 5.0;
  const float minLineWidth    = 0.025;
  const float maxLineWidth    = 0.32;
  const float lineSpeed       = 1.0 * overallSpeed;
  const float lineAmplitude   = 0.65;
  const float lineFrequency   = 0.14;
  const float warpSpeed       = 0.3 * overallSpeed;
  const float warpFrequency   = 0.4;
  const float warpAmplitude   = 1.6;
  const float offsetFrequency = 0.45;
  const float offsetSpeed     = 1.1 * overallSpeed;
  const float minOffsetSpread = 0.7;
  const float maxOffsetSpread = 2.4;
  const int   linesPerGroup   = 24;

  #define drawSmoothLine(pos, halfWidth, t) smoothstep(halfWidth, 0.0, abs(pos - (t)))
  #define drawCrispLine(pos, halfWidth, t) smoothstep(halfWidth + gridSmoothWidth, halfWidth, abs(pos - (t)))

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

  float getPlasmaY(float x, float horizontalFade, float offset) {
    return random(x * lineFrequency + iFlow * lineSpeed) * horizontalFade * lineAmplitude + offset;
  }

  void main() {
    vec2 fragCoord = gl_FragCoord.xy;
    vec2 uv = fragCoord.xy / iResolution.xy;

    // the drawn cyan and gold, following the kit's lights
    vec3 cyLine = follow(vec3(0.06, 0.45, 0.55), iCyanShift), cyCool = follow(vec3(0.03, 0.28, 0.38), iCyanShift);
    vec3 cyShine = follow(vec3(0.20, 0.85, 1.0), iCyanShift), cyGloss = follow(vec3(0.06, 0.42, 0.55), iCyanShift);
    vec3 gdLine = follow(vec3(0.62, 0.40, 0.06), iGoldShift), gdCool = follow(vec3(0.42, 0.27, 0.04), iGoldShift);
    vec3 gdShine = follow(vec3(1.0, 0.72, 0.20), iGoldShift);

    vec2 space = (fragCoord - iResolution.xy / 2.0) / iResolution.x * 2.0 * scale;

    float horizontalFade = 1.0 - (cos(uv.x * 6.28) * 0.5 + 0.5);
    float verticalFade   = 1.0 - (cos(uv.y * 6.28) * 0.5 + 0.5);

    // Warp
    space.y += random(space.x * warpFrequency + iFlow * warpSpeed) * warpAmplitude * (0.5 + horizontalFade);
    space.x += random(space.y * warpFrequency + iFlow * warpSpeed + 2.0) * warpAmplitude * horizontalFade;

    // Depth: darkest at the center (the orb), a little light at the edges and at the bottom
    vec2 centerUv = uv - vec2(0.5, 0.48);
    float centerDist = length(centerUv * vec2(1.0, iResolution.x / iResolution.y));
    float edgeGlow  = smoothstep(0.15, 0.55, centerDist);
    float bottomGlow = smoothstep(0.65, 0.0, uv.y) * 0.35;

    vec4 bgCenter = vec4(0.001, 0.002, 0.003, 1.0);
    vec4 bgEdge   = vec4(0.001, 0.006, 0.010, 1.0);
    vec4 fragColor = mix(bgCenter, bgEdge, edgeGlow * 0.45 + bottomGlow * 0.6);
    fragColor *= verticalFade * 0.92 + 0.08;
    fragColor.a = 1.0;

    // Lines
    vec4 lines = vec4(0.0);
    vec3 shineAcc = vec3(0.0);
    float shineMask = 0.0;
    for (int l = 0; l < linesPerGroup; l++) {
      if (float(l) >= iCyanCount + iGoldCount) break;
      float normalizedIdx = float(l) / max(iCyanCount + iGoldCount, 1.0);
      float offsetTime     = iFlow * offsetSpeed;
      float offsetPos      = float(l) + space.x * offsetFrequency;
      float rand = random(offsetPos + offsetTime) * 0.5 + 0.5;
      float halfWidth = mix(minLineWidth, maxLineWidth, rand * horizontalFade) / 2.0;
      float offset    = random(offsetPos + offsetTime * (1.0 + normalizedIdx)) * mix(minOffsetSpread, maxOffsetSpread, horizontalFade);
      float linePos   = getPlasmaY(space.x, horizontalFade, offset);
      float line = drawSmoothLine(linePos, halfWidth, space.y) / 2.0
                 + drawCrispLine(linePos, halfWidth * 0.15, space.y);

      // Depth-tinted color: brighter near the top, cooler near the bottom; some lines are gold
      float depthTint = uv.y * 0.4 + normalizedIdx * 0.3;
      vec4  lineColor = mix(vec4(cyCool, 1.0), vec4(cyLine, 1.0), depthTint);
      float goldLine = (iCyanCount == 7.0 && iGoldCount == 3.0) ? ((l == 1 || l == 5 || l == 8) ? 1.0 : 0.0) : floor((float(l) + 1.0) * iGoldCount / max(iCyanCount + iGoldCount, 1.0)) - floor(float(l) * iGoldCount / max(iCyanCount + iGoldCount, 1.0));
      vec4 goldColor = mix(vec4(gdCool, 1.0), vec4(gdLine, 1.0), depthTint);
      lineColor = mix(lineColor, goldColor, goldLine);
      lines += line * lineColor * rand;

      if (iOpacity > 0.0) {
        // Separate clocks and positions make each line flash independently.
        float shineClock = iShineTime * (0.17 + mod(float(l), 3.0) * 0.012) + float(l) * 0.47;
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
        float lineDist = abs(linePos - space.y);
        float shineCore = smoothstep(2.2 * px, 0.0, lineDist);
        float shineGlow = smoothstep(12.0 * px, 0.0, lineDist) * 0.55;
        vec3 shineColor = mix(cyShine, gdShine, goldLine);
        shineAcc += (shineColor * shineGlow + mix(shineColor, vec3(1.0), 0.75) * shineCore) * shine;
        shineMask += (shineGlow + shineCore) * shine;
      }
    }

    // A very subtle glossy ring around the center
    float glossRing = smoothstep(0.38, 0.42, centerDist) * smoothstep(0.58, 0.42, centerDist);
    fragColor += vec4(cyGloss, 0.0) * glossRing * 0.03;
    fragColor += lines;

    float orbDistance = length(fragCoord - iOrbCenter * iResolution);
    float clearOfOrb = smoothstep(iOrbRadius + 18.0, iOrbRadius + 60.0, orbDistance);
    float alpha = clamp(iOpacity + shineMask * clearOfOrb * 0.78, 0.0, 1.0);
    gl_FragColor = vec4(fragColor.rgb * iOpacity + shineAcc * clearOfOrb * 0.95, alpha);
  }`;
