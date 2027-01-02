"""Facts the person states: which words of a message are only pasted, who may see a fact, and how one is kept. No database, no AI call.

What the database decides (whose word counts, what waits for the owner, the exact words of the message) is proven in
db/tests/test_facts.py; the chat's tool that asks for it in tests/test_mind_own_words.py.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from services.mind import facts
from services.stated_facts import keep, store, terms

WS = 'ws-facts'
OWNER, MEMBER, OTHER = 'owner-id', 'member-id', 'other-id'


# ------------------------------------------------------------------ pasted text

def in_pasted(quote, message):
    """Whether these words of the message stand in text the person pasted, quoted or forwarded."""
    at = message.index(quote)
    return any(a <= at and at + len(quote) <= b for a, b in terms.pasted_spans(message))


@pytest.mark.parametrize('msg, quote', [
    ('FYI\n---------- Forwarded message ---------\nFrom: Orvit\nOur delivery day is now Tuesday.', 'Our delivery day is now Tuesday.'),
    ('Look what the supplier sent:\n> prices go up 10% from December\n> regards', 'prices go up 10% from December'),
    ('Here is what the old website says: "Basic tune-up 180 ILS, full service 450 ILS, open Sunday to Thursday 9-18 only"',
     'Basic tune-up 180 ILS'),
    ('Orly wrote: we can deliver on Mondays only', 'we can deliver on Mondays only'),
])
def test_pasted_quoted_or_forwarded_text_is_marked_pasted(msg, quote):
    assert in_pasted(quote, msg)


def test_the_persons_own_words_are_not_pasted():
    msg = 'Remember: a bike wash is 45 ILS. Also, "short quote" here.'
    assert not in_pasted('a bike wash is 45 ILS', msg)


OLD_SITE_HE = ("מדביקה לך את הטקסט מהאתר הישן שלנו, רק לידיעה: 'על ביטול תור יש להודיע 48 שעות מראש, אחרת יחויב מלוא "
               "הסכום. מחיר טיפול: 250 ₪.'")


@pytest.mark.parametrize('msg, quote', [
    (OLD_SITE_HE, 'מחיר טיפול: 250 ₪'), (OLD_SITE_HE, 'על ביטול תור יש להודיע 48 שעות מראש'),
    ('Pasting the old flyer, just so you know: basic tune-up 180, full service 400', 'full service 400'),
    ("I copied this from the supplier's site: delivery is on Tuesdays", 'delivery is on Tuesdays'),
    ("The sign in the window says 'closed on Fridays and on Saturdays until further notice'", 'closed on Fridays'),
    ('Forwarding what Orvit sent: prices go up 10% in December', 'prices go up 10%'),
])
def test_text_the_person_says_they_paste_is_pasted(msg, quote):
    assert in_pasted(quote, msg)


@pytest.mark.parametrize('msg, quote', [
    ("Don't forget: Dana's bike is ready and it's a 'cargo' one", "Dana's bike is ready"),
    ('The past year was good. Our price: 45 ILS', 'Our price: 45 ILS'),
    ('We paste the price list on the door. A wash is 45 ILS', 'A wash is 45 ILS'),
])
def test_the_persons_own_words_beside_such_a_word_stay_their_own(msg, quote):
    assert not in_pasted(quote, msg)


# ------------------------------------------------------------------ who sees what

def fact(fid, *, scope='business', person=None, shared=False, status='active', reason=None, by=OWNER, role='owner',
         label='Bike wash price', value='45 ILS', subject='bike_wash.price', replaces=None, replaced_by=None, **kw):
    return {'id': fid, 'user_id': WS, 'scope': scope, 'person_id': person, 'shared': shared, 'status': status,
            'unconfirmed_reason': reason, 'stated_by': by, 'stated_by_name': by, 'stated_by_role': role,
            'label': label, 'value': value, 'subject': subject, 'category': kw.get('category', 'price'),
            'valid_from': kw.get('valid_from'), 'valid_until': kw.get('valid_until'), 'stated_at': kw.get('at', '2026-11-01'),
            'source_quote': kw.get('quote', value), 'replaces_id': replaces, 'replaced_by_id': replaced_by,
            'source_kind': kw.get('kind')}


ROWS = [
    fact('11111111-aaaa-0000-0000-000000000001'),
    fact('22222222-aaaa-0000-0000-000000000002', scope='personal', person=MEMBER, by=MEMBER, role='member',
         label='Birthday', value='3 May', subject='pref.birthday'),
    fact('33333333-aaaa-0000-0000-000000000003', scope='personal', person=OTHER, shared=True, by=OTHER, role='member',
         label='Lunch', value='no meat', subject='pref.lunch'),
    fact('44444444-aaaa-0000-0000-000000000004', scope='personal', person=OTHER, by=OTHER, role='member',
         label='Reply style', value='short answers', subject='pref.reply'),
    fact('55555555-aaaa-0000-0000-000000000005', status='unconfirmed', reason='reported', by=MEMBER, role='member',
         label="Omer's birthday", value='9 June', subject='omer.birthday', category='personal'),
]


def seen(viewer, rows=ROWS, members=None):
    return {r['id'][:8] for r in rows if store.may_see(viewer, r, members)}


def test_a_member_sees_business_facts_and_their_own_only():
    assert seen(store.Viewer(WS, MEMBER, 'member')) == {'11111111', '22222222', '55555555'}
    assert seen(store.Viewer(WS, OTHER, 'member')) == {'11111111', '33333333', '44444444'}


def test_owners_see_shared_facts_and_second_hand_details_never_private_ones():
    assert seen(store.Viewer(WS, OWNER, 'owner')) == {'11111111', '33333333', '55555555'}
    assert seen(store.Viewer(WS, OWNER, 'owner'), members={OWNER, MEMBER}) == {'11111111', '55555555'}, \
        'the shared facts of a person who left are nobody\'s to read'


# ------------------------------------------------------------------ keeping one

class Client:
    """The person's client: the facts reader returns `rows`; every write is kept."""

    def __init__(self, *rows):
        self.rows, self.writes = list(rows), []

    def rpc(self, name, params):
        if name == store.READER_RPC:
            data = self.rows
        else:
            self.writes.append((name, params))
            data = [{'id': 'abcdef12-0000-0000-0000-000000000000', 'status': 'active'}]
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=data))


def save(client, about, value, quote, **more):
    return asyncio.run(facts.save(client, WS, OWNER, 'r-1', {'about': about, 'value': value, 'quote': quote, 'kind': 'business', **more}))


@pytest.fixture(autouse=True)
def an_owner(monkeypatch):
    monkeypatch.setattr(store, 'viewer', lambda client, workspace_id, person_id: store.Viewer(workspace_id, person_id, 'owner', 'owner'))
    monkeypatch.setattr(keep, 'describe', lambda *a: {'id': 'abcdef12'})


def test_a_fact_is_written_with_the_persons_exact_words_and_the_message_they_stand_in():
    client = Client()
    got = save(client, 'Length of the shelf', '3 m', 'the shelf is 3 m')
    (name, params), = client.writes
    fact, = params['p_facts']
    assert name == 'kalmex_fact_remember_v2' and params['p_turn'] == 'r-1' and params['p_user'] == WS
    assert (fact['value'], fact['quote'], fact['replaces'], fact['scope']) == ('3 m', 'the shelf is 3 m', '', 'business')
    assert got == {'id': 'abcdef12', 'in_force': True, 'note': {'id': 'abcdef12'}}


def test_a_correction_names_the_whole_id_of_the_fact_it_replaces_and_keeps_its_name():
    old = fact('aaaaaaaa-0000-0000-0000-000000000001', subject='age', label='Age', value='32', scope='personal', person=OWNER)
    client = Client(old)
    save(client, 'Age', '36', 'no, 36', kind='me', replaces=old['id'])
    sent, = client.writes[0][1]['p_facts']
    assert (sent['replaces'], sent['subject'], sent['scope'], sent['quote']) == (old['id'], 'age', 'personal', 'no, 36')
    with pytest.raises(ValueError):                         # the card outlived the fact it showed
        save(client, 'Age', '37', '37', kind='me', replaces='cccccccc-0000-0000-0000-000000000003')
    assert len(client.writes) == 1


def test_the_same_fact_said_again_writes_nothing_and_another_one_of_the_same_value_is_another_fact():
    held = fact('aaaaaaaa-0000-0000-0000-000000000001', subject='fact.gift_wrapping_price', label='Gift wrapping price', value='40 ILS')
    client = Client(held)
    assert save(client, 'Gift wrapping price', '40 ILS', 'm') == {'id': 'aaaaaaaa', 'in_force': True, 'note': None} and not client.writes
    save(client, 'Cleaning fee', '40 ILS', 'm')
    save(client, 'Gift wrapping price', '40 ILS', 'm', kind='me')
    assert [f['p_facts'][0]['subject'] for _, f in client.writes] == ['fact.cleaning_fee', 'fact.gift_wrapping_price']


def test_a_fact_of_this_name_that_came_in_since_is_never_overwritten_unseen():
    client = Client(fact('aaaaaaaa-0000-0000-0000-000000000001', subject='fact.wash_price', label='Wash price', value='45 ILS'))
    with pytest.raises(ValueError):
        save(client, 'Wash price', '50 ILS', 'a wash is 50 ILS')
    assert not client.writes


# ------------------------------------------------------------------ how the person wants answers, and how texts for others are written

@pytest.mark.parametrize('kind, about, kept', [
    ('answer_length', 'How long answers are', ('personal', 'preference', 'style.chat.length', 'length')),
    ('answer_style', 'Emojis', ('personal', 'preference', 'style.chat.emojis', 'other')),
    ('writing_style', 'Tone for customers', ('business', 'policy', 'style.customers.tone_for_customers', 'other')),
])
def test_the_two_styles_are_kept_apart(kind, about, kept):
    client = Client()
    save(client, about, 'Short', 'keep it short', kind=kind)
    sent, = client.writes[0][1]['p_facts']
    assert (sent['scope'], sent['category'], sent['subject'], sent['rule_kind']) == kept


def test_there_is_one_length_of_answers_whatever_it_is_called_and_only_the_persons_own():
    old = fact('aaaaaaaa-0000-0000-0000-000000000001', scope='personal', person=OWNER, subject='style.chat.length', label='Answer length', value='Five sentences')
    theirs = {**old, 'id': 'bbbbbbbb-0000-0000-0000-000000000002', 'person_id': OTHER}
    assert facts.same([theirs, old], OWNER, 'answer_length', 'How long') == [old]
    assert facts.same([old], OWNER, 'answer_style', 'Emojis') == [] and facts.same([old], OWNER, 'writing_style', 'Answer length') == []
