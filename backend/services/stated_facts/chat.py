"""Forgetting a fact in the chat: who may, and the note of an answer that asked first."""
from __future__ import annotations


def _may_forget(viewer, row: dict, rows: list[dict]) -> bool:
    """The store's own rule (kalmex_private.fact_may_change), for the question only: the database decides again when
    the forget runs. Personal: only the person. Business: owners and admins, or the member who stated every value."""
    if row.get('scope') == 'personal':
        return str(row.get('person_id')) == str(viewer.person_id)
    if viewer.manager:
        return True
    return not any(r.get('scope') == 'business' and r.get('subject') == row.get('subject')
                   and str(r.get('stated_by')) != str(viewer.person_id) for r in rows)
