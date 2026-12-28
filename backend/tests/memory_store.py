"""The chat store in memory (moved from services/agent/store.py, S18.330): approvals are single use, a receipt per key.
The tests' stand-in for `ChatRecords`. Not part of the shipped backend."""
from __future__ import annotations

import threading
import uuid
from datetime import timedelta
from services.agent.store import (APPROVAL_HISTORY_LIMIT, ActionNotStarted, RECEIPTS_SHOWN, _jsonable, _now, _opens_action, kinds, receipt_view, receipts_mod)


class MemoryStore:
    """The same store in memory (tests and the request check): approvals are single use, a receipt per key."""

    def __init__(self, workspace_id: str = 'ws-memory', person_id: str = 'person-memory', conversation_id: str = 'c1',
                 modes: dict | None = None):
        self.workspace_id, self.person_id, self.cid = workspace_id, person_id, conversation_id
        self.client = self  # The in-memory database used by the offline connector double.
        self.turns: dict[str, dict] = {}
        self.order: list[str] = []
        self.approvals_by_id: dict[str, dict] = {}
        self.receipts_by_key: dict[str, dict] = {}
        self.jobs: list[dict] = []
        self.modes = kinds.effective_modes(modes)
        self.paused = False
        self.files: list[dict] = []
        self.request_rows: list[dict] = []          # brain v2 request rows of this chat (their routing)
        self.lock = threading.Lock()

    def history_rows(self, tid, limit=200, before=None):
        rows = [self.turns[t] for t in self.order if t != tid and (not before or self.turns[t]['created_at'] < before)]
        return [{'id': r['id'], 'message': r['message'], 'reply': r['reply'], 'status': r['status'],
                 'created_at': r.get('created_at'), 'records': (r.get('metrics') or {}).get('records') or [],
                 'context': (r.get('metrics') or {}).get('context'),
                 'links': (r.get('metrics') or {}).get('links'),
                 'answered': (r.get('metrics') or {}).get('answered')} for r in rows][-limit:]

    def outside_rows(self):
        """As ChatRecords: this conversation's turns that keep the mark, and brain v2 request rows a test put here."""
        return ([{'outside': (self.turns[t].get('metrics') or {})['outside']} for t in self.order
                 if ((self.turns[t].get('metrics') or {}).get('outside') or {}).get('outside_read') is True]
                + [dict(r) for r in self.request_rows])

    def person_words(self, tid):
        return [self.turns[t]['message'] for t in self.order if t != tid and self.turns[t]['status'] == 'done']

    def attachments(self):
        return list(self.files)

    def settings(self):
        return {'modes': dict(self.modes), 'paused': self.paused}

    async def propose(self, *, kind, title, summary, payload, turn_id):
        from services import chat_approvals
        handler = chat_approvals.HANDLERS.get(kind)
        if handler is None:
            raise ValueError(f'no handler is registered for {kind!r}')
        data = dict(handler.check(dict(payload))) if handler.check else dict(payload)
        aid = str(uuid.uuid4())
        row = {'id': aid, 'conversation_id': self.cid, 'turn_id': turn_id, 'author_id': self.person_id, 'kind': kind,
               'title': title, 'summary': summary, 'payload': _jsonable(data), 'status': 'pending',
               'expires_at': (_now() + timedelta(days=1)).isoformat(), 'created_at': _now().isoformat(),
               'executions': 0, 'result': None, 'error': None, 'decided_at': None, 'claim': None}
        self.approvals_by_id[aid] = row
        return chat_approvals.view(row, self.person_id)

    def approvals(self):
        from services.chat_approvals import view
        return [view(a, self.person_id) for a in self.approvals_by_id.values()]

    async def decide(self, aid: str, approve: bool, *, click: str | None = None, client=None) -> dict:
        """S14's decision, in memory: one decision, at most one run of the handler."""
        from services import chat_approvals
        with self.lock:
            row = self.approvals_by_id[aid]
            if row['status'] != 'pending':
                return {'outcome': 'repeat' if click and row.get('click') == click else 'already_decided',
                        **chat_approvals.view(row, self.person_id)}
            row.update(status='approved' if approve else 'rejected', decided_at=_now().isoformat(), click=click)
        if not approve:
            return {'outcome': 'rejected', **chat_approvals.view(row, self.person_id)}
        handler = chat_approvals.HANDLERS.get(row['kind'])
        ctx = chat_approvals.ActionContext(self.workspace_id, self.person_id, self.cid, aid, client)
        try:
            if handler is None:
                raise RuntimeError(await chat_approvals.unavailable(ctx, row))
            out = await handler.run(ctx, dict(row['payload']))
            row.update(status='done', result=dict(out or {}), executions=1, finished_at=_now().isoformat())
        except Exception as exc:  # noqa: BLE001
            row.update(status='failed', error=str(exc)[:300], executions=1, finished_at=_now().isoformat())
        return {'outcome': 'approved', **chat_approvals.view(row, self.person_id)}

    def receipt_id(self, key):
        row = self.receipts_by_key.get(key)
        return str(row['id']) if row else None

    def receipt(self, key, entry, *, turn_id=None, job_id=None, approval_id=None):
        entry = receipts_mod.seal(entry, turn_id=turn_id, job_id=job_id, approval_id=approval_id,
                                  person_id=self.person_id)
        with self.lock:
            old = self.receipts_by_key.get(key)
            if _opens_action(entry, turn_id, job_id, approval_id):
                # as the database: only the working reply opens an action (a turn this store never began is not
                # checked: tests that drive the gate alone), and one opening per action until it is answered
                turn = self.turns.get(str(turn_id))
                if turn is not None and turn['status'] != 'working':
                    raise ActionNotStarted('turn_not_working')
                digest = entry['detail']['content_hash']
                # a claim whose reply no longer works never blocks (in the database its turn closes it)
                if any(k != key and _opens_action(r, r.get('turn_id'), r.get('job_id'), r.get('approval_id'))
                       and (self.turns.get(str(r.get('turn_id'))) or {'status': 'working'})['status'] == 'working'
                       and r['detail'].get('content_hash') == digest for k, r in self.receipts_by_key.items()):
                    raise ActionNotStarted('in_flight')
            final = ('done', 'failed', 'rejected', 'blocked', 'not_available', 'expired')
            if old is not None and old['status'] in final and old['status'] != entry.get('status'):
                return old
            row = {**(old or {'id': str(uuid.uuid4()), 'created_at': _now().isoformat(), 'turn_id': turn_id}),
                   'conversation_id': self.cid, 'outcome_key': key, 'part': entry.get('part', ''),
                   'action': entry.get('action', ''), 'kind': entry.get('kind'), 'status': entry.get('status'),
                   'summary': entry.get('summary', ''), 'detail': _jsonable(entry.get('detail') or {}),
                   'job_id': job_id or (old or {}).get('job_id'),
                   'approval_id': approval_id or (old or {}).get('approval_id'), 'updated_at': _now().isoformat()}
            self.receipts_by_key[key] = row
            return row

    def _turn_state(self, row):
        """As the chat history tells a turn (in memory nothing goes stale: a turn works until it is closed)."""
        t = self.turns.get(str(row.get('turn_id'))) if row.get('turn_id') else None
        return None if t is None else 'working' if t['status'] in ('working', 'waiting') else t['status']

    def receipts(self, limit=RECEIPTS_SHOWN):
        """The newest `limit` receipts of the thread, oldest first."""
        from services.chat_approvals import view
        out = []
        for r in list(self.receipts_by_key.values())[-limit:]:
            a = self.approvals_by_id.get(str(r.get('approval_id'))) if r.get('approval_id') else None
            out.append(receipt_view(r, view(a, self.person_id) if a else None, self._turn_state(r)))
        return out

    def same_action(self, tool, content):
        """As the database store: every earlier receipt of exactly this action, oldest first."""
        digest = receipts_mod.action_hash(tool, content)
        return [v for v in self.receipts(limit=len(self.receipts_by_key) or 1) if receipts_mod.hash_of(v) == digest]

    def left_running(self):
        return [v for v in self.receipts(limit=len(self.receipts_by_key) or 1) if v.get('left_running')]

    def approved_tasks(self):
        """As the database store: the receipts this person allowed with their own click that the provider confirmed,
        newest first."""
        if not self.person_id:
            return []
        out = []
        for r in reversed(list(self.receipts_by_key.values())):
            d = r.get('detail') or {}
            allowed = d.get('allowed_by') if isinstance(d.get('allowed_by'), dict) else {}
            if r.get('status') == 'done' and allowed.get('by') == 'approval' \
                    and str(allowed.get('approved_by') or '') == str(self.person_id) \
                    and d.get('outcome') in ('done', 'sent'):
                out.append({'status': r['status'], 'detail': d})
        return out[:APPROVAL_HISTORY_LIMIT]
