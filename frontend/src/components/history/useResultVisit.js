import { useEffect, useRef } from 'react'
import { tellTabs } from '../../lib/tabs.js'

// A document card preloads its preview. Only observe the opened body or an
// inline final answer, after the chat has restored the reader's position.
export function useResultVisit(work, visit) {
  const body = useRef(null)
  const send = useRef(visit)
  send.current = visit
  useEffect(() => {
    const node = body.current
    if (!node || !work || typeof IntersectionObserver !== 'function') return
    let timer, sent = false
    const observer = new IntersectionObserver(entries => {
      clearTimeout(timer)
      const entry = entries.at(-1)
      if (!entry?.isIntersecting || document.hidden) return
      const area = entry.intersectionRect
      timer = setTimeout(() => {
        if (document.hidden || !node.isConnected) return
        const x = area.left + area.width / 2
        const y = area.top + area.height / 2
        if (!node.contains(document.elementFromPoint(x, y))) {
          observer.unobserve(node)
          observer.observe(node)
          return
        }
        observer.disconnect()
        sent = true
        void send.current?.(work)
      }, 400)
    })
    const watch = () => {
      clearTimeout(timer)
      observer.disconnect()
      if (!document.hidden && !sent) observer.observe(node)
    }
    watch()
    document.addEventListener('visibilitychange', watch)
    return () => {
      clearTimeout(timer)
      observer.disconnect()
      document.removeEventListener('visibilitychange', watch)
    }
  }, [work])
  return body
}

/** The end of a background job was read (its card's id). */
export async function visitJob(backend, card) {
  try {
    const response = await backend.request('/brain/v2/actions/' + encodeURIComponent(card) + '/job', { method: 'POST',
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ do: 'seen' }) })
    if (response.ok) tellTabs('kalmex-result-read')
  } catch { /* the line stays until the next visit */ }
}

export async function visitResult(backend, work) {
  try {
    const response = await backend.request('/background/actions/result-visit?work=' + encodeURIComponent(work), { method: 'POST' })
    if (response.ok) tellTabs('kalmex-result-read')
  } catch { /* A failed mark leaves the Home reminder for the next visit. */ }
}
