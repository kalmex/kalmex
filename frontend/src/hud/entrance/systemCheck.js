import { isReason } from '../../shell/workspace/connectionsClient.js'

// Only these repair destinations and diagnostic names may reach the screen.
export const CHECKS = ['ai_keys', 'brain', 'jobs', 'web', 'background', 'connections', 'spending', 'database',
  'worker', 'backup', 'update', 'service', 'provider_balance', 'credits', 'payment']
export const FIXES = ['keys', 'service', 'connections', 'models', 'usage', 'background', 'update', 'businesses']
export const failedCheck = () => [{ key: 'service', state: 'unknown', fix: 'service' }]
export function checkRows(data) {
  const setting = /^(?:(?:web|background)\.[a-zA-Z][a-zA-Z0-9_]+|custom\.[\w.-]+)$/
  const providerKey = /^key\.[a-z0-9_]+$/
  if (!Array.isArray(data) || !data.length) return failedCheck()
  // what nobody set up is one calm line of the server, no result of a test: a second line about the same thing goes
  const optional = data.filter(r => r?.key === 'optional' && typeof r.words === 'string')
  const asked = data.filter(r => r?.key !== 'optional' && !(optional.length && r?.code === 'source_missing'))
  const known = asked.filter(r => CHECKS.includes(r?.key) || setting.test(r?.key) || providerKey.test(r?.key))
  const rows = known.map(r => ({
    ...(setting.test(r.key) && typeof r.words === 'string' ? { words: r.words } : {}),
    ...(providerKey.test(r.key) ? { provider: r.key.slice(4), lastKnown: r.code === 'last_known' } : {}),
    key: r.key, state: r.state === 'ok' ? 'pass' : r.state === 'failed' ? 'fail' : 'unknown',
    fix: FIXES.includes(r.action) ? r.action : 'service',
    ...(r.key === 'connections' && r.code === 'owner_look' && r.state === 'failed' ? { ownerLook: true } : {}),
    ...(r.key === 'backup' && r.code === 'backup_invalid' && r.state === 'failed' ? { backupInvalid: true } : {}),
    ...(r.key === 'connections' && r.state === 'failed' && Array.isArray(r.reasons)
      ? { reasons: r.reasons.filter(isReason) } : {}),
    providers: Array.isArray(r.providers) ? r.providers.filter(p => ['anthropic', 'openai', 'google', 'microsoft', 'apple'].includes(p)) : [],
    days: Number.isInteger(r.days) && r.days >= 0 ? r.days : null,
    balance: Number.isFinite(r.balance) && r.balance >= 0 ? r.balance : null,
  }))
  if (!rows.length || new Set(rows.map(r => r.key)).size !== rows.length) return failedCheck()
  // a line this screen does not know never hides the others: they stay, and the verdict is not green
  if (known.length !== asked.length && !rows.some(r => r.key === 'service')) rows.push(...failedCheck())
  return [...rows, ...optional.slice(0, 1).map(r => ({ key: 'optional', state: 'off', fix: 'service', words: r.words }))]
}
export const allGreen = rows => !!rows?.some(r => r.state === 'pass') && rows.every(r => r.state === 'pass' || r.state === 'off')
export const shouldOpenSystemCheck = rows => rows.some(row => row.state === 'fail')

export async function loadSystemCheck(backend, { signal }) {
  if (signal.aborted) return failedCheck()
  const request = new AbortController()
  let stop
  let timer
  const cancelled = new Promise(resolve => {
    stop = () => {
      resolve(null)
      request.abort()
    }
    timer = setTimeout(stop, 4500)
  })
  signal.addEventListener('abort', stop, { once: true })
  try {
    const path = '/system-check/run'
    const data = await Promise.race([
      backend.json(path, { method: 'POST', signal: request.signal, cache: 'no-store' }),
      cancelled,
    ])
    return checkRows(data)
  } catch {
    return failedCheck()
  } finally {
    clearTimeout(timer)
    signal.removeEventListener('abort', stop)
  }
}
