"""The request record of the conversation: one record per request, one answer per request.

`DbRecord` writes only through the database functions of the request record (with the person's own
token in a request, the job's bound client in the worker): the database is where "one answer per request" holds, by
the answers table's key, its insert-only trigger and the unique answer event, under any number of writers, retries and
crashes. `MemoryRecord` (backend/tests/memory_record.py) keeps the same rules in memory, so backend tests run the conversation without a database: one
answer per request, the legal states of a request, the title rule, events in seq order with no gap
and at most one answer.committed per request, and the turn mirror.

Every method takes and returns plain dicts, the shapes the database functions take and return.
"""
from __future__ import annotations

import json
import logging
import math
import re
import uuid
from decimal import Decimal

from services import answer_reads, db_retry, saves

logger = logging.getLogger(__name__)

EVENT_PAGE = 500
REPLAY_LIMIT = 200                # a reload replays at most the newest 200 events


class RecordRefused(Exception):
    """The record refused a write, or its outcome is unknown. `code` is the class of FAULTS: one_answer (a second
    answer), not_kept (these words are refused for good: services/saves.py), state (not allowed in this state), not_found (another business's or another person's row, or none), busy
    (4 requests wait), conflict (another message under this id), invalid (the request itself is wrong), auth (the data
    API refused the person's token), retry (the outcome is unknown: send the same call again)."""

    def __init__(self, code: str, message: str = '', hint: str = '', rule: str | None = None):
        self.code = code
        self.rule = rule                 # what refused the words (a constraint's name), for the log alone
        self.hint = hint or ''           # the database's named refusal (lease, work_limit, month_budget, ...)
        super().__init__(message or code)


# ------------------------------------------------------------------ the one classification of a fault
# Every way a call to the record can end, as one table: a row is
# (what it is, does it match, its class). The first row that matches decides. A class is final only by an explicit
# row here; an error no row names is `retry`: its outcome is unknown, and every write of the record is safe to send
# again (the begin is idempotent and its replay says who writes the request; an answer, an outcome and a fail return
# their stored self). Known-final means the database itself refused: its function raised, so its transaction rolled
# back and nothing was stored.

def _sqlstate(*codes: str):
    return lambda code, hint, exc: code in codes


def _sqlclass(*classes: str):
    return lambda code, hint, exc: len(code) == 5 and code[:2] in classes


def _http(low: int, high: int):
    """A gateway's page instead of the data API's answer: postgrest-py puts its HTTP status in the code."""
    return lambda code, hint, exc: code.isdigit() and len(code) == 3 and low <= int(code) <= high


def _transport(code, hint, exc) -> bool:
    """The way to the database broke: before the request left (nothing stored) or after (stored, reply lost). The
    one definition of "no answer" is services/db_retry.is_away."""
    return db_retry.is_away(exc) or isinstance(exc, (ConnectionError, TimeoutError))


FAULTS = (
    ('a lost connection or a timeout on the way', _transport, 'retry'),
    # The ledger says it cannot count this call: final, with its own plain line
    # (the route's 503 usage_unavailable), never retried under the same id and never the month-budget words
    ('the ledger cannot count the call', lambda code, hint, exc: hint == 'usage_unavailable', 'usage_unavailable'),
    ('the chat has 4 requests waiting (busy)', _sqlstate('53400'), 'busy'),
    ('a second answer or outcome', lambda code, hint, exc: code == '23505' and hint == 'one answer', 'one_answer'),
    ('another message under this id', _sqlstate('23505'), 'conflict'),
    ('the work model was refused', lambda code, hint, exc: code == '42501' and hint == 'model', 'model_not_allowed'),
    ('another business, another person, or no such row', _sqlstate('42501'), 'not_found'),
    # The trip's reservation was not confirmed (an unknown answer of the ledger): the
    # outbox posts again with a new call id (503 try_again), never a final 409
    ('the reservation was not confirmed', lambda code, hint, exc: code == '55000' and hint == 'reservation', 'retry'),
    # a check on the words themselves, never a state: the same call would be refused again
    ('the words were refused for good', lambda code, hint, exc: saves.refused(exc) is not None, saves.NOT_KEPT),
    ('not allowed in this state', _sqlstate('55000', '23514'), 'state'),
    ('the request itself is wrong (a raise without a code included)',
     _sqlstate('P0001', '22023', '22P02', '23502'), 'invalid'),
    ('the data API refused the token', _sqlstate('PGRST301', 'PGRST302', 'PGRST303'), 'auth'),
    ('a gateway page: signed out', _http(401, 401), 'auth'),
    ('connection exceptions, serialization failures and deadlocks', _sqlclass('08', '40'), 'retry'),
    ('a lock, a statement timeout, the database stopping or starting, too many connections',
     _sqlstate('55P03', '57014', '57P01', '57P02', '57P03', '53300'), 'retry'),
    ('the data API has no connection to the database', _sqlstate('PGRST000', 'PGRST001', 'PGRST002', 'PGRST003'),
     'retry'),
    ('a gateway page: 5xx (502, 503, 504, 520 ...)', _http(500, 599), 'retry'),
    ('a gateway page: timeout or too many requests', lambda code, hint, exc: code in ('408', '429'), 'retry'),
)
UNKNOWN = 'retry'                  # no row matched: the outcome is unknown, send again (never final by default)


def fault_class(exc: Exception) -> str:
    """The class of a fault by FAULTS (first match), `UNKNOWN` when no row names it. A fault no row names is logged
    (its type and code only: never a message, a person or an id), so a missing migration or a bug does not look like
    a passing outage."""
    code = str(getattr(exc, 'code', '') or '')
    hint = str(getattr(exc, 'hint', '') or '')
    for _what, match, cls in FAULTS:
        if match(code, hint, exc):
            return cls
    logger.warning('record fault named by no row, answered as retry: type=%s code=%s', type(exc).__name__,
                   re.sub(r'[^A-Za-z0-9]', '', code)[:16] or '-')
    return UNKNOWN


def refusal(exc: Exception) -> RecordRefused:
    """The database's refusal (or an unknown outcome), as the record tells it."""
    if isinstance(exc, RecordRefused):
        return exc
    hint = str(getattr(exc, 'hint', '') or '')
    known = hint if hint.replace('_', '').isalnum() else ''
    rule = saves.refused(exc)
    if rule:
        return RecordRefused(fault_class(exc), rule, hint=known, rule=rule)
    # never the database's details: they repeat the row, and so what a person wrote
    text = ' '.join(str(getattr(exc, k, '') or '') for k in ('message', 'hint')).strip() or type(exc).__name__
    return RecordRefused(fault_class(exc), text[:300], hint=known)


def _receipt_for_stream(entry: dict) -> dict:
    """Carry the recorded reason into the event's existing public outcome object."""
    detail = entry.get('detail') or {}
    said = entry.get('told') or {'state': entry.get('status'), 'outcome': detail.get('outcome')}
    if detail.get('reason_code'):
        said = {**said, 'reason_code': detail['reason_code']}
    return {**entry, 'told': said}


def _jsonable(value):
    return json.loads(json.dumps(value, default=lambda o: float(o) if isinstance(o, Decimal) else str(o)))


def create_chat(client, user, cid: str = '') -> str:
    """A new chat of the signed-in person's business: one `kalmex_chat_sessions` row, its id the chat id every request
    of the chat names (kalmex_requests.conversation_id). `client` is the person's own client in a request: the row
    rules decide the business and the author (POST /brain/v2/chats; the chat creation route calls
    this too, so there is one copy). `cid`: the id of a chat that is always the same one, like the chat of one mail; the
    database refuses it (23505) when it is there already."""
    cid = cid or str(uuid.uuid4())
    client.table('kalmex_chat_sessions').insert({'id': cid, 'user_id': user}).execute()
    return cid


# ------------------------------------------------------------------ the database

KEPT_WHOLE = frozenset({'mail.list', 'mail.draft'})


def kept_notes(notes) -> list:
    """The notes of an answer a later message of the chat reads back: the mails and the drafts it showed, and what can be opened.
    "Open the second one" and "what is the last one" point at them, and without them a small model guessed."""
    return [dict(n) for n in notes or () if isinstance(n, dict) and (
            n.get('key') in KEPT_WHOLE
            or n.get('key') == 'open' and n.get('url') and not n.get('now'))]


class DbRecord:
    """The record through the database functions. `client`: the person's own client in a request (the row rules and
    the function guards decide), or the job's client bound to its business in the worker."""

    def __init__(self, client, workspace_id: str, conversation_id: str):
        self.client, self.workspace_id, self.cid = client, str(workspace_id), str(conversation_id)

    def _rpc(self, fn: str, **params):
        # every write of the record names its own ids and answers its first result again (see FAULTS above): the one rule
        # for a slow database (services/db_retry.py) may ask it again after a lost answer
        try:
            with db_retry.repeatable():
                return self.client.rpc(fn, _jsonable(params)).execute().data
        except Exception as exc:  # noqa: BLE001 - told as the record's refusal
            raise refusal(exc) from exc

    # ---- the model setting: the resolver's one read, with the person's own token
    def model_choice_inputs(self, kind: str, chat: str | None, models, person: str | None = None) -> dict:
        """The inputs of services/ai/selection.resolve for this chat (kalmex_model_choice_inputs). `person` is the
        memory record's: here the token decides who asks (never a caller's word)."""
        from services.ai import selection
        return selection.with_last_words(answer_reads.needed(lambda: self._rpc(
            'kalmex_model_choice_inputs', p_user=self.workspace_id, p_kind=kind,
            p_chat=str(chat) if chat else None, p_models=list(models))), self.workspace_id)

    # ---- writes
    def begin(self, request_id: str, message: str, origin: str = 'person', origin_ref: str | None = None) -> dict:
        return self._rpc('kalmex_request_begin', p_user=self.workspace_id, p_conversation=self.cid,
                         p_request=str(request_id), p_message=message, p_origin=origin, p_origin_ref=origin_ref) or {}

    def outcome(self, request_id: str, outcome: dict, lease: str) -> dict:
        if outcome.get('outcome') not in ('answer', 'ask'):
            raise ValueError('Expected an answer or question')
        return self._rpc('kalmex_request_outcome_v4', p_user=self.workspace_id, p_request=str(request_id),
                         p_outcome=outcome, p_lease=lease) or {}

    def answer(self, request_id: str, answer: dict) -> dict:
        return self._rpc('kalmex_request_answer', p_user=self.workspace_id, p_request=str(request_id),
                         p_answer=answer) or {}

    def fail(self, request_id: str, failure: dict, lease: str | None = None) -> dict:
        params = dict(p_user=self.workspace_id, p_request=str(request_id), p_failure=failure)
        if lease is not None:
            params['p_lease'] = lease
        return self._rpc('kalmex_request_fail', **params) or {}

    def live(self, request_id: str, part: str, text: str, by: str = 'conversation', lease: str | None = None,
             attempt: int | None = None, generation: int | None = None) -> dict:
        """The words being written, before the outcome; words of a part already committed are not kept (saved: false).
        The writer names its lease and the attempt; the generation is the lease's, set by the database."""
        params = dict(p_user=self.workspace_id, p_request=str(request_id), p_part=part, p_text=text, p_by=by)
        if lease is not None or attempt is not None:
            params.update(p_lease=lease, p_attempt=attempt)
        return self._rpc('kalmex_request_live', **params) or {}

    # ---- the conversation role's writer
    def front_begin(self, request_id: str, message: str, origin: str = 'person', origin_ref: str | None = None, *,
                    call: dict | None = None, holder: str | None = None, ledger=None, person: str | None = None,
                    ) -> dict:
        """The one begin trip: the begin, the role's lease and the first call's month reservation in one transaction
        (kalmex_front_begin). One of service_key_allowlist.WORK_FUNCTIONS: the person's
        client sends it with the server role for this business only; `person` is the signed-in person the route names.
        `ledger` is the memory record's; the database reserves through its own ledger. The default month cap is the
        server's one setting, read where every meter call reads it (services.usage.ledger.default_cap)."""
        from services.usage import ledger as usage_ledger
        return self._rpc('kalmex_front_begin', p_user=self.workspace_id, p_conversation=self.cid,
                         p_request=str(request_id), p_message=message, p_origin=origin or 'person',
                         p_origin_ref=origin_ref, p_call=_call_json(call), p_holder=holder, p_person=person,
                         p_default_cap=str(usage_ledger.default_cap())) or {}

    def front_release(self, request_id: str, holder: str, call_id: str | None = None) -> dict:
        return self._rpc('kalmex_front_release', p_user=self.workspace_id, p_conversation=self.cid,
                         p_request=str(request_id), p_holder=holder) or {}

    def beat(self, request_id: str, lease: str) -> dict:
        """The role's lease beat (kalmex_front_beat)."""
        return self._rpc('kalmex_front_beat', p_user=self.workspace_id, p_request=str(request_id), p_lease=lease) or {}

    def release_writer(self, request_id: str, lease: str) -> dict:
        return self._rpc('kalmex_front_beat', p_user=self.workspace_id, p_request=str(request_id), p_lease=lease,
                         p_end=True) or {}

    def routing_add(self, request_id: str, value: dict) -> dict:
        return self._rpc('kalmex_request_routing_add', p_user=self.workspace_id, p_request=str(request_id),
                         p_routing=value) or {}

    def note(self, request_id: str, lease: str, type_: str, data: dict) -> dict:
        """A system note on a request, by its writer under its lease: the reply's price mark (`request.charged`)."""
        # an id per note, made here by the caller: asked again after a lost answer it is stored once
        return self._rpc('kalmex_request_note_v2', p_user=self.workspace_id, p_request=str(request_id), p_lease=lease,
                         p_type=type_, p_data=data, p_event_id=str(uuid.uuid4())) or {}

    def receipt(self, request_id: str, key: str, entry: dict, *, job_id=None, approval_id=None) -> dict:
        return self._rpc('kalmex_request_receipt_record', p_user=self.workspace_id, p_conversation=self.cid,
                         p_request=str(request_id), p_job=job_id,
                         p_approval=approval_id, p_key=key[:200], p_entry=_receipt_for_stream(entry)) or {}

    def output_add(self, request_id: str, output: dict) -> dict:
        """An output under a request (kalmex_request_output_put)."""
        return self._rpc('kalmex_request_output_put', p_user=self.workspace_id, p_request=str(request_id),
                         p_output=output) or {}

    # ---- reads (the row rules decide what the caller sees)
    @staticmethod
    def _needed(read):
        try:
            return answer_reads.needed(read)
        except Exception as exc:  # noqa: BLE001
            raise refusal(exc) from exc

    def _rows(self, query):
        return self._needed(lambda: query.execute().data) or []

    def request(self, request_id: str) -> dict | None:
        rows = self._rows(self.client.table('kalmex_requests').select('*').eq('user_id', self.workspace_id)
                          .eq('conversation_id', self.cid).eq('id', str(request_id)).limit(1))
        return rows[0] if rows else None

    def newest_seq(self) -> int:
        rows = self._rows(self.client.table('kalmex_request_events').select('seq').eq('user_id', self.workspace_id)
                          .eq('conversation_id', self.cid).order('seq', desc=True).limit(1))
        return int(rows[0]['seq']) if rows else 0

    def events_after(self, after: int, limit: int = EVENT_PAGE) -> list[dict]:
        """The one reader of the chat's events."""
        rows = self._rows(self.client.table('kalmex_request_events')
                          .select('seq,type,request_id,data,created_at').eq('user_id', self.workspace_id)
                          .eq('conversation_id', self.cid).gt('seq', int(after)).order('seq').limit(limit))
        return self._events(rows)

    def _events(self, rows):
        from services.brain import request_reads
        events = [{'seq': int(r['seq']), 'type': r['type'], 'request_id': r.get('request_id'),
                   'at': str(r.get('created_at') or ''), 'data': r['data'] or {}} for r in rows]
        return self._needed(lambda: request_reads.events(self.client, self.workspace_id, events))

    def live_parts(self, every_open: bool = False) -> list[dict]:
        """The words being written right now, of every request of the chat that has some (`every_open`: every open
        request of the chat with its state, `part` None where nothing is saved: the stream's one read per poll)."""
        query = (self.client.table('kalmex_requests')
                 .select('id,live_part,live_text,live_at,state,live_attempt,live_generation')
                 .eq('user_id', self.workspace_id).eq('conversation_id', self.cid).eq('state', 'received'))
        rows = self._rows(query if every_open else query.not_.is_('live_part', 'null'))
        return self._parts(rows)

    def stream_page(self, after: int):
        """One snapshot for the open writers and the next page. Both embedded
        relations join on chat AND workspace and retain their own row rules."""
        rows = self._rows(self.client.table('kalmex_chat_sessions').select(
            'writers:kalmex_requests!kalmex_requests_session_same_workspace('
            'id,live_part,live_text,live_at,state,live_attempt,live_generation),'
            'events:kalmex_request_events!kalmex_request_events_session_same_workspace('
            'seq,type,request_id,data,created_at)')
            .eq('user_id', self.workspace_id).eq('id', self.cid)
            .eq('writers.state', 'received').gt('events.seq', int(after))
            .order('seq', foreign_table='events').limit(EVENT_PAGE, foreign_table='events'))
        if not rows:
            raise RecordRefused('not_found', 'Conversation not found')
        return self._parts(rows[0]['writers']), self._events(rows[0]['events'])

    @staticmethod
    def _parts(rows):
        return [{'request_id': str(r['id']), 'part': r['live_part'], 'text': r.get('live_text') or '',
                 'at': r.get('live_at'), 'state': r.get('state'), 'attempt': r.get('live_attempt'),
                 'generation': r.get('live_generation')} for r in rows]

    def chat_rows(self, limit: int | None = None, *, after_seq: int = 0,
                  before_seq: int | None = None) -> list[dict]:
        """Read the chat's model-visible exchanges with their public answer shape."""
        from services.brain import model_feed
        try:
            with db_retry.repeatable():
                rows = answer_reads.needed(lambda: model_feed.chat_rows(
                    self.client, self.workspace_id, self.cid, limit, after_seq=after_seq, before_seq=before_seq))
        except Exception as exc:  # preserve the record's refusal vocabulary
            raise refusal(exc) from exc
        for row in rows:
            if (answer := row.get('answer')) is not None:
                row['answer'] = dict(answer, notes=kept_notes(answer.get('notes')))
        return rows

    def answer_of(self, request_id: str) -> dict | None:
        rows = self._rows(self.client.table('kalmex_request_answers').select('*').eq('user_id', self.workspace_id)
                          .eq('request_id', str(request_id)).limit(1))
        if not rows:
            return None
        from services.brain import request_reads
        return self._needed(lambda: request_reads.answers(self.client, self.workspace_id, rows))[0]

    def texts(self, request_ids: list[str]) -> dict:
        """{request_id: (message, answer text)} for events whose long text was left to its row."""
        if not request_ids:
            return {}
        ids = sorted({str(i) for i in request_ids})
        msgs = self._rows(self.client.table('kalmex_requests').select('id,message').eq('user_id', self.workspace_id)
                          .in_('id', ids))
        answers = self._rows(self.client.table('kalmex_request_answers').select('request_id,text')
                             .eq('user_id', self.workspace_id).in_('request_id', ids))
        out = {i: [None, None] for i in ids}
        for m in msgs:
            out[str(m['id'])][0] = m.get('message')
        for a in answers:
            out[str(a['request_id'])][1] = a.get('text')
        return {k: tuple(v) for k, v in out.items()}


def _call_json(call: dict | None) -> dict | None:
    """The trip's call as the database takes it: its id, its bound and the conversation model, nothing else (the month
    cap is the database's own)."""
    if not call:
        return None
    # A call with no amount is refused here, before the database; never coerced to 0
    usd = call.get('usd')
    if isinstance(usd, bool) or not isinstance(usd, (int, float, Decimal)) or not math.isfinite(float(usd)) \
            or not float(usd) > 0:
        raise ValueError('a call names a positive, finite amount (usd)')
    return {'call_id': str(call['call_id']), 'usd': float(usd), 'model': str(call.get('model') or '')}
