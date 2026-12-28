"""S10 - MODEL-SELECTOR-M4: the warnings (catalog.warnings, design Part 6), the one view both model screens read (GET
/models, services/ai/model_view.py, design Part 7) and the doors around them.

The view is built from the same one read every request makes (the memory record keeps the database's rules of the
setting, MemoryRecord.model_choice_inputs) and the real catalogue, so what the screens show is what the reader
decides. A test catalogue (a copy of the real one with figures added) stands in for R-M1's figures where a line needs a
measured cost or speed: until R-M1 runs, the real catalogue measured only Claude Sonnet 5.5's replies.

  line 5   lists: only providers with a key, only the kinds this version has (no Video in Core 0)          P3, P12, A6
  line 6   the quick select: only ready models of the kind's class that the person may choose               P2
  line 7   Opus on replies: "Made for long work", W1 equal to catalog.cost to the cent, W5 before R-M1      P4 (GM3)
  line 8   a warm chat of 30 requests: the switching cost; an hour idle: none
  line 9   a member with the starting rule sees only the business default as choosable                     P2
  one path a kind no reader honours shows no control (a choice nobody reads is never offered)
  doors    GET /models reads with the person's own token, one read per kind shown; the HUD and composer read it
"""
from __future__ import annotations

import copy
from datetime import date

import pytest

from services.ai import catalog, model_view, selection
from tests.memory_record import MemoryRecord

SONNET, HAIKU, OPUS, FABLE = 'claude-sonnet-5-5', 'claude-haiku-5-5', 'claude-opus-5-5', 'claude-fable-5-1'
NEWEST = 'claude-sonnet-5-6'            # light, priced, measured by nobody yet
DAY = date(2026, 11, 28)
MIX = {'uncached_input': 900, 'cache_read': 14_000, 'cache_write_short': 400, 'cache_write_long': 0, 'output': 120}
CORE0 = ('conversation', 'jobs', 'search')


def measured_catalogue(extra=None) -> catalog.Catalogue:
    """The real catalogue with a token mix on Sonnet's replies and, if given, more measured figures (R-M1's shape)."""
    base = catalog.default()
    measured = copy.deepcopy(base.measured_doc)
    measured['models'][SONNET]['conversation']['token_mix'] = dict(MIX)
    for model, figures in (extra or {}).items():
        measured['models'].setdefault(model, {})['conversation'] = {
            'measured_on': '2026-11-29', 'effort': 'low', 'evidence': 'test', 'phases': ['new'], 'partial': False,
            **figures}
    return catalog.Catalogue({'models': base.models, 'providers': base.providers}, measured, base.ratings,
                             base.kinds_doc, base.rules)


def record(**kw) -> MemoryRecord:
    r = MemoryRecord(conversation_id='chat-1', author_id='person-1')
    for k, v in kw.items():
        setattr(r, k, v)
    return r


def inputs(r: MemoryRecord, kinds=CORE0, chat='chat-1', person='person-1', cat=None) -> dict:
    cat = cat or catalog.default()
    return {k: selection.Inputs.of(r.model_choice_inputs(k, chat, selection.candidates(k, cat), person=person))
            for k in kinds}


def view(r=None, *, kinds=CORE0, honoured=('conversation',), chat='chat-1', person='person-1', cat=None, state=None,
         retiring=None, notices=None, refused=None):
    r = r or record()
    cat = cat or catalog.default()
    return model_view.build(cat, inputs(r, kinds, chat, person, cat), shown=kinds, honoured=set(honoured), chat=chat,
                            chat_state=state, retiring=retiring, on=DAY, notices=notices, refused=refused)


def kind(v, name):
    return next(k for k in v['kinds'] if k['kind'] == name)


def codes(warnings):
    return [w['code'] for w in warnings]


# ------------------------------------------------------------------ warnings (design 6.3)

def test_line_7_opus_on_replies_is_made_for_long_work_and_twice_the_cost_to_the_cent():
    cat = measured_catalogue()
    got = cat.warnings('conversation', OPUS, SONNET, on=DAY)
    assert codes(got)[:2] == ['heavy_for_replies', 'dearer'], got
    dearer = got[1]
    usage, _ = cat.typical_usage('conversation')
    assert dearer['ratio'] == 2.0
    assert dearer['cost'] == round(catalog.cost(OPUS, usage, on=DAY), 6)
    assert dearer['ref_cost'] == round(catalog.cost(SONNET, usage, on=DAY), 6)
    assert round(dearer['cost'], 2) == round(catalog.cost(OPUS, usage, on=DAY), 2), 'to the cent'
    assert 'not_tested' in codes(got), 'Opus was never measured on the reply prompt: W5, never a speed figure'
    assert 'slower' not in codes(got)


def test_before_r_m1_reply_costs_are_not_invented():
    """The real catalogue has no token mix per reply (the 22 Nov run recorded none): no cost warning, no cost figure."""
    got = catalog.default().warnings('conversation', OPUS, SONNET, on=DAY)
    assert codes(got) == ['heavy_for_replies', 'not_tested', 'not_rated']
    assert catalog.default().typical_cost(OPUS, 'conversation', DAY) is None


def test_w2_slower_and_n1_cheaper_come_from_measured_figures():
    slow = {'first_word_ms': {'median': 2836.8, 'p90': 3000, 'n': 30}, 'decision': {'right': 99, 'total': 100},
            'committed': {'committed': 130, 'turns': 130, 'share': 1.0}}
    cat = measured_catalogue({HAIKU: {**slow, 'token_mix': None}})
    got = cat.warnings('conversation', HAIKU, SONNET, on=DAY)
    assert {'code': 'slower', 'level': 'warning', 'ratio': 2.0} in got
    assert 'not_tested' not in codes(got)
    cheaper = next(w for w in got if w['code'] == 'cheaper')
    expected = cat.typical_cost(SONNET, 'conversation', DAY) / cat.typical_cost(HAIKU, 'conversation', DAY)
    assert cheaper['level'] == 'note' and cheaper['ratio'] == round(expected, 1) and cheaper['ratio'] > 10
    assert codes(got)[0] == 'heavy_for_replies', 'over 2 s to the first word is heavy (design 3.3), from the figure'
    assert codes(got).index('cheaper') > codes(got).index('slower'), 'warnings first, notes after'


def test_w6_reliability_under_the_bar_says_how_many_were_right():
    cat = measured_catalogue({HAIKU: {'first_word_ms': {'median': 900}, 'decision': {'right': 90, 'total': 100},
                                      'committed': {'committed': 130, 'turns': 130, 'share': 1.0}}})
    got = cat.warnings('conversation', HAIKU, SONNET, on=DAY)
    assert {'code': 'reliability', 'level': 'warning', 'right': 90, 'total': 100} in got


def test_w4_a_light_model_on_jobs_and_w1j_a_dearer_job():
    cat = catalog.default()
    assert codes(cat.warnings('jobs', SONNET, OPUS, on=DAY))[0] == 'light_for_jobs'
    fable = cat.warnings('jobs', FABLE, OPUS, on=DAY)
    dearer = next(w for w in fable if w['code'] == 'dearer_job')
    usage, provisional = cat.typical_usage('jobs')
    assert not provisional, 'the job cost uses the measured planner estimate'
    assert dearer['cost'] == cat.typical_cost(FABLE, 'jobs', DAY) and dearer['ratio'] == 2.5


def test_w7_retiring_and_w9_a_price_change_within_30_days():
    cat = catalog.default()
    flash, soon = 'gemini-3.8-flash', date(2026, 12, 10)          # its price doubles on 2027-01-01
    got = cat.warnings('jobs', flash, OPUS, on=soon, listed={'status': 'retiring', 'retires_on': '2027-01-15'})
    assert {'code': 'retiring', 'level': 'warning', 'date': '2027-01-15'} in got
    change = next(w for w in got if w['code'] == 'price_change')
    assert change['date'] == '2027-01-01' and change['cost'] == cat.typical_cost(flash, 'jobs', date(2027, 1, 1))
    assert 'price_change' not in codes(cat.warnings('jobs', flash, OPUS, on=date(2026, 10, 1))), 'over 30 days away'
    # a retired model (Gemini 4 Argon since 15 Dec) has no warnings, only its reason
    assert cat.warnings('jobs', 'gemini-4-argon', OPUS, on=soon) == []


def test_line_8_a_switch_warns_only_from_a_cost_that_matters_and_never_in_an_idle_chat():
    cat = catalog.default()
    warm = {'age_seconds': 60, 'input_tokens': 15_400, 'model': SONNET}
    got = cat.warnings('conversation', OPUS, SONNET, chat=warm, on=DAY)
    switch = next(w for w in got if w['code'] == 'switch_cache')
    assert switch['cost'] == round(15_400 * (4.0 * 1.25 - 0.1) / 1_000_000, 6)        # about 0.08 USD (design 6.2)
    idle = {**warm, 'age_seconds': 3600}
    assert 'switch_cache' not in codes(cat.warnings('conversation', OPUS, SONNET, chat=idle, on=DAY))
    # a chat of one message carries about 4,500 tokens of Kalmex's own words: no model for replies warns there
    first = {**warm, 'input_tokens': 4_500}
    for model in (m for m in cat.models if m != SONNET and cat.class_of(m, DAY) == 'light'):
        assert 'switch_cache' not in codes(cat.warnings('conversation', model, SONNET, chat=first, on=DAY)), model
    assert 'switch_cache' in codes(cat.warnings('conversation', SONNET, HAIKU, chat={**warm, 'model': HAIKU,
                                                                                   'input_tokens': 25_000}, on=DAY))
    assert cat.switching_cost(SONNET, warm, DAY) is None, 'the same model re-reads nothing'


def test_a_model_that_cannot_do_the_kind_has_no_warnings_only_its_reason():
    assert catalog.default().warnings('search', 'gemini-4-hydrogen', SONNET, on=DAY) == []


@pytest.mark.needs_source('tools/guards/model_catalogue.py')
def test_gm3_warnings_never_read_a_name():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools' / 'guards'))
    import model_catalogue
    assert model_catalogue.gm3(measured_catalogue()) == []


# ------------------------------------------------------------------ the view (design Part 7)

def test_catalogue_without_keys_but_selection_only_with_keys():
    v = view()
    empty = view(record(key_names=set()))
    assert all(not k['rows'] and not k['quick_models'] for k in empty['kinds'])
    rows = {m['id']: m for m in empty['models']}
    assert {r['provider'] for r in rows.values()} == {'anthropic', 'openai', 'google'}
    assert rows['claude-opus-4-5']['status'] == rows[FABLE]['status'] == 'legacy'
    assert rows[SONNET]['image_input'] and rows[SONNET]['prices']['input'] == 2
    for model, row in rows.items():
        if row['good_for'] or row['status'] == 'current':
            fact = catalog.default().entry(model)['good_for']
            assert row['good_for'] == fact['text'] and fact['source'].startswith('https://') and fact['read']
    assert [p['provider'] for p in v['providers'] if not p['held']] == ['openai', 'google']
    assert [k['kind'] for k in v['kinds']] == list(CORE0)
    features = [{'key': 'long_work', 'status': 'yes'}, {'key': 'web_search', 'status': 'yes'},
            {'key': 'read_image', 'status': 'yes'}, {'key': 'make_video', 'status': 'planned'}]
    assert catalog.default().kinds_shown(features) == CORE0, 'Core 0: Replies, Background jobs, Web search'
    only_openai = view(record(key_names={'OPENAI_API_KEY'}))
    assert all(rows[m]['provider'] == 'openai' for m in kind(only_openai, 'conversation')['rows'])
    assert 'gpt-6.2-sol' in kind(only_openai, 'conversation')['quick_models']       # OpenAI is tried since 15 Dec 2026


def test_line_6_the_quick_select_lists_the_light_models_the_person_may_choose_tested_or_not():
    v = view()
    conv = kind(v, 'conversation')
    assert conv['levels'] == ['chat', 'person', 'business']
    assert conv['quick_models'] == [SONNET, HAIKU, NEWEST], 'a light model nobody measured is offered with its warning, never hidden'
    assert conv['rows'][HAIKU]['why'] is None and conv['rows'][HAIKU]['refused']['person'] is None, \
        'the full menu still lets the owner choose Haiku (with its warnings)'
    assert 'not_tested' in codes(conv['rows'][HAIKU]['warnings']['person'])
    measured = measured_catalogue({HAIKU: {'first_word_ms': {'median': 900}, 'decision': {'right': 99, 'total': 100},
                                           'committed': {'committed': 130, 'turns': 130, 'share': 1.0}},
                                   OPUS: {'first_word_ms': {'median': 2500}, 'decision': {'right': 99, 'total': 100},
                                          'committed': {'committed': 130, 'turns': 130, 'share': 1.0}}})
    quick = kind(view(cat=measured), 'conversation')['quick_models']
    assert quick == [SONNET, HAIKU, NEWEST], 'a heavy model never enters the quick select for replies, measured or not'


def test_line_9_a_member_with_the_starting_rule_may_choose_only_the_business_default():
    r = record(roles={'person-2': 'member'})
    member = view(r, person='person-2', chat=None)
    conv = kind(member, 'conversation')
    assert member['manages'] is False and conv['levels'] == ['person'], 'no business level, no allowance for members'
    allowed = [m for m, row in conv['rows'].items() if row['why'] is None and row['refused']['person'] is None]
    assert allowed == [SONNET], 'only what the business gives (Kalmex recommendation here)'
    assert conv['rows'][OPUS]['refused']['person'] == 'not_allowed'
    r.model_allowance['conversation'] = {'mode': 'any', 'models': []}
    conv = kind(view(r, person='person-2', chat=None), 'conversation')
    assert conv['rows'][OPUS]['refused']['person'] is None


def test_a_kind_no_reader_honours_shows_no_control():
    v = view()
    jobs = kind(v, 'jobs')
    assert jobs['honoured'] is False and jobs['levels'] == [] and jobs['quick_models'] == []
    assert all(row['refused'] == {} and row['warnings'] == {} for row in jobs['rows'].values())
    assert jobs['recommended'] == OPUS, 'what runs jobs today is named: the rated pick the work table holds'
    assert kind(view(honoured=('conversation', 'jobs')), 'jobs')['levels'] == ['chat', 'person', 'business']


def test_the_view_shows_what_the_reader_decides_and_the_reference_of_each_level():
    r = record()
    r.set_model('person', 'conversation', HAIKU)
    r.set_model('chat', 'conversation', OPUS)
    conv = kind(view(r), 'conversation')
    assert conv['values'] == {'chat': OPUS, 'person': HAIKU, 'business': None}
    assert conv['resolved']['model'] == OPUS and conv['resolved']['layer'] == 'chat'
    assert conv['reference'] == {'chat': HAIKU, 'person': SONNET, 'business': SONNET}
    decided = selection.decide('conversation', inputs(r, ('conversation',))['conversation'], on=DAY)
    assert conv['resolved']['model'] == decided.model, 'one reader: the view is the request decision'


def test_a_chat_of_someone_else_shows_no_chat_level():
    v = view(chat='chat-of-another')
    assert kind(v, 'conversation')['levels'] == ['person', 'business'] and v['chat_author'] is False


def test_the_view_carries_figures_never_invented():
    v = view()
    rows = {m['id']: m for m in v['models']}
    assert rows[SONNET]['speed']['conversation']['first_word_ms']['median'] == 1418.4
    assert rows[SONNET]['measured_on']['conversation'] == '2026-11-22'
    assert rows[HAIKU]['speed']['conversation'] is None, 'not measured: the screen says "Not measured"'
    assert rows[HAIKU]['cost']['conversation'] is None
    assert rows[OPUS]['cost']['jobs'] == catalog.default().typical_cost(OPUS, 'jobs', DAY)
    assert rows[OPUS]['provisional']['jobs'] is False


# ------------------------------------------------------------------ the chat state (W8's figures)

class Rows:
    def __init__(self, data):
        self.data, self.calls = data, []

    def __getattr__(self, name):
        def step(*args, **kw):
            self.calls.append((name, args))
            return self
        return step

    @property
    def not_(self):
        return self

    def execute(self):
        return type('R', (), {'data': self.data})()


class Client:
    def __init__(self, tables):
        self.tables, self.used = tables, []

    def table(self, name):
        self.used.append(name)
        return self.tables[name]


def test_chat_state_reads_the_last_reply_and_its_measured_tokens():
    from datetime import datetime, timezone
    now = datetime(2026, 11, 28, 10, 0, 0, tzinfo=timezone.utc)
    client = Client({'kalmex_requests': Rows([{'id': 'r9', 'answered_at': '2026-11-28T09:58:00+00:00'}]),
                     'kalmex_usage_ledger': Rows([{'model': SONNET, 'units': {'input_tokens': 15_400}},
                                                  {'model': SONNET, 'units': {}}])})
    got = model_view.chat_state(client, 'ws-1', 'chat-1', now=now)
    assert got == {'age_seconds': 120.0, 'input_tokens': 15_400, 'model': SONNET}
    ledger = client.tables['kalmex_usage_ledger'].calls
    assert ('eq', ('build', 'turn:r9')) in ledger and ('eq', ('feature', 'conversation')) in ledger
    # M4-FIX M-2: a reply with a lookup round wrote two calls; the second holds the first's input: one reply's
    # context is the last call's input (and its model), never the sum
    rounds = Client({'kalmex_requests': Rows([{'id': 'r9', 'answered_at': '2026-11-28T09:58:00+00:00'}]),
                     'kalmex_usage_ledger': Rows([
                         {'model': SONNET, 'units': {'input_tokens': 15_900}, 'reserved_at': '2026-11-28T09:57:58+00:00'},
                         {'model': HAIKU, 'units': {'input_tokens': 15_400}, 'reserved_at': '2026-11-28T09:57:50+00:00'}])})
    state = model_view.chat_state(rounds, 'ws-1', 'chat-1', now=now)
    assert state == {'age_seconds': 120.0, 'input_tokens': 15_900, 'model': SONNET}, state
    one = catalog.default().switching_cost(OPUS, {'age_seconds': 120.0, 'input_tokens': 15_900, 'model': SONNET}, DAY)
    assert catalog.default().switching_cost(OPUS, state, DAY) == one, 'the single-reply figure'
    none = Client({'kalmex_requests': Rows([{'id': 'r9', 'answered_at': '2026-11-28T09:58:00+00:00'}]),
                   'kalmex_usage_ledger': Rows([{'model': SONNET, 'units': {}}])})
    assert model_view.chat_state(none, 'ws-1', 'chat-1', now=now) is None, 'no tokens recorded: no figure made up'


# ------------------------------------------------------------------ the route and its doors

def test_get_models_reads_with_the_persons_own_token_once_per_kind_shown(monkeypatch):
    from routers import models as route
    from services.registry import reads
    r = record()
    calls = []

    class Rpc:
        def __init__(self, params):
            self.params = params

        def execute(self):
            p = self.params
            return type('R', (), {'data': r.model_choice_inputs(p['p_kind'], p['p_chat'], p['p_models'])})()

    class Db(Client):
        def rpc(self, name, params):
            calls.append((name, params['p_kind'], params['p_chat']))
            return Rpc(params)

    db = Db({'kalmex_requests': Rows([]), 'kalmex_usage_ledger': Rows([]), 'ai_provider_models': Rows([]),
             'kalmex_model_moves': Rows([])})
    monkeypatch.setattr(route, 'get_supabase', lambda: db)
    rows = [{'key': 'long_work', 'status': 'yes'}, {'key': 'web_search', 'status': 'yes'},
            {'key': 'read_image', 'status': 'yes'}]
    v = route._view('ws-1', 'person-1', 'chat-1', rows)
    assert [c[1] for c in calls] == list(CORE0) and all(c[0] == selection.FUNCTION and c[2] == 'chat-1' for c in calls)
    assert [k['kind'] for k in v['kinds']] == list(CORE0)
    # since M3 every kind of Core 0 has its runtime reader (its registry key live), so every one is a choice
    assert [k['kind'] for k in v['kinds'] if k['honoured']] == reads.honoured_model_kinds() == list(CORE0)
    assert 'ai_provider_models' in db.used, 'the retiring dates (W7)'
    assert 'kalmex_model_moves' in db.used and v['moved'] == [], "the mover's notices (M5), with the person's token"


def test_get_models_is_a_workspace_route_of_the_person():
    from services.auth import ROUTE_RULES, ROLE_RULES
    assert ROUTE_RULES['GET /models'] == {'kind': 'workspace'}
    assert 'GET /models' not in ROLE_RULES, 'every member reads it; what they may choose is in the view'


def test_one_path_the_old_chat_mode_route_is_gone():
    from routers import ai_models
    paths = {getattr(r, 'path', '') for r in ai_models.router.routes}
    assert '/ai/chat-mode' not in paths
    from pathlib import Path
    web = Path(__file__).resolve().parents[2] / 'frontend' / 'src'
    for f in web.rglob('*.js*'):
        if f.suffix in ('.js', '.jsx', '.mjs') and 'node_modules' not in f.parts:
            text = f.read_text(encoding='utf-8')
            assert '/ai/chat-mode' not in text and 'ChatModeButton' not in text.replace("'ChatModeButton'", ''), f


@pytest.mark.parametrize('level', ['chat', 'person', 'business'])
def test_every_write_route_has_its_screen_caller(level):
    """Each writable model selection level has a screen caller."""
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    reg = json.loads((root / 'backend/services/registry/stores.json').read_text(encoding='utf-8'))
    assert not [e for e in reg['open'] if e.get('guard') == 'G8' and str(e.get('route', '')).startswith(
        ('PUT /models', 'DELETE /models'))]
    client = (root / 'frontend/src/shell/workspace/modelsClient.js').read_text(encoding='utf-8')
    assert {'chat': '`/models/chats/', 'person': '`/models/mine/', 'business': '`/models/business/'}[level] in client


def test_the_screens_fixture_is_what_the_backend_builds():
    """frontend/test-fixtures/model-views.json (the web app's model screen tests and the browser check page) equals a
    fresh build of the view; `python -m tests.model_view_fixture` from backend/ writes it again."""
    from tests import model_view_fixture
    assert model_view_fixture.PATH.read_text(encoding='utf-8') == model_view_fixture.text()


def test_a_chosen_model_whose_account_refuses_is_named_with_that_reason_beside_the_one_that_answers():
    """The database leaves a refused key out of the read, so the choice looks like one without a key. The view says what
    the company said, keeps the person's value, and the model that answers can be saved as their own."""
    from tests.model_view_fixture import views
    kind = next(k for k in views()['refused']['kinds'] if k['kind'] == 'conversation')
    assert kind['values']['person'] == SONNET and kind['resolved']['model'] == 'gpt-6.2-sol'
    assert {'layer': 'person', 'model': SONNET, 'reason': 'no_credit'} in kind['resolved']['dropped']
    assert kind['rows']['gpt-6.2-sol']['refused']['person'] is None


# ------------------------------------------------------------------ S10 - MODEL-SELECTOR-M4-FIX

def test_m1_what_runs_without_the_persons_own_default_is_the_business_default_when_set():
    """M-1: the screens name, for each level, what runs without it: the same resolve the request makes."""
    r = record()
    r.set_model('business', 'conversation', HAIKU)
    conv = kind(view(r), 'conversation')
    assert conv['reference']['person'] == HAIKU and conv['resolved']['model'] == HAIKU
    assert conv['reference']['business'] == SONNET, "without the business default: Kalmex's recommendation"
    assert kind(view(), 'conversation')['reference']['person'] == SONNET, 'no business default: the recommendation'
    m = record(roles={'person-2': 'member'})
    m.set_model('business', 'conversation', HAIKU)
    member = kind(view(m, person='person-2', chat=None), 'conversation')
    assert member['reference']['person'] == HAIKU and member['resolved']['model'] == HAIKU


def test_l1_a_members_quick_select_lists_only_what_the_business_allows():
    """L-1: once more models are ready (R-M1's figures), a member under the starting rule is offered only the business
    default in their own chat; with "any" they get every ready model of the class."""
    measured = measured_catalogue({HAIKU: {'first_word_ms': {'median': 900}, 'decision': {'right': 99, 'total': 100},
                                           'committed': {'committed': 130, 'turns': 130, 'share': 1.0}}})
    r = MemoryRecord(conversation_id='chat-2', author_id='person-2')
    r.roles = {'person-2': 'member'}
    v = view(r, person='person-2', chat='chat-2', cat=measured)
    assert kind(v, 'conversation')['levels'] == ['chat', 'person'] and v['manages'] is False
    assert kind(v, 'conversation')['quick_models'] == [SONNET], 'only what the business gives'
    r.model_allowance['conversation'] = {'mode': 'any', 'models': []}
    assert kind(view(r, person='person-2', chat='chat-2', cat=measured), 'conversation')['quick_models'] == [SONNET, HAIKU, NEWEST]


# ------------------------------------------------------------------ the figures this business measured

def test_measured_figures_ride_each_model_row_and_a_model_without_calls_says_so():
    r = record()
    cat = catalog.default()
    held = [m['id'] for m in view(r)['models']]
    assert held and all('measured' not in m for m in view(r)['models']), 'unread figures: the row says nothing about them'
    one = {held[0]: {'status': 'measured', 'calls': 7, 'median_seconds': 3.5, 'median_usd': 0.0123}}
    v = model_view.build(cat, inputs(r, CORE0, 'chat-1', 'person-1', cat), shown=CORE0, honoured={'conversation'},
                         chat='chat-1', on=DAY, measured=one)
    rows = {m['id']: m['measured'] for m in v['models']}
    assert rows[held[0]] == one[held[0]]
    assert all(rows[m] == {'status': 'not_measured_yet'} for m in held[1:])


def test_measured_models_reads_the_rpc_with_the_workspace_and_never_invents_on_failure():
    from unittest.mock import Mock
    client = Mock()
    client.rpc.return_value.execute.return_value.data = {'m': {'status': 'not_measured_yet'}}
    assert model_view.measured_models(client, 'ws') == {'m': {'status': 'not_measured_yet'}}
    client.rpc.assert_called_once_with('kalmex_model_measurements', {'p_user': 'ws'})
    client.rpc.return_value.execute.side_effect = ConnectionError
    assert model_view.measured_models(client, 'ws') is None


def test_a_key_without_credit_is_still_there():
    """The read leaves out a company that just refused its key: on 26 Dec 2026 the window then offered "Add key" for two keys that were there."""
    held = lambda **kw: {p['provider']: p['held'] for p in view(record(key_names={'GOOGLE_API_KEY'}), **kw)['providers']}  # noqa: E731
    assert held(refused={'openai': 'no_credit'}) == {'anthropic': False, 'openai': True, 'google': True}
    assert held() == {'anthropic': False, 'openai': False, 'google': True}
