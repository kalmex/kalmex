"""Which names of customers go to the AI with a message, on the real database and the real routes: those the chat calls, of this
business alone, and the steps beside the chat show them. The world is test_mind_db's."""
from __future__ import annotations

import json

import pytest

from db.tests.test_answer_steps_db import kept
from db.tests.test_mind_db import as_person, chat, say, sql, state, world  # noqa: F401 - the fixture

pytestmark = pytest.mark.isolation
NAMES = ('Juniper Lantern', 'The Green Door', 'Zoë Müller')


@pytest.fixture
def shop(world):  # noqa: F811
    """Our business with three customers, and another one with its own of a name just as near."""
    _, other = world['s'].owner_with_workspace('Another business')
    sql(world, 'delete from public.kalmex_customers where user_id = %s', world['ws'])
    for ws, name in (*((world['ws'], n) for n in NAMES), (other, 'Juniper Secret')):
        sql(world, 'insert into public.kalmex_customers (user_id, name) values (%s, %s)', ws, name)
    world['ai'].lines.clear()
    return world


def asked(w, cid, message, answer='Fine.'):
    """(everything the AI got for this message, the names the steps beside the chat show)."""
    at = len(w['ai'].asked)
    rid = say(w, cid, message, answer)
    assert state(w, cid)['requests'][rid]['state'] == 'answered'
    request = w['ai'].asked[at]
    given = next(s for s in kept(w, cid, rid)['steps'] if s['kind'] == 'given')['given']
    return repr((request.system, request.messages)), given['customers'], rid


@pytest.mark.parametrize('message', ['What is the capital of France? Answer in one word.',
                                     'Count three business days after Friday 8 May 2026. Monday 11 May is a holiday.',
                                     'A supplier says the approval was signed, but I have no copy. What should I do?'])
def test_a_message_that_has_nothing_to_do_with_customers_carries_no_name(shop, message):
    got, shown, _ = asked(shop, chat(shop), message)
    assert not [n for n in (*NAMES, 'Juniper') if n in got] and shown == []


@pytest.mark.parametrize('message, name', [('write to juniper lantern about Friday', 'Juniper Lantern'), ('write to junper lantern', 'Juniper Lantern'),
                                           ('mail zoe muller', 'Zoë Müller')])
def test_a_customer_that_is_called_goes_along_alone_and_the_steps_show_it(shop, message, name):
    got, shown, _ = asked(shop, chat(shop), message)
    assert name in got and shown == [name]
    assert not [n for n in (*NAMES, 'Juniper Secret') if n != name and n in got]


def test_the_name_stays_while_its_message_is_read_and_a_new_chat_starts_without(shop):
    cid = chat(shop)
    asked(shop, cid, 'write to juniper about Friday')
    assert asked(shop, cid, 'make it shorter')[1] == ['Juniper Lantern'] and asked(shop, chat(shop), 'make it shorter')[1] == []


def test_a_customer_deleted_since_is_named_in_no_old_step(shop):
    cid = chat(shop)
    _, shown, rid = asked(shop, cid, 'is juniper lantern a customer?')
    record = json.dumps(sql(shop, "select content from public.kalmex_request_reads where request_id = %s and part = 'flow'", rid)[0][0])
    assert shown == ['Juniper Lantern'] and 'Juniper' not in record
    sql(shop, "delete from public.kalmex_customers where user_id = %s and name = 'Juniper Lantern'", shop['ws'])
    assert next(s for s in kept(shop, cid, rid)['steps'] if s['kind'] == 'given')['given']['customers'] == []


def test_the_answer_comes_when_the_names_can_not_be_read(shop, monkeypatch):
    from services import customers
    monkeypatch.setattr(customers, 'maybe_called', lambda *a: 1 / 0)
    assert asked(shop, chat(shop), 'write to juniper lantern')[1] == []


def test_the_database_finds_one_among_ten_thousand_in_one_read(shop):
    from services import customers
    from services.mind import near
    sql(shop, "insert into public.kalmex_customers (user_id, name) select %s, 'Nr ' || substr(md5(n::text), 1, 7) || ' ' || substr(md5('b' || n), 1, 8) "
        'from generate_series(1, 10000) n', shop['ws'])
    with as_person(shop) as client:
        rows = customers.maybe_called(client, shop['ws'], near.spoken('write to junper lantern about friday'))
    assert [r['name'] for r in near.called(near.spoken('write to junper lantern about friday'), [], rows, set())] == ['Juniper Lantern']
    assert len(rows) < 1000


def test_the_address_of_any_customer_is_found_for_a_mail_not_only_of_the_first_fifty(shop):
    """Sixty customers, the one meant last of them by name; a colleague's own list is not read."""
    import asyncio
    from datetime import datetime, timezone
    from services.mind import context, mail
    for n in range(58):
        sql(shop, 'insert into public.kalmex_customers (user_id, name, email) values (%s, %s, %s)', shop['ws'], f'Aaron Number {n:02}', f'aaron{n}@example.com')
    sql(shop, "insert into public.kalmex_customers (user_id, name, email) values (%s, 'Zelda Quill', 'zelda@example.com'), (%s, 'Zora Without', '')",
        shop['ws'], shop['ws'])
    with as_person(shop) as client:
        ctx = context.Ctx(shop['ws'], shop['owner'].user_id, chat(shop), client=client, question='write to zelda quill')
        ctx.now = datetime.now(timezone.utc)
        assert asyncio.run(mail._meant(ctx, ['Zelda Quill', 'Juniper Secret'])) == (['zelda@example.com'], ['Juniper Secret'])
