// A message that failed because its AI company refused, while a model of another company is ready: one button names that model and
// goes on there in one press (aiResume.js readyModel). The saved choice is not touched, and nothing is offered that can not answer.
import test, { afterEach } from 'node:test'
import assert from 'node:assert/strict'
import { act } from 'react-test-renderer'
import { browserEnv, byTestId, chatScreen, ev, received, shown } from './deliveryFakes.mjs'

const OPEN = []
afterEach(async () => { while (OPEN.length) { try { await OPEN.pop().unmount() } catch { /* gone */ } } })

const VIEW = (model, provider) => ({ role: 'owner', providers: [], moved: [], models: [{ id: 'gpt-6-luna', label: 'GPT 6 Luna', provider: 'openai' },
  { id: 'claude-sonnet-5-5', label: 'Claude Sonnet 5.5', provider: 'anthropic' }].filter(m => !provider || m.provider === provider),
kinds: [{ kind: 'conversation', honoured: true, levels: [], values: {}, rows: {}, reference: {}, resolved: { model, layer: 'kalmex', dropped: [] } }] })
const failedBy = (code) => [received(1, 'q1', 'hi'), ev(2, 'request.state', 'q1', { state: 'failed', failure: { code, plain_key: code } })]

async function screen({ model = 'gpt-6-luna', states = { openai: 'works', anthropic: 'no_credit' } } = {}) {
  const browser = browserEnv()
  // the server says that this waiting message was sent by itself already (POST .../resume): what is left is the person's press
  const s = await chatScreen({ browser, workspaceRole: 'owner', onPost: (body) => (body ? 202 : { status: 200, body: { sent: false, reason: 'already_tried' } }),
    globals: { testWorkspace: { id: 'w1' }, setInterval, clearInterval } })
  OPEN.push(s)
  const [json, request] = [s.backend.json, s.backend.request]
  const view = (path) => (/^\/models(\?|$)/.test(path) ? VIEW(model) : null)
  s.backend.json = async (path) => (path === '/ai/state' ? { state: 'works', can_add_key: true,
    providers: Object.entries(states).map(([provider, state]) => ({ provider, state })) } : view(path) || json(path))
  s.backend.request = async (path, init) => (view(path) && !init?.method ? { ok: true, status: 200, headers: { get: () => null }, json: async () => view(path) } : request(path, init))
  await act(async () => { browser.win.dispatchEvent(new Event('kalmex-ai-changed')) })
  await s.settle()
  return s
}

for (const code of ['provider_quota', 'key_refused', 'no_model']) {
  test(`failed with ${code}: one button, one press, and the message goes on with the model that is ready`, async () => {
    const s = await screen()
    await s.push(failedBy(code))
    const [button] = byTestId(s.ui, 'chat2-answer-with')
    assert.ok(button, shown(s.ui))
    assert.deepEqual(button.children.map(c => c.children?.join('') ?? c).join(''), 'Answer with GPT 6 Luna')
    assert.equal(s.count('chat2-retry') + s.count('chat2-add-key'), 0, 'one button, not three')
    assert.match(shown(s.ui), /Another one of yours is ready/)
    await s.click('chat2-answer-with')
    const sent = s.posts('retry')
    assert.equal(sent.length, 1)
    assert.deepEqual([sent[0].body.message, sent[0].body.origin_ref], ['hi', 'q1'])
    assert.equal(s.count('chat2-answer-with'), 0, 'a second press starts nothing')
    assert.ok(!s.calls.some(c => /^\/models\/(chats|mine|business)/.test(c.path)), 'the saved choice stays')
  })
}

test('nothing is offered while the model that would answer belongs to the company that refused, or for another failure', async () => {
  const s = await screen({ model: 'claude-sonnet-5-5' })
  await s.push(failedBy('provider_quota'))
  assert.equal(s.count('chat2-answer-with'), 0)
  assert.equal(s.count('chat2-retry'), 1)
  const other = await screen()
  await other.push(failedBy('failed'))
  assert.deepEqual([other.count('chat2-answer-with'), other.count('chat2-retry')], [0, 1])
})
