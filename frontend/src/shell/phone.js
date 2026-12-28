// The one switch between the computer's HUD and the phone page (shell/App.jsx), read by the entrance's ring
// (hud/entrance/OrbGate.jsx), by the chat's size guard (hud/chat2/exchangeBrowser.mjs), which draws the chat on each side
// of every part of it, and by the chat's journey.
// - Under 640px wide: the phone page (the kit's own phone rules, kit.css `max-width: 639px`, are the same width).
// - Under 960px wide and too short for the HUD's chat panel: the phone page too. Under
//   960px the HUD's panel stands under the docked orb ring and its word and above the corner controls (hud.css
//   `--hud-chat-*`), which leaves it 0.75 x the height - 214px - one kit icon button. Its floor (`--hud-chat-floor`: the
//   kit's readable answer area, 120px, and the composer on two lines, two icon buttons, the row gap and 24px) is
//   156px + two icon buttons. With the kit's 34px buttons that needs 629px high; with a finger's 44px (kit.css: under
//   720px wide or a coarse pointer) 669px. Below that the HUD would cover the answer or run the composer over the corner
//   controls; a phone on its side (844x390) is a phone. The journey draws the HUD's side of each edge on the real HUD.
export const PHONE = '(max-width: 639px), (max-width: 719px) and (max-height: 668px), (pointer: coarse) and (max-width: 959px) and (max-height: 668px), (max-width: 959px) and (max-height: 628px)'
