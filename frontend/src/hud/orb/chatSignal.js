import { useSyncExternalStore } from 'react'
import { columnRows, openApprovals } from '../chat2/requestState.js'
import { replayOf } from './replaySignal.js'

export const EMPTY = Object.freeze({ writing: false, reading: false, readingStep: '', steps: 0, stepsDone: 0, approvalsOpen: 0, finishedAt: 0 })
const listeners = new Set()
let current = EMPTY
export function publishChatSignal(signal) {
  current = Object.freeze(signal)
  listeners.forEach(fn => fn())
}
export function resetChatSignal() { publishChatSignal(EMPTY) }
export const getChatSignal = () => current
const subscribe = fn => { listeners.add(fn); return () => listeners.delete(fn) }
export function useChatSignal() { return useSyncExternalStore(subscribe, getChatSignal, getChatSignal) }

export function signalFromChat(state) {
  const replay = replayOf(state)
  const rows = columnRows(state).filter(row => !row.late)
  const active = rows.filter(row => replay?.live[row.request.id])
  return { ...EMPTY,
    writing: active.some(row => !!row.live?.text && !row.request.answer),
    reading: active.some(row => row.request.state === 'received' && !row.live?.text && !row.request.answer),
    approvalsOpen: rows.reduce((n, row) => n + openApprovals(state, row.request.id).length, 0),
    finishedAt: replay?.finishedAt || 0,
  }
}
