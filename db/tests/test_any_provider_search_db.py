"""Search and money for any provider: the negative suite of `kalmex_private.provider_prefixes` and
`kalmex_private.usage_reserve_own`, and the proof that every writer of the usage ledger names the provider of the MODEL
(migrations 20261215210000 and 20261215210100). The real database functions; no provider, no model, no network.

  1  provider_prefixes: no role has any right on it (every API role, every member role, another business, anon)
  2  the table's own rules: three providers, no empty prefix, one row a prefix
  3  usage_reserve_own: no API role can call it; as the server, every model kind lands under its own provider; an
     unknown model and a model-less call keep the caller's; the old server's call shape (11 arguments) works
  4  a wrong business: its own row, never a row or a replay in another business
  5  every writer: the begin trip, the old and new ledger call, the work open; every kind of call (conversation, summary,
     plan, work, closing, reply check, search) with a GPT or Gemini model and 'anthropic' as the caller's word
"""
from __future__ import annotations

import json
import uuid

import psycopg
import pytest

from db.tests.test_work_rules_db import CALL
from db.tests.test_work_search_reserve_db import running_with
from db.tests.test_work_spend_ledger_db import set_budget
from db.tests.test_planner_db import inputs
from db.tests.test_begin_trip_db import as_server
from db.tests.test_paid_call_work_db import close_call, open_call
from db.tests.test_request_record import as_person, call, db, rest, team  # noqa: F401

ROLES = ('anon', 'authenticated', 'service_role', 'authenticator')
MODELS = [('claude-sonnet-5-5', 'anthropic'), ('claude-haiku-5-5', 'anthropic'), ('claude-opus-5-5', 'anthropic'),
          ('gpt-6.2-sol', 'openai'), ('gpt-6.3-astra', 'openai'), ('gpt-5.6-luna', 'openai'),
          ('gemini-4-hydrogen', 'google'), ('gemini-3.8-flash', 'google')]
KINDS = ['conversation', 'chat.summary', 'work.plan', 'work.do', 'work.close', 'agent_reply_check', 'web_search', 'work.search']
RESERVE_OWN = ('kalmex_private.usage_reserve_own(uuid, uuid, text, text, text, text, text, boolean, numeric, numeric, '
               'numeric, integer, integer)')


def provider_of_row(c, lid):
    return c.execute('select provider, model, user_id from public.kalmex_usage_ledger where id = %s', (lid,)).fetchone()


def reserve_own(c, ws, model, caller, feature='chat.turn', lid=None, short=False):
    lid = lid or str(uuid.uuid4())
    with c.transaction():
        if short:      # the previous release's shape: 11 arguments, the ttl and the attempt left to their defaults
            got = c.execute('select kalmex_private.usage_reserve_own(%s::uuid, %s::uuid, %s, %s, %s, %s, %s, true, '
                            '0.05::numeric, 0::numeric, 150::numeric)',
                            (ws, lid, caller, model, feature, 'chat', 'turn:' + lid)).fetchone()[0]
        else:
            got = c.execute('select kalmex_private.usage_reserve_own(%s::uuid, %s::uuid, %s, %s, %s, %s, %s, true, '
                            '0.05::numeric, 0::numeric, 150::numeric, 600, 1)',
                            (ws, lid, caller, model, feature, 'chat', 'turn:' + lid)).fetchone()[0]
    return lid, got


def denied(fn):
    with pytest.raises(psycopg.Error) as err:
        fn()
    return err.value.sqlstate


# ------------------------------------------------------------------ 1. provider_prefixes: no role has any right
def test_provider_prefixes_no_role_has_any_right_and_no_member_can_read_or_write_it(team):
    t = team
    with db(t['s']) as c:
        for role in ROLES:
            for right in ('select', 'insert', 'update', 'delete', 'truncate', 'references', 'trigger'):
                assert not c.execute('select has_table_privilege(%s, %s, %s)',
                                     (role, 'kalmex_private.provider_prefixes', right)).fetchone()[0], (role, right)
        assert c.execute("select count(*) from information_schema.role_table_grants where table_schema = 'kalmex_private' "
                         "and table_name = 'provider_prefixes' and grantee <> 'postgres'").fetchone()[0] == 0
        for who, ws in (('owner', t['ws']), ('admin', t['ws']), ('member', t['ws']), ('other', t['other_ws'])):
            for sql in ('select * from kalmex_private.provider_prefixes',
                        "insert into kalmex_private.provider_prefixes values ('mistral-', 'google')",
                        "update kalmex_private.provider_prefixes set provider = 'anthropic'",
                        'delete from kalmex_private.provider_prefixes'):
                state = denied(lambda: _as(c, t[who], ws, sql))
                assert state in ('42501', '3F000'), (who, sql, state)
        assert c.execute('select count(*) from kalmex_private.provider_prefixes').fetchone()[0] == 3     # nothing moved
        for sql in ('select * from kalmex_private.provider_prefixes',
                    "update kalmex_private.provider_prefixes set provider = 'anthropic'"):
            for role in ('anon', 'service_role'):
                assert denied(lambda: _role(c, role, sql)) in ('42501', '3F000'), (role, sql)
    answer = rest(t['s'], t['owner'], t['ws'], 'provider_prefixes')
    assert answer.status_code in (401, 403, 404) and 'claude-' not in answer.text      # not exposed by the REST layer


def _as(c, person, ws, sql):
    with as_person(c, person, ws):
        c.execute(sql)


def _role(c, role, sql):
    with c.transaction():
        c.execute(f'set local role {role}')
        c.execute(sql)


def test_provider_prefixes_keep_their_own_rules(team):
    with db(team['s']) as c:
        for sql in ("insert into kalmex_private.provider_prefixes values ('', 'openai')",
                    "insert into kalmex_private.provider_prefixes values ('mistral-', 'mistral')",
                    "insert into kalmex_private.provider_prefixes values ('gpt-', 'google')"):
            with pytest.raises(psycopg.Error):
                with c.transaction():
                    c.execute(sql)
        assert dict(c.execute('select prefix, provider from kalmex_private.provider_prefixes').fetchall()) == {
            'claude-': 'anthropic', 'gpt-': 'openai', 'gemini-': 'google'}


# ------------------------------------------------------------------ 3. usage_reserve_own
def test_usage_reserve_own_no_api_role_can_call_it_and_a_signed_in_person_is_refused(team):
    t = team
    with db(t['s']) as c:
        for role in ROLES + ('public',):
            assert not c.execute('select has_function_privilege(%s, %s, %s)', (role, RESERVE_OWN, 'execute')).fetchone()[0], role
        for who, ws in (('owner', t['ws']), ('admin', t['ws']), ('member', t['ws']), ('other', t['other_ws'])):
            lid = str(uuid.uuid4())
            state = denied(lambda: _as(c, t[who], ws, "select kalmex_private.usage_reserve_own('%s'::uuid, '%s'::uuid, "
                                       "'anthropic', 'gpt-6.2-sol', 'chat.turn', 'chat', 'turn:x', true, 0.05, 0, 150, 600, 1)"
                                       % (ws, lid)))
            assert state in ('42501', '3F000'), (who, state)
            assert provider_of_row(c, lid) is None
        for role in ('anon', 'service_role'):
            assert denied(lambda: _role(c, role, "select kalmex_private.usage_reserve_own(gen_random_uuid(), gen_random_uuid(), "
                                        "'anthropic', 'gpt-6.2-sol', 'f', 's', 'b', true, 0.05, 0, 150, 600, 1)")) in ('42501', '3F000')


@pytest.mark.parametrize('short', [False, True])
@pytest.mark.parametrize('model,provider', MODELS)
def test_usage_reserve_own_the_row_names_the_provider_of_the_model_whatever_the_caller_says(team, model, provider, short):
    with db(team['s']) as c:
        for word in ('anthropic', 'openai', 'google', 'perplexity'):
            lid, got = reserve_own(c, team['ws'], model, word, short=short)
            assert got['outcome'] == 'reserved'
            row = provider_of_row(c, lid)
            # a word that is not a cloud model provider is the caller's own claim for the row; the ledger rule keeps it
            # only when no prefix names the model (here every model has one), so the row is the model's provider
            assert (row[0], row[1], str(row[2])) == (provider, model, str(team['ws'])), (word, row)


@pytest.mark.parametrize('model', ['mistral-large', 'GPT-6.2-SOL', 'llama3:8b', 'my-gpt-6', '', 'claude', 'gemini'])
def test_usage_reserve_own_a_model_with_no_prefix_row_keeps_the_callers_provider(team, model):
    with db(team['s']) as c:
        for word in ('anthropic', 'openai'):
            lid, got = reserve_own(c, team['ws'], model, word)
            assert got['outcome'] == 'reserved' and provider_of_row(c, lid)[0] == word, (model, word)


def test_a_row_of_another_provider_than_the_three_cloud_ones_is_never_relabelled(team):
    """Only the three cloud providers' words are replaced: a local model named like a GPT (gpt-oss) keeps 'local'."""
    t = team
    with db(t['s']) as c:
        lid = str(uuid.uuid4())
        with as_server(c, t['ws']):
            c.execute("select public.reserve_kalmex_usage(%s, %s, 'local', 'gpt-oss:20b', 'conversation', 'chat', %s, true, "
                      "0, 0, 150)", (t['ws'], lid, 'turn:' + lid))
        assert provider_of_row(c, lid)[:2] == ('local', 'gpt-oss:20b')


# ------------------------------------------------------------------ 4. a wrong business
def test_usage_reserve_own_a_wrong_business_gets_its_own_row_and_never_replays_or_reads_another(team):
    t = team
    with db(t['s']) as c:
        lid, got = reserve_own(c, t['ws'], 'gpt-6.2-sol', 'anthropic')
        assert got['outcome'] == 'reserved' and provider_of_row(c, lid)[:2] == ('openai', 'gpt-6.2-sol')
        before = c.execute('select * from public.kalmex_usage_ledger where id = %s', (lid,)).fetchall()
        # the same id asked by another business: refused, nothing of the first changes
        assert denied(lambda: reserve_own(c, t['other_ws'], 'claude-sonnet-5-5', 'anthropic', lid=lid)) == '42501'
        assert c.execute('select * from public.kalmex_usage_ledger where id = %s', (lid,)).fetchall() == before
        # the other business's own id: its row, under its business, with its model's provider
        mine, got = reserve_own(c, t['other_ws'], 'gemini-4-hydrogen', 'anthropic')
        row = provider_of_row(c, mine)
        assert got['outcome'] == 'reserved' and (row[0], str(row[2])) == ('google', str(t['other_ws']))
        # the same business asking again with the same id and another word: the first answer, no second row
        again = reserve_own(c, t['ws'], 'gpt-6.2-sol', 'openai', lid=lid)[1]
        assert again['outcome'] == 'replay'
        assert c.execute('select count(*) from public.kalmex_usage_ledger where id = %s', (lid,)).fetchone()[0] == 1


# ------------------------------------------------------------------ 5. every writer, every kind of call
@pytest.mark.parametrize('kind', KINDS)
@pytest.mark.parametrize('model,provider', [m for m in MODELS if not m[0].startswith('claude')])
def test_the_ledger_call_of_every_kind_names_the_models_provider_not_anthropic(team, model, provider, kind):
    """The server's own ledger call (public.reserve_kalmex_usage: summary, reply check, search, closing, plan, work and
    the reply all go through it) with 'anthropic' as the caller's word, as the old server wrote it."""
    t = team
    with db(t['s']) as c:
        lid = str(uuid.uuid4())
        with as_server(c, t['ws']):
            got = c.execute("select public.reserve_kalmex_usage(%s, %s, 'anthropic', %s, %s, 'chat', %s, true, 0.05, 0, 150)",
                            (t['ws'], lid, model, kind, 'turn:' + lid)).fetchone()[0]
        assert got['outcome'] == 'reserved'
        row = c.execute('select provider, model, feature from public.kalmex_usage_ledger where id = %s', (lid,)).fetchone()
        assert row == (provider, model, kind), row


def test_the_ledger_trigger_is_the_one_rule_and_names_nothing_but_the_catalogues_prefixes(team):
    with db(team['s']) as c:
        src = c.execute("select prosrc from pg_proc where proname = 'ledger_provider_of_model' "
                        "and pronamespace = 'kalmex_private'::regnamespace").fetchone()[0]
        assert 'provider_prefixes' in src and "'anthropic'" in src       # the three cloud words only; no model name in it
        assert 'claude' not in src and 'gpt' not in src and 'gemini' not in src
        assert c.execute("select count(*) from pg_trigger where tgrelid = 'public.kalmex_usage_ledger'::regclass "
                         "and tgname = 'kalmex_ledger_provider_of_model' and not tgisinternal").fetchone()[0] == 1


@pytest.mark.parametrize('model,provider', [m for m in MODELS if not m[0].startswith('claude')])
@pytest.mark.parametrize('usage_has_provider', [True, False])
def test_the_work_open_names_the_models_provider_even_when_the_caller_leaves_it_out(team, model, provider, usage_has_provider):
    """The work's own open (`kalmex_work_reserve_v2`): the usage the caller names holds no provider, or 'anthropic'; the row of a
    work call (plan, work, closing, check, search) names the model's."""
    t = team
    with db(t['s']) as c:
        wid, rid, lease = running_with(c, t, inputs())
        set_budget(c, wid, 5)
        x = str(uuid.uuid4())
        usage = {'model': model, 'feature': 'work.search', 'default_cap': 150}
        if usage_has_provider:
            usage['provider'] = 'anthropic'
        got = open_call(c, t['ws'], wid, lease, x, usage=usage)
        assert got['ledger']['outcome'] == 'reserved', got
        assert provider_of_row(c, x)[:2] == (provider, model)
        close_call(c, t['ws'], wid, lease, x, False)


def test_the_begin_trip_writes_the_models_provider_and_the_old_trips_claude_calls_are_unchanged(team):
    """kalmex_front_begin names 'anthropic' in its call (the previous release too): a Claude model is stored as before,
    a GPT or Gemini model of the trip's list under its own provider; a model off the list is refused as before."""
    t = team
    from db.tests.test_request_record import new_chat
    for model, provider in (('claude-sonnet-5-5', 'anthropic'), ('gpt-6.2-sol', 'openai'), ('gemini-4-hydrogen', 'google')):
        cid = new_chat(t['s'], t['owner'], t['ws'])
        rid, call_id = str(uuid.uuid4()), str(uuid.uuid4())
        body = {'call_id': call_id, 'usd': 0.02, 'model': model}
        with db(t['s']) as c:
            with as_server(c, t['ws']):
                got = call(c, 'kalmex_front_begin', t['ws'], cid, rid, 'Hello', None, None, body, 'h1',
                           str(t['owner'].user_id), '150')
            assert got is not None
            row = provider_of_row(c, call_id)
            assert row is not None and (row[0], row[1]) == (provider, model), (model, row)
    cid = new_chat(t['s'], t['owner'], t['ws'])
    off = str(uuid.uuid4())
    with db(t['s']) as c:
        with pytest.raises(psycopg.Error):
            with as_server(c, t['ws']):
                call(c, 'kalmex_front_begin', t['ws'], cid, str(uuid.uuid4()), 'Hello', None, None,
                     {'call_id': off, 'usd': 0.02, 'model': 'gpt-9-not-in-the-list'}, 'h1', str(t['owner'].user_id), '150')
        assert provider_of_row(c, off) is None
