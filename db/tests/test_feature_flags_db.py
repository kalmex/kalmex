"""Feature flags on a real database: the flag functions, and no workspace can read or change
a flag straight through the REST API; only the service key can.

On the shared app stack (db/tests/appstack.py: every migration, real PostgREST behind the Supabase Auth
stand-in, the real backend with feature 1.2's gate):
  - as the service role: create, change, roll out and delete flags and groups; every change is logged;
    a switch can only name a workspace that exists, and deleting the workspace removes it;
  - as a signed-in member (their own token and active workspace) and as the anonymous key: every read,
    insert, update and delete on the five flag tables and every call of the seven flag functions is
    refused, and nothing changes (fingerprint of every flag table before and after);
  - through the backend: a service admin switches a flag on for one workspace (the gate's admin route);
    that workspace sees it, another does not, and the other's own sign-in cannot change it.

Needs PostgREST (KALMEX_POSTGREST_BIN); pending without it unless KALMEX_DB_TESTS_REQUIRED=1.
"""
import sys
import uuid
from pathlib import Path

import httpx
import psycopg

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / 'backend'
TABLES = ['kalmex_feature_flags', 'kalmex_flag_workspaces', 'kalmex_flag_groups', 'kalmex_flag_group_members',
          'kalmex_flag_changes']
FUNCTIONS = {
    'kalmex_flags_snapshot': {},
    'kalmex_flag_json': {'p_key': 'beta_inbox'},
    'kalmex_flag_group_json': {'p_key': 'beta'},
    'kalmex_flag_save': {'p_key': 'beta_inbox', 'p_flag': {'everyone': True}, 'p_actor': 'me', 'p_replace': False},
    'kalmex_flag_delete': {'p_key': 'beta_inbox', 'p_actor': 'me'},
    'kalmex_flag_group_save': {'p_key': 'beta', 'p_group': {'workspaces': []}, 'p_actor': 'me'},
    'kalmex_flag_group_delete': {'p_key': 'beta', 'p_actor': 'me'},
}
HTTP = httpx.Client(timeout=30)


def rpc(stack, fn, params, key, workspace=None):
    headers = {'apikey': stack.anon_key, 'Authorization': f'Bearer {key}'}
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    return HTTP.post(f'{stack.url}/rest/v1/rpc/{fn}', json=params, headers=headers)


def fingerprint(stack):
    with psycopg.connect(stack.dsn()) as c:
        return {t: c.execute(f'select md5(coalesce(string_agg(x::text, \'|\' order by x::text), \'\')) from public.{t} x')
                .fetchone()[0] for t in TABLES}


def test_service_role_runs_a_rollout_and_every_change_is_logged(app_stack):
    stack, s = app_stack.stack, app_stack.stack.service_key
    _, ws_a = app_stack.owner_with_workspace('Flags A')
    _, ws_b = app_stack.owner_with_workspace('Flags B')
    r = rpc(stack, 'kalmex_flag_group_save', {'p_key': 'beta', 'p_group': {'description': 'beta testers',
                                                                           'workspaces': [ws_b]}, 'p_actor': 'test'}, s)
    assert r.status_code == 200 and r.json()['workspaces'] == [ws_b], r.text
    r = rpc(stack, 'kalmex_flag_save', {'p_key': 'beta_inbox', 'p_flag': {'description': 'new inbox', 'workspaces_on': [ws_a]},
                                        'p_actor': 'test', 'p_replace': True}, s)
    assert r.status_code == 200, r.text
    flag = r.json()
    assert flag['workspaces_on'] == [ws_a] and flag['percent'] == 0 and flag['enabled'] is True
    for change in ({'percent': 10}, {'groups': ['beta']}, {'everyone': True}):
        r = rpc(stack, 'kalmex_flag_save', {'p_key': 'beta_inbox', 'p_flag': change, 'p_actor': 'test', 'p_replace': False}, s)
        assert r.status_code == 200, r.text
    flag = r.json()
    assert (flag['percent'], flag['groups'], flag['everyone'], flag['workspaces_on']) == (10, ['beta'], True, [ws_a])
    bad = [({'percent': 101}, '23514'), ({'groups': ['nobody']}, 'unknown group'),
           ({'workspaces_off': [ws_a]}, 'both on and off'), ({'enabled': None}, 'cannot be null'),
           ({'workspaces_on': [str(uuid.uuid4())]}, '23503')]           # a workspace that does not exist
    for change, why in bad:
        r = rpc(stack, 'kalmex_flag_save', {'p_key': 'beta_inbox', 'p_flag': change, 'p_actor': 'test', 'p_replace': False}, s)
        assert r.status_code >= 400 and why in r.text, (change, r.status_code, r.text)
    r = rpc(stack, 'kalmex_flag_save', {'p_key': 'nope', 'p_flag': {'percent': 5}, 'p_actor': 't', 'p_replace': False}, s)
    assert r.status_code >= 400 and 'no flag named' in r.text
    r = rpc(stack, 'kalmex_flag_group_delete', {'p_key': 'beta', 'p_actor': 'test'}, s)
    assert r.status_code >= 400 and 'used by flag' in r.text
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))
    from services.feature_flags import ON, evaluate, parse_snapshot
    snap = parse_snapshot(rpc(stack, 'kalmex_flags_snapshot', {}, s).json())
    assert evaluate(snap.flags['beta_inbox'], ws_a) == ON
    with psycopg.connect(stack.dsn()) as c:
        log = c.execute("select action, subject, actor, before is null, after is null from kalmex_flag_changes "
                        "where subject in ('beta', 'beta_inbox') and actor = 'test' order by id").fetchall()
    assert log == [('save_group', 'beta', 'test', True, False), ('save_flag', 'beta_inbox', 'test', True, False),
                   ('save_flag', 'beta_inbox', 'test', False, False), ('save_flag', 'beta_inbox', 'test', False, False),
                   ('save_flag', 'beta_inbox', 'test', False, False)]
    # a deleted workspace leaves no switch or membership behind (foreign keys to workspaces)
    with psycopg.connect(stack.dsn(), autocommit=True) as c:
        c.execute('delete from public.workspaces where id = %s', (ws_a,))
        assert c.execute('select count(*) from kalmex_flag_workspaces where workspace_id = %s', (ws_a,)).fetchone()[0] == 0
    assert rpc(stack, 'kalmex_flag_delete', {'p_key': 'beta_inbox', 'p_actor': 'test'}, s).json() is True
    assert rpc(stack, 'kalmex_flag_group_delete', {'p_key': 'beta', 'p_actor': 'test'}, s).json() is True


def test_a_workspace_can_never_read_or_change_flags_through_the_rest_api(app_stack):
    stack, s = app_stack.stack, app_stack.stack.service_key
    person, ws = app_stack.owner_with_workspace('Flags REST')
    rpc(stack, 'kalmex_flag_group_save', {'p_key': 'beta', 'p_group': {'workspaces': [ws]}, 'p_actor': 'setup'}, s)
    rpc(stack, 'kalmex_flag_save', {'p_key': 'beta_inbox', 'p_flag': {'groups': ['beta']}, 'p_actor': 'setup',
                                    'p_replace': True}, s)
    before = fingerprint(stack)
    tried, problems = 0, []
    rows = {
        'kalmex_feature_flags': {'key': 'mine', 'everyone': True},
        'kalmex_flag_workspaces': {'flag_key': 'beta_inbox', 'workspace_id': ws, 'is_on': True},
        'kalmex_flag_groups': {'key': 'mine'},
        'kalmex_flag_group_members': {'group_key': 'beta', 'workspace_id': ws},
        'kalmex_flag_changes': {'actor': 'me', 'action': 'save_flag', 'subject': 'beta_inbox'},
    }
    for who, key, workspace in (('signed-in member', person.token, ws), ('anonymous key', stack.anon_key, None)):
        headers = {'apikey': stack.anon_key, 'Authorization': f'Bearer {key}', 'Prefer': 'return=representation'}
        if workspace:
            headers['X-Kalmex-Workspace'] = workspace
        for table in TABLES:
            for method, path, body in (('GET', f'{table}?select=*', None), ('POST', table, rows[table]),
                                       ('PATCH', f'{table}?select=*', {'description': 'x'} if 'groups' in table or 'feature' in table else rows[table]),
                                       ('DELETE', f'{table}?select=*', None)):
                r = HTTP.request(method, f'{stack.url}/rest/v1/{path}', json=body, headers=headers)
                tried += 1
                if r.status_code < 400:
                    problems.append(f'{who}: {method} {table} was not refused ({r.status_code} {r.text[:80]})')
        for fn, params in FUNCTIONS.items():
            r = rpc(stack, fn, params, key, workspace)
            tried += 1
            if r.status_code < 400:
                problems.append(f'{who}: rpc {fn} answered {r.status_code} {r.text[:120]}')
    after = fingerprint(stack)
    print(f'\n[flags] {tried} REST calls as a signed-in member and as the anonymous key: '
          f'{len(problems)} not refused; flag tables unchanged: {before == after}')
    assert not problems, problems
    assert before == after
    with psycopg.connect(stack.dsn()) as c:
        grants = c.execute("select grantee, table_name, privilege_type from information_schema.role_table_grants "
                           "where table_schema='public' and table_name = any(%s) and grantee in ('anon','authenticated','PUBLIC')",
                           (TABLES,)).fetchall()
        fn_grants = c.execute("select p.proname from pg_proc p join pg_namespace n on n.oid=p.pronamespace "
                              "where n.nspname='public' and p.proname like 'kalmex_flag%%' and "
                              "(has_function_privilege('authenticated', p.oid, 'execute') or has_function_privilege('anon', p.oid, 'execute'))").fetchall()
        seq = c.execute("select has_sequence_privilege('authenticated', 'public.kalmex_flag_changes_id_seq', 'usage,select,update') "
                        "or has_sequence_privilege('anon', 'public.kalmex_flag_changes_id_seq', 'usage,select,update')").fetchone()[0]
        rls = c.execute("select relname from pg_class where relname = any(%s) and not relrowsecurity", (TABLES,)).fetchall()
    assert grants == [] and fn_grants == [] and rls == [] and seq is False, (grants, fn_grants, rls, seq)
    rpc(stack, 'kalmex_flag_delete', {'p_key': 'beta_inbox', 'p_actor': 'cleanup'}, s)
    rpc(stack, 'kalmex_flag_group_delete', {'p_key': 'beta', 'p_actor': 'cleanup'}, s)


def test_one_workspace_only_through_the_real_backend(app_stack):
    from services import feature_flags
    feature_flags.store.reset(feature_flags.load_from_database)
    a, ws_a = app_stack.owner_with_workspace('Only A')
    b, ws_b = app_stack.owner_with_workspace('Not B')
    admin = {'X-Admin-Token': app_stack.admin_token, 'X-Kalmex-Admin': 'db test'}
    r = app_stack.call('PUT', '/admin/flags/one_workspace_test', headers=admin,
                       json={'description': 'only A', 'workspaces_on': [ws_a], 'coming_soon': True})
    assert r.status_code == 200 and r.json()['refreshed_here'] is True, r.text
    seen_a = app_stack.call('GET', '/flags', a.token, ws_a)
    seen_b = app_stack.call('GET', '/flags', b.token, ws_b)
    assert seen_a.json()['flags'].get('one_workspace_test') == 'on', seen_a.text
    assert seen_b.json()['flags'].get('one_workspace_test') == 'coming_soon', seen_b.text
    for method, path, body in (('PATCH', '/admin/flags/one_workspace_test', {'workspaces_on': [ws_a, ws_b]}),
                               ('PUT', '/admin/flags/one_workspace_test', {'everyone': True}),
                               ('DELETE', '/admin/flags/one_workspace_test', None),
                               ('POST', '/flags', {'one_workspace_test': 'on'})):
        r = app_stack.call(method, path, b.token, ws_b, json=body)
        assert r.status_code in (401, 405), (method, path, r.status_code)
        r = app_stack.call(method, path, b.token, ws_b, json=body, headers={'X-Admin-Token': b.token})
        assert r.status_code in (401, 405), (method, path, r.status_code)
    r = rpc(app_stack.stack, 'kalmex_flag_save', {'p_key': 'one_workspace_test', 'p_flag': {'everyone': True},
                                                  'p_actor': 'b', 'p_replace': False}, b.token, ws_b)
    assert r.status_code >= 400
    assert app_stack.call('GET', '/flags', b.token, ws_b).json()['flags'].get('one_workspace_test') == 'coming_soon'
    r = app_stack.call('GET', f'/admin/flags/one_workspace_test/check?workspace={ws_b}', headers=admin)
    assert r.json()['state'] == 'coming_soon' and 'not switched on' in r.json()['reason']
    log = app_stack.call('GET', '/admin/flag-changes?subject=one_workspace_test', headers=admin).json()['changes']
    assert len(log) == 1 and log[0]['actor'] == 'db test'
    # the version check is public (asked before sign-in)
    assert app_stack.call('GET', '/app/version-check?platform=ios&version=1.0.0').status_code == 200
    app_stack.call('DELETE', '/admin/flags/one_workspace_test', headers=admin)
