import { useEffect } from 'react'

// Preview pseudo states using the kit's actual CSS rules. No copied colors, dimensions or styles.
// This stylesheet and the data attributes exist only inside the developer reference page.
export function usePreviewState(root, state, open) {
  useEffect(() => {
    const sheet = document.createElement('style')
    function rules(list) {
      return [...list].flatMap(rule => {
        if (rule.selectorText && /:(hover|active|focus-visible|focus-within)/.test(rule.selectorText)) {
          const selector = rule.selectorText.replace(/:(hover|active|focus-visible|focus-within)/g,
            (_, pseudo) => `[data-kit-${pseudo}]`)
          return `${selector} { ${rule.style.cssText} }`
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
