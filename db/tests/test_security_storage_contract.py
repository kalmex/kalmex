"""The bounds of the stored files: every store has a size limit and a list of types, no business reaches another's
folder, and every path Kalmex itself uses works inside them. On a scratch stack with its own storage stand-in."""
from __future__ import annotations

import asyncio
import base64
import json
import uuid

import httpx
import psycopg
import pytest

HTTP = httpx.Client(timeout=30)


@pytest.fixture(scope='module')
def stack(cluster, app_stack):
    """The gateway (auth stand-in and storage) on a database of its own."""
    from db import migrate
    from db.smoke.stack import Stack, postgrest_bin
    name = 'storage_' + uuid.uuid4().hex[:6]
    cluster.create_db(name)
    made = Stack(cluster.port, name)
    try:
        migrate.apply_release(cluster.dsn(name), shim=True, log=lambda *_: None)
        made.start_postgrest(postgrest_bin())          # the chat clean-up reads its queue through the REST API
        made.start_gateway()
        yield made
    finally:
        made.stop()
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


def test_every_kalmex_storage_path_works(stack, monkeypatch):
    from services import supabase_client
    from services.background.schedules import chat_memory
    from services.storage_bucket import BUCKET
    service = supabase_client.ScopedClient(stack.url, stack.service_key)
    token, ws, claims = member(stack)
    # a file attached to a chat, of the largest size the chat takes, with the person's own token (services/chat_pictures.py)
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
    # the chat file clean-up (services/chat_memory.py) removes a business's own file
    with psycopg.connect(stack.dsn(), autocommit=True) as c:
        c.execute('insert into public.kalmex_chat_blob_cleanup (path, user_id) values (%s, %s)', (f'sources/{ws}/s1', ws))
    with supabase_client.using_database(service):
        assert asyncio.run(chat_memory(ws)) == {'files_cleaned': 1}


def test_every_store_has_limits(stack):
    with psycopg.connect(stack.dsn()) as c:
        rows = c.execute('select id, file_size_limit, allowed_mime_types from storage.buckets').fetchall()
        added = c.execute("select conname from pg_constraint where conrelid = 'storage.buckets'::regclass "
                          "and contype = 'c'").fetchall()
    assert [b for b, _, _ in rows] == ['kalmex-work-private']
    assert all(size and 0 < size <= 52428800 and mimes and '*/*' not in mimes for _, size, mimes in rows), rows
    assert added == []          # no check on the platform's table: the migration role cannot add one


def test_a_wrong_type_a_file_too_large_and_an_outsider_are_refused(stack):
    owner, ws, _ = member(stack)
    outsider, other, _ = member(stack)
    bucket, folder = 'kalmex-work-private', f'email-images/{ws}'
    with psycopg.connect(stack.dsn(), autocommit=True) as c:
        mimes, original = c.execute('select allowed_mime_types, file_size_limit from storage.buckets where id = %s', (bucket,)).fetchone()
        c.execute('update storage.buckets set file_size_limit = 8 where id = %s', (bucket,))

        def post(token, mime, data, workspace=ws):
            url = f'{stack.url}/storage/v1/object/{bucket}/{folder}/{uuid.uuid4().hex[:8]}'
            return HTTP.post(url, headers={'apikey': stack.anon_key, 'Authorization': 'Bearer ' + token,
                                           'X-Kalmex-Workspace': workspace, 'Content-Type': mime}, content=data)
        assert post(outsider, mimes[0], b'x', other).json().get('error') == 'Unauthorized'      # another business's folder
        assert post(owner, 'application/x-forbidden', b'x').json().get('error') == 'wrong_type'
        assert post(owner, mimes[0], b'x' * 9).json().get('error') == 'too_large'
        assert post(owner, mimes[0], b'x').status_code == 200
        c.execute('update storage.buckets set file_size_limit = %s where id = %s', (original, bucket))


def test_a_file_cannot_be_moved_into_another_store_or_business(stack):
    _, ws, claims = member(stack)
    _, other, _ = member(stack)
    with psycopg.connect(stack.dsn(), autocommit=True) as conn, conn.transaction(force_rollback=True):
        conn.execute("insert into storage.buckets(id, name) values ('planted', 'planted')")
        name = f'email-images/{ws}/{uuid.uuid4()}.png'
        conn.execute("insert into storage.objects(bucket_id, name) values ('kalmex-work-private', %s)", (name,))
        conn.execute('set local role authenticated')
        conn.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(claims),))
        assert conn.execute('update storage.objects set name = %s where name = %s', (name + '-moved', name)).rowcount == 1
        for change in ("bucket_id = 'planted'", f"name = 'email-images/{other}/taken.png'"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
                conn.execute(f'update storage.objects set {change} where name = %s', (name + '-moved',))


def test_work_bucket_refuses_html(stack):
    with psycopg.connect(stack.dsn()) as conn:
        allowed, = conn.execute("select allowed_mime_types from storage.buckets where id = 'kalmex-work-private'").fetchone()
    assert allowed and 'text/html' not in allowed
