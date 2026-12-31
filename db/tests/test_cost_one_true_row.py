"""The provider can replace one estimate, on its own row."""
import json
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest

from db.tests.test_begin_trip_db import as_server, team, trip  # noqa: F401
from db.tests.test_two_releases_together_db import CALL, close_call, inputs, open_call, role_item
from db.tests.test_registry_costs_rights import client_of
from db.tests.test_request_record import as_person, call, db, new_chat


def settle(c, t, lid, cost, basis='measured', ref='ref', actor='owner'):
    with as_server(c, t['ws']):
        return call(c, 'settle_kalmex_usage', t['ws'], lid, str(cost), basis, {}, {'usage': 7}, ref, '',
                    t[actor].user_id)


def month(c, ws):
    total = c.execute("select * from kalmex_private.usage_month(%s, date_trunc('month', now())::date)",
                      (ws,)).fetchone()
    assert total == c.execute(
        "select coalesce(sum(cost_usd),0), coalesce(sum(estimate_usd) filter(where status='reserved'),0) "
        "from public.kalmex_usage_ledger where user_id=%s and period=date_trunc('month',now())::date",
        (ws,)).fetchone()
    return total


def readers(t, rid, amount, basis):
    from services import chat_history
    from services.registry import look
    ws, owner = t['ws'], t['owner']
    client = client_of(t, owner)
    ctx = look.Context(client=client, workspace_id=ws, earlier=((rid, 1),))
    answer = json.loads(look.run({'item': 'costs.charges', 'op': 'one', 'of': 'last'}, ctx).content)
    dot = t['s'].call('GET', f'/brain/v2/requests/{rid}/charge', owner.token, ws).json()
    charges = t['s'].call('GET', '/usage/ledger', owner.token, ws).json()['charges']
    charge, = [r for r in charges if r['build'] == f'turn:{rid}']
    for row in (answer['row'], dot, charge):
        assert float(row['cost_usd']) == amount and row['basis'] == basis
    assert chat_history._cost_of(client, ws, {'request_id': rid}) == {'cost_usd': amount, 'cost_basis': basis}


def test_one_row_two_topups_and_late_receipt(team):
    t, ws = team, team['ws']
    rid, lid = str(uuid4()), str(uuid4())
    with db(t['s']) as c:
        before, held = month(c, ws)
        chat = new_chat(t['s'], t['owner'], ws)
        trip(c, t, chat, rid, call_id=lid, usd=0.001)
        tag = 'turn:' + rid
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_server(c, ws):
            call(c, 'reserve_kalmex_usage', ws, lid, tag, 'claude-sonnet-5-5', '2', 150, t['member'].user_id)
        with pytest.raises(psycopg.errors.InvalidParameterValue), as_server(c, ws):
            call(c, 'reserve_kalmex_usage', ws, lid, 'other', 'claude-sonnet-5-5', '2', 150, t['owner'].user_id)
        for target, expected in [(0.002, 'reserved'), (0.004, 'reserved'), (0.002, 'reserved'), (151, 'paused')]:
            with as_server(c, ws):
                assert call(c, 'reserve_kalmex_usage', ws, lid, tag, 'claude-sonnet-5-5',
                            str(target), 150, t['owner'].user_id)['outcome'] == expected
        assert month(c, ws) == (before, held + Decimal('0.004'))
        assert settle(c, t, lid, 0.004, 'estimated')['outcome'] == 'settled'
        readers(t, rid, 0.004, 'estimated')
        stamp = c.execute("select settled_at from public.kalmex_usage_ledger where id=%s", (lid,)).fetchone()[0]
        for ref in ('other', ''):
            assert settle(c, t, lid, 1, ref=ref)['outcome'] == 'already'
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            settle(c, t, lid, 1, actor='member')
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            settle(c, {**t, 'ws': t['other_ws'], 'owner': t['other']}, lid, 1)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), as_person(c, t['owner'], ws):
            call(c, 'settle_kalmex_usage', ws, lid, 1, 'measured', {}, {}, 'ref', '', t['owner'].user_id)
        assert month(c, ws) == (before + Decimal('0.004'), held)
        assert settle(c, t, lid, 0.003)['outcome'] == 'settled'
        readers(t, rid, 0.003, 'measured')
        for basis in ('measured', 'estimated'):
            assert settle(c, t, lid, 1, basis)['outcome'] == 'already'
        assert c.execute("select id::text, cost_usd, basis, receipt->'previous_estimate'->>'cost_usd', "
                         "(receipt->'previous_estimate'->>'settled_at')::timestamptz, receipt->>'usage' "
                         "from public.kalmex_usage_ledger where user_id=%s and build=%s", (ws, tag)).fetchall() == [
            (lid, Decimal('0.003'), 'measured', '0.00400000', stamp, '7')]
        assert month(c, ws) == (before + Decimal('0.003'), held)


def test_racing_measurements_and_work_total(team):
    t, ws = team, team['ws']
    lid = str(uuid4())
    with db(t['s']) as c:
        before, held = month(c, ws)
        wid, rid, lease, _, _ = role_item(c, t)
        open_call(c, ws, wid, lease, lid, payload={**CALL, 'inputs': inputs()})
        close_call(c, ws, wid, lease, lid, True)
        barrier = Barrier(2)

        def late(cost):
            with db(t['s']) as other:
                barrier.wait(timeout=10)
                return settle(other, t, lid, cost)['outcome']

        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(late, [0.003, 0.005])) == ['already', 'settled']
        cost, basis = c.execute("select cost_usd,basis from public.kalmex_usage_ledger where id=%s",
                                (lid,)).fetchone()
        assert cost in (Decimal('0.003'), Decimal('0.005')) and basis == 'measured'
        assert month(c, ws) == (before + cost, held)
        assert c.execute("select spent_usd from public.kalmex_work_items where id=%s", (wid,)).fetchone() == (cost,)
        assert c.execute("select kalmex_private.settled_work_charges(%s,%s)->>'cost_usd'",
                         (ws, rid)).fetchone()[0] == str(cost)


def test_erased_chat_worker_receipt_and_expiry(team):
    from db.tests.test_chat_trash_db import trash_rpc

    s, owner, ws = team['s'], team['owner'], team['ws']
    cid, rid, lid = new_chat(s, owner, ws), str(uuid4()), str(uuid4())
    with db(s) as c:
        before, held = month(c, ws)
        started, _ = trip(c, team, cid, rid, call_id=lid, usd=0.004)
        c.execute("update public.kalmex_usage_ledger set expires_at=now()-interval '1 minute' where id=%s", (lid,))
        c.execute('select public.expire_kalmex_usage(500)')
        assert month(c, ws) == (before + Decimal('0.004'), held)
        with as_person(c, owner, ws):
            call(c, 'kalmex_request_fail', ws, rid, {'code': 'front_timeout'}, started['lease'])
        assert trash_rpc(s, 'trash', owner, ws, p_chat=cid)['outcome'] == 'trashed'
        assert trash_rpc(s, 'erase', owner, ws, p_chat=cid)['outcome'] == 'erased'
        with as_server(c, ws):
            assert call(c, 'settle_kalmex_usage', ws, lid, '0.003', 'measured', {}, {}, 'late', '', None)[
                'outcome'] == 'settled'
        assert month(c, ws) == (before + Decimal('0.003'), held)
        assert not c.execute('select 1 from public.kalmex_chat_turns where id=%s', (rid,)).fetchone()


def test_local_zero_and_original_period(team):
    ws, owner = team['ws'], team['owner']
    with db(team['s']) as c:
        before = month(c, ws)
        lid, prior = str(uuid4()), str(uuid4())
        for key, provider, age in [(lid, 'local', 0), (prior, 'cloud', 1)]:
            c.execute("insert into public.kalmex_usage_ledger(id,user_id,provider,feature,build,estimate_usd,period) "
                      "values (%s,%s,%s,'conversation',%s,0,date_trunc('month',now())-make_interval(months=>%s))",
                      (key, ws, provider, f'person:{owner.user_id}', age))
            settle(c, team, key, 0, 'estimated')
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            settle(c, team, lid, 1)
        assert settle(c, team, lid, 0)['basis'] == 'measured'
        assert settle(c, team, prior, 0.003)['basis'] == 'measured'
        assert month(c, ws) == before
        assert c.execute('select cost_usd from public.kalmex_usage_ledger where id=%s', (prior,)).fetchone() == (
            Decimal('0.003'),)


def test_chat_client_retries_target_in_another_currency(team):
    from services.usage import ledger
    from services.supabase_client import bound_job
    from services.tenancy import workspace_context

    t, ws = team, team['ws']
    rid, lid = str(uuid4()), str(uuid4())
    chat = new_chat(t['s'], t['owner'], ws)
    with db(t['s']) as c:
        c.execute("insert into public.workspace_settings(user_id, currency) values (%s, 'EUR') "
                  "on conflict (user_id) do update set currency = excluded.currency", (ws,))
        before, held = month(c, ws)
        trip(c, t, chat, rid, call_id=lid, usd=0.001)
        with bound_job(ws, 'job:test'), workspace_context(ws, person_id=t['owner'].user_id):
            entry = ledger.Entry(lid, ws, 'anthropic', 'claude-sonnet-5-5', 0.001, 0.001, {})
            for target in (0.002, 0.002, 0.004):
                ledger.raise_hold(entry, 'turn:' + rid, target)
            assert month(c, ws) == (before, held + Decimal('0.004'))
            ledger.settle(entry, cost=0.004, basis='estimated', request_ref='bill')
            ledger.settle(entry, cost=0.003, basis='measured', request_ref='bill')
        assert month(c, ws) == (before + Decimal('0.003'), held)
        assert t['s'].call('GET', '/usage/period', t['owner'].token, ws).json()['cost_currency'] == 'USD'
        readers(t, rid, 0.003, 'measured')
