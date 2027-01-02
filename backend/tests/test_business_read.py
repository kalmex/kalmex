"""One business context, read once, given to the conversation, every job and the calculator.
Fakes only: a fake client stands for the database; no model call, no outside request. The database's own zone rule and the
rights between businesses are proven in db/tests/test_business_read_db.py.

    [2]  the day and the offset follow the business's own clock, on both sides of a clock change
    [6]  no Region row: every fact under not_set, no UTC, USD or English given as the business's
    [7]  a failed or slow read: the request goes on, said unavailable, and the log names only the type of the error
    [8]  a job runs with its own business's fields
    [11] a read names its business
    [13] the locale pack: every country has a date order; regenerating gives the same bytes
    [15] the block says who the business is: every set fact, no empty field, never another business's profile
"""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from services import business_context, workspace_settings
from tests import pinned_settings

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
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


# ------------------------------------------------------------------ [1] [2] the clock


def test_2_a_daylight_saving_day_has_the_right_offset_on_both_sides():
    before = business_context.read(Client([ISRAEL]), WS_IL,
                                   at=datetime(2026, 10, 24, 22, 0, tzinfo=timezone.utc)).clock()   # 01:00 summer
    after = business_context.read(Client([ISRAEL]), WS_IL,
                                  at=datetime(2026, 10, 25, 1, 0, tzinfo=timezone.utc)).clock()     # 03:00 winter
    assert before['now'].endswith(', 01:00') and after['now'].endswith(', 03:00')   # the right hour on both sides
    assert before['today'] == after['today'] == '2026-10-25'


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


# ------------------------------------------------------------------ [5] [8] jobs


def test_8_r1_the_worker_runs_a_job_with_its_business_bound(monkeypatch):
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

    async def complete(job_id, worker_id, result):
        seen.update(done=(job_id, worker_id, result))
    monkeypatch.setitem(worker_mod.HANDLERS, 'schedule:chat_memory', handler)
    monkeypatch.setattr(connections, 'warm', warm)
    monkeypatch.setattr(worker_mod.durable_jobs, 'complete', complete)
    w = worker_mod.Worker.__new__(worker_mod.Worker)
    w.worker_id, w.stats, w.stopping, w.running = 'w-test', {'completed': 0}, False, {}
    w._renew = renew
    from contextlib import nullcontext
    w.own_calls = nullcontext                 # the worker's own calls after the job (no key in a test)
    pinned_settings.pin(WS_IL, timezone='Asia/Jerusalem')
    try:
        asyncio.run(w.execute({'id': 'j1', 'kind': 'schedule:chat_memory', 'user_id': WS_IL}))
    finally:
        pinned_settings.unpin(WS_IL)
    assert seen == {'ws': WS_IL, 'bound': WS_IL, 'zone': 'Asia/Jerusalem', 'done': ('j1', 'w-test', {'result': None})}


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

# ------------------------------------------------------------------ [11] rights (the database half: db/tests/test_business_read_db.py)

def test_11_the_read_names_its_business():
    both = Client([ISRAEL, NEW_YORK])                 # a person in two businesses: the row rules show both rows
    assert context([ISRAEL, NEW_YORK], ws=WS_US).currency == 'USD'
    assert business_context.read(both, WS_IL).currency == 'ILS'


# ------------------------------------------------------------------ who the business is

SOLO = {**ISRAEL, 'business': {**ISRAEL['business'], 'team_size': 'just_me'}}
PROFILE = {'user_id': WS_IL, 'services': [{'name': 'Kalmex', 'description': 'An AI assistant', 'price': 10}]}


def test_15_the_business_block_says_who_the_business_is_and_leaves_empty_fields_out():
    part = context((SOLO,), profiles=[PROFILE]).for_block()
    assert part['team'] == business_context.words()['team_size']['just_me']
    from services import locale_format
    assert part['sells'] == [{'name': 'Kalmex', 'description': 'An AI assistant', 'currency': 'ILS',
                              'price': locale_format.fmt_money(10, code='ILS', compact=True)}]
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
