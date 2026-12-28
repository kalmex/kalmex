"""S10 - MODEL-SELECTOR-M2: the one reader of the model setting (services/ai/selection.py), its order, its limits for
members, its write checks, the registry's item and key, and one path. No database, no network: the inputs are what
the one database read returns (kalmex_model_choice_inputs), as plain values.

  order     chat, then person, then business, then Kalmex's recommendation; a candidate that cannot run is skipped
            and named (dropped)                                                                  (design 5.2; P5)
  members   the allowance is read when the request runs; no allowance row is only the business default (the owner's
            ruling of 25 Nov 2026); owners and admins are not limited                                   (5.3; P2)
  keys      a model of a provider without a key never runs and is never offered for a write             (A3; P3)
  writes    the same checks as the reader: kind, can do, can run, allowed                                 (5.5)
  look      `look settings.models` answers with the model the request runs on                    (acceptance 13)
  G7        every kind of work has its `models.<kind>` key                                                (9.4)
  one path  no reader of the old inputs                                                                     (14)
"""
from __future__ import annotations

from tests import request_model_fixture
import ast
import json
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

from services.ai import catalog, selection

BACKEND = Path(__file__).resolve().parents[1]
SONNET, HAIKU, OPUS, FABLE, ARGON = ('claude-sonnet-5-5', 'claude-haiku-5-5', 'claude-opus-5-5', 'claude-fable-5-1',
                                     'gemini-4-carbon')
ANSWERING = [SONNET, HAIKU, OPUS]


def inputs(**kw) -> dict:
    base = {'role': 'owner', 'chat_author': True, 'chat': None, 'person': None, 'business': None, 'allowance': None,
            'keys': ['ANTHROPIC_API_KEY'], 'listed': [], 'lists': [], 'answer_models': ANSWERING}
    base.update(kw)
    return base


def decide(**kw):
    return selection.decide('conversation', inputs(**kw))


# ------------------------------------------------------------------ the order (5.2)

def test_the_order_chat_person_business_kalmex():
    assert (decide(chat=HAIKU, person=OPUS, business=OPUS).model, decide(chat=HAIKU).layer) == (HAIKU, 'chat')
    assert decide(person=HAIKU, business=OPUS).layer == 'person'
    assert decide(business=HAIKU).layer == 'business' and decide(business=HAIKU).chosen == 'chosen_by_business'
    got = decide()
    assert (got.model, got.layer, got.chosen, got.effort) == (SONNET, 'kalmex', None, 'low')


def test_a_chat_pick_of_a_chat_that_is_not_mine_is_never_read():
    """P1 at the reader: a chat value is read only for the chat's author (the database gives none otherwise)."""
    assert decide(chat=HAIKU, chat_author=False).model == SONNET


def test_a_pick_that_cannot_run_is_skipped_and_named():
    """A11, A3: a retired model, a provider without a key, a model the catalogue says cannot do the kind, a model the
    begin trip does not accept: each skipped with its reason, the next layer answers."""
    got = decide(chat=ARGON, person='claude-opus-4-6', business='gpt-6-luna')
    assert got.model == SONNET and got.layer == 'kalmex'
    assert got.dropped == (('chat', ARGON, 'no_key'), ('person', 'claude-opus-4-6', 'not_answering'),
                           ('business', 'gpt-6-luna', 'no_key'))
    listed = decide(chat=HAIKU, listed=['anthropic'], lists=[['anthropic', HAIKU, 'retired'],
                                                             ['anthropic', SONNET, 'current']])
    assert listed.model == SONNET and listed.dropped == (('chat', HAIKU, 'retired'),)
    assert decide(chat=FABLE).dropped == (('chat', FABLE, 'not_answering'),)


def test_no_key_for_any_provider_means_no_model():
    """Acceptance 4: with no key nothing can run (never a model of a provider without a key); with only an OpenAI key
    no Anthropic model runs: until the OpenAI run measures its models, nothing is ready (a plain failure, no guess)."""
    got = decide(keys=[])
    assert got.model is None and ('kalmex', SONNET, 'no_key') in got.dropped
    got = decide(keys=['OPENAI_API_KEY'], business=SONNET)
    assert got.model is None and all(m != SONNET or why == 'no_key' for _, m, why in got.dropped)


# ------------------------------------------------------------------ members (5.3)

@pytest.mark.parametrize('allowance,want', [
    (None, SONNET),                                                     # no rule set: only the business default
    ({'mode': 'only_default', 'models': []}, SONNET),
    ({'mode': 'any', 'models': []}, HAIKU),
    ({'mode': 'list', 'models': [OPUS]}, SONNET),
    ({'mode': 'list', 'models': [HAIKU]}, HAIKU),
    ({'mode': 'default_or_cheaper', 'models': []}, SONNET),             # no measured cost of a reply: never cheaper
])
def test_a_members_pick_runs_only_when_allowed(allowance, want):
    got = decide(role='member', chat=HAIKU, allowance=allowance)
    assert got.model == want
    if want != HAIKU:
        assert got.dropped[0] == ('chat', HAIKU, 'not_allowed')


def test_owners_and_admins_are_not_limited_and_the_business_default_is_always_allowed():
    assert decide(role='admin', chat=HAIKU).model == HAIKU
    assert decide(role='owner', person=OPUS).model == OPUS
    assert decide(role='member', person=HAIKU, business=HAIKU).model == HAIKU


def test_a_role_the_request_names_is_never_read():
    """Rule 9: the role is the database's answer; a member's inputs with a field claiming more change nothing."""
    assert decide(role='member', chat=HAIKU, claimed_role='owner').model == SONNET


# ------------------------------------------------------------------ writes (5.5)

def test_a_write_is_checked_like_the_reader():
    i = inputs(role='member')
    assert selection.refusal('conversation', HAIKU, 'person', i) == 'not_allowed'
    assert selection.refusal('conversation', HAIKU, 'business', inputs()) is None
    assert selection.refusal('conversation', ARGON, 'business', inputs()) == 'no_key'
    assert selection.refusal('conversation', 'gpt-6-luna', 'business', inputs(keys=['OPENAI_API_KEY'])) == 'cannot_run'
    assert selection.refusal('conversation', 'local:llama3.2', 'business', inputs()) == 'cannot_do'       # A7
    assert selection.refusal('conversation', FABLE, 'chat', inputs()) == 'cannot_run'
    assert selection.choosable('conversation', 'chat', inputs()) == [OPUS, SONNET, HAIKU]
    assert selection.choosable('conversation', 'chat', inputs(role='member')) == [SONNET]


def test_an_unknown_kind_is_refused_before_anything_is_read():
    from services.ai.errors import NotConfiguredError
    read = []
    with pytest.raises(NotConfiguredError):
        selection.resolve('teleport', read=lambda *a: read.append(a) or {})
    assert read == []


def test_resolve_reads_once_with_the_candidates_of_the_kind():
    seen = []
    got = selection.resolve('conversation', chat='c1', read=lambda k, c, ms: seen.append((k, c, list(ms))) or inputs())
    assert got.model == SONNET and len(seen) == 1
    kind, chat, models = seen[0]
    assert (kind, chat) == ('conversation', 'c1') and SONNET in models and 'gpt-6-luna' in models and 'claude-nobody' not in models


# ------------------------------------------------------------------ the registry: look and G7

class Client:
    """A client whose one read answers as the database would for this person (kalmex_model_choice_inputs)."""

    def __init__(self, got, moves=()):
        self.got, self.calls, self.moves = got, [], list(moves)

    def table(self, name):
        """The mover's notices, as the row rules give them to this person."""
        self.calls.append((name, {}))
        rows = self.moves

        class Q:
            def __getattr__(self, _):
                return lambda *a, **k: self

            @property
            def not_(self):
                return self

            def execute(self):
                return type('D', (), {'data': rows})()
        return Q()

    def rpc(self, fn, params):
        self.calls.append((fn, params))
        got = self.got

        class R:
            def execute(self):
                class D:
                    data = got
                return D()
        return R()


def test_look_settings_models_answers_with_the_model_the_request_runs_on():
    """Acceptance 13: "which model answers this chat?" reads the same resolve the request runs, for this chat."""
    from services.registry import look
    client = Client(inputs(chat=HAIKU), moves=[{'level': 'person', 'kind': 'conversation', 'model': 'claude-opus-4-6',
                                                'provider': 'anthropic', 'moved_at': '2026-11-28T09:00:00+00:00'}])
    looked = look.run({'item': 'settings.models', 'op': 'one'}, look.Context(client=client, workspace_id='ws-1',
                                                                             chat='chat-1'))
    body = json.loads(looked.content)
    assert not looked.is_error and body['row']['models'][0]['model'] == HAIKU
    assert body['row']['models'][0]['layer'] == 'chat' and body['row']['models'][0]['label'] == 'Claude Haiku 5.5'
    assert client.calls[0][0] == 'kalmex_model_choice_inputs' and client.calls[0][1]['p_chat'] == 'chat-1'
    # the configurable kinds read live: "which model runs my jobs?" answers as well
    assert [m['kind'] for m in body['row']['models']] == ['conversation', 'jobs', 'search']
    # S10 - MODEL-SELECTOR-M5: "did a model of mine move?" reads the mover's notices through the same item
    assert body['row']['moved'] == [{'kind': 'conversation', 'level': 'person', 'model': 'claude-opus-4-6',
                                     'label': 'Claude Opus 4.6', 'provider': 'anthropic',
                                     'moved_at': '2026-11-28T09:00:00+00:00'}]


def test_g7_every_kind_of_work_has_its_key():
    from services.registry import guard
    reg = guard.load()
    assert guard.g7(reg) == []
    del reg['settings']['keys']['models.conversation']
    assert any('G7 models.conversation' in p for p in guard.g7(reg))
    assert any('G7 models.teleport' in p for p in guard.g7(guard.load(),
                                                           wanted=guard.setting_keys_wanted() | {'models.teleport'}))
    reg = guard.load()
    reg['settings']['keys']['models.conversation']['reader'] = 'services/ai/selection.py:no_such_reader'
    assert any('G7 models.conversation: its reader' in p for p in guard.g7(reg))


# ------------------------------------------------------------------ one path (acceptance 14, M2's part)

def test_one_path_no_old_input_of_the_conversations_model():
    """No reader of KALMEX_CONVERSATION_MODEL in the product, no `model` in the send body, no model in the role's
    config, no fixed conversation model in the brain's table."""
    product = [p for d in ('services', 'routers', 'scripts') for p in (BACKEND / d).rglob('*.py')]
    assert not [p for p in product if 'KALMEX_CONVERSATION_MODEL' in p.read_text(encoding='utf-8')]
    from routers import brain_v2
    assert 'model' not in brain_v2.NewRequest.model_fields
    table = json.loads((BACKEND / 'services' / 'brain' / 'data' / 'models.json').read_text(encoding='utf-8'))
    assert 'model' not in table['conversation'] and 'effort' not in table['conversation']
    src = (BACKEND / 'services' / 'mind' / 'talk.py').read_text(encoding='utf-8')
    assert not re.search(r'self\.chosen\b', src)
    assert "selection.resolve('conversation'" in src and 'self.brain.choice.model' in src


# A candidate's permission is checked by the resolver and both records. SQL and MemoryRecord
# verify the stored facts and leave prices and personal-pick equality with the Kalmex
# recommendation (when no business default is set) to the resolver.
@dataclass(frozen=True)
class AllowanceCase:
    name: str
    role: str
    layer: str
    mode: str | None
    candidate: str
    default: str | None
    drop: str | None
    permitted: bool
    listed: bool = False
    prices: tuple[int | None, int | None] | None = None
    matches_unset_reference: bool = False
    stored_pick: bool = True
    also_listed: tuple[str, ...] = ()
    other_prices: tuple[tuple[str, int], ...] = ()
    availability_checked_in_resolver: bool = False

    @property
    def rule(self):
        return None if self.mode is None else {
            'mode': self.mode,
            'models': ([*self.also_listed, self.candidate] if self.listed else list(self.also_listed))
            if self.mode == 'list' else [],
        }

    @property
    def keys(self):
        return ['ANTHROPIC_API_KEY'] + (['GOOGLE_API_KEY'] if self.drop in ('paused', 'not_listed') else [])

    @property
    def dropped(self):
        return ([{'layer': 'business', 'model': self.default, 'reason': self.drop}] if self.drop else [])

    @property
    def record_permitted(self):
        if self.prices is not None:
            return True
        return (self.permitted or self.availability_checked_in_resolver) and not self.matches_unset_reference

    def choice(self, monkeypatch):
        cat = catalog.default()
        if self.prices is not None:
            prices = dict(self.other_prices) | dict(zip((self.candidate, self.default), self.prices))
            monkeypatch.setattr(cat, 'typical_cost', lambda model, kind, on=None: prices.get(model))
        values = {'business': self.default, 'allowance': self.rule, 'role': self.role, 'keys': self.keys}
        if self.layer in ('chat', 'person') and self.stored_pick:
            values[self.layer] = self.candidate
        if self.drop == 'not_listed':
            values['listed'] = ['google']
        paused = frozenset({self.default}) if self.drop == 'paused' else frozenset()
        return selection.decide('jobs', inputs(**values), cat=cat, paused=paused)


CASES = [
    AllowanceCase('no-rule', 'member', 'kalmex', None, OPUS, ARGON, 'no_key', True),
    AllowanceCase('only-default', 'member', 'kalmex', 'only_default', OPUS, ARGON, 'no_key', True),
    AllowanceCase('any', 'member', 'kalmex', 'any', OPUS, ARGON, 'no_key', True),
    AllowanceCase('list-includes', 'member', 'kalmex', 'list', OPUS, ARGON, 'no_key', True, listed=True),
    AllowanceCase('list-excludes', 'member', 'kalmex', 'list', OPUS, ARGON, 'no_key', False),
    AllowanceCase('cheapest-listed', 'member', 'allowance', 'list', HAIKU, ARGON, 'no_key', True, listed=True,
                  also_listed=(SONNET, ARGON)),
    AllowanceCase('unavailable-listed-alternate', 'member', 'allowance', 'list', ARGON, ARGON, 'no_key', False,
                  listed=True, availability_checked_in_resolver=True),
    AllowanceCase('unlisted-alternate', 'member', 'allowance', 'list', HAIKU, ARGON, 'no_key', False),
    AllowanceCase('cheapest-before-pause-retry', 'member', 'allowance', 'list', HAIKU, ARGON, 'paused', True,
                  listed=True),
    AllowanceCase('cheaper-alternate', 'member', 'allowance', 'default_or_cheaper', HAIKU, ARGON, 'no_key', True,
                  prices=(1, 2), other_prices=((OPUS, 3), (SONNET, 2))),
    AllowanceCase('removed-allowance', 'member', 'allowance', None, HAIKU, ARGON, 'no_key', False),
    AllowanceCase('cheaper', 'member', 'kalmex', 'default_or_cheaper', OPUS, ARGON, 'no_key', True, prices=(2, 3)),
    AllowanceCase('dearer', 'member', 'kalmex', 'default_or_cheaper', OPUS, ARGON, 'no_key', False, prices=(3, 2)),
    AllowanceCase('unknown', 'member', 'kalmex', 'default_or_cheaper', OPUS, ARGON, 'no_key', False, prices=(2, None)),
    AllowanceCase('paused-list', 'member', 'kalmex', 'list', OPUS, ARGON, 'paused', False),
    AllowanceCase('paused-only-default', 'member', 'kalmex', 'only_default', OPUS, ARGON, 'paused', False),
    AllowanceCase('not-listed-only-default', 'member', 'kalmex', 'only_default', OPUS, ARGON, 'not_listed', False),
    AllowanceCase('not-listed-list-permits-recommendation', 'member', 'allowance', 'list', OPUS, ARGON,
                  'not_listed', True, listed=True),
    AllowanceCase('not-listed-any-permits-recommendation', 'member', 'allowance', 'any', OPUS, ARGON,
                  'not_listed', True),
    AllowanceCase('live-default', 'member', 'kalmex', 'only_default', OPUS, SONNET, None, False),
    AllowanceCase('no-default', 'member', 'kalmex', 'list', OPUS, None, None, True),
    AllowanceCase('owner', 'owner', 'kalmex', 'list', OPUS, ARGON, 'no_key', True),
    AllowanceCase('admin', 'admin', 'kalmex', 'list', OPUS, ARGON, 'no_key', True),
    AllowanceCase('chat-includes', 'member', 'chat', 'list', OPUS, SONNET, None, True, listed=True),
    AllowanceCase('chat-excludes', 'member', 'chat', 'list', OPUS, SONNET, None, False),
    AllowanceCase('person-only-default', 'member', 'person', 'only_default', OPUS, SONNET, None, False),
    AllowanceCase('person-any', 'member', 'person', 'any', OPUS, SONNET, None, True),
    AllowanceCase('chat-matches-default-no-rule', 'member', 'chat', None, SONNET, SONNET, None, True),
    AllowanceCase('chat-matches-default-only-default', 'member', 'chat', 'only_default', SONNET, SONNET, None, True),
    AllowanceCase('chat-matches-default-list', 'member', 'chat', 'list', SONNET, SONNET, None, True),
    AllowanceCase('person-matches-default-no-rule', 'member', 'person', None, SONNET, SONNET, None, True),
    AllowanceCase('person-matches-default-only-default', 'member', 'person', 'only_default', SONNET, SONNET, None, True),
    AllowanceCase('person-matches-default-list', 'member', 'person', 'list', SONNET, SONNET, None, True),
    AllowanceCase('chat-missing-setting', 'member', 'chat', None, SONNET, SONNET, None, False, stored_pick=False),
    AllowanceCase('person-missing-setting', 'member', 'person', 'list', SONNET, SONNET, None, False, stored_pick=False),
    AllowanceCase('chat-matches-recommendation', 'member', 'chat', None, OPUS, None, None, True,
                  matches_unset_reference=True),
    AllowanceCase('person-matches-recommendation', 'member', 'person', 'list', OPUS, None, None, True,
                  matches_unset_reference=True),
    AllowanceCase('business', 'member', 'business', 'list', SONNET, SONNET, None, True),
]


@pytest.mark.parametrize('case', CASES, ids=lambda c: c.name)
def test_fallback_allowance_cases(case, monkeypatch):
    from tests.memory_record import MemoryRecord

    choice = case.choice(monkeypatch)
    assert ((choice.model, choice.layer) == (case.candidate, case.layer)) == case.permitted
    if case.drop:
        assert ('business', case.default, case.drop) in choice.dropped
    record = MemoryRecord()
    person = str(record.author_id)
    record.roles[person] = case.role
    record.key_names = set(case.keys)
    if case.rule is not None:
        record.model_allowance['jobs'] = case.rule
    record.set_model('business', 'jobs', case.default)
    if case.layer in ('chat', 'person') and case.stored_pick:
        record.set_model(case.layer, 'jobs', case.candidate)
    assert record.work_model_allowed(person, 'jobs', case.candidate, case.layer, case.dropped) == case.record_permitted


@pytest.mark.parametrize(('rule', 'use_fixed'), [
    (None, False),
    ({'mode': 'only_default'}, False),
    ({'mode': 'list', 'models': [SONNET]}, False),
    ({'mode': 'any'}, True),
])
def test_short_work_checks_the_fixed_search_against_the_members_allowance(rule, use_fixed):
    from services.brain import estimate

    facts = inputs(role='member', allowance=rule)
    work = request_model_fixture.for_work(lambda kind: selection.decide(kind, facts), work_kind='quick')
    fixed = estimate.search_route('quick')['model']
    assert work['search']['model'] == (fixed if use_fixed else SONNET)
    assert work['search']['effort'] == 'low'


def test_fallback_allowance_writes_use_the_configured_default(monkeypatch):
    cat = catalog.default()
    prices = {OPUS: 3, ARGON: 2}
    monkeypatch.setattr(cat, 'typical_cost', lambda model, kind, on=None: prices.get(model))
    i = inputs(role='member', business=ARGON, allowance={'mode': 'default_or_cheaper'})
    assert selection.refusal('jobs', OPUS, 'person', i, cat=cat) == 'not_allowed'
    assert OPUS not in selection.choosable('jobs', 'chat', i, cat=cat)
    prices[ARGON] = 4
    assert selection.refusal('jobs', OPUS, 'person', i, cat=cat) is None
    assert OPUS in selection.choosable('jobs', 'chat', i, cat=cat)


# A public entry point must be reviewed here, even when it omits a return annotation.
PUBLIC_SELECTION_PATHS = {
    'decide': 'test_fallback_allowance_cases',
    'resolve': 'test_fallback_allowance_skip_mark',
    'handover': 'test_m1_a_handover_from_the_business_default_keeps_the_members_allowance',
    'current': 'test_search_outside_work',
    'refusal': 'test_fallback_allowance_writes_use_the_configured_default',
    'choosable': 'test_fallback_allowance_writes_use_the_configured_default',
    'given': 'test_fallback_allowance_cases',
    'allowed': 'test_fallback_allowance_cases',
    'recommendation': 'test_fallback_allowance_cases',
    'candidates': 'test_resolve_reads_once_with_the_candidates_of_the_kind',
    'read_inputs': 'the one database read',
    'with_last_words': 'what each company last said of its key, beside that read',
    'why_not': 'availability check',
    'effort': 'catalogue effort lookup',
    'same_class': 'handover class check',
    'describe': 'display only',
    'Choice.chosen': 'routing provenance',
    'Choice.dropped_list': 'routing reasons',
    'Inputs.of': 'decodes the database read',
    'Inputs.limited': 'role predicate',
    'with_refusals': 'words the reason of a skipped model',
    'following': 'the model of the person\'s own replies, which their allowance already lets them run (test_mind_research.py)',
}


def test_fallback_allowance_public_pick_paths():
    tree = ast.parse((BACKEND / 'services/ai/selection.py').read_text(encoding='utf-8'))
    functions = ast.FunctionDef, ast.AsyncFunctionDef
    public = {node.name for node in tree.body if isinstance(node, functions) and not node.name.startswith('_')}
    public.update(f'{cls.name}.{node.name}' for cls in tree.body if isinstance(cls, ast.ClassDef)
                  for node in cls.body if isinstance(node, functions) and not node.name.startswith('_'))
    assert public == set(PUBLIC_SELECTION_PATHS)
    alternate = {'_cheapest_allowed': 'cheapest-listed'}
    assert {node.name for node in tree.body if isinstance(node, functions) and node.name in alternate} == set(alternate)
    assert set(alternate.values()) <= {case.name for case in CASES}


# Path and expression, including the expected number of calls in that file.
PICK_CALLS = {
    ('routers/models.py', 'selection.refusal'): (1, 'settings write'),
    ('routers/models.py', 'selection.choosable'): (1, 'settings write options'),
    ('services/ai/catalog.py', 'default().recommended'): (1, 'catalogue wrapper'),
    ('services/ai/catalog.py', 'self.recommended'): (1, 'readiness check'),
    ('services/ai/model_view.py', 'selection.decide'): (3, 'settings display'),
    ('services/ai/model_view.py', 'selection.recommendation'): (1, 'settings display'),
    ('services/ai/model_view.py', 'selection.refusal'): (1, 'settings display'),
    ('services/ai/model_view.py', 'cat.recommended'): (1, 'display of unwired kinds'),
    ('services/agent/source_transcription.py', 'catalog.source_transcription_models'): (1, 'the low-cost picture reader of each company'),
    ('services/registry/reads.py', 'selection.resolve'): (1, 'setting read through the resolver'),
    ('services/ai/local_models.py', 'selection.Choice'): (2, 'the person\'s own model on this computer (S118; with Everything on, for planning and work too, S10.33 E6)'),
    ('services/web_search.py', 'catalog.recommended'): (1, 'the order in which the companies of the held keys are asked to search (S10.33 D)'),
    ('services/web_search.py', 'selection.handover'): (1, 'a search at the next company after the first refused'),
    ('services/mind/talk.py', 'selection.resolve'): (1, 'the model of a message'),
    ('services/mind/jobs.py', 'selection.resolve'): (2, 'the model of a job, and the chat it belongs to: the own model of that chat does its jobs too'),
    ('services/mind/loop.py', 'selection.handover'): (1, 'an answer after its model paused or its account refused'),
    ('services/web_search.py', 'selection.current'): (1, 'member search reader'),
    ('services/mind/ask_web.py', 'selection.current'): (1, 'whether the model of the conversation is also the one that searches'),
    ('services/workspace_check.py', 'selection.resolve'): (1, 'workspace health check'),
    ('services/mind/can.py', 'selection.current'): (1, 'whether a model of theirs can search, for what Kalmex says it can do'),
}


def model_pick_calls():
    from collections import Counter

    picks = {'recommended', 'decide', 'resolve', 'handover', 'recommendation', 'current', 'Choice', 'for_work',
             'refusal', 'choosable'}
    calls = Counter()
    paths = (p for folder in BACKEND.iterdir() if folder.is_dir() and folder.name not in ('tests', 'scripts')
             and not folder.name.startswith('.') for p in folder.rglob('*.py'))
    for path in (*BACKEND.glob('*.py'), *paths):
        relative = path.relative_to(BACKEND)
        if relative.as_posix() == 'services/ai/selection.py':
            continue
        if any(part.startswith('.') or part == '__pycache__' for part in relative.parts):
            continue
        tree = ast.parse(path.read_text(encoding='utf-8-sig'))
        modules = {'selection'}
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.asname or alias.name for alias in node.names
                               if alias.name == 'services.ai.selection')
            if isinstance(node, ast.ImportFrom):
                if node.module == 'services.ai':
                    modules.update(alias.asname or alias.name for alias in node.names if alias.name == 'selection')
                if node.module in ('services.ai.selection', 'services.ai.catalog'):
                    imported.update(alias.asname or alias.name for alias in node.names if alias.name in picks)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                expr = node.func
            elif isinstance(node, ast.Attribute) and node.attr == 'for_work':
                # asyncio.to_thread takes the picker itself, rather than calling it here.
                expr = node
            else:
                continue
            if isinstance(expr, ast.Attribute):
                receiver = ast.unparse(expr.value)
                found = (expr.attr in {'recommended', 'source_transcription_models'}
                         or (expr.attr == 'choice' and receiver not in {'rng', 'secrets'})
                         or (expr.attr in picks and receiver in modules))
            else:
                found = isinstance(expr, ast.Name) and (expr.id in imported or expr.id == 'Choice')
            if found:
                calls[relative.as_posix(), ast.unparse(expr)] += 1
    return calls


# Each reviewed provider boundary includes the model or request expression it forwards.
# Entries for the older runtime identify the outstanding parity dependency.
PROVIDER_MODEL_BOUNDARIES = {
    ('services/ai/local_check.py', 'request_of', 'Request', 'model'): 'checks the selected local model',
    ('services/agent/source_transcription.py', 'read_twice.read_with', 'router.run',
     'model'): 'the low-cost picture reader of a company whose key works',
    ('services/ai/conformance.py', '_req', 'types.Request', 'model'): 'provider conformance probe',
    ('services/ai/local_models.py', 'complete', 'complete', 'request'): 'local adapter transport',
    ('services/ai/local_models.py', 'stream', 'client.stream_events', 'sent'): 'the person\'s own model, streamed for the conversation and the check',
    ('services/ai/local_models.py', 'test', 'types.Request', 'kalmex_id(wire_name(model))'): 'manager setup probe',
    ('services/ai/router.py', 'run', 'complete', 'request'): 'hosted transport for an upstream choice',
    ('services/ai/router.py', 'run', 'types.Request', 'route.model'): 'builds the hosted request from the supplied choice',
    ('services/mind/loop.py', 'think', 'Request', 'brain.choice.model'): 'the resolved choice, or the model that took over',
    ('services/mind/loop.py', 'stream', 'client.stream_events', 'request'): 'streams that request',
    ('services/mind/jobs.py', '_report', 'Request', 'model'): 'the last sentence of a report, on the model that wrote it',
    ('services/mind/research.py', 'request', 'Request', 'model'): 'a report, on the resolved model of the job',
    ('services/mind/ask_web.py', 'request', 'Request', 'name'): 'a question for the web, on the resolved model of the conversation',
    ('services/mind/context.py', 'summary_request', 'Request', 'model'): 'shortens a long chat on the model that answered it',
    ('services/web_search.py', 'search', 'router.run', 'choice.model'): 'resolved search or approved reservation',
    ('services/ai/key_trial.py', 'run', 'router.run', 'model'): 'the smallest call that tests a saved key, on the cheapest ready model of that provider (S10.33)',
    ('services/ai/local_guide.py', 'talk_request', 'types.Request', 'model'): 'the person\'s own model answers the guide (talk only)',
    ('tools/measure_search.py', 'run', 'Request', 'model'): 'the measuring run names the model it measures (S18.362)',
    ('tools/measure_search.py', 'run', 'complete', 'request'): 'the measuring run, started by hand only',
}
# the search adapters of Anthropic, OpenAI and Google each make their one call through `search`
BOUNDARY_COUNTS = {('services/web_search.py', 'search', 'router.run', 'choice.model'): 3}


def provider_model_boundaries():
    """Track the provider request type and transport entry points through import aliases."""
    from collections import Counter

    ai = 'services.ai'
    request = {f'{ai}.Request', f'{ai}.types.Request'}
    transport = {f'{module}.{function}'
                 for module in (ai, f'{ai}.client')
                 for function in ('complete', 'stream', 'stream_events')}
    routers = {f'{ai}.router.run', f'{ai}.compat.complete'}
    boundaries = Counter()

    def scan(path, relative):
        tree = ast.parse(path.read_text(encoding='utf-8-sig'))
        aliases = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                aliases.update({a.asname: a.name for a in node.names if a.asname})
            elif isinstance(node, ast.ImportFrom) and node.module:
                aliases.update({a.asname or a.name: f'{node.module}.{a.name}' for a in node.names})

        class Calls(ast.NodeVisitor):
            scope = ['<module>']

            def visit_FunctionDef(self, node):
                self.scope.append(node.name)
                self.generic_visit(node)
                self.scope.pop()

            visit_AsyncFunctionDef = visit_FunctionDef

            def visit_Call(self, node):
                name = ast.unparse(node.func)
                head, separator, tail = name.partition('.')
                target = aliases.get(head, head) + separator + tail
                if target in request | transport | routers:
                    keys = {'model', 'choice'}
                    arg = next((kw.value for kw in node.keywords if kw.arg in keys), None)
                    if arg is None and node.args:
                        arg = node.args[0]
                    model_input = ast.unparse(arg) if arg is not None else ''
                    boundaries[relative, '.'.join(self.scope[1:]), target.removeprefix(f'{ai}.'), model_input] += 1
                self.generic_visit(node)

        Calls().visit(tree)

    for source in BACKEND.rglob('*.py'):
        relative = source.relative_to(BACKEND)
        if relative.parts[0] not in ('tests', 'scripts') and not any(
                part.startswith('.') or part == '__pycache__' for part in relative.parts):
            scan(source, relative.as_posix())
    return boundaries


def test_fallback_allowance_backend_pick_sites():
    assert model_pick_calls() == {site: count for site, (count, _) in PICK_CALLS.items()}
    assert provider_model_boundaries() == {k: BOUNDARY_COUNTS.get(k, 1) for k in PROVIDER_MODEL_BOUNDARIES}


@pytest.mark.parametrize('mode', ['list', 'only_default'])
def test_fallback_allowance_skip_mark(mode):
    rule = {'mode': mode, 'models': []}
    values = inputs(role='member', business=HAIKU, allowance=rule)
    without_paused = selection.decide('conversation', values, paused=frozenset({HAIKU}))
    assert without_paused.model is None
    assert ('kalmex', SONNET, 'not_allowed') in without_paused.dropped
    resolved = selection.resolve('conversation', paused=frozenset({HAIKU}), read=lambda *_: values)
    assert (resolved.model, resolved.layer) == (HAIKU, 'business')
