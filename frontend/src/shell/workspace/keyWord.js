// The word of a provider's key (S10.33 point 8g), pure.

/** The look of each word: the kit's chip state. */
export const KEY_LOOK = { notSet: 'info', testing: 'needs', ok: 'done', rejected: 'failed', no_credit: 'failed', not_allowed: 'failed', unreachable: 'paused', untested: 'paused' }

/** The word of a key: from what the server said (`held`: a key is saved; `server`: { state, checked_at }), or testing now. */
export function keyWord({ held, testing, server }) {
  if (testing) return 'testing'
  if (!held) return 'notSet'
  const s = server && server.state
  return KEY_LOOK[s] && s !== 'notSet' && s !== 'testing' ? s : 'untested'
}
