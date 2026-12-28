"""The files of a person's chat, tried by a colleague of the same business with the colleague's own token.

A stored file is reached by the people whose own chats hold it, and changed or deleted by a person only while nobody
else's chat holds the same file. The text read from an attachment is its author's, also when the chat is shared.
"""
from __future__ import annotations

import hashlib
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import psycopg
import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from services import chat_pictures  # noqa: E402

pytestmark = pytest.mark.isolation
BUCKET = 'kalmex-work-private'


def picture(color) -> bytes:
    out = io.BytesIO()
    Image.new('RGB', (40, 30), color).save(out, 'PNG')
    return out.getvalue()


@pytest.fixture(scope='module')
def world(app_stack):
    from services.supabase_client import ScopedClient
    s = app_stack
    owner, ws = s.owner_with_workspace('Files business')
    member = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')", (ws, member.user_id))

    def chat(person):
        r = s.call('POST', '/brain/v2/chats', person.token, workspace=ws)
        assert r.status_code == 201, r.text
        return r.json()['conversation_id']

    def client(person):
        return ScopedClient(s.stack.url, s.stack.anon_key, person.token, ws)

    def files(method, path, person, **kw):
        return httpx.request(method, f'{s.stack.url}/storage/v1/object/{path}', timeout=30, **kw, headers={
            'apikey': s.stack.anon_key, 'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws,
            **({'x-upsert': 'true', 'content-type': 'image/png'} if 'content' in kw else {})})
    return {'s': s, 'ws': ws, 'owner': owner, 'member': member, 'chat': chat, 'client': client, 'files': files}


def path_of(w, client, chat, row) -> str:
    return f"sources/{w['ws']}/{chat_pictures.one(client, w['ws'], chat, row['id'])['sha256']}"


@pytest.mark.parametrize('attacker,color', [('member', (1, 1, 1)), ('owner', (2, 2, 2))])
def test_a_colleague_cannot_read_list_overwrite_move_or_delete_a_file_of_a_private_chat(world, attacker, color):
    w = world
    author, colleague = (w['owner'], w['member']) if attacker == 'member' else (w['member'], w['owner'])
    mine, chat = w['client'](author), w['chat'](author)
    path = path_of(w, mine, chat, chat_pictures.add(mine, w['ws'], chat, 'private.png', picture(color)))
    folder, name = path.rsplit('/', 1)
    stored = w['files']('GET', f'{BUCKET}/{path}', author).content
    assert stored
    assert w['files']('GET', f'{BUCKET}/{path}', colleague).status_code >= 400
    listed = w['files']('POST', f'list/{BUCKET}', colleague, json={'prefix': folder, 'limit': 100}).json()
    assert name not in [f['name'] for f in listed]
    assert w['files']('POST', f'{BUCKET}/{path}', colleague, content=b'changed').status_code >= 400
    assert w['files']('POST', f'{BUCKET}/{folder}/{"0" * 64}', colleague, content=b'planted').status_code >= 400
    assert w['files']('POST', 'move', colleague, json={'bucketId': BUCKET, 'sourceKey': path,
                                                      'destinationKey': f"email-images/{w['ws']}/x.png"}).status_code >= 400
    assert w['files']('DELETE', BUCKET, colleague, json={'prefixes': [path]}).json() == []
    assert w['files']('GET', f'{BUCKET}/{path}', author).content == stored


def test_an_erased_file_is_named_nowhere_a_colleague_can_read_and_is_not_reached_by_its_name(world):
    """Who knows the name of a stored file (its hash) can claim it with a row of their own chat, so the name stays secret:
    also between the erase of a chat and the removal of its files."""
    w = world
    s, ws, owner, member = w['s'], w['ws'], w['owner'], w['member']
    mine, chat = w['client'](owner), w['chat'](owner)
    path = path_of(w, mine, chat, chat_pictures.add(mine, ws, chat, 'secret.txt', b'What only the owner may read'))
    sha = path.rsplit('/', 1)[1]
    seen = [named_in(w, member, sha)]
    assert s.call('DELETE', f'/chats/{chat}', owner.token, workspace=ws).status_code == 200
    seen.append(named_in(w, member, sha))
    assert s.call('DELETE', f'/chats/{chat}/erase', owner.token, workspace=ws).status_code == 200
    with psycopg.connect(s.stack.dsn()) as c:
        assert c.execute('select 1 from public.kalmex_chat_blob_cleanup where path = %s', (path,)).fetchone(), 'the file still waits'
    seen.append(named_in(w, member, sha))
    assert seen == [[], [], []]
    # the queue itself, for anybody signed in: no path at all
    for person in (owner, member):
        r = httpx.get(f'{s.stack.url}/rest/v1/kalmex_chat_blob_cleanup?select=path', headers={
            'apikey': s.stack.anon_key, 'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws})
        assert r.status_code in (401, 403) or r.json() == [], r.text
    # the clean-up still finds and removes the file, with the server's key
    from services import chat_memory
    from services.supabase_client import service_scope
    with service_scope('job:chat_memory'):
        assert chat_memory.cleanup_blobs(user_id=ws) == 1
    with psycopg.connect(s.stack.dsn()) as c:
        assert not c.execute('select 1 from storage.objects where name = %s', (path,)).fetchone()


def test_the_card_of_a_mail_does_not_name_the_stored_file(world):
    """The card stands in the chat, and a shared chat is read by colleagues: it knows its files, but not where they lie."""
    from services.connectors import mail_records
    w = world
    client, chat = w['client'](w['owner']), w['chat'](w['owner'])
    row = chat_pictures.add(client, w['ws'], chat, 'offer.txt', b'The offer')
    ctx = SimpleNamespace(client=client, workspace_id=w['ws'], conversation_id=chat, person_id=w['owner'].user_id)
    files, parts = mail_records.attachments(ctx, [row['id']])
    assert parts[0][2] == b'The offer' and files[0]['name'] == 'offer.txt'
    assert path_of(w, client, chat, row).rsplit('/', 1)[1] not in json.dumps(files)
    assert mail_records.attachments(ctx, files)[0] == files          # the same files are still known to be the same


def named_in(w, person, text) -> list[str]:
    """The tables and views in which this person, with their own token, can read `text` in any column they may read."""
    found = []
    with psycopg.connect(w['s'].stack.dsn()) as c:
        columns = c.execute("""
            select n.nspname || '.' || quote_ident(k.relname), array_agg(quote_ident(a.attname)) from pg_class k
            join pg_namespace n on n.oid = k.relnamespace join pg_attribute a on a.attrelid = k.oid and a.attnum > 0 and not a.attisdropped
            where n.nspname in ('public', 'storage', 'kalmex_private') and k.relkind in ('r', 'p', 'v', 'm')
              and has_schema_privilege('authenticated', n.oid, 'usage') and has_column_privilege('authenticated', k.oid, a.attnum, 'select')
            group by 1""").fetchall()
        assert len(columns) > 60
        c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(person.claims),))
        c.execute("select set_config('request.headers', %s, true)", (json.dumps({'x-kalmex-workspace': w['ws']}),))
        c.execute('set local role authenticated')
        for table, names in sorted(columns):
            if c.execute(f"select 1 from {table} where concat_ws(' ', {', '.join(n + '::text' for n in names)}) like %s limit 1",
                         (f'%{text}%',)).fetchone():
                found.append(table)
        c.rollback()
    return found


def test_the_same_file_in_two_peoples_chats_serves_both_and_neither_can_take_it_from_the_other(world):
    w, data = world, picture((3, 3, 3))
    held = []
    for person in (w['owner'], w['member']):
        client, chat = w['client'](person), w['chat'](person)
        row = chat_pictures.add(client, w['ws'], chat, 'same.png', data)
        assert chat_pictures.one(client, w['ws'], chat, row['id'])['status'] == 'ready'
        held.append((person, client, chat, row))
    path = path_of(w, held[0][1], held[0][2], held[0][3])
    for person, client, chat, row in held:
        assert w['files']('POST', f'{BUCKET}/{path}', person, content=b'changed').status_code >= 400
        assert w['files']('DELETE', BUCKET, person, json={'prefixes': [path]}).json() == []
        assert chat_pictures.fetch(client, w['ws'], chat_pictures.one(client, w['ws'], chat, row['id']))      # its own bytes still


def test_a_file_only_its_person_holds_stays_theirs_to_change_and_delete(world):
    w, data = world, picture((4, 4, 4))
    client, chat = w['client'](w['member']), w['chat'](w['member'])
    path = path_of(w, client, chat, chat_pictures.add(client, w['ws'], chat, 'mine.png', data))
    assert chat_pictures.add(client, w['ws'], w['chat'](w['member']), 'again.png', data)      # the same file in a second chat
    assert w['files']('POST', f'{BUCKET}/{path}', w['member'], content=data).status_code == 200
    assert len(w['files']('DELETE', BUCKET, w['member'], json={'prefixes': [path]}).json()) == 1


def test_the_other_folders_of_the_bucket_keep_their_rule(world):
    w = world
    path = f"{BUCKET}/email-images/{w['ws']}/{hashlib.sha256(b'x').hexdigest()}.png"
    assert w['files']('POST', path, w['owner'], content=b'mail picture').status_code == 200
    assert w['files']('GET', path, w['member']).content == b'mail picture'


def test_the_text_of_an_attachment_in_a_shared_chat_is_its_authors(world):
    w = world
    s, ws = w['s'], w['ws']
    chat, client = w['chat'](w['member']), w['client'](w['member'])
    row = chat_pictures.add(client, ws, chat, 'terms.txt', b'The private terms of the deal')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('update public.kalmex_chat_directory set shared_at = now() where id = %s', (chat,))

    def text(person):
        return w['client'](person).table('kalmex_conversation_sources').select('id,pages').eq('id', row['id']).execute().data
    assert 'private terms' in str(text(w['member']))
    assert text(w['owner']) == []
    # deleted: an owner finds it by name in the list of deleted files, still without its text
    client.rpc('kalmex_recover_document', {'p_user': ws, 'p_document': row['id'], 'p_restore': False}).execute()
    assert text(w['owner']) == []
    listed = s.call('GET', '/recovery/items', w['owner'].token, ws).json()['documents']
    assert [(d['id'], sorted(d)) for d in listed if d['id'] == row['id']] == [(row['id'], ['deleted_at', 'id', 'name'])]
