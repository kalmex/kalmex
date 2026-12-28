// The units an approval card draws for one recipient (S18 - B6-P2-REDESIGN, the design ruling of 24 Nov: the card
// draws a recipient in an isolated left-to-right box exactly as it will be sent). One unit per code point of the value,
// in the order the value holds them: the box puts each unit in its own flex item of a left-to-right row, so no bidi
// rule of the browser can draw them in another order, whatever the text around the card (Hebrew, Arabic, a paragraph
// separator). A code point that draws nothing or draws on top of another (a control, a format or direction mark, a
// separator, any space but the plain one, a combining mark) is drawn as its code ("U+001C"), so every code point sent
// is one the person sees. Language-neutral: no words here.

const HIDDEN = /[\p{C}\p{Z}\p{M}]/u

/** "U+001C" for a code point. */
export function codeOf(cp) {
  return 'U+' + cp.toString(16).toUpperCase().padStart(4, '0')
}

/** [{ cp, text, hidden }] for every code point of `value`, in order. `text` is what the unit draws. */
export function recipientUnits(value) {
  return Array.from(String(value ?? '')).map((ch) => {
    const cp = ch.codePointAt(0)
    const hidden = ch !== ' ' && HIDDEN.test(ch)
    return { cp, text: hidden ? codeOf(cp) : ch, hidden }
  })
}

/** The value back from its units: what the box draws, read in drawn order, is exactly what is sent. */
export function valueOfUnits(units) {
  return units.map(u => String.fromCodePoint(u.cp)).join('')
}
