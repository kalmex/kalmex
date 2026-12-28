"""S18 - B5, piece P2 (the self-model): P2's own tests, at the level P2 owns - the ability list and the board as
functions and data (docs/evidence/b5/P2-SPEC.md; CONTRACT 7.1, 7.2, 18.18 item 1; ATTACKS 29 to 34).

Fakes only: the inputs are given as data, the sources are a fake, the board reads a MemoryRecord. No model, provider,
network or database. Every case fails as "feature missing: ..." while P2 is not built.
"""
from __future__ import annotations

import ast
import asyncio
import importlib
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from services.agent import kinds
from services.agent.tools import BY_NAME, CATALOG
from tests.memory_record import MemoryRecord

BACKEND = Path(__file__).resolve().parents[1]
DATA = BACKEND / 'services' / 'brain' / 'data'


def feature(module: str, *attrs: str):
    """The P2 code a test needs; a clear failure (not an error) while it is missing."""
    try:
        mod = importlib.import_module(module)
    except ImportError as exc:
        pytest.fail(f'feature missing: {module} ({exc})')
    for a in attrs:
        if not hasattr(mod, a):
            pytest.fail(f'feature missing: {module}.{a}')
    return mod


def data_file(name: str) -> dict:
    path = DATA / name
    if not path.is_file():
        pytest.fail(f'feature missing: services/brain/data/{name}')
    return json.loads(path.read_text(encoding='utf-8'))


def run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------------ the closed list (P2-SPEC section 2), test-owned

ABILITIES = [
    ('read_email', ('search_email', 'read_email'), 'quick'),
    ('calendar_read', ('get_calendar', 'get_free_busy'), 'quick'),
    ('payments_read', ('get_payments', 'get_invoices'), 'quick'),
    ('social_read', ('get_social_metrics', 'get_recent_posts'), 'quick'),
    ('business_profile', ('get_business_profile', 'get_local_place'), 'quick'),   # core-dev's place reader (merge ruling)
    ('drive_read', ('list_folder', 'search_documents'), 'quick'),
    ('read_document', ('read_document',), 'quick'),
    ('financials_read', ('get_financials', 'get_sales_summary'), 'quick'),
    ('customers_read', ('search_crm',), 'quick'),
    ('projects_read', ('get_projects',), 'quick'),
    ('tasks_read', ('get_tasks',), 'quick'),
    ('weather', ('get_weather',), 'quick'),
    ('web_search', ('web_search',), 'quick'),
    ('earlier_research', ('research_history',), 'quick'),
    ('read_page', ('browse_page',), 'quick'),
    ('maps', ('maps_lookup',), 'quick'),
    ('read_image', ('read_image',), 'quick'),
    ('read_video', ('read_video',), 'long'),
    ('transcribe', ('transcribe_audio', 'transcribe_recording'), 'long'),
    ('recall', ('recall',), 'quick'),
    ('draft_message', ('draft_message',), 'quick'),
    ('make_picture', ('create_image',), 'quick'),
    ('make_video', ('edit_video',), 'long'),
    ('create_document', ('create_document',), 'think'),
    ('create_spreadsheet', ('create_spreadsheet',), 'think'),
    ('payment_details', ('prepare_payment_details',), 'quick'),
    ('remember', ('remember',), 'quick'),
    ('long_work', ('start_background_work',), 'long'),
    ('work_out_sums', ('calculate',), 'instant'),
    ('calendar_block', ('add_calendar_block',), 'quick'),
    ('create_task', ('create_task',), 'quick'),
    ('customer_save', ('save_customer',), 'quick'),
    ('delete_email', ('delete_email',), 'quick'),
    ('send_email', ('send_email',), 'quick'),
    ('forget', ('forget',), 'quick'),
]
BUILTIN = ('stop_work', 'steer_work', 'work_status')
EXEMPT = frozenset({'note_plan', 'cannot_do', 'what_is_available'})
FIELDS = {'key', 'label', 'status', 'reason_code', 'way_forward_key', 'no_referral', 'tools', 'time_class', 'needs',
          'connection'}
STATUSES = {'yes', 'needs_connection', 'switched_off', 'not_in_plan', 'planned', 'never'}
REASONS = {None, 'not_connected', 'mode_off', 'paused', 'operator_off', 'owner_only', 'not_in_plan', 'not_built', 'never'}
WAY = {('needs_connection', 'not_connected'): 'ability.way.connect', ('switched_off', 'mode_off'): 'ability.way.switch_on',
       ('switched_off', 'paused'): 'ability.way.unpause', ('switched_off', 'operator_off'): 'ability.way.not_now',
       ('not_in_plan', 'not_in_plan'): 'ability.way.upgrade', ('planned', 'not_built'): 'ability.way.planned',
       ('never', 'never'): 'ability.way.never', ('yes', None): None,
       ('switched_off', 'owner_only'): 'ability.way.owner_only', ('switched_off', 'not_set_up'): 'ability.way.not_set_up'}
TOOLS_OF = {k: tools for k, tools, _ in ABILITIES}
OUTWARD = {k for k, tools, _ in ABILITIES if any(kinds.KINDS[BY_NAME[t].kind].outward for t in tools)}


def inputs(**over) -> dict:
    """The inputs of `derive` (P2-SPEC section 4): a business with every source on and nothing absent."""
    base = {'modes': kinds.default_modes(), 'paused': False, 'absent': [],
            'flags': {'agent_web_search': True, 'agent_page_reading': True}, 'connections': [], 'plan': None,
            'chat': True, 'owner': True}
    base.update(over)
    base['absent'] = sorted(base['absent'])
    return base


def by_key(rows) -> dict:
    return {r['key']: r for r in rows}


# ------------------------------------------------------------------ 1. the closed list and the row schema

def test_p2_closed_list_and_row_schema():
    """Proves (CONTRACT 7.1, P2-SPEC 1 and 2): the rows are exactly the closed list in its order, then the built-ins,
    then planned.json; every row has exactly the ten fields with their types and allowed values; tools, time class,
    needs (recipient from ToolSpec.recipients) and connection as the page says."""
    ab = feature('services.brain.abilities', 'derive')
    planned = data_file('planned.json')
    assert isinstance(planned.get('rows'), list)
    rows = ab.derive(inputs())
    expected = [k for k, _, _ in ABILITIES] + list(BUILTIN) + [r['key'] for r in planned['rows']]
    assert [r['key'] for r in rows] == expected
    for r in rows:
        assert set(r) == FIELDS, (r.get('key'), sorted(set(r) ^ FIELDS))
        assert isinstance(r['label'], str) and 1 <= len(r['label']) <= 60
        assert r['status'] in STATUSES and r['reason_code'] in REASONS
        assert isinstance(r['no_referral'], bool) and r['no_referral'] == (r['status'] in ('planned', 'never'))
        assert r['time_class'] in ('instant', 'quick', 'think', 'long')
        assert isinstance(r['tools'], list) and isinstance(r['needs'], list)
        assert (r['connection'] is None) == (r['status'] != 'needs_connection')
    rows = by_key(rows)
    for key, tools, time_class in ABILITIES:
        assert rows[key]['tools'] == list(tools) and rows[key]['time_class'] == time_class
        wants = ['recipient'] if any(BY_NAME[t].recipients and BY_NAME[t].kind == 'send' for t in tools) else []
        assert rows[key]['needs'] == wants, key
    for key in BUILTIN:
        assert rows[key]['tools'] == [] and rows[key]['status'] == 'yes' and rows[key]['time_class'] == 'instant'
    assert 'move_money' not in rows
    # a planned row (a tool the connection lacks) never refers the person elsewhere
    planned_rows = by_key(ab.derive(inputs(absent=['create_image'])))
    assert planned_rows['make_picture']['status'] == 'planned' and planned_rows['make_picture']['no_referral'] is True


# ------------------------------------------------------------------ 2. every tool in exactly one row

def test_p2_every_catalog_tool_in_exactly_one_row():
    """Proves (CONTRACT 7.1 "every tool belongs to exactly one ability"; P2-SPEC 2 and 4): every catalog tool but the
    three bookkeeping tools is in exactly one row; tool_facts is the one reader of kind, ability, time class and needs
    per tool, and agrees with the rows."""
    ab = feature('services.brain.abilities', 'derive', 'tool_facts')
    names = [t for _, tools, _ in ABILITIES for t in tools]
    assert len(names) == len(set(names))
    assert set(names) == {t.name for t in CATALOG} - EXEMPT
    facts = ab.tool_facts()
    assert set(facts) == set(names)
    rows = by_key(ab.derive(inputs()))
    for key, tools, time_class in ABILITIES:
        for t in tools:
            # S18 - B6-P1: the facts are the tool's own contract (its time class, not its row's; the row keeps its
            # own, asserted above); the other contract fields are B6's (test_b6_contracts.py)
            assert {k: facts[t][k] for k in ('kind', 'ability', 'time_class', 'needs')} == {
                'kind': BY_NAME[t].kind, 'ability': key, 'time_class': BY_NAME[t].time_class,
                'needs': rows[key]['needs']}, t
    in_rows = [t for r in rows.values() for t in r['tools']]
    assert sorted(in_rows) == sorted(names)


# ------------------------------------------------------------------ 3. the status table (P2-SPEC 2.1)

def _modes(**set_):
    m = kinds.default_modes()
    m.update(set_)
    return m


STATUS_CASES = [
    # (id, inputs, {key: (status, reason_code, connection)}); every row not named must be yes (move_money never)
    ('nothing absent', inputs(), {}),
    ('no connector for pictures', inputs(absent=['create_image']), {'make_picture': ('planned', 'not_built', None)}),
    ('mailbox not connected', inputs(absent=['search_email', 'read_email']),
     {'read_email': ('needs_connection', 'not_connected', 'google')}),
    ('one tool of a row absent', inputs(absent=['read_email']),
     {'read_email': ('needs_connection', 'not_connected', 'google')}),
    ('web search switched off by the operator',
     inputs(absent=['web_search', 'browse_page'], flags={'agent_web_search': False, 'agent_page_reading': True}),
     {'web_search': ('switched_off', 'operator_off', None), 'read_page': ('switched_off', 'operator_off', None)}),
    ('page reading switched off by the operator',
     inputs(absent=['browse_page'], flags={'agent_web_search': True, 'agent_page_reading': False}),
     {'read_page': ('switched_off', 'operator_off', None)}),
    ('absent with every flag on is not built', inputs(absent=['web_search']),
     {'web_search': ('planned', 'not_built', None)}),
    ('mode off beats absent', inputs(modes=_modes(record='off'), absent=['create_task']),
     {key: ('switched_off', 'mode_off', None) for key in ('create_task', 'customer_save', 'calendar_block')}),
    ('calendar not connected', inputs(absent=['get_calendar', 'get_free_busy', 'add_calendar_block']),
     {'calendar_read': ('needs_connection', 'not_connected', 'google'),
      'calendar_block': ('needs_connection', 'not_connected', 'google')}),
    ('one calendar read tool absent', inputs(absent=['get_calendar']),
     {'calendar_read': ('needs_connection', 'not_connected', 'google')}),
    ('a member with Google connected', inputs(owner=False),
     {key: ('switched_off', 'owner_only', None) for key in ('read_email', 'calendar_read', 'calendar_block',
                                                              'send_email')}),
    ('reads switched off, money stays never', inputs(modes=_modes(read='off'), absent=['transfer_money']),
     {k: ('switched_off', 'mode_off', None) for k, tools, _ in ABILITIES
      if any(BY_NAME[t].kind == 'read' and not BY_NAME[t].internal for t in tools)}),
    # CONTRACT 18.21 D1: an internal tool (the gate never switches it off, capabilities.compute) skips rule 2
    ('reads switched off, sums still work', inputs(modes=_modes(read='off')),
     {k: ('switched_off', 'mode_off', None) for k, tools, _ in ABILITIES
      if any(BY_NAME[t].kind == 'read' and not BY_NAME[t].internal for t in tools)} | {
         'work_out_sums': ('yes', None, None)}),
    # the gate's order: absent is decided before the pause
    ('absent before paused', inputs(paused=True, absent=['search_email', 'read_email', 'create_image']),
     {k: ('switched_off', 'paused', None) for k in OUTWARD} | {
         'read_email': ('needs_connection', 'not_connected', 'google'),
         'make_picture': ('planned', 'not_built', None)}),
]


@pytest.mark.parametrize('case', STATUS_CASES, ids=[c[0] for c in STATUS_CASES])
def test_p2_status_derivation(case):
    """Proves (CONTRACT 7.1 "yes only when the gate would run its tools"; P2-SPEC 2.1): per tool the first rule that
    holds (money never, mode off, operator flag, connectable, not built, paused, plan, yes); a row is yes only when
    every tool is, else the first status of never, planned, not_in_plan, needs_connection, switched_off its tools
    have, with that tool's reason and connection."""
    ab = feature('services.brain.abilities', 'derive')
    _, given, expect = case
    rows = by_key(ab.derive(given))
    for key, r in rows.items():
        if key in expect:
            status, reason, connection = expect[key]
        elif key == 'move_money':
            status, reason, connection = 'never', 'never', None
        else:
            status, reason, connection = 'yes', None, None
        assert (r['status'], r['reason_code'], r['connection']) == (status, reason, connection), key


def test_p2_paused_switches_off_only_outward_rows():
    """Proves (gate step 3, P2-SPEC 2.1 rule 6): a paused business (unreadable counts as paused) switches off every row
    with an outward tool. Reads and drafts stay available. Money stays blocked."""
    ab = feature('services.brain.abilities', 'derive')
    rows = by_key(ab.derive(inputs(paused=True)))
    for key, r in rows.items():
        if key == 'move_money':
            assert (r['status'], r['reason_code']) == ('never', 'never')
        elif key in OUTWARD:
            assert (r['status'], r['reason_code'], r['way_forward_key']) == ('switched_off', 'paused',
                                                                             'ability.way.unpause'), key
        else:
            assert r['status'] == 'yes', key


# ------------------------------------------------------------------ 4. way forward and the text keys

def test_p2_way_forward_and_text_keys():
    """Proves (attack 33, P2-SPEC 3): the way forward is exactly the key of the status and reason; no_referral on every
    planned and never row; every way key and every label key exists in P2's own text file (P3a takes them later) as
    English text, and the row's label is that text."""
    ab = feature('services.brain.abilities', 'derive')
    words = {k: v for k, v in data_file('en.json').items() if k.startswith('ability.')}   # P3a took them in
    seen = set()
    for _, given, _ in STATUS_CASES + [('paused', inputs(paused=True), {})]:
        for r in ab.derive(given):
            assert r['way_forward_key'] == WAY[(r['status'], r['reason_code'])], r['key']
            seen.add(r['way_forward_key'])
            assert words.get(f"ability.label.{r['key']}") == r['label']
    ways = {v for v in WAY.values() if v}
    assert ways <= set(words), sorted(ways - set(words))
    for key in ways | {k for k in words if k.startswith('ability.label.')}:
        text = words[key]
        assert isinstance(text, str) and text.strip() and text.isascii(), key
    labels = {k for k in words if k.startswith('ability.label.')}
    assert labels == {f'ability.label.{k}' for k, _, _ in ABILITIES} | {f'ability.label.{k}' for k in BUILTIN} | {
        f"ability.label.{r['key']}" for r in data_file('planned.json')['rows']}
    assert set(words) == ways | labels, sorted(set(words) - ways - labels)
    assert {'ability.way.connect', 'ability.way.switch_on', 'ability.way.unpause', 'ability.way.not_now',
            'ability.way.planned'} <= seen


# ------------------------------------------------------------------ 5. lookup_ability

LOOKUPS = [
    ('by key', 'make_picture', 'make_picture'),
    ('by tool name', 'create_image', 'make_picture'),
    ('by label', 'Make a picture', 'make_picture'),
    ('by key with other separators', 'Make-A picture', 'make_picture'),
    ('by tokens', 'transcribe the recording', 'transcribe'),
    ('unknown', 'teleport', None),
]


@pytest.mark.parametrize('case', LOOKUPS, ids=[c[0] for c in LOOKUPS])
def test_p2_lookup_ability(case):
    """Proves (CONTRACT 7.1, attack 32, P2-SPEC 4): an exact key, tool name or label scores first; tokens of 4 letters
    or more match key and tool tokens; at most 5 whole rows; no match is {"known": false} and nothing else."""
    ab = feature('services.brain.abilities', 'derive', 'lookup_ability')
    rows = ab.derive(inputs(absent=['create_image']))
    before = json.dumps(rows, sort_keys=True)
    _, query, first = case
    got = ab.lookup_ability(rows, query)
    assert json.dumps(rows, sort_keys=True) == before, 'lookup changed the rows'
    if first is None and query == 'teleport':
        assert got == {'known': False}
        return
    if first is None:
        assert got.get('known') is True and 1 <= len(got['rows']) <= 5
        return
    assert got['known'] is True and 1 <= len(got['rows']) <= 5
    assert got['rows'][0]['key'] == first and set(got['rows'][0]) == FIELDS
    if first == 'make_picture':
        assert got['rows'][0]['status'] == 'planned'


def test_p2_lookup_ability_bad_queries_and_cap():
    """Proves (P2-SPEC 4): a broad token returns at most 5 rows in a stable order; a query that is not text, empty or
    longer than 200 characters is an error as data, never an exception."""
    ab = feature('services.brain.abilities', 'derive', 'lookup_ability')
    rows = ab.derive(inputs())
    broad = ab.lookup_ability(rows, 'read')
    assert broad['known'] is True and len(broad['rows']) == 5
    assert broad == ab.lookup_ability(rows, 'read')
    assert ab.lookup_ability(rows, '') == {'known': False, 'error': 'query_empty'}
    assert ab.lookup_ability(rows, '   ') == {'known': False, 'error': 'query_empty'}
    assert ab.lookup_ability(rows, None) == {'known': False, 'error': 'query_empty'}
    assert ab.lookup_ability(rows, 42) == {'known': False, 'error': 'query_empty'}
    assert ab.lookup_ability(rows, 'x' * 201) == {'known': False, 'error': 'query_too_long'}


# ------------------------------------------------------------------ 6. the cache key and its events (S4, attack 30)

class FakeSources:
    """The sources of P2-SPEC 2.1 as data; each read counted."""

    def __init__(self, **state):
        self.state = {'modes': kinds.default_modes(), 'paused': False, 'absent': ['search_email', 'read_email'],
                      'flags': {'agent_web_search': True, 'agent_page_reading': True}, 'connections': [],
                      'plan': None, 'owner': True}
        self.state.update(state)
        self.reads = 0

    async def settings(self, ws):
        self.reads += 1
        return {'modes': dict(self.state['modes']), 'paused': self.state['paused']}

    async def paused(self, ws):
        return self.state['paused']

    async def absent(self, ws, person, chat):
        return {t: 'not connected' for t in self.state['absent']}

    async def flags(self, ws):
        return dict(self.state['flags'])

    async def connections(self, ws):
        return [dict(c) for c in self.state['connections']]

    async def plan(self, ws):
        return self.state['plan']

    async def owner(self, ws, person):
        return self.state['owner']


CONNECTED = {'id': '11111111-1111-1111-1111-111111111111', 'provider': 'google', 'services': ['mail'],
             'status': 'connected', 'updated_at': '2026-11-17T10:00:00+00:00'}
EVENTS = [
    ('connection made', {'connections': [CONNECTED], 'absent': []}, 'read_email', 'yes'),
    ('connection needs reconnect', {'connections': [dict(CONNECTED, status='needs_reconnect')]}, None, None),
    ('mode switched off', {'modes': _modes(record='off')}, 'create_task', 'switched_off'),
    ('paused', {'paused': True}, 'create_task', 'switched_off'),
    ('operator flag off', {'flags': {'agent_web_search': False, 'agent_page_reading': True},
                           'absent': ['search_email', 'read_email', 'web_search', 'browse_page']},
     'web_search', 'switched_off'),
    ('plan named', {'plan': 'lite'}, None, None),
    ('owner access lost', {'owner': False}, 'calendar_read', 'switched_off'),
]


@pytest.mark.parametrize('event', EVENTS, ids=[e[0] for e in EVENTS])
def test_p2_cache_key_changes_on_every_event(event):
    """Proves (S4, attack 30, P2-SPEC 4.1): read_inputs reads the sources on every get; version is a pure function of
    the inputs (dict order does not matter); every event of 4.1 makes a new version, and the cache serves the new
    status at once (a row that became yes is never served from the cache, a row switched off is never served as yes)."""
    ab = feature('services.brain.abilities', 'read_inputs', 'version', 'Cache')
    _, change, key, status = event
    src = FakeSources()
    cache = ab.Cache(ttl=60.0, clock=lambda: 1000.0)
    first = run(cache.get('ws-a', 'person-1', sources=src))
    v1 = ab.version(run(ab.read_inputs('ws-a', 'person-1', sources=src)))
    assert ab.version(json.loads(json.dumps(run(ab.read_inputs('ws-a', 'person-1', sources=src))))) == v1
    reads = src.reads
    assert run(cache.get('ws-a', 'person-1', sources=src)) == first
    assert src.reads > reads, 'the sources were not read on a get'
    src.state.update(change)
    v2 = ab.version(run(ab.read_inputs('ws-a', 'person-1', sources=src)))
    assert v2 != v1, 'the event did not change the cache key'
    after = by_key(run(cache.get('ws-a', 'person-1', sources=src)))
    if key:
        assert after[key]['status'] == status


def test_p2_cache_per_business_and_invalidate():
    """Proves (attack 76, P2-SPEC 4): two businesses on one process never share rows; invalidate drops a business's
    entries and the next get answers from fresh inputs."""
    ab = feature('services.brain.abilities', 'Cache')
    now = [1000.0]
    cache = ab.Cache(ttl=60.0, clock=lambda: now[0])
    a, b = FakeSources(), FakeSources(absent=[], connections=[CONNECTED])
    rows_a = by_key(run(cache.get('ws-a', 'p', sources=a)))
    rows_b = by_key(run(cache.get('ws-b', 'p', sources=b)))
    assert rows_a['read_email']['status'] == 'needs_connection' and rows_b['read_email']['status'] == 'yes'
    cache.invalidate('ws-a')
    a.state.update(absent=[], connections=[CONNECTED])
    assert by_key(run(cache.get('ws-a', 'p', sources=a)))['read_email']['status'] == 'yes'
    now[0] += 61
    cache.invalidate()
    assert by_key(run(cache.get('ws-b', 'p', sources=b)))['read_email']['status'] == 'yes'


# ------------------------------------------------------------------ 7. the board (CONTRACT 7.2, attack 34)

NOW = datetime(2026, 11, 17, 12, 0, tzinfo=timezone.utc)


def _item(record: MemoryRecord, title: str, *, tainted=False, kind='long') -> str:
    rid = str(uuid.uuid4())
    record.begin(rid, f'do {title}')
    routing = {} if tainted is None else {'tainted': tainted}
    got = record.outcome(rid, {'outcome': 'delegate', 'basis': 'knowledge', 'ack': 'On it.', 'routing': routing,
                               'work': {'kind': kind, 'title': title, 'brief': title}})
    return got['work_item_id']


def _finish(record: MemoryRecord, wid: str, hours_ago: float) -> None:
    record.work_update(wid, {'state': 'failed'})
    record.work[wid]['finished_at'] = (NOW - timedelta(hours=hours_ago)).isoformat()


# ------------------------------------------------------------------ 8. no word lists in P2's modules (I17)

# the words test_i17_no_word_lists allows (state and outcome names of the record, not words of a person)
I17_ALLOWED = {'answer', 'ask', 'cannot', 'control', 'delegate', 'social', 'chat', 'board', 'abilities', 'knowledge',
               'think', 'quick', 'long', 'send', 'post', 'pay', 'money', 'schedule', 'delete', 'stop', 'steer', 'status',
               'text', 'person', 'date', 'time', 'amount', 'choice', 'received', 'answered', 'working', 'done', 'stopped',
               'failed', 'planning', 'running', 'queued', 'paused'}


# ------------------------------------------------------------------ 9. plants the first check found unguarded (18.21)

def test_p2_internal_tools_follow_the_gate():
    """Proves: every tool the gate never switches off (`internal`, capabilities.compute) stays yes
    when its kind's mode is off, so "Read records and the web" off never denies sums."""
    ab = feature('services.brain.abilities', 'derive')
    internal = [k for k, tools, _ in ABILITIES if all(BY_NAME[t].internal for t in tools)]
    assert internal == ['work_out_sums']
    for kind in {BY_NAME[t].kind for k in internal for t in TOOLS_OF[k]}:
        rows = by_key(ab.derive(inputs(modes=_modes(**{kind: 'off'}))))
        for k in internal:
            assert (rows[k]['status'], rows[k]['reason_code']) == ('yes', None), (kind, k)


def test_p2_no_status_depends_on_the_person():
    """Proves (P2-SPEC 2.1 "no status depends on the person"): two people of one business read the same inputs, the
    same version and the same rows."""
    ab = feature('services.brain.abilities', 'read_inputs', 'version', 'Cache')
    src = FakeSources(paused=True, modes=_modes(send='off'))
    one = run(ab.read_inputs('ws-a', 'person-1', sources=src))
    two = run(ab.read_inputs('ws-a', 'person-2', sources=src))
    assert one == two and ab.version(one) == ab.version(two)
    cache = ab.Cache(ttl=60.0, clock=lambda: 1000.0)
    assert run(cache.get('ws-a', 'person-1', sources=src)) == run(cache.get('ws-a', 'person-2', sources=src))


def test_p2_texts_name_no_other_product():
    """Proves (attack 33, P2-SPEC 3): no text of P2's file names a product: the only capitalised words are a
    sentence's first word, the product's own name and the Settings window (a structural rule, no list of names)."""
    words = {k: v for k, v in data_file('en.json').items() if k.startswith('ability.')}
    allowed = {'Kalmex', 'Settings'}
    for key, text in words.items():
        for sentence in text.replace('?', '.').replace('!', '.').split('.'):
            tokens = [t.strip(',;:()') for t in sentence.split()]
            for token in tokens[1:]:
                if token[:1].isupper():
                    assert token in allowed, (key, token)
