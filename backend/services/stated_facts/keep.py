"""One keep path, owned by code (S18.387 FACTS-SAVE).

Why it failed: whether a stated fact was kept depended on the model choosing to call remember. A miss was only
detected and the same model asked again; a refused remember was recorded nowhere; the line under the answer was the
model's own words ("send it again", "Kalmex does not keep it as a business fact"), which blamed the person or stated a
policy that did not exist.

The general feature: when the answer's keep field says yes and no fact was kept in the turn, the code makes the save
(`chat_keep`, on the request's own writer); every save or correction of a turn is a `fact.saved` note of the answer
that the screen draws as "Saved: ..." with an Undo; every refusal is a `tool.refused` note (tool, field, rule); and a
line that says Kalmex cannot keep something is chosen here by the rule that refused, from the words file, never
written by the model.

    describe(...)     the saved rows of a request as the note holds them (blocking)
    states(...)       what each saved line reads now: saved, undone or changed, and who may undo it (blocking)
    undo(...)         remove a new fact, or bring back the value a correction replaced (the store's own operations)
    rule_of / why_of  the refusal's rule, from the argument acceptor's refusal or the store's own note
"""
from __future__ import annotations

import asyncio
import logging

from services.stated_facts import provider, store

logger = logging.getLogger(__name__)

NOTE_SAVED = 'fact.saved'
NOTE_REFUSED = 'tool.refused'
# the rules a person can be told about, each with its line `chat.keep.<rule>` in the words file
RULES = ('quote', 'stated', 'not_asked', 'restated', 'incomplete', 'partial', 'store', 'not_in_chat', 'invalid')
ALL = (*store.REVIEW, 'undone')


def rule_of(kind: str) -> str:
    """The refusal rule of an argument the acceptor refused (its declared kind, `closed:stated`)."""
    tail = str(kind or '').rsplit(':', 1)[-1]
    return tail if tail in ('quote', 'stated') else 'invalid'


def why_of(note: str) -> str:
    """The rule of a save the store itself did not make, from the store's own note (the constants of the provider)."""
    note = str(note or '')
    if note == provider.NOT_ASKED:
        return 'not_asked'
    if note == provider.NO_QUOTE:
        return 'quote'
    if note == provider.NOT_IN_CHAT:
        return 'not_in_chat'
    if note.startswith('Not kept: the value repeats'):
        return 'restated'
    if note.startswith('Not kept: a fact needs'):
        return 'incomplete'
    if note.startswith('Not kept: the saved value also says'):
        return 'partial'
    return 'store'


def _viewer(client, workspace_id: str, person_id: str):
    return provider._viewer(client, str(workspace_id), str(person_id))


def _short(row: dict) -> str:
    return store.short_id(row)


def describe(client, workspace_id: str, person_id: str, short_id: str, request_id: str) -> dict | None:
    """The fact a save made in this request, as its saved line holds it: its id, its words, whether it is in force, and
    the value it replaced when it is a correction. None when the row cannot be read (no line is shown then)."""
    viewer = _viewer(client, workspace_id, person_id)
    rows = list(store.read(client, viewer, statuses=ALL))
    row = next((r for r in rows if _short(r) == short_id and str(r.get('source_turn_id')) == str(request_id)), None)
    if row is None:
        row = next((r for r in rows if _short(r) == short_id), None)
    return _described(row, rows) if row is not None else None


def saved_in(client, workspace_id: str, person_id: str, fact_id: str, request_id: str) -> dict | None:
    """The same words for a fact this message saved, by its full id. None for a fact of any other message."""
    rows = list(store.read(client, _viewer(client, workspace_id, person_id), statuses=ALL))
    row = store.index(rows).get(str(fact_id))
    return _described(row, rows) if row is not None and str(row.get('source_turn_id')) == str(request_id) else None


def _described(row: dict, rows: list[dict]) -> dict:
    by_id = store.index(rows)
    earlier = by_id.get(str(row.get('replaces_id'))) if row.get('replaces_id') else None
    out = {'id': str(row['id']), 'label': row.get('label'), 'value': row.get('value'),
           'in_force': row.get('status') == 'active'}
    if earlier is not None and not store._same_value(earlier.get('value'), row.get('value')):
        out['old'] = {'id': str(earlier['id']), 'label': earlier.get('label'), 'value': earlier.get('value'),
                      'valid_from': str(earlier.get('valid_from') or '')[:10] or None,
                      'valid_until': str(earlier.get('valid_until') or '')[:10] or None}
    return out


def _state(fact: dict, by_id: dict) -> str:
    """What the line of one saved fact reads now, from the store alone: saved while it is the value kept; undone when
    it is gone or when a correction's old value is back; changed when it was replaced by something else since."""
    row = by_id.get(str(fact.get('id')))
    if row is not None and row.get('status') == 'forgotten':
        return 'forgotten'
    if row is None or row.get('status') == 'undone':
        return 'undone'
    if row.get('status') in ('active', 'unconfirmed'):
        return 'saved'
    newer = by_id.get(str(row.get('replaced_by_id') or ''))
    old = fact.get('old')
    if old and newer is not None and str(newer.get('replaces_id')) == str(row['id']) and store._same_value(
            newer.get('value'), old.get('value')):
        return 'undone'
    return 'changed'


def states(client, workspace_id: str, person_id: str, facts: list[dict]) -> list[dict]:
    """For each fact of a `fact.saved` note: {id, state, may_undo}. `may_undo` is the store's own rule for changing
    that fact (the person who said it, or an owner or admin), so only they are offered the button."""
    from services.stated_facts.chat import _may_forget
    viewer = _viewer(client, workspace_id, person_id)
    rows = list(store.read(client, viewer, statuses=ALL))
    by_id = store.index(rows)
    out = []
    for fact in facts:
        state = _state(fact, by_id)
        row = by_id.get(str(fact.get('id')))
        out.append({'id': str(fact.get('id')), 'state': state,
                    'may_undo': state == 'saved' and row is not None and _may_forget(viewer, row, rows)})
    return out


async def undo(client, workspace_id: str, person_id: str, fact: dict) -> dict:
    """Undo one saved line. A new fact is retracted by the database (kalmex_fact_undo: its row stays as history with
    status undone; the person's message is not touched and no forget limit applies); a correction makes the value it
    replaced the one in force again, by the store's own correction (a new row: the history keeps the value that was
    undone and the undo). Twice is the same answer; a fact changed since is left as it is."""
    one = (await asyncio.to_thread(states, client, workspace_id, person_id, [fact]))[0]
    if one['state'] == 'undone':
        return {'state': 'undone', 'undone': True}
    if one['state'] in ('changed', 'forgotten'):
        return {'state': 'changed', 'undone': False, 'reason': 'changed'}
    if not one['may_undo']:
        return {'state': 'saved', 'undone': False, 'reason': 'not_theirs'}
    old = fact.get('old')
    try:
        if old:
            await asyncio.to_thread(lambda: client.rpc('kalmex_fact_correct', {
                'p_user': str(workspace_id), 'p_fact': str(fact['id']), 'p_value': str(old.get('value') or ''),
                'p_valid_from': old.get('valid_from'), 'p_valid_until': old.get('valid_until')}).execute())
        else:
            await asyncio.to_thread(lambda: client.rpc('kalmex_fact_undo', {
                'p_user': str(workspace_id), 'p_fact': str(fact['id'])}).execute())
    except Exception as exc:  # noqa: BLE001 - the type only: an error text could hold a stored text
        logger.warning('an undo of a saved fact failed (%s)', type(exc).__name__)
        # a second press that raced the first: the store says what it is now
        again = (await asyncio.to_thread(states, client, workspace_id, person_id, [fact]))[0]
        if again['state'] == 'undone':
            return {'state': 'undone', 'undone': True}
        return {'state': again['state'], 'undone': False, 'reason': 'failed'}
    return {'state': 'undone', 'undone': True}


# ------------------------------------------------------------------ the save made by code

MAX_FACTS = 5
