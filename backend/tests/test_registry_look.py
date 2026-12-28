"""S18 - REGISTRY-SLICE-1, the registry's lookup on fakes (checks/design-registry DESIGN.md Part 4, Slice 1).

    case 1  a slip that names nothing real is refused before any read (a client that fails on any call)
    case 2  `costs.charges one of=last` is the sum of the request's ledger rows, lists its models, and splits the
            conversation's part from the work's (the database half, with the Usage window's figure, is
            db/tests/test_registry_costs_rights.py)
    case 3  nothing recorded is `recorded: false, why: none`, never a value and never 0; an open charge is counted
            and left out of the figure
    case 5  the reference renderer accepts the lookup reference and holds typed values
    case 6  the slip record: one `lookup.done` with the item, the operation, the details and the figures, on the
            request's events; the price mark (`request.charged`) of both replies; the reload shows the same
            (services.brain.stream.state_of; the screen's half is frontend/src/hud/chat2/registry.test.mjs)

No database, no network, no model: the fake provider (tests/b5_fakes.py) and the data stand-in
(tests/registry_fakes.py)."""
from __future__ import annotations

import json
from decimal import Decimal

import pytest

from services.agent import figures
from services.registry import look
from tests.registry_fakes import FakeClient, Raising, charge
from tests import figure_ids

EARLIER = (('r-1', 1), ('r-2', 2))
BIZ = '<memory>\nBusiness: a bakery with two shops. Currency: USD.\n</memory>'


def ctx(client, earlier=EARLIER, *, table=None):
    return look.Context(client=client, workspace_id='ws-1', earlier=earlier, figures=table)


def body(slip, client, earlier=EARLIER) -> dict:
    got = look.run(slip, ctx(client, earlier))
    assert not got.is_error, got.content
    return json.loads(got.content)


# ------------------------------------------------------------------ case 1: the slip check

REFUSED = [
    ({'item': 'costs.receipts', 'op': 'one'}, 'item'),                                # an item not in the tree
    ({'item': 'costs.cap', 'op': 'group', 'by': 'day'}, 'op'),                        # group on costs.cap
    ({'item': 'costs.charges', 'op': 'group', 'by': 'colour'}, 'by'),
    ({'item': 'costs.charges', 'op': 'total', 'filter': {'price': '1'}}, 'filter'),
    ({'item': 'costs.charges', 'op': 'group', 'by': 'day', 'top': 11}, 'top'),
    ({'item': 'costs.charges', 'op': 'list', 'of': 'last'}, 'of'),                    # of on a list
]
MORE = [
    ({'item': 'costs.charges', 'op': 'one', 'of': 'last', 'sql': 'select'}, 'sql'),  # a key no slip has
    ({'item': 'costs.charges', 'op': 'one', 'of': 'yesterday'}, 'of'),
    ({'item': 'costs.charges', 'op': 'one'}, 'of'),
    ({'item': 'costs.charges', 'op': 'one', 'of': 'last', 'period': 'today'}, 'period'),
    ({'item': 'costs.charges', 'op': 'total', 'period': 'last_decade'}, 'period'),
    ({'item': 'costs.charges', 'op': 'total', 'filter': {'part': 'lunch'}}, 'filter.part'),
    ({'item': 'costs.charges', 'op': 'total', 'top': 3}, 'top'),
    ({'item': 'costs.charges', 'op': 'total', 'by': 'day'}, 'by'),
    ({'item': 'costs.charges', 'op': 'group', 'by': 'day', 'top': True}, 'top'),
    ({'item': 'costs.charges', 'op': 'delete'}, 'op'),
    ('costs.charges', 'slip'),
]


@pytest.mark.parametrize('slip, field', REFUSED + MORE)
def test_case1_a_slip_that_names_nothing_real_is_refused_before_any_read(slip, field):
    assert look.check(slip)['refused'] == field
    got = look.run(slip, ctx(Raising()))                # any read would fail the test
    assert got.is_error, 'a refusal is an error result: the model corrects it in its next round'
    out = json.loads(got.content)
    assert out['refused'] == field and isinstance(out['allowed'], list)
    assert got.record['recorded'] is False and got.record['refused'] == field


def test_case1_every_slip_the_tree_allows_passes_the_check():
    for slip in ({'item': 'costs.charges', 'op': 'one', 'of': 'last'},
                 {'item': 'costs.charges', 'op': 'one', 'of': '7'},
                 {'item': 'costs.charges', 'op': 'total', 'period': 'this_month', 'filter': {'part': 'work'}},
                 {'item': 'costs.charges', 'op': 'group', 'by': 'model', 'period': 'today', 'top': 10},
                 {'item': 'costs.charges', 'op': 'list', 'period': 'yesterday', 'filter': {'model': 'x'}},
                 {'item': 'costs.cap', 'op': 'one'}):
        assert look.check(slip) is None, slip


# ------------------------------------------------------------------ case 2: ledger parity (the read)

def test_case2_one_of_last_is_the_sum_of_its_ledger_rows_and_lists_both_models():
    rows = [charge('r-2', 0.00312, at='2026-11-23T10:00:00+00:00'),
            charge('r-2', 0.001, model='claude-haiku-5-5', n=1, at='2026-11-23T10:00:02+00:00'),
            charge('r-1', 0.5, at='2026-11-23T09:00:00+00:00')]
    got = body({'item': 'costs.charges', 'op': 'one', 'of': 'last'}, FakeClient(rows, readable={'r-1', 'r-2'}))
    row = got['row']
    assert got['recorded'] is True and row['request'] == 2 and row['charges'] == 2 and row['open'] == 0
    assert Decimal(str(row['cost_usd'])) == Decimal('0.00312') + Decimal('0.001')
    assert row['cost_usd'] == row['total_usd'] and row['basis'] == 'measured'
    assert [m['model'] for m in row['models']] == ['claude-sonnet-5-5', 'claude-haiku-5-5']
    prev = body({'item': 'costs.charges', 'op': 'one', 'of': 'previous'}, FakeClient(rows, readable={'r-1', 'r-2'}))
    assert prev['row']['request'] == 1 and prev['row']['cost_usd'] == 0.5
    by_number = body({'item': 'costs.charges', 'op': 'one', 'of': '1'}, FakeClient(rows, readable={'r-1', 'r-2'}))
    assert by_number['row'] == prev['row']


def test_case2_a_request_that_delegated_splits_conversation_and_work():
    rows = [charge('r-2', 0.004), charge('r-2', 0.25, model='claude-opus-5-5', part='work', n=1)]
    row = body({'item': 'costs.charges', 'op': 'one', 'of': 'last'}, FakeClient(rows, readable={'r-2'}))['row']
    assert row['cost_usd'] == 0.004, "the reply's cost is the conversation's part"
    assert Decimal(str(row['total_usd'])) == Decimal('0.254')
    assert {p['part']: p['cost_usd'] for p in row['parts']} == {'conversation': 0.004, 'work': 0.25}
    assert [(m['part'], m['model']) for m in row['models']] == [('conversation', 'claude-sonnet-5-5'),
                                                               ('work', 'claude-opus-5-5')]
    # the price mark reads the same function: the same figures
    mark = look.charge(FakeClient(rows, readable={'r-2'}), 'ws-1', 'r-2')
    assert (mark['cost_usd'], mark['total_usd'], mark['models']) == (row['cost_usd'], row['total_usd'], row['models'])


def test_case2_total_and_group_use_the_period_function_and_the_readable_rows():
    rows = [charge('r-1', 0.25, feature='conversation'), charge('r-2', 0.5, part='work', feature='think', n=1),
            charge('r-2', 0.125, model='claude-haiku-5-5', n=2)]
    c = FakeClient(rows, readable={'r-1', 'r-2'})
    total = body({'item': 'costs.charges', 'op': 'total', 'period': 'this_month'}, c)
    assert (total['value_usd'], total['count'], total['scope']) == (0.875, 3, 'business')
    assert ('rpc', 'kalmex_usage_figures_v2') in c.calls, "the Usage window's own function"
    work = body({'item': 'costs.charges', 'op': 'total', 'period': 'this_month', 'filter': {'part': 'work'}}, c)
    assert (work['value_usd'], work['count'], work['scope']) == (0.5, 1, 'readable')
    groups = body({'item': 'costs.charges', 'op': 'group', 'by': 'model', 'period': 'this_month', 'top': 1}, c)
    assert groups['groups'] == [{'key': 'claude-sonnet-5-5', 'label': 'Claude Sonnet 5.5', 'value_usd': 0.75, 'count': 2}]
    assert groups['limits']['cut'] is True
    listed = body({'item': 'costs.charges', 'op': 'list', 'period': 'today'}, c)
    assert len(listed['rows']) == 3 and listed['count'] == 3


# ------------------------------------------------------------------ case 3: nothing recorded

NOTHING = [{'item': 'costs.charges', 'op': 'one', 'of': 'last'},
           {'item': 'costs.charges', 'op': 'total', 'period': 'this_month'},
           {'item': 'costs.charges', 'op': 'total', 'period': 'today', 'filter': {'part': 'work'}},
           {'item': 'costs.charges', 'op': 'group', 'by': 'feature', 'period': 'this_month'},
           {'item': 'costs.charges', 'op': 'group', 'by': 'day', 'period': 'this_month'},
           {'item': 'costs.charges', 'op': 'list', 'period': 'this_month'}]


@pytest.mark.parametrize('slip', NOTHING)
def test_case3_nothing_recorded_is_never_a_figure(slip):
    got = body(slip, FakeClient([], readable={'r-1', 'r-2'}))
    assert got['recorded'] is False and got['why'] == 'none'
    for key in ('value_usd', 'count', 'row', 'rows', 'groups'):
        assert key not in got, f'{key}: nothing recorded is never a figure, never 0'
    assert look.charge(FakeClient([], readable={'r-2'}), 'ws-1', 'r-2') is None


def test_case3_no_earlier_reply_and_a_failed_read_are_no_figure():
    first = body({'item': 'costs.charges', 'op': 'one', 'of': 'last'}, FakeClient([charge('r-1', 0.5)]), earlier=())
    assert first['recorded'] is False and first['why'] == 'none' and 'row' not in first, 'no earlier reply: no figure'

    class Broken(FakeClient):
        def table(self, name):
            raise RuntimeError('the database is down')
    got = body({'item': 'costs.charges', 'op': 'one', 'of': 'last'}, Broken([]))
    assert got['recorded'] is False and got['why'] == 'unavailable' and 'row' not in got


def test_case3_a_reserved_charge_is_open_and_left_out():
    rows = [charge('r-2', 0.004), charge('r-2', None, status='reserved', n=1)]
    row = body({'item': 'costs.charges', 'op': 'one', 'of': 'last'}, FakeClient(rows, readable={'r-2'}))['row']
    assert (row['open'], row['charges'], row['cost_usd'], row['basis']) == (1, 2, 0.004, 'estimated')
    total = body({'item': 'costs.charges', 'op': 'total', 'period': 'this_month', 'filter': {'part': 'conversation'}},
                 FakeClient(rows, readable={'r-2'}))
    assert (total['open'], total['value_usd'], total['count']) == (1, 0.004, 1)


# ------------------------------------------------------------------ case 3, settled and open (S18 - REGISTRY-SLICE-1-FIX, M1)
# The checker's finding M1: an open (reserved, not settled) charge was summed as 0 beside `recorded: true`. One rule in
# the read itself: a figure from settled charges only, `open: n` beside it, a selection of open charges only is
# `recorded: false, why: open` (no value_usd, no cost_usd, never 0), for every op and for the price mark.

OPEN = charge('r-2', None, status='reserved', model='claude-opus-5-5', part='work', feature='work.do', n=1)
ALL_OPEN = [{'item': 'costs.charges', 'op': 'one', 'of': 'last'},
            {'item': 'costs.charges', 'op': 'total', 'period': 'this_month'},
            {'item': 'costs.charges', 'op': 'total', 'period': 'this_month', 'filter': {'feature': 'work.do'}},
            {'item': 'costs.charges', 'op': 'total', 'period': 'this_month', 'filter': {'part': 'work'}},
            {'item': 'costs.charges', 'op': 'group', 'by': 'feature', 'period': 'this_month'},
            {'item': 'costs.charges', 'op': 'group', 'by': 'model', 'period': 'this_month'},
            {'item': 'costs.charges', 'op': 'group', 'by': 'day', 'period': 'this_month'}]


def _no_figure(got: dict) -> None:
    text = json.dumps({k: v for k, v in got.items() if k != 'asked'})
    for key in ('value_usd', 'cost_usd', 'total_usd', 'row', 'groups'):
        assert f'"{key}"' not in text, f'{key}: open charges only are no figure'


@pytest.mark.parametrize('business', [True, False], ids=['owner', 'member'])
@pytest.mark.parametrize('slip', ALL_OPEN)
def test_m1_only_open_charges_are_recorded_false_why_open_never_0(slip, business):
    got = body(slip, FakeClient([OPEN], readable={'r-2'}, business=business))
    assert (got['recorded'], got['why'], got['open']) == (False, 'open', 1), got
    _no_figure(got)


def test_m1_the_price_mark_and_the_slip_record_of_only_open_charges():
    mark = look.charge(FakeClient([OPEN], readable={'r-2'}), 'ws-1', 'r-2')
    assert mark == {'recorded': False, 'why': 'open', 'open': 1}, "the read's own answer: no cost, never $0"
    got = look.run({'item': 'costs.charges', 'op': 'one', 'of': 'last'}, ctx(FakeClient([OPEN], readable={'r-2'})))
    assert got.record['recorded'] is False and got.record['why'] == 'open' and got.record['figures'] == {}


def test_m1_settled_beside_open_the_figure_is_the_settled_sum_and_open_is_counted_per_group():
    rows = [charge('r-1', 0.003, at='2026-11-23T09:00:00+00:00'), OPEN]
    for business in (True, False):
        c = FakeClient(rows, readable={'r-1', 'r-2'}, business=business)
        total = body({'item': 'costs.charges', 'op': 'total', 'period': 'this_month'}, c)
        assert (total['recorded'], total['value_usd'], total['count'], total['open']) == (True, 0.003, 1, 1), total
        by_feature = body({'item': 'costs.charges', 'op': 'group', 'by': 'feature', 'period': 'this_month'}, c)
        assert by_feature['groups'] == [{'key': 'conversation', 'value_usd': 0.003, 'count': 1},
                                        {'key': 'work.do', 'count': 0, 'open': 1}] and by_feature['open'] == 1
        by_model = body({'item': 'costs.charges', 'op': 'group', 'by': 'model', 'period': 'this_month'}, c)
        assert by_model['groups'] == [
            {'key': 'claude-sonnet-5-5', 'label': 'Claude Sonnet 5.5', 'value_usd': 0.003, 'count': 1},
            {'key': 'claude-opus-5-5', 'label': 'Claude Opus 5.5', 'count': 0, 'open': 1}] and by_model['open'] == 1
    # one request: the reply's own part settled, the work it started open: the work part and model have no cost
    row = body({'item': 'costs.charges', 'op': 'one', 'of': 'last'},
               FakeClient([charge('r-2', 0.004), OPEN], readable={'r-2'}))['row']
    assert (row['cost_usd'], row['total_usd'], row['open'], row['charges']) == (0.004, 0.004, 1, 2)
    assert row['parts'] == [{'part': 'conversation', 'cost_usd': 0.004, 'open': 0}, {'part': 'work', 'open': 1}]
    assert row['models'][1] == {'part': 'work', 'provider': 'anthropic', 'model': 'claude-opus-5-5',
                                'label': 'Claude Opus 5.5', 'open': 1}
    # the reply's own part open, the work settled: the reply has no cost yet (the request's settled total stands)
    own_open = [charge('r-2', None, status='reserved'), charge('r-2', 0.25, model='claude-opus-5-5', part='work', n=1)]
    row = body({'item': 'costs.charges', 'op': 'one', 'of': 'last'}, FakeClient(own_open, readable={'r-2'}))['row']
    assert 'cost_usd' not in row and (row['total_usd'], row['open']) == (0.25, 1)
    mark = look.charge(FakeClient(own_open, readable={'r-2'}), 'ws-1', 'r-2')
    assert mark['recorded'] is True and 'cost_usd' not in mark and mark['open'] == 1


@pytest.mark.parametrize('slip,said', [
    ({'item': 'costs.charges', 'op': 'one', 'of': 'last'}, 'Your last reply cost $0.00.'),
    ({'item': 'costs.charges', 'op': 'group', 'by': 'model', 'period': 'this_month'},
     'Claude Opus cost $0.00 this month.'),
    ({'item': 'costs.charges', 'op': 'total', 'period': 'this_month', 'filter': {'part': 'work'}},
     'Work cost $0.00 this month.'),
    ({'item': 'costs.charges', 'op': 'group', 'by': 'part', 'period': 'this_month'}, 'Work cost $0 this month.'),
    ({'item': 'costs.charges', 'op': 'total', 'period': 'this_month'}, 'You spent $0.00 this month.'),
])
def test_m1_the_truth_check_refuses_a_figure_for_a_read_that_answered_recorded_false(slip, said):
    """The checker's zero ladder (its evidence/zero_ladder.txt) with only open charges: every read answers recorded
    false, so no figure stands, $0.00 included."""
    table = figure_ids.table()
    content = look.run(slip, ctx(FakeClient([OPEN], readable={'r-2'}), table=table)).content
    assert json.loads(content)['recorded'] is False and len(table) == 0
    unit = figure_ids.after_read(said, table, content)
    assert '$0' not in unit.text and '[not in your records]' in unit.text


def test_case3_a_member_reading_another_persons_private_reply_gets_the_same_none():
    """The rights answer is the nothing-recorded answer (DESIGN 3.6): a member does not learn the charge exists. The
    database half is db/tests/test_registry_costs_rights.py."""
    rows = [charge('r-2', 0.004)]
    member = body({'item': 'costs.charges', 'op': 'one', 'of': 'last'}, FakeClient(rows, readable=set()))
    nothing = body({'item': 'costs.charges', 'op': 'one', 'of': 'last'}, FakeClient([], readable={'r-2'}))
    strip = ('as_of',)
    assert {k: v for k, v in member.items() if k not in strip} == {k: v for k, v in nothing.items() if k not in strip}


def test_case3_work_never_reads_a_person_item():
    rows = [charge('r-2', 0.004)]
    c = look.Context(client=FakeClient(rows, readable={'r-2'}), workspace_id='ws-1', earlier=EARLIER, reader='work')
    got = json.loads(look.run({'item': 'costs.charges', 'op': 'one', 'of': 'last'}, c).content)
    assert got['recorded'] is False and got['why'] == 'none'


# ------------------------------------------------------------------ case 5: monetary references

def test_case5_last_reply_and_all_work_are_distinct_references():
    rows = [charge('r-2', 0.00312), charge('r-2', 0.001, model='claude-haiku-5-5', n=1),
            charge('r-2', 0.25, model='claude-opus-5-5', part='work', n=2)]
    slip = {'item': 'costs.charges', 'op': 'one', 'of': 'last'}
    table = figure_ids.table()
    content = look.run(slip, ctx(FakeClient(rows, readable={'r-2'}), table=table)).content
    row = json.loads(content)['row']
    for key, amount in (('cost_usd', '0.00412'), ('total_usd', '0.25412')):
        fid = figures.REF.fullmatch(row[key]).group(1)
        figure = table.get(fid)
        assert figure.value == Decimal(amount)
        assert figure_ids.after_read(f'It cost {{{{{fid}}}}}.', table, content).text == f'It cost {figure.shown}.'


# ------------------------------------------------------------------ case 6: the slip record, on the role's path

class WorldClient(FakeClient):
    """The caller's client over the World's own usage ledger (tests/b5_support.py Ledger): every paid call the
    role reserved and settled, under its turn tag, readable to the chat's author."""

    def __init__(self, w):
        super().__init__([], workspace=w.record.workspace_id)
        self.w = w

    def rows(self, table):
        ws = self.w.record.workspace_id
        if table == 'kalmex_chat_turns':
            return [{'id': rid, 'user_id': ws} for rid in self.w.record.requests]
        if table != 'kalmex_usage_ledger':
            return []
        out = []
        for i, (cid, r) in enumerate(list(self.w.ledger.rows.items())):
            open_ = r['status'] == 'reserved'
            out.append({'id': f'{i:06d}', 'user_id': ws, 'build': r['tag'], 'provider': 'anthropic',
                        'model': r.get('model') or '', 'specialist': 'conversation', 'feature': r['feature'],
                        'status': 'reserved' if open_ else 'settled', 'basis': '' if open_ else r.get('basis') or '',
                        'cost_usd': None if open_ else r.get('usd', 0.0),
                        'reserved_at': f'2026-11-23T10:{i // 60:02d}:{i % 60:02d}+00:00'})
        return out


def ledger_sum(w, rid) -> Decimal:
    return sum((Decimal(str(r.get('usd', 0.0))) for r in w.ledger.rows.values() if r['tag'] == f'turn:{rid}'),
               Decimal(0))


def test_case6_only_the_writer_holding_the_lease_writes_a_note():
    from services.brain.record import RecordRefused
    from tests.memory_record import MemoryRecord
    from tests.b5_support import Ledger
    rec = MemoryRecord()
    got = rec.front_begin('q1', 'hi', call={'call_id': 'c1', 'usd': 0.01, 'model': 'claude-sonnet-5-5'}, holder='h',
                          ledger=Ledger())
    lease = got['lease']
    assert rec.note('q1', lease, 'lookup.done', {'item': 'costs.charges'})['seq'] > 0
    for bad in ((None, 'lookup.done'), ('another-token', 'lookup.done'), (lease, 'notice'),
                (lease, 'request.received')):
        with pytest.raises(RecordRefused):
            rec.note('q1', bad[0], bad[1], {'item': 'x'})
    with pytest.raises(RecordRefused):
        rec.note('q1', lease, 'lookup.done', {'x': 'y' * 9000})


@pytest.mark.parametrize('slip, true, false', [
    ({'item': 'costs.charges', 'op': 'total', 'period': 'this_month'}, 'You spent $0.4274 this month.',
     'You spent $0.52 this month.'),
    ({'item': 'costs.charges', 'op': 'group', 'by': 'model', 'period': 'this_month'},
     'Claude Opus cost the most, $0.4123.', 'Claude Opus cost the most, $0.5123.'),
    ({'item': 'costs.cap', 'op': 'one'}, 'Your monthly cap is $150.', 'Your monthly cap is $200.'),
])
def test_case5_money_fields_render_by_reference_and_another_amount_never(slip, true, false):
    rows = [charge('r-1', 0.4123, model='claude-opus-5-5'), charge('r-2', 0.0151, n=1)]
    table = figure_ids.table()
    content = look.run(slip, ctx(FakeClient(rows, readable={'r-1', 'r-2'}), table=table)).content
    norm, _ = figures.shown_text(true)
    amount = figures.amounts(norm)[0][0]
    match = next(f for f in table.figures.values() if (f.value, f.currency) == (amount.value, amount.currency))
    cited = true[:amount.at] + '{{' + match.id + '}}' + true[amount.end:]
    assert match.shown in figure_ids.after_read(cited, table, content).text
    assert figure_ids.after_read(true, table, content).text == true          # the same amount, typed
    assert '[not in your records]' in figure_ids.after_read(false, table, content).text


# ------------------------------------------------------------------ S18.326: the count beside a figure is the settled count

def _own_ctx(client, own):
    return look.Context(client=client, workspace_id='ws-1', earlier=EARLIER, request=own)


def _own_body(slip, client, own):
    got = look.run(slip, _own_ctx(client, own))
    assert not got.is_error, got.content
    return json.loads(got.content)


TOTAL_THIS = {'item': 'costs.charges', 'op': 'total', 'period': 'this_month'}
GROUP_FEATURE = {'item': 'costs.charges', 'op': 'group', 'by': 'feature', 'period': 'this_month'}
GROUP_MODEL = {'item': 'costs.charges', 'op': 'group', 'by': 'model', 'period': 'this_month'}
FIVE = [charge(f'r-{i}', 0.01, n=i) for i in range(5)]
ASKED = charge('r-now', None, status='reserved', n=9)       # the charge reserved for the question being answered


@pytest.mark.parametrize('business', [True, False], ids=['owner', 'member'])
def test_s18_326_the_answered_question_is_not_a_count_and_not_an_open_call(business):
    c = FakeClient(FIVE + [ASKED], readable={'r-now', *(f'r-{i}' for i in range(5))}, business=business)
    for slip in (TOTAL_THIS, {**TOTAL_THIS, 'filter': {'part': 'conversation'}}):
        got = _own_body(slip, c, 'r-now')
        assert (got['count'], got['value_usd']) == (5, 0.05) and 'open' not in got, got
    for slip in (GROUP_FEATURE, GROUP_MODEL):
        got = _own_body(slip, c, 'r-now')
        assert [g['count'] for g in got['groups']] == [5] and 'open' not in got, got
        assert all('open' not in g for g in got['groups'])
    listed = _own_body({'item': 'costs.charges', 'op': 'list', 'period': 'this_month'}, c, 'r-now')
    assert (listed['count'], len(listed['rows'])) == (5, 5) and 'open' not in listed


@pytest.mark.parametrize('business', [True, False], ids=['owner', 'member'])
def test_s18_326_another_open_charge_is_still_named(business):
    other = charge('r-w', None, status='reserved', part='work', feature='work.do', model='claude-opus-5-5', n=3)
    c = FakeClient(FIVE + [ASKED, other], readable={'r-now', 'r-w', *(f'r-{i}' for i in range(5))}, business=business)
    got = _own_body(TOTAL_THIS, c, 'r-now')
    assert (got['count'], got['open'], got['value_usd']) == (5, 1, 0.05), got
    got = _own_body({**TOTAL_THIS, 'filter': {'part': 'work'}}, c, 'r-now')
    assert (got['recorded'], got['why'], got['open']) == (False, 'open', 1), got
    got = _own_body(GROUP_FEATURE, c, 'r-now')
    assert got['open'] == 1 and {'key': 'work.do', 'count': 0, 'open': 1} in got['groups']
    got = _own_body(GROUP_MODEL, c, 'r-now')
    assert got['open'] == 1 and {'key': 'claude-opus-5-5', 'label': 'Claude Opus 5.5', 'count': 0, 'open': 1} in got['groups']
    # an open charge that is not the answered request's is named even when it sits under the same feature
    twin = charge('r-x', None, status='reserved', n=4)
    c = FakeClient(FIVE + [ASKED, twin], readable={'r-now', 'r-x', *(f'r-{i}' for i in range(5))}, business=business)
    got = _own_body(TOTAL_THIS, c, 'r-now')
    assert (got['count'], got['open']) == (5, 1), got


def test_s18_326_all_open_is_no_cost_yet_never_0():
    c = FakeClient([ASKED], readable={'r-now'})
    got = _own_body(TOTAL_THIS, c, 'r-now')
    assert got['recorded'] is False and got['why'] == 'open' and 'value_usd' not in got and 'count' not in got
    other = charge('r-w', None, status='reserved', n=3)
    got = _own_body(TOTAL_THIS, FakeClient([other], readable={'r-w'}), 'r-now')
    assert (got['recorded'], got['why'], got['open']) == (False, 'open', 1), got


def test_s18_326_without_the_request_every_open_charge_is_named():
    c = FakeClient(FIVE + [ASKED], readable={'r-now', *(f'r-{i}' for i in range(5))})
    got = body(TOTAL_THIS, c)
    assert (got['count'], got['open']) == (5, 1)


@pytest.mark.parametrize('business', [True, False], ids=['owner', 'member'])
def test_s18_326_a_total_of_one_feature_still_names_its_own_open_charge(business):
    """The question's charge is under another feature: it never hides an open charge of the feature asked about."""
    paid = charge('r-p', 0.02, part='work', feature='work.do', n=2)
    other = charge('r-w', None, status='reserved', part='work', feature='work.do', n=3)
    c = FakeClient(FIVE + [ASKED, paid, other], readable={'r-now', 'r-p', 'r-w'}, business=business)
    got = _own_body({**TOTAL_THIS, 'filter': {'feature': 'work.do'}}, c, 'r-now')
    assert (got['count'], got['open'], got['value_usd']) == (1, 1, 0.02), got


def test_every_time_of_a_lookup_is_on_the_business_clock():
    """14 Dec: "waits since 16:05" at 18:05. Plant: give the record's own hour to the model."""
    from services.registry import look
    row = {'title': 'Order 2026-12-14T16:05 gloves', 'created_at': '2026-12-14T16:05:02.117+00:00', 'day': '2026-12-14',
           'parts': [{'at': '2026-12-14T23:30:00Z'}]}
    got = json.loads(look.shape({'item': 'work.items', 'op': 'one', 'of': '1'}, {'recorded': True, 'row': row},
                                zone='Asia/Jerusalem').content)
    assert got['row'] == {**row, 'created_at': '2026-12-14T18:05:02', 'parts': [{'at': '2026-12-15T01:30:00'}]}
    assert len(got['as_of']) == 19
    plain = json.loads(look.shape({'item': 'work.items', 'op': 'one', 'of': '1'}, {'recorded': True, 'row': row}).content)
    assert plain['row']['created_at'] == row['created_at']
