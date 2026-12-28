// The B5 chat stream contract, read from its one source: docs/evidence/b5/frames.schema.json.
// A tiny validator for the schema's own small language (its `language` key); the server's twin is
// backend/tests/b5_frames.py. Tests only: nothing here is built into the app (the app keeps its own list,
// requestState.js FRAME_KINDS, and a test holds the two equal).
//
//   kindOf(frame)                     the kind name ('text.conversation', 'drop', 'request.outcome', ...) or null
//   problems(frame, mode)             plain problems; [] means the frame is in the contract ('sender' or 'receiver')
//   messageKind(method, path, body)   the screen message a call is, or null
import schema from '../../../../docs/evidence/b5/frames.schema.json' with { type: 'json' }

export const SCHEMA = schema

/** Misuses of the schema's own language: a `receiver_enum` on a field with no `enum` would widen nothing and hide a
 *  mistake, so the reader refuses to load such a schema (fix round 2). */
export function languageProblems(node, where = 'schema') {
  if (Array.isArray(node)) return node.flatMap((item, i) => languageProblems(item, `${where}[${i}]`))
  if (!node || typeof node !== 'object') return []
  const own = 'receiver_enum' in node && !Array.isArray(node.enum) ? [`${where}: receiver_enum without an enum`] : []
  return [...own, ...Object.entries(node).flatMap(([key, value]) => languageProblems(value, `${where}.${key}`))]
}
const { language: _words, ...specs } = SCHEMA      // the `language` key only describes the words
const misused = languageProblems(specs)
if (misused.length) throw new Error(`frames.schema.json: ${misused.join('; ')}`)
export const SERVER = SCHEMA.server_frames
export const DURABLE = SCHEMA.durable_events
export const MESSAGES = SCHEMA.screen_messages
export const KINDS = Object.freeze([...Object.keys(SERVER), ...Object.keys(DURABLE)])
export const VIEWS = Object.freeze([...SCHEMA.screen_views])
export const ORDER_RULES = Object.freeze([...SCHEMA.order_rules])

// ------------------------------------------------------------------ the routes' answers (B5-OUT1, `screen_answers`)

const SHAPES = ['writer started', 'writer alive', 'writer null', 'object', 'other']

/** Plain problems of a `screen_answers` section; the reader refuses to load a schema with any (B5-OUT1).*/
export function answerProblems(section, messages = MESSAGES) {
  const out = []
  if (!section || typeof section !== 'object') return ['screen_answers: missing']
  const { events = [], statuses = [], reason_field: fields = {}, routes = {} } = section
  for (const [route, spec] of Object.entries(routes)) {
    const at = `screen_answers.${route}`
    if (!(route in messages)) out.push(`${at}: not a screen message`)
    if (!['detail', 'code'].includes(fields[route])) out.push(`${at}: no reason_field`)
    if (!Array.isArray(spec)) {
      if (!spec || !Array.isArray(routes[spec.same_as])) out.push(`${at}: same_as names no route with rows`)
      continue
    }
    const seen = new Set()
    for (const [i, row] of spec.entries()) {
      const where = `${at}[${i}]`
      const status = row.status
      if (!(Number.isInteger(status) && status >= 100 && status <= 599) && !statuses.includes(status)) out.push(`${where}: status ${status}`)
      if (typeof row.reason !== 'string' || !row.reason) out.push(`${where}: no reason`)
      if (status === '2xx' && !SHAPES.includes(row.reason)) out.push(`${where}: a 2xx reason is a body shape`)
      if (!events.includes(row.event)) out.push(`${where}: event ${row.event}`)
      if ('adopted' in row && !events.includes(row.adopted)) out.push(`${where}: adopted ${row.adopted}`)
      const key = `${status} ${row.reason}`
      if (seen.has(key)) out.push(`${where}: ${key} twice`)
      seen.add(key)
    }
    for (const must of ['none any', 'other any', '2xx other']) if (!seen.has(must)) out.push(`${at}: no row ${must}`)
  }
  return out
}
const answersWrong = answerProblems(SCHEMA.screen_answers)
if (answersWrong.length) throw new Error(`frames.schema.json: ${answersWrong.join('; ')}`)
export const SCREEN_ANSWERS = SCHEMA.screen_answers

/** The rows of one route, `same_as` followed. */
export function answersOf(route) {
  const spec = SCREEN_ANSWERS.routes[route]
  return Array.isArray(spec) ? spec : SCREEN_ANSWERS.routes[spec.same_as]
}

const TYPES = {
  string: v => typeof v === 'string',
  integer: v => Number.isInteger(v),
  number: v => typeof v === 'number' && Number.isFinite(v),
  boolean: v => typeof v === 'boolean',
  object: v => v !== null && typeof v === 'object' && !Array.isArray(v),
  array: v => Array.isArray(v),
}

/** Characters as the database counts them (char_length: code points), never UTF-16 units (the schema's `length`). */
export function chars(text) {
  let n = 0
  for (const _ of text) n += 1
  return n
}

function field(where, spec, value, mode, out) {
  if (value === null) {
    if (!spec.nullable) out.push(`${where}: null not allowed`)
    return
  }
  const kind = spec.type
  if (kind && !TYPES[kind](value)) { out.push(`${where}: not a ${kind}`); return }
  if ('const' in spec && value !== spec.const) out.push(`${where}: must be ${JSON.stringify(spec.const)}`)
  // receiver_enum: values only the screen accepts (a live writer stores them; no sender of the contract may send them)
  const allowed = spec.enum && (mode === 'receiver' ? [...spec.enum, ...(spec.receiver_enum || [])] : spec.enum)
  if (allowed && !allowed.includes(value)) out.push(`${where}: ${JSON.stringify(value)} not one of ${allowed.join(', ')}`)
  if (kind === 'integer' || kind === 'number') {
    if ('min' in spec && value < spec.min) out.push(`${where}: below ${spec.min}`)
    if ('max' in spec && value > spec.max) out.push(`${where}: above ${spec.max}`)
  }
  if (kind === 'string') {
    const length = chars(value)
    if (length < (spec.minLength || 0)) out.push(`${where}: shorter than ${spec.minLength}`)
    if ('maxLength' in spec && length > spec.maxLength) out.push(`${where}: longer than ${spec.maxLength}`)
  }
  if (kind === 'object' && spec.fields) object(where, spec.fields, spec.extra || 'forbidden', value, mode, out)
  if (kind === 'array' && spec.items) value.forEach((item, i) => field(`${where}[${i}]`, spec.items, item, mode, out))
}

function object(where, fields, extra, value, mode, out) {
  for (const [name, spec] of Object.entries(fields)) {
    const need = spec.required ?? false
    if (!(name in value)) {
      if (need === true || (need === 'sender' && mode === 'sender')) out.push(`${where}.${name}: missing`)
      continue
    }
    field(`${where}.${name}`, spec, value[name], mode, out)
  }
  if (extra === 'forbidden') for (const name of Object.keys(value)) if (!(name in fields)) out.push(`${where}.${name}: not in the contract`)
}

export function kindOf(frame) {
  if (!frame || typeof frame !== 'object' || Array.isArray(frame)) return null
  if (Number.isInteger(frame.seq)) return frame.type in DURABLE ? frame.type : null
  for (const [name, spec] of Object.entries(SERVER)) {
    const ok = Object.entries(spec.match).every(([k, want]) => Array.isArray(want)
      ? want.includes(frame[k] === undefined ? null : frame[k]) : frame[k] === want)
    if (ok) return name
  }
  return null
}

export function problems(frame, mode = 'sender') {
  if (mode !== 'sender' && mode !== 'receiver') throw new Error(`mode ${mode}`)
  const kind = kindOf(frame)
  if (!kind) return [`not a frame of the contract: ${JSON.stringify(frame).slice(0, 120)}`]
  const out = []
  if (kind in DURABLE) {
    const env = SCHEMA.durable_envelope
    object('event', env.fields, env.extra, frame, mode, out)
    if (TYPES.object(frame.data)) object(`${kind}.data`, DURABLE[kind].data, DURABLE[kind].extra, frame.data, mode, out)
    return out
  }
  object(kind, SERVER[kind].fields, SERVER[kind].extra, frame, mode, out)
  return out
}

function pathRe(pattern) {
  const esc = pattern.replace(/[.*+?^$()|[\]\\]/g, '\\$&')
  return new RegExp('^' + esc.replace(/\{int\}/g, '\\d+').replace(/\{[a-z]+\}/g, '[^/?]+') + '$')
}

export function messageKind(method, path, body) {
  for (const [name, spec] of Object.entries(MESSAGES)) {
    if (spec.method !== method || !pathRe(spec.path).test(path)) continue
    if (spec.body === null) {
      if (body === null || body === undefined || body === '' || (TYPES.object(body) && !Object.keys(body).length)) return name
      continue
    }
    if (!TYPES.object(body)) continue
    const out = []
    object(name, spec.body, spec.extra || 'forbidden', body, 'sender', out)
    if (!out.length) return name
  }
  return null
}
