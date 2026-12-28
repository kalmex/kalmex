// The one line that says how a key check or a connection went: good, bad or busy (ANY-PROVIDER, S10.33, rule 7).
// The key setup (selfHost/Setup.jsx), Settings > AI keys and Connections all draw their result with this part, so the
// three places cannot say the same thing in three ways. Kit parts only; read out politely (role="status").
import { Chip, Cluster, Hint } from '../../lib/kit.js'

const CHIP = { good: 'done', bad: 'failed', busy: 'needs' }

/** state: 'good' | 'bad' | 'busy'; children: the words; actions: the buttons that go with a bad result. */
export function ResultLine({ state, children, actions = null, ...rest }) {
  const look = CHIP[state]
  if (!look || !children) return null
  return (
    <div role="status" data-result={state} aria-busy={state === 'busy' ? 'true' : undefined} {...rest}>
      <Cluster><Chip state={look}>{children}</Chip>{actions}</Cluster>
    </div>
  )
}

/** The words under a result line (where to get a key, what a key costs): one quiet hint. */
export function ResultHint({ children }) {
  return children ? <Hint>{children}</Hint> : null
}

/** The setup's answer of the free key check, as one result state: ok is good, rejected is bad, unavailable is bad too
 *  (it says so and offers to save anyway), anything else while a check runs is busy. */
export function stateOf(status) {
  if (status === 'ok' || status === 'saved') return 'good'
  if (status === 'rejected' || status === 'unavailable') return 'bad'
  return status ? 'busy' : null
}
