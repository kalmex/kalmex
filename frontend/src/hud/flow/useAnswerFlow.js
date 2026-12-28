// The steps of one answer: the live frames while it is being made, then the stored record (GET .../requests/{rid}/flow),
// read once the answer is there and again when its price is settled.
import { useCallback, useEffect, useRef, useState } from 'react'
import { isUnavailable } from '../../lib/chatOutcome.js'
import { useLive } from '../../live/useLive.js'
import { isFailed, jobLife } from '../chat2/requestState.js'
import { isAnswered, jobSteps, liveSteps } from './flow.js'

const TRIES = 5, PAUSE = 700         // the record is written a moment after the answer
const wait = (ms) => new Promise(done => setTimeout(done, ms))

/** The person's sentence on a step; the answer to it is the whole record again. */
function useRemark(backend, path, setGot) {
  return useCallback(async (step, text) => {
    const response = await backend.request(path + '/wrong', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ step, text }) }).catch(() => null)
    const record = response?.ok ? await response.json().catch(() => null) : null
    if (record) setGot({ record, status: 'ready' })
    return !!record
  }, [backend, path, setGot])
}

export function useAnswerFlow({ backend, cid, req, live }) {
  const [got, setGot] = useState({ record: null, status: 'waiting' })
  const over = !!req.answer || isFailed(req)
  const path = `/brain/v2/chats/${encodeURIComponent(cid)}/requests/${encodeURIComponent(req.id)}/flow`
  const price = req.charge?.total_usd ?? null
  const [again, setAgain] = useState(0)
  useEffect(() => {
    if (!over) return undefined
    const controller = new AbortController()
    ;(async () => {
      for (let n = 0; n < TRIES && !controller.signal.aborted; n += 1) {
        const response = await backend.request(path, { signal: controller.signal }).catch(() => null)
        if (controller.signal.aborted) return
        if (response?.ok) {
          const record = whole(await response.json().catch(() => null))
          if (record && !controller.signal.aborted) setGot({ record, status: 'ready' })
          return
        }
        if (response && !isUnavailable(response)) break
        if (response && !live && n > 0) { setGot(old => (old.record ? old : { record: null, status: 'none' })); return }
        await wait(PAUSE)
      }
      if (!controller.signal.aborted) setGot(old => (old.record ? old : { record: null, status: live ? 'waiting' : 'unread' }))
    })()
    return () => controller.abort()
  }, [backend, path, over, price, again]) // eslint-disable-line react-hooks/exhaustive-deps
  const remark = useRemark(backend, path, setGot)
  return { record: got.record, status: got.status, over, remark, retry: () => setAgain(n => n + 1),
    steps: got.record ? got.record.steps || [] : liveSteps(live, over) }
}

/** A record without its steps is one that has none yet: a part beside the chat never fails over what it was told. */
const whole = record => (record && !Array.isArray(record.steps) ? { ...record, steps: [] } : record)

const LOOK = 20000                  // a running job is read again this often for its cost; its end and a stop come with a note

/** `said`: how many answers the chat has; a new one may have stopped or changed the job, so it is read again at once.
 *  The steps of a background job: kept in its row while it works (GET .../actions/{card}/flow), and live over that. */
export function useJobFlow({ backend, card, live, said }) {
  const [got, setGot] = useState({ record: null, status: 'waiting' })
  const path = `/brain/v2/actions/${encodeURIComponent(card)}/flow`
  const over = !!got.record && !jobLife(got.record.job).open
  const newest = Math.max(0, ...Object.keys(live || {}).map(Number))
  const taken = got.record?.steps.at(-1)?.n || 0
  const closing = !over && isAnswered(live?.[newest])     // its end is written now
  const again = useRef(() => {})
  const soon = useRef(false)
  soon.current = closing
  useLive(['work.items'], () => { if (!over) again.current() })
  useEffect(() => {
    const controller = new AbortController()
    let timer, out = false, missed = false
    // One read at a time. What changes while it is out is read once more after it, never beside it
    const read = async () => {
      clearTimeout(timer)
      if (out) { missed = true; return }
      out = true
      const response = await backend.request(path, { signal: controller.signal }).catch(() => null)
      const record = response?.ok ? whole(await response.json().catch(() => null)) : null
      if (controller.signal.aborted) return
      out = false
      if (record) setGot({ record, status: 'ready' })
      else if (isUnavailable(response)) setGot(old => (old.record ? old : { record: null, status: 'none' }))
      if (missed) { missed = false; void read() }
      else if (!record || jobLife(record.job).open) timer = setTimeout(read, soon.current ? 700 : LOOK)
    }
    again.current = read
    void read()
    return () => { again.current = () => {}; clearTimeout(timer); controller.abort() }
  }, [backend, path])
  const cause = [said, closing, over && newest > taken].join()
  const read = useRef(cause)
  useEffect(() => {
    if (read.current === cause) return                      // the first read is on its way
    read.current = cause
    again.current()
  }, [cause])
  const remark = useRemark(backend, path, setGot)
  return { record: got.record, status: got.status, remark, steps: jobSteps(got.record, live) }
}
