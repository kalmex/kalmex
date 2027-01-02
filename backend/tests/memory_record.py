"""The request record in memory, with the database's rules: the
tests' stand-in for `DbRecord`. Not part of the shipped backend."""
from __future__ import annotations

import json
import math
import threading
import time
import uuid
from datetime import datetime, timezone

from tests import model_rules, record_events as ev
from services.ai import catalog
from services.brain.record import EVENT_PAGE, RecordRefused, _receipt_for_stream, kept_notes

REQUEST_ARROWS = {'received': ('answered', 'failed')}
OUTCOMES = ('answer', 'ask', 'cannot')
BUSY_RECEIVED = 4                 # requests of one chat waiting for their first words
# a replayed begin (kalmex_request_begin): a writer that saved since it took the request within this many seconds is
# alive; one taken less than WRITER_PENDING seconds ago that has not saved yet may still be starting
WRITER_ALIVE = 12.0
WRITER_PENDING = 3.0
LEASE_SECONDS = 30.0              # a writer's lease runs out after 30 s without a beat
STALE_SECONDS = 45.0              # begin's stale rule: no lease serves and nothing was saved for 45 s
TRIP_USD_CAP = 5.0                # front_settings.trip_ceiling_usd: the most one begin trip reserves
FRONT_MODELS = model_rules.chat_models(catalog.default())      # the models a begin trip may name: the one rule of services/ai/models.json
FRONT_CALL_KEYS = frozenset({'call_id', 'usd', 'model'})


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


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
        self.requests: dict[str, dict] = {}
        self.answers: dict[str, dict] = {}
        self.outputs: dict[str, dict] = {}
        self.receipts: dict[str, dict] = {}
        self.turns: dict[str, dict] = {}
        self.log: list[dict] = []
        # the writer leases (kalmex_private.front_leases), the holders a route gave up on and the people whose access
        # was taken away
        self.leases: dict[str, dict] = {}
        self.released: set[tuple[str, str]] = set()
        self.revoked: set[str] = set()
        # who may read this chat besides its author; None: any person of the business (a shared chat in
        # memory); a set: only those; `revoked` always wins
        self.lease_seconds = LEASE_SECONDS
        # the model setting in memory, with the rules of kalmex_model_settings and
        # kalmex_model_choice_inputs: (level, person, chat, kind) -> model; each person's role
        # (the chat's author owns the business unless a test says otherwise); the names of the provider keys held; the
        # providers' lists ({provider: {model: status}}, a provider absent: its list was never read)
        self.model_settings: dict[tuple, str] = {}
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
                'keys': sorted(self.key_names), 'listed': sorted(self.provider_lists),
                'lists': [[p, m, st] for p, rows in sorted(self.provider_lists.items())
                          for m, st in sorted(rows.items()) if m in wanted],
                'answer_models': list(FRONT_MODELS) if kind == 'conversation' else None}

    # ---- helpers
    def _append(self, request_id, type_: str, data: dict) -> int:
        with self.lock:
            if type_ == 'answer.committed' and any(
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
        if state == 'answered' and r['id'] not in self.answers:
            raise RecordRefused('state', f'a request is {state} only with its answer')
        r['state'] = state

    def _mirror(self, r: dict, failed_words: str | None = None, metrics=None) -> None:
        t = self.turns[r['id']]
        a = self.answers.get(r['id'])
        if r['state'] == 'received':
            t['status'] = 'working'
        else:
            t['status'] = 'failed' if r['state'] == 'failed' else 'done'
            if a:
                t['reply'] = a['text']
            else:
                t['reply'] = (failed_words or '').strip() or 'This reply did not finish. Your message is saved.'
        if isinstance(metrics, dict):
            t['metrics'] = metrics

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
                raise RecordRefused('invalid', 'a retry names the request it belongs to')
            if sum(1 for q in self.requests.values() if q['state'] == 'received') >= BUSY_RECEIVED:
                raise RecordRefused('busy', 'busy')
            seq = max((q['seq'] for q in self.requests.values()), default=0) + 1
            self.turns[rid] = {'id': rid, 'message': message, 'reply': '', 'status': 'working', 'metrics': {}}
            self.requests[rid] = {'id': rid, 'seq': seq, 'message': message, 'origin': origin or 'person',
                                  'origin_ref': origin_ref, 'state': 'received', 'outcome': None, 'basis': None,
                                  'routing': {}, 'failure': None, 'live_part': None, 'live_text': None,
                                  'author_id': self.author_id, 'created_at': _now(), 'writer_t': self.clock(),
                                  'live_t': None, 'timing': {}, 'live_attempt': None, 'live_generation': None}
            event_seq = self._append(rid, 'request.received', ev.request_received(
                author_id=self.author_id, message=message, origin=origin or 'person', origin_ref=origin_ref,
                request_seq=seq))
            return {'request_id': rid, 'seq': seq, 'event_seq': event_seq, 'state': 'received', 'writer': 'yours',
                    'earlier_waiting': self.earlier_received(seq)}

    def answer(self, request_id, answer):
        """The answer without a lease (kalmex_request_answer). Who wrote it is never taken from its caller."""
        with self.lock:
            if (answer or {}).get('written_by', 'conversation') != 'conversation':
                raise RecordRefused('invalid', "An answer here is the conversation's")
            return self._answer(request_id, answer)

    def _answer(self, request_id, answer):
        """request_answer_core."""
        with self.lock:
            text = str((answer or {}).get('text') or '')
            if not text.strip():
                raise RecordRefused('invalid', 'An answer needs its kind and its words')
            r = self._request(request_id)
            kind = answer.get('kind')
            old = self.answers.get(r['id'])
            if old is not None:
                if old['kind'] == kind and old['text'] == text:
                    return {'replay': True, 'request_id': r['id'], 'kind': kind, 'state': r['state']}
                raise RecordRefused('one_answer', 'This request already has its answer')
            if kind not in OUTCOMES or r['state'] != 'received':
                raise RecordRefused('state', 'This answer does not fit the request')
            if (kind == 'ask' and {'new_request': True} not in (answer.get('notes') or [])
                    and self._second_round(r, answer.get('form'))):
                raise RecordRefused('state', 'One round of questions: this request answers one', hint='one_round')
            self.answers[r['id']] = a = {'request_id': r['id'], 'kind': kind, 'text': text,
                                         'written_by': 'conversation', 'form': answer.get('form'),
                                         'cannot': answer.get('cannot'),
                                         'notes': list(answer.get('notes') or []),
                                         'links': list(answer.get('links') or []),
                                         'option': answer.get('option') or '', 'cost_usd': answer.get('cost_usd')}
            self._move(r, 'answered')
            r['outcome'] = r['outcome'] or kind
            r['basis'] = r['basis'] or answer.get('basis')
            r['routing'] = {**(answer.get('routing') or {}), **r['routing']}
            if isinstance(answer.get('timing'), dict):
                r['timing'] = {**r.get('timing', {}), **answer['timing']}
            r['live_part'] = r['live_text'] = None
            self._mirror(r, metrics=answer.get('turn_metrics'))
            self._append(r['id'], 'request.outcome', ev.request_outcome(outcome=r['outcome'], basis=r['basis'],
                                                                        routing=r['routing']))
            outputs = [{'id': o['id'], 'kind': o['kind'], 'title': o['title'], 'result_id': o.get('result_id')}
                       for o in self.outputs.values() if o['request_id'] == r['id']
                       and not any(n.get('revision_of') == o['id'] for n in self.outputs.values())]
            seq = self._append(r['id'], 'answer.committed', ev.answer_committed(
                kind=kind, text=text, written_by='conversation', form=a['form'],
                cannot=a['cannot'], notes=a['notes'], links=a['links'], outputs=outputs,
                option=a['option'], cost_usd=a['cost_usd'], reply_to_seq=r['seq']))
            self._append(r['id'], 'request.state', ev.request_state(state=r['state'], failure=r.get('failure')))
            return {'request_id': r['id'], 'kind': kind, 'state': r['state'], 'seq': seq}

    def outcome(self, request_id, outcome, lease):
        with self.lock:
            kind = (outcome or {}).get('outcome')
            # a routing the server owns that someone else wrote first refuses the outcome
            pre = self._request(request_id)
            if pre['outcome'] is None and any(k in pre['routing'] for k in SERVER_ROUTING):
                raise RecordRefused('state', 'routing written by someone other than its writer', hint='routing')
            if kind not in OUTCOMES:
                raise RecordRefused('invalid', 'An outcome is answer, ask or cannot')
            self._front(request_id, lease)
            extra = {k: outcome.get(k) for k in ('basis', 'routing', 'timing', 'turn_metrics') if outcome.get(k)}
            return self._answer(request_id, {**(outcome.get('answer') or {}), **extra, 'kind': kind})

    def fail(self, request_id, failure, lease=None):
        with self.lock:
            if lease is not None:
                self._front(request_id, lease)
            r = self._request(request_id)
            if r['state'] == 'failed':
                return {'replay': True, 'request_id': r['id'], 'state': 'failed'}
            if r['state'] != 'received':
                raise RecordRefused('state', f'This request already ended ({r["state"]})')
            code = str((failure or {}).get('code') or 'failed')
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
                raise RecordRefused('invalid', 'The live part is the answer')
            if by != 'conversation':
                raise RecordRefused('invalid', "Live words are the conversation's")
            leased = lease is not None           # the leased overload; none: the 5-argument function
            if leased:
                self._front(request_id, lease)
            r = self._request(request_id)
            if r['state'] != 'received' or r.get('outcome'):      # an answer already committed keeps no live words
                return {'saved': False, 'state': None}
            gen = (self.leases.get(r['id']) or {}).get('generation') if leased else None
            if leased and r.get('live_generation') == gen and (r.get('live_attempt') or 0) > (attempt or 0):
                return {'saved': False, 'state': None}      # an older attempt never comes back
            r['live_part'], r['live_text'], r['live_at'], r['live_t'] = part, str(text or '')[:200000], _now(), self.clock()
            if leased:                       # the key; an empty text is the drop of that key
                r['live_attempt'] = int(attempt) if attempt is not None else None
                r['live_generation'] = gen
            else:                            # a stand-in of a record row that carries a key (tests only)
                r['live_attempt'] = int(attempt) if attempt is not None else None
                r['live_generation'] = int(generation) if generation else None
            return {'saved': True, 'state': r['state']}

    def note(self, request_id, lease, type_, data):
        """kalmex_request_note's rules: the price mark, an object under 8 KB, and only the request's current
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

    def receipt(self, request_id, key, entry, *, job_id=None, approval_id=None):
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
                   'job_id': job_id or (old or {}).get('job_id'),
                   'approval_id': approval_id or (old or {}).get('approval_id'),
                   'turn_id': r['id'], 'outcome_key': key, 'kind': entry.get('kind'),
                   'status': entry.get('status'), 'action': entry.get('action') or '', 'summary': entry.get('summary') or '',
                   'detail': detail}
            self.receipts[key] = row
            if row['kind'] != 'read':
                self._append(r['id'], 'receipt.recorded', ev.receipt_recorded(
                    receipt_id=row['id'], kind=row['kind'],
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
            self.outputs[oid] = o = {'id': oid, 'request_id': r['id'],
                                     'kind': output.get('kind') or 'document', 'title': str(output.get('title') or '')[:200],
                                     'result_id': output.get('result_id'), 'revision_of': output.get('revision_of')}
            self._append(r['id'], 'output.added', ev.output_added(
                output_id=oid, kind=o['kind'], title=o['title'],
                result_id=o['result_id'], revision_of=o['revision_of']))
            return dict(o)

    # ---- the conversation role's writer
    def _second_round(self, r, form) -> bool:
        """kalmex_private.request_one_question_round: a question the model wrote (an ask with a form) is refused when the same person's request just before this one in the chat was
        answered by such a question: one round of questions per request chain."""
        if not isinstance(form, dict):
            return False
        earlier = [q for q in self.requests.values() if q['seq'] < r['seq'] and q['author_id'] == r['author_id']]
        if not earlier:
            return False
        a = self.answers.get(max(earlier, key=lambda q: q['seq'])['id']) or {}
        return (a.get('kind') == 'ask' and a.get('written_by') == 'conversation' and isinstance(a.get('form'), dict))

    def _serves(self, rid) -> bool:
        lease = self.leases.get(str(rid))
        r = self.requests.get(str(rid))
        return bool(lease and r and r['state'] == 'received' and lease['until'] > self.clock())

    def _front(self, request_id, lease) -> None:
        """A leased call names the current token of the request's lease, whatever the request's state; on a received
        request the lease is renewed (also when it had lapsed and nobody took it)."""
        if lease is None:
            raise RecordRefused('invalid', 'A leased call names its lease')
        r = self._request(request_id)
        held = self.leases.get(r['id'])
        if held is None:
            raise RecordRefused('state', 'This writer holds no lease of this request', hint='lease')
        if str(lease) != held['token']:
            raise RecordRefused('state', 'Another writer holds this request', hint='lease')
        if r['state'] == 'received':
            held['until'] = self.clock() + self.lease_seconds

    def _stale(self) -> None:
        """The stale rule of kalmex_request_begin: a received request is failed writer_gone when nothing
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
                # {call_id, usd, model} and nothing else; the model one of the routing data's, never a cap
                usd = call.get('usd')
                if (set(call) - FRONT_CALL_KEYS or isinstance(usd, bool) or not isinstance(usd, (int, float))
                        or not math.isfinite(usd) or not usd > 0 or call.get('model') not in FRONT_MODELS):
                    raise RecordRefused('invalid', 'A call names its id, its amount and a model of the routing data')
            # the person the server names is the chat's author and a member (revoked: no longer one). In memory a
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
                    raise RecordRefused('invalid', 'a retry names the request it belongs to')
                if origin_ref is not None and str(origin_ref) not in self.requests:
                    raise RecordRefused('not_found', 'not found in this business')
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
            received = sum(1 for q in self.requests.values() if q['state'] == 'received' and q['id'] != rid)
            return {'request_id': rid, 'seq': seq, 'event_seq': event_seq, 'state': r['state'],
                    'replay': event_seq is None, 'writer': writer, 'lease': lease['token'] if lease else None,
                    'generation': lease['generation'] if lease else None, 'reserved': reserved,
                    'reserved_usd': reserved_usd, 'refusal': refusal, 'received': received}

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

    def lapse(self, request_id):
        """A dead process: its lease ran out (tests)."""
        with self.lock:
            held = self.leases.get(str(request_id))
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

    # ---- reads
    def request(self, request_id):
        r = self.requests.get(str(request_id))
        return dict(r) if r else None

    def newest_seq(self):
        return len(self.log)

    def events_after(self, after, limit=EVENT_PAGE):
        with self.lock:
            return [dict(e) for e in self.log[int(after):int(after) + limit]]

    def live_parts(self, every_open=False):
        with self.lock:
            return [{'request_id': r['id'], 'part': r['live_part'], 'text': r['live_text'] or '', 'state': r['state'],
                     'attempt': r.get('live_attempt'), 'generation': r.get('live_generation')}
                    for r in self.requests.values()
                    if (every_open or r['live_part']) and r['state'] == 'received']

    def chat_rows(self, limit=None, *, after_seq=0, before_seq=None):
        with self.lock:
            rows = sorted((q for q in self.requests.values()
                           if q['seq'] > after_seq and (before_seq is None or q['seq'] < before_seq)),
                          key=lambda q: q['seq'])
            if limit is not None:
                rows = rows[-limit:] if limit > 0 else []
            return [{'id': q['id'], 'seq': q['seq'], 'message': q['message'], 'state': q['state'],
                     'outcome': q['outcome'], 'routing': dict(q['routing']),
                     'author_id': q['author_id'], 'origin': q.get('origin'),
                     'answer': {**self.answers[q['id']], 'notes': kept_notes(self.answers[q['id']].get('notes'))}
                     if q['id'] in self.answers else None} for q in rows]

    def answer_of(self, request_id):
        a = self.answers.get(str(request_id))
        return dict(a) if a else None

    def earlier_received(self, seq, fresh_seconds=45.0):
        return any(r['state'] == 'received' and r['seq'] < seq for r in self.requests.values())

    def texts(self, request_ids):
        return {str(i): ((self.requests.get(str(i)) or {}).get('message'),
                         (self.answers.get(str(i)) or {}).get('text')) for i in request_ids}
