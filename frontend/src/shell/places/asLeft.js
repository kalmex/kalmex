// What a place looked like when it was left, read from the page itself and put back when it is shown again: how far each
// part was scrolled, and the control that was pressed. A window is drawn again on return and reads its rows again, so this
// tries until the rows are there; the person's own next move ends it.

// marks that say how a control is at the moment, not which one it is; the kit's own (data-k-) are all of that kind
const PASSING = /^data-(k-.*|count|state|open|using|dim|highlighted|current|whole)$/
const CONTROL = 'button, a[href], input, textarea, select, [role="row"][tabindex], [role="button"], [tabindex="0"]'

const marks = (el) => el.getAttributeNames().filter((n) => n.startsWith('data-') && !PASSING.test(n)).map((n) => `${n}=${el.getAttribute(n)}`).join(' ')
const words = (el) => `${el.getAttribute('aria-label') || ''}|${el.textContent.trim().slice(0, 160)}`
const alike = (list, el, of) => list.filter((x) => of(x) === of(el)).indexOf(el)
const controls = (tag) => [...document.querySelectorAll(tag)]

/** The control a press belongs to. A press in a dialog belongs to what opened the dialog, one in a list that closes with
 *  the press to the button that opened the list. */
export function pressedAt(target, before) {
  const el = target?.closest?.(CONTROL)
  if (!el || el.closest('.k-dialog')) return before
  if (!el.closest('[data-k-pop]')) return el
  return [...document.querySelectorAll('button[aria-expanded="true"]')]
    .filter((b) => !b.matches('.k-menu__fold') && !b.closest('[data-k-pop], [data-fold-heading]')).at(-1) || before
}

function describe(el) {
  if (!el?.isConnected) return null
  const same = controls(el.tagName)
  return { el, tag: el.tagName, marks: marks(el), words: words(el),
    nth: alike(same, el, (x) => marks(x) + words(x)), nthMarks: alike(same, el, marks) }
}

function find(press, loose) {
  if (press.el.isConnected) return press.el
  const same = controls(press.tag)
  const exact = same.filter((x) => marks(x) === press.marks && words(x) === press.words)
  if (exact.length) return exact[press.nth] || exact.at(-1)
  // its words changed meanwhile (a count, a state, a name): the same control by its marks
  return loose ? same.filter((x) => marks(x) === press.marks)[press.nthMarks] : null
}

// The parts that scroll, told apart by their tag, their classes and their order. The chat keeps its own place in the
// conversation (hud/chat2/chatKeep.js).
const twins = (tag, cls) => [...document.getElementsByTagName(tag)].filter((el) => String(el.className) === cls && !el.closest('.hud-root'))

const scrolled = () => [document.documentElement, ...document.querySelectorAll('body *')]
  .filter((el) => el.scrollTop && !el.closest('.hud-root'))
  .map((el) => ({ el, tag: el.tagName, cls: String(el.className), nth: twins(el.tagName, String(el.className)).indexOf(el), top: el.scrollTop }))

export const look = (pressed) => ({ press: describe(pressed), scroll: scrolled().map(({ tag, cls, nth, top }) => ({ tag, cls, nth, top })) })

const PATIENCE = 4000, STRICT = 1200      // ms for rows to arrive; ms before a control whose words changed is taken

/** Put the page back as `left` says. -> a function that stops trying. */
export function putBack(left) {
  const start = performance.now()
  let frame = 0, steady = 0
  const stop = () => {
    cancelAnimationFrame(frame)
    for (const type of ['pointerdown', 'keydown', 'wheel', 'touchstart']) window.removeEventListener(type, stop, true)
  }
  // a page drawn in the same scroller as the one before it
  for (const { el, tag, cls, nth } of scrolled()) if (!left.scroll.some((s) => s.tag === tag && s.cls === cls && s.nth === nth)) el.scrollTop = 0
  const attempt = () => {
    const past = performance.now() - start
    let done = true
    for (const { tag, cls, nth, top } of left.scroll) {
      const el = twins(tag, cls)[nth]
      if (el && Math.abs(el.scrollTop - top) > 1) el.scrollTop = top
      if (!el || Math.abs(el.scrollTop - top) > 1) done = false
    }
    if (left.press) {
      const el = find(left.press, past > STRICT)
      if (el && document.activeElement !== el) el.focus({ preventScroll: true })
      if (!el || document.activeElement !== el) done = false
    }
    // twice in a row: a layer that takes the focus when it opens does so a frame later
    steady = done ? steady + 1 : 0
    if (steady > 2 || past > PATIENCE) stop()
    else frame = requestAnimationFrame(attempt)
  }
  for (const type of ['pointerdown', 'keydown', 'wheel', 'touchstart']) window.addEventListener(type, stop, true)
  attempt()
  return stop
}
