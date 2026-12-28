// S28 - CHAT-PANEL-NARROW fix 1: what the chat's size guard (exchangeBrowser.mjs `sizesHeld`) and the chat's journey
// (tools/journeys/chat_exchange_window.mjs) check on a drawn page, and how the guard finds the page's layout switches.
// The functions marked "runs in the page" are handed to the browser whole (no imports, no outside names); the rest run
// in Node. Tests only; nothing here is built into the app.

// ------------------------------------------------------------------ finding the layout switches

/** Runs in the page, before its own scripts: records what the page's code asks of the screen's size, as it runs, so a
 *  switch in JavaScript is found by running the page, not by reading its source:
 *  - every media query it asks (`matchMedia`): its sizes are its switches;
 *  - every place in the code that reads the window's size (innerWidth, innerHeight, outerWidth, outerHeight, the visual
 *    viewport, the root's clientWidth or clientHeight), listens to the window's resize or makes a ResizeObserver
 *    (`readers`, each named by where in the page's scripts it ran): its thresholds cannot be asked, so the guard sweeps
 *    the screen's size on a case that runs it and records where the drawn page switches (`shapeTake`). */
export function recordSizes({ measure = true } = {}) {
  if (window.__kSizes) return
  const asked = new Set()
  const readers = new Set()
  window.__kSizes = { asked, readers }
  // the page's short timers still to run (a second or less: a layout the code changes a moment after drawing, such as a
  // media query asked late), so the guard checks a page that has settled (`settled`), not one two frames old (L1)
  const pending = new Set()
  window.__kSizes.timers = pending
  const later = window.setTimeout
  const drop = window.clearTimeout
  window.setTimeout = function setTimeout(fn, ms, ...args) {
    if (typeof fn !== 'function' || (Number(ms) || 0) > 1000) return later.call(window, fn, ms, ...args)
    const id = later.call(window, () => { pending.delete(id); fn(...args) }, ms)
    pending.add(id)
    return id
  }
  window.clearTimeout = function clearTimeout(id) {
    pending.delete(id)
    return drop.call(window, id)
  }
  if (!measure) return
  // where in the page's own scripts this ran (the first frame from a script the page loaded; the guard's own code has none)
  const where = (what) => {
    if (window.__kSizes.recordReaders === false) return
    const frame = String(new Error().stack || '').split('\n').slice(2).find(l => /https?:\/\//.test(l))
    // named by its script's path in the project and its line (the server's address and the column left out)
    if (frame) {
      readers.add(`${what} at ${frame.trim().replace(/^at\s+/, '').replace(/https?:\/\/[^\s()]*?\/((?:packages|src|node_modules)\/[^\s()]*)/, '$1')
        .replace(/\?[^:)\s]*/g, '').replace(/:\d+(\)?)$/, '$1')}`)
    }
  }
  const ask = window.matchMedia
  window.matchMedia = function matchMedia(query) {
    asked.add(String(query))
    return ask.call(window, query)
  }
  for (const key of ['innerWidth', 'innerHeight', 'outerWidth', 'outerHeight']) {
    const own = Object.getOwnPropertyDescriptor(window, key)
    if (!own || !own.get) continue
    Object.defineProperty(window, key, { configurable: true, enumerable: own.enumerable,
      get() { where(`window.${key}`); return own.get.call(window) }, set: own.set ? function (v) { own.set.call(window, v) } : undefined })
  }
  if (window.VisualViewport) {
    for (const key of ['width', 'height']) {
      const own = Object.getOwnPropertyDescriptor(VisualViewport.prototype, key)
      if (own && own.get) Object.defineProperty(VisualViewport.prototype, key, { configurable: true, get() { where(`visualViewport.${key}`); return own.get.call(this) } })
    }
  }
  for (const key of ['clientWidth', 'clientHeight']) {
    const own = Object.getOwnPropertyDescriptor(Element.prototype, key)
    if (own && own.get) {
      Object.defineProperty(Element.prototype, key, { configurable: true, enumerable: own.enumerable,
        get() { if (this === document.documentElement || this === document.body) where(`the root's ${key}`); return own.get.call(this) } })
    }
  }
  const listen = window.addEventListener
  window.addEventListener = function addEventListener(type, ...rest) {
    if (type === 'resize') where('a resize listener')
    return listen.call(this, type, ...rest)
  }
  if (window.ResizeObserver) {
    const Observer = window.ResizeObserver
    window.ResizeObserver = class ResizeObserver extends Observer {
      constructor(callback) { super(callback); where('a ResizeObserver') }
    }
  }
}

/** The fixture has drawn the chat's ready stream and case marker before asking for a style read.
 * Wait for fonts, the app's short timers and two successive rendered frames without DOM changes.
 * A timeout is a failed read. A page that never settles cannot supply computed-style evidence. */
export function settled({ cap = 20000 } = {}) {
  const timers = window.__kSizes?.timers
  return new Promise((resolve, reject) => {
    let fontsReady = false
    void document.fonts.ready.then(() => { fontsReady = true })
    let still = 0
    const watch = new MutationObserver(() => { still = 0 })
    watch.observe(document.documentElement, { subtree: true, childList: true, attributes: true, characterData: true })
    const end = performance.now() + cap
    const step = () => {
      still = !fontsReady || document.fonts.status === 'loading' || timers?.size ? 0 : still + 1
      if (still >= 2 || performance.now() >= end) {
        watch.disconnect()
        if (still >= 2) resolve(true)
        else reject(new Error('the chat did not settle before the style read'))
      } else requestAnimationFrame(step)
    }
    requestAnimationFrame(step)
  })
}

/** Runs in the page: true once the page has drawn its own last change. A size or layout change is drawn by the browser's
 *  next real frame, which the fixture clock (`page.clock`) does not advance: until then a transition that is only about to
 *  start or finish is still running, and a framed part (`.k`) still carries the outline and clip of its old size
 *  (`drawFrame`, redrawn by a ResizeObserver). A read in between sees the part's content outside its own clip, so a point
 *  hit test falls through to the window behind it. Waiting for the page's own signals ends that: no finite animation or
 *  transition is running, and every framed part is drawn at the size it has. Endless animations (a pulse) never end and
 *  are not motion that moves a layout. */
export function drawn() {
  const moving = document.getAnimations().some(animation => {
    if (animation.playState !== 'running' && animation.playState !== 'pending') return false
    return Number.isFinite(animation.effect?.getComputedTiming().endTime)
  })
  if (moving) return false
  return [...document.querySelectorAll('.k')].every(part => {
    const w = part.offsetWidth
    const h = part.offsetHeight
    const outline = part.querySelector(':scope > svg.k-fr')
    return !w || !h || !outline || outline.getAttribute('viewBox') === `0 0 ${w} ${h}`
  })
}

/** Runs in the page: every condition of every @media rule in the stylesheets the page loads (nested rules included),
 *  every @container rule (its name and query), every media query the page's code asked so far, and every place in its
 *  code that read the screen's size (`recordSizes`). */
export function sizeRules() {
  const media = new Set()
  const container = []
  const walk = (rules) => {
    for (const rule of rules) {
      if (typeof CSSContainerRule !== 'undefined' && rule instanceof CSSContainerRule) {
        container.push({ name: rule.containerName || '', query: rule.containerQuery || rule.conditionText })
      } else if (rule instanceof CSSMediaRule) media.add(rule.conditionText || rule.media.mediaText)
      if (rule.cssRules) walk(rule.cssRules)
    }
  }
  for (const sheet of document.styleSheets) {
    let rules = null
    try { rules = sheet.cssRules } catch { continue }   // a sheet of another origin: the page loads none
    walk(rules)
  }
  return { media: [...media], container, asked: [...(window.__kSizes?.asked || [])], readers: [...(window.__kSizes?.readers || [])] }
}

/** The sides of every size a media or container condition names, per axis: "(max-width: 639px)" switches between 639
 *  and 640, so both are drawn. A list of queries ("a, b") gives each part on its own (`parts`): a part that names both
 *  axes is drawn at every pair of its own sides. A size feature the guard cannot turn into screen sides (orientation,
 *  aspect ratio, the device's size) is named in `unknown`, so it fails rather than goes unseen. */
export function sidesOf(condition) {
  const px = (n, unit) => Math.floor(Number(n) * (unit === 'px' ? 1 : 16))
  const axis = (f) => (f === 'width' || f === 'inline-size' ? 'width' : 'height')
  const parts = []
  for (const part of String(condition).split(/,(?![^(]*\))/)) {
    const sides = { width: [], height: [] }
    for (const m of part.matchAll(/\b(min|max)-(width|height|inline-size|block-size)\s*:\s*([\d.]+)(px|r?em)/g)) {
      const n = px(m[3], m[4])
      sides[axis(m[2])].push(...(m[1] === 'max' ? [n, n + 1] : [n - 1, n]))
    }
    for (const m of part.matchAll(/(?<![\w-])(width|height|inline-size|block-size)\s*(<=|>=|<|>)\s*([\d.]+)(px|r?em)/g)) {
      const n = px(m[3], m[4])
      sides[axis(m[1])].push(...(m[2] === '<=' || m[2] === '>' ? [n, n + 1] : [n - 1, n]))
    }
    for (const m of part.matchAll(/([\d.]+)(px|r?em)\s*(<=|>=|<|>)\s*(width|height|inline-size|block-size)\b/g)) {
      const n = px(m[1], m[2])
      sides[axis(m[4])].push(...(m[3] === '<' || m[3] === '>=' ? [n, n + 1] : [n - 1, n]))
    }
    for (const m of part.matchAll(/(?<![-\w])(width|height|inline-size|block-size)\s*:\s*([\d.]+)(px|r?em)\b/g)) {
      const n = Number(m[2]) * (m[3] === 'px' ? 1 : 16)
      if (Number.isInteger(n)) sides[axis(m[1])].push(n - 1, n, n, n + 1)
    }
    const unknown = [...part.matchAll(/\b(orientation|(?:min-|max-)?(?:device-)?aspect-ratio|(?:min-|max-)?device-(?:width|height))\b/g)].map(m => m[1])
    if (sides.width.length || sides.height.length || unknown.length) parts.push({ ...sides, unknown })
  }
  return parts
}

/** Runs in the page: after the next frame, whether the app's phone page would be drawn at this size (`phone`, a media
 *  query) and the page's shape: every element (its tag and its attributes), as key and value. A stylesheet's switch
 *  changes no element (its conditions are read from the sheets), but a switch in JavaScript does: a width read from the
 *  window, a ResizeObserver's threshold or a media query's listener draws another element, class, attribute or inline
 *  size. With `keep` the shape is kept in the page for `shapeMoves` (only when `phone` matches `expect`, if given); with `keys` only those keys are returned. The
 *  sizes of the elements in `watch` (paths of the elements an @container rule may query) are taken beside it. */
export async function shapeTake({ phone = null, keep = false, expect = null, keys = null, watch = [] } = {}) {
  const isPhone = phone ? matchMedia(phone).matches : null
  if (expect !== null && isPhone !== expect) return { phone: isPhone }
  await window.__waitForViewport?.({ width: window.innerWidth, height: window.innerHeight })
  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))
  // a drawing's own geometry (a glass frame's lines, sized to its part) and the kit's mark of a part out of view follow
  // the size without switching the layout
  const DRAWING = new Set(['viewBox', 'd', 'points', 'cx', 'cy', 'r', 'rx', 'ry', 'x', 'y', 'x1', 'y1', 'x2', 'y2', 'width',
    'height', 'transform', 'data-k-offscreen'])
  const shape = {}
  const roots = [document.getElementById('root'), ...[...document.body.children].filter(el => el.id !== 'root' && el.tagName !== 'SCRIPT')]
  const at = {}
  const walk = (el, path) => {
    at[path] = el
    shape[path] = el.tagName
    for (const a of el.attributes) if (!DRAWING.has(a.name) || (!(el instanceof SVGElement) && a.name !== 'data-k-offscreen')) shape[`${path}@${a.name}`] = a.value
    let i = 0
    for (const child of el.children) walk(child, `${path}/${i++}`)
  }
  roots.forEach((r, i) => { if (r) walk(r, String(i)) })
  const containers = Object.fromEntries(watch.filter(path => at[path]).map(path => [path, { width: at[path].clientWidth, height: at[path].clientHeight }]))
  const result = { phone: isPhone, containers }
  if (keep && (expect === null || result.phone === expect)) (window.__kShapes ||= []).push({ shape, containers })
  else result.shape = keys ? Object.fromEntries(keys.map(k => [k, shape[k]])) : shape
  return result
}

/** Runs in the page: the paths (as `shapeTake` names them) and container names of every element an @container rule
 *  may query (its container-type is not "normal"). */
export function containersNow() {
  const out = []
  const roots = [document.getElementById('root'), ...[...document.body.children].filter(el => el.id !== 'root' && el.tagName !== 'SCRIPT')]
  const walk = (el, path) => {
    const cs = getComputedStyle(el)
    if (cs.containerType && cs.containerType !== 'normal') out.push({ path, name: cs.containerName || '' })
    let i = 0
    for (const child of el.children) walk(child, `${path}/${i++}`)
  }
  roots.forEach((r, i) => { if (r) walk(r, String(i)) })
  return out
}

/** Runs in the page: where the kept shapes (one per step of a sweep) switch. A key whose value moves at more than
 *  `stretch` steps follows the size smoothly (a light's position, a drawing's size): it is no switch and is left out.
 *  Returns, per step where some key switched, the keys and their values before it; and the containers' sizes per step. */
export function shapeMoves({ stretch = 3 } = {}) {
  const kept = window.__kShapes || []
  window.__kShapes = []
  const keys = new Set(kept.flatMap(s => Object.keys(s.shape)))
  const byStep = new Map()
  for (const k of keys) {
    const at = []
    for (let i = 1; i < kept.length; i++) if (kept[i].shape[k] !== kept[i - 1].shape[k]) at.push(i)
    if (!at.length || at.length > stretch) continue
    for (const i of at) {
      if (!byStep.has(i)) byStep.set(i, {})
      byStep.get(i)[k] = kept[i - 1].shape[k] ?? null
    }
  }
  return {
    moves: [...byStep.entries()].map(([step, before]) => ({ step, before })),
    containers: kept.map(s => s.containers),
  }
}

// ------------------------------------------------------------------ what holds at every size

/** Runs in the page: what does not hold in the chat's panel at this size ("<what>"):
 *  - the panel lies inside the screen, and on the HUD under 960px wide below the docked orb ring and its word;
 *  - the composer's text box is at least the kit's minimum control width (--k-control-min), on the composer's first
 *    line (no tool alone on a line above it), and every control of the composer lies inside its glass;
 *  - the answer area (the transcript) shows at least the kit's readable minimum height (--k-read-min), or all of it
 *    when it is shorter;
 *  - no control of the panel (the composer's included) overlaps another control on the page, the HUD's included;
 *  - nothing in the panel lies outside the part that clips it or outside the panel, on either axis (a part that
 *    scrolls on that axis may hold more than it shows);
 *  - no text is cut: a part that clips its own content holds no more than it shows, unless the kit marks it as allowed
 *    to end in "..." (`data-k-truncate`, packages/kalmex-ui/README.md); never inside a table, whose figures are always
 *    whole. */
export function sizeCheck() {
  const out = []
  const vw = document.documentElement.clientWidth
  const vh = document.documentElement.clientHeight
  const round = (r) => `${Math.round(r.left)},${Math.round(r.top)} ${Math.round(r.width)}x${Math.round(r.height)}`
  const name = (el) => {
    const id = el.getAttribute('data-testid') || el.getAttribute('data-hud') || el.getAttribute('aria-label') || ''
    const cls = typeof el.className === 'string' ? el.className.trim().split(/\s+/).slice(0, 2).join('.') : ''
    return `${el.tagName.toLowerCase()}${cls ? '.' + cls : ''}${id ? `[${id.slice(0, 40)}]` : ''}`
  }
  const shown = (el) => {
    const r = el.getBoundingClientRect()
    const cs = getComputedStyle(el)
    return r.width > 1 && r.height > 1 && cs.visibility !== 'hidden' && cs.display !== 'none' && !el.closest('[hidden], .k-sr-only, .k-sr')
  }
  const scrolls = (v) => v === 'auto' || v === 'scroll'
  const panel = document.querySelector('[data-hud="chat-panel"]')
  if (!panel) return ['no chat panel drawn']
  const p = panel.getBoundingClientRect()
  if (p.left < -0.5 || p.right > vw + 0.5 || p.top < -0.5 || p.bottom > vh + 0.5) out.push(`the chat panel runs off the screen (${round(p)} on ${vw}x${vh})`)
  const token = (v) => parseFloat(getComputedStyle(document.documentElement).getPropertyValue(v))
  // the HUD's panel under the docked orb ring (under 960px wide, where hud.css gives it a max height): it never reaches
  // into the ring and its word (--hud-orb-clear, the lowest point of both, measured on the page as a length)
  if (panel.getAttribute('data-phone') !== 'true' && getComputedStyle(panel).maxHeight !== 'none') {
    const probe = document.createElement('div')
    probe.style.cssText = 'position:fixed;top:0;left:0;width:0;height:var(--hud-orb-clear, 0px);visibility:hidden;pointer-events:none'
    document.body.appendChild(probe)
    const clear = probe.getBoundingClientRect().height
    probe.remove()
    if (clear > 0 && p.top < clear - 0.5) {
      out.push(`the chat panel (${round(p)}) reaches into the orb ring and its word (they end ${Math.round(clear)}px from the top)`)
    }
  }
  // the part of an element a person sees: its box, cut by every part around it that clips, and by the screen
  const seen = (el) => {
    const r = el.getBoundingClientRect()
    let left = Math.max(r.left, 0)
    let right = Math.min(r.right, vw)
    let top = Math.max(r.top, 0)
    let bottom = Math.min(r.bottom, vh)
    for (let up = el.parentElement; up && up !== document.body; up = up.parentElement) {
      const ucs = getComputedStyle(up)
      if (ucs.overflowX === 'visible' && ucs.overflowY === 'visible') continue
      const u = up.getBoundingClientRect()
      const l = u.left + up.clientLeft
      const t = u.top + up.clientTop
      left = Math.max(left, l)
      right = Math.min(right, l + up.clientWidth)
      top = Math.max(top, t)
      bottom = Math.min(bottom, t + up.clientHeight)
    }
    return right - left > 0.5 && bottom - top > 0.5 ? { left, right, top, bottom, width: right - left, height: bottom - top } : null
  }
  // the composer's text box: the kit's minimum width
  const min = token('--k-control-min')
  const box = panel.querySelector('[data-testid="chat2-input"]')
  if (!(min > 0)) out.push('the kit\'s minimum control width (--k-control-min) is not set on the page')
  else if (!box || !shown(box)) out.push('the composer\'s text box is not shown')
  else if (box.getBoundingClientRect().width < min - 0.5) {
    out.push(`the composer's text box is ${Math.round(box.getBoundingClientRect().width)}px wide, under the kit's minimum of ${min}px`)
  }
  // the answer area: the kit's readable minimum height, or all of it when it is shorter
  const read = token('--k-read-min')
  const log = panel.querySelector('[data-hud="transcript"]')
  if (!(read > 0)) out.push('the kit\'s readable minimum height (--k-read-min) is not set on the page')
  else if (log && getComputedStyle(log).display !== 'none') {
    const s = seen(log)
    const need = Math.min(read, log.scrollHeight)
    if ((s ? s.height : 0) < need - 0.5) {
      out.push(`the answer area shows ${Math.round(s ? s.height : 0)}px of its ${log.scrollHeight}px, under the kit's readable minimum of ${read}px`)
    }
  }
  // no control of the panel overlaps another control on the page (a control inside another is one control; a popup
  // drawn over the screen, a fixed part or a kit overlay (`data-k-overlay`: a popover, a menu, a dialog), lies over the
  // page by design and is checked by the window check)
  const CONTROLS = 'button, a[href], input:not([type="hidden"]), textarea, select, [role="button"], [role="menuitem"], [tabindex]:not([tabindex="-1"])'
  const controls = [...document.querySelectorAll(CONTROLS)]
    .filter(el => shown(el) && getComputedStyle(el).position !== 'fixed' && !el.closest('[data-k-overlay]'))
    .map(el => ({ el, r: seen(el), ours: panel.contains(el) })).filter(c => c.r)
  for (let i = 0; i < controls.length; i++) {
    for (let j = i + 1; j < controls.length; j++) {
      const { el: a, r: ra, ours: oa } = controls[i]
      const { el: b, r: rb, ours: ob } = controls[j]
      if (!(oa || ob) || a.contains(b) || b.contains(a)) continue
      const w = Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left)
      const h = Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top)
      if (w > 0.5 && h > 0.5) out.push(`${name(a)} (${round(ra)}) overlaps ${name(b)} (${round(rb)})`)
    }
  }
  // the kit's parts that may end their text in "..." (README "Text a person must read is whole"): the mark counts only
  // on them, wherever else it is set (L4)
  const TRUNCATE = '.k-exchange__q-text, .k-doccard__lines'
  for (const el of panel.querySelectorAll('[data-k-truncate]')) {
    if (!el.matches(TRUNCATE)) out.push(`${name(el)} carries the kit's mark data-k-truncate, which only the kit's own parts (${TRUNCATE}) may carry`)
  }
  const mayCut = (el) => !!el.closest('[data-k-truncate]')?.matches(TRUNCATE)
  // the composer draws all its controls at every size: attach, the text box, the model choice and Send (L2)
  for (const [what, sel] of [['attach', '[data-testid="chat-attach"]'], ['the model choice', '[data-testid="chat-model"]'],
    ['Send', '[data-testid="chat2-send"]']]) {
    const el = panel.querySelector(sel)
    if (!el || !shown(el)) out.push(`the composer's ${what} is not shown`)
  }
  // what a person reads at every edge that clips or scrolls (M1): a word (a figure, an amount, a date, a number, a name)
  // partly visible at such an edge is cut, unless that edge carries the kit's mark that the part goes on beyond it (a
  // fade: the part's mask turns transparent at that edge; the kit's table of figures draws it while more lies there, the
  // transcript at its top and while it is read above its end). Judged by what is drawn, not by whether the part scrolls.
  const styles = new Map()
  const style = (el) => { if (!styles.has(el)) styles.set(el, getComputedStyle(el)); return styles.get(el) }
  const fadedEdges = (el) => {
    const cs = style(el)
    const mask = cs.maskImage || cs.webkitMaskImage || ''
    const edges = new Set()
    for (const m of mask.matchAll(/linear-gradient\(/g)) {
      let depth = 1
      let i = m.index + m[0].length
      const start = i
      for (; i < mask.length && depth; i++) depth += mask[i] === '(' ? 1 : mask[i] === ')' ? -1 : 0
      const args = mask.slice(start, i - 1).split(/,(?![^(]*\))/).map(s => s.trim())
      let dir = 'to bottom'
      if (/^to |deg$|turn$|rad$/.test(args[0])) dir = args.shift()
      const deg = /deg$/.test(dir) ? ((parseFloat(dir) % 360) + 360) % 360 : null
      const ends = deg === 90 || dir === 'to right' ? ['left', 'right'] : deg === 270 || dir === 'to left' ? ['right', 'left']
        : deg === 0 || dir === 'to top' ? ['bottom', 'top'] : ['top', 'bottom']
      const clear = (stop) => /^transparent\b/.test(stop) || /^rgba\([^)]*,\s*0\)/.test(stop) || /\/\s*0\)/.test(stop)
      if (args.length && clear(args[0])) edges.add(ends[0])
      if (args.length && clear(args[args.length - 1])) edges.add(ends[1])
    }
    return edges
  }
  const walker = document.createTreeWalker(panel, NodeFilter.SHOW_TEXT)
  const range = document.createRange()
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const host = node.parentElement
    if (!host || !shown(host) || mayCut(host) || host.closest('textarea, input, select')) continue
    if (style(host).position === 'fixed' && host !== panel) continue
    for (const w of node.data.matchAll(/\S+/g)) {
      range.setStart(node, w.index)
      range.setEnd(node, w.index + w[0].length)
      for (const r of range.getClientRects()) {
        if (r.width < 1 || r.height < 1) continue
        // the word's visible part: cut by every part around it that clips, and by the screen; which part cuts each side
        const by = { left: null, right: null, top: null, bottom: null }
        let [left, right, top, bottom] = [Math.max(r.left, 0), Math.min(r.right, vw), Math.max(r.top, 0), Math.min(r.bottom, vh)]
        for (let up = host; up && up !== document.body; up = up.parentElement) {
          const ucs = style(up)
          if (ucs.overflowX === 'visible' && ucs.overflowY === 'visible') continue
          const u = up.getBoundingClientRect()
          const l = u.left + up.clientLeft
          const t = u.top + up.clientTop
          if (ucs.overflowX !== 'visible') {
            if (l > left) { left = l; by.left = up }
            if (l + up.clientWidth < right) { right = l + up.clientWidth; by.right = up }
          }
          if (ucs.overflowY !== 'visible') {
            // At the viewport boundary the scroller still clips the word. Keep the
            // innermost clip on ties so its actual mask decides whether the cut is marked.
            if (t > top || (t === top && !by.top && t > r.top)) { top = t; by.top = up }
            if (t + up.clientHeight < bottom) { bottom = t + up.clientHeight; by.bottom = up }
          }
        }
        if (right - left < 1 || bottom - top < 1) continue        // not seen at all
        const cutAt = [['left', left > r.left + 1], ['right', right < r.right - 1], ['top', top > r.top + 1], ['bottom', bottom < r.bottom - 1]]
        for (const [edge, cut] of cutAt) {
          if (!cut) continue
          const part = by[edge]
          if (part && (part.clientWidth <= 2 || part.clientHeight <= 2)) continue    // a screen-reader-only part
          if (part && fadedEdges(part).has(edge)) continue          // the kit shows that it goes on
          out.push(`"${w[0].slice(0, 40)}" is cut at the ${edge} edge of ${part ? name(part) : 'the screen'} (it shows ${Math.round(right - left)}x${Math.round(bottom - top)}px of ${Math.round(r.width)}x${Math.round(r.height)}px)`
            + ' with no mark that it goes on: a cut figure reads as another figure')
        }
      }
    }
  }
  range.detach?.()
  for (const el of [panel, ...panel.querySelectorAll('*')]) {
    if (!shown(el)) continue
    const cs = getComputedStyle(el)
    if (cs.position === 'fixed' && el !== panel) continue  // drawn over the screen, not in the panel (a popup)
    // cut text: a part that clips its own content (and does not scroll on that axis) holds no more than it shows
    const cutX = cs.overflowX !== 'visible' && !scrolls(cs.overflowX) && el.clientWidth > 2 && el.scrollWidth > el.clientWidth + 1
    const cutY = cs.overflowY !== 'visible' && !scrolls(cs.overflowY) && el.clientHeight > 2 && el.scrollHeight > el.clientHeight + 1
    if (cutX || cutY) {
      const table = el.closest('table, [role="table"], .k-table')
      if (table || !mayCut(el)) {
        out.push(`${name(el)} holds ${cutX ? `${el.scrollWidth}px sideways and shows ${el.clientWidth}px` : `${el.scrollHeight}px down and shows ${el.clientHeight}px`}`
          + `${cs.textOverflow === 'ellipsis' ? ' (it ends in "...")' : ''}: the rest is cut off${table ? ', in a table (its figures are never cut)' : ''}`)
      }
    }
    if (cs.display === 'inline' || cs.display === 'contents') continue   // a line of text is not a box
    const r = el.getBoundingClientRect()
    if (r.width < 0.5 && r.height < 0.5) continue
    // the nearest part around it that clips, and whether it scrolls on each axis
    let clip = null
    for (let up = el.parentElement; up && up !== document.body; up = up.parentElement) {
      const ucs = getComputedStyle(up)
      if (ucs.overflowX !== 'visible' || ucs.overflowY !== 'visible') { clip = up; break }
    }
    if (clip && (clip.clientWidth <= 2 || clip.clientHeight <= 2)) continue   // a screen-reader-only part
    const ccs = clip ? getComputedStyle(clip) : null
    const c = clip ? clip.getBoundingClientRect() : null
    const left = c ? c.left + clip.clientLeft : 0
    const top = c ? c.top + clip.clientTop : 0
    const right = c ? left + clip.clientWidth : vw
    const bottom = c ? top + clip.clientHeight : vh
    const sideways = !(ccs && scrolls(ccs.overflowX)) && (r.left < left - 1 || r.right > right + 1)
    const down = !(ccs && scrolls(ccs.overflowY)) && (r.top < top - 1 || r.bottom > bottom + 1)
    if (sideways || down) {
      out.push(`${name(el)} (${round(r)}) is cut off by ${clip ? name(clip) : 'the screen'} (${Math.round(left)},${Math.round(top)} to ${Math.round(right)},${Math.round(bottom)})`)
      continue
    }
    // and nothing runs out of the panel, on either axis, unless a part between them scrolls on that axis; the cards stand beside
    // the chat, at its start: of them only the screen's edge counts, and that no part of their column
    // reaches over the chat (the column itself is fixed, so it is asked of the parts in it). The same holds for the steps of an
    // answer on the other side, under the orb
    if (el === panel) continue
    if (el.closest('.cb-block, .hud-flow-place')) {
      const over = el.parentElement.matches('.cb-content, .hud-flow-place') && [...panel.querySelectorAll('[data-k-exchange], [data-hud="composer"]')]
        .map(e => e.getBoundingClientRect()).find(chat => chat.left < r.right - 1 && chat.right > r.left + 1)
      if (over) out.push(`${name(el)} (${round(r)}) lies over the chat (${round(over)})`)
      continue
    }
    let scrollX = false
    let scrollY = false
    for (let up = el.parentElement; up && up !== panel; up = up.parentElement) {
      const ucs = getComputedStyle(up)
      scrollX = scrollX || scrolls(ucs.overflowX)
      scrollY = scrollY || scrolls(ucs.overflowY)
    }
    if ((!scrollX && (r.left < p.left - 1 || r.right > p.right + 1)) || (!scrollY && (r.top < p.top - 1 || r.bottom > p.bottom + 1))) {
      out.push(`${name(el)} (${round(r)}) runs out of the chat panel (${round(p)})`)
    }
  }
  // the composer's controls lie inside the composer's glass, and the text box stands on the composer's first line (the
  // kit's composer: only the tools after it move to a line of their own; no tool is left alone on a line above it)
  const composer = panel.querySelector('[data-hud="composer"]')
  if (composer) {
    const c = composer.getBoundingClientRect()
    const text = box && shown(box) ? box.getBoundingClientRect() : null
    for (const { el, r } of controls) {
      if (!text || el === box || el.contains(box) || !composer.contains(el)) continue
      if (r.bottom <= text.top + 1) out.push(`${name(el)} (${round(r)}) stands on a line of its own above the composer's text box (${round(text)})`)
    }
    for (const { el } of controls) {
      if (!composer.contains(el)) continue
      const b = el.getBoundingClientRect()
      if (b.left < c.left - 0.5 || b.right > c.right + 0.5 || b.top < c.top - 0.5 || b.bottom > c.bottom + 0.5) {
        out.push(`${name(el)} (${round(b)}) runs out of the composer (${round(c)})`)
      }
    }
  }
  return out
}

/** Runs in the page after layout settles, including the wrapped phone bar. */
export function transcriptBounds() {
  const rect = selector => document.querySelector(selector)?.getBoundingClientRect()
  const log = rect('[data-hud="transcript"]')
  const ring = rect('[data-orb-ring]')
  const bar = rect('[data-hud="phone-bar"]')
  const belowOrb = ring && ring.left < log.right && ring.right > log.left
  const probe = document.createElement('div')
  probe.style.cssText = 'position:fixed;height:var(--hud-orb-clear)'
  document.body.appendChild(probe)
  const top = belowOrb ? probe.getBoundingClientRect().height : bar?.bottom || 0
  probe.remove()
  const composer = rect('[data-hud="composer"]')
  const obstacles = '[data-orb-ring], .k-orb-word, [data-hud^="corner-"] button, [data-testid="chat-close"], [data-hud="lamp"]'
  return {
    start: log.top - top,
    end: composer.top - log.bottom,
    first: rect('[data-testid="chat2-column"]').top - log.top,
    // a chat is anchored to the composer and grows upward: the newest row ends just above it
    anchor: composer.top - rect('[data-testid="chat2-column"]').bottom,
    overflows: (el => el.scrollHeight > el.clientHeight + 1)(document.querySelector('[data-hud="transcript"]')),
    collisions: [...document.querySelectorAll(obstacles)].filter(el => {
      const r = el.getBoundingClientRect()
      return r.width && r.height && r.left < log.right && r.right > log.left && r.top < log.bottom && r.bottom > log.top
    }).map(el => el.outerHTML.slice(0, 100)),
    hasHUD: !!bar || (!!ring && !!rect('[data-testid="chat-close"]')),
  }
}
