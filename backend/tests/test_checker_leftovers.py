"""S18 - CHECKER-LEFTOVERS: two faults of the old answer checker that the rebuilt checker did not
reach, on the real code, no database, no network, no model.

    S18.293  the money check of a job answer reads amounts with the one money reader (figures.amounts), so a size
             written in words or with a suffix is read at its real value, not at the number beside the sign
    S18.311  a lookup key the item's own filter names, written beside the slip, is refused with the place it belongs
             in, so the model's next round is right (a closed list of the slip's keys alone sent it to a web search)
"""
from __future__ import annotations

import json

from services.agent import checks
from services.registry import look
from tests.registry_fakes import Raising


def test_s18_293_the_check_holds_no_money_reader_of_its_own():
    assert not hasattr(checks, 'MONEY') and not hasattr(checks, '_money_pattern')


def test_s18_311_a_filter_key_beside_the_slip_is_refused_with_its_place():
    slip = {'item': 'prices.outside', 'op': 'list', 'what': 'ai_model'}
    refused = look.check(slip)
    assert refused['refused'] == 'what' and refused['put_inside'] == 'filter'
    got = look.run(slip, look.Context(client=Raising(), workspace_id='ws-1'))
    assert got.is_error and json.loads(got.content)['put_inside'] == 'filter'
    assert look.check({'item': 'prices.outside', 'op': 'list', 'filter': {'what': 'ai_model'}}) is None


def test_s18_311_a_key_no_item_names_gets_no_place():
    refused = look.check({'item': 'costs.charges', 'op': 'one', 'of': 'last', 'sql': 'select'})
    assert refused['refused'] == 'sql' and 'put_inside' not in refused
