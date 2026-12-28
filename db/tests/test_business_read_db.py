"""S18 - BUSINESS-READ-S1 against the real database (migrations, PostgREST, the test site's row rules): the business
context's zone is the database's own zone rule for every stored shape, and the context is read with the asker's own
rights (checks/design-business-read DESIGN.md 3.1, 3.2; the task's acceptance lines 10 and 11).

    [10] the context's zone equals kalmex_private.business_zone (the database's rule) for a valid name, an unknown name,
         UTC+3, EST5EDT, empty and malformed; and the two rules agree on every name the database knows
    [11] two businesses, an owner and a member in each, and one person in both: a member reads their business's
         context; a person of business B, through the chat (the role's own read with the record's client) and through
         work (the job's bound client), never gets business A's; a person of both gets each business's own

Fakes only for the model (none is called); no outside request.
"""
from __future__ import annotations

import asyncio
import json
import uuid

import psycopg
import pytest
from psycopg.rows import dict_row

SHAPES = {'valid': 'Asia/Jerusalem', 'unknown': 'Mars/Olympus_Mons', 'offset': 'UTC+3', 'posix': 'EST5EDT',
          'empty': None, 'blank': '', 'malformed': 'Asia//Jerusalem; x', 'lowercase': 'asia/jerusalem'}


def member_of(s, ws, role='member', person=None):
    p = person or s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                  (ws, p.user_id, role))
    return p


@pytest.fixture(scope='module')
def world(app_stack):
    s = app_stack
    owner_a, wa = s.owner_with_workspace('Region A Builders')
    owner_b, wb = s.owner_with_workspace('Region B Bakery')
    member_a, member_b = member_of(s, wa), member_of(s, wb)
    both = member_of(s, wb, person=member_of(s, wa))
    r = s.call('PUT', '/workspace/settings', owner_a.token, wa, json={
        'timezone': 'Asia/Jerusalem', 'currency': 'ILS', 'language': 'en', 'country': 'IL', 'week_start': 'sunday',
        'business': {'industry': 'construction', 'legal_name': 'Port Builders Ltd', 'phone': '+972 4 555 0100'},
        'address': {'street': '19 Port Road', 'city': 'Haifa', 'country': 'IL'}})
    assert r.status_code == 200, r.text
    r = s.call('PUT', '/workspace/settings', owner_b.token, wb, json={
        'timezone': 'America/New_York', 'currency': 'USD', 'language': 'en', 'country': 'US',
        'business': {'industry': 'bakery'}})
    assert r.status_code == 200, r.text
    return {'s': s, 'wa': wa, 'wb': wb, 'owner_a': owner_a, 'owner_b': owner_b, 'member_a': member_a,
            'member_b': member_b, 'both': both}


def person_client(person, ws):
    from services.supabase_client import RequestAccess
    return RequestAccess(person.token, ws, '/test').client()


def read_as(person, ws, asked=None):
    """The business context of `asked` (default `ws`) read the way a request of `person` in business `ws` reads it:
    inside the request's scope, with the person's own client."""
    from services import business_context
    from services.supabase_client import RequestAccess, request_access
    access = RequestAccess(person.token, ws, '/test')
    with request_access(access):
        return business_context.read(access.client(), asked or ws)


# ------------------------------------------------------------------ [10] the zone rule

def _timezone_check(c) -> str:
    return c.execute("select conname from pg_constraint where conrelid = 'public.workspace_settings'::regclass "
                     "and contype = 'c' and pg_get_constraintdef(oid) like '%timezone%' limit 1").fetchone()['conname']


@pytest.mark.parametrize('shape', sorted(SHAPES))
def test_10_the_contexts_zone_is_the_databases_zone_rule_for_every_stored_shape(world, shape):
    """Each shape stored as it is (the column's own check is dropped inside the test's transaction, so even a value it
    refuses today is compared: a row written before the check, or by a later migration), then rolled back."""
    from services import business_context, workspace_settings
    wa = world['wa']
    with psycopg.connect(world['s'].stack.dsn()) as c:
        c.row_factory = dict_row
        with c.transaction(force_rollback=True):
            c.execute(f'alter table public.workspace_settings drop constraint {_timezone_check(c)}')
            c.execute('update public.workspace_settings set timezone = %s where user_id = %s', (SHAPES[shape], wa))
            db_zone = c.execute('select kalmex_private.business_zone(%s) as z', (wa,)).fetchone()['z']
            row = c.execute('select * from public.workspace_settings where user_id = %s', (wa,)).fetchone()
    raw = {k: row.get(k) for k in ('timezone', 'currency', 'language', 'country', 'week_start')}
    got = business_context.build(wa, workspace_settings.from_row(wa, row), saved=True, raw=raw, name=None,
                                 at=business_context._utcnow())
    assert got.zone == db_zone, f'{shape}: the context says {got.zone}, the database {db_zone}'
    assert (got.time_zone is None) == (db_zone == 'UTC' and SHAPES[shape] != 'UTC'), shape
    if got.time_zone is None:
        assert 'time_zone' in got.not_set and 'never set its region' in got.clock()['now']


def test_10_the_two_rules_agree_on_every_name_the_database_knows(world):
    from services import business_context
    with psycopg.connect(world['s'].stack.dsn()) as c:
        names = [r[0] for r in c.execute('select name from kalmex_private.zone_names')]
    names = [n for n in names if n != 'posixrules']      # Ubuntu lists this file of its time zone data; it is no zone, and the settings refuse it
    differ = sorted(n for n in names if business_context.zone_of(n) != n)
    assert differ == [], f'{len(differ)} zone names the database knows and the context refuses: {differ[:20]}'
    from services import workspace_settings
    only_here = sorted(workspace_settings.zones() - set(names))
    assert only_here == [], f'{len(only_here)} zone names the context accepts and the database does not: {only_here[:20]}'


# ------------------------------------------------------------------ [11] rights

def test_11_a_member_reads_their_businesss_context(world):
    got = read_as(world['member_a'], world['wa'])
    assert (got.country, got.currency, got.time_zone, got.name) == ('IL', 'ILS', 'Asia/Jerusalem', 'Region A Builders')
    assert got.field == 'construction' and not got.unavailable
    assert got.registered['legal_name'] == 'Port Builders Ltd' and got.registered['phone'] == '+97245550100'
    assert got.registered['address']['street'] == '19 Port Road'


def test_11_a_person_of_b_never_gets_as_context(world):
    wa, wb = world['wa'], world['wb']
    for person in ('owner_b', 'member_b'):
        own = read_as(world[person], wb)
        assert (own.country, own.currency, own.name) == ('US', 'USD', 'Region B Bakery'), person
        # asking for A from inside B (the header names B): the row rules show nothing of A
        other = read_as(world[person], wb, asked=wa)
        assert not other.saved and other.country is None and other.currency is None and other.name is None, person
        assert not any(other.registered.values()), person
        assert 'ILS' not in json.dumps(other.for_block()) and 'Builders' not in json.dumps(other.for_block())
        # naming A in the request itself: the database refuses the person (not a member of A)
        named = read_as(world[person], wa)
        assert not named.saved and named.country is None and named.name is None, person


def test_11_one_person_in_two_businesses_gets_each_businesss_own(world):
    a = read_as(world['both'], world['wa'])
    b = read_as(world['both'], world['wb'])
    assert (a.country, a.currency, a.name) == ('IL', 'ILS', 'Region A Builders')
    assert (b.country, b.currency, b.name) == ('US', 'USD', 'Region B Bakery')


def test_11_through_the_chat_the_role_reads_with_the_records_own_client(world):
    """The conversation's own read (Role without a context function: the record's client), as the route builds it
    (routers/brain_v2.py _record: DbRecord(get_supabase(), ...), the person's token)."""
    from services import business_context
    from services.brain.record import DbRecord
    from services.supabase_client import RequestAccess, request_access
    wb = world['wb']
    access = RequestAccess(world['member_b'].token, wb, '/test')
    with request_access(access):
        record = DbRecord(access.client(), wb, str(uuid.uuid4()))
        got = business_context.read(record.client, record.workspace_id)
    assert (got.country, got.currency, got.name) == ('US', 'USD', 'Region B Bakery')
    # the same role over a record that names A (a wrong id): the person's own rights show nothing of A
    with request_access(access):
        record = DbRecord(access.client(), world['wa'], str(uuid.uuid4()))
        wrong = business_context.read(record.client, record.workspace_id)
    assert wrong.country is None and wrong.currency is None and wrong.name is None


def test_11_through_work_the_jobs_bound_client_reads_its_own_business_only(world):
    from services import business_context
    from services.supabase_client import bound_job
    from services.tenancy import workspace_context
    wa, wb = world['wa'], world['wb']
    with bound_job(wb, 'job:work_item'), workspace_context(wb):
        own = business_context.read(None, wb)
        other = business_context.read(None, wa)
    assert (own.country, own.currency, own.name) == ('US', 'USD', 'Region B Bakery')
    assert other.country is None and other.currency is None and other.name in (None, ''), \
        "a job of B reads nothing of A's"


def test_11_the_read_passes_the_registrys_g6():
    from services.registry import guard
    assert guard.g6() == []
