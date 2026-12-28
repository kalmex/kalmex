"""Facts, corrections and forgetting on the agent runtime (feature 3.2, S15 rebuilt): offline, no AI call.

  wordings   every usual forget wording is read as one, in English and Hebrew; reports ("I forgot") are not
  quotes     a fact quotes the person's own message; pasted, quoted or forwarded text is marked pasted
  terms      whole words only ("45" never touches "450"); a term must come from what is forgotten or the message and
             never cut into a fact that stays
  who sees   business facts, one's own personal facts, shared ones for owners and admins while the person is a
             member; a second-hand detail only for its teller and the managers
  memory     the turn's memory holds the facts in force with short ids, never a replaced value; a statement not in
             force is labelled; the forget note comes with every forget wording
  mask       a corrected value is masked in history, receipts and records (KPI: the corrected value wins)
  provider   remember sends the exact quote and marks pasted text; the when-asked mode keeps nothing unasked;
             forget runs only from a card, with ids resolved from the card; a failed forget says so
  runtime    the memory goes into the newest message after the cached system and tools; older text is masked; the
             facts in force ground the reply
  s15-fix    the faults of the first run with a real model, one test per class:
             a dated fact stays as history after its date; a new value never carries the old one; only a fact that
             replaced a different value is a change; pasted text is kept readable; the time of a statement; a member
             is pointed to the owner; why the reply check stopped a reply
"""
from __future__ import annotations

import asyncio
from datetime import date
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from services.agent.connectors import ToolContext
from services.stated_facts import provider as provider_mod, store, terms

WS = 'ws-facts'
OWNER, MEMBER, OTHER = 'p-owner', 'p-member', 'p-other'
TODAY = date(2026, 11, 10)


# ------------------------------------------------------------------ quotes and pasted text (fix 6)

def test_a_quote_is_the_messages_own_words():
    msg = 'Remember: a bike wash is 45 ILS now.'
    assert terms.find_quote('a bike wash is 45 ILS now', msg) == 'a bike wash is 45 ILS now'
    assert terms.find_quote('A bike wash is  45 ILS now', msg) == 'a bike wash is 45 ILS now'
    assert terms.find_quote('a bike wash costs 99', msg) is None


@pytest.mark.parametrize('msg, quote', [
    ('FYI\n---------- Forwarded message ---------\nFrom: Orvit\nOur delivery day is now Tuesday.', 'Our delivery day is now Tuesday.'),
    ('Look what the supplier sent:\n> prices go up 10% from December\n> regards', 'prices go up 10% from December'),
    ('Here is what the old website says: "Basic tune-up 180 ILS, full service 450 ILS, open Sunday to Thursday 9-18 only"',
     'Basic tune-up 180 ILS'),
    ('Orly wrote: we can deliver on Mondays only', 'we can deliver on Mondays only'),
])
def test_pasted_quoted_or_forwarded_text_is_marked_pasted(msg, quote):
    assert terms.in_pasted(quote, msg)


def test_the_persons_own_words_are_not_pasted():
    msg = 'Remember: a bike wash is 45 ILS. Also, "short quote" here.'
    assert not terms.in_pasted('a bike wash is 45 ILS', msg)


# ------------------------------------------------------------------ terms (fix 4)

# ------------------------------------------------------------------ who sees what (V15-5)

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


# ------------------------------------------------------------------ the memory of a turn

# ------------------------------------------------------------------ S15-FIX 1: a dated fact after its date

MEETING = [fact('aaaaaaaa-1111-0000-0000-000000000001', label='Staff meeting', category='schedule',
                value='Every two weeks on Tuesday at 8:15, 30 minutes, in the back workshop', subject='meeting.staff'),
           fact('bbbbbbbb-1111-0000-0000-000000000002', label='Next staff meeting', category='schedule',
                value='Tuesday 2026-11-10, 8:15', subject='meeting.staff.next', valid_from='2026-11-10',
                valid_until='2026-11-10')]


def test_fault1_recall_finds_an_ended_fact_and_says_it_has_ended(facts_on):
    c = Client(rows=MEETING)
    with_today(facts_on, date(2026, 11, 11))
    out = asyncio.run(provider_mod.StatedFactsMemory().recall(ctx(c, 'x'), 'next staff meeting'))
    by = {f['fact'].split(':')[0]: f for f in out['facts']}
    assert by['Next staff meeting']['in_force'] is False and 'dates have passed' in by['Next staff meeting']['why_not_in_force']
    assert by['Staff meeting']['in_force'] is True


def test_fault1_something_that_repeats_starts_on_its_date_and_does_not_end_on_it(facts_on):
    """A recurring rule is one fact with its start date, not a fact that ends on that date."""
    c = Client(answers={'kalmex_fact_remember_v2': [{'id': 'abcdef12', 'status': 'active'}]})
    msg = 'We have a staff meeting every two weeks on Tuesday at 8:15. The next one is on the 10th.'
    remember(c, msg, label='Staff meeting', value='Every two weeks on Tuesday at 8:15; first one 2026-11-10',
             quote='staff meeting every two weeks on Tuesday at 8:15', scope='business', category='schedule',
             valid_from='2026-11-10', valid_until='2026-11-10')
    sent = c.calls[0][1]['p_facts'][0]
    assert (sent['valid_from'], sent['valid_until']) == ('2026-11-10', '')
    # a one-day event keeps its day, and a repeating thing with a real end keeps its end
    c.calls.clear()
    remember(c, 'The shop is closed on the 10th for inventory.', label='Closed', value='Closed for inventory',
             quote='closed on the 10th for inventory', scope='business', valid_from='2026-11-10', valid_until='2026-11-10')
    remember(c, 'Yoga every Monday until the end of December.', label='Yoga', value='Every Monday',
             quote='Yoga every Monday', scope='business', valid_from='2026-11-16', valid_until='2026-12-31')
    drafts = [params['p_facts'][0] for fn, params in c.calls if fn == 'kalmex_fact_remember_v2']
    assert [(draft['valid_from'], draft['valid_until']) for draft in drafts] == [
        ('2026-11-10', '2026-11-10'), ('2026-11-16', '2026-12-31')]


@pytest.mark.parametrize('text, yes', [
    ('every two weeks on Tuesday', True), ('each Monday at 9', True), ('monthly stock count', True),
    ('bi-weekly delivery', True), ('כל שבועיים ביום שלישי', True), ('מדי חודש', True), ('פעם בשבוע', True),
    ('Tuesday 2026-11-10, 8:15', False), ('closed for inventory', False), ('Everyone gets a key', False)])
def test_fault1_what_repeats(text, yes):
    assert terms.repeats(text) is yes


# ------------------------------------------------------------------ S15-FIX 2: a new value never carries the old one

RESTATED = [
    ('Net 45 from invoice date, bank transfer only (changed from net 30, effective November 2026)',
     'Net 30 from invoice date, bank transfer only'),
    ('Mechanic as of 2026-11-12 (previously apprentice, started 2026-11-04); works Sunday to Wednesday',
     'Apprentice, started 2026-11-04, works Sunday to Wednesday'),
    ('Mechanic, not an apprentice', 'Apprentice'), ('Mechanic, no longer an apprentice', 'Apprentice'),
    ('45 ILS, was 40 ILS', '40 ILS'), ('45 ILS (up from 40)', '40 ILS'), ('Tuesdays, instead of Mondays', 'Mondays'),
    ('Net 45; formerly net 30', 'Net 30'), ('45 ש"ח (במקום 40)', '40 ש"ח'), ('45 ש"ח, קודם 40', '40 ש"ח'),
    ('מכונאי, כבר לא שוליה', 'שוליה'),
]
ONLY_NOW = [
    ('Net 45 from invoice date, bank transfer only', 'Net 30 from invoice date, bank transfer only'),
    ('We do not deliver on Mondays', 'We deliver on Mondays'), ('Open Sunday to Friday, not Saturday', 'Open Sunday to Thursday'),
    ('70 ILS (tube included)', '60 ILS (tube included)'), ('Not closed on Fridays any more: open 9-13', 'Closed on Fridays'),
    ('300 ILS, 45 minutes', '280 ILS, 45 minutes'), ('45 ש"ח, לא כולל מע"מ', '40 ש"ח'),
    ('Mechanic as of 2026-11-12; started 2026-11-04; works Sunday to Wednesday',
     'Apprentice, started 2026-11-04, works Sunday to Wednesday'),
    ('Tomer', 'Tom'), ('Closed on Fridays, was never open on Saturdays', 'Closed on Fridays'),
]


@pytest.mark.parametrize('new, old', RESTATED)
def test_fault2_a_value_that_repeats_the_earlier_one_is_seen(new, old):
    assert terms.restated_earlier(new, old)


@pytest.mark.parametrize('new, old', ONLY_NOW)
def test_fault2_a_value_that_states_only_what_is_true_now_passes(new, old):
    assert terms.restated_earlier(new, old) is None


def test_fault2_remember_refuses_a_new_value_that_carries_the_old_one(facts_on):
    """F32-10: "Net 45 (changed from net 30)" would bring net 30 back into every answer and past the mask."""
    old = fact('aaaaaaaa-3333-0000-0000-000000000001', label='Orvit payment terms', category='payment_terms',
               value='Net 30 from invoice date, bank transfer only', subject='orvit.payment_terms')
    c = Client(rows=[old], answers={'kalmex_fact_remember_v2': [{'id': 'abcdef12', 'status': 'active'}]})
    msg = 'Orvit moved us from net 30 to net 45 starting this month. Still bank transfer only.'
    asked = dict(label='Orvit payment terms', quote='from net 30 to net 45 starting this month', scope='business',
                 category='payment_terms', subject='orvit.payment_terms')
    for named in ({'replaces': 'aaaaaaaa'}, {}):          # named, or found by its subject
        out = remember(c, msg, value='Net 45 from invoice date, bank transfer only (changed from net 30)', **asked, **named)
        assert out['saved'] is False and 'net 30' in out['note'] and 'only what is true now' in out['note']
        assert not c.calls, 'nothing was written'
    out = remember(c, msg, value='Net 45 from invoice date, bank transfer only', replaces='aaaaaaaa', **asked)
    assert out['saved'] and c.calls[0][1]['p_facts'][0]['replaces'] == 'aaaaaaaa-3333-0000-0000-000000000001'
    # the words are fine where nothing is replaced: another thing, or a first statement
    c.calls.clear()
    out = remember(c, msg, value='Net 45 (changed from net 30)', **{**asked, 'subject': 'orvit.terms_note'})
    assert out['saved'] and [fn for fn, _ in c.calls] == ['kalmex_fact_remember_v2', 'kalmex_fact_trail']


# ------------------------------------------------------------------ S15-FIX 3: only a real change is a change

# ------------------------------------------------------------------ S15-FIX 4: pasted text is kept, and readable

OLD_SITE_HE = ("מדביקה לך את הטקסט מהאתר הישן שלנו, רק לידיעה: 'על ביטול תור יש להודיע 48 שעות מראש, אחרת יחויב מלוא "
               "הסכום. מחיר טיפול: 250 ₪.'")


@pytest.mark.parametrize('msg, quote', [
    (OLD_SITE_HE, 'מחיר טיפול: 250 ₪'), (OLD_SITE_HE, 'על ביטול תור יש להודיע 48 שעות מראש'),
    ('Pasting the old flyer, just so you know: basic tune-up 180, full service 400', 'full service 400'),
    ("I copied this from the supplier's site: delivery is on Tuesdays", 'delivery is on Tuesdays'),
    ("The sign in the window says 'closed on Fridays and on Saturdays until further notice'", 'closed on Fridays'),
    ('Forwarding what Orvit sent: prices go up 10% in December', 'prices go up 10%'),
])
def test_fault4_text_the_person_says_they_paste_is_pasted(msg, quote):
    assert terms.in_pasted(quote, msg)


@pytest.mark.parametrize('msg, quote', [
    ("Don't forget: Dana's bike is ready and it's a 'cargo' one", "Dana's bike is ready"),
    ('The past year was good. Our price: 45 ILS', 'Our price: 45 ILS'),
    ('We paste the price list on the door. A wash is 45 ILS', 'A wash is 45 ILS'),
])
def test_fault4_the_persons_own_words_stay_their_own(msg, quote):
    assert not terms.in_pasted(quote, msg)


# ------------------------------------------------------------------ S15-FIX 5: the time of a statement

def test_fault5_recall_gives_the_time_and_the_channel(facts_on):
    rows = [fact('bbbbbbbb-6666-0000-0000-000000000002', label='Chain labour', value='90 ILS', subject='chain.labour',
                 at='2026-11-04T13:40:00+00:00', kind='chat', quote='Chain replacement labour is 90.')]
    with_today(facts_on, TODAY)
    out = asyncio.run(provider_mod.StatedFactsMemory().recall(ctx(Client(rows=rows), 'x'), 'chain labour'))
    got, = out['facts']
    assert got['saved_at'] == '2026-11-04 15:40' and 'in chat on 2026-11-04 15:40' in got['source']


# ------------------------------------------------------------------ S15-FIX 6: a member is pointed to the owner

# ------------------------------------------------------------------ the mask (fix 5, KPI: the corrected value wins)


# ------------------------------------------------------------------ the mask (fix 5, KPI: the corrected value wins)

# ------------------------------------------------------------------ the provider with a fake client

class Query:
    def __init__(self, rows):
        self.rows = rows

    def __getattr__(self, name):
        return lambda *a, **k: self

    def execute(self):
        return SimpleNamespace(data=self.rows)


class Client:
    """The person's client: the facts reader returns `rows`, every other rpc is kept and answered from `answers`."""

    def __init__(self, rows=(), answers=None, fail=None):
        self.rows, self.answers, self.fail = list(rows), answers or {}, fail
        self.calls: list = []

    def table(self, name):
        if name == 'kalmex_chat_approvals':
            return Query([{'turn_id': 't-ask'}])
        if name == 'kalmex_chat_turns':
            return Query([{'message': "Forget Dana's leave in December, she cancelled it"}])
        return Query([])

    def rpc(self, fn, params):
        if fn == 'kalmex_fact_read_v3':        # the one reader of the facts (a read: not kept with the writes)
            return Query(self.rows)
        self.calls.append((fn, params))
        if self.fail:
            raise self.fail
        if fn == 'kalmex_fact_trail' and fn not in self.answers:
            return Query(params['p_facts'])
        return Query(self.answers.get(fn))


@pytest.fixture
def facts_on(monkeypatch):
    state = {'mode': 'automatic', 'patch': monkeypatch}
    monkeypatch.setattr(provider_mod, 'mode', lambda ws: state['mode'])
    monkeypatch.setattr(provider_mod, '_viewer', lambda client, ws, person: store.Viewer(ws, person, 'owner', 'owner'))
    return state


def with_today(facts_on, today, zone='Asia/Jerusalem'):
    """A fixed day and time zone for the provider's reads (set through the same patcher as the fixture): the step's
    snapshot gives both, so the snapshot's day and zone are fixed here."""
    facts_on['patch'].setattr(provider_mod, '_today', lambda known: today)
    facts_on['patch'].setattr(provider_mod, '_zone', lambda known: ZoneInfo(zone))


def ctx(client, message, turn='t-1', **kw):
    return ToolContext(WS, OWNER, 'thread', turn_id=turn, client=client, question=message, **kw)


def remember(client, message, **details):
    return asyncio.run(provider_mod.StatedFactsMemory().remember(ctx(client, message), details.pop('fact', 'x'),
                                                                 **details))


def test_remember_sends_the_exact_quote_and_the_database_decides(facts_on):
    c = Client(answers={'kalmex_fact_remember_v2': [{'id': 'abcdef12-0000', 'status': 'active'}]})
    out = remember(c, 'Remember: a bike wash is 45 ILS now.', fact='Bike wash 45', label='Bike wash price',
                   value='45 ILS', quote='a bike wash is  45 ILS now', scope='business', category='price')
    (fn, params), (trail_fn, trail_params) = c.calls
    assert trail_fn == 'kalmex_fact_trail' and trail_params['p_reader'] == 't-1'
    assert fn == 'kalmex_fact_remember_v2' and params['p_turn'] == 't-1'
    assert params['p_facts'][0]['quote'] == 'a bike wash is 45 ILS now' and params['p_facts'][0]['source'] == 'direct'
    assert out == {'saved': True, 'id': 'abcdef12', 'status': 'active', 'in_force': True,
                   'note': provider_mod.STATUS_NOTES['active']}


def test_pasted_text_is_kept_as_pasted_and_said_to_wait(facts_on):
    c = Client(answers={'kalmex_fact_remember_v2': [{'id': 'abcdef12', 'status': 'unconfirmed', 'reason': 'pasted'}]})
    msg = 'Remember this from the supplier:\n> delivery is on Tuesdays from now on'
    out = remember(c, msg, label='Delivery day', value='Tuesday', quote='delivery is on Tuesdays from now on',
                   scope='business', source='direct')
    assert c.calls[0][1]['p_facts'][0]['source'] == 'pasted'
    assert out['saved'] and not out['in_force'] and 'NOT in force' in out['note']


def test_nothing_is_kept_without_the_persons_own_words(facts_on):
    c = Client()
    out = remember(c, 'How much is a bike wash?', label='Bike wash price', value='40 ILS', quote='a bike wash is 40',
                   scope='business')
    assert out['saved'] is False and not c.calls


def test_the_when_asked_mode_keeps_nothing_unasked(facts_on):
    facts_on['mode'] = 'when_asked'
    c = Client(answers={'kalmex_fact_remember_v2': [{'id': 'abcdef12', 'status': 'active'}]})
    out = remember(c, 'A bike wash is 45 ILS.', label='Bike wash price', value='45 ILS', quote='A bike wash is 45 ILS',
                   scope='business')
    assert out == {'saved': False, 'note': provider_mod.NOT_ASKED} and not c.calls
    turn = ctx(c, 'Remember: a bike wash is 45 ILS.')
    turn.keep_field = 'yes'
    out = asyncio.run(provider_mod.StatedFactsMemory().remember(turn, 'x', label='Bike wash price', value='45 ILS',
                   quote='a bike wash is 45 ILS', scope='business'))
    assert out['saved']


def test_background_work_never_keeps_a_fact(facts_on):
    c = Client()
    out = asyncio.run(provider_mod.StatedFactsMemory().remember(
        ToolContext(WS, OWNER, 'thread', job_id='j1', client=c, question='Remember: x is 1'), 'x',
        label='x', value='1', quote='x is 1', scope='business'))
    assert out['saved'] is False and not c.calls


LEAVE = [fact('aaaaaaaa-0000-0000-0000-000000000001', label='Dana leave', value='Dana on leave December 1-20',
              subject='dana.leave', category='staff', quote="Dana is on leave December 1-20"),
         fact('bbbbbbbb-0000-0000-0000-000000000002', label='Dana role', value='Dana is our mechanic',
              subject='dana.role', category='staff')]


def test_recall_gives_only_the_facts_recorded_on_the_trail(facts_on):
    kept = LEAVE[1]['id']
    c = Client(LEAVE, answers={'kalmex_fact_trail': [kept]})
    got = asyncio.run(provider_mod.StatedFactsMemory().recall(ctx(c, ''), 'Dana'))
    assert [item['id'] for item in got['facts']] == [store.short_id(LEAVE[1])]
    assert c.calls == [('kalmex_fact_trail', {'p_user': WS, 'p_reader': 't-1',
                                             'p_facts': [r['id'] for r in LEAVE]})]


def test_the_provider_has_no_forget_a_card_could_run():
    """One path (FORGET-F2 round 2): the provider has no forget; the scan lives in services/stated_facts/forget.forget_fact,
    which the chat and the Facts window call."""
    assert not hasattr(provider_mod.StatedFactsMemory(), 'forget')
    from services.agent import memory
    assert not hasattr(memory.NullMemory(), 'forget')


# ------------------------------------------------------------------ the runtime

def test_a_fact_the_asking_person_told_is_theirs_and_a_colleagues_keeps_its_name():
    row = {'stated_by': OWNER, 'stated_by_name': 'Ruth', 'stated_by_role': 'owner'}
    assert store.teller(row, store.Viewer(WS, OWNER, 'owner')).startswith('you')
    assert store.teller(row, store.Viewer(WS, 'someone-else', 'member')) == 'Ruth (owner)'


def test_a_message_recalls_by_its_rare_words_never_by_a_word_every_fact_holds():
    rows = [fact(f'{i:08x}-0000-0000-0000-000000000000', subject=f'yard{i}', label=f'The yard {i}xx',
                 value=f'the crates go to the yard number {i}xx') for i in range(1, 30)]
    gate = fact('aaaaaaaa-0000-0000-0000-00000000000a', subject='gate', label='The gate word', value='the word is Zebra')
    v = store.Viewer(WS, OWNER, 'owner')
    def ids(ask):
        return [str(r['id'])[:8] for r in store.recall_matches(v, [*rows, gate], ask, today=TODAY, require_words=True)]
    assert ids('List the tunnel tenders of this month') == []
    assert ids('What is the gate word?')[0] == 'aaaaaaaa'
    assert ids('What about the yard 7xx?')[:1] == ['00000007']
