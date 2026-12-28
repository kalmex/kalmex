"""S18.387 FACTS-SAVE: a stated fact is kept by Kalmex's code, with a Saved line and Undo.

Offline, the scripted model (no provider, 0 USD). This proves the plumbing and the code paths: a scripted model is not a
proof that a real model behaves (the real run is checks/facts-save/real_cases.py, run by the orchestrator).
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from services.stated_facts import terms
from tests.b5_fakes import text

WS = 'ws-facts'
ME, OTHER = 'person-1', 'p-other'
HAIKU, SONNET = 'claude-haiku-5-5', 'claude-sonnet-5-5'     # forced tool choice: yes / no (models.json)


class Query:
    def __init__(self, data):
        self.data = data

    def execute(self):
        return SimpleNamespace(data=self.data)

    def __getattr__(self, name):
        return lambda *a, **k: self


class Store:
    """The fact store as the database keeps it, for the one writer path of the code (kalmex_fact_remember_v2, the reader,
    the trail, the correction): same subject in force is replaced, history stays."""

    def __init__(self, person=ME, role='owner'):
        self.rows: list[dict] = []
        self.calls: list = []
        self.person, self.role = person, role
        self.forgotten: list = []

    def table(self, name):
        return Query([])

    def _new(self, scope, subject, label, value, quote, turn, replaces=None, kind='chat', **kw):
        row = {'id': str(uuid.uuid4()), 'user_id': WS, 'scope': scope, 'person_id': self.person if scope == 'personal' else None,
               'shared': False, 'subject': subject, 'label': label, 'value': value, 'category': kw.get('category', 'other'),
               'valid_from': kw.get('valid_from'), 'valid_until': kw.get('valid_until'), 'status': 'active',
               'unconfirmed_reason': None, 'stated_by': self.person, 'stated_by_name': 'Owner', 'stated_by_role': self.role,
               'stated_at': f'2026-12-20T10:{len(self.rows):02d}:00', 'source_quote': quote, 'source_turn_id': turn,
               'source_kind': kind, 'replaces_id': None, 'replaced_by_id': None}
        old = next((r for r in self.rows if r['status'] == 'active' and r['scope'] == scope
                    and r['person_id'] == row['person_id'] and (r['id'] == replaces or r['subject'] == subject)), None)
        if old:
            old['status'] = 'replaced'
            old['replaced_by_id'] = row['id']
            row['replaces_id'] = old['id']
        self.rows.append(row)
        return row

    def rpc(self, fn, params):
        if fn == 'kalmex_fact_read_v3':
            ok = params.get('p_statuses') or ['active', 'unconfirmed']
            ids = params.get('p_ids')
            return Query([dict(r, user_id=params['p_user']) for r in self.rows if r['status'] in ok and (ids is None or r['id'] in ids)])
        self.calls.append((fn, params))
        if fn == 'kalmex_fact_remember_v2':
            out = []
            for f in params['p_facts']:
                row = self._new(f['scope'], f['subject'], f['label'], f['value'], f['quote'], params['p_turn'],
                                replaces=f.get('replaces') or None, category=f.get('category', 'other'))
                out.append({'id': row['id'], 'status': row['status']})
            return Query(out)
        if fn == 'kalmex_fact_trail':
            return Query(params['p_facts'])
        if fn == 'kalmex_fact_undo':
            row = next((r for r in self.rows if r['id'] == params['p_fact']), None)
            if row is None or (row['scope'] == 'personal' and row['person_id'] != self.person) or (
                    row['scope'] == 'business' and self.role == 'member' and row['stated_by'] != self.person):
                raise RuntimeError('fact_not_found')
            if row['status'] not in ('active', 'unconfirmed', 'undone'):
                raise RuntimeError('fact_not_in_force')
            row['status'] = 'undone'
            return Query({'id': row['id'], 'status': 'undone'})
        if fn == 'kalmex_fact_correct':
            old = next(r for r in self.rows if r['id'] == params['p_fact'])
            if old['status'] != 'active':
                raise RuntimeError('fact_not_in_force')
            row = self._new(old['scope'], old['subject'], old['label'], params['p_value'], 'Corrected in the Facts window: '
                            + params['p_value'], None, replaces=old['id'], kind='screen', valid_from=params.get('p_valid_from'),
                            valid_until=params.get('p_valid_until'))
            return Query(row['id'])
        return Query(None)


def extraction(call):
    """A call of the code's own: not streamed, the remember tool only."""
    return not call['stream'] and call['tools'] == ['remember']


def say(keep_field, words='Got it.'):
    return text(f'[[keep:{keep_field}]] {words}')


def fact_args(label, value, quote, scope='business', **kw):
    return dict(fact=f'{label} {value}', label=label, value=value, quote=quote, scope=scope, **kw)


def scripted(first, extra=None):
    """The chat call says `first`; the code's own call (if any) says `extra(call)`; nothing else is called."""
    def script(call):
        if extraction(call):
            return extra(call) if extra else [text('no tool')]
        return first
    return script


# ------------------------------------------------------------------ acceptance 1: a model that never calls remember


# ------------------------------------------------------------------ acceptance 2: a model entry that cannot be forced


# ------------------------------------------------------------------ acceptance 3: typing errors and a real contradiction


@pytest.mark.parametrize('typed,quoted,ok', [
    ('delivery takes 5 days', 'delivery takes 5 days', True), ('dalivery takes 5 days', 'delivery takes 5 days', True),
    ('delivery takes 5 days', 'delivery takes 6 days', False), ('price is 45 ILS', 'price is 45 USD', False),
    ('price is 45 ILS', 'price is 45 ILS', True), ('3D models', '3E prints', False), ('cat', 'cut', False)])
def test_own_spelling_is_a_typing_error_never_another_number_or_unit(typed, quoted, ok):
    got = terms.own_spelling(quoted, typed)
    assert (got is not None) == ok and (not ok or got in typed)


# ------------------------------------------------------------------ acceptance 4: only a refusal speaks


# ------------------------------------------------------------------ hard cases


# ------------------------------------------------------------------ acceptance 5: Undo


# ------------------------------------------------------------------ remark 88: a fact not kept is traceable from the log
