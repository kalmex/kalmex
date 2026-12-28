"""What an answer calls the line of a fact in the Action log once the fact was changed, taken back or forgotten."""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone

import pytest

from db.tests.test_mind_db import a_new_minute, as_person, chat, decide, say, sql, state, world  # noqa: F401

pytestmark = pytest.mark.isolation


def kept(w, name):
    """The titles the tool `action_log` gives the AI for this fact, and all it gives."""
    from services.mind import context, tools
    with as_person(w) as client:
        async def go():
            ctx = context.Ctx(w['ws'], w['owner'].user_id, chat(w), client=client, request_id=str(uuid.uuid4()), question='x')
            ctx.now = datetime.now(timezone.utc)
            return await tools.run('action_log', {}, ctx)
        got = [r['what'] for r in asyncio.run(go())['actions']]
    return sorted(t for t in got if name in t), ' '.join(got)


def remember(w, cid, name, value):
    quote = f'{name} is {value}'
    return say(w, cid, quote, [('remember', {'about': name, 'value': value, 'kind': 'business', 'quote': quote, 'change': 'correction'})], 'Saved.')


def test_a_changed_fact_keeps_its_name_until_it_is_forgotten(world):
    w, cid, name = world, chat(world), 'Delivery price'
    remember(w, cid, name, '20 USD')
    remember(w, cid, name, '30 USD')
    titles, everything = kept(w, name)
    assert titles == ['Fact kept: Delivery price', 'Fact kept: Delivery price (changed since)']
    assert 'USD' not in everything, 'which fact, never a value'
    fid, = sql(w, "select left(id::text, 8) from public.kalmex_stated_facts where user_id = %s and label = %s and status = 'active'",
               w['ws'], name)
    before = set(state(w, cid)['actions'])
    say(w, cid, 'Forget the delivery price', [('forget', {'ids': [fid[0]]})], 'On the card.')
    card, = set(state(w, cid)['actions']) - before
    assert decide(w, card, 'approve').json()['state'] == 'done'
    titles, everything = kept(w, name)
    assert titles == [] and 'USD' not in everything, everything
    window = w['api'].get('/background/actions?fold=false', headers=w['h']).json()['rows']
    lines = [r for r in window if r['kind'] in ('kept', 'forgotten')]
    assert [r['fact']['state'] for r in lines] == ['forgotten'] * 3, 'both values that were kept, and the forget'
    assert 'Delivery price' not in str([(r['title'], r['fact']) for r in lines])


def test_a_correction_that_was_taken_back_keeps_its_name(world):
    w, cid, name = world, chat(world), 'Opening hour'
    remember(w, cid, name, '08:00')
    rid = remember(w, cid, name, '09:00')
    fid, = sql(w, "select id::text from public.kalmex_stated_facts where user_id = %s and label = %s and status = 'active'", w['ws'], name)
    assert w['api'].post(f'/brain/v2/chats/{cid}/requests/{rid}/facts/{fid[0]}/undo', headers=w['h']).json()['undone'] is True
    titles, everything = kept(w, name)
    assert titles == ['Fact kept: Opening hour', 'Fact kept: Opening hour (changed since)', 'Fact kept: Opening hour (taken back since)']
    assert '09:00' not in everything
