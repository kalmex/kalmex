"""S10 - MODEL-SELECTOR-M3: jobs, search and pictures read the one setting; the old router stops choosing (codex
MODEL-SELECTOR-M3.md; design checks/design-model-selector 5.4, Part 9 line 3 and P10, the M3 row of Part 10).

  one path      router.py holds no job types, no resolve, no read of ai_model_choices and no smart branch; the brain's
                work table holds no model of planning, doing or search; no request-path file names them
  the router    router.run sends the model its caller resolved and never chooses one: no model, an unknown kind, a
                model with no price or no key, or a picture on a model that reads none is refused before anything
                is sent
  money         the planner's and the engine's calls and the estimate are priced on the item's own job model, the
                approved rate of an unseen-input side call on its own search model
  doors         every path that starts work resolves through the one reader (a delegate, a stepped-up request, a
                tap that delegates, a retry, a member's work); a bypass plant in each turns a test red
  stored        the item's stored value is read back only as a model of the catalogue that can do the kind, at the
                kind's effort; the old job type routes are gone (A1: 404)

The flip tests of the registry keys models.jobs, models.search and models.pictures are in
tests/test_model_setting_flip.py. No model is called, nothing leaves the machine."""
from __future__ import annotations

from tests import request_model_fixture
import asyncio
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from services.ai import catalog
from tests.test_model_setting_flip import HAIKU, OPUS, SONNET

BACKEND = Path(__file__).resolve().parents[1]


# ------------------------------------------------------------------ one path

def test_the_router_holds_no_choice_any_more():
    from services.ai import router
    for gone in ('JOB_TYPES', 'JobType', 'job_type', 'resolve', 'default_model', '_read_choices', 'CHOICES_TABLE',
                 'for_conversation', 'local_route', 'takes_smart_route', '_run_smart', 'smart_enabled',
                 'save_choice_sync', 'clear_choice_sync', 'notice_seen_sync', 'MOVE_FUNCTION'):
        assert not hasattr(router, gone), gone
    assert 'choices' not in router.Availability.__dataclass_fields__
    from services.ai import model_lists
    assert not hasattr(model_lists, 'moves_sync') and not hasattr(model_lists, 'replacement')
    from services.brain import estimate
    assert not hasattr(estimate, 'route') and not hasattr(estimate, 'routing') and not hasattr(estimate, 'stakes')


REQUEST_PATH = ('services', 'routers')
NAMES = (r'\bJOB_TYPES\b', r'ai_model_choices', r'takes_smart_route', r'router\.resolve\(', r'estimate\.route\(',
         r'estimate\.routing\(', r'\.choices\.get\(', r"search_route\(\)\['model'\]", r'main_brain_settings import .*router_')


def test_no_reader_of_the_old_choices_in_the_request_path():
    """Acceptance 14 for M3's part: no file of the request path names the job types, the old choices table, the smart
    branch or the table routes (data files describing them are not readers)."""
    found = []
    for top in REQUEST_PATH:
        for path in (BACKEND / top).rglob('*.py'):
            body = path.read_text(encoding='utf-8')
            for name in NAMES:
                if re.search(name, body):
                    found.append(f'{path.relative_to(BACKEND)}: {name}')
    assert found == [], found


def test_the_old_job_type_routes_are_gone():
    """A1's old door: PUT /ai/job-types/chat (and its other routes, the composer's mode and the one-off request of a job
    type with a model named in its body) no longer exist, so the app answers 404."""
    from routers import ai_models
    paths = {(sorted(r.methods)[0], r.path) for r in ai_models.router.routes}
    for gone in (('PUT', '/ai/job-types/{job_type}'), ('DELETE', '/ai/job-types/{job_type}'),
                 ('POST', '/ai/job-types/{job_type}/notice-seen'), ('GET', '/ai/chat-mode'), ('POST', '/ai/run')):
        assert gone not in paths, gone
    from services.auth import ROLE_RULES
    assert not [k for k in ROLE_RULES if '/ai/job-types' in k]


def test_the_work_table_only_fixes_the_search_model():
    from services.brain import estimate
    table = estimate.table()
    assert set(table['work']) == {'card_check'} and table['search']['model'] == 'claude-haiku-5-5'


# ------------------------------------------------------------------ the router sends, never chooses

def _no_send(monkeypatch):
    from services import ai
    from services.ai import router
    sent = []

    async def complete(*a, **k):
        sent.append(a)
        raise AssertionError('sent')
    monkeypatch.setattr(ai, 'complete', complete)
    monkeypatch.setattr(router, 'record_sync', lambda ws, entry: None)
    return sent


@pytest.mark.parametrize('case', ['no_model', 'unknown_kind', 'unknown_model', 'unpriced', 'no_key', 'no_images'])
def test_router_run_refuses_before_anything_is_sent(case, monkeypatch):
    from services import connections
    from services.ai import router
    from services.ai.types import Image
    sent = _no_send(monkeypatch)
    monkeypatch.setattr(connections, 'connection', lambda name, default=None, ws=None: '' if case == 'no_key' else 'k')
    kw = {'kind': 'pictures', 'model': SONNET, 'prompt': 'hi', 'workspace_id': 'ws-m3'}
    if case == 'no_model':
        kw['model'] = None
    if case == 'unknown_kind':
        kw['kind'] = 'vision'
    if case == 'unknown_model':
        kw['model'] = 'nobody-1'
    if case == 'unpriced':
        monkeypatch.setattr(catalog, 'prices', lambda model, **k: None)
    if case == 'no_images':
        info = catalog.model_info(SONNET)
        monkeypatch.setattr(catalog, 'model_info', lambda m, p='': SimpleNamespace(**{**info.__dict__, 'image_input': False}))
        kw['image'] = Image('aGk=', 'image/png')
    kind = kw.pop('kind')
    with pytest.raises(router.RouterError) as refused:
        asyncio.run(router.run(kind, **kw))
    assert not sent
    want = {'no_model': 'unknown', 'unknown_model': 'unknown', 'unpriced': 'unpriced', 'no_key': 'no_key',
            'no_images': 'no_images'}.get(case)
    if want:
        assert getattr(refused.value, 'reason', None) == want, refused.value.details


def test_router_run_sends_the_given_model_and_logs_who_chose_it(monkeypatch):
    from services import ai, connections
    from services.ai import router
    from services.ai.types import Usage
    asked, logged = [], []

    async def complete(request, **k):
        asked.append(request)
        return SimpleNamespace(text='ok', usage=Usage(input_tokens=10, output_tokens=2), cost_usd=0.0001, attempts=1,
                               model_version='', request_id='', first_token_seconds=0.1, total_seconds=0.2)
    monkeypatch.setattr(ai, 'complete', complete)
    monkeypatch.setattr(connections, 'connection', lambda name, default=None, ws=None: 'k')
    monkeypatch.setattr(router, 'record_sync', lambda ws, entry: logged.append(entry) or 'log-1')
    answer = asyncio.run(router.run('search', model=HAIKU, effort='low', chosen_by='request', prompt='q',
                                    workspace_id='ws-m3'))
    assert [r.model for r in asked] == [HAIKU] and answer.route.model == HAIKU
    assert logged[0]['job_type'] == 'search' and logged[0]['model'] == HAIKU and logged[0]['chosen_by'] == 'request'


# ------------------------------------------------------------------ money: priced on the item's own models

# ------------------------------------------------------------------ the item's stored value, read back

def test_a_stored_model_is_read_back_only_as_a_catalogue_model_of_the_kind():
    def back(row, kind='jobs'):
        return request_model_fixture.WorkModels.of({'models': {kind: row}}).choice(kind)
    assert back({'model': OPUS, 'effort': 'max', 'layer': 'person'}).effort == 'high'      # the kind's, never stored
    assert back({'model': 'claude-nobody-1'}).model is None
    assert back({'model': 'gemini-4-hydrogen'}, 'search').model is None   # cannot do search (switch off)
    assert back({'model': 'claude-nobody-1'}, 'pictures').model is None
    assert back({}).model is None and back({'model': 7}).model is None
    assert request_model_fixture.WorkModels.of({'models': 'claude-opus-5-5'}).choice('jobs').model is None
    assert request_model_fixture.WorkModels.of({}).choice('search').model is None


# ------------------------------------------------------------------ doors: every path that starts work
