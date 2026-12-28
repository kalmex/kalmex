import test from 'node:test'
import assert from 'node:assert/strict'
import React, { useEffect, useState } from 'react'
import { act, create } from 'react-test-renderer'
import { armEntrance, entranceArmed, readEntranceCheck } from './entrance.js'
import { useCheckResult as useEntranceSystemCheck } from './useCheckResult.js'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

function setup(t) {
  const values = new Map()
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'sessionStorage')
  Object.defineProperty(globalThis, 'sessionStorage', { configurable: true, value: {
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: key => values.delete(key),
  } })
  let tree
  t.after(async () => {
    await unmount()
    if (previous) Object.defineProperty(globalThis, 'sessionStorage', previous)
    else delete globalThis.sessionStorage
  })
  armEntrance()

  let respond
  let requests = 0
  let current
  const backend = { json() {
    requests += 1
    return new Promise(resolve => { respond = resolve })
  } }
  function Screen({ first, personId, workspaceId }) {
    const [people, setPeople] = useState(first)
    const check = useEntranceSystemCheck({ ready: true, backend, personId, workspaceId, people, open: setPeople })
    useEffect(() => { current = { people, setPeople, check } })
    return null
  }

  async function mount(first = null, personId = 'person', workspaceId = 'business') {
    await act(async () => { tree = create(React.createElement(Screen, { first, personId, workspaceId })) })
  }
  async function unmount() {
    if (tree) await act(async () => { tree.unmount(); tree = null })
  }
  return {
    mount, unmount, get current() { return current }, get requests() { return requests },
    record: (state = 'failed') => act(async () => respond([{ key: 'worker', state, action: 'background' }])),
    close: () => act(async () => current.setPeople(null)),
    shown: () => act(async () => current.check.onShown()),
  }
}

function listening(t) {
  const events = new EventTarget()
  for (const name of ['addEventListener', 'removeEventListener']) {
    Object.defineProperty(globalThis, name, { configurable: true, value: events[name].bind(events) })
    t.after(() => { delete globalThis[name] })
  }
  return events
}

test('idle sign-in opens the recorded failure and consumes it only on presentation', async t => {
  const ui = setup(t)
  await ui.mount()
  await ui.record()
  assert.equal(ui.current.people, 'system-check-auto')
  assert.equal(ui.current.check.rows[0].state, 'fail')
  assert.deepEqual(readEntranceCheck()?.rows, ui.current.check.rows)
  await ui.shown()
  assert.equal(readEntranceCheck(), null)
  assert.equal(ui.current.check.rows[0].state, 'fail')
  await ui.close()
  assert.equal(ui.current.people, null)
})

test('a failure waits behind Businesses and opens after it closes', async t => {
  const ui = setup(t)
  await ui.mount('businesses')
  await ui.record()
  assert.equal(ui.current.people, 'businesses')
  assert.equal(readEntranceCheck()?.rows[0].key, 'worker')
  await ui.close()
  assert.equal(ui.current.people, 'system-check-auto')
  assert.equal(ui.current.check.rows[0].key, 'worker')
})

test('reload restores unshown rows within their scope and does not repeat the check', async t => {
  const ui = setup(t)
  await ui.mount('businesses')
  await ui.record()
  await ui.unmount()
  await ui.mount(null, 'another-person')
  assert.equal(ui.current.people, null)
  await ui.unmount()
  await ui.mount(null, 'person', 'another-business')
  assert.equal(ui.current.people, null)
  await ui.unmount()
  await ui.mount()
  assert.equal(ui.current.people, 'system-check-auto')
  assert.equal(ui.current.check.rows[0].state, 'fail')
  assert.equal(ui.requests, 1)
  await ui.shown()
  await ui.unmount()
  await ui.mount()
  assert.equal(ui.current.people, null)
  assert.equal(ui.requests, 1)
})

test('a nonfailure finishes the sign-in check without saving or opening a window', async t => {
  const ui = setup(t)
  await ui.mount()
  await ui.record('not_tested')
  assert.equal(ui.current.people, null)
  assert.equal(readEntranceCheck(), null)
  assert.equal(entranceArmed(), false)
})

test('a check after saving a key opens on a fresh refusal, not during the setup window', async t => {
  const events = listening(t)
  const ui = setup(t)
  await ui.mount('keys')
  await ui.record('ok')
  events.dispatchEvent(new Event('kalmex-ai-changed'))
  assert.equal(ui.requests, 2)
  await ui.record()
  assert.equal(ui.current.people, 'keys')
  await ui.close()
  assert.equal(ui.current.people, 'system-check-auto')
})

test('closing a manual window while the sign-in request runs does not reopen it', async t => {
  const ui = setup(t)
  await ui.mount()
  await act(async () => ui.current.setPeople('system-check'))
  await ui.close()
  await ui.record()
  assert.equal(ui.current.people, null)
})

test('a closed check stays closed on every later page load and key notice, until the next sign-in', async t => {
  const events = listening(t)
  // the live line says "read your AI again" each time it connects, so each page load asks for a check
  const notice = async () => {
    await act(async () => { events.dispatchEvent(new Event('kalmex-ai-changed')) })
    await ui.record()
  }
  const ui = setup(t)
  await ui.mount()
  await ui.record()
  assert.equal(ui.current.people, 'system-check-auto')
  await ui.shown()
  await ui.close()
  await notice()
  assert.equal(ui.current.people, null)
  await ui.unmount()
  await ui.mount()
  await notice()
  assert.equal(ui.current.people, null)
  await ui.unmount()
  armEntrance()
  await ui.mount()
  await ui.record()
  assert.equal(ui.current.people, 'system-check-auto')
})

test('a check opened by hand and closed does not come back by itself', async t => {
  const events = listening(t)
  const ui = setup(t)
  await ui.mount()
  await ui.record('ok')
  await act(async () => ui.current.setPeople('system-check'))
  await ui.close()
  await act(async () => { events.dispatchEvent(new Event('kalmex-ai-changed')) })
  await ui.record()
  assert.equal(ui.current.people, null)
})
