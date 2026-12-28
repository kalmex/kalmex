import { createContext, useEffect, useMemo, useState } from 'react'
import { useLive } from '../../live/useLive.js'
import { canManage } from '../../components/account/roles.js'
import { asService, createConnectionsClient } from '../../shell/workspace/connectionsClient.js'
import { AI_FAILS } from './aiResume.js'

export const RepairContext = createContext(null)

export function repairsOf(answer) {
  const actions = (answer.notes || []).filter(n => n?.key === 'chat.action')
    .map(n => n.target === 'connections' ? { target: 'connect' } : n)
  const failure = answer.notes?.find(n => typeof n?.key === 'string' && n.key.startsWith('work.answer.'))
  const reason = answer.cannot?.reason_code || answer.reason_code || failure?.key.slice('work.answer.'.length)
  if (!actions.length && reason === 'not_connected') actions.push({ target: 'connect', ability: answer.cannot?.ability_key })
  if (AI_FAILS.includes(reason)) actions.push({ target: 'models' })
  if (reason === 'month_budget') actions.push({ target: 'usage' })
  return actions
}

// One read per kind for the transcript. A late response cannot undo a newer change.
function useRepairRead(backend, path, open, kinds) {
  const [version, refresh] = useState(0)
  const [result, setResult] = useState(null)
  useLive(path ? kinds : [], () => refresh(n => n + 1))
  useEffect(() => {
    if (!path || !backend || (path === 'connect' && open)) return
    let active = true
    const read = () => refresh(n => n + 1)
    if (typeof window !== 'undefined') window.addEventListener('focus', read)
    const call = path === 'connect' ? createConnectionsClient({ backend }).list() : backend.json('/usage')
    call.then(data => { if (active) setResult({ backend, data }) })
      .catch(() => { if (active) setResult(null) })
    return () => {
      active = false
      if (typeof window !== 'undefined') window.removeEventListener('focus', read)
    }
  }, [backend, path, open, version])
  return path && result?.backend === backend ? result.data : null
}

export function useRepairs({ rt, backend, workspaceRole, settingsWindow, cloudKey, ai, connectionView }) {
  const { requests, work } = rt.state
  const needs = useMemo(() => {
    const targets = new Set()
    if (canManage(workspaceRole)) for (const req of Object.values(requests)) {
      if (req.answer) for (const action of repairsOf(req.answer)) targets.add(action.target)
      if (work[req.workItemId]?.reasonCode === 'month_budget') targets.add('usage')
    }
    return targets
  }, [requests, work, workspaceRole])
  const open = settingsWindow === 'connections'
  const saved = useRepairRead(backend, needs.has('connect') && 'connect', open, ['connections.accounts'])
  const accounts = open ? connectionView : saved
  const month = useRepairRead(backend, needs.has('usage') && 'usage', settingsWindow === 'usage', ['costs.charges', 'costs.cap'])
  return {
    me: rt.me,
    // a key of one of these companies works; none named: any key does
    keyAdded: needs => (Array.isArray(needs) && needs.length
      ? (ai?.providers || []).some(p => needs.includes(p.provider) && ['works', 'not_tried'].includes(p.state)) : cloudKey),
    denied: target => (target === 'models' && ai?.can_add_key === false) ||
      (target === 'connect' && (accounts?.can_change === false || accounts?.reason === 'owner_only')) ||
      (target === 'usage' && month?.scope === 'member'),
    budgetRaised: month?.cap_reached === false && month.scope === 'business',
    connected(ability) {
      const service = services[ability]
      return !!service && accounts?.enabled !== false && accounts?.connections?.some(c =>
        c.provider === service.provider && c.services?.includes(service.key) && asService(c, service.key).status === 'connected')
    },
  }
}

const mail = { provider: 'google', key: 'mail' }
const calendar = { provider: 'google', key: 'calendar' }
const services = { read_email: mail, send_email: mail, calendar_read: calendar, calendar_block: calendar }
