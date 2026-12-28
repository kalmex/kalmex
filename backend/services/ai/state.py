"""The one state of a business's AI, read by every screen (ANY-PROVIDER, S10.33, part E3).

works | no_key | key_rejected | no_credit | not_tried. It is worked out from facts the server already holds, never by a paid
call: the names of the provider keys held (never a value), the catalogue's `tried` switch (rule 4: proven before
offered) and the last failure kind the router recorded per provider (`failures`: provider -> 'rejected' | 'no_credit').

A business with two providers is `works` while one of them can answer; it is `no_credit` or `key_rejected` only when
every held provider is in that state (a key that works is never hidden by one that does not). A key of a provider the
catalogue has not proven yet is `not_tried`, said plainly, never "no model can answer"."""
from __future__ import annotations

from collections.abc import Mapping, Set

from . import catalog, router

STATES = ('works', 'no_key', 'key_rejected', 'no_credit', 'not_tried')
FAILURES = ('rejected', 'no_credit')


def business_state(key_names: Set[str], failures: Mapping[str, str] | None = None, *, local_passed: bool = False,
                   cat: catalog.Catalogue | None = None) -> dict:
    cat = cat or catalog.default()
    failures = {p: f for p, f in (failures or {}).items() if f in FAILURES}
    held = [p for p, name in router.KEY_NAMES.items() if name in key_names]
    if not held and not local_passed:
        return {'state': 'no_key', 'providers': []}
    rows = []
    for provider in held:
        failed = failures.get(provider)
        tried = bool(cat.tried('conversation', provider))
        rows.append({'provider': provider, 'state': {'rejected': 'key_rejected', 'no_credit': 'no_credit'}.get(
            failed, 'works' if tried else 'not_tried')})
    if local_passed:
        rows.append({'provider': 'local', 'state': 'works'})
    states = {row['state'] for row in rows}
    for wanted in ('works', 'not_tried', 'no_credit', 'key_rejected'):       # the best state among the providers wins
        if wanted in states:
            return {'state': wanted, 'providers': rows}
    return {'state': 'no_key', 'providers': rows}
