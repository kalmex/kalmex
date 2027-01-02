"""One receipt per outcome.

A turn (or a piece of background work) ends with a receipt for everything it did: what was read (one receipt for all
the sources read, with what each covered), every draft, every action waiting on a card, done, failed, refused or
blocked (each its own, with its reason), every part that could not be done, and background work until it brings back
its result or says it failed. Receipts are records of tool outcomes, never reply text; the chat shows them as cards.

What every receipt states, written once, where the receipt is written (`seal`, called by both stores):

  detail.outcome      sent, done, waiting, failed or unknown: for an outward action, the word the connection read
                      from the provider's answer, never a better one
  detail.allowed_by   who allowed it: the approval (its id and who approved), the "always" rule (its id and its
                      words) or the person's own request (the turn, or the background work it started)
  the cost            no field: the usage ledger's own rows, tagged `turn:<turn id>` for a chat turn's AI calls,
                      `receipt:<receipt id>` for what an outward action itself spent and `job:<job id>` for
                      background work (`cost_tags` names the tags of one receipt that are written)

The outcome is the one truth, and `told` is the one function that reads it: of a saved receipt, of an approval card,
or of both together. Every reader goes through it (the approval card of services/chat_approvals.py `view`, the
Action log of services/registry/reads.py) and every writer derives the stored status from the outcome (`column`, used by
`seal`), so nothing says "failed" for what is not known and nothing says "done" for what the provider only took:

  sent, done   the only two that say done
  waiting      handed over, the provider has not said it happened ("Waiting for the provider")
  unknown      not confirmed: it may have happened; check before asking again. An answer that does not say, no
               answer at all (a timeout, a cancelled turn, a time limit) and an approved card whose result never
               came back are all this, never "failed"
  failed       the provider said it failed, or it never started (refused, rejected, expired, not connected)

A chat action's receipt that still says "running"
while no turn is working on it (its turn failed, stopped or lost its process) is told as unknown: nothing says
"Running" for ever.

The table's status column has no word for "unknown" (its check keeps the ten lifecycle words), so an unknown
receipt is stored closed, with `outcome: unknown` and `reason_code: uncertain`; no reader is given the column as
it is: `told` gives the state `unknown`.

A receipt written before these existed is read as it is: `unknown` and "not recorded", never a guess.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from services.agent import kinds as kinds_mod

WAITING = ('waiting_approval', 'running', 'paused', 'asked')
SAID_DONE = ('sent', 'done')                   # the only outcomes that say done
OWN = ('read', 'draft', 'answer', 'background')        # Kalmex's own work: done when Kalmex did it
NOT_RECORDED = {'by': 'not recorded'}
NOBODY = {'by': 'nobody', 'ran': False}        # an outward action that never started: nobody had to allow it
UNCONFIRMED = 'may have happened; the result was not confirmed, so it is not repeated'
UNKNOWN_ERRORS = ('not_confirmed', 'action_timeout')   # approval error codes that say "not known", never "failed"
# a receipt left "running" by a turn that no longer works on it: what the provider did was never written down
LEFT_RUNNING = 'the reply that started this stopped before its result was saved'

# what an action came to, as the provider's own answer shows it; nothing later turns `unknown` into `done`
OUTCOMES = ('sent', 'done', 'waiting', 'failed', 'unknown')


def action_hash(tool: str, content: dict) -> str:
    """The one name of "exactly this action": the tool and its content. Kept on every receipt that holds both
    (`seal`), so an earlier receipt of the same action is found by it however long the thread is."""
    raw = json.dumps({'tool': tool, 'content': content}, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def by_approval(approval_id, person_id=None, state: str = 'approved') -> dict:
    """The person's approval card: its id and, once decided, who approved."""
    out = {'by': 'approval', 'approval_id': str(approval_id), 'state': state}
    if state == 'approved':
        out['approved_by'] = str(person_id) if person_id else None
    return out


def by_request(turn_id=None, job_id=None, person_id=None) -> dict:
    """The person's own request: the turn it was asked in, or the background work it started."""
    out = {'by': 'request'}
    if turn_id:
        out['turn_id'] = str(turn_id)
    if job_id:
        out['job_id'] = str(job_id)
    if person_id:
        out['person_id'] = str(person_id)
    return out


def _own(kind) -> bool:
    return str(kind or '') in OWN


def _known(kind) -> bool:
    return _own(kind) or str(kind or '') in kinds_mod.KINDS


def column(outcome: str) -> str:
    """The status column of a closed or handed-over action, from its outcome (the one mapping the writers use)."""
    return {'sent': 'done', 'done': 'done', 'waiting': 'running'}.get(outcome, 'failed')


# ------------------------------------------------------------------ the one reader

@dataclass(frozen=True)
class Told:
    """What a receipt or a card tells: `outcome` (sent, done, waiting, failed, unknown) and `state`, the word a
    reader shows for it (done, unknown, waiting, failed, or the lifecycle word of something that did not run or
    has not run yet: waiting_approval, running, rejected, expired, blocked, not_available, paused, asked; for a
    card alone also pending and approved). `code`: why, as the screens' reason code."""
    outcome: str
    state: str
    code: str = ''


def _card_says(a: dict) -> tuple[str, str]:
    """(outcome, state) of an approval card, from its live state, the result its handler returned and its error."""
    state = str(a.get('state') or a.get('status') or '')
    if state in ('pending', 'approved', 'waiting'):
        return 'waiting', state
    if state in ('rejected', 'expired'):
        return 'failed', state                  # it never ran
    kind = str(a.get('kind') or '')
    if state == 'done':
        result = a.get('result') if isinstance(a.get('result'), dict) else {}
        said = result.get('outcome')
        if said in SAID_DONE:
            return said, 'done'
        if said == 'waiting':
            return 'waiting', 'waiting'
        if said == 'failed':
            return 'failed', 'failed'
        if said is None and kind and not kind.startswith('agent.'):
            return 'done', 'done'               # an action of other code (not the agent's): its handler finished
        return 'unknown', 'unknown'             # done without the provider's word (also a card of before outcomes)
    if state == 'failed':
        code = a.get('error_code')
        if not code and a.get('error'):
            from services.chat_approvals import error_code
            code = error_code(a.get('error'))
        return ('unknown', 'unknown') if code in UNKNOWN_ERRORS else ('failed', 'failed')
    return 'unknown', 'unknown'                 # approved with no result in time, or a state not known here


def _handed_over(kind, status, detail: dict) -> bool:
    """A running receipt whose action the provider took and has not confirmed yet (its answer is on it)."""
    return (str(status or '') == 'running' and detail.get('outcome') == 'waiting' and not _own(kind)
            and 'receipt' in detail)


def in_flight(receipt: dict) -> bool:
    """A chat action's receipt opened before the provider was asked and not
    closed since: no answer is on it. Only the turn that opened it can close it; background work is not this (its
    once-only record speaks for it), and neither is a card (its own state speaks for it)."""
    detail = receipt.get('detail') if isinstance(receipt.get('detail'), dict) else {}
    kind, status = receipt.get('kind'), str(receipt.get('status') or '')
    return (status == 'running' and not _own(kind) and not _handed_over(kind, status, detail)
            and not receipt.get('job_id') and not receipt.get('approval_id'))


def _row_says(kind, status, detail: dict) -> tuple[str, str]:
    """(outcome, state) of a receipt's own row."""
    status, recorded = str(status or ''), detail.get('outcome')
    if status == 'unknown' or recorded == 'unknown' or detail.get('reason_code') == 'uncertain':
        return 'unknown', 'unknown'             # also a row of before outcomes that said "may have happened"
    if status == 'done':
        if recorded in SAID_DONE:
            return (recorded, 'done') if _known(kind) else ('unknown', 'unknown')
        if recorded == 'waiting':
            return 'waiting', 'waiting'
        if recorded == 'failed':
            return 'failed', 'failed'
        return ('done', 'done') if _own(kind) else ('unknown', 'unknown')   # done with no stated outcome
    if status == 'waiting':
        return 'waiting', 'waiting'
    if status in WAITING:
        return 'waiting', ('waiting' if _handed_over(kind, status, detail) else status)
    return 'failed', (status or 'failed')


def told(receipt: dict | None = None, approval: dict | None = None, turn: str | None = None) -> Told:
    """The one way an outcome is read. `receipt`: a saved receipt (its row, or the view of one); `approval`: the
    approval card it belongs to, as the chat shows it, or a card by itself. A receipt that was closed speaks for
    itself; one still open on a card (waiting for the decision, or running) is told by the card's state now.

    `turn`: the state of the turn that opened the receipt, as the chat history tells it (services/chat_history.py
    `turn_state`; a view carries it as `turn_state`). A chat action still in flight says "running" only while that
    turn is `working`. Once the turn failed, stopped or lost its process, or when nobody says it works, nothing
    will ever write what the provider did: unknown, it may have happened."""
    if receipt is None:
        outcome, state = _card_says(approval or {})
        return Told(outcome, state, 'uncertain' if outcome == 'unknown' else '')
    detail = receipt.get('detail') if isinstance(receipt.get('detail'), dict) else {}
    status = str(receipt.get('status') or '')
    outcome, state = _row_says(receipt.get('kind'), status, detail)
    if status == 'running' and detail.get('outcome') == 'unknown':
        return Told('unknown', 'unknown', 'uncertain')
    if approval and receipt.get('approval_id') and outcome == 'failed' and _card_says(approval)[1] in ('rejected', 'expired'):
        outcome, state = _card_says(approval)
    elif approval and receipt.get('approval_id') and status in ('waiting_approval', 'running'):
        outcome, state = _card_says(approval)
        state = {'pending': 'waiting_approval', 'approved': 'running'}.get(state, state)
    elif approval and outcome == 'failed' and _card_says(approval)[0] == 'unknown' \
            and str(approval.get('error_code') or '') == 'action_timeout':
        # a card stopped at its time limit that only knows "no result in time" beside a receipt that says it never
        # started (written before the card could tell the two apart): one action, one word, the less certain one
        outcome, state = 'unknown', 'unknown'
    elif in_flight(receipt) and (turn or receipt.get('turn_state')) != 'working':
        outcome, state = 'unknown', 'unknown'
    code = 'uncertain' if outcome == 'unknown' else 'waiting_provider' if state == 'waiting' else \
        str(detail.get('reason_code') or '')
    return Told(outcome, state, code)


def left_running(view: dict) -> dict | None:
    """The entry that closes a chat action's receipt left in flight by a turn that no longer works on it (the view
    says so: `left_running`): unknown, with what it held and who allowed it. None when it holds nobody who allowed
    it (nothing this code wrote)."""
    detail = dict(view.get('detail') or {})
    if not (isinstance(detail.get('allowed_by'), dict) and detail['allowed_by'].get('by')):
        return None
    detail.update(outcome='unknown', reason_code='uncertain', reason=f'{UNCONFIRMED} ({LEFT_RUNNING})')
    return {'kind': view.get('kind'), 'status': column('unknown'), 'action': view.get('action') or '',
            'summary': view.get('summary') or '', 'detail': detail}


def close_left_running(store, views: list[dict]) -> int:
    """Close each receipt a stopped turn left in flight, as unknown (how many were closed). Reading never waits
    for this: `told` already says unknown for them."""
    closed = 0
    for view in views or ():
        entry = left_running(view) if view.get('left_running') and view.get('key') else None
        if entry is None:
            continue
        try:
            store.receipt(str(view['key']), entry, turn_id=view.get('turn_id'))
            closed += 1
        except Exception:  # noqa: BLE001 - it still reads unknown; the next release closes it
            pass
    return closed


# ------------------------------------------------------------------ the one writer

def seal(entry: dict, *, turn_id=None, job_id=None, approval_id=None, person_id=None) -> dict:
    """The entry as it is written: with its outcome and who allowed it, and a status that says no more than the
    outcome does. The one place a receipt gets these (both stores call it for every receipt they write).

    Refused here (ValueError), so no receipt can say more than is known:
      - an action that is not Kalmex's own work, written done without its outcome;
      - one that was attempted (done, running, an unknown outcome or a provider's answer on it, "may have
        happened") without who allowed it, or as allowed by nobody.
    An action of a kind not known here is never done: unknown."""
    out = dict(entry)
    detail = dict(out.get('detail') or {})
    kind, status = out.get('kind'), out.get('status')
    own = _own(kind)
    outcome = detail.get('outcome')
    if outcome not in OUTCOMES:
        if status == 'done' and not own:
            raise ValueError(f'the receipt of an action ({kind}) written done must state its outcome')
        outcome = 'done' if status == 'done' else 'waiting' if status in WAITING else 'failed'
    elif outcome in SAID_DONE and status != 'done':
        outcome = 'waiting' if status in WAITING else 'failed'   # a status that already says it did not happen
    if outcome in SAID_DONE and not _known(kind):
        outcome = 'unknown'                        # a kind this code does not know cannot be told as done
    attempted = not own and (status in ('done', 'running') or outcome == 'unknown' or 'receipt' in detail
                             or detail.get('reason_code') == 'uncertain')
    if outcome == 'unknown':
        status = column(outcome)                   # closed; `told` reads it as unknown, never as failed
        detail.setdefault('reason', UNCONFIRMED)
        detail['reason_code'] = 'uncertain'        # the screens say: not confirmed, it may have happened
    elif status == 'done' and outcome not in SAID_DONE:
        status = column(outcome)                   # failed, or handed over (running): never "done"
        if outcome == 'failed':
            detail.setdefault('reason_code', 'service_error')
    allowed = detail.get('allowed_by')
    stated_by = isinstance(allowed, dict) and bool(allowed.get('by'))
    if attempted and (not stated_by or allowed.get('by') == NOBODY['by']):
        raise ValueError(f'the receipt of an outward action ({kind}) must say who allowed it')
    if not stated_by:
        if own:
            allowed = by_request(turn_id, job_id, person_id)
        elif status == 'waiting_approval' and approval_id:
            allowed = by_approval(approval_id, state='waiting')
        else:
            allowed = dict(NOBODY)                 # it never started (refused, paused, not available)
    detail['outcome'], detail['allowed_by'] = outcome, allowed
    if detail.get('tool') and isinstance(detail.get('content'), dict):
        # the name of exactly this action: an earlier receipt of it is found by this
        detail['content_hash'] = action_hash(str(detail['tool']), detail['content'])
    out['status'], out['detail'] = status, detail
    return out


def stated(receipt: dict, approval: dict | None = None, turn: str | None = None) -> tuple[Told, dict]:
    """(what it tells, allowed_by) of a saved receipt, for its readers. A receipt without the fields (written before
    them) is "not recorded"."""
    allowed = (receipt.get('detail') or {}).get('allowed_by')
    return told(receipt, approval, turn), (dict(allowed) if isinstance(allowed, dict) and allowed.get('by')
                                           else dict(NOT_RECORDED))


def cost_tags(receipt_id=None, turn_id=None, job_id=None) -> dict:
    """The usage ledger tags (its `build` column) under which a receipt's cost is found: what the action itself
    spent, the AI calls of the turn it belongs to, the background work it belongs to. Summed by
    services/usage/ledger.py `cost_by_tag`. Only tags that are written are named: inside background work every
    charge carries the job's tag, so a job's receipt names `job` alone."""
    if job_id:
        return {'receipt': None, 'turn': None, 'job': f'job:{job_id}'}
    return {'receipt': f'receipt:{receipt_id}' if receipt_id else None,
            'turn': f'turn:{turn_id}' if turn_id else None, 'job': None}


def display_end(outcome, state):
    # Storage and replay use the provider outcome. A refusal is not a failed attempt.
    if state in ('rejected', 'expired', 'stopped'):
        return state, state
    if not state:
        return 'unknown', 'not_confirmed'
    if state in ('blocked', 'not_available', 'already'):
        return state, 'blocked'
    if outcome in SAID_DONE:
        return outcome, 'done'
    if outcome == 'unknown':
        return outcome, 'not_confirmed'
    if outcome == 'waiting':
        return outcome, 'waiting'
    return 'failed', 'failed'


def request_end(actions):
    # A pending decision remains reachable. An uncertain action must never
    # be presented as successful or failed even when its siblings finished.
    for row in actions:
        if row.get('needs_you') and row['state'] in ('pending', 'waiting_approval', 'waiting_info'):
            return row
    for group in ('not_confirmed', 'waiting'):
        for row in actions:
            if row['group'] == group:
                return row
    if len({row['state'] for row in actions}) == 1:
        return actions[0]
    return dict(state='mixed', outcome='mixed', group='mixed')
