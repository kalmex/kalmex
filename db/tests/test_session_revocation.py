"""A signed-out session fails everywhere, not only at the backend gate: straight to the database, the same unexpired
access token with the public anon key reads no row, writes nothing, calls no function and sees no stored file (REST API
and SQL). That its open live lines end too is in test_live_channel.py (case 5).
"""
import json
import uuid

import httpx
import psycopg

from db.tests.seed import Plan

HTTP = httpx.Client(timeout=30)


def rest(s, method, path, token, workspace=None, **kw):
    headers = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {token}', 'Prefer': 'return=representation',
               'Content-Type': 'application/json'}
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    return HTTP.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers, **kw)

def test_a_signed_out_token_reaches_nothing_in_the_database(app_stack):
    s = app_stack
    p, ws = s.owner_with_workspace('Signed out')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        plan = Plan.read(c)
        rows = plan.seed(c, ws, f'S-{uuid.uuid4().hex[:8]}')
        c.execute("insert into storage.buckets(id, name) values ('kalmex-work-private', 'kalmex-work-private') "
                  "on conflict do nothing")
        c.execute("insert into storage.objects(bucket_id, name) values ('kalmex-work-private', %s)",
                  (f'email-images/{ws}/kept.png',))
    task = rows['tasks'][0]['id']
    # signed in: the token works straight against the REST API
    assert len(rest(s, 'GET', f'tasks?id=eq.{task}', p.token, ws).json()) == 1
    for fn in ('kalmex_open_items', 'kalmex_chat_session_list'):
        r = rest(s, 'POST', f'rpc/{fn}', p.token, ws, content=json.dumps({'p_user': ws}))
        assert r.status_code == 200 and r.json() is not None, (fn, r.text)
    claims = p.claims
    assert s.auth('logout', token=p.token).status_code in (200, 204)
    # signed out, token not expired: every way in is closed
    problems = []
    for table in ('tasks', 'kalmex_chat_directory', 'kalmex_stated_facts', 'kalmex_chat_sessions', 'workspaces', 'workspace_members'):
        for named in (ws, None):
            r = rest(s, 'GET', f'{table}?select=*', p.token, named)
            if r.status_code == 200 and r.json():
                problems.append(f'read {table} (header {bool(named)}): {len(r.json())} rows')
    r = rest(s, 'POST', 'tasks', p.token, ws, content=json.dumps({'user_id': ws, 'title': 'after sign-out'}))
    if r.status_code < 400:
        problems.append(f'insert: {r.status_code}')
    r = rest(s, 'PATCH', f'tasks?id=eq.{task}', p.token, ws, content=json.dumps({'title': 'changed after sign-out'}))
    if r.status_code < 400 and r.json():
        problems.append('update went through')
    for fn, args in (('kalmex_open_items', {'p_user': ws}), ('kalmex_chat_session_list', {'p_user': ws}),
                     ('kalmex_list_workspaces', {}), ('kalmex_create_workspace', {'p_name': 'After sign-out'}),
                     ('kalmex_use_workspace', {'p_workspace': ws})):
        r = rest(s, 'POST', f'rpc/{fn}', p.token, ws, content=json.dumps(args))
        if r.status_code < 400 and r.json() not in ([], None, ''):
            problems.append(f'rpc {fn}: {r.status_code} {r.text[:100]}')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        with c.transaction():
            c.execute('set local role authenticated')
            c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(claims),))
            n = c.execute("select count(*) from storage.objects where name like %s", (f'{ws}/%',)).fetchone()[0]
            if n:
                problems.append(f'storage: {n} files visible')
            n = c.execute('select count(*) from public.tasks where user_id = %s', (ws,)).fetchone()[0]
            if n:
                problems.append(f'sql: {n} tasks visible')
        owners = c.execute("select count(*) from public.workspace_members where user_id = %s", (p.user_id,)).fetchone()[0]
    print(f'\n[sessions] after sign-out: {len(problems)} ways in')
    assert not problems, problems
    assert owners == 1                             # nothing was created or changed by the old token
    # the backend refuses it too
    assert s.call('GET', '/background/jobs', p.token, ws).status_code == 401
