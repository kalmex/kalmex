"""S18 - B5, piece P5, fix round 1, kept by the rebuild from the design review (the K1,
trigger, C1, S1 and S2 tests of this file went with the objects they tested; their replacements are the acceptance
tests of test_b5_p5_link_db.py). The real database functions; no provider, no
model, no network. Lease tokens are never printed (planner_fakes.masked).
"""
from __future__ import annotations

import json
import uuid

import pytest

from db.tests.planner_fakes import masked
from db.tests.test_b4_fix1_db import lapse, row
from db.tests.test_b4_fix2_db import running_with, work_ledger
from db.tests.test_b4_fix4_db import money, set_budget
from db.tests.test_b4_planner_db import inputs, take  # noqa: F401
from db.tests.test_b5_p5_carried_db import _expire, _measure, amount_of, close_call, open_call, sweep_repairs
from db.tests.test_request_record import db, team  # noqa: F401


# ------------------------------------------------------------------ S3: the sweep's repairs, from the repaired state

def _repairs_of(got, wid):
    return [e for g in got for e in g.get('repairs') or [] if str(e['work_item_id']) == str(wid)]


@pytest.mark.parametrize('case', ['open closed at a lower row', 'settled repaired down', 'settled repaired up',
                                  'nothing to repair'])
def test_s3_the_sweep_names_what_the_repair_changed(team, case):
    """E: the sweep's `repairs` names every reservation whose figure the take or the repair changed, with the figures
    read from the repaired state (spent before and after, the reservations' settled sum), never the take's own
    figure. Probe n13 is the 'settled repaired down' case."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        set_budget(c, wid, 5)
        lid = str(uuid.uuid4())
        first = None if case in ('settled repaired down', 'open closed at a lower row', 'nothing to repair') \
            else {'input_estimate': 0.000001}
        open_call(c, t['ws'], wid, lease, lid, usage=first)
        amount = amount_of(c, lid)
        if case == 'open closed at a lower row':
            _measure(c, t['ws'], lid, round(amount * 0.4, 6))
        elif case in ('settled repaired down', 'settled repaired up'):
            _expire(c, lid)
            nxt = str(uuid.uuid4())
            open_call(c, t['ws'], wid, lease, nxt)            # closes the call at its expired figure
            close_call(c, t['ws'], wid, lease, nxt, False)
            _measure(c, t['ws'], lid, round(amount * (0.2 if case == 'settled repaired down' else 0.8), 6))
        else:
            close_call(c, t['ws'], wid, lease, lid, False)
        before = float(row(c, wid)['spent_usd'])
        lapse(c, wid)
        c.execute("update public.kalmex_jobs set status = 'working' where id = %s", (row(c, wid)['job_id'],))
        got = sweep_repairs(c, 1)
        mine = _repairs_of(got, wid)
        after = float(row(c, wid)['spent_usd'])
        assert after == pytest.approx(work_ledger(c, rid), abs=1e-6)
        if case == 'nothing to repair':
            assert mine == [], masked(mine)
            return
        assert len(mine) == 1, (case, masked(got))
        e = mine[0]
        changed = [r for r in money(c, wid) if str(r['id']) in {str(x) for x in e['reservation_ids']}]
        assert e['reservations'] == len(changed) == 1, masked(e)
        assert float(e['settled_usd']) == pytest.approx(sum(float(r['settled_usd']) for r in changed), abs=1e-6)
        assert float(e['spent_before']) == pytest.approx(before, abs=1e-6)
        assert float(e['spent_after']) == pytest.approx(after, abs=1e-6)


# ------------------------------------------------------------------ S6: the masker, every text form

def test_s6_masked_in_every_form_a_row_can_be_printed_in():
    """S6 (R7): the forms check 1 found leaking, each with a fresh token (never one masked before, so the key rules
    alone must catch it), then a token learned once by its key is masked by its value in a form with no key at all.
    Work item ids and generations are kept."""
    from db.tests import planner_fakes
    keep = str(uuid.uuid4())

    def leaks(make):
        tok = uuid.uuid4()
        value = make(tok)
        out = planner_fakes.masked(value)
        text = out.decode('latin-1') if isinstance(out, (bytes, bytearray)) else json.dumps(out, default=str)
        return str(tok) in text or str(tok).upper() in text
    forms = {
        'a tuple printed as text': lambda tok: f"row {('lease', tok)!r}",
        'an arrow': lambda tok: f'lease -> {tok}',
        'a sentence': lambda tok: f'the lease is {tok}',
        'a capital key': lambda tok: {'Lease': str(tok)},
        'a capital key in a text': lambda tok: f'LEASE_TOKEN={tok}',
        'a set of pairs': lambda tok: {('lease', str(tok))},
        'bytes': lambda tok: b'lease=' + str(tok).encode(),
        'a value between key and token': lambda tok: ('lease', 'x', tok),
        'a row printed as pairs': lambda tok: ('state', 'running', 'lease', tok, 'generation', 3),
        'a JSON text': lambda tok: json.dumps({'old_token': str(tok)}),
    }
    leaked = [name for name, make in forms.items() if leaks(make)]
    assert not leaked, ('the masker leaked a token in these forms', leaked)
    tok = uuid.uuid4()
    planner_fakes.masked({'lease': tok})
    later = planner_fakes.masked(['work', 'went on', str(tok), tok, {str(tok)}])
    assert str(tok) not in json.dumps(later, default=str), 'a token learned by its key leaked later by its value'
    kept = planner_fakes.masked([('work_item_id', keep), ('state', 'running', 'lease', uuid.uuid4(), 'generation', 3),
                                 {'Work_Item_Id': keep}])
    assert kept[0] == ('work_item_id', keep) and kept[1][-1] == 3 and kept[2] == {'Work_Item_Id': keep}, kept


# ------------------------------------------------------------------ N4 (check 2): 20 text forms of a fresh token

N4_FORMS = {
    'a compound key with a colon': lambda tok, w: f'planner_token: {tok}',
    'a compound key with =': lambda tok, w: f'worker_lease={tok}',
    'a compound key with spaces around =': lambda tok, w: f'old_lease = {tok}',
    'a quoted compound key in a printed dict': lambda tok, w: str({'my_token': str(tok)}),
    'a key and a space': lambda tok, w: f'token {tok}',
    'a sentence with was': lambda tok, w: f'the lease was {tok}',
    'words between the key and a colon': lambda tok, w: f'the token for this work: {tok}',
    "Postgres' Key (token)=(...)": lambda tok, w: f'duplicate key value violates unique constraint; Key (token)=({tok}) '
                                                  'already exists.',
    "Postgres' Failing row contains": lambda tok, w: f'new row violates check constraint; Failing row contains ({w}, '
                                                     f'{tok}, 3, running).',
    'a values list': lambda tok, w: f"insert into kalmex_private.leases (subject_id, token) values ('{w}', '{tok}')",
    "the uuid's raw bytes": lambda tok, w: tok.bytes,
    'a tuple printed as text': lambda tok, w: f"row {('lease', tok)!r}",
    'an arrow': lambda tok, w: f'lease -> {tok}',
    'a capital compound key': lambda tok, w: f'LEASE_TOKEN={tok}',
    'bytes with a key': lambda tok, w: b'lease=' + str(tok).encode(),
    'a JSON text': lambda tok, w: json.dumps({'old_token': str(tok)}),
    'a sentence with is': lambda tok, w: f'the lease is {tok}',
    'a capital dict key': lambda tok, w: {'Stop_Token': str(tok)},
    'a quoted key in a JSON-like text': lambda tok, w: f'"lease_token": "{tok}"',
    'an upper-case value': lambda tok, w: f'token={str(tok).upper()}',
    # S6's forms of check 1 (masked since fix round 1), kept in the same set
    'a set of pairs': lambda tok, w: {('lease', str(tok))},
    'a value between key and token': lambda tok, w: ('lease', 'x', tok),
    'a row printed as pairs': lambda tok, w: ('state', 'running', 'lease', tok, 'generation', 3),
    'a capital key': lambda tok, w: {'Lease': str(tok)},
    'a quoted compound key in a text': lambda tok, w: f"'my_token': '{tok}'",
}
# every text form check 2 names in its N4 (checks/verify-b5-p5-2/VERIFY.md; its probe folder was removed with its
# scratch tree, so its report is the source): the four compound keys and the seven that leaked
CHECK2_NAMED = ('a compound key with a colon', 'a compound key with =', 'a compound key with spaces around =',
                'a quoted compound key in a text', 'a key and a space', 'a sentence with was',
                'words between the key and a colon', "Postgres' Key (token)=(...)", "Postgres' Failing row contains",
                'a values list', "the uuid's raw bytes")


def _leaks(out, tok) -> bool:
    raw = out if isinstance(out, (bytes, bytearray)) else json.dumps(out, default=str).encode()
    return any(f in raw for f in (str(tok).encode(), str(tok).upper().encode(), tok.hex.encode(), tok.bytes))


def test_n4_every_text_form_of_a_fresh_token_is_masked():
    """N4 (check 2): the masker had been loosened for compound key names and 7 of 20 text forms leaked. Each form here
    carries a fresh token (never seen by the masker, so the key and row rules alone must catch it): 20 of 20 masked."""
    from db.tests import planner_fakes
    assert len(N4_FORMS) >= 20 and set(CHECK2_NAMED) <= set(N4_FORMS)
    leaked = []
    for name, make in N4_FORMS.items():
        tok, w = uuid.uuid4(), str(uuid.uuid4())
        if _leaks(planner_fakes.masked(make(tok, w)), tok):
            leaked.append(name)
    assert not leaked, ('the masker leaked a fresh token in these forms', leaked)


def test_n4_a_learned_token_is_masked_as_dashless_hex_and_as_raw_bytes():
    from db.tests import planner_fakes
    tok, keep = uuid.uuid4(), str(uuid.uuid4())
    planner_fakes.masked({'lease': tok})
    for later in (f'the hex {tok.hex} went on', b'before' + tok.bytes + b'after', f'id {keep} then {tok.hex.upper()}'):
        assert not _leaks(planner_fakes.masked(later), tok), later
    assert keep in json.dumps(planner_fakes.masked(f'id {keep} then {tok.hex}')), 'a work item id was masked'
