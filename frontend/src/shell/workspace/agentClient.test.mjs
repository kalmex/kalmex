import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createAgentClient, modeChip } from './agentClient.js'
import { checkScreens } from '../../../../packages/kalmex-ui/scripts/check-screens.mjs'
import { WAITING_FOR_THE_LANGUAGE_SYSTEM } from '../i18n/englishOnly.js'

const HERE = dirname(fileURLToPath(import.meta.url))
const locale = (name) => JSON.parse(readFileSync(join(HERE, '../i18n/locales', name), 'utf8'))

test('the settings client calls the settings, mode, pause and resume routes', async () => {
  const calls = []
  const backend = { request: async (path, init) => { calls.push([path, init && init.method, init && init.body]); return new Response(JSON.stringify({ modes: {} }), { status: 200 }) } }
  const c = createAgentClient({ backend })
  assert.deepEqual(Object.keys(c).sort(), ['pause', 'resume', 'setMode', 'settings'])
  await c.settings(); await c.setMode('record', 'auto'); await c.pause(); await c.resume()
  assert.deepEqual(calls.map(([p, m]) => `${m || 'GET'} ${p}`), ['GET /agent/settings', 'PUT /agent/settings/modes/record',
    'POST /agent/pause', 'POST /agent/resume'])
  assert.equal(JSON.parse(calls[1][2]).mode, 'auto')
  assert.equal(modeChip('auto'), 'done')
  const refused = createAgentClient({ backend: { request: async () => new Response(JSON.stringify({ detail: 'Owners and admins only' }), { status: 403 }) } })
  await assert.rejects(refused.setMode('delete', 'auto'), /Owners and admins only/)
})

test('every word of the agent screens and cards is in English and Hebrew', () => {
  const en = locale('en.json')
  const he = locale('he.json')
  const ours = Object.keys(en).filter(k => k.startsWith('ws.agent.') || k.startsWith('chat.receipt.') || k.startsWith('chat.card.field.') || k === 'ws.biz.agent')
  // every key the agent window reads by name has its English words (and, below, its Hebrew or its place on the waiting list)
  const source = readFileSync(join(HERE, './AgentWindow.jsx'), 'utf8')
  const read = [...new Set([...source.matchAll(/\bt\('((?:ws\.agent|chat\.receipt|chat\.card\.field)\.[\w.]+)'/g)].map((m) => m[1]))]
  const kinds = ['read', 'draft', 'record', 'delete', 'send', 'post']      // the kinds of services/agent/kinds.py; post: added tools
  const modeKeys = ['off', 'ask', 'auto'].map(mode => `ws.agent.mode.${mode}`)
  for (const kind of kinds) read.push(`ws.agent.kind.${kind}`)
  read.push(...modeKeys)
  assert.deepEqual(read.toSorted(), ours.filter(k => k.startsWith('ws.agent.')).toSorted(),
    'the settings window and its English words cover exactly the same keys')
  assert.ok(ours.length > 0)
  // the English-only keys waiting for the language system show their English sentence
  const waiting = new Set(WAITING_FOR_THE_LANGUAGE_SYSTEM)
  for (const k of ours) assert.ok(he[k] && he[k] !== en[k] || /\{\{/.test(en[k]) || (waiting.has(k) && !(k in he)), `Hebrew for ${k}`)
})

test('agent settings, approval cards, table and list bodies, and the chat list use kit parts', () => {
  const problems = checkScreens([join(HERE, './AgentWindow.jsx'), join(HERE, '../../hud/chat2/rows/Cards.jsx'),
    join(HERE, '../../hud/chat/cards/CardParts.jsx'), join(HERE, '../../hud/chat/ChatsWindow.jsx')])
  assert.deepEqual(problems, [])
})

test('Pause all and Resume all are one change: the window shows what was saved, never a half-done pause', () => {
  // S18 - REGISTRY-SLICE-3: both switches and the work held for the pause change in one database transaction
  // (kalmex_business_pause), so the window has no "may not have reached" line any more
  const source = readFileSync(join(HERE, './AgentWindow.jsx'), 'utf8')
  assert.doesNotMatch(source, /background_unconfirmed|pausedPartly|resumedPartly/)
  assert.match(source, /setDone\(v && v\.paused \? t\('ws\.agent\.pausedNow'\) : t\('ws\.agent\.resumedNow'\)\)/)
  const en = locale('en.json')
  for (const key of ['ws.agent.pausedNow', 'ws.agent.resumedNow']) assert.ok(en[key], key)
})
