"""The request record of the new flow (CONTRACT section 1): one record per request, one answer per request.

`DbRecord` writes only through the database functions of 20261114120000_request_record.sql (with the person's own
token in a request, the job's bound client in the worker): the database is where "one answer per request" holds, by
the answers table's key, its insert-only trigger and the unique answer event, under any number of writers, retries and
crashes. `MemoryRecord` (backend/tests/memory_record.py) keeps the same rules in memory, so backend tests run the new flow without a database: one
answer per request, the legal states of a request and a work item, the title rule, events in seq order with no gap
and at most one answer.committed and one ack.committed per request, and the turn mirror.

Every method takes and returns plain dicts, the shapes the database functions take and return.
"""
from __future__ import annotations

import contextlib
import json
import logging
import math
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from services.ai import catalog
from services import answer_reads, db_retry, saves

logger = logging.getLogger(__name__)

REQUEST_ARROWS = {'received': ('answered', 'working', 'failed'), 'working': ('done', 'stopped', 'failed')}
WORK_ARROWS = {
    'queued': ('planning', 'running', 'waiting_approval', 'waiting_info', 'stopped', 'failed'),
    'planning': ('running', 'waiting_approval', 'waiting_info', 'stopped', 'failed'),
    'running': ('waiting_approval', 'waiting_info', 'done', 'stopped', 'failed'),
    'waiting_approval': ('planning', 'running', 'stopped', 'failed'),
    'waiting_info': ('planning', 'running', 'stopped', 'failed'),
}
BUSY_RECEIVED = 4                 # requests of one chat waiting for their first words
# a replayed begin (kalmex_request_begin): a writer that saved since it took the request within this many seconds is
# alive; one taken less than WRITER_PENDING seconds ago that has not saved yet may still be starting
WRITER_ALIVE = 12.0
WRITER_PENDING = 3.0
DEFAULT_BUDGET = {'think': 0.30, 'quick': 0.50, 'long': 3.00}
LEASE_SECONDS = 30.0              # B4's lease_seconds: a writer's lease runs out after 30 s without a beat
STALE_SECONDS = 45.0              # begin's stale rule: no lease serves and nothing was saved for 45 s
WORK_LIMIT = 3                    # unfinished work items of one chat (O4): the fourth is refused (work_limit)
TRIP_USD_CAP = 5.0                # front_settings.trip_ceiling_usd: the most one begin trip reserves (P3A-DESIGN 3)
# front_settings.models: the models a trip may name (CONTRACT 18.33 K2: never free text). S18.367: the one list is
# services/ai/models.json; a model that can answer a chat by rule (catalog.chat_models) is named here, nothing is typed.
# Migration 20261217130000 writes the same list to the database and a test compares the two. Nothing ever picks a model
# by itself because it is in this list: only a person's choice (services/ai/selection) does.
FRONT_MODELS = catalog.chat_models()
FRONT_CALL_KEYS = frozenset({'call_id', 'usd', 'model'})
# B5-P3B-2: the six plain lines a tap's answer may say, built by the server (kalmex_front_tap's p_words)
TAP_WORD_KEYS = frozenset({'stopping', 'stopped', 'already_finished', 'steered', 'out_of_range', 'later'})
FORM_PURPOSES = ('confirm', 'pick_target', 'work_limit')
EVENT_PAGE = 500
REPLAY_LIMIT = 200                # a reload replays at most the newest 200 events (CONTRACT 2.4 point 4)


@dataclass(frozen=True)
class Access:
    """The fresh access check of one person on one chat, read with the person's own token on
    every request (never skipped, never kept on its own)."""
    workspace_id: str
    chat_id: str
    person_id: str | None
    readable: bool
    author: bool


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
# docs/evidence/b3/DELIVERY-DESIGN.md (fix round 4). Every way a call to the record can end, as one table: a row is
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
    # B5-P3B-2, CONTRACT 18.40, 18.49 O4: the ledger says it cannot count this call: final, with its own plain line
    # (the route's 503 usage_unavailable), never retried under the same id and never the month-budget words
    ('the ledger cannot count the call', lambda code, hint, exc: hint == 'usage_unavailable', 'usage_unavailable'),
    ('the chat has 4 requests waiting (busy)', _sqlstate('53400'), 'busy'),
    ('a second answer or outcome', lambda code, hint, exc: code == '23505' and hint == 'one answer', 'one_answer'),
    ('another message under this id', _sqlstate('23505'), 'conflict'),
    ('the work model was refused', lambda code, hint, exc: code == '42501' and hint == 'model', 'model_not_allowed'),
    ('another business, another person, or no such row', _sqlstate('42501'), 'not_found'),
    # CONTRACT 18.48 L1, 18.49 O4: the trip's reservation was not confirmed (an unknown answer of the ledger): the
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


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _receipt_for_stream(entry: dict) -> dict:
    """Carry the recorded reason into the event's existing public outcome object."""
    detail = entry.get('detail') or {}
    said = entry.get('told') or {'state': entry.get('status'), 'outcome': detail.get('outcome')}
    if detail.get('reason_code'):
        said = {**said, 'reason_code': detail['reason_code']}
    return {**entry, 'told': said}


def _jsonable(value):
    return json.loads(json.dumps(value, default=lambda o: float(o) if isinstance(o, Decimal) else str(o)))


TITLE_MAX = 80


def title_of(message: str) -> str:
    """A work item's title from the person's own message (the adapter of B3, until the planner writes titles): its
    first 80 characters cut at a word, on one line; never the task text, never cut mid-word."""
    title = ' '.join(str(message or '').split())
    if len(title) > TITLE_MAX:
        cut = title[:TITLE_MAX + 1]
        space = cut.rfind(' ')
        title = (cut[:space] if space >= 3 else title[:TITLE_MAX]).rstrip(' ,.;:-')
    if len(title) >= 3:
        return title
    from services.brain.words import words
    return words('work.record.background_title')


def valid_title(title) -> bool:
    return isinstance(title, str) and 3 <= len(title) <= TITLE_MAX and '\n' not in title and title == title.strip()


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

# The previous stop writer put the engine meter in these system-authored sentences.
# Keep the rest of the answer and let the request's ledger charge supply its price.
_LEGACY_STOP_PRICE = re.compile(r' (?:Planning cost|The work cost) (?:[0-9]+\.[0-9]{2}|#+\.#+) USD\.')
_LEGACY_SWEEP_PRICE = re.compile(r' Nothing was charged(?: beyond planning)?\.')


OWN_LINES = 'own_lines'    # the answer note: the [start, end] spans of Kalmex's own lines in its text


def own_spans(notes) -> list:
    """The spans of Kalmex's own lines in an answer's text (its OWN_LINES note): [[start, end], ...], in order. Every
    writer of an answer that adds a line of Kalmex's beside a model's words marks it here (conversation._own_marks,
    engine._answer; S18 - FIX-ANSWER-RULE-CONFIRM)."""
    got = next((n[OWN_LINES] for n in notes or () if isinstance(n, dict) and isinstance(n.get(OWN_LINES), list)), [])
    return [[int(a), int(b)] for a, b in (x for x in got if isinstance(x, (list, tuple)) and len(x) == 2) if 0 <= a < b]


def asked_confirm(notes) -> bool:
    """The answer asked the person to confirm a held change of a saved style (its style_confirm note,
    stated_facts.provider.CONFIRM_KEY): the message of its request lends its words to the confirming remember."""
    from services.stated_facts.provider import CONFIRM_KEY
    return any(isinstance(n, dict) and n.get(CONFIRM_KEY) for n in notes or ())


KEPT_WHOLE = frozenset({'mail.list', 'mail.draft'})


def kept_notes(notes) -> list:
    """The notes of an answer a later turn of the chat reads back (both records' chat_rows, one rule): where its lines
    came from and which of them quote outside text (truth/origins.py) and the id of a still open question. S18 -
    GMAIL-ANSWER-SCOPE round 3: the database record had kept every note out of the history, so the history and the
    check never saw them there, while the record in memory gave them all. The mails and the drafts an answer showed come back too:
    "open the second one" and "what is the last one" point at them, and without them a small model guessed (27 Dec 2026)."""
    from services.agent.evidence.origins import ORIGINS, QUOTED
    return [dict(n) for n in notes or () if isinstance(n, dict) and (
            n.keys() & {ORIGINS, QUOTED, 'open_ask', 'open_confirmations', 'style_confirm', 'forget_confirm'}
            or n.get('key') in KEPT_WHOLE
            or n.get('key') == 'open' and n.get('url') and not n.get('now'))]


def draft_note(notes) -> dict | None:
    """The draft note of an answer's notes (services/brain/commitments.py `note`), or None."""
    return next((dict(n['draft']) for n in notes or () if isinstance(n, dict) and isinstance(n.get('draft'), dict)), None)


def _public_work_answer(answer: dict) -> dict:
    if answer.get('written_by') != 'work':
        return answer
    public = {key: value for key, value in answer.items() if key != 'cost_usd'}
    notes = answer.get('notes') or []
    for note in notes:
        if not isinstance(note, dict) or note.get('source') == 'settled_ledger':
            continue
        code = note.get('key', '')
        if not isinstance(code, str) or not code.startswith('work.answer.'):
            continue
        text = public.get('text') or ''
        if answer.get('kind') == 'stopped' and 'hours' in note and 'usd' in note:
            public['text'] = _LEGACY_STOP_PRICE.sub('', text)
            public['notes'] = [{k: v for k, v in n.items() if k != 'usd'} if n is note else n for n in notes]
        elif code in ('work.answer.start_lost', 'work.answer.planning_stopped') and answer.get('kind') == 'failed':
            public['text'] = _LEGACY_SWEEP_PRICE.sub('', text)
    return public


class ReceiptConflict(RuntimeError):
    """The log kept an earlier entry of this act instead of the one just written: `row` is that entry."""

    def __init__(self, row: dict):
        super().__init__('Action receipt was not confirmed')
        self.row = row


class DbRecord:
    """The record through the database functions. `client`: the person's own client in a request (the row rules and
    the function guards decide), or the job's client bound to its business in the worker."""

    def __init__(self, client, workspace_id: str, conversation_id: str):
        self.client, self.workspace_id, self.cid = client, str(workspace_id), str(conversation_id)

    def _rpc(self, fn: str, *, repeat: bool = True, **params):
        # every write of the record names its own ids and answers its first result again (see FAULTS above): the one rule
        # for a slow database (services/db_retry.py) may ask it again after a lost answer. `repeat=False`: a write that
        # names no id of its own (a person's note to the work: asked again it would be stored twice) is asked once
        try:
            with db_retry.repeatable() if repeat else contextlib.nullcontext():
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
                         p_outcome=outcome, p_lease=lease, p_dropped=None) or {}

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
        """The words being written, by the conversation (before the outcome) or the work (while it runs); words of a
        part already committed are not kept (saved: false). The conversation's writer names its lease (P3A-DESIGN 5)
        and the attempt; the generation is the lease's, set by the database."""
        params = dict(p_user=self.workspace_id, p_request=str(request_id), p_part=part, p_text=text, p_by=by)
        if lease is not None or attempt is not None:
            params.update(p_lease=lease, p_attempt=attempt)
        return self._rpc('kalmex_request_live', **params) or {}

    # ---- the conversation role's writer (B5, P3A-DESIGN 3 and 5)
    def front_begin(self, request_id: str, message: str, origin: str = 'person', origin_ref: str | None = None, *,
                    call: dict | None = None, holder: str | None = None, ledger=None, person: str | None = None,
                    ) -> dict:
        """The one begin trip: the begin, the role's lease and the first call's month reservation in one transaction
        (kalmex_front_begin). A work function (service_key_allowlist.WORK_FUNCTIONS, CONTRACT 18.33 K2): the person's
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
        """The role's lease beat (kalmex_front_beat): its own lease table, never B4's."""
        return self._rpc('kalmex_front_beat', p_user=self.workspace_id, p_request=str(request_id), p_lease=lease) or {}

    def release_writer(self, request_id: str, lease: str) -> dict:
        return self._rpc('kalmex_front_beat', p_user=self.workspace_id, p_request=str(request_id), p_lease=lease,
                         p_end=True) or {}

    def routing_add(self, request_id: str, value: dict) -> dict:
        return self._rpc('kalmex_request_routing_add', p_user=self.workspace_id, p_request=str(request_id),
                         p_routing=value) or {}

    def timing_add(self, request_id: str, value: dict) -> dict:
        return self._rpc('kalmex_request_timing_add', p_user=self.workspace_id, p_request=str(request_id),
                         p_timing=value) or {}

    def event(self, request_id: str | None, type_: str, data: dict) -> dict:
        # an id per event, made here by the caller: asked again after a lost answer it is stored once
        return self._rpc('kalmex_request_event_v2', p_user=self.workspace_id, p_conversation=self.cid,
                         p_request=request_id, p_type=type_, p_data=data, p_event_id=str(uuid.uuid4())) or {}

    def note(self, request_id: str, lease: str, type_: str, data: dict) -> dict:
        """A system note on a request, by its writer under its lease (kalmex_request_note, S18 - REGISTRY-SLICE-1): the
        slip record of a lookup (`lookup.done`) or the reply's price mark (`request.charged`)."""
        # an id per note, made here by the caller: asked again after a lost answer it is stored once
        return self._rpc('kalmex_request_note_v2', p_user=self.workspace_id, p_request=str(request_id), p_lease=lease,
                         p_type=type_, p_data=data, p_event_id=str(uuid.uuid4())) or {}

    def receipt(self, request_id: str, key: str, entry: dict, *, work_item_id=None, step_id=None, job_id=None,
                approval_id=None) -> dict:
        row = self._rpc('kalmex_request_receipt_record', p_user=self.workspace_id, p_conversation=self.cid,
                         p_request=str(request_id), p_work_item=work_item_id, p_step=step_id, p_job=job_id,
                         p_approval=approval_id, p_key=key[:200], p_entry=_receipt_for_stream(entry)) or {}
        # An upsert can return an earlier terminal row instead of accepting this transition.
        detail = entry.get('detail') or {}
        if work_item_id and detail.get('tool') and detail.get('outcome'):
            saved = row.get('detail') or {}
            if (row.get('request_id') != str(request_id) or row.get('work_item_id') != str(work_item_id)
                    or row.get('outcome_key') != key[:200] or row.get('status') != entry['status']
                    or row.get('kind') != entry['kind'] or saved.get('tool') != detail['tool']
                    or saved.get('outcome') != detail['outcome']):
                raise ReceiptConflict(row)
        return row

    def output_add(self, request_id: str, output: dict) -> dict:
        """An output under a request (kalmex_request_output_put, S18 - WORK-HANDOFF-S1-FIX: nothing is added to a
        request whose work was asked to stop, 55000 hint stopped; the old kalmex_request_output_add is dropped by the
        contract release)."""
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
        """The one reader of the chat's events: each as stored, or with its correction's data when it has one
        (services/brain/corrections.py; the original stays stored, never shown)."""
        rows = self._rows(self.client.table('kalmex_request_events')
                          .select('seq,type,request_id,data,created_at').eq('user_id', self.workspace_id)
                          .eq('conversation_id', self.cid).gt('seq', int(after)).order('seq').limit(limit))
        return self._events(rows)

    def _events(self, rows):
        from services.brain import corrections, request_reads
        events = [{'seq': int(r['seq']), 'type': r['type'], 'request_id': r.get('request_id'),
                   'at': str(r.get('created_at') or ''),
                   'data': _public_work_answer(r['data'] or {}) if r['type'] == 'answer.committed' else r['data'] or {}}
                  for r in rows]
        events = self._needed(lambda: request_reads.events(self.client, self.workspace_id, events))
        if any(e['type'] in corrections.CORRECTED_TYPES for e in events):
            events = corrections.apply(events, self.corrections(events[0]['seq'], events[-1]['seq']))
        from services.brain.search_proof import display
        return [display(event) for event in events]

    def corrections(self, first: int | None = None, last: int | None = None) -> dict[int, dict]:
        """The corrections of this chat's events (kalmex_request_event_corrections), read with the caller's token:
        {event seq: {'type', 'data'}}, the newest correction of an event winning; `first`, `last`: only events in
        that range of seq."""
        query = (self.client.table('kalmex_request_event_corrections').select('event_seq,event_type,data,created_at')
                 .eq('user_id', self.workspace_id).eq('conversation_id', self.cid))
        if first is not None:
            query = query.gte('event_seq', int(first))
        if last is not None:
            query = query.lte('event_seq', int(last))
        rows = self._rows(query.order('created_at').limit(EVENT_PAGE))
        return {int(r['event_seq']): {'type': r['event_type'], 'data': r.get('data') or {}} for r in rows}

    def live_parts(self, every_open: bool = False) -> list[dict]:
        """The words being written right now, of every request of the chat that has some (`every_open`: every open
        request of the chat with its state, `part` None where nothing is saved: the stream's one read per poll)."""
        query = (self.client.table('kalmex_requests')
                 .select('id,live_part,live_text,live_at,state,live_attempt,live_generation')
                 .eq('user_id', self.workspace_id).eq('conversation_id', self.cid).in_('state', ['received', 'working']))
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
            .in_('writers.state', ['received', 'working']).gt('events.seq', int(after))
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
                notes = answer.get('notes')
                row['answer'] = dict(_public_work_answer(answer), notes=kept_notes(notes), draft=draft_note(notes),
                                     own_lines=own_spans(notes), asked_confirm=asked_confirm(notes))
        return rows

    def chat_context(self) -> dict:
        from services.brain.chat_context import read

        return answer_reads.needed(lambda: read(self.client, self.workspace_id, self.cid))

    def summary_write(self, op: str, ticket: str, data: dict) -> bool:
        return self._rpc('kalmex_chat_summary_write', repeat=False, p_user=self.workspace_id,
                         p_chat=self.cid, p_op=op, p_ticket=ticket, p_data=data) is True

    def answer_of(self, request_id: str) -> dict | None:
        rows = self._rows(self.client.table('kalmex_request_answers').select('*').eq('user_id', self.workspace_id)
                          .eq('request_id', str(request_id)).limit(1))
        if not rows:
            return None
        from services.brain import request_reads
        return _public_work_answer(self._needed(
            lambda: request_reads.answers(self.client, self.workspace_id, rows))[0])

    def open_requests(self) -> int:
        rows = self._rows(self.client.table('kalmex_requests').select('id').eq('user_id', self.workspace_id)
                          .eq('conversation_id', self.cid).in_('state', ['received', 'working']).limit(1))
        return len(rows)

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

    # ---- P3b
    def access(self, person: str | None) -> Access:
        """The fresh access check, by the chat's own rule (kalmex_private.require_chat_access, 'read'): the chat
        is the person's or shared, applied here on the row read, so it holds also for a server client whose row rules
        do not narrow the read; membership of the business is the person's token's row rule."""
        if not person:
            return Access(self.workspace_id, self.cid, None, False, False)
        rows = self._rows(self.client.table('kalmex_chat_directory').select('id,author_id,shared_at')
                          .eq('user_id', self.workspace_id).eq('id', self.cid).limit(1))
        row = rows[0] if rows else None
        # membership: with the person's own token (every route) the directory's row rules show only the businesses
        # the signed-in person belongs to; the author-or-shared rule is applied here for every client
        readable = bool(row and (str(row.get('author_id') or '') == str(person) or row.get('shared_at') is not None))
        return Access(self.workspace_id, self.cid, str(person) if person else None, readable,
                      readable and str(row.get('author_id') or '') == str(person))


def _call_json(call: dict | None) -> dict | None:
    """The trip's call as the database takes it: its id, its bound and the conversation model, nothing else (the month
    cap is the database's own, CONTRACT 18.33 K2)."""
    if not call:
        return None
    # CONTRACT 18.48 N2: a call with no amount is refused here, before the database; never coerced to 0
    usd = call.get('usd')
    if isinstance(usd, bool) or not isinstance(usd, (int, float, Decimal)) or not math.isfinite(float(usd)) \
            or not float(usd) > 0:
        raise ValueError('a call names a positive, finite amount (usd)')
    return {'call_id': str(call['call_id']), 'usd': float(usd), 'model': str(call.get('model') or '')}


# ------------------------------------------------------------------ in memory (tests): the same rules
