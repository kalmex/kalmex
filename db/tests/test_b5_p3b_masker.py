"""S18 - B5-P3B-1, F4 of CONTRACT 18.57: the journey masker (planner_fakes.masked) hides a lease or stop token in
every form a check's detail can print it, the FIRST time it is seen (fresh, before any key taught it), not only once
learned. The 12 forms of the check (verify-b5-p5-3 F4: the 7 that held and the 5 that leaked) plus the compound key
names of N4. No database: the masker is pure."""
from __future__ import annotations

import json
import uuid

import pytest

from db.tests import planner_fakes
from db.tests.planner_fakes import masked


def _forms(tok: str):
    u = uuid.UUID(tok)
    return {
        # held before F4 (they must keep holding)
        'tab': f'lease\t{tok}',
        'no space after colon': f'lease:{tok}',
        'url query': f'https://x.example/rpc?lease={tok}&n=1',
        'two-word key': f'the lease token: {tok}',
        'newline': f'lease =\n{tok}',
        'compact json': json.dumps({'lease': tok}, separators=(',', ':')),
        'sql named notation': f'select f(p_user => 1, p_lease => \'{tok}\')',
        # leaked before F4
        'dict key p_lease': {'p_lease': tok},
        'dict key old_lease (text)': {'old_lease': tok},
        'dict key old_lease (uuid)': {'old_lease': u},
        'name and value record': [{'name': 'lease', 'value': tok}],
        'sql positional literals': f"select public.kalmex_work_update('{uuid.uuid4()}', '{uuid.uuid4()}', '{tok}', '{{}}')",
        'braces': f'lease={{{tok}}}',
        'url-encoded': f'q=lease%3D{tok}',
        # N4's compound names
        'planner_token': f'planner_token: {tok}',
        'worker_lease': f'worker_lease={tok}',
    }


@pytest.mark.parametrize('form', list(_forms(str(uuid.uuid4()))))
def test_f4_a_fresh_token_never_prints(form):
    """Every form with a token never seen before: the token is gone from the masked detail, in any spelling."""
    planner_fakes._SEEN.clear()
    tok = str(uuid.uuid4())
    out = json.dumps(masked(_forms(tok)[form]), default=str)
    for spelling in (tok, tok.replace('-', ''), tok.upper()):
        assert spelling not in out, (form, out)


def test_f4_ids_are_kept_where_no_key_names_them():
    """A work item id printed under its own name stays readable (never masked by its shape alone)."""
    planner_fakes._SEEN.clear()
    wid = str(uuid.uuid4())
    assert masked({'work_item_id': wid}) == {'work_item_id': wid}
    assert masked(f'work_item_id: {wid}') == f'work_item_id: {wid}'
