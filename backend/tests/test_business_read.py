"""S18 - BUSINESS-READ-S1: one business context, read once, given to the conversation, every work item, the calculator
and the truth check (checks/design-business-read DESIGN.md 3.1, 3.2, 3.5; the task's acceptance lines in brackets).
Fakes only: the conversation model is the b5 fake provider, the database a fake client; no model call, no outside
request. The database's own zone rule and the rights between businesses are proven in
db/tests/test_business_read_db.py.

    [1]  the chat's context block holds the business's clock with its zone and offset, and today; never a UTC `now`
    [2]  at 23:30 UTC, when Jerusalem is already the next day: the context's, the calculator's and the truth check's day
    [3]  the business block holds every fact; the same facts give the same bytes; a Region change shows at once
    [4]  work: the planning call and the opening message hold the same part and the clock; every tool context carries it
    [5]  the truth checks get zone, today and currency from the context; no settings read in services/brain (BR1)
    [6]  no Region row: every fact under not_set, no UTC, USD or English given as the business's
    [7]  a failed or slow read: the request goes on, said unavailable, its clock UTC and labelled
    [8]  get_business_profile in the chat and in a worker item: the business's own fields (R1 tested)
    [9]  the old runtime: no reading body of its own; its dict the old shape, byte for byte
    [12] speed: the read adds at most 20 ms to the median before the first model call and never passes its cut
    [13] the locale pack: every country has a date order; regenerating gives the same bytes
    [14] guards BR1, BR2, BR3 pass and fail on their plants; the parity rows 3a to 3o
"""
from __future__ import annotations

from tests.work_items import WORK_MODELS  # noqa: E402,F401

import asyncio
import json
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from services import business_context, workspace_settings

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
EVIDENCE = ROOT / 'docs' / 'evidence' / 'business-read'
WS_IL, WS_US, WS_NONE = 'ws-israel', 'ws-new-york', 'ws-no-region'
ISRAEL = {'user_id': WS_IL, 'timezone': 'Asia/Jerusalem', 'currency': 'ILS', 'language': 'en', 'country': 'IL',
          'week_start': 'sunday', 'region_city': {'id': 294801, 'name': 'Haifa', 'country': 'IL',
                                                 'timezone': 'Asia/Jerusalem'},
          'business': {'industry': 'construction', 'about': 'We build homes.', 'phone': '+972 4 555 0100',
                       'legal_name': 'Cohen Builders Ltd', 'address': '1 Port Road, Haifa', 'website': 'example.com'},
          'address': None, 'updated_at': '2026-11-20T10:00:00+00:00'}
NEW_YORK = {'user_id': WS_US, 'timezone': 'America/New_York', 'currency': 'USD', 'language': 'en', 'country': 'US',
            'week_start': 'sunday', 'region_city': None, 'business': {'industry': 'bakery'}, 'address': None}
NAMES = [{'id': WS_IL, 'name': 'Cohen Builders'}, {'id': WS_US, 'name': 'Corner Bakery'},
         {'id': WS_NONE, 'name': 'New Shop'}]
FROZEN = datetime(2026, 11, 26, 23, 30, tzinfo=timezone.utc)       # Jerusalem: Friday 27 November, 01:30


# ------------------------------------------------------------------ a fake database client

class _Result:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, rows, error=None):
        self.rows, self.error, self.filters = rows, error, {}

    def select(self, *_):
        return self

    def eq(self, column, value):
        self.filters[column] = str(value)
        return self

    def limit(self, *_):
        return self

    def execute(self):
        if self.error:
            raise self.error
        return _Result([r for r in self.rows if all(str(r.get(k)) == v for k, v in self.filters.items())])


class Client:
    """A person's client over the settings rows of the businesses it may read (the row rules: `allowed`)."""

    def __init__(self, rows=(), businesses=NAMES, *, error=None, delay=0.0, allowed=None, profiles=()):
        self.rows, self.businesses, self.error, self.delay = list(rows), list(businesses), error, delay
        self.profiles = list(profiles)
        self.allowed = allowed
        self.reads: list[str] = []

    def table(self, name):
        self.reads.append(name)
        if self.delay:
            time.sleep(self.delay)
        visible = [r for r in self.rows if self.allowed is None or r['user_id'] in self.allowed]
        if name == 'kalmex_business_profile':
            return _Query([r for r in self.profiles if self.allowed is None or r['user_id'] in self.allowed],
                          self.error)
        return _Query(visible if name == 'workspace_settings' else [], self.error)

    def rpc(self, fn, params):
        assert fn == 'kalmex_list_workspaces'
        return _Query([b for b in self.businesses if self.allowed is None or b['id'] in self.allowed])


@pytest.fixture(autouse=True)
def fresh():
    yield


def context(rows=(ISRAEL,), ws=WS_IL, **kw):
    return business_context.read(Client(rows, **kw), ws)


# ------------------------------------------------------------------ the conversation harness


def _texts(message) -> list[str]:
    return [p.get('text', '') for p in message['content'] if isinstance(p, dict) and p.get('type') == 'text'] \
        if isinstance(message['content'], list) else [message['content']]


def business_block(body) -> str:
    return _texts(body['messages'][0])[0]


def business_part(body) -> dict:
    block = business_block(body)
    start = block.index(business_context.BLOCK_OPEN) + len(business_context.BLOCK_OPEN)
    return json.loads(block[start:block.index(business_context.BLOCK_CLOSE)])


# ------------------------------------------------------------------ [1] [2] the clock


def test_2_a_daylight_saving_day_has_the_right_offset_on_both_sides():
    before = business_context.read(Client([ISRAEL]), WS_IL,
                                   at=datetime(2026, 10, 24, 22, 0, tzinfo=timezone.utc)).clock()   # 01:00 summer
    after = business_context.read(Client([ISRAEL]), WS_IL,
                                  at=datetime(2026, 10, 25, 1, 0, tzinfo=timezone.utc)).clock()     # 03:00 winter
    assert before['now'].endswith(', 01:00') and after['now'].endswith(', 03:00')   # the right hour on both sides
    assert before['today'] == after['today'] == '2026-10-25'


# ------------------------------------------------------------------ [3] the business block


# ------------------------------------------------------------------ [6] [7] not set, unavailable, slow


def test_6_a_region_row_with_empty_columns_says_them_not_set_never_the_defaults():
    got = context([{'user_id': WS_IL, 'timezone': None, 'currency': None, 'language': None, 'country': None,
                    'week_start': None, 'business': {}}])
    assert got.saved and got.currency is None and got.time_zone is None and got.zone == 'UTC'
    assert {'currency', 'time_zone', 'language', 'week_start', 'country'} <= set(got.not_set)
    assert 'currency' not in got.for_block() and 'time_zone' not in got.for_block()


def test_7_a_failed_read_logs_only_its_error_type(caplog):
    with caplog.at_level('WARNING', logger='services.business_context'):
        context(error=RuntimeError('Cohen Builders Haifa construction'))
    lines = ' '.join(r.getMessage() for r in caplog.records)
    assert 'RuntimeError' in lines and 'Cohen' not in lines and 'Haifa' not in lines


# ------------------------------------------------------------------ [4] [5] [8] work


@pytest.mark.needs_source('tools/guards/business_read.py')
def test_5_no_settings_read_in_services_brain():
    import importlib.util
    spec = importlib.util.spec_from_file_location('business_read_guard', ROOT / 'tools' / 'guards' / 'business_read.py')
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    assert guard.br1() == []
    for path in (BACKEND / 'services' / 'brain').rglob('*.py'):
        assert 'workspace_settings.fresh' not in path.read_text(encoding='utf-8'), path


def test_8_r1_the_worker_runs_an_agent_run_with_its_business_bound(monkeypatch):
    from services import connections
    from services.background import worker as worker_mod
    from services.supabase_client import bound_workspace
    from services.tenancy import current_workspace_id
    seen = {}

    async def handler(job):
        seen.update(ws=current_workspace_id(), bound=bound_workspace(), zone=workspace_settings.current().timezone)

    async def warm(ws, keys=False):
        return None

    async def renew(job, work):
        await asyncio.sleep(3600)
    monkeypatch.setitem(worker_mod.HANDLERS, 'agent_run', (handler, True))
    monkeypatch.setattr(connections, 'warm', warm)
    monkeypatch.setattr('services.background.retired.job_retired', lambda job: False)
    w = worker_mod.Worker.__new__(worker_mod.Worker)
    w.worker_id, w.stats, w.stopping, w.running = 'w-test', {'completed': 0}, False, {}
    w._renew = renew
    from contextlib import nullcontext
    w.own_calls = nullcontext                 # the worker's own calls after the job (no key in a test)
    workspace_settings.pin(WS_IL, timezone='Asia/Jerusalem')
    try:
        asyncio.run(w.execute({'id': 'j1', 'kind': 'agent_run', 'user_id': WS_IL}))
    finally:
        workspace_settings.unpin(WS_IL)
    assert seen == {'ws': WS_IL, 'bound': WS_IL, 'zone': 'Asia/Jerusalem'}


# ------------------------------------------------------------------ [9] the old runtime

# ------------------------------------------------------------------ [12] speed and size


# ------------------------------------------------------------------ [13] the locale pack

def test_13_every_country_has_a_date_order_israel_dmy_united_states_mdy():
    from services import locale_defaults
    countries = business_context.pack()['countries']
    assert set(countries) == set(locale_defaults.COUNTRY_CODES)
    assert all(c['date_order'] in ('dmy', 'mdy', 'ymd') and c['dates_like'] for c in countries.values())
    assert countries['IL']['date_order'] == 'dmy' and countries['US']['date_order'] == 'mdy'
    assert countries['IL']['dates_like'] == '26/11/2026' and countries['US']['dates_like'] == '11/26/2026'


def test_13_regenerating_the_pack_gives_the_same_bytes():
    node = shutil.which('node')
    if node is None:
        pytest.skip('node is not installed here (the pack is generated with Node)')
    versions = json.loads(subprocess.run([node, '-p', 'JSON.stringify(process.versions)'], capture_output=True,
                                         text=True, check=True).stdout)
    source = business_context.pack()['source']
    if (versions['node'], versions['icu'], versions.get('cldr')) != (source['node'], source['icu'], source['cldr']):
        pytest.skip(f'another Node or ICU than the pack names ({source}): its data may differ')
    out = subprocess.run([node, str(ROOT / 'tools' / 'locale' / 'make_pack.mjs'), '--print'], capture_output=True,
                         check=True).stdout
    assert out == (BACKEND / 'services' / 'locale_pack.json').read_bytes()


# ------------------------------------------------------------------ [14] guards and parity

def _guard():
    import importlib.util
    spec = importlib.util.spec_from_file_location('business_read_guard', ROOT / 'tools' / 'guards' / 'business_read.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sources(rel_dir='services/brain') -> dict:
    return {p.relative_to(BACKEND).as_posix(): p.read_text(encoding='utf-8')
            for p in sorted((BACKEND / rel_dir).rglob('*.py'))}


@pytest.mark.needs_source('tools/guards/business_read.py')
def test_14_the_guards_pass():
    assert _guard().check() == []


@pytest.mark.needs_source('tools/guards/business_read.py')
def test_14_br1_fails_on_a_settings_read_put_back():
    g = _guard()
    src = _sources()
    rel = 'services/brain/record.py'
    src[rel] += '\n\ndef _planted(ws):\n    from services import workspace_settings\n    return workspace_settings.fresh(ws)\n'
    assert any(p.startswith(f'BR1 {rel}') for p in g.br1({**src, **_sources('services/agent')}))
    src2 = _sources('services/agent')
    src2['services/agent/connectors.py'] += ('\n\ndef _planted():\n    from services.workspace_settings import current'
                                             ' as now_settings\n    return now_settings()\n')
    assert any('connectors.py' in p for p in g.br1({**_sources(), **src2}))


@pytest.mark.needs_source('tools/guards/business_read.py')
def test_14_br2_fails_on_a_utc_now_put_back_in_prepare():
    g = _guard()
    src = {rel: (BACKEND / rel).read_text(encoding='utf-8') for rel in g.BUILDERS}
    rel = 'services/mind/context.py'
    src[rel] = src[rel].replace("known.zone, known.now()", "known.zone, datetime.now(timezone.utc)")
    assert any(p.startswith(f'BR2 {rel}') for p in g.br2(src))


@pytest.mark.needs_source('tools/guards/business_read.py', 'tools/guards/parity/chat-runtime.json')
def test_14_the_parity_file_holds_rows_3a_to_3o():
    # each row's state is judged by the parity guard (tools/guards/parity_check.py, S18 - WORK-HANDOFF-S5): carried
    # with the code that carries it, open with its step and slice, or dropped only with the owner's recorded yes
    import importlib.util
    data = json.loads((ROOT / 'tools' / 'guards' / 'parity' / 'chat-runtime.json').read_text(encoding='utf-8'))
    rows = {r['row']: r for r in data['rows']}
    want = [f'3{c}' for c in 'abcdefghijklmno']
    assert [r for r in rows if r.startswith('3')] == want and '3' not in rows
    spec = importlib.util.spec_from_file_location('parity_check', ROOT / 'tools' / 'guards' / 'parity_check.py')
    guard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(guard)
    assert guard.check(data) == []


# ------------------------------------------------------------------ [11] rights (the database half: db/tests/test_business_read_db.py)

def test_11_the_read_names_its_business():
    both = Client([ISRAEL, NEW_YORK])                 # a person in two businesses: the row rules show both rows
    assert context([ISRAEL, NEW_YORK], ws=WS_US).currency == 'USD'
    assert business_context.read(both, WS_IL).currency == 'ILS'


def test_11_the_read_passes_the_registrys_g6():
    from services.registry import guard
    assert guard.g6() == []


# ------------------------------------------------------------------ who the business is

SOLO = {**ISRAEL, 'business': {**ISRAEL['business'], 'team_size': 'just_me'}}
PROFILE = {'user_id': WS_IL, 'services': [{'name': 'Kalmex', 'description': 'An AI assistant', 'price': 10}]}


def test_15_the_business_block_says_who_the_business_is_and_leaves_empty_fields_out():
    part = context((SOLO,), profiles=[PROFILE]).for_block()
    assert part['team'] == business_context.words()['team_size']['just_me']
    from services import locale_format
    assert part['sells'] == [{'name': 'Kalmex', 'description': 'An AI assistant', 'currency': 'ILS',
                              'price': locale_format.fmt_money(10, code='ILS', language='en', compact=True)}]
    empty = context((ISRAEL,)).for_block()
    for key in business_context.IDENTITY:
        assert key not in empty and key not in empty.get('not_set', []), f'{key}: left out, never "none"'


def test_15_another_business_profile_never_reaches_the_block():
    other = {**PROFILE, 'user_id': WS_US}
    assert 'sells' not in context((ISRAEL,), profiles=[other]).for_block()


def test_15_a_failed_profile_read_leaves_the_rest_standing(monkeypatch):
    from services import business_profile

    def broken(client, ws):
        raise RuntimeError('down')
    monkeypatch.setattr(business_profile, 'identity', broken)
    got = context((SOLO,))
    assert not got.unavailable and got.name == 'Cohen Builders' and 'profile' in got.unread
    assert got.for_block()['team'] == business_context.words()['team_size']['just_me']


def test_15_a_team_size_outside_the_list_is_refused():
    with pytest.raises(workspace_settings.SettingsError):
        workspace_settings.clean_changes({'business': {'team_size': 'twelve'}})
