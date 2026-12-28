"""2.20 part 2: what Kalmex made and the chats as registry items (results.results, chats.chats).

Both reads are the History screen's own functions (services/chat_history.py) with the caller's own client; here they
are stood in (the automatic code checks of rule 43), so these tests prove the slip, the places, the filters and the
outside-content rule. Who may read what is proven on the real database in
db/tests/test_registry_results_chats_rights.py.
"""
from __future__ import annotations

import json

import pytest

from services import chat_history as history
from services.registry import look, reads
from tests.registry_fakes import Raising

WS = 'ws-1'
RESULTS = [
    {'id': 'r-new', 'title': 'Flour order', 'report_title': 'Flour order for December', 'kind': 'document',
     'completed_at': '2026-12-02T09:00:00+00:00', 'conversation_title': 'Flour', 'shared': False,
     'preview': 'Order 40 kg of rye flour by Friday.'},
    {'id': 'r-old', 'title': 'Weekly sales report', 'report_title': 'Sales last week', 'kind': 'report',
     'completed_at': '2026-11-20T09:00:00+00:00', 'conversation_title': 'Sales', 'shared': True,
     'preview': 'Sales rose on Tuesday and Thursday.'},
]
THREADS = [
    {'id': 'c-1', 'title': 'Bread prices for the market', 'summary': 'Prices of rye and sourdough', 'shared': False,
     'started_at': '2026-12-01T08:00:00+00:00', 'last_message_at': '2026-12-02T08:00:00+00:00'},
    {'id': 'c-2', 'title': 'Wedding cake order', 'summary': '', 'shared': True,
     'started_at': '2026-11-10T08:00:00+00:00', 'last_message_at': '2026-11-11T08:00:00+00:00'},
]
BOUNDS = {'last_7_days': {'starts_at': '2026-11-26T00:00:00+00:00', 'ends_at': '2026-12-03T00:00:00+00:00'}}


class Client:
    """What the caller's client gives: the usage period bounds (the only database call a slip makes itself)."""

    def __init__(self):
        self.calls = []

    def rpc(self, name, params):
        if name == 'kalmex_model_visible_ids':
            return type('Q', (), {'execute': lambda _: type('R', (), {'data': params['p_ids']})()})()
        self.calls.append(name)
        assert name == 'kalmex_usage_bounds'
        got = BOUNDS[params['p_period']]
        return type('Q', (), {'execute': lambda _s: type('R', (), {'data': [got]})()})()


def paged(rows, offset, limit):
    """One page of a History list as the screen's functions return it: `next_offset` while more rows remain."""
    page = [dict(r) for r in rows[offset:offset + limit]]
    return page, (offset + limit if offset + limit < len(rows) else None)


@pytest.fixture
def history_reads(monkeypatch):
    """The History screen's functions, with the client they were given recorded (the caller's, never another), and
    the pages asked for. `seen['results']` and `seen['threads']` are the rows the asker may read (tests replace them)."""
    seen = {'clients': [], 'me': [], 'pages': [], 'results': RESULTS, 'threads': THREADS}

    def list_results(client, ws, me, **kw):
        seen['clients'].append(client), seen['me'].append(me), seen['pages'].append(kw['offset'])
        assert ws == WS and kw.get('scope', 'all') == 'all' and kw['limit'] == reads.PAGE_ROWS
        rows, nxt = paged(seen['results'], kw['offset'], kw['limit'])
        return {'results': rows, 'next_offset': nxt}

    def result(client, ws, me, rid):
        seen['clients'].append(client), seen['me'].append(me)
        if rid == 'r-new':
            raise history.NotFound('Result not found')
        return {'id': rid, 'answer': '# Sales last week\nSales rose on Tuesday and Thursday.', 'model': 'claude-opus-5-5',
                'cost_usd': 0.25}

    def list_threads(client, ws, me, **kw):
        seen['clients'].append(client), seen['me'].append(me), seen['pages'].append(kw['offset'])
        rows, nxt = paged(seen['threads'], kw['offset'], kw['limit'])
        return {'threads': rows, 'next_offset': nxt}

    monkeypatch.setattr(history, 'list_results', list_results)
    monkeypatch.setattr(history, 'result', result)
    monkeypatch.setattr(history, 'list_threads', list_threads)
    return seen


def run(slip, client, reader='conversation'):
    got = look.run(slip, look.Context(client=client, workspace_id=WS, reader=reader))
    return json.loads(got.content.replace('\\u003c', '<').replace('\\u003e', '>').replace('\\u0026', '&')), got


def test_the_results_list_gives_places_newest_first(history_reads):
    client = Client()
    out, got = run({'item': 'results.results', 'op': 'list'}, client)
    assert out['count'] == 2 and [(r['place'], r['title']) for r in out['rows']] == [
        (1, 'Flour order for December'), (2, 'Sales last week')]
    assert got.outside, 'a result was written by its work: the turn that reads it is tainted'
    assert history_reads['clients'] == [client] and history_reads['me'] == [None] and history_reads['pages'] == [0], \
        "the History screen's own read, with the caller's own client, naming no person"


def test_what_did_last_weeks_report_say(history_reads):
    """A words filter keeps each row's place, and one of=<place> reopens that result with its whole answer."""
    out, _ = run({'item': 'results.results', 'op': 'list', 'filter': {'words': 'sales'}}, Client())
    assert [r['place'] for r in out['rows']] == [2]
    out, got = run({'item': 'results.results', 'op': 'one', 'of': '2'}, Client())
    assert out['recorded'] and out['row']['answer_text'].startswith('# Sales last week')
    assert out['row']['place'] == 2 and out['row']['model'] == 'claude-opus-5-5'
    assert got.record['figures']['place'] == 2


def test_a_period_filter_reads_the_business_clock_bounds(history_reads):
    client = Client()
    out, _ = run({'item': 'results.results', 'op': 'list', 'period': 'last_7_days'}, client)
    assert [r['place'] for r in out['rows']] == [1] and set(client.calls) == {'kalmex_usage_bounds'}
    assert out['starts_at'] and out['ends_at'], 'the days of the period are given with it, so the reply may name them (S18.316)'


def test_a_place_with_nothing_readable_is_no_record(history_reads):
    for of in ('3', '1'):              # 3: no such place; 1: the row the reopen refuses (not the asker's any more)
        out, _ = run({'item': 'results.results', 'op': 'one', 'of': of}, Client())
        assert out['recorded'] is False and out['why'] == 'none' and 'row' not in out


def test_find_my_chat_about_bread_prices(history_reads):
    out, got = run({'item': 'chats.chats', 'op': 'list', 'filter': {'words': 'bread prices'}}, Client())
    assert out['count'] == 1 and out['rows'][0]['title'] == 'Bread prices for the market'
    assert got.outside, 'a chat title may be another person\'s words and its summary the model\'s (CHECK-P2 L-2)'
    out, _ = run({'item': 'chats.chats', 'op': 'list', 'filter': {'words': 'invoices'}}, Client())
    assert out == {**out, 'recorded': False, 'why': 'none'} and 'count' not in out


@pytest.mark.parametrize('slip, field', [
    ({'item': 'results.results', 'op': 'one'}, 'of'),
    ({'item': 'results.results', 'op': 'one', 'of': 'r-old'}, 'of'),
    ({'item': 'results.results', 'op': 'one', 'of': 'previous'}, 'of'),
    ({'item': 'results.results', 'op': 'total'}, 'op'),
    ({'item': 'results.results', 'op': 'list', 'filter': {'author': 'x'}}, 'filter'),
    ({'item': 'results.results', 'op': 'list', 'filter': {'scope': 'shared'}}, 'filter'),
    ({'item': 'chats.chats', 'op': 'one', 'of': 'last'}, 'of'),
    ({'item': 'chats.chats', 'op': 'list', 'period': 'forever'}, 'period'),
])
def test_a_slip_these_items_do_not_allow_reads_nothing(slip, field):
    got = look.run(slip, look.Context(client=Raising(), workspace_id=WS))
    assert got.is_error and json.loads(got.content)['refused'] == field


@pytest.mark.parametrize('slip', [{'item': 'results.results', 'op': 'list'},
                                  {'item': 'results.results', 'op': 'one', 'of': 'last'},
                                  {'item': 'chats.chats', 'op': 'list'}])
def test_background_work_never_reads_a_persons_chats_or_results(slip):
    """Work runs on the business's bound client, which passes the row rules: a person's private chats are refused to it
    (registry design 3.7, ruling 5), with nothing read."""
    got = look.run(slip, look.Context(client=Raising(), workspace_id=WS, reader='work'))
    out = json.loads(got.content)
    # `none`, not `unavailable`: refused before any read (a read of the Raising client would be `unavailable`)
    assert out['recorded'] is False and out['why'] == 'none', out


def test_both_items_are_in_the_tool():
    words = look.description()
    assert '- results.results:' in words and '- chats.chats:' in words
    assert look.items()['results.results']['privacy'] == look.items()['chats.chats']['privacy'] == 'person'
    assert not look.items()['results.results']['jobs'] and not look.items()['chats.chats']['jobs']


def test_search_words_pass_the_argument_acceptor_and_nothing_else_does():
    """Seen on the real model (3 Dec): `filter words="bread waste"` was refused as a code word (one word passed). Words
    are their own closed kind: letters of any script, single spaces, no digits."""
    import asyncio

    from services.ai import arguments
    ok = {'item': 'chats.chats', 'op': 'list', 'filter': {'words': 'bread waste'}}
    assert asyncio.run(arguments.accept('look', ok, question='find my chat about bread waste')) == ok
    for bad in ('bread; drop table', 'order 1234', 'a  b', 'x' * 61, 'one two three four five six seven'):
        assert asyncio.run(arguments.accept('look', {**ok, 'filter': {'words': bad}}, question=bad)) is None, bad


def older(n, days=40):
    """`n` saved results, each a day older than the one before, starting `days` before 2 Dec 2026."""
    from datetime import datetime, timedelta, timezone
    start = datetime(2026, 12, 2, 9, tzinfo=timezone.utc) - timedelta(days=days)
    return [{'id': f'r-{i}', 'title': f'Other topic {i}', 'report_title': '', 'kind': 'report',
             'completed_at': (start - timedelta(hours=i)).isoformat(), 'conversation_title': 'x', 'shared': False,
             'preview': 'nothing about it'} for i in range(n)]


def test_m1_a_search_reads_the_whole_store_page_by_page(history_reads):
    """CHECK-P2 M-1: past the newest 50 the row is still found, with its place among all of them."""
    history_reads['results'] = older(120)[:-1] + [dict(RESULTS[1])]
    out, _ = run({'item': 'results.results', 'op': 'list', 'filter': {'words': 'sales'}}, Client())
    assert out['recorded'] and [r['place'] for r in out['rows']] == [120] and out['limits']['cut'] is False
    assert history_reads['pages'] == [0, 50, 100]
    out, _ = run({'item': 'results.results', 'op': 'one', 'of': '120'}, Client())
    assert out['recorded'] and out['row']['answer_text'].startswith('# Sales last week')
    history_reads['threads'] = [dict(t, title=f'Other {i}', summary='') for i, t in enumerate(THREADS * 40)] + [
        dict(THREADS[0])]
    out, _ = run({'item': 'chats.chats', 'op': 'list', 'filter': {'words': 'bread prices'}}, Client())
    assert out['count'] == 1 and out['rows'][0]['title'] == 'Bread prices for the market'


def test_m1_a_search_cut_by_its_bound_says_cut_never_nothing_recorded(history_reads, monkeypatch):
    monkeypatch.setattr(reads, 'SCAN_MAX', 100)
    history_reads['results'] = older(150)
    out, got = run({'item': 'results.results', 'op': 'list', 'filter': {'words': 'sales'}}, Client())
    assert out['recorded'] is False and out['why'] == 'cut' and out['limits']['cut'] is True
    assert got.record['why'] == 'cut'
    out, _ = run({'item': 'results.results', 'op': 'one', 'of': '140'}, Client())
    assert out['recorded'] is False and out['why'] == 'cut'
    # found within the bound, with more unread behind it: recorded, and cut says so
    history_reads['results'] = [dict(RESULTS[1])] + older(149)
    out, _ = run({'item': 'results.results', 'op': 'list', 'filter': {'words': 'sales'}}, Client())
    assert out['recorded'] and out['count'] == 1 and out['limits']['cut'] is True


def test_m1_exactly_one_page_is_not_cut_and_a_miss_over_everything_is_none(history_reads):
    history_reads['results'] = older(50)
    out, _ = run({'item': 'results.results', 'op': 'list'}, Client())
    assert out['count'] == 50 and out['limits']['cut'] is False
    out, _ = run({'item': 'results.results', 'op': 'list', 'filter': {'words': 'sales'}}, Client())
    assert out['recorded'] is False and out['why'] == 'none'


def test_a_period_stops_reading_at_its_start(history_reads):
    """Rows come newest first: the first row older than the period ends the read (no page after it)."""
    history_reads['results'] = [dict(RESULTS[0])] + older(200)
    out, _ = run({'item': 'results.results', 'op': 'list', 'period': 'last_7_days'}, Client())
    assert [r['place'] for r in out['rows']] == [1] and history_reads['pages'] == [0]


def test_l3_search_words_of_every_script_with_marks_apostrophes_and_hyphens():
    import asyncio

    from services.ai import arguments
    for good in ('bread waste', '\u05dc\u05d7\u05dd', '\u0939\u093f\u0928\u094d\u0926\u0940',
                 '\u0e02\u0e19\u0e21\u0e1b\u0e31\u0e07', 'cafe\u0301', "owner's", 'e-mail', 'owner\u2019s'):
        ok = {'item': 'chats.chats', 'op': 'list', 'filter': {'words': good}}
        assert asyncio.run(arguments.accept('look', ok, question=good)) == ok, good
    for bad in ("'a", 'a-', 'a--b', '-a', 'eq.foo', '\u202ebread', 'bread\nwaste', 'a%b'):
        assert arguments.CHECKERS['words'](bad) is None, bad


def test_m2_a_paged_read_stops_by_the_lookups_time_and_says_how_many_it_searched(history_reads, monkeypatch):
    """CHECK-P2-FIX M-2: a slow store is read only while the lookup's time lasts; the answer is `cut` with the count
    it searched, before the deadline, never a read that goes on after it."""
    import time
    history_reads['results'] = older(2000)
    real = history.list_results

    def slow(client, ws, me, **kw):
        time.sleep(0.05)
        return real(client, ws, me, **kw)
    monkeypatch.setattr(history, 'list_results', slow)
    t0 = time.monotonic()
    got = look.run({'item': 'results.results', 'op': 'list', 'filter': {'words': 'sales'}},
                   look.Context(client=Client(), workspace_id=WS, deadline=t0 + 0.6))
    took = time.monotonic() - t0
    out = json.loads(got.content)
    assert took < 0.6, took
    assert out['why'] == 'cut' and 0 < out['searched'] < 2000 and got.record['searched'] == out['searched']


def test_m2_with_no_deadline_named_a_paged_read_keeps_to_a_share_of_the_lookup_time(history_reads, monkeypatch):
    import time
    history_reads['results'] = older(2000)
    real = history.list_results
    monkeypatch.setattr(history, 'list_results', lambda *a, **k: (time.sleep(0.05), real(*a, **k))[1])
    t0 = time.monotonic()
    out = json.loads(look.run({'item': 'results.results', 'op': 'list', 'filter': {'words': 'sales'}},
                              look.Context(client=Client(), workspace_id=WS)).content)
    assert time.monotonic() - t0 < look.read_seconds() and out['why'] == 'cut'


def test_m2_the_shown_titles_of_a_page_are_one_read_not_one_per_chat():
    from services import chat_history as real_history
    calls = []

    class Turns:
        def __init__(self):
            self.f = {}

        def select(self, *_a):
            return self

        def eq(self, *_a):
            return self

        def in_(self, key, values):
            self.ids = list(values)
            return self

        def order(self, *_a, **_k):
            return self

        def limit(self, n):
            return self

        def execute(self):
            calls.append(tuple(self.ids))
            return type('R', (), {'data': [{'conversation_id': i, 'message': 'x' * 120} for i in self.ids]})()

    client = type('C', (), {'table': lambda _s, name: Turns()})()
    rows = [{'id': f'c{i}', 'title': 'x' * real_history.TITLE_CUT, 'title_custom': False} for i in range(50)]
    got = real_history._title_sources(client, WS, rows)
    assert len(calls) == 1 and len(calls[0]) == 50 and got['c7'] == 'x' * 120


def test_m2_a_page_of_the_chat_list_reads_its_first_messages_once():
    """The History list itself (the read the lookup pages through): 50 auto-named chats, one read of first messages."""
    from services import chat_history as real_history
    turn_reads = []

    class Chain:
        def __init__(self, rows):
            self.rows = rows

        def __getattr__(self, name):
            return lambda *a, **k: self

        def execute(self):
            return type('R', (), {'data': self.rows})()

    class TurnQuery(Chain):
        def execute(self):
            turn_reads.append(1)
            return type('R', (), {'data': []})()

    rows = [{'id': f'c{i}', 'title': 'x' * real_history.TITLE_CUT, 'title_custom': False, 'kind': 'shared',
             'last_message_at': '2026-12-01T00:00:00+00:00'} for i in range(50)]

    class Client:
        def rpc(self, *_a, **_k):
            return Chain(rows)

        def table(self, name):
            assert name == 'kalmex_chat_turns'
            return TurnQuery([])

    got = real_history.list_threads(Client(), WS, None, limit=50)
    assert len(got['threads']) == 50 and len(turn_reads) == 1, len(turn_reads)
