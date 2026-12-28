"""Feature 2.2 test 5, after S10 - MODEL-SELECTOR-M3: one business's model data never touches another's.

Against the real backend, PostgREST and a migration-built database (db/tests/appstack.py), with a fake
provider (db/tests/ai_router_fakes.py). Business A and business B, each with its own owner and its own keys. The
router no longer chooses (the one setting does, db/tests/test_model_settings_db.py); its old choices table
ai_model_choices is read by nothing until the contract slice M6 drops it, and keeps its row rules until then.

1. A request of A and of B, in each business's own job, runs on the model its caller gave and is logged in its own
   business only; A's old choice rows decide nothing;
2. B through the API, naming A (its token, A's business header): every model router route refused;
3. B straight to the database (REST with B's own token, with and without naming a business; SQL as the
   signed-in role with B's claims): read, insert, update and delete A's choices, model lists and request
   log, and call the three server-only functions naming A or B: 0 successes, A unchanged;
4. roles inside A: a member of A reads the picker and the log, but cannot read the lists again through the API
   (403 before the route) nor change the old choices straight in the database (the row rules);
5. background work reads its own business's model lists only.

S06's generated negative suite (db/tests/test_isolation_negative_suite.py) covers the same tables,
functions and routes from the live catalog as well; db/tools/mutation_check.py plants mistakes in them
(AI1 to AI3, V1, V1b). Pass: every attack refused.
"""
from __future__ import annotations

import asyncio
import json
import uuid

import httpx
import psycopg
import pytest

from db.tests.ai_router_fakes import FakeProviders

pytestmark = pytest.mark.isolation
HTTP = httpx.Client(timeout=30)
RESULTS: dict[str, list[int]] = {}
TABLES = ('ai_model_choices', 'ai_provider_models', 'ai_request_log')
FUNCTIONS = {
    'kalmex_ai_request_record': lambda ws: {'p_user': ws, 'p_entry': {
        'job_type': 'writing', 'provider': 'anthropic', 'model': 'claude-haiku-5-5', 'chosen_by': 'request',
        'status': 'ok', 'cost_basis': 'measured', 'cost_usd': 0.001}},
    'kalmex_ai_models_store': lambda ws: {'p_user': ws, 'p_provider': 'anthropic',
                                          'p_models': [{'model': 'claude-planted-1', 'status': 'current'}]},
    'kalmex_ai_choice_move': lambda ws: {'p_user': ws, 'p_job_type': 'writing', 'p_from': 'claude-sonnet-5-5',
                                         'p_to': 'claude-planted-1', 'p_notice': 'planted'},
}
ROUTES = [('GET', '/ai/models', None), ('POST', '/ai/models/refresh', None), ('GET', '/ai/requests', None)]


def held(group: str, ok: bool, problem: str = ''):
    row = RESULTS.setdefault(group, [0, 0])
    row[0] += 1
    row[1] += 1 if ok else 0
    assert ok, f'{group}: {problem}'


def rest(s, method, path, token, workspace=None, **kw):
    headers = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {token}', 'Prefer': 'return=representation',
               'Content-Type': 'application/json'}
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    return HTTP.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers, **kw)


def refused_or_empty(r) -> bool:
    if r.status_code >= 400:
        return True
    try:
        body = r.json()
    except ValueError:
        return not r.text.strip()
    return body in ([], None, '', {}) or body is False


def snapshot(s, ws) -> dict:
    with psycopg.connect(s.stack.dsn()) as c:
        return {t: c.execute(f"select coalesce(md5(string_agg(x::text, '|' order by x::text)), 'empty') "
                             f'from public.{t} x where x.user_id = %s', (ws,)).fetchone()[0] for t in TABLES}


def job_run(ws, model, **kw):
    """One request of the business's own job (service key, the business named) on the given model."""
    from services.ai import router
    from services.supabase_client import service_scope
    from services.tenancy import workspace_context
    with service_scope('job:test-model-router'), workspace_context(ws):
        return asyncio.run(router.run('search', model=model, prompt='hello', workspace_id=ws, **kw))


@pytest.fixture(scope='module')
def world(app_stack):
    s = app_stack
    a, wa = s.owner_with_workspace('Router A')
    b, wb = s.owner_with_workspace('Router B')
    for p, ws in ((a, wa), (b, wb)):
        r = s.call('PUT', '/workspace/connections', p.token, ws, json={'values': {
            'ANTHROPIC_API_KEY': f'fake-anthropic-{uuid.uuid4().hex}', 'OPENAI_API_KEY': f'fake-openai-{uuid.uuid4().hex}'}})
        assert r.status_code == 200, r.text
    fake = FakeProviders()
    with fake.installed():
        for p, ws in ((a, wa), (b, wb)):
            assert s.call('GET', '/ai/models', p.token, ws).status_code == 200
        job_run(wa, 'claude-haiku-5-5')          # A's log has a row
    # A's old choice rows (what the removed job types' routes wrote): written straight, read by nothing now
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for job, model in (('chat', 'claude-haiku-5-5'), ('writing', 'gpt-6-luna'), ('research', 'claude-haiku-5-5'),
                           ('vision', 'gpt-6-luna')):
            c.execute('insert into public.ai_model_choices (user_id, job_type, model) values (%s, %s, %s)',
                      (wa, job, model))
        ids = {t: [str(x[0]) for x in c.execute(f'select id from public.{t} where user_id = %s', (wa,)).fetchall()]
               for t in TABLES}
    assert all(ids.values()), ids
    return {'s': s, 'a': a, 'wa': wa, 'b': b, 'wb': wb, 'ids': ids, 'before': snapshot(s, wa)}


def test_1_each_request_runs_its_given_model_in_its_own_business(world):
    s, wa, wb, b = world['s'], world['wa'], world['wb'], world['b']
    fake = FakeProviders()
    with fake.installed():
        answers = [(ws, job_run(ws, 'claude-sonnet-5-5')) for ws in (wb, wa, wb)]
    for ws, answer in answers:
        held('a request runs the model given, never an old choice', answer.route.model == 'claude-sonnet-5-5'
             and answer.route.chosen_by == 'default', f'{answer.route}')
        with psycopg.connect(s.stack.dsn()) as c:
            owner = c.execute('select user_id from public.ai_request_log where id = %s', (answer.log_id,)).fetchone()
        held('a request is logged in its own business', owner and str(owner[0]) == ws, str(owner))
    with psycopg.connect(s.stack.dsn()) as c:
        a_rows_by_b = c.execute('select count(*) from public.ai_request_log where user_id = %s and person_id = %s',
                                (wa, b.user_id)).fetchone()[0]
    held('no row of B in A', a_rows_by_b == 0, str(a_rows_by_b))
    print(f"\n[router isolation] test 5 part 1: {len(answers)} requests on the model given; rows of B in A's log "
          f'{a_rows_by_b}')
    world['before'] = snapshot(s, wa)          # A's own new log rows: the attacks below must change nothing


def test_2_b_names_a_through_the_api(world):
    s, b, wa = world['s'], world['b'], world['wa']
    fake = FakeProviders()
    with fake.installed():
        for method, path, body in ROUTES:
            r = s.call(method, path, b.token, wa, **({'json': body} if body else {}))
            held('API naming A', r.status_code in (401, 403, 404) and 'claude-haiku-5-5' not in r.text,
                 f'{method} {path}: {r.status_code} {r.text[:100]}')
    held('API naming A sent nothing to a provider', not fake.requests, str(fake.requests))
    held('API naming A: A unchanged', snapshot(s, wa) == world['before'])


def test_3_b_straight_to_the_database(world):
    s, b, wa, wb, ids = world['s'], world['b'], world['wa'], world['wb'], world['ids']
    for table in TABLES:
        for workspace in (None, wa, wb):
            r = rest(s, 'GET', f'{table}?user_id=eq.{wa}&select=*', b.token, workspace)
            held(f'REST read {table}', refused_or_empty(r), f'{workspace}: {r.status_code} {r.text[:80]}')
            r = rest(s, 'GET', f'{table}?id=eq.{ids[table][0]}&select=*', b.token, workspace)
            held(f'REST read {table} by id', refused_or_empty(r), f'{r.status_code} {r.text[:80]}')
        row = {'ai_model_choices': {'user_id': wa, 'job_type': 'writing', 'model': 'claude-opus-5-5'},
               'ai_provider_models': {'user_id': wa, 'provider': 'anthropic', 'model': 'claude-planted-1'},
               'ai_request_log': {'user_id': wa, 'job_type': 'writing', 'provider': 'anthropic',
                                  'model': 'claude-opus-5-5', 'chosen_by': 'request', 'status': 'ok',
                                  'cost_basis': 'measured'}}[table]
        for workspace in (None, wa, wb):
            r = rest(s, 'POST', table, b.token, workspace, content=json.dumps(row))
            held(f'REST insert into A {table}', r.status_code >= 400, f'{r.status_code} {r.text[:80]}')
            change = {'model': 'claude-planted-2'}
            r = rest(s, 'PATCH', f'{table}?id=eq.{ids[table][0]}', b.token, workspace, content=json.dumps(change))
            held(f'REST update A {table}', refused_or_empty(r), f'{r.status_code} {r.text[:80]}')
            r = rest(s, 'DELETE', f'{table}?user_id=eq.{wa}', b.token, workspace)
            held(f'REST delete A {table}', refused_or_empty(r), f'{r.status_code} {r.text[:80]}')
    for fn, args in FUNCTIONS.items():
        for target in (wa, wb):
            r = rest(s, 'POST', f'rpc/{fn}', b.token, wb, content=json.dumps(args(target)))
            held(f'function {fn}', r.status_code in (401, 403) and 'permission denied' in r.text,
                 f'{target}: {r.status_code} {r.text[:80]}')
    # SQL as the signed-in role with B's claims (what PostgREST does), naming A or B
    claims = json.dumps(b.claims)
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for header in (wa, wb, ''):
            with c.transaction():
                c.execute("select set_config('request.jwt.claims', %s, true), set_config('role', 'authenticated', true), "
                          "set_config('request.headers', %s, true)", (claims, json.dumps({'x-kalmex-workspace': header})))
                for table in TABLES:
                    n = c.execute(f'select count(*) from public.{table} where user_id = %s', (wa,)).fetchone()[0]
                    held(f'SQL read {table}', n == 0, f'{header}: {n} rows')
    held('database: A unchanged', snapshot(s, wa) == world['before'])


def test_4_roles_inside_a(world):
    s, a, wa = world['s'], world['a'], world['wa']
    member = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:      # the way S08's suite adds a member
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                  (wa, member.user_id, 'member'))
    fake = FakeProviders()
    with fake.installed():
        r = s.call('GET', '/ai/models', member.token, wa)
        held('member reads the picker', r.status_code == 200 and r.json()['can_change'] is False, r.text[:100])
        held('member reads the log', s.call('GET', '/ai/requests', member.token, wa).status_code == 200)
        r = s.call('POST', '/ai/models/refresh', member.token, wa)
        held('member cannot read the lists again (API)', r.status_code == 403
             and ('needs_role' in r.text or 'needs the admin role' in r.text), f'{r.status_code} {r.text[:80]}')
    before = snapshot(s, wa)
    choice = world['ids']['ai_model_choices'][0]
    r = rest(s, 'PATCH', f'ai_model_choices?id=eq.{choice}', member.token, wa, content=json.dumps({'model': 'claude-opus-5-5'}))
    held('member cannot change models (database)', refused_or_empty(r), f'{r.status_code} {r.text[:80]}')
    r = rest(s, 'POST', 'ai_model_choices', member.token, wa,
             content=json.dumps({'user_id': wa, 'job_type': 'other_job', 'model': 'claude-opus-5-5'}))
    held('member cannot add a choice (database)', r.status_code >= 400, f'{r.status_code} {r.text[:80]}')
    r = rest(s, 'DELETE', f'ai_model_choices?user_id=eq.{wa}', member.token, wa)
    held('member cannot clear choices (database)', refused_or_empty(r), f'{r.status_code} {r.text[:80]}')
    # an admin writes only the chosen model; the move columns stay the server's
    r = rest(s, 'PATCH', f'ai_model_choices?id=eq.{choice}', a.token, wa, content=json.dumps({'moved_from': 'claude-x'}))
    held('the owner cannot forge a move notice (database)', r.status_code >= 400, f'{r.status_code} {r.text[:80]}')
    held('roles: A unchanged by the member', snapshot(s, wa) == before)
    print('\n[router isolation] ' + '; '.join(f'{g}: {h}/{n}' for g, (n, h) in RESULTS.items()))


def test_5_background_work_reads_only_its_own_business(world):
    """V2 of the S10 verification: background work runs with the service key, which passes the row rules, so the
    router itself reads each business's own model lists (the one reader of the setting reads with the person's own
    token, db/tests/test_model_settings_db.py)."""
    from services.ai import router
    from services.supabase_client import service_scope
    from services.tenancy import workspace_context
    s, wa, wb = world['s'], world['wa'], world['wb']
    with service_scope('job:test-model-router'):
        for ws in (wa, wb, wa):
            with workspace_context(ws):
                avail = router.availability_sync(ws)
            lists = {p: sorted((rows or {}).keys()) for p, rows in avail.lists.items()}
            with psycopg.connect(s.stack.dsn()) as c:
                own = {}
                for p, m in c.execute('select provider, model from public.ai_provider_models where user_id = %s', (ws,)):
                    own.setdefault(p, []).append(m)
            held('a job reads its own model lists', all(lists.get(p) == sorted(v) for p, v in own.items())
                 and sum(len(v) for v in lists.values()) == sum(len(v) for v in own.values()), f'{lists} / {own}')
    print('\n[router isolation] background work: ' + '; '.join(f'{g}: {h}/{n}' for g, (n, h) in RESULTS.items()
                                                                if g.startswith('a job')))
