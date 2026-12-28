"""The faults the owner's final cards named as known on 22 Dec 2026, each as a person meets it."""
import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest

from services.brain import commitments
from services.connectors import gmail
from services.stated_facts import keep, provider, terms
from tests.test_drafts import of_person
from tests.test_facts_save import fact_args


# ------------------------------------------------------------------ a correction keeps what it does not name

@pytest.mark.parametrize('new, old, lost', [
    ('Costs 30 USD', 'Costs 25 USD, takes 3 days', ['3 days']),
    ('Takes 5 days', 'Costs 25 USD, takes 3 days', ['25 USD']),
    ('Costs 30 USD', 'Costs 25 USD, includes assembly', ['includes assembly']),
    ('Free', 'Costs 25 USD, takes 3 days', ['takes 3 days']),
    ('Opens at 10:00', 'Open from 9:00 to 17:00', ['9:00', '17:00']),
])
def test_a_new_value_that_leaves_a_part_out_is_named(new, old, lost):
    got = terms.dropped_parts(new, old)
    assert got and all(any(x in g for g in got) for x in lost), got


@pytest.mark.parametrize('new, old', [
    ('Costs 30 USD, takes 3 days', 'Costs 25 USD, takes 3 days'),
    ('Costs 30 USD', 'Costs 25 USD'),
    ('3 days', '5 days'),
    ('We no longer deliver', 'Costs 25 USD'),
    ('Costs 1,300 USD', 'Costs 1,250 USD'),
    ('30 USD within 3 days', '25 USD, 3 days'),
    ('Costs 30 USD, not refundable', 'Costs 25 USD, includes assembly'),
    ('Miriam Levi', 'Dana Cohen'),
    ('Costs 30 USD', ''),
])
def test_a_whole_correction_is_kept(new, old):
    assert terms.dropped_parts(new, old) == []


OLD = {'id': '11111111-1111-1111-1111-111111111111', 'status': 'active', 'scope': 'business', 'label': 'Standard delivery',
       'subject': 'standard_delivery', 'value': 'Costs 25 USD, takes 3 days'}


def save(monkeypatch, value, **more):
    """One remember call on the store's own road, its database replaced: what the model is told, and what was written."""
    wrote = []

    def rpc(client, name, args):
        wrote.append(args['p_facts'][0])
        return [{'id': '22222222-2222-2222-2222-222222222222', 'status': 'active'}]
    monkeypatch.setattr(provider, 'mode', lambda ws: 'all')
    monkeypatch.setattr(provider, '_viewer', lambda *a: NS())
    monkeypatch.setattr(provider.store, 'read', lambda *a, **k: [dict(OLD)])
    monkeypatch.setattr(provider, '_check', lambda *a: (None, None, None))
    monkeypatch.setattr(provider, '_rpc', rpc)
    monkeypatch.setattr(provider.trail, 'record', lambda client, ws, turn, ids: set(map(str, ids)))
    said = 'Standard delivery is now 30 USD.'
    ctx = NS(client=NS(), workspace_id='w', person_id='p', turn_id='t', job_id=None, question=said, business=None, conversation_id=None)
    got = asyncio.run(provider.StatedFactsMemory().remember(ctx, value, value=value, label='Standard delivery', quote=said, scope='business',
                                                      subject='standard_delivery', replaces=provider.store.short_id(OLD), **more))
    return got, wrote


def test_the_price_changes_and_the_days_stay(monkeypatch):
    got, wrote = save(monkeypatch, 'Costs 30 USD')
    assert got['saved'] is False and not wrote and '3 days' in got['note'] and OLD['value'] in got['note']
    assert keep.why_of(got['note']) == 'partial'
    got, wrote = save(monkeypatch, 'Costs 30 USD, takes 3 days')
    assert got['saved'] is True and wrote[0]['value'] == 'Costs 30 USD, takes 3 days' and wrote[0]['replaces'] == OLD['id']


def test_the_persons_own_words_may_end_a_part(monkeypatch):
    got, wrote = save(monkeypatch, 'Costs 30 USD', whole=True)
    assert got['saved'] is True and wrote[0]['value'] == 'Costs 30 USD' and 'whole' not in wrote[0]


# ------------------------------------------------------------------ the business's own name

NOW = datetime(2026, 12, 22, 9, tzinfo=timezone.utc)


def named(text, name, ask='Write Dana that her order is ready.'):
    return [s.text for s in commitments.review(text, of_person(ask), 'en', tz='UTC', now=NOW, names=(name,)).unfounded]


def test_a_time_or_an_amount_in_the_business_name_is_its_name():
    assert named('Hi Dana, your order is ready.\n\nNight noon', 'Night noon') == []
    assert named('Hi Dana, your order is ready.\n\nMIDNIGHT BAKERY', 'Midnight Bakery') == []


@pytest.mark.parametrize('name, text, left', [
    ('Noon', 'Come at noon.', 'noon'), ('Midnight', 'We close at Midnight.', 'Midnight'), ('Friday', 'Come on Friday.', 'Friday'),
    ('10% Off Outlet', 'Now 10% off outlet prices.', '10%'), ('Bakery 10', 'Bakery 10% off today.', '10%'),
    ('Route 5', 'Route 5 pm pickup.', '5 pm')])
def test_a_name_never_hides_a_real_detail(name, text, left):
    assert any(left in x for x in named(text, name)), named(text, name)


def test_the_same_words_outside_the_name_are_still_named():
    assert named('Come at noon.\n\nNight noon', 'Night noon') == ['noon']
    assert named('You get 10% off.\n\nNight noon', 'Night noon') == ['10% off'] or named('You get 10% off.', 'Night noon')
    assert named('Come at noon.', None) == ['noon'] and named('Come at noon.', ' ') == ['noon']


# ------------------------------------------------------------------ a send with no account is written as a draft


# ------------------------------------------------------------------ the mailbox a send goes from

ROWS = [{'id': 'a', 'account_name': 'first@shop.example', 'created_at': '2026-01-01', 'services': ['mail', 'drafts'], 'provider': 'google'},
        {'id': 'b', 'account_name': 'Second@shop.example', 'created_at': '2026-02-01', 'services': ['mail', 'drafts'], 'provider': 'google'}]


def prepare(ctx, **more):
    return asyncio.run(gmail.prepare_mail(ctx, {'to': ['dana@client.example'], 'subject': 'Hi', **more}))


def accepted(tool, args, said, **context):
    from services.ai import arguments
    refused = []
    got = asyncio.run(arguments.accept(tool, args, question=said, context={'person_words': (said, *context.pop('more', ())), **context},
                                       refusals=refused, release=arguments.KEEP))
    return got, refused


def test_the_named_mailbox_passes_the_argument_check():
    got, refused = accepted('send_email', {'from': 'second@shop.example', 'to': ['dana@client.example'], 'subject': 'Hi', 'text': 'x',
                                           'commitments': []}, 'Send it from second@shop.example to dana@client.example.')
    assert got and got['from'] == 'second@shop.example', refused


@pytest.mark.parametrize('field', ['value', 'fact', 'label'])
def test_a_correction_may_repeat_what_was_saved_and_nothing_else(field):
    said, whole = 'Standard delivery now costs 30 USD.', 'Costs 30 USD, takes 3 days'
    args = {'label': 'Standard delivery', 'value': 'Costs 30 USD', 'fact': 'Delivery', 'quote': said, field: whole}
    assert accepted('remember', args, said)[1][0] == {'field': field, 'rule': 'closed:stated'}
    assert accepted('remember', args, said, more=(OLD['value'],))[0][field] == whole
    assert accepted('remember', {**args, field: 'Costs 30 USD, takes 4 days'}, said, more=(OLD['value'],))[0] is None


def test_the_model_can_name_the_mailbox():
    from services.agent.tools import BY_NAME
    assert 'from' in BY_NAME['send_email'].params['properties'] and 'from' not in BY_NAME['send_email'].params['required']


@pytest.mark.parametrize('written', ['{{m_2ws2p}}', '{{m_2ws2p:30 USD}}'])
def test_the_saved_price_may_come_back_as_the_reference_the_memory_showed(written):
    """The memory shows an amount only as a reference, so a correction of the days repeats the price as one (test site, 22 Dec)."""
    said, saved = 'Standard delivery now takes 5 days.', 'Costs 30 USD and takes 3 days.'
    table = {'m_2ws2p': NS(shown='30 USD'), 'm_other': NS(shown='99 USD'), 'm_part1': NS(shown='0 USD')}
    args = {'fact': f'Costs {written} and takes 5 days.', 'label': 'Standard delivery', 'value': f'Costs {written} and takes 5 days.', 'quote': said}
    assert accepted('remember', args, said, table=table)[0] is None, 'outside a correction it is still refused'
    assert accepted('remember', args, said, table=table, more=(saved,), saved=saved)[0]['value'] == 'Costs 30 USD and takes 5 days.'
    span = 'Costs 20-30 USD and takes 3 days.'
    again = {**args, 'value': 'Costs 20-{{m_2ws2p}} and takes 5 days.', 'fact': 'Delivery'}
    assert accepted('remember', again, said, table=table, more=(span,), saved=span)[0]['value'] == 'Costs 20-30 USD and takes 5 days.'
    for other in ('m_other', 'm_part1', 'm_none1'):
        wrong = {**args, 'value': 'Costs {{%s}} and takes 5 days.' % other}
        assert accepted('remember', wrong, said, table=table, more=(saved,), saved=saved)[0] is None


SHORT = fact_args('Standard delivery', 'Costs 30 USD', 'Standard delivery now costs 30 USD.', source='direct', subject='standard_delivery')
REST = 'I did nothing else from this message.'
