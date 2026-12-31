"""The events of a chat's one stream.

Two classes:

  durable events   rows of kalmex_request_events, written by the database functions of the record in
                   the same transaction as what they report. Every event states the whole new state of its object, never a
                   difference, so applying one twice changes nothing. Envelope: {seq, type, request_id, at, data}.
  frames           not stored: a text frame (the words of part ack or answer being written, at their offset), and the
                   control frames ready, again and keepalive.

The screen (frontend/src/hud/chat2/requestState.js) draws only from these: an answer only from answer.committed.
"""
from __future__ import annotations

from typing import Any

# every durable type, the database check lists the same
DURABLE = ('request.received', 'request.outcome', 'ack.committed', 'answer.committed', 'request.state',
           'work.created', 'work.planned', 'work.step', 'work.state', 'approval.opened', 'approval.decided',
           'receipt.recorded', 'output.added', 'form.answered', 'notice', 'plan.proposed', 'plan.decided',
           'lookup.done', 'request.charged', 'memory.hidden', 'action.opened', 'action.changed')
PARTS = ('ack', 'answer')


# ------------------------------------------------------------------ frames (never stored)

WRITERS = ('conversation', 'work')


def text_frame(request_id, part: str, at: int, text: str, by: str = 'conversation', attempt: int | None = None,
               generation: int | None = None) -> dict:
    """The words of `part` from character `at` on, and whose they are (`by`: the conversation before the outcome,
    the work while it runs). A frame of the conversation role carries its key (frames.schema.json): `attempt` (1 to
    3, the writer's call: first, retry or handover, the lookup's second call) and `generation` (the writer's lease
    generation, the database's); words of one key are contiguous from offset 0, and a newer key replaces an older one
    on the screen. A frame without a key is read by the screen as (0, 0)."""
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


def request_charged(*, open: int, recorded: bool = True, why: str | None = None, cost_usd=None, total_usd=None,
                    basis: str | None = None, charges: int | None = None, parts=(), models=()) -> dict:
    """The price mark of a reply, the registry's costs.charges `one` answer as it is
    (services/registry/look.py `charge`): recorded, the reply's own cost (its conversation part, only when settled),
    the whole request's settled cost, the basis, how many charges and how many still open, and the models with their
    parts; or `recorded: false, why: open` with how many are open while none is settled (never a 0)."""
    if not recorded:
        return {'recorded': False, 'why': str(why or 'open')[:32], 'open': int(open)}
    return {'recorded': True, **({'cost_usd': cost_usd} if cost_usd is not None else {}), 'total_usd': total_usd,
            'basis': basis, 'open': int(open), 'charges': int(charges or 0), 'parts': [dict(p) for p in parts or []],
            'models': [dict(m) for m in models or []]}
