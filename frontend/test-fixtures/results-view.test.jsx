import React from 'react'
import { markdownPlain, markdownTitle } from '../../packages/kalmex-ui/src/js/markdown.js'
import { createRoot } from 'react-dom/client'
import { KalmexProvider } from '@kalmex/ui/react'
import '@kalmex/ui/tokens.css'
import '@kalmex/ui/kit.css'
import '../src/hud/hud.css'
import { initI18n, kitMessages } from '../src/shell/i18n/index.js'
import { setLocaleSettings } from '../src/lib/format.js'
import HistoryScreen from '../src/components/history/HistoryScreen.jsx'
import ChatScreen from '../src/hud/chat2/ChatScreen.jsx'
import { KalmexWords } from '../src/hud/chat2/rows/KalmexWords.jsx'
import { ev, received } from '../src/hud/chat2/eventFakes.mjs'
import { backendOf } from './chat-backend.mjs'
const i18n = initI18n({ language: 'en' })
setLocaleSettings({ language: 'en', timezone: 'Etc/GMT-2' })
import { report as storedReport } from './results-data.mjs'
const query = new URLSearchParams(location.search)
const report = query.has('compatibility') ? '## Summary\nA **bold** and ***bold italic*** reply.\n\n---\n#### Details\n• First point\n• Second point\n\n***\n##### More\n+ Another point\n1. Review\n\n###### End\n___' : storedReport
localStorage.setItem('kalmex:prefs:v1:results-fixture', JSON.stringify({ lang: 'en', dir: 'ltr', motion: 'reduce', calm: query.has('calm') ? 'on' : 'off' }))
const wide = '## Wide table\n\n| Capacity | Rate | Location | Connection | Status | Supplier | Validity | Notes |\n|---|---|---|---|---|---|---|---|\n| 100 kW | 0.41 | Main site | Grid | Ready | Example | 2026 | Approved |'
const unsafe = '<script>window.executed=true</script> <img src=x onerror="window.executed=true"> [Run](javascript:alert(1))'
const request = query.has('older') ? 'Compare energy tariffs ' + 'Details. '.repeat(600) : 'Compare energy tariffs'
window.fixtureOlderCalls = 0
const results = Array.from({ length: 24 }, (_, i) => ({ id: `r${i}`, title: 'Raw job instructions: research tariffs and explain all options', answer: query.has('unsafe') ? unsafe : query.has('wide') ? wide : report, kind: 'report', conversation_id: 'c1', inputs: { owner_request: request.slice(0, 4000), requested_at: query.has('no-request-date') ? undefined : '2026-11-13T10:00:00Z' }, completed_at: `2026-11-${String(13 - Math.floor(i / 3)).padStart(2, '0')}T10:00:00Z`, shared: false, can_share: true }))
const threads = Array.from({ length: 24 }, (_, i) => ({ id: `c${i + 1}`, title: `Energy planning ${i + 1}`, last_message_at: '2026-11-13T10:00:00Z', can_write: true, message_count: 2, results: [] }))
const api = {
  listResults: async () => ({ results: results.map(({ answer, ...r }) => ({ ...r, report_title: markdownTitle(answer, ''), preview: markdownPlain(answer).slice(0, 240), conversation_title: 'Energy planning 1' })), next_offset: null }),
  openResult: async id => results.find(r => r.id === id),
  listThreads: async () => ({ threads, next_offset: null }),
  openThread: async id => threads.find(t => t.id === id),
  messagesPage: async (_, before) => {
    if (before) { window.fixtureOlderCalls++; if (query.has('page-error')) throw new Error('Page unavailable') }
    const newer = query.has('older') && !before
    return { messages: [{ id: newer ? 'm3' : 'm1', turn_id: newer ? 't2' : 't1', role: 'user', content: request, created_at: newer ? '2026-11-14T10:00:00Z' : '2026-11-13T10:00:00Z' }, { id: newer ? 'm4' : 'm2', turn_id: newer ? 't2' : 't1', role: 'assistant', complete: true, content: report }], next_before: newer ? 'older' : null }
  },
  shareResult: async (_, shared) => ({ shared }),
  shareThread: async (_, shared) => ({ shared }),
}
const backend = backendOf({ frames: [
  received(1, 'request', request),
  ev(2, 'request.outcome', 'request', { outcome: 'answer' }),
  ev(3, 'answer.committed', 'request', { kind: 'answer', text: report }),
  ev(4, 'request.state', 'request', { state: 'answered' }),
] })
createRoot(document.getElementById('root')).render(<KalmexProvider person="results-fixture" messages={kitMessages(i18n.t.bind(i18n))}>
  <div>{query.has('chat-panel') ? <ChatScreen phone={innerWidth < 600} orbRight backend={backend} me="p1" onClose={() => {}} /> : query.has('chat-preview') ? <KalmexWords testid="result-answer" text={report} /> : <HistoryScreen api={api} lang="en" onBack={() => {}} onClose={() => {}} />}</div>
</KalmexProvider>)
