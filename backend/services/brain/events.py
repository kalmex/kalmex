"""The events of the new flow's one stream (CONTRACT section 2.2): typed constructors, and nothing else builds one.

Two classes:

  durable events   rows of kalmex_request_events, written by the database functions of the record in
                   the same transaction as what they report; the tests' in-memory record (tests/memory_record.py) builds the same
                   data through the constructors below. Every event states the whole new state of its object, never a
                   difference, so applying one twice changes nothing. Envelope: {seq, type, request_id, at, data}.
  frames           not stored: a text frame (the words of part ack or answer being written, at their offset), and the
                   control frames ready, again and keepalive.

The screen (frontend/src/hud/chat2/requestState.js) draws only from these: an answer only from answer.committed.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

# every durable type, in the order of CONTRACT 2.2 (plan.* from 18.1 and 18.2); the database check lists the same
DURABLE = ('request.received', 'request.outcome', 'ack.committed', 'answer.committed', 'request.state',
           'work.created', 'work.planned', 'work.step', 'work.state', 'approval.opened', 'approval.decided',
           'receipt.recorded', 'output.added', 'form.answered', 'notice', 'plan.proposed', 'plan.decided',
           'lookup.done', 'request.charged', 'memory.hidden', 'action.opened', 'action.changed')
# the only durable types a writer outside the record functions may append (kalmex_request_event)
OPEN_TYPES = ('approval.opened', 'approval.decided', 'notice')
# the system's notes on a request, written only by its writer under its lease (kalmex_request_note, S18 -
# REGISTRY-SLICE-1): the slip record of a lookup and the price mark of the reply
NOTE_TYPES = ('lookup.done', 'request.charged')
NOTE_BYTES = 8192
PARTS = ('ack', 'answer')
INLINE_TEXT_BYTES = 16000     # a longer text is left to its row and filled in by the stream (as the database does)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def inline_text(text: str | None) -> str | None:
    """A text as an event carries it: whole when short, else None (the stream fills it from its row)."""
    if text is None:
        return None
    return text if len(text.encode('utf-8')) <= INLINE_TEXT_BYTES else None


def envelope(seq: int, type_: str, request_id: str | None, data: dict, at: str | None = None) -> dict:
    if type_ not in DURABLE:
        raise ValueError(f'not an event type: {type_}')
    if not isinstance(seq, int) or seq < 1:
        raise ValueError('an event has a seq of 1 or more')
    return {'seq': seq, 'type': type_, 'request_id': str(request_id) if request_id else None,
            'at': at or _now(), 'data': dict(data or {})}


# ------------------------------------------------------------------ durable event data

def request_received(*, author_id, message: str, origin: str, origin_ref, request_seq: int) -> dict:
    return {'author_id': str(author_id) if author_id else None, 'message': inline_text(message), 'origin': origin,
            'origin_ref': str(origin_ref) if origin_ref else None, 'request_seq': int(request_seq)}


def request_outcome(*, outcome: str, basis, routing: dict) -> dict:
    return {'outcome': outcome, 'basis': basis, 'routing': dict(routing or {})}


def ack_committed(*, text: str, reply_to_seq: int) -> dict:
    return {'text': text, 'reply_to_seq': int(reply_to_seq)}


def answer_committed(*, kind: str, text: str, written_by: str, work_item_id=None, form=None, control=None, cannot=None,
                     notes=(), links=(), outputs=(), option: str = '', cost_usd=None, reply_to_seq: int) -> dict:
    return {'kind': kind, 'text': inline_text(text), 'text_chars': len(text), 'written_by': written_by,
            'work_item_id': str(work_item_id) if work_item_id else None, 'form': form, 'control': control,
            'cannot': cannot, 'notes': list(notes or []), 'links': list(links or []),
            'outputs': [dict(o) for o in outputs or []], 'option': option or '', 'cost_usd': cost_usd,
            'reply_to_seq': int(reply_to_seq)}


def request_state(*, state: str, failure: dict | None) -> dict:
    return {'state': state, 'failure': dict(failure) if failure else None}


def work_created(*, work_item_id, kind: str, title: str, executor: str, budget_usd, item_number=None) -> dict:
    data = {'work_item_id': str(work_item_id), 'kind': kind, 'title': title, 'executor': executor,
            'budget_usd': budget_usd}
    if item_number is not None:                       # the item's stored number
        data['item_number'] = int(item_number)
    return data


def work_planned(*, work_item_id, steps: list[dict]) -> dict:
    return {'work_item_id': str(work_item_id),
            'steps': [{'id': s.get('id'), 'n': s['n'], 'title': s['title'], 'state': s['state']} for s in steps]}


def work_step(*, work_item_id, step: dict) -> dict:
    return {'work_item_id': str(work_item_id), 'step': {k: step.get(k) for k in
                                                        ('id', 'n', 'title', 'state', 'counts', 'summary')}}


def work_state(*, work_item_id, state: str, stopping: bool, reason_code, spent_usd, budget_usd, executor: str,
               waiting_on=None, started_at=None, finished_at=None) -> dict:
    return {'work_item_id': str(work_item_id), 'state': state, 'stopping': bool(stopping), 'reason_code': reason_code,
            'spent_usd': spent_usd, 'budget_usd': budget_usd, 'executor': executor, 'waiting_on': waiting_on,
            'started_at': started_at, 'finished_at': finished_at}


def receipt_recorded(*, receipt_id, work_item_id, step_id, kind: str, action: str, summary: str, told: dict,
                     allowed_by, cost_usd=None) -> dict:
    return {'receipt_id': str(receipt_id), 'work_item_id': str(work_item_id) if work_item_id else None,
            'step_id': str(step_id) if step_id else None, 'kind': kind, 'action': action, 'summary': summary[:500],
            'told': dict(told or {}), 'allowed_by': allowed_by, 'cost_usd': cost_usd}


def output_added(*, output_id, work_item_id, kind: str, title: str, result_id, revision_of=None) -> dict:
    return {'output_id': str(output_id), 'work_item_id': str(work_item_id) if work_item_id else None, 'kind': kind,
            'title': title, 'result_id': str(result_id) if result_id else None,
            'revision_of': str(revision_of) if revision_of else None}


def form_answered(*, form_request_id, by_request_id) -> dict:
    return {'form_request_id': str(form_request_id), 'by_request_id': str(by_request_id)}


def notice(*, code: str, data: dict | None = None) -> dict:
    return {'code': code, 'data': dict(data or {})}


# ------------------------------------------------------------------ frames (never stored)

WRITERS = ('conversation', 'work')


def text_frame(request_id, part: str, at: int, text: str, by: str = 'conversation', attempt: int | None = None,
               generation: int | None = None) -> dict:
    """The words of `part` from character `at` on, and whose they are (`by`: the conversation before the outcome,
    the work while it runs). A conversation frame of the B5 role carries its key (frames.schema.json): `attempt` (1 to
    3, the writer's call: first, retry or handover, the lookup's second call) and `generation` (the writer's lease
    generation, the database's); words of one key are contiguous from offset 0, and a newer key replaces an older one
    on the screen. A frame without a key is the B3 writer's (the screen reads it as (0, 0))."""
    if part not in PARTS:
        raise ValueError(f'not a text part: {part}')
    if by not in WRITERS:
        raise ValueError(f'not a writer: {by}')
    if at < 0:
        raise ValueError('a text frame starts at 0 or later')
    frame = {'type': 'text', 'request_id': str(request_id), 'part': part, 'by': by, 'at': int(at), 'text': text}
    if attempt is not None or generation is not None:
        if by != 'conversation':
            raise ValueError('only conversation words carry an attempt and a generation')
        _key(attempt, generation)
        frame['attempt'], frame['generation'] = int(attempt), int(generation)
    return frame


def _key(attempt, generation) -> None:
    for name, value, low, high in (('attempt', attempt, 1, 3), ('generation', generation, 1, None)):
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f'{name} is an integer')
        if value < low or (high is not None and value > high):
            raise ValueError(f'{name} out of range')


def drop_frame(request_id, part: str, *, attempt: int, generation: int) -> dict:
    """Words of `part` released under the key (generation, attempt) will not be the committed text: the screen removes
    them (and anything older) and ignores later frames of that key or older (frames.schema.json `drop`)."""
    if part not in PARTS:
        raise ValueError(f'not a text part: {part}')
    _key(attempt, generation)
    return {'type': 'drop', 'request_id': str(request_id), 'part': part, 'attempt': int(attempt),
            'generation': int(generation), 'drop': True}


def ready(after: int) -> dict:
    """First frame of every connection: the newest seq the server replays up to."""
    return {'type': 'ready', 'after': int(after)}


def again(after: int) -> dict:
    """Reconnect at once from `after`."""
    return {'type': 'again', 'after': int(after)}


def keepalive() -> dict:
    return {'type': 'keepalive'}


def is_durable(event: Any) -> bool:
    return isinstance(event, dict) and event.get('type') in DURABLE and isinstance(event.get('seq'), int)


def lookup_done(*, item: str, op: str, asked: dict | None = None, recorded: bool, why: str | None = None,
                refused: str | None = None, figures: dict | None = None) -> dict:
    """The slip record of one `look`: the item, the operation, the details the
    slip asked, whether anything was recorded (and why not), and the figures the result returned."""
    data = {'item': str(item or '')[:64], 'op': str(op or '')[:16], 'asked': dict(asked or {}),
            'recorded': bool(recorded), 'figures': dict(figures or {})}
    if why:
        data['why'] = str(why)[:32]
    if refused:
        data['refused'] = str(refused)[:64]
    return data


def request_charged(*, open: int, recorded: bool = True, why: str | None = None, cost_usd=None, total_usd=None,
                    basis: str | None = None, charges: int | None = None, parts=(), models=()) -> dict:
    """The price mark of a reply (chat design slice 1b), the registry's costs.charges `one` answer as it is
    (services/registry/look.py `charge`): recorded, the reply's own cost (its conversation part, only when settled),
    the whole request's settled cost, the basis, how many charges and how many still open, and the models with their
    parts; or `recorded: false, why: open` with how many are open while none is settled (never a 0)."""
    if not recorded:
        return {'recorded': False, 'why': str(why or 'open')[:32], 'open': int(open)}
    return {'recorded': True, **({'cost_usd': cost_usd} if cost_usd is not None else {}), 'total_usd': total_usd,
            'basis': basis, 'open': int(open), 'charges': int(charges or 0), 'parts': [dict(p) for p in parts or []],
            'models': [dict(m) for m in models or []]}
