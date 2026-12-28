/** Runs in the browser. Test what can be seen or reached on the currently drawn home surface. */
export function homeLayoutChecks({ required, panel }) {
  const issues = []
  const name = (el) => el.getAttribute('data-testid') || el.getAttribute('aria-label') || el.getAttribute('data-hud')
    || el.getAttribute('data-k-id') || el.textContent.trim().slice(0, 40) || el.localName
  const viewport = { left: 0, top: 0, right: document.documentElement.clientWidth, bottom: innerHeight }
  const documentScrolls = document.scrollingElement.scrollHeight > innerHeight + 1
    && !/hidden|clip/.test(getComputedStyle(document.scrollingElement).overflowY)
  const control = 'button, a[href], input:not([type="hidden"]), select, textarea, [role="button"], [role="menuitem"], [role="tab"]'
  const trim = (a, b, x = true, y = true) => ({
    left: x ? Math.max(a.left, b.left) : a.left,
    right: x ? Math.min(a.right, b.right) : a.right,
    top: y ? Math.max(a.top, b.top) : a.top,
    bottom: y ? Math.min(a.bottom, b.bottom) : a.bottom,
  })
  const area = (r) => r.right - r.left > 0.75 && r.bottom - r.top > 0.75
  const cut = (a, b) => a.left < b.left - 1 || a.right > b.right + 1 || a.top < b.top - 1 || a.bottom > b.bottom + 1
  const visuallyHidden = (el) => el.closest('.hud-sr, .k-sr-only, [aria-hidden="true"], [inert], [hidden]')
    || el.closest('.k-win__long') && getComputedStyle(el.closest('.k-win__long')).clipPath === 'inset(50%)'
  const clip = (el, box, text = false) => {
    const pageScrolls = documentScrolls && !el.closest('[data-hud="lamp"], [data-hud="chat-panel"], [data-hud="windows"], [data-hud^="corner-"]')
    let fixedClip = pageScrolls ? { ...viewport, top: -Infinity, bottom: Infinity } : viewport
    let drawn = trim(box, viewport)
    let scrollable = pageScrolls
    for (let p = text ? el : el.parentElement; p && p !== document.body; p = p.parentElement) {
      const css = getComputedStyle(p)
      if (css.display === 'inline' || css.display === 'contents') continue
      const rect = p.getBoundingClientRect()
      const frame = { left: rect.left + p.clientLeft, top: rect.top + p.clientTop,
        right: rect.left + p.clientLeft + p.clientWidth, bottom: rect.top + p.clientTop + p.clientHeight }
      const x = css.overflowX !== 'visible'
      const y = css.overflowY !== 'visible'
      const sx = /auto|scroll/.test(css.overflowX) && p.scrollWidth > p.clientWidth + 1
      const sy = /auto|scroll/.test(css.overflowY) && p.scrollHeight > p.clientHeight + 1
      scrollable ||= sx || sy
      fixedClip = trim(fixedClip, frame, x && !sx, y && !sy)
      drawn = trim(drawn, frame, x, y)
    }
    // A scrollable region can move its content into view, but a separate hard clip can still hide it.
    const clipped = scrollable ? box.right > fixedClip.right + 1 || box.left < fixedClip.left - 1
      : cut(box, fixedClip)
    return { drawn, clipped, scrollable }
  }

  const active = panel ? document.querySelector(panel) : null
  const roots = active && !document.querySelector('[data-hud="corner-top"]') ? [active] : [
    ...document.querySelectorAll('[data-hud="lamp"], [data-hud="phone-bar"], [data-hud="corner-top"], [data-hud="corner-bottom"]'),
    ...(active ? [active] : document.querySelectorAll('[data-hud="chat-panel"]')),
  ]
  for (const selector of required) {
    const el = document.querySelector(selector)
    const r = el?.getBoundingClientRect()
    if (!r || !area(r) || !el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) {
      issues.push(`${selector} is not shown`)
    }
  }

  const items = []
  for (const root of roots) {
    for (const el of root.querySelectorAll(control)) {
      if (visuallyHidden(el) || el.matches('input[type="file"]')) continue
      const box = el.getBoundingClientRect()
      if (!area(box) || !el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) {
        issues.push(`${name(el)} is not shown`)
        continue
      }
      const { drawn, clipped, scrollable } = clip(el, box)
      if (clipped) issues.push(`${name(el)} is cut at the edge of its layout`)
      if (area(drawn)) {
        const hit = document.elementFromPoint((drawn.left + drawn.right) / 2, (drawn.top + drawn.bottom) / 2)
        if (!el.contains(hit)) issues.push(`${name(el)} is covered by ${hit ? name(hit) : 'the viewport edge'}`)
        items.push({ el, box: drawn })
      } else if (!scrollable) issues.push(`${name(el)} cannot be reached`)
    }

    const text = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
    const range = document.createRange()
    for (let node = text.nextNode(); node; node = text.nextNode()) {
      const el = node.parentElement
      if (!node.textContent.trim() || el.namespaceURI !== 'http://www.w3.org/1999/xhtml'
        || visuallyHidden(el) || !el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) continue
      // Exchange content and explicitly marked kit truncation have their own word-level assertions.
      const exchangeText = el.closest('[data-k-exchange]')
      const plannedTruncation = el.closest('[data-k-truncate], .hud-mode-text')
      if (plannedTruncation) continue
      range.selectNodeContents(node)
      for (const box of range.getClientRects()) {
        if (!area(box)) continue
        const { drawn, clipped } = clip(el, box, true)
        if (!exchangeText && clipped) issues.push(`"${node.textContent.trim().slice(0, 40)}" is cut at the edge of its layout`)
        if (area(drawn) && !el.closest(control)) items.push({ el, box: drawn })
      }
    }
  }
  for (let i = 0; i < items.length; i++) {
    const a = items[i]
    for (let j = i + 1; j < items.length; j++) {
      const b = items[j]
      if (a.el.contains(b.el) || b.el.contains(a.el)) continue
      if (area(trim(a.box, b.box))) issues.push(`${name(a.el)} overlaps ${name(b.el)}`)
    }
  }
  return [...new Set(issues)]
}
