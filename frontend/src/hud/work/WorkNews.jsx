// A background job that ended, or waits for a yes, says so wherever the person is in the app: one short notice, from the one
// record of work (workRecord.js), which a note of work keeps current. In the chat of the job the answer itself comes, so
// nothing is said there; what ended while the person was away stands in Work and reports and in the line under Overview.
import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { useKalmex } from '@kalmex/ui/react'
import { newsOf, useWorkRecord } from './workRecord.js'

const chatOnScreen = () => document.querySelector('[data-hud="chat-panel"]')?.dataset.chatId

export function WorkNews() {
  const { t } = useTranslation()
  const { toast } = useKalmex()
  const work = useWorkRecord()
  const known = useRef(null)                       // job -> its state when it was last read here
  const items = work.got?.items
  useEffect(() => {
    if (!items || work.stale) return
    const now = new Map(items.filter(row => row.job).map(row => [row.job, row.state]))
    const before = known.current
    known.current = now
    if (!before) return
    for (const row of items) {
      if (!row.job || !before.has(row.job) || before.get(row.job) === row.state) continue
      const news = newsOf(row)
      if (news && (row.chat !== chatOnScreen() || document.hidden)) toast(t(news, { title: row.title }), 6000)
    }
  }, [items, work.stale, t, toast])
  return null
}
