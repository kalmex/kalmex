"""The begin trip's paid-call reserve names the provider of the MODEL. The real database functions; no provider, no model, no network."""
from __future__ import annotations

import uuid

import pytest

from db.tests.test_request_record import db, team  # noqa: F401


def _reserve(c, ws, model, named):
    lid = str(uuid.uuid4())
    with c.transaction():
        got = c.execute(
            'select kalmex_private.usage_reserve_own(%s::uuid, %s::uuid, %s, %s, %s, %s, %s, true, 0.05::numeric, '
            '0::numeric, 150::numeric)', (ws, lid, named, model, 'chat.turn', 'chat', 'turn:' + lid)).fetchone()[0]
    row = c.execute('select provider, model, status from public.kalmex_usage_ledger where id = %s', (lid,)).fetchone()
    return got, row


@pytest.mark.parametrize('model,provider', [('claude-sonnet-5-5', 'anthropic'), ('gpt-6.2-sol', 'openai'),
                                            ('gemini-4-hydrogen', 'google'), ('gpt-6.3-astra', 'openai')])
def test_the_ledger_row_names_the_models_provider_whatever_the_caller_says(team, model, provider):
    with db(team['s']) as c:
        got, row = _reserve(c, team['ws'], model, 'anthropic')          # the begin trip's literal
        assert got['outcome'] == 'reserved' and row == (provider, model, 'reserved')


def test_the_begin_trips_list_holds_the_new_models_and_the_prefixes_match_the_catalogue(team):
    with db(team['s']) as c:
        models = c.execute('select models from kalmex_private.front_settings').fetchone()[0]
        assert {'claude-sonnet-5-5', 'gpt-6.2-sol', 'gemini-4-hydrogen', 'gpt-6.3-astra', 'gemini-4-carbon'} <= set(models)
        prefixes = dict(c.execute('select prefix, provider from kalmex_private.provider_prefixes').fetchall())
        assert prefixes == {'claude-': 'anthropic', 'gpt-': 'openai', 'gemini-': 'google'}
    from services.ai import catalog, router
    cat = catalog.default()
    assert prefixes == {prefix: provider for provider in router.KEY_NAMES for prefix in cat.providers[provider]['id_prefixes']}
    for model in cat.models:              # every model of a provider with a key is named by exactly one prefix, its provider's
        provider = cat.provider_of(model)
        if provider in router.KEY_NAMES:
            assert [prefixes[p] for p in prefixes if model.startswith(p)] == [provider], model


# ---- the last bad word of a provider about a business's key ------------------------

import json as _json


def _as(c, person, ws):
    c.execute('set local role authenticated')
    c.execute("select set_config('request.jwt.claims', %s, true)", (_json.dumps(person.claims),))
    c.execute("select set_config('request.headers', %s, true)", (_json.dumps({'x-kalmex-workspace': ws}),))


def test_health_is_written_by_the_server_function_only_and_read_by_members_of_that_business(team):
    import psycopg
    with db(team['s']) as c:
        with c.transaction():                                    # the server (service role) writes
            c.execute('set local role service_role')
            c.execute("select public.kalmex_ai_health_set(%s::uuid, 'openai', 'rejected')", (team['ws'],))
        assert c.execute('select state from public.ai_provider_health where user_id = %s', (team['ws'],)).fetchone() == ('rejected',)
        with c.transaction():                                    # a later word replaces it, a good call clears it
            c.execute('set local role service_role')
            c.execute("select public.kalmex_ai_health_set(%s::uuid, 'openai', 'no_credit')", (team['ws'],))
        assert c.execute('select state from public.ai_provider_health where user_id = %s', (team['ws'],)).fetchone() == ('no_credit',)
        # a member of the business reads its row; a person of another business reads nothing
        with c.transaction():
            _as(c, team['owner'], team['ws'])
            assert c.execute('select count(*) from public.ai_provider_health').fetchone()[0] == 1
        with c.transaction():
            _as(c, team['other'], team['other_ws'])
            assert c.execute('select count(*) from public.ai_provider_health').fetchone()[0] == 0
        # no signed-in person writes it, directly or through the function, in their own business or another
        for who, ws in ((team['owner'], team['ws']), (team['other'], team['ws']), (team['other'], team['other_ws'])):
            with pytest.raises(psycopg.errors.Error):
                with c.transaction():
                    _as(c, who, ws)
                    c.execute("select public.kalmex_ai_health_set(%s::uuid, 'openai', 'ok')", (ws,))
            with pytest.raises(psycopg.errors.Error):
                with c.transaction():
                    _as(c, who, ws)
                    c.execute("insert into public.ai_provider_health (user_id, provider, state) values (%s, 'google', 'rejected')", (ws,))
        with c.transaction():
            c.execute('set local role service_role')
            c.execute("select public.kalmex_ai_health_set(%s::uuid, 'openai', 'ok')", (team['ws'],))
        # a call that worked is written as the good word with its time; only 'clear' deletes the row
        assert c.execute('select state from public.ai_provider_health where user_id = %s', (team['ws'],)).fetchone() == ('ok',)
        for word in ('not_allowed', 'unreachable'):
            with c.transaction():
                c.execute('set local role service_role')
                c.execute("select public.kalmex_ai_health_set(%s::uuid, 'openai', %s)", (team['ws'], word))
            assert c.execute('select state from public.ai_provider_health where user_id = %s', (team['ws'],)).fetchone() == (word,)
        with c.transaction():
            c.execute('set local role service_role')
            c.execute("select public.kalmex_ai_health_set(%s::uuid, 'openai', 'clear')", (team['ws'],))
        assert c.execute('select count(*) from public.ai_provider_health where user_id = %s', (team['ws'],)).fetchone()[0] == 0
        with pytest.raises(psycopg.errors.Error):
            with c.transaction():
                c.execute('set local role service_role')
                c.execute("select public.kalmex_ai_health_set(%s::uuid, 'openai', 'banana')", (team['ws'],))
