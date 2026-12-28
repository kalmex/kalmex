"""Record explicit fact answers before their values are given to the model."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

_collecting = ContextVar('stated_fact_inputs', default=None)


@contextmanager
def collect(kind):
    """asyncio.to_thread copies the context. Each lookup has its own set, even on timeout."""
    ids = set()
    token = _collecting.set((kind, ids))
    try:
        yield ids
    finally:
        _collecting.reset(token)


def include(kind, rows):
    active = _collecting.get()
    if active and active[0] == kind:
        active[1].update(str(row['id']) for row in rows if row.get('id'))


def lookup_words(row):
    """Project just the displayed lookup rows, after scope, timing and limit."""
    from services.registry.reads import _fact_words
    include('lookup', (row,))
    return _fact_words(row)


def copies(client, workspace_id, ids):
    """Count only durable completed actions attributed to this caller."""
    result = client.rpc('kalmex_fact_copy_counts', {
        'p_user': workspace_id, 'p_facts': ids,
    }).execute().data
    return {key: int(result[key]) for key in ('sent', 'saved')}


def record(client, workspace_id: str, reader_id: str | None, fact_ids) -> set[str]:
    """Return the ids still visible to the person who owns this request or turn."""
    ids = sorted({str(fact_id) for fact_id in fact_ids if fact_id})
    if not ids or not reader_id:
        return set()
    result = client.rpc('kalmex_fact_trail', {
        'p_user': workspace_id, 'p_reader': reader_id, 'p_facts': ids,
    }).execute().data
    return set(result) & set(ids) if isinstance(result, list) else set()
