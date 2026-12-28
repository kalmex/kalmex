"""The request record in memory, with the database's rules (moved from services/brain/record.py, S18.330): the
tests' stand-in for `DbRecord`. Not part of the shipped backend."""
from __future__ import annotations

from tests import request_model_fixture
import copy
import json
import math
import threading
import time
import uuid

from services.brain import events as ev
from services.brain.record import (Access, BUSY_RECEIVED, DEFAULT_BUDGET, EVENT_PAGE, FORM_PURPOSES, FRONT_CALL_KEYS, FRONT_MODELS, LEASE_SECONDS, REQUEST_ARROWS, RecordRefused, STALE_SECONDS, TAP_WORD_KEYS, TRIP_USD_CAP, WORK_ARROWS, WORK_LIMIT, WRITER_ALIVE, WRITER_PENDING, _now, _receipt_for_stream, asked_confirm, draft_note, kept_notes, own_spans, valid_title)

TERMINAL_WORK = ('done', 'failed', 'stopped')
STAMP = 'ladder'          # kalmex_request_answers.checked_by of an answer that older work wrote and checked


def stamp_of(answer) -> str | None:
    """As the database's request_answer_core reads it: the one stamp, none, or a refusal."""
    got = (answer or {}).get('checked_by')
    if got not in (None, STAMP):
        raise RecordRefused('invalid', 'An answer is checked by the ladder or not stamped')
    return got



# The routing keys owned by the leased request writer.
SERVER_ROUTING = ('work', 'conversation', 'chosen', 'dropped')

class MemoryRecord:
    """The record in memory, with the database's rules. Shared by every "process" of a test that passes the same
    object; thread-safe."""

    def __init__(self, workspace_id: str = 'ws-memory', conversation_id: str = 'c1', author_id: str = 'person-memory',
                 clock=None):
        self.workspace_id, self.cid, self.author_id = workspace_id, conversation_id, author_id
        self.clock = clock or time.monotonic          # seconds; a test moves it to cross the writer's windows
        self.lock = threading.RLock()
        self.last_item_number = 0             # the chat's counter of work item numbers
        self.requests: dict[str, dict] = {}
        self.answers: dict[str, dict] = {}
        self.work: dict[str, dict] = {}
        self.steps: dict[tuple, dict] = {}
        self.outputs: dict[str, dict] = {}
        self.receipts: dict[str, dict] = {}
        self.turns: dict[str, dict] = {}
        self.jobs: dict[str, dict] = {}
        self.log: list[dict] = []
        self.corrected: dict[int, dict] = {}   # kalmex_request_event_corrections: event seq -> {type, data}
        # B5, P3a: the writer leases (kalmex_private.leases, subject request), the holders a route gave up on, the
        # beats, the named refusals and the people whose access was taken away (P3A-DESIGN 3 and 5)
        self.leases: dict[str, dict] = {}
        self.released: set[tuple[str, str]] = set()
        self.beats: list[dict] = []
        self.refusals: list[dict] = []
        self.revoked: set[str] = set()
        # P3b (D2): who may read this chat besides its author; None: any person of the business (a shared chat in
        # memory); a set: only those; `revoked` always wins
        self.readers: set[str] | None = None
        self.lease_seconds = LEASE_SECONDS
        # S10 - MODEL-SELECTOR-M2: the model setting in memory, with the rules of kalmex_model_settings and
        # kalmex_model_choice_inputs: (level, person, chat, kind) -> model; the allowance per kind; each person's role
        # (the chat's author owns the business unless a test says otherwise); the names of the provider keys held; the
        # providers' lists ({provider: {model: status}}, a provider absent: its list was never read)
        self.model_settings: dict[tuple, str] = {}
        self.model_allowance: dict[str, dict] = {}
        self.roles: dict[str, str] = {}
        self.key_names: set[str] = {'ANTHROPIC_API_KEY'}
        self.provider_lists: dict[str, dict] = {}

    # ---- the model setting
    def set_model(self, level: str, kind: str, model: str | None, *, person: str | None = None,
                  chat: str | None = None) -> None:
        """A test writes one level's value as the routes would (None removes it); a chat pick is its author's."""
        with self.lock:
            person = None if level == 'business' else str(person or self.author_id)
            chat = str(chat or self.cid) if level == 'chat' else None
            key = (level, person, chat, kind)
            if model is None:
                self.model_settings.pop(key, None)
            else:
                self.model_settings[key] = model

    def work_model_allowed(self, person: str, kind: str, model: str | None, layer: str | None,
                           dropped: list | None) -> bool:
        """The memory form of kalmex_private.work_model_allowed_v3: by the layer the
        resolver named, against what the record holds; Kalmex's pick is the catalogue's word, never a copy here."""
        if model is None:
            return True
        who = str(person)
        if self.roles.get(who, 'owner' if who == str(self.author_id) else 'member') in ('owner', 'admin'):
            return True
        business = self.model_settings.get(('business', None, None, kind))
        if layer == 'business':
            return business == model
        rule = self.model_allowance.get(kind) or {}
        mode = rule.get('mode')
        if layer == 'allowance':
            # Catalogue prices are checked by the resolver. Recheck the current mode and list at commit.
            return mode in ('any', 'default_or_cheaper') or (mode == 'list' and model in (rule.get('models') or ()))
        if layer == 'kalmex':
            if business is None:
                return True
            from services.ai import catalog, router
            key = router.KEY_NAMES.get(catalog.default().provider_of(business))
            no_key = (model != business and key and key not in self.key_names and isinstance(dropped, list) and any(
                isinstance(row, dict) and row.get('layer') == 'business' and row.get('model') == business
                and row.get('reason') == 'no_key' for row in dropped
            ))
            return bool(no_key and (mode != 'list' or model in (rule.get('models') or ())))
        if layer not in ('chat', 'person'):
            return False
        if model != business:
            if mode not in ('any', 'list', 'default_or_cheaper'):
                return False
            if mode == 'list' and model not in (rule.get('models') or ()):
                return False
        key = ('person', who, None, kind) if layer == 'person' else ('chat', who, str(self.cid), kind)
        return self.model_settings.get(key) == model

    def model_choice_inputs(self, kind: str, chat: str | None, models, person: str | None = None) -> dict:
        """The memory form of kalmex_model_choice_inputs: the same rules (a chat pick only for the chat's author and
        only their own row; a person's own default only; the business default for every member)."""
        with self.lock:
            who = str(person if person is not None else self.author_id)
            author = chat is not None and str(chat) == str(self.cid) and who == str(self.author_id)
            role = self.roles.get(who, 'owner' if who == str(self.author_id) else 'member')
            wanted = set(models or ())
            return {
                'role': role, 'chat_author': author,
                'chat': self.model_settings.get(('chat', who, str(chat), kind)) if author else None,
                'person': self.model_settings.get(('person', who, None, kind)),
                'business': self.model_settings.get(('business', None, None, kind)),
                'allowance': dict(self.model_allowance[kind]) if kind in self.model_allowance else None,
                'keys': sorted(self.key_names), 'listed': sorted(self.provider_lists),
                'lists': [[p, m, st] for p, rows in sorted(self.provider_lists.items())
                          for m, st in sorted(rows.items()) if m in wanted],
                'answer_models': list(FRONT_MODELS) if kind == 'conversation' else None}

    # ---- helpers
    def _append(self, request_id, type_: str, data: dict) -> int:
        with self.lock:
            if type_ in ('answer.committed', 'ack.committed') and any(
                    e['type'] == type_ and e['request_id'] == request_id for e in self.log):
                raise RecordRefused('one_answer', f'a second {type_} for one request')
            seq = len(self.log) + 1
            self.log.append(ev.envelope(seq, type_, request_id, data))
            return seq

    def _request(self, request_id) -> dict:
        r = self.requests.get(str(request_id))
        if r is None:
            raise RecordRefused('not_found', 'not found in this business')
        return r

    def _move(self, r: dict, state: str) -> None:
        if state != r['state'] and state not in REQUEST_ARROWS.get(r['state'], ()):
            raise RecordRefused('state', f'a request cannot move from {r["state"]} to {state}')
        if state in ('answered', 'done') and r['id'] not in self.answers:
            raise RecordRefused('state', f'a request is {state} only with its answer')
        r['state'] = state

    def _move_work(self, w: dict, state: str) -> None:
        if state != w['state'] and state not in WORK_ARROWS.get(w['state'], ()):
            raise RecordRefused('state', f'a work item cannot move from {w["state"]} to {state}')
        w['state'] = state

    def _mirror(self, r: dict, failed_words: str | None = None, metrics=None) -> None:
        t = self.turns[r['id']]
        a = self.answers.get(r['id'])
        if r['state'] == 'received':
            t['status'] = 'working'
        else:
            t['status'] = 'failed' if r['state'] == 'failed' else 'done'
            if r.get('ack') and a:
                t['reply'] = f"{r['ack']}\n\n{a['text']}"
            elif r.get('ack'):
                t['reply'] = r['ack']
            elif a:
                t['reply'] = a['text']
            else:
                from services.brain.words import words
                t['reply'] = (failed_words or '').strip() or words('chat.answer.incomplete')
        if isinstance(metrics, dict):
            t['metrics'] = metrics

    def _work_data(self, w: dict, waiting_on=None) -> dict:
        return ev.work_state(work_item_id=w['id'], state=w['state'], stopping=bool(w.get('stop_requested_at')),
                             reason_code=w.get('reason_code'), spent_usd=w['spent_usd'], budget_usd=w['budget_usd'],
                             executor=w['executor'], waiting_on=waiting_on, started_at=w.get('started_at'),
                             finished_at=w.get('finished_at'))

    def _follow(self, w: dict) -> None:
        r = self.requests[w['request_id']]
        if r['state'] == 'working' and w['state'] in ('stopped', 'failed'):
            self._move(r, w['state'])
            if w['state'] == 'failed':
                r['failure'] = {'code': w.get('reason_code') or 'work_failed', 'plain_key': 'work_failed'}
            r['live_part'] = r['live_text'] = None
            self._mirror(r)
            self._append(r['id'], 'request.state', ev.request_state(state=r['state'], failure=r.get('failure')))

    # ---- writes
    def begin(self, request_id, message, origin='person', origin_ref=None):
        with self.lock:
            rid = str(request_id)
            r = self.requests.get(rid)
            if r is not None:
                if r['message'] != message or r['origin'] != (origin or 'person'):
                    raise RecordRefused('conflict', 'Message identity conflict')
                writer = None
                if r['state'] == 'received':     # the database's rule (kalmex_request_begin), on the memory clock
                    now, live = self.clock(), r.get('live_t')
                    writer = ('alive' if live is not None and live >= r['writer_t'] and live > now - WRITER_ALIVE
                              else 'pending' if r['writer_t'] > now - WRITER_PENDING else 'yours')
                    if writer == 'yours':
                        r['writer_t'] = now
                return {'replay': True, 'request_id': rid, 'seq': r['seq'], 'state': r['state'], 'writer': writer}
            if not message or len(message) > 32000:
                raise RecordRefused('invalid', 'a message is 1 to 32,000 characters')
            if (origin == 'person') != (origin_ref is None):
                raise RecordRefused('invalid', 'a form or a retry names the request it belongs to')
            if sum(1 for q in self.requests.values() if q['state'] == 'received') >= BUSY_RECEIVED:
                raise RecordRefused('busy', 'busy')
            seq = max((q['seq'] for q in self.requests.values()), default=0) + 1
            self.turns[rid] = {'id': rid, 'message': message, 'reply': '', 'status': 'working', 'metrics': {}}
            self.requests[rid] = {'id': rid, 'seq': seq, 'message': message, 'origin': origin or 'person',
                                  'origin_ref': origin_ref, 'state': 'received', 'outcome': None, 'basis': None,
                                  'ack': None, 'routing': {}, 'failure': None, 'live_part': None, 'live_text': None,
                                  'author_id': self.author_id, 'created_at': _now(), 'writer_t': self.clock(),
                                  'live_t': None, 'timing': {}, 'live_attempt': None, 'live_generation': None}
            event_seq = self._append(rid, 'request.received', ev.request_received(
                author_id=self.author_id, message=message, origin=origin or 'person', origin_ref=origin_ref,
                request_seq=seq))
            if origin == 'form':
                self._append(origin_ref, 'form.answered', ev.form_answered(form_request_id=origin_ref, by_request_id=rid))
            return {'request_id': rid, 'seq': seq, 'event_seq': event_seq, 'state': 'received', 'writer': 'yours',
                    'earlier_waiting': self.earlier_received(seq)}

    def answer(self, request_id, answer):
        """B3's kalmex_request_answer: it asks no lease. The writer class and the stamp are never
        taken from its caller: a work answer or a `checked_by` key is refused."""
        with self.lock:
            if (answer or {}).get('written_by', 'conversation') != 'conversation':
                raise RecordRefused('invalid', "An answer here is the conversation's; the work writes its own")
            return self._answer(request_id, answer)

    def _answer(self, request_id, answer, stamp=None):
        """request_answer_core: the stamp is an argument (the engine's kalmex_work_answer alone gives one); a payload
        that carries a `checked_by` key is refused, whoever wrote it (request_answer_core/3)."""
        with self.lock:
            text = str((answer or {}).get('text') or '')
            if not text.strip():
                raise RecordRefused('invalid', 'An answer needs its kind and its words')
            if 'checked_by' in (answer or {}):
                raise RecordRefused('invalid', "An answer's stamp is set by its writer, never given")
            if stamp is not None and (stamp != STAMP or (answer or {}).get('written_by') != 'work'):
                raise RecordRefused('invalid', 'Only a work answer is stamped, and only by the ladder')
            r = self._request(request_id)
            kind, by = answer.get('kind'), answer.get('written_by') or 'conversation'
            old = self.answers.get(r['id'])
            if old is not None:
                if old['kind'] == kind and old['text'] == text and old['written_by'] == by:
                    return {'replay': True, 'request_id': r['id'], 'kind': kind, 'state': r['state']}
                raise RecordRefused('one_answer', 'This request already has its answer')
            w = None
            if by == 'conversation':
                if kind not in ('answer', 'ask', 'cannot', 'control') or r['state'] != 'received':
                    raise RecordRefused('state', 'This answer does not fit the request')
                if (kind == 'ask' and {'new_request': True} not in (answer.get('notes') or [])
                        and self._second_round(r, answer.get('form'))):
                    raise RecordRefused('state', 'One round of questions: this request answers one', hint='one_round')
                state = 'answered'
            elif by == 'work':
                w = self.work.get(str(answer.get('work_item_id')))
                if w is None or w['request_id'] != r['id']:
                    raise RecordRefused('not_found', 'not found in this business')
                state = {('result', 'working'): 'done', ('stopped', 'working'): 'stopped',
                         ('stopped', 'stopped'): 'stopped', ('failed', 'working'): 'failed',
                         ('failed', 'failed'): 'failed'}.get((kind, r['state']))
                if state is None or (kind == 'result' and w['state'] not in ('running', 'done')):
                    raise RecordRefused('state', 'This answer does not fit the request')
            else:
                raise RecordRefused('invalid', 'An answer is written by the conversation or by the work')
            self.answers[r['id']] = a = {'request_id': r['id'], 'kind': kind, 'text': text, 'written_by': by,
                                         'checked_by': stamp,
                                         'work_item_id': w['id'] if w else None, 'form': answer.get('form'),
                                         'control': answer.get('control'), 'cannot': answer.get('cannot'),
                                         'notes': list(answer.get('notes') or []),
                                         'links': list(answer.get('links') or []),
                                         'option': answer.get('option') or '', 'cost_usd': answer.get('cost_usd')}
            if w is not None and w['state'] not in TERMINAL_WORK:
                self._move_work(w, {'done': 'done', 'stopped': 'stopped'}.get(state, 'failed'))
                w['finished_at'] = _now()
            self._move(r, state)
            if by == 'conversation':
                r['outcome'] = r['outcome'] or kind
                r['basis'] = r['basis'] or answer.get('basis')
                r['routing'] = {**(answer.get('routing') or {}), **r['routing']}
            if isinstance(answer.get('timing'), dict):
                r['timing'] = {**r.get('timing', {}), **answer['timing']}
            if state == 'failed':
                r['failure'] = r.get('failure') or {'code': 'work_failed', 'plain_key': 'work_failed'}
            r['live_part'] = r['live_text'] = None
            self._mirror(r, metrics=answer.get('turn_metrics'))
            if by == 'conversation':
                self._append(r['id'], 'request.outcome', ev.request_outcome(outcome=r['outcome'], basis=r['basis'],
                                                                            routing=r['routing']))
            outputs = [{'id': o['id'], 'kind': o['kind'], 'title': o['title'], 'result_id': o.get('result_id')}
                       for o in self.outputs.values() if o['request_id'] == r['id']
                       and not any(n.get('revision_of') == o['id'] for n in self.outputs.values())]
            seq = self._append(r['id'], 'answer.committed', ev.answer_committed(
                kind=kind, text=text, written_by=by, work_item_id=a['work_item_id'], form=a['form'],
                control=a['control'], cannot=a['cannot'], notes=a['notes'], links=a['links'], outputs=outputs,
                option=a['option'], cost_usd=a['cost_usd'], reply_to_seq=r['seq']))
            if w is not None:
                self._append(r['id'], 'work.state', self._work_data(w))
            self._append(r['id'], 'request.state', ev.request_state(state=r['state'], failure=r.get('failure')))
            return {'request_id': r['id'], 'kind': kind, 'state': r['state'], 'seq': seq}

    def outcome(self, request_id, outcome, lease=None):
        with self.lock:
            kind = (outcome or {}).get('outcome')
            if kind not in ('answer', 'ask', 'cannot', 'control', 'delegate'):
                raise RecordRefused('invalid', 'An outcome is answer, ask, cannot, control or delegate')
            leased = lease is not None           # the leased overload; none: B3's 3-argument function
            if leased:
                # The leased outcome: a routing the server owns written by
                # someone else first refuses the outcome
                pre = self._request(request_id)
                if pre['outcome'] is None and any(k in pre['routing'] for k in SERVER_ROUTING):
                    raise RecordRefused('state', 'routing written by someone other than its writer', hint='routing')
                self._front(request_id, lease)
            if kind != 'delegate':
                extra = {k: outcome.get(k) for k in ('basis', 'routing', 'timing', 'turn_metrics') if outcome.get(k)}
                return self._answer(request_id, {**(outcome.get('answer') or {}), **extra, 'kind': kind,
                                                 'written_by': 'conversation'})
            work = dict(outcome.get('work') or {})
            wid = str(work.get('id') or uuid.uuid4())
            r = self._request(request_id)
            if r['outcome'] is not None:
                if r['outcome'] == 'delegate' and wid in self.work:
                    return {'replay': True, 'request_id': r['id'], 'state': r['state'], 'work_item_id': wid}
                raise RecordRefused('one_answer', 'This request already has its outcome')
            if r['state'] != 'received':
                raise RecordRefused('state', 'This outcome does not fit the request')
            ack = str(outcome.get('ack') or '').strip()
            if not ack:
                raise RecordRefused('invalid', 'A delegate outcome needs its ack')
            if not valid_title(work.get('title')):
                raise RecordRefused('invalid', 'a work item has a title of 3 to 80 characters on one line')
            # O4: the fourth unfinished item of a chat is refused by the leased outcome only, under the record's lock
            # (the database: under the chat's lock), whatever any board showed; B3's own function keeps B3's rule
            if leased and sum(1 for x in self.work.values() if x['state'] not in TERMINAL_WORK) >= WORK_LIMIT:
                self.refusals.append({'request_id': r['id'], 'refusal': 'work_limit'})
                raise RecordRefused('state', 'Three pieces of work are unfinished in this chat', hint='work_limit')
            models = None
            routing = dict(outcome.get('routing') or {})
            if leased:
                # the models the delegate resolved, each checked for the request's author; the kind's own budget
                stamped = routing.get('work')
                if not isinstance(stamped, dict):
                    raise RecordRefused('invalid', 'A delegate names the models it resolved', hint='models')
                for k in request_model_fixture.WORK_KINDS:
                    row = stamped if k == 'jobs' else (stamped.get(k) or {})
                    if not self.work_model_allowed(r['author_id'], k, row.get('model'), row.get('layer'),
                                                   row.get('dropped')):
                        raise RecordRefused('model_not_allowed', f'This model is not allowed for this person ({k})',
                                            hint='model')
                models = request_model_fixture.WorkModels.from_routing(stamped).models
                routing['work'] = {key: value for key, value in stamped.items() if key != 'pictures'}
                work.pop('budget_usd', None)
            kind_w = work.get('kind') or 'long'
            executor = work.get('executor') or ('worker' if kind_w == 'long' else 'inline')
            job_id = None
            if executor == 'worker':
                job_id = str(work.get('job_id') or uuid.uuid4())
                self.jobs[job_id] = {'id': job_id, 'kind': 'work_item', 'request': 'work item',
                                     'context': {'work_item_id': wid}, 'status': 'waiting'}
            self.work[wid] = w = {'id': wid, 'request_id': r['id'], 'kind': kind_w, 'executor': executor,
                                  'title': work['title'], 'brief': work.get('brief') or '', 'plan': work.get('plan') or {}, 'given': work.get('given') or {},
                                  'state': 'queued', 'budget_usd': work.get('budget_usd') or DEFAULT_BUDGET[kind_w],
                                  'spent_usd': 0, 'job_id': job_id, 'checkpoint': None, 'stop_requested_at': None,
                                  'steering': [], 'reason_code': None, 'author_id': r['author_id'],
                                  'stakes': work.get('stakes') or 'normal',
                                  'needs_missing': list(work.get('needs_missing') or []),
                                  'ask_first': bool(work.get('ask_first')), 'models': models}
            self.last_item_number += 1        # assigned once, at creation, under the record's lock; never changed
            w['number'] = self.last_item_number
            self._move(r, 'working')
            r.update(outcome='delegate', basis=outcome.get('basis'), ack=ack, live_part=None, live_text=None,
                     routing={**routing, **r['routing']})
            if isinstance(outcome.get('timing'), dict):
                r['timing'] = {**r.get('timing', {}), **outcome['timing']}
            self._mirror(r, metrics=outcome.get('turn_metrics'))
            self._append(r['id'], 'request.outcome', ev.request_outcome(outcome='delegate', basis=r['basis'],
                                                                        routing=r['routing']))
            self._append(r['id'], 'ack.committed', ev.ack_committed(text=ack, reply_to_seq=r['seq']))
            self._append(r['id'], 'work.created', ev.work_created(work_item_id=wid, kind=kind_w, title=w['title'],
                                                                  executor=executor, budget_usd=w['budget_usd'],
                                                                  item_number=w['number']))
            self._append(r['id'], 'request.state', ev.request_state(state='working', failure=None))
            return {'request_id': r['id'], 'state': 'working', 'work_item_id': wid, 'job_id': job_id}

    def fail(self, request_id, failure, lease=None):
        with self.lock:
            if lease is not None:
                self._front(request_id, lease)
            r = self._request(request_id)
            if r['state'] == 'failed':
                return {'replay': True, 'request_id': r['id'], 'state': 'failed'}
            if r['state'] not in ('received', 'working'):
                raise RecordRefused('state', f'This request already ended ({r["state"]})')
            code = str((failure or {}).get('code') or 'failed')
            for w in self.work.values():
                if w['request_id'] == r['id'] and w['state'] not in TERMINAL_WORK:
                    self._move_work(w, 'failed')
                    w['reason_code'] = w.get('reason_code') or code
                    self._append(r['id'], 'work.state', self._work_data(w))
            self._move(r, 'failed')
            r['failure'] = {'code': code, 'plain_key': (failure or {}).get('plain_key') or 'failed'}
            if isinstance((failure or {}).get('timing'), dict):
                r['timing'] = {**r.get('timing', {}), **failure['timing']}
            r['live_part'] = r['live_text'] = None
            self._mirror(r, (failure or {}).get('text'), (failure or {}).get('turn_metrics'))
            self._append(r['id'], 'request.state', ev.request_state(state='failed', failure=r['failure']))
            return {'request_id': r['id'], 'state': 'failed'}

    def live(self, request_id, part, text, by='conversation', lease=None, attempt=None, generation=None):
        with self.lock:
            if part not in ev.PARTS:
                raise RecordRefused('invalid', 'The live part is ack or answer')
            if by not in ('conversation', 'work'):
                raise RecordRefused('invalid', 'Live words are written by the conversation or by the work')
            leased = lease is not None           # the leased overload; none: B3's 5-argument function
            if leased:
                if by != 'conversation':
                    raise RecordRefused('invalid', "Leased live words are the conversation's")
                self._front(request_id, lease)
            r = self._request(request_id)
            running = any(w['request_id'] == r['id'] and w['state'] in ('planning', 'running')
                          for w in self.work.values())
            mine = (r['state'] == 'received' and not r.get('outcome') if by == 'conversation' else
                    r['state'] == 'working' and part == 'answer' and running)
            if not mine:                     # a part already committed keeps no live words
                return {'saved': False, 'state': None}
            gen = (self.leases.get(r['id']) or {}).get('generation') if leased else None
            if leased and r.get('live_generation') == gen and (r.get('live_attempt') or 0) > (attempt or 0):
                return {'saved': False, 'state': None}      # an older attempt never comes back (A5)
            r['live_part'], r['live_text'], r['live_at'], r['live_t'] = part, str(text or '')[:200000], _now(), self.clock()
            if leased:                       # the key; an empty text is the drop of that key (K4)
                r['live_attempt'] = int(attempt) if attempt is not None else None
                r['live_generation'] = gen
            elif by == 'conversation':       # a stand-in of a record row that carries a key (tests); B3 writes none
                r['live_attempt'] = int(attempt) if attempt is not None else None
                r['live_generation'] = int(generation) if generation else None
            else:
                r['live_attempt'] = r['live_generation'] = None
            return {'saved': True, 'state': r['state']}

    def note(self, request_id, lease, type_, data):
        """kalmex_request_note's rules: one of the note types, an object under 8 KB, and only the request's current
        writer (its lease)."""
        with self.lock:
            if type_ not in ev.NOTE_TYPES or not isinstance(data, dict) or not lease:
                raise RecordRefused('invalid', 'This event is written only by its own function')
            if len(json.dumps(data, default=str).encode('utf-8')) > ev.NOTE_BYTES:
                raise RecordRefused('invalid', 'A note is an object under 8 KB')
            self._request(request_id)
            held = self.leases.get(str(request_id))
            if held is None or str(lease) != held['token'] or held['until'] <= self.clock():
                raise RecordRefused('state', 'Another writer holds this request', hint='lease')
            return {'seq': self._append(request_id, type_, data)}

    def event(self, request_id, type_, data):
        with self.lock:
            if type_ not in ev.OPEN_TYPES:
                raise RecordRefused('invalid', 'This event is written only by its own function')
            if request_id is not None:
                self._request(request_id)
            return {'seq': self._append(request_id, type_, data)}

    def work_update(self, work_item_id, change):
        with self.lock:
            w = self.work.get(str(work_item_id))
            if w is None:
                raise RecordRefused('not_found', 'not found in this business')
            before = dict(w)
            state = change.get('state') or w['state']
            if state == 'done' and w['state'] != 'done':
                raise RecordRefused('state', 'Work is done only with its answer')
            if w['state'] in TERMINAL_WORK and (state != w['state'] or any(
                    k in change for k in ('plan', 'steps', 'step', 'checkpoint', 'executor'))):
                raise RecordRefused('state', f'This work already ended ({w["state"]})')
            self._move_work(w, state)
            if change.get('executor') == 'worker' and w['executor'] == 'inline':
                w['executor'], w['job_id'] = 'worker', str(uuid.uuid4())
                self.jobs[w['job_id']] = {'id': w['job_id'], 'kind': 'work_item', 'request': 'work item',
                                          'context': {'work_item_id': w['id']}, 'status': 'waiting'}
            if 'title' in change:
                if not valid_title(change['title']) or before['state'] not in ('queued', 'planning', 'waiting_approval'):
                    raise RecordRefused('state', 'a work item has a fixed title of 3 to 80 characters on one line')
                w['title'] = change['title']
            for key in ('plan', 'checkpoint', 'spent_usd', 'attempt', 'reason_code'):
                if key in change:
                    w[key] = change[key]
            if state in ('stopped', 'failed'):
                w['finished_at'] = w.get('finished_at') or _now()
            if isinstance(change.get('steps'), list):
                for s in change['steps']:
                    key = (w['id'], int(s['n']))
                    old = self.steps.get(key)
                    self.steps[key] = {'id': (old or {}).get('id') or str(uuid.uuid4()), 'n': int(s['n']),
                                       'title': s['title'], 'state': (old or {}).get('state') or s.get('state') or 'pending',
                                       'counts': (old or {}).get('counts') or {}, 'summary': (old or {}).get('summary')}
                steps = sorted((v for k, v in self.steps.items() if k[0] == w['id']), key=lambda s: s['n'])
                self._append(w['request_id'], 'work.planned', ev.work_planned(work_item_id=w['id'], steps=steps))
            if isinstance(change.get('step'), dict):
                s = change['step']
                key = (w['id'], int(s['n']))
                old = self.steps.get(key) or {'id': str(uuid.uuid4()), 'n': int(s['n']), 'title': s.get('title') or
                                              f'Step {s["n"]}', 'state': 'pending', 'counts': {}, 'summary': None}
                new_state = s.get('state') or old['state']
                if new_state != old['state'] and new_state not in {'pending': ('running', 'done', 'failed', 'skipped'),
                                                                   'running': ('done', 'failed', 'skipped')}.get(old['state'], ()):
                    raise RecordRefused('state', f'a step cannot move from {old["state"]} to {new_state}')
                self.steps[key] = {**old, 'state': new_state, 'counts': s.get('counts') or old['counts'],
                                   'summary': (s.get('summary') or old['summary'] or None)}
                self._append(w['request_id'], 'work.step', ev.work_step(work_item_id=w['id'], step=self.steps[key]))
            if (w['state'] != before['state'] or w['spent_usd'] != before['spent_usd']
                    or w['executor'] != before['executor'] or 'waiting_on' in change):
                self._append(w['request_id'], 'work.state', self._work_data(w, change.get('waiting_on')))
            self._follow(w)
            return {'id': w['id'], 'state': w['state'], 'stop_requested_at': w.get('stop_requested_at'),
                    'spent_usd': w['spent_usd'], 'budget_usd': w['budget_usd'], 'executor': w['executor'],
                    'job_id': w['job_id']}

    def work_stop(self, work_item_id):
        with self.lock:
            w = self.work.get(str(work_item_id))
            if w is None:
                raise RecordRefused('not_found', 'not found in this business')
            if w['state'] in TERMINAL_WORK:
                return {'id': w['id'], 'state': w['state'], 'stopping': False, 'replay': True}
            w['stop_requested_at'] = w.get('stop_requested_at') or _now()
            if w['state'] in ('queued', 'waiting_approval', 'waiting_info'):
                self._move_work(w, 'stopped')
                w['reason_code'] = w.get('reason_code') or 'stopped_by_person'
            self._append(w['request_id'], 'work.state', self._work_data(w))
            self._follow(w)
            return {'id': w['id'], 'state': w['state'], 'stopping': w['state'] not in TERMINAL_WORK,
                    'stop_requested_at': w['stop_requested_at']}

    def work_steer(self, work_item_id, text, request_id=None):
        with self.lock:
            w = self.work.get(str(work_item_id))
            if w is None:
                raise RecordRefused('not_found', 'not found in this business')
            if not str(text or '').strip() or len(text) > 2000:
                raise RecordRefused('invalid', 'A note is 1 to 2,000 characters')
            if w['state'] in TERMINAL_WORK:
                raise RecordRefused('state', 'This work already ended')
            if w['state'] in ('waiting_approval', 'waiting_info'):      # the database's rule (M2): only the tap moves it
                raise RecordRefused('state', 'This work waits for the person who asked')
            w['steering'].append({'at': _now(), 'text': text.strip(), **({'request_id': str(request_id)} if request_id else {})})
            self._append(w['request_id'], 'notice', ev.notice(code='work_steered', data={
                'work_item_id': w['id'], 'notes': len(w['steering'])}))
            return {'id': w['id'], 'notes': len(w['steering'])}

    def receipt(self, request_id, key, entry, *, work_item_id=None, step_id=None, job_id=None, approval_id=None):
        with self.lock:
            detail = dict((entry or {}).get('detail') or {})
            if 'answer' in detail:
                raise RecordRefused('invalid', 'A receipt never holds answer text')
            r = self._request(request_id)
            final = ('done', 'failed', 'rejected', 'blocked', 'not_available', 'expired')
            old = self.receipts.get(key)
            if old is not None and old['request_id'] != r['id']:
                raise RecordRefused('not_found', 'not found in this business')
            if old is not None and old['status'] in final and old['status'] != entry.get('status'):
                return old
            row = {**(old or {'id': str(uuid.uuid4()), 'created_at': _now()}), 'request_id': r['id'],
                   'work_item_id': work_item_id, 'step_id': step_id, 'job_id': job_id or (old or {}).get('job_id'),
                   'approval_id': approval_id or (old or {}).get('approval_id'),
                   'turn_id': None if work_item_id else r['id'], 'outcome_key': key, 'kind': entry.get('kind'),
                   'status': entry.get('status'), 'action': entry.get('action') or '', 'summary': entry.get('summary') or '',
                   'detail': detail}
            self.receipts[key] = row
            if row['kind'] != 'read':
                self._append(r['id'], 'receipt.recorded', ev.receipt_recorded(
                    receipt_id=row['id'], work_item_id=work_item_id, step_id=step_id, kind=row['kind'],
                    action=row['action'], summary=row['summary'],
                    told=_receipt_for_stream(entry)['told'],
                    allowed_by=detail.get('allowed_by'), cost_usd=entry.get('cost_usd')))
            return row

    def output_add(self, request_id, output):
        with self.lock:
            r = self._request(request_id)
            oid = str(output.get('id') or uuid.uuid4())
            if oid in self.outputs:
                if self.outputs[oid]['request_id'] != r['id']:
                    raise RecordRefused('not_found', 'not found in this business')
                return {**self.outputs[oid], 'replay': True}
            if output.get('work_item_id') and str(output['work_item_id']) not in self.work:
                raise RecordRefused('not_found', 'not found in this business')
            if any(w['request_id'] == r['id'] and w.get('stop_requested_at') for w in self.work.values()):
                # kalmex_request_output_put's stop rule
                raise RecordRefused('state', 'A work asked to stop adds nothing more', hint='stopped')
            self.outputs[oid] = o = {'id': oid, 'request_id': r['id'], 'work_item_id': output.get('work_item_id'),
                                     'kind': output.get('kind') or 'document', 'title': str(output.get('title') or '')[:200],
                                     'result_id': output.get('result_id'), 'revision_of': output.get('revision_of')}
            self._append(r['id'], 'output.added', ev.output_added(
                output_id=oid, work_item_id=o['work_item_id'], kind=o['kind'], title=o['title'],
                result_id=o['result_id'], revision_of=o['revision_of']))
            return dict(o)

    # ---- the conversation role's writer (B5, P3A-DESIGN 3 and 5)
    def form_open(self, form_id) -> bool:
        """kalmex_private.front_form_open: an ask is open while no tap request answers it, or
        every tap request that answered it failed before any outcome (a failed tap did nothing: it is born whole)."""
        with self.lock:
            return (self.answers.get(str(form_id)) or {}).get('kind') == 'ask' and not any(
                q['origin'] == 'form' and q['origin_ref'] == str(form_id)
                and not (q['state'] == 'failed' and q['outcome'] is None) for q in self.requests.values())

    def _second_round(self, r, form) -> bool:
        """kalmex_private.request_one_question_round: a question the model wrote (an ask whose
        form has no code-built purpose) is refused when the same person's request just before this one in the chat was
        answered by such a question: one round of questions per request chain."""
        if not isinstance(form, dict) or form.get('purpose'):
            return False
        earlier = [q for q in self.requests.values() if q['seq'] < r['seq'] and q['author_id'] == r['author_id']]
        if not earlier:
            return False
        a = self.answers.get(max(earlier, key=lambda q: q['seq'])['id']) or {}
        return (a.get('kind') == 'ask' and a.get('written_by') == 'conversation' and isinstance(a.get('form'), dict)
                and not a['form'].get('purpose'))

    def _form_once(self, origin, origin_ref) -> None:
        """A form answers an open ask (the request it names has an ask answer), never any other request; and a tap
        stands once (A10): a second tap with another request id is refused (409) while a tap that did not fail before
        any outcome answers it (form_open)."""
        if origin == 'form' and (self.answers.get(str(origin_ref)) or {}).get('kind') != 'ask':
            raise RecordRefused('state', 'A form answers an open ask', hint='not_a_form')
        if origin == 'form' and not self.form_open(origin_ref):
            raise RecordRefused('one_answer', 'This form was already answered', hint='one answer')

    def _save_point(self):
        return copy.deepcopy((self.requests, self.answers, self.work, self.steps, self.turns)), len(self.log)

    def _roll_back(self, point) -> None:
        (self.requests, self.answers, self.work, self.steps, self.turns), n = point
        del self.log[n:]

    def front_tap(self, request_id, lease, choice, words):
        """kalmex_front_tap in memory, with the database's rules: the stored ask's action and the tap's answer in one
        step, all or nothing (a fault anywhere leaves nothing written: the save point is restored)."""
        with self.lock:
            if (not isinstance(words, dict) or set(words) != TAP_WORD_KEYS
                    or any(not isinstance(v, str) or not 1 <= len(v) <= 400 for v in words.values())):
                raise RecordRefused('invalid', 'A tap names its six plain lines and nothing else')
            self._front(request_id, lease)
            r = self._request(request_id)
            if r['origin'] != 'form' or not r.get('origin_ref'):
                raise RecordRefused('invalid', 'A tap answers a form')
            if r['state'] != 'received':
                if r['id'] in self.answers:
                    return {'replay': True, 'request_id': r['id'], 'state': r['state']}
                raise RecordRefused('state', f'This request already ended ({r["state"]})')
            ask = self.answers.get(str(r['origin_ref'])) or {}
            form = dict(ask.get('form') or {})
            purpose = form.get('purpose')
            if ask.get('kind') != 'ask' or ask.get('written_by') != 'conversation' or purpose not in FORM_PURPOSES:
                return {'delegate': True, 'request_id': r['id']}
            options = list(((form.get('fields') or [{}])[0] or {}).get('options') or [])
            action = form.get('action') or 'stop'
            point = self._save_point()
            try:
                kind, control, wid = 'control', None, None
                if isinstance(choice, bool) or not isinstance(choice, int) or not 0 <= choice < len(options):
                    kind, text = 'answer', words['out_of_range']
                elif purpose == 'work_limit' and choice == len(options) - 1:
                    kind, text = 'answer', words['later']
                else:
                    if purpose == 'confirm':
                        wid = form.get('work_item_id')
                    else:
                        ids = list(form.get('work_item_ids') or [])
                        wid = ids[choice] if choice < len(ids) else None
                    w = self.work.get(str(wid)) if wid else None
                    if w is None or w['state'] in TERMINAL_WORK:
                        text = words['already_finished']
                    elif action == 'steer':
                        try:
                            self.work_steer(str(wid), str(form.get('steer_text') or '')[:2000])
                            text, control = words['steered'], {'action': 'steer', 'work_item_id': str(wid)}
                        except RecordRefused as exc:
                            if exc.code != 'state':
                                raise
                            text = words['already_finished']
                    else:
                        got = self.work_stop(str(wid))
                        if got.get('replay'):
                            text = words['already_finished']
                        else:
                            text = words['stopped' if got.get('state') in TERMINAL_WORK else 'stopping']
                            control = {'action': 'stop', 'work_item_id': str(wid), 'state': got.get('state')}
                answer = {'kind': kind, 'written_by': 'conversation', 'text': text, 'basis': 'board',
                          'routing': {'conversation': None, 'reason': 'form', 'fallback_from': None, 'retries': 0,
                                      'tainted': False, 'outside': False}}
                if control is not None:
                    answer['control'] = control
                got = self._answer(r['id'], answer)
            except BaseException:
                self._roll_back(point)         # the transaction rolled back: neither the action nor the answer
                raise
            return {**got, 'action': (control or {}).get('action'), 'work_item_id': str(wid) if wid else None}

    def _serves(self, rid) -> bool:
        lease = self.leases.get(str(rid))
        r = self.requests.get(str(rid))
        return bool(lease and r and r['state'] == 'received' and lease['until'] > self.clock())

    def _front(self, request_id, lease) -> None:
        """P3A-DESIGN 5: a leased call of the conversation's writer (the new overloads only) on a received request
        names the current token of the role's lease (renewed when it had lapsed and nobody took it)."""
        if lease is None:
            raise RecordRefused('invalid', 'A leased call names its lease')
        r = self.requests.get(str(request_id))
        if r is None or r['state'] != 'received':
            return
        held = self.leases.get(r['id'])
        if held is None:
            raise RecordRefused('state', 'This writer holds no lease of this request', hint='lease')
        if str(lease) != held['token']:
            raise RecordRefused('state', 'Another writer holds this request', hint='lease')
        held['until'] = self.clock() + self.lease_seconds

    def _stale(self) -> None:
        """B3's stale rule of kalmex_request_begin, unchanged: a received request is failed writer_gone when nothing
        was saved and no writer took or beat it for 45 s (the role's beat keeps its writer_at fresh)."""
        now = self.clock()
        for q in list(self.requests.values()):
            last = max(x for x in (q.get('live_t'), q.get('writer_t')) if x is not None)
            if q['state'] == 'received' and last < now - STALE_SECONDS:
                self._move(q, 'failed')
                q['failure'] = {'code': 'writer_gone', 'plain_key': 'failed'}
                q['live_part'] = q['live_text'] = None
                self._mirror(q)
                self._append(q['id'], 'request.state', ev.request_state(state='failed', failure=q['failure']))

    def front_begin(self, request_id, message, origin='person', origin_ref=None, *, call=None, holder=None,
                    ledger=None, person=None):
        """The one begin trip in memory, with the database's rules: the begin, the writer lease and the first call's
        month reservation, all or nothing. A reservation that raises leaves nothing written (the transaction rolled
        back); a month refusal keeps the begin and the lease (reserved: false)."""
        with self.lock:
            rid, origin = str(request_id), origin or 'person'
            if call:
                # K2: {call_id, usd, model} and nothing else; the model one of the routing data's, never a cap
                usd = call.get('usd')
                if (set(call) - FRONT_CALL_KEYS or isinstance(usd, bool) or not isinstance(usd, (int, float))
                        or not math.isfinite(usd) or not usd > 0 or call.get('model') not in FRONT_MODELS):
                    raise RecordRefused('invalid', 'A call names its id, its amount and a model of the routing data')
            # K2: the person the server names is the chat's author and a member (revoked: no longer one). In memory a
            # call that names nobody is the record's own author (the tests' stand-in for the route; the database
            # refuses a call that names nobody)
            who = str(self.author_id if person is None else person)
            if who != str(self.author_id) or who in self.revoked:
                raise RecordRefused('not_found', 'not found in this business')
            r = self.requests.get(rid)
            if r is not None:
                if r['message'] != message or r['origin'] != origin:
                    raise RecordRefused('conflict', 'Message identity conflict')
            else:
                if not message or len(message) > 32000:
                    raise RecordRefused('invalid', 'a message is 1 to 32,000 characters')
                if (origin == 'person') != (origin_ref is None):
                    raise RecordRefused('invalid', 'a form or a retry names the request it belongs to')
                if origin_ref is not None and str(origin_ref) not in self.requests:
                    raise RecordRefused('not_found', 'not found in this business')
                self._form_once(origin, origin_ref)
                self._stale()
                if sum(1 for q in self.requests.values() if q['state'] == 'received') >= BUSY_RECEIVED:
                    raise RecordRefused('busy', 'busy')
            # the lease decision (no write yet)
            state = r['state'] if r is not None else 'received'
            held = self.leases.get(rid)
            writer, take = None, False
            if state == 'received':
                if holder is not None and (rid, str(holder)) in self.released:
                    writer = 'released'
                elif r is not None and self._serves(rid):
                    writer = 'yours' if holder is not None and held['holder'] == str(holder) else 'alive'
                else:
                    writer, take = 'yours', True
            reserved, refusal, reserved_usd = None, None, None
            if writer == 'yours' and call:
                used = ledger if ledger is not None else getattr(self, 'ledger', None)
                amount = min(float(call.get('usd') or 0), TRIP_USD_CAP)
                try:
                    used.reserve(str(call['call_id']), tag=f'turn:{rid}', feature='conversation', usd=amount,
                                 model=call.get('model'))
                    reserved, reserved_usd = True, amount
                except RecordRefused as exc:
                    if exc.code == 'state':
                        reserved, refusal = False, 'month_budget'
                    else:
                        raise                    # the transaction rolled back: nothing of this trip is written
            # the writes
            if r is None:
                got = self.begin(rid, message, origin, origin_ref)
                r = self.requests[rid]
                seq, event_seq = got['seq'], got.get('event_seq')
            else:
                seq, event_seq = r['seq'], None
            if take:
                gen = (held or {}).get('generation', 0) + 1
                self.leases[rid] = held = {'token': str(uuid.uuid4()), 'generation': gen, 'holder': str(holder or ''),
                                           'until': self.clock() + self.lease_seconds}
                r['writer_t'] = self.clock()
            lease = held if writer == 'yours' else None
            unfinished = sum(1 for x in self.work.values() if x['state'] not in TERMINAL_WORK)
            received = sum(1 for q in self.requests.values() if q['state'] == 'received' and q['id'] != rid)
            return {'request_id': rid, 'seq': seq, 'event_seq': event_seq, 'state': r['state'],
                    'replay': event_seq is None, 'writer': writer, 'lease': lease['token'] if lease else None,
                    'generation': lease['generation'] if lease else None, 'reserved': reserved,
                    'reserved_usd': reserved_usd, 'refusal': refusal, 'unfinished': unfinished, 'received': received}

    def counts(self, request_id):
        """The ack rule's counts (P3A-DESIGN 6): the chat's unfinished work items and its other received requests."""
        with self.lock:
            return {'unfinished': sum(1 for x in self.work.values() if x['state'] not in TERMINAL_WORK),
                    'received': sum(1 for q in self.requests.values()
                                    if q['state'] == 'received' and q['id'] != str(request_id))}

    def front_release(self, request_id, holder, call_id=None):
        """A route that gave up on its trip: its holder never serves this request (a late trip writes nothing)."""
        with self.lock:
            rid = str(request_id)
            self.released.add((rid, str(holder)))
            held = self.leases.get(rid)
            if held and held['holder'] == str(holder):
                held['until'] = self.clock() - 1
            return {'released': True}

    def beat(self, request_id, lease):
        """kalmex_front_beat: renews the role's lease and marks its writer alive (writer_at)."""
        with self.lock:
            held = self.leases.get(str(request_id))
            if held is None or str(lease) != held['token']:
                raise RecordRefused('state', 'Another writer holds this request', hint='lease')
            held['until'] = self.clock() + self.lease_seconds
            self.beats.append({'request_id': str(request_id), 'at': self.clock()})
            r = self.requests.get(str(request_id))
            if r is not None and r['state'] == 'received':
                r['writer_t'] = self.clock()
            return {'state': r['state'] if r else None}

    def release_writer(self, request_id, lease):
        with self.lock:
            held = self.leases.get(str(request_id))
            if held is not None and str(lease) == held['token']:
                held['until'] = self.clock() - 1
                return {'released': True}
            return {'released': False}

    def lapse(self, subject, request_id):
        """A dead process: its lease ran out (tests)."""
        with self.lock:
            held = self.leases.get(str(request_id)) if subject == 'request' else None
            if held is not None:
                held['until'] = self.clock() - 1

    def revoke(self, person):
        """The person's access to this chat was taken away (a membership removed)."""
        with self.lock:
            self.revoked.add(str(person))

    def routing_add(self, request_id, value):
        """Routing only gains keys: an existing key is refused. A key the request's writer owns
        written here first refuses the writer's own leased commit."""
        with self.lock:
            r = self._request(request_id)
            value = dict(value or {})
            if not value or any(k in r['routing'] for k in value):
                raise RecordRefused('state', "a request's routing is written once", hint='routing')
            r['routing'] = {**r['routing'], **value}
            return {'request_id': r['id']}

    def timing_add(self, request_id, value):
        """Timing points only gain keys: a point already stored stays (client_free is stored once)."""
        with self.lock:
            r = self._request(request_id)
            r['timing'] = {**{k: v for k, v in dict(value or {}).items()}, **r.get('timing', {})}
            return {'request_id': r['id']}

    def work_answer(self, work_item_id, answer):
        """The work's answer (tests): the engine's kalmex_work_answer in memory."""
        with self.lock:
            w = self.work.get(str(work_item_id))
            if w is None:
                raise RecordRefused('not_found', 'not found in this business')
            if w['state'] == 'queued':
                self._move_work(w, 'running')
            given = {k: v for k, v in dict(answer or {}).items() if k != 'checked_by'}
            # the engine's stamp, by argument: the one place a stamp is taken (kalmex_work_answer)
            return self._answer(w['request_id'], {**given, 'kind': (answer or {}).get('kind') or 'result',
                                                  'written_by': 'work', 'work_item_id': w['id']},
                                stamp=stamp_of(answer))

    # ---- reads
    def request(self, request_id):
        r = self.requests.get(str(request_id))
        return dict(r) if r else None

    def newest_seq(self):
        return len(self.log)

    def events_after(self, after, limit=EVENT_PAGE):
        from services.brain import corrections
        with self.lock:
            return corrections.apply([dict(e) for e in self.log[int(after):int(after) + limit]], self.corrections())

    def corrections(self, first=None, last=None):
        with self.lock:
            return {seq: copy.deepcopy(fix) for seq, fix in self.corrected.items()
                    if (first is None or seq >= first) and (last is None or seq <= last)}

    def correct_event(self, seq: int, data: dict) -> bool:
        """kalmex_private.request_event_correct in memory: the event stays as it is; its correction is written once
        (False when the event already has one)."""
        from services.brain import corrections
        with self.lock:
            if not 1 <= int(seq) <= len(self.log):
                raise RecordRefused('not_found', 'not found in this business')
            event = self.log[int(seq) - 1]
            if event['type'] not in corrections.CORRECTED_TYPES or not isinstance(data, dict):
                raise RecordRefused('invalid', 'this event is not corrected')
            if int(seq) in self.corrected:
                return False
            self.corrected[int(seq)] = {'type': event['type'], 'data': copy.deepcopy(data)}
            return True

    def live_parts(self, every_open=False):
        with self.lock:
            return [{'request_id': r['id'], 'part': r['live_part'], 'text': r['live_text'] or '', 'state': r['state'],
                     'attempt': r.get('live_attempt'), 'generation': r.get('live_generation')}
                    for r in self.requests.values()
                    if (every_open or r['live_part']) and r['state'] in ('received', 'working')]

    def chat_rows(self, limit=None, *, after_seq=0, before_seq=None):
        with self.lock:
            rows = sorted((q for q in self.requests.values()
                           if q['seq'] > after_seq and (before_seq is None or q['seq'] < before_seq)),
                          key=lambda q: q['seq'])
            if limit is not None:
                rows = rows[-limit:] if limit > 0 else []
            return [{'id': q['id'], 'seq': q['seq'], 'message': q['message'], 'state': q['state'],
                     'outcome': q['outcome'], 'ack': q['ack'], 'routing': dict(q['routing']),
                     'author_id': q['author_id'], 'origin': q.get('origin'),
                     'answer': {**self.answers[q['id']], 'notes': kept_notes(self.answers[q['id']].get('notes')),
                                'draft': draft_note(self.answers[q['id']].get('notes')),
                                'own_lines': own_spans(self.answers[q['id']].get('notes')),
                                'asked_confirm': asked_confirm(self.answers[q['id']].get('notes'))}
                     if q['id'] in self.answers else None} for q in rows]

    def answer_of(self, request_id):
        a = self.answers.get(str(request_id))
        return dict(a) if a else None

    def open_requests(self):
        return sum(1 for r in self.requests.values() if r['state'] in ('received', 'working'))

    def earlier_received(self, seq, fresh_seconds=45.0):
        return any(r['state'] == 'received' and r['seq'] < seq for r in self.requests.values())

    def texts(self, request_ids):
        return {str(i): ((self.requests.get(str(i)) or {}).get('message'),
                         (self.answers.get(str(i)) or {}).get('text')) for i in request_ids}

    def work_item(self, work_item_id):
        w = self.work.get(str(work_item_id))
        return dict(w) if w else None

    # ---- P3b
    def access(self, person):
        with self.lock:
            who = str(person) if person is not None else None
            readable = bool(who and (self.readers is None or who in self.readers or who == str(self.author_id))
                            and who not in self.revoked)
            return Access(self.workspace_id, self.cid, who, readable, readable and who == str(self.author_id))
