"""Scoped chat records used by the calendar of tasks and by History."""
from __future__ import annotations

import json

from services.agent import receipts as receipts_mod

RECEIPT_FIELDS = ('id,conversation_id,turn_id,job_id,approval_id,outcome_key,part,action,kind,status,summary,detail,'
                  'created_at,updated_at')
TURN_STATE_FIELDS = 'id,status,created_at,started_at,partial_at'


def _jsonable(value):
    return json.loads(json.dumps(value, default=str))


def receipt_view(row: dict, approval: dict | None = None, turn: str | None = None) -> dict:
    """A saved receipt as its readers get it (the chat's cards, the Action log): `outcome` (sent, done, waiting,
    failed, unknown), `allowed_by` (the approval, the "always" rule or the person's request; "not recorded" on a
    receipt written before the field) and `cost_tags` (the usage ledger tags its cost is summed from).

    `status` is the state the one reader tells (services/agent/receipts.py `told`), never the row's column as it
    is: `unknown` for what was not confirmed, `waiting` for what the provider has not confirmed yet, `done` only
    for sent or done. The receipt's own row speaks once it was closed; while it is still open on a card (waiting
    for the decision, or running) the card's state now does.

    `turn`: the state of the turn that opened it (services/chat_history.py `turn_state`), read by the store for a
    chat action still in flight. While that turn works the view says running and carries `turn_state`; once it
    does not, the view says unknown and carries `left_running` (the receipt is then closed as unknown at the
    next release, `receipts.close_left_running`)."""
    told, allowed = receipts_mod.stated(row, approval, turn)
    status, outcome = told.state, told.outcome
    detail = dict(row.get('detail') or {})
    if approval is not None and approval.get('error') and status == 'failed':
        detail.setdefault('reason', approval.get('error'))
    flight = {}
    if receipts_mod.in_flight(row):
        flight = {'turn_state': 'working'} if status == 'running' else {'left_running': True}
    return {'outcome': outcome, 'allowed_by': allowed, **flight,
            'cost_tags': receipts_mod.cost_tags(row.get('id'), row.get('turn_id'), row.get('job_id')),
            'id': str(row.get('id')), 'turn_id': str(row['turn_id']) if row.get('turn_id') else None,
            'job_id': str(row['job_id']) if row.get('job_id') else None,
            'approval_id': str(row['approval_id']) if row.get('approval_id') else None,
            # the receipt's own key: the idempotency key its action was carried out with (a repeat reuses it)
            'key': row.get('outcome_key') or None,
            'part': row.get('part') or '', 'action': row.get('action') or '', 'kind': row.get('kind'),
            'status': status, 'summary': row.get('summary') or '', 'detail': detail,
            'created_at': str(row.get('created_at') or ''), 'updated_at': str(row.get('updated_at') or '')}


class ChatRecords:
    def __init__(self, client, workspace_id: str, person_id: str | None, conversation_id: str):
        self.client, self.workspace_id, self.person_id, self.cid = client, str(workspace_id), person_id, str(conversation_id)

    def _rpc(self, fn: str, **params):
        return self.client.rpc(fn, params).execute().data

    # ---- approvals
    def approvals(self) -> list[dict]:
        from services.chat_approvals import list_for_thread
        return list_for_thread(self.client, self.workspace_id, self.cid, self.person_id)

    # ---- receipts
    def receipt(self, key: str, entry: dict, *, turn_id=None, job_id=None, approval_id=None) -> dict:
        entry = receipts_mod.seal(entry, turn_id=turn_id, job_id=job_id, approval_id=approval_id,
                                  person_id=self.person_id)
        return self._rpc('kalmex_agent_receipt_record', p_user=self.workspace_id, p_conversation=self.cid,
                         p_turn=turn_id, p_job=job_id, p_approval=approval_id, p_key=key[:200], p_entry=_jsonable(entry)) or {}

    def _views(self, rows: list[dict]) -> list[dict]:
        """The rows as their readers get them: each with its card's state now, and a chat action still in flight
        with the state of the turn that opened it (the one stale-turn rule, services/chat_history.py)."""
        by_id = {a['id']: a for a in self.approvals()} if any(r.get('approval_id') for r in rows) else {}
        turns = self._turn_states({str(r['turn_id']) for r in rows if r.get('turn_id') and receipts_mod.in_flight(r)})
        return [receipt_view(r, by_id.get(str(r.get('approval_id'))), turns.get(str(r.get('turn_id'))))
                for r in rows]

    def _turn_states(self, ids) -> dict:
        """turn id -> working, done, failed or stopped, as the chat history tells it (what offers Retry there)."""
        if not ids:
            return {}
        from services.chat_history import turn_state
        rows = (self.client.table('kalmex_chat_turns').select(TURN_STATE_FIELDS).eq('user_id', self.workspace_id)
                .eq('conversation_id', self.cid).in_('id', sorted(ids)).execute().data or [])
        return {str(t['id']): turn_state(t) for t in rows}

    def left_running(self) -> list[dict]:
        """The chat actions of this thread still in flight on record whose turn no longer works (its reply failed,
        stopped or lost its process), as views: each is closed as unknown (`receipts.close_left_running`)."""
        rows = (self.client.table('kalmex_agent_receipts').select(RECEIPT_FIELDS).eq('user_id', self.workspace_id)
                .eq('conversation_id', self.cid).eq('status', 'running').is_('job_id', 'null')
                .is_('approval_id', 'null').order('created_at').limit(100).execute().data or [])
        return [v for v in self._views(rows) if v.get('left_running')]
