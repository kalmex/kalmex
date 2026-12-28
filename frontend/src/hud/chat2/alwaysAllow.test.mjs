// S18.332 ALWAYS-ALLOW: the card's third choice. The backend decides whether a card offers it (the kind's own field,
// never after outside text) and sends it with the card; the screen only draws it for an owner or admin, and sends it as
// part of the one decision. Its lines come from the translation file.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { applyEvent, initialState, openApprovals } from './requestState.js'
import { canManage } from '../../components/account/roles.js'
import { actionText } from './actionText.js'
import { screenSource } from './screenSource.mjs'
import { ev } from './eventFakes.mjs'

const CHAT = JSON.parse(readFileSync(new URL('./locales/en.json', import.meta.url), 'utf8'))
const cards = screenSource('rows/Cards.jsx')
const rows = screenSource('rows/RequestRow.jsx')
const stream = readFileSync(new URL('./requestStream.js', import.meta.url), 'utf8')
const runtime = screenSource('useChatRuntime.js')

function opened(extra = {}) {
  let s = initialState()
  for (const e of [
    ev(1, 'request.received', 'q1', { message: 'Add a task', origin: 'person', request_seq: 1 }),
    ev(2, 'approval.opened', 'q1', { approval_id: 'a1', title: 'Create a task: Call the office', summary: 'Title: Call',
      note: '', ...extra }),
  ]) s = applyEvent(s, e)
  return s
}

test('the standing offer the backend sent stays on the card, and the decision that carries it closes the card', () => {
  const s = opened({ standing: { kind: 'record' } })
  assert.deepEqual(openApprovals(s, 'q1').map(a => a.standing), [{ kind: 'record' }])
  const decided = applyEvent(s, ev(3, 'approval.decided', 'q1', { approval_id: 'a1', state: 'approved',
    always: { kind: 'record', saved: true } }))
  assert.deepEqual(openApprovals(decided, 'q1'), [], 'a decided card is not open')
  assert.deepEqual(decided.approvals.a1.always, { kind: 'record', saved: true })
  assert.deepEqual(decided.approvals.a1.standing, { kind: 'record' }, 'the offer is not lost when the decision arrives')
})

test('a card with no offer from the backend carries none', () => {
  assert.equal(openApprovals(opened(), 'q1')[0].standing, undefined)
})

test('only an owner or admin is offered it; a member never', () => {
  assert.equal(canManage('owner'), true)
  assert.equal(canManage('admin'), true)
  assert.equal(canManage('member'), false)
  assert.equal(canManage(''), false)
  // the card is given the offer by the one place that decides what a person may do with an action
  assert.match(rows, /canAlways=\{permission\.always\}/)
  for (const [role, offered] of [['owner', true], ['admin', true], ['member', false], ['', false], [undefined, false]]) {
    assert.equal(actionText('pending', role, { mine: true }).always, offered, `own pending action, role ${role}`)
    assert.equal(actionText('pending', role, { mine: false }).always, false, `another person's action, role ${role}`)
    assert.equal(actionText('done', role, { mine: true }).always, false, 'only a pending action')
  }
})

test('the button needs the backend offer, the role and the Approve button; its click is one approving call', () => {
  assert.match(cards, /canAlways && at\.buttons\.includes\('approve'\) && kindWords\(t, approval\.standing\?\.kind\)/)
  assert.match(cards, /onDecide\(approval\.approval_id, true, true\)/)
  assert.match(runtime, /decide\(aid, approve, always = false\)/)
  assert.match(runtime, /always && approve \? \{ always: true \}/)
  assert.match(stream, /item\.always \? \{ always: true \} : \{\}/)
  assert.match(stream, /'approve', 'always', 'status'/, 'a decision kept in the browser keeps it')
})

test('every line of it is in the translation file, by kind, with nothing typed on the screen', () => {
  for (const key of ['hud.chat2.alwaysAllow', 'hud.chat2.alwaysSaved', 'hud.chat2.alwaysNotSaved', 'hud.chat2.doneByRule',
    'hud.chat2.always.record']) assert.ok(CHAT[key], key)
  assert.equal(CHAT['hud.chat2.alwaysAllow'].replace('{{what}}', CHAT['hud.chat2.always.record']),
    'Always allow tasks, calendar blocks and saved customers')
  assert.match(CHAT['hud.chat2.alwaysSaved'], /What Kalmex may do/, 'the confirmation says where to take it back')
  assert.match(CHAT['hud.chat2.alwaysNotSaved'], /not saved/)
  assert.doesNotMatch(cards, />\s*Always allow/, 'no English typed in the card')
  assert.doesNotMatch(JSON.stringify(CHAT), /[\u2013\u2014]/, 'no em or en dash')
})

test('the receipt of an automatic action says why it ran, from its own allowed_by', () => {
  assert.match(cards, /allowedBy\?\.by === 'rule'/)
  assert.match(cards, /hud\.chat2\.doneByRule/)
  assert.match(rows, /allowedBy=\{receipt\.allowed_by\}/)
  assert.match(rows, /state\.approvals\[receipt\.allowed_by\?\.approval_id\]/, 'the line of an approved card shows beside its receipt')
})
