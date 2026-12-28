// Derive the HUD's color settings from the kit's two lights, exactly.
//
// The HUD is copied from the current main screen, so each of its colors must stay the exact value it
// had. And changing one kit setting must recolor the whole app. Both hold when every main-color HUD
// setting is a mix of the kit light it belongs to:
//   --k-hud-x: color-mix(in srgb, var(--k-cyan) P%, rgb(R G B));   P as high as the color allows
// With today's --k-cyan the mix lands exactly on the original value; with another --k-cyan the HUD
// follows it. This script finds P and the partner color for each value and prints the CSS block
// (node scripts/derive-hud-tokens.mjs > block.css). The test src/hud/tokens.test.mjs re-checks every
// line of tokens.css against the original values.

export const KIT = { cyan: '#1fd4ff', gold: '#ffb447' }

// [setting, original value, light it follows or null for a fixed setting, what it is]
export const HUD = [
  ['cyan', '#22d3ee', 'cyan', 'information: corner controls, lamp, chat accents'],
  ['cyan-light', '#67e8f9', 'cyan', 'corner control icons, focus ring'],
  ['cyan-pale', '#a5f3fc', 'cyan', 'the lamp filament and its label'],
  ['cyan-ice', '#e0fbff', 'cyan', 'the lamp node'],
  ['cyan-electric', '#00e5ff', 'cyan', 'electric cyan: particle core, caption glow'],
  ['caption-cyan', '#cdeefb', 'cyan', 'the person\'s words while speaking'],
  ['cast', '#0dd2ff', 'cyan', 'light the core casts on the ground (chat)'],
  ['cast-mid', '#0daae4', 'cyan', 'the cast light\'s middle'],
  ['gold', '#f5a623', 'gold', 'Kalmex, energy: the ring, the status bar'],
  ['gold-bright', '#ffd080', 'gold', 'the status bar\'s core ball'],
  ['ring-amber', '#ffc45e', 'gold', 'ring line light, stop 1'],
  ['ring-cream', '#fff3c4', 'gold', 'ring line light, stop 2'],
  ['ring-honey', '#ffbd4e', 'gold', 'ring line light, stop 3'],
  ['ring-pale', '#ffe5a0', 'gold', 'ring line light, stop 4'],
  ['caption-gold', '#ffe9c4', 'gold', 'Kalmex\'s words while speaking'],
  ['md-h3', '#c8a96a', 'gold', 'small headings in replies'],
  ['ground-center', '#122c43', null, 'the ground, centre'],
  ['ground-mid', '#0c1d30', null, 'the ground, middle (chat mode)'],
  ['ground-deep', '#07111f', null, 'the ground, outer (chat mode)'],
  ['ground-edge', '#050b14', null, 'the ground, edge'],
  ['cast-edge', '#08111f', null, 'where the cast light ends'],
  ['vignette', '#020108', null, 'the chat-mode dim'],
  ['core-black', '#030200', null, 'inside the status bar ring'],
  ['text', '#e8e8f0', null, 'text'],
  ['text-muted', '#b8b8d2', null, 'reply text'],
  ['placeholder', '#9ca3af', null, 'empty input hint'],
  ['logout', '#2a2a3a', null, 'the quiet LOGOUT word'],
  ['green', '#34d399', null, 'connected, listening'],
  ['amber', '#f59e0b', null, 'not connected'],
  ['red', '#ef4444', null, 'hands-free session, errors'],
  ['slate', '#475569', null, 'a light that is off'],
  ['slate-light', '#94a3b8', null, 'small print'],
  ['md-strong', '#d4d4d4', null, 'bold words in replies'],
  ['md-em', '#b0b0c8', null, 'emphasis in replies'],
  ['md-code', '#93c5fd', null, 'code in replies'],
  ['violet-attach', '#6c63ff', null, 'an attached picture\'s frame'],
  ['chip-text', '#6b6b80', null, 'attachment names'],
  ['chip-x', '#444444', null, 'remove an attached picture'],
  ['chip-x-file', '#555555', null, 'remove an attached file'],
  ['icon-idle', '#888888', null, 'an idle composer icon'],
  ['send-error', '#f8b98c', null, 'a message that was not sent'],
  ['popover-glass', '#071923', null, 'the model choice box (used at 98%)'],
  ['popover-text', '#b7cbd5', null, 'the model choice box text'],
  ['popover-strong', '#e6f3f8', null, 'its strong text'],
  ['popover-field', '#0a1c27', null, 'its fields'],
  ['popover-line', '#648391', 'cyan', 'its field edges'],
  ['popover-rule', '#294657', null, 'its dividers'],
  ['popover-group', '#112733', null, 'its provider headings, behind'],
  ['popover-group-text', '#9fc7d6', 'cyan', 'its provider headings'],
  ['popover-button', '#10242e', null, 'its buttons'],
  ['popover-button-line', '#557583', 'cyan', 'its button edges'],
  ['popover-button-text', '#e5f3f6', null, 'its button text'],
  ['popover-button-hover', '#1b3542', 'cyan', 'a button under the pointer'],
  ['popover-button-hover-line', '#95c8cf', 'cyan', 'its edge under the pointer'],
  ['popover-chosen', '#15343f', 'cyan', 'the chosen model, behind'],
  ['popover-chosen-text', '#b7f2eb', 'cyan', 'the chosen model'],
  ['popover-small', '#9cbbc9', null, 'small print'],
  ['popover-save', '#1d414e', 'cyan', 'the save button'],
  ['popover-save-line', '#79adbc', 'cyan', 'its edge'],
  ['popover-focus', '#f6ce86', 'gold', 'keyboard focus in the box'],
  ['popover-alert', '#ffb2b2', null, 'a problem in the box'],
  ['popover-scroll', '#547382', 'cyan', 'its scroll bar'],
  ['camera-idle', '#6b6b80', null, 'the camera icon at rest'],
  ['camera-on', '#6c63ff', null, 'the camera icon while on'],
]

const hex = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16))
const fmt = (v) => (Math.round(v * 100) / 100).toString()

/**
 * P (percent) and a partner color that mix the kit light into the original value exactly. The highest P
 * whose partner is a real color; when that P is under 25% (a color stronger than the light, like the
 * electric cyan), the partner may lie a little outside the screen's colors (CSS color(srgb) allows it,
 * and the mix lands inside), so the setting still follows the light.
 */
export function derive(base, target) {
  const B = hex(base).map((v) => v / 255), T = hex(target).map((v) => v / 255)
  const find = (lo, hi) => {
    for (let p10000 = 9500; p10000 >= 0; p10000 -= 25) {
      const p = p10000 / 10000
      const F = T.map((t, i) => (t - p * B[i]) / (1 - p))
      if (!F.every((f) => f >= lo && f <= hi)) continue
      const Fr = F.map((f) => Math.round(f * 10000) / 10000)
      const got = Fr.map((f, i) => (p * B[i] + (1 - p) * f) * 255)
      if (got.every((g, i) => Math.abs(g - T[i] * 255) < 0.05)) return { p: p * 100, partner: Fr }
    }
    return null
  }
  const inside = find(0, 1)
  if (inside && inside.p >= 25) return inside
  return find(-0.6, 1.6) || inside
}

export function cssLines() {
  const out = []
  for (const [name, value, light, about] of HUD) {
    if (!light) { out.push(`  --k-hud-${name}: ${value};${' '.repeat(Math.max(1, 34 - name.length - value.length))}/* ${about} */`); continue }
    const d = derive(KIT[light], value)
    out.push(`  --k-hud-${name}: color-mix(in srgb, var(--k-${light}) ${fmt(d.p)}%, color(srgb ${d.partner.join(' ')}));  /* ${value}: ${about} */`)
  }
  return out
}

const isMain = process.argv[1] && import.meta.url.toLowerCase().endsWith(process.argv[1].replace(/\\/g, '/').toLowerCase().split('/').pop())
if (isMain) console.log(cssLines().join('\n'))
