import { useEffect } from 'react'

// The hover, pressed and focus look of a part, drawn from the kit's own rules.
export function usePreviewState(root, state, open) {
  useEffect(() => {
    const sheet = document.createElement('style')
    function rules(list) {
      return [...list].flatMap(rule => {
        if (rule.selectorText && /:(hover|active|focus-visible|focus-within)/.test(rule.selectorText)) {
          const selector = rule.selectorText.replace(/:(hover|active|focus-visible|focus-within)/g,
            (_, pseudo) => `[data-kit-${pseudo}]`)
          return `${selector} { ${rule.style.cssText} }`   // k-guard: allow, the kit's own rule
        }
        if (rule.cssRules && rule.conditionText) return `@media ${rule.conditionText} { ${rules(rule.cssRules)} }`
        return []
      }).join('\n')
    }
    sheet.textContent = [...document.styleSheets].map(s => { try { return rules(s.cssRules) } catch { return '' } }).join('\n')
    document.head.append(sheet)
    return () => sheet.remove()
  }, [])
  useEffect(() => {
    const nodes = [...(root.current?.querySelectorAll('[data-reference-part] *') || []),
      ...document.querySelectorAll('[data-reference-overlay], [data-reference-overlay] *, .k-toast, .k-toast *')]
    for (const el of nodes) for (const pseudo of ['hover', 'active', 'focus-visible', 'focus-within']) {
      el.toggleAttribute(`data-kit-${pseudo}`, state === 'hover' && pseudo === 'hover' ||
        state === 'pressed' && pseudo === 'active' || state === 'focus' && pseudo.startsWith('focus'))
    }
  }, [root, state, open])
}
