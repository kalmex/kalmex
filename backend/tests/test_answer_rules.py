"""S18 - CAUSE-G-SHORT-ANSWERS: the person's answer rule is kept, read from one place and measured on every answer.

Offline: the fake model (tests/b5_fakes.FrontFake), no database. What each test pins:
  - the reader: the kind and limit read from the person's own quoted words (weak point a), ordinary words make none
  - the measure and the cut on the units the chat writes (weak point c): lists, a sentence under an item, a table, a
    figure reference, an abbreviation, a question; the cut never splits a unit, so never a reference
  - of(): only the person's own chat styles in force, read from source_quote, never the model's value
  - the chat: the rules in the context block; a broken answer is never shown, retried once, then cut; asked for more,
    it stands with the one line; unread rules leave the turn as before with a note; a retry spent by another check goes
    straight to the cut (weak point e); nothing of a held answer is shown before it is measured
  - work: the rules in the first message; a broken work answer is cut
  - one read: the business block and the rules come from one turn_context call (weak point d)
  - "when asked" mode keeps a chat style without the words "remember" or "from now on"
  - check 1: what the message itself asks for (a length, a number of items, a list, a table) wins for that answer
    with the one line, in the chat and in work (H1); a style change is confirmed in the chat through the one confirm
    record and ends the rule (H2); a word in passing never asks for more (M1); "briefly" and a lines limit are read,
    lines measured as lines (M2)
"""
from __future__ import annotations

from tests.work_items import WORK_MODELS  # noqa: F401

import asyncio
import json
import uuid
from datetime import date
from types import SimpleNamespace

import pytest

from services.brain import answer_rules as ar
from services.agent.evidence import sentences
from services.stated_facts import store
from tests.b5_fakes import outcome

PERSON = 'person-1'
TWO = (ar.Rule('max_sentences', 2, 'From now on keep your answers short: two sentences at most.', 'f1'),)
MORE = '[[keep:no]][[more:yes]]'
THREE = 'A fox found a key. It opened no door. One day it opened an owl\'s box.'
SHORT = 'A fox found a key. It opened an owl\'s box.'


# ------------------------------------------------------------------ the reader (weak point a)

WISHES = [
    ('From now on keep replies short, up to two sentences', {'max_sentences': 2}),
    ('From now on keep your answers short: two sentences at most.', {'max_sentences': 2}),
    ('Keep answers to two sentences.', {'max_sentences': 2}),
    ('Always keep replies brief', {'max_sentences': 3}),
    ('under 50 words', {'max_words': 49}),
    ('no bullet points', {'no_lists': None}),
    ('brief answers please', {'max_sentences': 3}),
    ('one sentence', {'max_sentences': 1}),
    ('short answers from now on', {'max_sentences': 3}),
    ('Keep it short.', {'max_sentences': 3}),
    ('Be concise.', {'max_sentences': 3}),
    ('Answer in one or two sentences max.', {'max_sentences': 2}),
    ('Please keep your replies under 100 words.', {'max_words': 99}),
    ("Don't use lists in your answers.", {'no_lists': None}),
    ('No tables, please.', {'no_tables': None}),
    ('Give me one-liners from now on.', {'max_sentences': 1}),
    ('Keep responses to three sentences or fewer.', {'max_sentences': 3}),
    ('a sentence or two is enough', {'max_sentences': 2}),
    ('Keep it brief and no bullet points.', {'max_sentences': 3, 'no_lists': None}),
    ('Max 2-3 sentences per answer.', {'max_sentences': 3}),
    ('Reply briefly', {'max_sentences': 3}),                                   # check 1 M2
    ('Answer concisely from now on.', {'max_sentences': 3}),
    ('Do not write more than 5 lines', {'max_lines': 5}),
    ('Keep answers to three lines.', {'max_lines': 3}),
]
ORDINARY = ['Tell me a story', 'Tell me a short story', 'What is a short rib?', 'Write two sentences about bread',
            'Give me a brief summary of the meeting', 'How long does bread take to rise?',
            'List three bakeries in Tel Aviv', 'Make a table of prices', 'Use short sentences',
            'Keep each sentence short']


@pytest.mark.parametrize('quote,want', WISHES)
def test_a_wish_is_read_as_its_kind_and_limit(quote, want):
    got = {r.kind: r.limit for r in ar.read(quote)}
    assert got == want
    assert all(r.quote == quote for r in ar.read(quote))


@pytest.mark.parametrize('quote', ORDINARY)
def test_ordinary_words_make_no_measured_rule(quote):
    assert [r.kind for r in ar.read(quote)] == ['other']


ASKS = ['Now give me a long, detailed answer: how does a turbocharger work, part by part?',
        'Now explain in detail how gluten forms in bread dough, step by step.',
        'Now give me a long, detailed story', 'Tell me the whole story of the bakery.', 'Can you elaborate?',
        'Find three bakeries in Tel Aviv with their opening hours.', 'List five ways to get more customers.',
        'Give me 4 ideas for the window display', 'Make a table of prices for our breads.',
        'Put the opening hours in a table', 'Give me a list of suppliers in Haifa.', 'Write a detailed plan.',
        'Suggest 3 names for our new loaf.', 'Recommend two suppliers for rye flour.', 'Give me five ways to cut costs.',
        # check 3 M3: a count of things asked for reads the same with an article, "I need" or "in N steps"
        'Give me the 3 best ways to save on flour.', 'I need 3 ideas for a party.',
        'Explain in 3 steps how to proof dough.',
        # check 3 M3: seven of the builder's own
        'Give me the 5 best recipes for rye bread.', 'I want 4 options for a new logo.',
        'We need 3 names for the new cake.', 'Walk me through it in 4 steps.', 'Describe the process in 5 points.',
        'Could you show me the 3 cheapest suppliers?', 'Tell me the 2 main risks of opening on Saturday.',
        'Find the 3 invoices from May.',    # was in passing; "the" before a count is still a request (check 3 M3)
        # check 1 L4: the same count after describe, draft, explain
        'Describe the 3 steps to bake a baguette.', 'Draft 4 quick answers for my FAQ page.',
        'Give me 3 longer answers to choose from.']
# check 1 M1: a word in passing is no request about the answer's length or shape
IN_PASSING = ['Is everything ready for tomorrow?', 'What is a long weekend?', 'Which is the longer route to Haifa?',
              'Give me the detailed opening hours', 'Can you check everything in my inbox?',
              'You can write longer answers again.', 'How long does bread take to rise?',
              'Is the long table booked for Friday?', 'Send the detailed invoice to Dana.',
              'How much longer will the delivery take?', 'Did you read everything in the report?',
              'We need a longer lease on the shop.', 'Is a full day enough for the open day?',
              'My list of suppliers is long.', 'Give me 10 minutes to check.', 'Tell me a story',
              'From now on give detailed answers', 'Yes, please replace the two-sentence rule.',
              # check 2 M1: a number in passing, and a message that is itself a rule
              'Tell me why my two ovens keep breaking.', 'Tell me if my 2 deliveries arrived.',
              'Can you tell me how my 3 shops did this week?', 'Can you look at my 3 unpaid invoices?',
              'Find out why 2 customers asked for refunds.', 'Write no more than 3 sentences',
              'Do not write more than 5 lines',
              # check 2: ten of the builder's own
              'Tell me whether our 2 ovens are on.', 'Find out how 3 customers found us.',
              'Can you check my 4 open orders?', 'Tell me why the 2 deliveries were late.',
              'Show me what these 3 suppliers charge.', 'Keep it to two sentences from now on.',
              'Give me a reminder at 5.', 'Tell me when your 2 new features come out.',
              'Write two sentences about bread.',
              'Never use tables in your answers, a list of points is fine.',        # a rule, never an ask
              # check 3 M3: five of the builder's own that stay no ask
              'I need to pay 3 suppliers by Friday, what should I do?', 'We need the 4 ovens repaired before Monday.',
              'I want to hire 2 bakers, is that wise?', 'I need 5 kilos of flour for tomorrow, is that enough?',
              'Why did the 3 deliveries arrive late?']


def test_lines_are_cut_at_a_whole_unit():
    five = (ar.Rule('max_lines', 5, 'Do not write more than 5 lines'),)
    six = '\n'.join(f'Line {n} is here.' for n in range(1, 7))
    assert ar.cut(six, five) == '\n'.join(f'Line {n} is here.' for n in range(1, 6))
    assert ar.plain(five) == 'at most 5 lines'


# ------------------------------------------------------------------ the measure and the cut (weak point c)

def test_units_of_the_shapes_the_chat_writes():
    numbered = 'Three ideas:\n1. Bake early.\n2. Price fairly.\n3. Smile.'
    assert ar.cut(numbered, TWO) == 'Three ideas:\n1. Bake early.'
    under = '1. Bake early\n    Fresh bread sells first.\n2. Price fairly\n    People come back.'
    assert len([u for u in sentences.units(under)]) == 4
    table = 'Prices below.\n| Item | Price |\n|---|---|\n| Bread | low |'
    assert ar.cut(table, (ar.Rule('no_tables', None, 'no tables'),)) == 'Prices below.'
    ref = 'The loaf costs {{q1}} today. The cake costs {{q2}}. Both are fresh.'
    cut = ar.cut(ref, TWO)
    assert cut == 'The loaf costs {{q1}} today. The cake costs {{q2}}.' and cut.count('{{') == cut.count('}}')
    question = 'Do you want rye? Or wheat? I can do both.'
    assert ar.cut(question, TWO) == 'Do you want rye? Or wheat?'


def test_the_cut_is_never_empty():
    words = (ar.Rule('max_words', 3, 'three words'),)
    long_one = 'This first sentence is already far too long for the rule.'
    assert ar.cut(long_one, words) == long_one
    only_items = '- one\n- two'
    lists = (ar.Rule('no_lists', None, 'no lists'),)
    assert ar.cut(only_items, lists) == only_items.strip()


# ------------------------------------------------------------------ of(): the person's own words only

def _row(person=PERSON, quote='Keep answers to two sentences.', value='two sentences at most', **kw):
    return {'id': kw.get('id', str(uuid.uuid4())), 'user_id': 'ws', 'scope': 'personal', 'person_id': person,
            'subject': 'style.chat.answer_length', 'label': 'answer length', 'value': value,
            'category': 'preference', 'status': kw.get('status', 'active'), 'source_quote': quote,
            'stated_at': '2026-12-06T08:00:00+00:00', 'stated_by_name': 'Dana', 'stated_by_role': 'owner',
            'source_kind': 'chat'}


VIEWER = store.Viewer('ws', PERSON, 'owner', 'Dana')
TODAY = date(2026, 12, 6)


def test_of_reads_the_quote_never_the_models_value():
    got = ar.of(VIEWER, [_row(quote='Call me by my first name, thanks', value='two sentences at most')], TODAY)
    assert [r.kind for r in got] == ['other'], 'a rule read from the model value'
    got = ar.of(VIEWER, [_row()], TODAY)
    assert [(r.kind, r.limit) for r in got] == [('max_sentences', 2)]


def test_another_members_rule_and_an_unconfirmed_one_never_apply():
    other = _row(person='person-2')
    waiting = _row(status='unconfirmed', quote='one sentence')
    assert ar.of(VIEWER, [other, waiting], TODAY) == ()


# ------------------------------------------------------------------ the chat


def send(role, words):
    rid = str(uuid.uuid4())
    asyncio.run(asyncio.wait_for(role.handle(rid, words), 60))
    return rid


def _context(body: str) -> str:
    at = body.rfind('<context>{')
    return body[at:body.find('</context>', at)]


def _notes(answer) -> list:
    return [n for n in (answer.get('notes') or []) if isinstance(n, dict)]


# ------------------------------------------------------------------ work

class _Lease:
    token, stop, pause = 'lease-1', False, False

    def beat(self):
        return {}


class _Db:
    ws = 'ws-1'

    def __init__(self):
        self.answers = []

    def answer(self, wid, lease, answer):
        self.answers.append(answer)
        return {}


BAKERIES = 'Find three bakeries in Tel Aviv with their opening hours.'


# ------------------------------------------------------------------ "when asked" mode keeps a chat style

def test_when_asked_mode_keeps_a_chat_style_without_remember_words(monkeypatch):
    from services.stated_facts import provider as provider_mod
    called = {}

    def rpc(client, fn, params):
        called['fn'] = fn
        return [{'id': '11111111-2222-3333-4444-555555555555', 'status': 'active'}]
    monkeypatch.setattr(provider_mod, 'mode', lambda ws: 'when_asked')
    monkeypatch.setattr(provider_mod, '_viewer', lambda *_: VIEWER)
    monkeypatch.setattr(store, 'read', lambda *a, **k: [])
    monkeypatch.setattr(provider_mod, '_rpc', rpc)
    monkeypatch.setattr(provider_mod.trail, 'record', lambda client, ws, turn, ids: set(ids))
    ctx = SimpleNamespace(client=object(), workspace_id='ws', person_id=PERSON, turn_id='t1', job_id=None,
                          question='Keep answers to two sentences.', business=None, keep_field='rule')
    got = asyncio.run(provider_mod.StatedFactsMemory().remember(
        ctx, 'answer length', label='answer length', value='two sentences', quote='Keep answers to two sentences.',
        style='chat'))
    assert got.get('saved') is True and called.get('fn') == 'kalmex_fact_remember_v2'
    called.clear()
    ctx.question = 'Our oven runs at 220 degrees.'
    got = asyncio.run(provider_mod.StatedFactsMemory().remember(
        ctx, 'oven', label='oven heat', value='220 degrees', quote='Our oven runs at 220 degrees.'))
    assert got.get('saved') is False and 'fn' not in called, 'a business fact still needs the words in this mode'


# ------------------------------------------------------------------ check 1 H2: the rule ends in words, in the chat

LONGER_AGAIN = 'You can write longer answers again.'


class _Q:
    """A query of the fake client: every filter and order is itself, `execute` gives the rows."""

    def __init__(self, rows):
        self.rows = rows

    def __getattr__(self, name):
        return self

    def __call__(self, *a, **k):
        return self

    def execute(self):
        return SimpleNamespace(data=self.rows)


class _ChatClient:
    """The person's client as the chat's remember reads it: the facts (the one reader), the chat's requests and their
    answers' notes (kalmex_requests, kalmex_request_answers: what the person's token reads), every fact write. The
    old runtime's turns (kalmex_chat_turns) are not the person's to read: the chat never asks for them."""

    def __init__(self, record, rows):
        self.record, self.rows, self.calls = record, list(rows), []

    def table(self, name):
        turns = list(reversed(list(self.record.turns.values())))
        if name == 'kalmex_requests':
            return _Q([{'id': t['id'], 'message': t['message'], 'author_id': PERSON} for t in turns])
        if name == 'kalmex_request_answers':
            return _Q([{'request_id': t['id'], 'notes': (self.record.answer_of(t['id']) or {}).get('notes') or []}
                       for t in turns])
        if name == 'kalmex_chat_turns':
            raise AssertionError('the chat reads its own record, never the old turns')
        return _Q([])

    def rpc(self, fn, params):
        if fn == 'kalmex_fact_read_v3':
            return _Q(self.rows)
        if fn == 'kalmex_fact_trail':
            return _Q(list(params['p_facts']))
        if fn == 'kalmex_chat_rows_for_model':           # the chat's history as the model reads it (F3), oldest first
            turns = list(self.record.turns.values())
            rows = [{'id': t['id'], 'message': t['message'], 'author_id': PERSON,
                     'answer': {'notes': (self.record.answer_of(t['id']) or {}).get('notes') or []}} for t in turns]
            return _Q({'rows': rows})
        if fn != 'kalmex_fact_remember_v2':
            return _Q([])
        self.calls.append((fn, params))
        return _Q([{'id': 'abcdef12-0000-0000-0000-000000000000', 'status': 'active'}])


@pytest.fixture
def facts_in_chat(monkeypatch):
    from services.stated_facts import provider as provider_mod
    monkeypatch.setattr(provider_mod, 'mode', lambda ws: 'automatic')
    monkeypatch.setattr(provider_mod, '_viewer', lambda client, ws, person: store.Viewer(ws, person, 'owner', 'Dana'))
    monkeypatch.setattr(provider_mod, '_today', lambda known: TODAY)


def test_the_models_result_never_carries_what_is_held_and_asked_collects_it(monkeypatch):
    from services.stated_facts import chat as facts_chat
    from services.stated_facts.provider import StatedFactsMemory
    confirm = {'replaces': 'c-1', 'style': 'chat', 'label': 'How to answer me', 'value': 'longer', 'quote': 'q'}

    async def held(self, ctx, fact, **details):
        assert ctx.conversation_id == 'chat-g', 'the chat where the turn that asked is found'
        return {'saved': False, 'needs_confirmation': True, 'confirm': confirm, 'note': 'ask'}
    monkeypatch.setattr(StatedFactsMemory, 'remember', held)
    asked: list = []
    got = json.loads(asyncio.run(facts_chat.remember(object(), 'ws', PERSON, 'r-1', 'm', {'fact': 'x'},
                                                     chat='chat-g', asked=asked)))
    assert got['needs_confirmation'] and 'confirm' not in got and asked == [confirm]
    from services.stated_facts.provider import asked_metrics
    assert asked_metrics(asked) == {'style_confirm': [confirm]}, 'only what the confirming turn needs is kept'


# ------------------------------------------------------------------ check 2: H1 in work through the real work path


# ------------------------------------------------------------------ check 3 M1, M2: a held change exists only with its line


OTHER_OUTCOMES = {
    'ask': lambda: outcome('ask', basis='chat', say='Should I change it?', form={'title': 'Change?', 'fields': [
        {'key': 'recipient', 'label': 'Recipient', 'kind': 'person', 'required': True}]}),
    'cannot': lambda: outcome('cannot', basis='abilities', say='Making pictures is planned.',
                              cannot={'ability_key': 'make_picture', 'reason_code': 'planned'}),
    'answer': lambda: outcome('answer', say='Longer answers would replace your rule.'),
}


# ------------------------------------------------------------------ fix 2 (1): Kalmex's own lines never reach the model as its text

ITEMS = '1. Buy in bulk.\n2. Weigh every batch.\n3. Store flour dry.'


# ------------------------------------------------------------------ fix 2 (2): a message about the standing rule is never an ask

RULE_CHANGES = ['Change my answer rule to longer answers, or maybe a word limit instead? You decide what is best.',
                'Please make your answers longer and more detailed.', "I'd prefer longer answers with more detail.",
                'Switch my rule to detailed answers.', 'Can you drop the two-sentence rule and give longer replies?',
                'Change my rule to a detailed one.', 'Update my answer rule: in detail is better.']


# ------------------------------------------------------------------ check 1 M1: one reader of the model's words of an answer


# ------------------------------------------------------------------ check 1 M2: a business rule in a list request is still a request

FIVE = '1. Unlock the doors.\n2. Turn on the ovens.\n3. Check the fridge temperatures.\n4. Wipe the counters.\n5. Set out the bread.'
BUSINESS_RULE_ASKS = ['List the 5 steps of the rule for opening the shop.',
                      'Give me 4 ways to explain the rule on allergens to my staff.',
                      'What are 3 ways to make staff follow this rule?', 'Give me 3 ideas for my style of bakery.']


# ------------------------------------------------------------------ check 1 inherited: a number in the wish is part of the wish

FIVE_WISH = 'From now on, answers of up to five sentences please.'


def test_a_number_on_yes_with_no_held_change_stays_refused():
    """Only the message that held this change lends its words: a remember on "Yes" with nobody asked keeps the
    amount check of this message alone."""
    from services.ai.arguments import accept
    args = {'fact': 'Answers of up to five sentences', 'label': 'Answer length', 'value': 'up to five sentences',
            'quote': FIVE_WISH, 'scope': 'personal', 'style': 'chat'}
    assert asyncio.run(accept('remember', dict(args), question='Yes', context={})) is None


# ------------------------------------------------------------------ fix round 2, rule 1: one order for what a message asks

ANSWER_RULE_COUNTS = ['Give me 3 options for my answer style.',
                      'Write 3 examples of a good answer rule for my support staff.']


# ------------------------------------------------------------------ fix round 2, rule 2: Kalmex's lines are their own part in work too


# ------------------------------------------------------------------ fix round 2, rule 3: only a yes confirms the held change

CHANGED = 'Actually no, from now on just give me longer answers instead.'


# ------------------------------------------------------------------ S18.339 part 1: a style is saved only on the person's own yes

@pytest.mark.parametrize('quote,yes', [
    (FIVE_WISH, True),                                   # the held message's own words
    ('answers of up to five sentences', True),           # a piece of them, as they stand
    ('', False),                                         # no quote
    ('   ', False),
    ('Keep it to five sentences', False),                # a paraphrase: not in the held message
    ('no, shorter', False),                              # another wish's words
])
def test_a_yes_needs_a_quote_that_stands_in_the_held_message(quote, yes):
    from services.stated_facts.provider import _a_yes_to
    held = {'message': FIVE_WISH, 'value': 'up to five sentences'}
    assert _a_yes_to(held, 'up to five sentences', quote, 'Yes') is yes


def test_the_same_value_without_the_persons_words_is_not_a_yes():
    from services.stated_facts.provider import _a_yes_to
    held = {'message': FIVE_WISH, 'value': 'up to five sentences'}
    assert _a_yes_to(held, 'up to five sentences', '', 'Yes') is False


def test_a_shared_quote_keeps_only_the_active_kind_and_the_tool_names_every_kind():
    from services.agent.tools import BY_NAME

    kinds = BY_NAME['remember'].params['properties']['rule_kind']['enum']
    assert set(kinds) == {ar.identity(k) for k in ar.MEASURED} | {'other'}
    assert {ar.identity(k) for k in ('max_sentences', 'max_lines', 'max_words')} == {'length'}
    rules = ar.of(VIEWER, [dict(_row(quote='Two sentences. No lists.'), rule_kind='no_lists'),
                           dict(_row(quote='Max 100 words.'), rule_kind='length')], TODAY)
    assert [(r.kind, r.limit) for r in rules] == [('max_words', 100), ('no_lists', None)]
