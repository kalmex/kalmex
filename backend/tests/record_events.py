"""The durable events of a chat as the database's record functions write them, for the record in memory
(tests/memory_record.py) and the tests of the stream. The program itself only reads them (services/brain/events.py)."""
from __future__ import annotations

from datetime import datetime, timezone

from services.brain.events import *  # noqa: F403 - the types and the frames of the stream, under one name
from services.brain.events import DURABLE

# the system's note on a request, written only by its writer under its lease (kalmex_request_note): the price mark of the reply
NOTE_TYPES = ('request.charged',)
NOTE_BYTES = 8192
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


def answer_committed(*, kind: str, text: str, written_by: str, form=None, cannot=None,
                     notes=(), links=(), outputs=(), option: str = '', cost_usd=None, reply_to_seq: int) -> dict:
    return {'kind': kind, 'text': inline_text(text), 'text_chars': len(text), 'written_by': written_by,
            'form': form, 'cannot': cannot, 'notes': list(notes or []), 'links': list(links or []),
            'outputs': [dict(o) for o in outputs or []], 'option': option or '', 'cost_usd': cost_usd,
            'reply_to_seq': int(reply_to_seq)}


def request_state(*, state: str, failure: dict | None) -> dict:
    return {'state': state, 'failure': dict(failure) if failure else None}


def receipt_recorded(*, receipt_id, kind: str, action: str, summary: str, told: dict,
                     allowed_by, cost_usd=None) -> dict:
    return {'receipt_id': str(receipt_id), 'kind': kind, 'action': action, 'summary': summary[:500],
            'told': dict(told or {}), 'allowed_by': allowed_by, 'cost_usd': cost_usd}


def output_added(*, output_id, kind: str, title: str, result_id, revision_of=None) -> dict:
    return {'output_id': str(output_id), 'kind': kind,
            'title': title, 'result_id': str(result_id) if result_id else None,
            'revision_of': str(revision_of) if revision_of else None}


def form_answered(*, form_request_id, by_request_id) -> dict:
    return {'form_request_id': str(form_request_id), 'by_request_id': str(by_request_id)}
