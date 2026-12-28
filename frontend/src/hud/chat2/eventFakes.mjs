// The one contract-valid fake of what the chat's stream sends. Every test that feeds the
// screen events or frames builds them here, never by hand: `ev` fills each durable type's required fields the way the
// real writers store them (the database record functions and the B3 legacy writer always write every key, as JSON
// null when empty) and REFUSES to build an event or frame the screen's contract (docs/evidence/b5/frames.schema.json,
// receiver mode) would ignore, so a test can never pass because its events were silently dropped. Tests only; nothing
// here is built into the app. Node and the browser tests (kit-reference) both import it.
import { problems } from './frameContract.mjs'

export const AT = '2026-11-15T00:00:00Z'
export const TEST_PERSON = 'p1'

// what every writer sends besides the fields a test names (the receiver accepts routing `{}`, D2)
const DEFAULTS = {
  'request.received': (seq) => ({ author_id: TEST_PERSON, origin: 'person', origin_ref: null, request_seq: seq }),
  'request.outcome': () => ({ basis: null, routing: {} }),
  'ack.committed': () => ({ reply_to_seq: 1 }),
  'answer.committed': () => ({ written_by: 'conversation', work_item_id: null, form: null, control: null, cannot: null,
    notes: null, links: null, outputs: null, reply_to_seq: 1 }),
  'request.state': () => ({ failure: null }),
  'work.created': () => ({ kind: 'long', executor: 'worker', budget_usd: null }),
  'work.state': () => ({ stopping: false, reason_code: null, spent_usd: null, budget_usd: null, executor: 'worker' }),
}

function valid(frame) {
  const out = problems(frame, 'receiver')
  if (out.length) throw new Error(`a fake outside the contract (the screen would ignore it): ${out.join('; ')}`)
  return frame
}

/** One durable event, contract-valid for the screen, or an error naming what is missing. */
export const ev = (seq, type, request_id, data = {}, at = AT) =>
  valid({ seq, type, request_id, at, data: { ...(DEFAULTS[type] ? DEFAULTS[type](seq) : {}), ...data } })

export const received = (seq, id, message, extra = {}) => ev(seq, 'request.received', id, { message, request_seq: seq, ...extra })

/** The B5 routing a P3a writer sends (sender-complete).*/
export const routing = (reason = 'conversation_fixed', extra = {}) => ({ conversation: 'claude-sonnet-5-5@low', reason,
  fallback_from: null, retries: 0, first_word_ms: 900, tainted: false, ...extra })

/** The routing the live B3 legacy writer stores today (backend/services/brain/legacy.py `_routing`, verbatim keys).*/
export const LEGACY_ROUTING = Object.freeze({ conversation: null, served_by: 'model-x', reason: 'old_runtime' })

/** Live words of the conversation (P3a's keyed frame; `legacy: true` gives the B3 writer's frame without a key).*/
export const words = (request_id, at, text, { attempt = 1, generation = 1, part = 'answer', legacy = false } = {}) =>
  valid(legacy ? { type: 'text', request_id, part, at, text } : { type: 'text', request_id, part, by: 'conversation', at, text, attempt, generation })

/** The work's words (B4's writer).*/
export const workWords = (request_id, at, text) => valid({ type: 'text', request_id, part: 'answer', by: 'work', at, text })

/** A drop of one attempt's words. */
export const drop = (request_id, { attempt = 1, generation = 1, part = 'answer' } = {}) =>
  valid({ type: 'drop', request_id, part, attempt, generation, drop: true })
