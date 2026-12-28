"""S10 - MODEL-SELECTOR-M5: when the chosen model's provider pauses, and when a model is retired (checks/design-model-selector
Part 8 and Part 3.5; the M5 row of Part 10; codex MODEL-SELECTOR-M5.md). Fakes only: the provider's HTTP answers are
the FrontFake's (a status number is the provider's error), the record is the memory record with the rules of the
database read; no model is called, nothing leaves the machine.

  kinds       the pause kinds (a server error, a time out, the network, a cut stream, a rate limit) and the stop
              kinds (the key refused, the key not allowed, the account out of credit, a retired model)
  order       the handover is the next level of the resolve order, of the paused model's class, within the person's
              allowance, another provider's recommendation before the paused provider's
  mark        a paused model is skipped for 60 s in this process, then tried again; a skip that would leave nothing
              tries it anyway
  reply       acceptance 10: a 529 hands over and the routing names both; a 401 never hands over and says the key was
              refused; nothing left: the one retry, then the plain line
  lifecycle   a pause that ends mid-request, two requests racing the skip mark, a model retired while a work runs on it
  jobs        a work whose model pauses or whose key is refused ends plainly (never another model unasked)
  mover       the provider lists' store runs the mover; its notices in the one view, with the model of the next level
"""
from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import pytest

from services.ai import catalog, errors, pauses, selection
from tests.memory_record import MemoryRecord

SONNET, HAIKU, OPUS, FABLE = 'claude-sonnet-5-5', 'claude-haiku-5-5', 'claude-opus-5-5', 'claude-fable-5-1'
SAY = 'Hello there. This is a short answer of two sentences.'


class Clock:
    """The skip mark's clock, moved by the test."""

    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(pauses, 'clock', c)
    return c


def inputs(**values) -> selection.Inputs:
    """One read as the database gives it: an owner (unless role says otherwise) with an Anthropic key."""
    role = values.pop('role', 'owner')
    allowance = values.pop('allowance', None)
    keys = values.pop('keys', ('ANTHROPIC_API_KEY',))
    return selection.Inputs.of({'role': role, 'chat_author': True, 'chat': values.get('chat'),
                                'person': values.get('person'), 'business': values.get('business'),
                                'allowance': allowance, 'keys': list(keys), 'listed': [], 'lists': [],
                                'answer_models': [SONNET, HAIKU, OPUS]})


def chosen(kind='conversation', **values) -> selection.Choice:
    return selection.decide(kind, inputs(**values))


# ------------------------------------------------------------------ kinds

@pytest.mark.parametrize('error,pause,stop', [
    (errors.ServerError(), True, None), (errors.ProviderTimeoutError(), True, None), (errors.NetworkError(), True, None),
    (errors.StreamInterruptedError(), True, None), (errors.RateLimitError(), True, None),
    (asyncio.TimeoutError(), True, None),
    (errors.AuthenticationError(), False, 'key_refused'), (errors.PermissionDeniedError(), False, 'key_not_allowed'),
    (errors.QuotaExceededError(), False, 'provider_quota'), (errors.ModelNotFoundError(), False, 'model_retired'),
    (errors.RefusalError(), False, None), (errors.BadRequestError(), False, None),
    (errors.InputTooLongError(), False, None), (ValueError(), False, None),
])
def test_the_pause_kinds_and_the_stop_kinds(error, pause, stop):
    """Design Part 8: a pause is the provider or the way to it down or busy for a while; the business's own key or
    account and a retired model are never a pause (another provider would spend another key unasked); anything else
    (a refusal, a bad request, a prompt too long) is neither: the request's own one retry."""
    kind = pauses.kind_of(error)
    assert pauses.is_pause(kind) is pause and pauses.stop_code(kind) == stop


def test_the_rules_are_data_in_the_catalogue():
    """Rule 10: the kinds, the stop codes, the minute and the kinds that hand over live in catalogue/rules.json."""
    rules = catalog.default().rules['pauses']
    assert rules['skip_seconds'] == 60 and rules['handover_kinds'] == ['conversation', 'jobs']
    assert set(rules['kinds']) == {'server_error', 'timeout', 'network', 'stream_interrupted', 'rate_limit'}
    assert not set(rules['kinds']) & set(rules['stop_kinds'])


# ------------------------------------------------------------------ the handover order

def test_the_handover_is_the_next_level_of_the_resolve_order():
    """The chat's pick paused: the person's own default takes over (the next level), and the skip is named."""
    c = chosen(chat=SONNET, person=HAIKU)
    assert (c.model, c.layer) == (SONNET, 'chat')
    h = selection.handover(c, [SONNET])
    assert (h.model, h.layer) == (HAIKU, 'person')
    assert ('chat', SONNET, 'paused') in h.dropped


def test_a_handover_never_goes_to_a_model_the_member_may_not_use():
    """A member under the starting rule (only the business default): their own pick is not theirs to run, so when the
    business default pauses there is nothing left (A8); with "any" their own pick takes over."""
    c = chosen(role='member', person=HAIKU, business=SONNET)
    assert (c.model, c.layer) == (SONNET, 'business')
    assert ('person', HAIKU, 'not_allowed') in c.dropped
    h = selection.handover(c, [SONNET])
    assert h.model is None
    assert ('person', HAIKU, 'not_allowed') in h.dropped
    c = chosen(role='member', person=HAIKU, business=SONNET, allowance={'mode': 'any', 'models': []})
    assert c.model == HAIKU


def test_a_reply_never_hands_over_to_a_heavy_model():
    """Design Part 8: the handover keeps the paused model's class (computed from figures, 3.3): a light reply model's
    pause never moves the reply onto a heavy model, even one the person chose for themselves."""
    assert catalog.class_of(SONNET) == 'light' and catalog.class_of(OPUS) == 'heavy'
    h = selection.handover(chosen(chat=SONNET, person=OPUS), [SONNET])
    assert h.model is None and ('person', OPUS, 'other_class') in h.dropped
    assert selection.handover(chosen(chat=SONNET, person=OPUS, business=HAIKU), [SONNET]).model == HAIKU


def test_kalmexs_recommendation_of_another_provider_comes_first(monkeypatch):
    """Design Part 8: in a handover, Kalmex's recommendation on another provider with a key comes before the paused
    provider's next model; outside a handover the catalogue's own order stands."""
    base = catalog.default()
    ratings = {**base.ratings, 'recommended': {**base.ratings['recommended'],
                                               'pictures': {'anthropic': [OPUS, FABLE], 'openai': ['gpt-6-astra']}}}
    cat = catalog.Catalogue({'models': base.models, 'providers': base.providers}, base.measured_doc, ratings,
                            base.kinds_doc, base.rules)
    monkeypatch.setattr(cat, 'ready_for', lambda *args: True)
    both = inputs(keys=('ANTHROPIC_API_KEY', 'OPENAI_API_KEY'))
    assert selection.recommendation('pictures', both, cat=cat)[0] == OPUS
    assert selection.recommendation('pictures', both, cat=cat, paused=frozenset({OPUS}), handover_from=OPUS)[0] == \
        'gpt-6-astra'
    only = inputs()
    assert selection.recommendation('pictures', only, cat=cat, paused=frozenset({OPUS}), handover_from=OPUS)[0] == FABLE


def test_no_model_left_is_a_choice_without_one():
    h = selection.handover(chosen(), [SONNET])
    assert h.model is None and ('kalmex', SONNET, 'paused') in h.dropped


# ------------------------------------------------------------------ the skip mark

def read_of(record):
    def read(kind, chat, models):
        return record.model_choice_inputs(kind, chat, models)
    return read


def test_a_paused_model_is_skipped_for_a_minute_then_tried_again(clock):
    """The 60 s skip mark (design Part 8): within the minute the chat's pick is passed over (and named as paused),
    after it the setting is tried again; the setting itself never changed."""
    r = MemoryRecord(conversation_id='chat-1', author_id='person-1')
    r.set_model('chat', 'conversation', SONNET)
    r.set_model('person', 'conversation', HAIKU)
    pauses.mark(SONNET)
    c = selection.resolve('conversation', chat='chat-1', read=read_of(r))
    assert c.model == HAIKU and ('chat', SONNET, 'paused') in c.dropped
    clock.now += 59.9
    assert selection.resolve('conversation', chat='chat-1', read=read_of(r)).model == HAIKU
    clock.now += 0.1
    assert pauses.skipped() == frozenset()
    c = selection.resolve('conversation', chat='chat-1', read=read_of(r))
    assert (c.model, c.layer, c.dropped) == (SONNET, 'chat', ())
    assert r.model_settings[('chat', 'person-1', 'chat-1', 'conversation')] == SONNET


def test_a_skip_that_leaves_nothing_tries_the_paused_model_anyway(clock):
    """Skipping the only model that can answer helps nobody: it is tried, and the call meets the pause or not."""
    r = MemoryRecord(conversation_id='chat-1', author_id='person-1')
    pauses.mark(SONNET)
    c = selection.resolve('conversation', chat='chat-1', read=read_of(r))
    assert c.model == SONNET and c.layer == 'kalmex'


def test_the_skip_mark_is_only_for_the_kinds_that_hand_over(clock):
    """Replies and background work hand over; a search has the next company of its own order (web_search.py)."""
    r = MemoryRecord(conversation_id='chat-1', author_id='person-1')
    r.set_model('business', 'search', FABLE)
    r.set_model('business', 'jobs', FABLE)
    pauses.mark(FABLE)
    assert selection.resolve('search', chat='chat-1', read=read_of(r)).model == FABLE
    assert selection.resolve('jobs', chat='chat-1', read=read_of(r)).model != FABLE


def test_two_marks_racing_keep_the_later_time(clock):
    """Lifecycle, two requests racing the skip mark: many threads mark at once at different times; the
    latest stands, never an earlier one, and every read in between sees the model skipped."""
    seen = []
    times = [clock.now + i * 0.5 for i in range(40)]

    def one(at):
        pauses.mark(SONNET, now=at)
        seen.append(SONNET in pauses.skipped(now=at))
    threads = [threading.Thread(target=one, args=(t,)) for t in times]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(seen)
    last = max(times) + 60
    pauses.mark(SONNET, now=clock.now - 100)                    # a request that marked late, with an earlier time
    assert SONNET in pauses.skipped(now=last - 0.01) and SONNET not in pauses.skipped(now=last)


# ------------------------------------------------------------------ the reply (acceptance 10)


# ------------------------------------------------------------------ lifecycle


# ------------------------------------------------------------------ the mover and its notices

def test_storing_the_lists_runs_the_mover(monkeypatch):
    """Design 3.5: once a provider's list is stored, every level of the setting is moved off what it marks retired;
    a mover that fails leaves the stored lists standing; nothing stored, nothing moved."""
    from services.ai import model_lists, router
    avail = router.Availability('ws-1', {'anthropic': True, 'openai': False, 'google': False}, {})
    monkeypatch.setattr(model_lists, 'availability_sync', lambda ws: avail)
    import services.connections as connections
    monkeypatch.setattr(connections, 'connection', lambda *a, **k: 'test-key')
    stored, moved = [], []
    monkeypatch.setattr(model_lists, '_store_sync', lambda ws, p, models: stored.append(p) or
                        {'new': [], 'retired': [OPUS], 'back': []})
    monkeypatch.setattr(model_lists, 'move_retired_sync', lambda ws: moved.append(ws) or 3)

    async def fetch(provider, key):
        return [{'model': SONNET, 'status': 'current'}]
    got = asyncio.run(model_lists.refresh('ws-1', fetcher=fetch))
    assert stored == ['anthropic'] and moved == ['ws-1'] and got['moved'] == 3

    def broken(ws):
        raise RuntimeError('down')
    monkeypatch.setattr(model_lists, 'move_retired_sync', broken)
    got = asyncio.run(model_lists.refresh('ws-1', fetcher=fetch))
    assert got['providers']['anthropic']['ok'] and got['moved'] == 0

    async def failing(provider, key):
        raise model_lists.ListError(provider, 'the provider could not be reached')
    monkeypatch.setattr(model_lists, 'move_retired_sync', lambda ws: moved.append('again') or 1)
    got = asyncio.run(model_lists.refresh('ws-1', fetcher=failing))
    assert got['moved'] == 0 and moved == ['ws-1']


def test_the_mover_is_called_with_the_scopes_client(monkeypatch):
    from services.ai import model_lists
    import services.supabase_client as sc
    calls = []

    class Rpc:
        def execute(self):
            return SimpleNamespace(data={'moved': 2})

    class Db:
        def rpc(self, name, params):
            calls.append((name, params))
            return Rpc()
    monkeypatch.setattr(sc, 'get_supabase', lambda: Db())
    assert model_lists.move_retired_sync('ws-1') == 2
    assert calls == [('kalmex_model_retired_move_v2', {'p_user': 'ws-1'})]

    class Refusing(Db):
        def rpc(self, name, params):
            raise RuntimeError("{'code': '42501', 'message': 'Only the server or an owner or admin'}")
    monkeypatch.setattr(sc, 'get_supabase', lambda: Refusing())
    assert model_lists.move_retired_sync('ws-1') == 0, "a member's request moves nothing and fails nothing"


NOTICES = [
    {'id': 'n1', 'level': 'chat', 'kind': 'conversation', 'model': 'claude-sonnet-4-6', 'provider': 'anthropic',
     'chat_id': 'chat-1', 'moved_at': '2026-11-28T09:00:00+00:00'},
    {'id': 'n2', 'level': 'person', 'kind': 'conversation', 'model': 'claude-opus-4-6', 'provider': 'anthropic',
     'chat_id': None, 'moved_at': '2026-11-28T09:00:00+00:00'},
    {'id': 'n3', 'level': 'business', 'kind': 'jobs', 'model': 'claude-opus-4-6', 'provider': 'anthropic',
     'chat_id': None, 'moved_at': '2026-11-28T09:00:00+00:00'},
    {'id': 'n4', 'level': 'chat', 'kind': 'video', 'model': 'claude-opus-4-6', 'provider': 'anthropic',
     'chat_id': 'chat-1', 'moved_at': '2026-11-28T09:00:00+00:00'},
]


def test_the_view_says_each_notice_with_the_model_of_the_next_level():
    """The notices in the one view (GET /models): each names the retired model and what runs its kind now (the next
    level of the resolve order once the level was cleared); a kind this deployment does not show says nothing."""
    from tests.test_model_view import view
    r = MemoryRecord(conversation_id='chat-1', author_id='person-1')
    r.set_model('person', 'conversation', HAIKU)
    v = view(r, notices=NOTICES, honoured=('conversation', 'jobs', 'search', 'pictures'))
    got = {m['id']: m for m in v['moved']}
    assert set(got) == {'n1', 'n2', 'n3'}
    assert got['n1']['now'] == HAIKU and got['n1']['here'] and got['n1']['label'] == 'Claude Sonnet 4.6'
    assert got['n2']['now'] == SONNET, "the person's default cleared: the business default, else Kalmex's pick"
    assert got['n3']['now'] == HAIKU and got['n3']['level'] == 'business', 'background work goes with the replies when nobody picked for it'
    assert all(m['provider'] == 'anthropic' for m in v['moved'])


def test_kalmexs_own_pick_moved_off_a_retired_model_is_said():
    """The fourth level (Kalmex's pick): a recommended model the provider retired is skipped by the resolve order
    itself, and the view says so for a kind that runs on Kalmex's pick, with nothing to close."""
    from tests.test_model_view import view
    r = MemoryRecord(conversation_id='chat-1', author_id='person-1')
    r.provider_lists = {'anthropic': {OPUS: 'current', FABLE: 'current', SONNET: 'retired', HAIKU: 'current'}}
    base = catalog.default()
    ratings = {**base.ratings, 'recommended': {**base.ratings['recommended'], 'conversation': {'anthropic': [SONNET, HAIKU]}}}
    cat = catalog.Catalogue({'models': base.models, 'providers': base.providers}, base.measured_doc, ratings,
                            base.kinds_doc, base.rules)
    v = view(r, cat=cat, honoured=('conversation', 'jobs'))
    (m,) = [x for x in v['moved'] if x['level'] == 'kalmex']
    assert (m['kind'], m['model'], m['now'], m['id']) == ('conversation', SONNET, HAIKU, None)
    r.set_model('business', 'conversation', HAIKU)
    assert not [x for x in view(r, cat=cat, honoured=('conversation', 'jobs'))['moved'] if x['level'] == 'kalmex']


def test_closing_a_notice_is_the_persons_own_write(monkeypatch):
    """POST /models/moves/{mid}/seen writes seen_at with the person's own token, only where it is still open; nothing
    changed (another person's, or closed already) answers 404."""
    from routers import models as route
    from services.refusals import Refused
    updates = []

    class Q:
        def __init__(self, rows):
            self.rows, self.filters = rows, []

        def update(self, change):
            updates.append(change)
            return self

        def eq(self, k, v):
            self.filters.append((k, v))
            return self

        def is_(self, k, v):
            self.filters.append((k, v))
            return self

        def execute(self):
            return SimpleNamespace(data=self.rows)

    found = Q([{'id': 'n1'}])
    monkeypatch.setattr(route, 'get_supabase', lambda: SimpleNamespace(table=lambda name: found))
    monkeypatch.setattr(route, '_person', lambda: 'person-1')
    assert asyncio.run(route.seen(__import__('uuid').UUID(int=1), user='ws-1')) == {
        'id': '00000000-0000-0000-0000-000000000001', 'seen': True}
    assert ('user_id', 'ws-1') in found.filters and ('seen_at', 'null') in found.filters
    assert set(updates[0]) == {'seen_at'}
    none = Q([])
    monkeypatch.setattr(route, 'get_supabase', lambda: SimpleNamespace(table=lambda name: none))
    with pytest.raises(Refused) as got:
        asyncio.run(route.seen(__import__('uuid').UUID(int=2), user='ws-1'))
    assert got.value.status_code == 404


def test_the_route_is_ruled():
    from services import auth
    assert auth.ROUTE_RULES['POST /models/moves/{mid}/seen'] == {'kind': 'workspace'}
    assert ('/models/moves/', 'mid', 'kalmex_model_moves') in auth.OBJECT_RULES


# ------------------------------------------------------------------ one path

def test_no_backup_model_is_left():
    """Rule 5: the handover replaces the fixed backup model (design Part 8); nothing reads it any more."""
    import json
    from pathlib import Path
    backend = Path(__file__).resolve().parents[1]
    conf = json.loads((backend / 'services' / 'brain' / 'data' / 'models.json').read_text(encoding='utf-8'))
    assert 'backup' not in conf['conversation']
    for path in ('services/mind/talk.py', 'services/mind/loop.py'):
        assert "'backup'" not in (backend / path).read_text(encoding='utf-8'), path


# ------------------------------------------------------------------ S10 - MODEL-SELECTOR-M5-FIX (CHECK-M5)


@pytest.mark.parametrize('rule', [None, {'mode': 'only_default', 'models': []},
                                  {'mode': 'default_or_cheaper', 'models': []},
                                  {'mode': 'list', 'models': [HAIKU]}, {'mode': 'any', 'models': []}])
def test_m1_a_handover_from_the_business_default_keeps_the_members_allowance(rule):
    """M-1: a member whose business default (Claude Haiku 5.5) pauses is never moved to a model the business does
    not allow them (Kalmex's pick, Claude Sonnet 5.5, dearer): with every mode but "any" there is no handover (the
    plain line follows); with "any", Sonnet takes over."""
    c = chosen(role='member', business=HAIKU, allowance=rule)
    assert (c.model, c.layer) == (HAIKU, 'business')
    h = selection.handover(c, [HAIKU])
    if rule and rule['mode'] == 'any':
        assert h.model == SONNET
    else:
        assert h.model is None and ('kalmex', SONNET, 'not_allowed') in h.dropped, h


def test_m1_a_members_own_allowed_pick_hands_over_only_within_the_list():
    """M-1: a member's own pick allowed by the list (Haiku) pauses: Kalmex's pick (Sonnet) is not on the list, so no
    handover."""
    c = chosen(role='member', person=HAIKU, business=HAIKU, allowance={'mode': 'list', 'models': [HAIKU]})
    assert c.model == HAIKU
    assert selection.handover(c, [HAIKU]).model is None


# ------------------------------------------------------------------ the account at its limit

SOL = 'gpt-6.2-sol'
TWO = ('ANTHROPIC_API_KEY', 'OPENAI_API_KEY')


def two_companies(**values) -> selection.Choice:
    """A choice of a business that holds the keys of two companies."""
    read = inputs(keys=TWO, **values)
    read.answer_models = (SONNET, HAIKU, OPUS, SOL)
    return selection.decide('conversation', read)


def refused(choice: selection.Choice) -> set:
    """What the loop names when the account of the choice's company refused: every model of that company."""
    return {m for m in catalog.default().models if catalog.provider_for(m) == choice.provider}


def next_message(choice: selection.Choice) -> selection.Choice:
    """The same person's next message: the read leaves the refused key out."""
    from dataclasses import replace
    from services.ai import router
    left = choice.inputs.key_names - {router.KEY_NAMES[choice.provider]}
    return selection.decide('conversation', replace(choice.inputs, key_names=left))


@pytest.mark.parametrize('role', ['owner', 'member'])
@pytest.mark.parametrize('rule', [None, {'mode': 'only_default', 'models': []},
                                  {'mode': 'default_or_cheaper', 'models': []},
                                  {'mode': 'list', 'models': [SONNET]}, {'mode': 'list', 'models': [SONNET, SOL]},
                                  {'mode': 'any', 'models': []}])
@pytest.mark.parametrize('business', [None, SONNET, HAIKU])
def test_an_account_at_its_limit_is_answered_like_the_next_message(role, rule, business):
    """The message that meets the refusal gets the model the next message gets, never more and never less."""
    c = two_companies(role=role, business=business, allowance=rule)
    assert c.provider == 'anthropic'
    h, later = selection.handover(c, refused(c)), next_message(c)
    assert (h.model, h.layer) == (later.model, later.layer)
    if rule is None or rule['mode'] == 'only_default':
        assert h.model == SOL, 'the first message of a member is answered too'


def test_the_refused_account_is_named_as_the_reason():
    """The skipped choice says its account is at its limit, the same words as the next message; a model that only
    paused keeps its own reason and its own rules."""
    c = two_companies(role='member', business=SONNET)
    assert ('business', SONNET, 'no_credit') in selection.handover(c, refused(c)).dropped
    paused = selection.handover(c, [SONNET])
    assert paused.model is None and ('business', SONNET, 'paused') in paused.dropped


def test_an_account_at_its_limit_with_no_other_key_leaves_no_model():
    c = chosen(role='member', business=SONNET)
    assert selection.handover(c, refused(c)).model is None


def test_a_search_moved_to_another_company_gives_a_member_nothing_more():
    """A search names every other company's models to stay at one company; that is no refused account."""
    read = inputs(role='member', keys=TWO, business=SONNET)
    read.answer_models = None
    c = selection.decide('search', read)
    others = {m for m in catalog.default().models if catalog.provider_for(m) != 'openai'}
    assert c.model == SONNET and selection.handover(c, others).model is None


def test_the_loop_moves_a_members_first_message_when_the_account_refuses():
    """The way the answer itself asks for it: the first refusal of the account already finds the other company."""
    from services.mind.loop import MONEY, Brain
    brain = Brain(two_companies(role='member', business=SONNET), None, 'ws-1', 'person-1', 'chat:1')
    assert brain.hand_over(MONEY) and brain.choice.model == SOL and brain.switched_from == SONNET
    assert brain.choice.dropped_list()[0] == {'layer': 'business', 'model': SONNET, 'reason': 'no_credit'}


# ------------------------------------------------------------------ a new chat begins with a model that can answer

LUNA, FIRST_SOL = 'gpt-6-luna', 'gpt-6.1-sol'


def new_chat(said=(), listed=None, **values) -> selection.Choice:
    """The first message of a new chat of a business with an Anthropic and an OpenAI key. `said`: the companies whose last word was no;
    `listed`: the models OpenAI lists for this key."""
    from dataclasses import replace
    read = replace(inputs(keys=TWO, **values), refused=frozenset(said), answer_models=(SONNET, HAIKU, OPUS, SOL, FIRST_SOL, LUNA, 'gpt-6.3-astra'))
    if listed is not None:
        read = replace(read, listed=frozenset({'openai'}), lists={'openai': dict.fromkeys(listed, 'current')})
    return selection.decide('conversation', read)


def test_nobody_chose_a_model_and_the_company_without_credit_is_known():
    assert new_chat().model == SONNET
    assert new_chat(said=['anthropic']).model == SOL, 'also when the database offers its key again after a quarter of an hour'
    assert new_chat(said=['anthropic', 'openai']).model == SONNET, 'both refused: the usual order, and the person is told why'


@pytest.mark.parametrize('level', ['chat', 'person', 'business'])
def test_a_model_somebody_chose_is_tried_again_so_a_filled_account_is_found(level):
    choice = new_chat(said=['anthropic'], **{level: SONNET})
    assert (choice.model, choice.layer) == (SONNET, level)
    assert selection.handover(choice, refused(choice)).model == SOL, 'and the message goes on with another one when it is still empty'


def test_a_key_that_does_not_list_the_recommended_model_answers_with_another_of_its_models():
    """The first message failed with provider_quota here: the one model Kalmex recommends of the other company was not on the list."""
    for listed, model in (([LUNA, FIRST_SOL], FIRST_SOL), ([LUNA], LUNA)):
        choice = new_chat(listed=listed)
        assert choice.model == SONNET and selection.handover(choice, refused(choice)).model == model
        assert new_chat(said=['anthropic'], listed=listed).model == model, 'known to have no credit: the new chat begins where an answer comes'
        assert next_message(choice).model == model
    assert selection.handover(choice := new_chat(listed=['gpt-6.3-astra']), refused(choice)).model is None, 'a reply never goes to a heavy model unasked'


def test_a_mark_of_a_moment_ago_leaves_no_message_without_an_answer(clock):
    pauses.clear()
    pauses.mark(SOL)
    choice = new_chat()
    try:
        assert selection.handover(choice, refused(choice)).model == SOL
    finally:
        pauses.clear()


def test_a_member_gets_no_more_than_the_business_gives():
    listed = [LUNA, FIRST_SOL]
    choice = new_chat(role='member', listed=listed)
    assert selection.handover(choice, refused(choice)).model == next_message(choice).model == FIRST_SOL
    choice = new_chat(role='member', business=SONNET, allowance={'mode': 'list', 'models': [SONNET]}, listed=listed)
    assert selection.handover(choice, refused(choice)).model is None


def test_the_last_words_are_read_only_where_two_companies_can_answer(monkeypatch):
    from services.ai import health
    asked = []
    monkeypatch.setattr(health, 'read', lambda ws: asked.append(ws) or {'anthropic': 'no_credit', 'openai': 'ok', 'google': 'unreachable'})
    assert selection.with_last_words({'keys': ['ANTHROPIC_API_KEY']}, 'ws') == {'keys': ['ANTHROPIC_API_KEY']} and not asked
    got = selection.Inputs.of(selection.with_last_words({'keys': list(TWO)}, 'ws'))
    assert got.refused == {'anthropic'} and asked == ['ws']
