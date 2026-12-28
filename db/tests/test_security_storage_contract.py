"""The bounds of the stored files, before and after supabase/migrations/20270106120000_bounded_storage.sql.

Before it (N) a bucket made long ago had no limits and a member could write into the public media bucket, which is served
from Kalmex's own address. After it (N+1) every bucket has a size limit and a list of types, and only the server writes
into the public one. The platform's own table storage.buckets is never altered: only its rows are. Two scratch stacks:
  - every storage path Kalmex itself uses runs the same on both;
  - the attacks that close are open on N and closed on N+1;
  - the findings of the migration guard on that file are exactly the listed ones, so its mark hides nothing else.
"""
from __future__ import annotations

import asyncio
import base64
import json
import uuid
from pathlib import Path

import httpx
import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[2]
NEXT = ROOT / 'docs' / 'evidence' / 'security-land' / 'next-release'
STORAGE_CONTRACT = ROOT / 'supabase' / 'migrations' / '20270106120000_bounded_storage.sql'
BEFORE = '20270106110000'          # the migration just before it
# N is built from the files before the start file. A copy of the source without them has only N+1, the finished database.
OLDEST = 'supabase/migrations/20260530000000_live_only_tables.sql'
N = pytest.param('N', marks=pytest.mark.needs_source(OLDEST))
HTTP = httpx.Client(timeout=30)
JPEG = b'\xff\xd8\xff\xe0' + b'0' * 64


@pytest.fixture(scope='module')
def releases(cluster, app_stack):
    """{'N': stack, 'N+1': stack}: the gateway (auth stand-in and storage) on a database of each release."""
    from db import migrate
    from db.smoke.stack import Stack, postgrest_bin
    made = {}
    try:
        for release in ('N', 'N+1') if (ROOT / OLDEST).is_file() else ('N+1',):
            name = 's87_storage_' + release.replace('+', 'p').lower() + '_' + uuid.uuid4().hex[:6]
            cluster.create_db(name)
            migrate.apply_release(cluster.dsn(name), shim=True, log=lambda *_: None,
                                  until=BEFORE if release == 'N' else None)
            stack = Stack(cluster.port, name)
            made[release] = (stack, name)
            stack.start_postgrest(postgrest_bin())          # the chat clean-up reads its queue through the REST API
            stack.start_gateway()
        yield {release: stack for release, (stack, _) in made.items()}
    finally:
        for stack, name in made.values():
            stack.stop()
            cluster.drop_db(name)


def member(stack):
    """A person signed up through the auth stand-in, owner of a business made in the database."""
    email = f'storage-{uuid.uuid4().hex[:10]}@example.com'
    r = HTTP.post(f'{stack.url}/auth/v1/signup', json={'email': email, 'password': 'a long test password 1'},
                  headers={'apikey': stack.anon_key})
    assert r.status_code == 200, r.text
    token, person = r.json()['access_token'], r.json()['user']['id']
    ws = str(uuid.uuid4())
    with psycopg.connect(stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.workspaces (id, name, created_by) values (%s, 'Storage', %s)", (ws, person))
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'owner') "
                  'on conflict do nothing', (ws, person))
    claims = json.loads(base64.urlsafe_b64decode(token.split('.')[1] + '=='))
    return token, ws, claims


@pytest.mark.parametrize('release', [N, 'N+1'])
def test_every_kalmex_storage_path_works_the_same_on_both_releases(releases, release, monkeypatch):
    stack = releases[release]
    from services import supabase_client
    from services.background.schedules import chat_memory
    from services.storage_bucket import BUCKET
    service = supabase_client.ScopedClient(stack.url, stack.service_key)
    token, ws, claims = member(stack)
    recordings = service.storage.from_('kalmex-voice-recordings')
    key = f'{ws}/voice-fingerprint/phrase-digest/hello.pcm'
    recordings.upload(key, b'pcm audio', file_options={'content-type': 'application/octet-stream', 'upsert': 'true'})
    assert recordings.download(key) == b'pcm audio'
    # 2 the public media bucket: only the server writes there
    service.storage.from_('instagram-uploads').upload(f'videos/{ws}/clip.jpg', JPEG, file_options={'content-type': 'image/jpeg'})
    with psycopg.connect(stack.dsn()) as c:
        assert c.execute('select count(*) from storage.objects where bucket_id = %s and name = %s',
                         ('instagram-uploads', f'videos/{ws}/clip.jpg')).fetchone()[0] == 1
    # 3 a file attached to a chat, of the largest size the chat takes, with the person's own token (services/chat_pictures.py)
    from services import chat_pictures, source_validation
    mine, chat = supabase_client.ScopedClient(stack.url, stack.anon_key, token, ws), str(uuid.uuid4())
    with psycopg.connect(stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.kalmex_chat_directory (id, user_id, author_id, kind) values (%s, %s, %s, 'main')",
                  (chat, ws, claims['sub']))
    monkeypatch.setattr(chat_pictures.chat_pdf, 'inspect_pdf', lambda *a: {'pages': [{'text': 'one page'}]})
    large = b'%PDF-1.4 ' + b'0' * (source_validation.CHAT_MAX_BYTES - 9)
    for name, data in (('large.pdf', large), ('list.csv', b'name,price\nTea,3\nMilk,4\n'), ('notes.md', b'notes')):
        row = chat_pictures.one(mine, ws, chat, chat_pictures.add(mine, ws, chat, name, data)['id'])
        assert chat_pictures.fetch(mine, ws, row) == data, name
    service.storage.from_(BUCKET).upload(f'sources/{ws}/s1', b'%PDF-1.4 source', file_options={'content-type': 'application/pdf'})
    # 4 the chat file clean-up (services/chat_memory.py) removes a business's own file
    with psycopg.connect(stack.dsn(), autocommit=True) as c:
        c.execute('insert into public.kalmex_chat_blob_cleanup (path, user_id) values (%s, %s)', (f'sources/{ws}/s1', ws))
    with supabase_client.using_database(service):
        assert asyncio.run(chat_memory(ws)) == {'files_cleaned': 1}


def _member_write(stack, claims, ws):
    with psycopg.connect(stack.dsn(), autocommit=True) as c, c.transaction(force_rollback=True):
        c.execute('set local role authenticated')
        c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(claims),))
        c.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': ws}),))
        try:
            with c.transaction():
                c.execute('insert into storage.objects(bucket_id, name) values (%s, %s)',
                          ('instagram-uploads', f'videos/{ws}/member.mp4'))
            return 'written'
        except psycopg.errors.InsufficientPrivilege:
            return 'refused'


@pytest.mark.parametrize('release,expected', [pytest.param('N', 'written', marks=pytest.mark.needs_source(OLDEST)), ('N+1', 'refused')])
def test_closes_at_the_contract_release_a_member_writes_into_the_public_bucket(releases, release, expected):
    stack = releases[release]
    _, ws, claims = member(stack)
    assert _member_write(stack, claims, ws) == expected


@pytest.mark.parametrize('release,limited', [pytest.param('N', False, marks=pytest.mark.needs_source(OLDEST)), ('N+1', True)])
def test_closes_at_the_contract_release_every_bucket_has_limits(releases, release, limited):
    with psycopg.connect(releases[release].dsn()) as c:
        rows = c.execute('select id, file_size_limit, allowed_mime_types from storage.buckets').fetchall()
        added = c.execute("select conname from pg_constraint where conrelid = 'storage.buckets'::regclass "
                          "and contype = 'c'").fetchall()
    assert rows
    bounded = [b for b, size, mimes in rows if size and 0 < size <= 52428800 and mimes and '*/*' not in mimes]
    assert (len(bounded) == len(rows)) is limited, rows
    assert added == []          # no check on the platform's table on either release: the migration role cannot add one


@pytest.mark.parametrize('release', [N, 'N+1'])
def test_closes_at_the_contract_release_wrong_type_too_large_and_outsiders(releases, release):
    stack = releases[release]
    owner, ws, _ = member(stack)
    outsider, other, _ = member(stack)
    closed = release == 'N+1'
    with psycopg.connect(stack.dsn(), autocommit=True) as c:
        for bucket, mimes, original in c.execute('select id, allowed_mime_types, file_size_limit from storage.buckets'
                                                 ).fetchall():
            limited = original is not None and mimes is not None     # made by N with its limits, or after N+1
            if limited:
                c.execute('update storage.buckets set file_size_limit = 8 where id = %s', (bucket,))
            assert limited or not closed, bucket
            folder = (f'videos/{ws}' if bucket == 'instagram-uploads' else
                      f'email-images/{ws}' if bucket == 'kalmex-work-private' else f'{ws}/sources')
            kind = (mimes or ['image/jpeg'])[0]

            def post(token, mime, data, workspace=ws):
                url = f'{stack.url}/storage/v1/object/{bucket}/{folder}/{uuid.uuid4().hex[:8]}'
                return HTTP.post(url, headers={'apikey': stack.anon_key, 'Authorization': 'Bearer ' + token,
                                               'X-Kalmex-Workspace': workspace, 'Content-Type': mime}, content=data)
            # a business never writes into another's folder, on either release (core-dev's tenant rules)
            assert post(outsider, kind, b'x', other).json().get('error') == 'Unauthorized', bucket
            wrong, large = post(owner, 'application/x-forbidden', b'x'), post(owner, kind, b'x' * 9)
            if limited:
                assert wrong.json().get('error') == 'wrong_type', (bucket, wrong.text)
                assert large.json().get('error') == 'too_large', (bucket, large.text)
            else:      # open until the contract release: a bucket made before N keeps no limits
                assert (wrong.status_code, large.status_code) == (200, 200), (bucket, wrong.text, large.text)
            if bucket == 'instagram-uploads':          # members write published media until the contract release
                assert (post(owner, kind, b'x').json().get('error') == 'Unauthorized') is closed
            token = stack.service_key if bucket == 'instagram-uploads' else owner
            assert post(token, kind, b'x').status_code == 200, bucket
            c.execute('update storage.buckets set file_size_limit = %s where id = %s', (original, bucket))


@pytest.mark.parametrize('release', [N, 'N+1'])
def test_storage_migration_preserves_recording_uploads(releases, release):
    stack = releases[release]
    bucket, mimes = 'kalmex-voice-recordings', ['application/octet-stream', 'audio/pcm', 'audio/mpeg']
    with psycopg.connect(stack.dsn()) as c:
        limits = c.execute('select file_size_limit, allowed_mime_types from storage.buckets where id = %s',
                           (bucket,)).fetchone()
    if release == 'N+1':
        assert limits == (1048576, mimes)
    for index, mime in enumerate(mimes):
        r = HTTP.post(f'{stack.url}/storage/v1/object/{bucket}/recording-{uuid.uuid4().hex[:6]}-{index}',
                      headers={'apikey': stack.anon_key, 'Authorization': 'Bearer ' + stack.service_key,
                               'Content-Type': mime}, content=b'local recording')
        assert r.status_code == 200, (release, mime, r.text)


@pytest.mark.needs_source('supabase/migrations/20260530000000_live_only_tables.sql')
def test_a_missing_recordings_bucket_is_made_with_its_limits_in_release_n(cluster):
    from db import migrate
    name = 's87_storage_missing_' + uuid.uuid4().hex[:6]
    cluster.create_db(name)
    try:
        migrate.apply_release(cluster.dsn(name), shim=True, until='20261116140500', log=lambda *_: None)
        with psycopg.connect(cluster.dsn(name), autocommit=True) as c:
            c.execute("delete from storage.buckets where id = 'kalmex-voice-recordings'")
        migrate.apply_release(cluster.dsn(name), until='20261116140600', log=lambda *_: None)
        with psycopg.connect(cluster.dsn(name)) as c:
            assert c.execute("select file_size_limit, allowed_mime_types from storage.buckets "
                             "where id = 'kalmex-voice-recordings'").fetchone() == (
                1048576, ['application/octet-stream', 'audio/pcm', 'audio/mpeg'])
        with psycopg.connect(cluster.dsn(name)) as c:     # the platform's table keeps its own defaults (none set here)
            defaults = c.execute("select column_name, column_default from information_schema.columns "
                                 "where table_schema = 'storage' and table_name = 'buckets' "
                                 "and column_name in ('file_size_limit', 'allowed_mime_types')").fetchall()
        assert sorted(defaults) == [('allowed_mime_types', None), ('file_size_limit', None)]
    finally:
        cluster.drop_db(name)


def test_storage_update_requires_an_explicit_destination_check(releases):
    with psycopg.connect(releases['N+1'].dsn(), autocommit=True) as conn:
        clause, = conn.execute(
            "select with_check from pg_policies where schemaname = 'storage' and tablename = 'objects' "
            "and policyname = 'security_public_upload_update'").fetchone()
        assert clause
        with conn.transaction(force_rollback=True):
            name = f'regression-{uuid.uuid4()}.mp4'
            conn.execute("insert into storage.objects(bucket_id, name) values ('kalmex-work-private', %s)", (name,))
            conn.execute('create policy security_test_select on storage.objects for select to authenticated using (true)')
            conn.execute('create policy security_test_update on storage.objects for update to authenticated '
                         'using (true) with check (true)')
            conn.execute('set local role authenticated')
            conn.execute('update storage.objects set name = %s where name = %s', (name + '-moved', name))
            with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
                conn.execute("update storage.objects set bucket_id = 'instagram-uploads' where name = %s",
                             (name + '-moved',))


def test_work_bucket_refuses_html(releases):
    with psycopg.connect(releases['N+1'].dsn()) as conn:
        allowed, = conn.execute("select allowed_mime_types from storage.buckets where id = 'kalmex-work-private'").fetchone()
    assert allowed and 'text/html' not in allowed


@pytest.mark.needs_source('tools/release/migration_guard.py')
def test_the_contract_files_findings_are_exactly_these(cluster, monkeypatch):
    from tools.release import migration_guard as mg
    monkeypatch.setattr(mg.first_release, 'read', lambda *a, **k: {'migrations': {}})    # as after a production release
    files = [f for f in sorted(mg.MIGRATIONS.glob('*.sql')) if f.name < STORAGE_CONTRACT.name]
    name = 'g_' + uuid.uuid4().hex[:10]
    cluster.create_db(name)
    try:
        results = mg.check_sequence(cluster.dsn(name), files, [STORAGE_CONTRACT, *sorted(NEXT.glob('*.sql'))], log=lambda *a: None)
    finally:
        cluster.drop_db(name)
    by_name = {r.name: r for r in results}
    hook, storage = by_name['20261203120000_sign_in_one_count_contract.sql'], by_name[STORAGE_CONTRACT.name]
    assert hook.contract and hook.ok
    removed = sorted(p for p in hook.problems if p.startswith('removed function'))
    assert removed == ['removed function kalmex_private.sign_in_attempt_hook(event jsonb)',
                       'removed function public.kalmex_password_admit(p_proof uuid)',
                       'removed function public.kalmex_password_attempt(p_account text, p_release uuid)'], hook.problems
    assert all(p.startswith(('removed function', 'deleted or changed')) for p in hook.problems), hook.problems
    assert storage.contract and storage.ok
    rows = [p for p in storage.problems if p.startswith('deleted or changed')]
    assert len(rows) == 1 and sorted(set(storage.problems) - set(rows)) == sorted([
        'added restrictive policy security_public_upload_delete on existing storage.objects',
        'added restrictive policy security_public_upload_insert on existing storage.objects',
        'added restrictive policy security_public_upload_update on existing storage.objects']), storage.problems
