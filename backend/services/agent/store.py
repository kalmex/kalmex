"""Scoped chat records used by tools, History and approval handlers."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from services.agent import kinds
from services.agent import receipts as receipts_mod

# request_id and work_item_id: a receipt of a work item of the new flow names its request's tag as its cost
# (receipts.cost_tags; B4 fix round 1: without them a work receipt read 'receipt:<id>', which holds nothing)
RECEIPT_FIELDS = ('id,conversation_id,turn_id,job_id,approval_id,outcome_key,part,action,kind,status,summary,detail,'
                  'created_at,updated_at,request_id,work_item_id')
WORDS_PAGE = 1000
RECEIPTS_SHOWN = 200    # the newest receipts of a thread that its card and the next turn's model are given
SAME_ACTION_PAGE = 100  # earlier receipts of one action read at once (the repeat guard reads on until it knows)
APPROVAL_HISTORY_LIMIT = 1000
TURN_STATE_FIELDS = 'id,status,created_at,started_at,partial_at'


def _now() -> datetime:
    return datetime.now(timezone.utc)


class ActionNotStarted(RuntimeError):
    """The receipt that puts an automatic chat action on record before the provider is asked was not taken, so the
    action is not carried out (services/agent/gate.py `_started`). `why`:

      turn_not_working  this reply is no longer the working one (released as stopped, retried or finished): the
                        database refuses it (20261114100200_agent_action_claim.sql, the trigger)
      in_flight         exactly this action is started by another reply of the business and not answered yet: the
                        database refuses a second claim (the unique index of the same migration)
      not_recorded      the write failed otherwise, or did not come back as the opened receipt
    """

    def __init__(self, why: str, said: str = ''):
        self.why = why
        super().__init__(f'the action was not started ({why}){": " + said if said else ""}')


IN_FLIGHT_INDEX = 'kalmex_agent_receipts_one_action_started'


def _refused_start(exc: Exception) -> ActionNotStarted | None:
    """The database's refusal of an action's opening, as the store tells it; None for any other error."""
    code = str(getattr(exc, 'code', '') or '')
    text = ' '.join(str(getattr(exc, k, '') or '') for k in ('message', 'hint', 'details')) or str(exc)
    if code == '55000' and 'turn not working' in text:
        return ActionNotStarted('turn_not_working')
    if code == '23505' and IN_FLIGHT_INDEX in text:
        return ActionNotStarted('in_flight')
    return None


def _opens_action(entry: dict, turn_id, job_id, approval_id) -> bool:
    """The opening of an automatic chat action: started, nothing answered yet (what the claim covers). Only the
    gate writes one, marked `claim` (fix round 4): a card's or a job's receipt that loses its card or job is never
    taken for one."""
    detail = entry.get('detail') or {}
    return (entry.get('status') == 'running' and bool(turn_id) and not job_id and not approval_id
            and bool(detail.get('content_hash')) and 'receipt' not in detail and detail.get('claim') is True)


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
            'cost_tags': receipts_mod.cost_tags(row.get('id'), row.get('turn_id'), row.get('job_id'),
                                                request_id=row.get('request_id'), work_item_id=row.get('work_item_id')),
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

    def outside_rows(self) -> list[dict]:
        """The rows of this conversation that keep the mark "outside text has entered" (S18 - HELD-ACTION-CARD fix 2,
        read only by services/agent/outside.py `of_conversation`), the newest of each runtime: an older runtime turn
        (`kalmex_chat_turns.metrics.outside`) and a brain v2 request (`kalmex_requests.routing.outside`)."""
        turns = (self.client.table('kalmex_chat_turns').select('outside:metrics->outside')
                 .eq('user_id', self.workspace_id).eq('conversation_id', self.cid)
                 .eq('metrics->outside->>outside_read', 'true').order('created_at', desc=True).limit(1)
                 .execute().data or [])
        requests = (self.client.table('kalmex_requests').select('routing').eq('user_id', self.workspace_id)
                    .eq('conversation_id', self.cid).eq('routing->>outside', 'true').limit(1).execute().data or [])
        return list(turns) + list(requests)

    def person_words(self, tid: str) -> list[str]:
        """Every message the person wrote in this chat that was answered, oldest first: their own word for the
        checks, however long the chat is and whatever part of it the model is sent."""
        out, start = [], 0
        while True:
            page = (self.client.table('kalmex_chat_turns').select('id,message').eq('user_id', self.workspace_id)
                    .eq('conversation_id', self.cid).eq('status', 'done').neq('id', tid).order('created_at')
                    .order('id').range(start, start + WORDS_PAGE - 1).execute().data or [])
            out += [r['message'] for r in page if r.get('message')]
            if len(page) < WORDS_PAGE:
                return out
            start += WORDS_PAGE

    def attachments(self, request_id: str | None = None) -> list[dict]:
        """The chat's attached files, newest first. With `request_id` (a work of that message): its documents, and of the
        pictures only those that message was sent with."""
        try:
            from services.agent import tool_context
            from services.agent.connectors import owns_attachment_chat

            ctx = tool_context.build(self.workspace_id, self.person_id, self.cid, client=self.client)
            if not owns_attachment_chat(ctx):
                return []
            rows = (self.client.table('kalmex_conversation_sources').select('id,name,mime,created_at,request_ids')
                    .eq('user_id', self.workspace_id).eq('conversation_id', self.cid).is_('deleted_at', 'null')
                    .order('created_at', desc=True).execute().data or [])
            rows = [r for i, r in enumerate(rows) if (r.get('request_ids') if r.get('mime') == 'text/csv' else i < 12)]
        except Exception:  # noqa: BLE001 - a thread without files
            return []
        if request_id:
            rows = [r for r in rows if not str(r.get('mime') or '').startswith('image/')
                    or str(request_id) in {str(x) for x in r.get('request_ids') or ()}]
        return [{'id': str(r['id']), 'name': r.get('name'), 'type': r.get('mime')} for r in rows]

    # ---- settings
    def settings(self) -> dict:
        rows = (self.client.table('kalmex_agent_settings').select('modes,paused').eq('user_id', self.workspace_id)
                .limit(1).execute().data or [])
        row = rows[0] if rows else {}
        return {'modes': kinds.effective_modes(row.get('modes')), 'paused': bool(row.get('paused'))}

    # ---- approvals
    async def propose(self, *, kind: str, title: str, summary: str, payload: dict, turn_id: str | None) -> dict:
        from services import chat_approvals
        return await chat_approvals.propose(self.client, self.workspace_id, self.cid, kind=kind, title=title,
                                            summary=summary, payload=payload, turn_id=turn_id)

    def approvals(self) -> list[dict]:
        from services.chat_approvals import list_for_thread
        return list_for_thread(self.client, self.workspace_id, self.cid, self.person_id)

    # ---- receipts
    def receipt(self, key: str, entry: dict, *, turn_id=None, job_id=None, approval_id=None) -> dict:
        entry = receipts_mod.seal(entry, turn_id=turn_id, job_id=job_id, approval_id=approval_id,
                                  person_id=self.person_id)
        try:
            return self._rpc('kalmex_agent_receipt_record', p_user=self.workspace_id, p_conversation=self.cid,
                             p_turn=turn_id, p_job=job_id, p_approval=approval_id, p_key=key[:200],
                             p_entry=_jsonable(entry)) or {}
        except Exception as exc:
            refused = _refused_start(exc) if _opens_action(entry, turn_id, job_id, approval_id) else None
            if refused is not None:
                raise refused from exc
            raise

    def receipt_id(self, key: str) -> str | None:
        """The id of the receipt already written for this outcome, if there is one (an action's cost is tagged
        with it)."""
        rows = (self.client.table('kalmex_agent_receipts').select('id').eq('user_id', self.workspace_id)
                .eq('outcome_key', key[:200]).limit(1).execute().data or [])
        return str(rows[0]['id']) if rows else None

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

    def receipts(self, limit: int = RECEIPTS_SHOWN) -> list[dict]:
        """The newest `limit` receipts of the thread, oldest first."""
        rows = (self.client.table('kalmex_agent_receipts').select(RECEIPT_FIELDS).eq('user_id', self.workspace_id)
                .eq('conversation_id', self.cid).order('created_at', desc=True).order('id', desc=True).limit(limit)
                .execute().data or [])
        return self._views(list(reversed(rows)))

    def same_action(self, tool: str, content: dict) -> list[dict]:
        """The earlier receipts of exactly this action in this thread, oldest first, asked of the database by the
        action's hash (services/agent/receipts.py `action_hash`), however long the thread is. Read from the newest
        back until one says whether the action may have happened: that one decides (services/agent/gate.py
        `unconfirmed_before`). A receipt written before the hash was kept is found by its tool and compared here."""
        digest = receipts_mod.action_hash(tool, content)
        found, start = [], 0
        while True:
            page = (self.client.table('kalmex_agent_receipts').select(RECEIPT_FIELDS).eq('user_id', self.workspace_id)
                    .eq('conversation_id', self.cid)
                    .or_(f'detail->>content_hash.eq.{digest},'
                         f'and(detail->>content_hash.is.null,detail->>tool.eq.{tool})')
                    .order('created_at', desc=True).order('id', desc=True)
                    .range(start, start + SAME_ACTION_PAGE - 1).execute().data or [])
            views = self._views([r for r in page if receipts_mod.hash_of(r) == digest])
            found += views
            if len(page) < SAME_ACTION_PAGE or any(receipts_mod.happened(receipts_mod.told(v)) for v in views):
                return list(reversed(found))
            start += SAME_ACTION_PAGE

    def approved_tasks(self) -> list[dict]:
        """Recent confirmed approvals by this person, scoped by the caller's database token."""
        if not self.person_id:
            return []
        return (self.client.table('kalmex_agent_receipts').select('status,detail').eq('user_id', self.workspace_id)
                .eq('status', 'done').eq('detail->allowed_by->>by', 'approval')
                .eq('detail->allowed_by->>approved_by', str(self.person_id))
                .in_('detail->>outcome', ['done', 'sent'])
                .order('created_at', desc=True).limit(APPROVAL_HISTORY_LIMIT).execute().data or [])

    def left_running(self) -> list[dict]:
        """The chat actions of this thread still in flight on record whose turn no longer works (its reply failed,
        stopped or lost its process), as views: each is closed as unknown (`receipts.close_left_running`)."""
        rows = (self.client.table('kalmex_agent_receipts').select(RECEIPT_FIELDS).eq('user_id', self.workspace_id)
                .eq('conversation_id', self.cid).eq('status', 'running').is_('job_id', 'null')
                .is_('approval_id', 'null').order('created_at').limit(100).execute().data or [])
        return [v for v in self._views(rows) if v.get('left_running')]
