"""S18.376 pictures of a chat on the real rules: a migration-built database behind PostgREST and the storage stand-in,
every call made with a signed-in person's own token (never the service role): add, bind, listing, one, discard, add again,
a retry, a member of the business who is not the author, a person of another business, and the deletion of the chat and
of the business."""
from __future__ import annotations

import io
import uuid

import psycopg
import pytest
from PIL import Image

pytestmark = pytest.mark.isolation


def picture(color) -> bytes:
    out = io.BytesIO()
    Image.new('RGB', (40, 30), color).save(out, 'PNG')
    return out.getvalue()


@pytest.fixture(scope='module')
def world(app_stack):
    from services.supabase_client import ScopedClient
    s = app_stack
    owner, ws = s.owner_with_workspace('Pictures business')
    member = s.sign_up()
    other, other_ws = s.owner_with_workspace('Other pictures business')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')", (ws, member.user_id))

    def client(person, workspace):
        return ScopedClient(s.stack.url, s.stack.anon_key, person.token, workspace)

    def chat(person, workspace):
        r = s.call('POST', '/brain/v2/chats', person.token, workspace=workspace)
        assert r.status_code == 201, r.text
        return r.json()['conversation_id']

    return {'s': s, 'ws': ws, 'other_ws': other_ws, 'owner': owner, 'member': member, 'other': other,
            'client': client, 'chat': chat, 'chat_owner': chat(owner, ws), 'chat_member': chat(member, ws),
            'chat_other': chat(other, other_ws)}


def rows(w, where='', *args):
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        return c.execute("select id, conversation_id, deleted_at, request_ids from public.kalmex_conversation_sources "
                         "where mime like 'image/%%' " + where, args).fetchall()


def test_add_listing_one_bind_and_the_stored_bytes_of_the_persons_own_chat(world):
    from services import chat_pictures
    w = world
    c = w['client'](w['owner'], w['ws'])
    got = chat_pictures.add(c, w['ws'], w['chat_owner'], 'a.png', picture((200, 10, 10)))
    assert chat_pictures.add(c, w['ws'], w['chat_owner'], 'again.png', picture((200, 10, 10)))['id'] == got['id']
    request = str(uuid.uuid4())
    chat_pictures.bind(c, w['ws'], w['chat_owner'], request, [got['id']])
    row = chat_pictures.one(c, w['ws'], w['chat_owner'], got['id'])
    assert row and [r['id'] for r in chat_pictures.listing(c, w['ws'], w['chat_owner'])] == [got['id']]
    assert Image.open(io.BytesIO(chat_pictures.fetch(c, w['ws'], row))).size == (40, 30)
    assert chat_pictures.pictures_of(c, w['ws'], w['chat_owner'], [request])[request][0]['id'] == got['id']
    # a retry takes the pictures of the message it repeats
    retry = str(uuid.uuid4())
    chat_pictures.bind(c, w['ws'], w['chat_owner'], retry, [], origin_ref=request)
    assert chat_pictures.pictures_of(c, w['ws'], w['chat_owner'], [retry])[retry][0]['id'] == got['id']
    # a sent picture is never taken out
    assert chat_pictures.discard(c, w['ws'], w['chat_owner'], got['id']) is False


def test_the_same_picture_sent_twice_at_the_same_moment_is_one_picture_for_both(world, monkeypatch):
    """The second call looks before the first has written its row: it is given the first one's picture, not a failure; and
    when only the second fails to store it, the first one's picture stays."""
    from types import SimpleNamespace

    from services import chat_pictures
    w = world
    c, chat = w['client'](w['owner'], w['ws']), w['chat'](w['owner'], w['ws'])
    first = {}

    def between(data, run):
        def uuid4():                                            # asked for between the look and the insert
            monkeypatch.setattr(chat_pictures, 'uuid', uuid)
            first['got'] = run(data)
            return uuid.uuid4()
        monkeypatch.setattr(chat_pictures, 'uuid', SimpleNamespace(uuid4=uuid4))
        return chat_pictures.add(c, w['ws'], chat, 'second.png', data)
    data = picture((1, 2, 3))
    assert between(data, lambda d: chat_pictures.add(c, w['ws'], chat, 'first.png', d))['id'] == first['got']['id']
    assert len(rows(w, 'and conversation_id = %s', chat)) == 1

    # the first call's row is there and its file is not yet
    def begun(d):
        row = {'id': str(uuid.uuid4()), 'user_id': w['ws'], 'conversation_id': chat, 'name': 'first.png', 'mime': 'image/png', 'pages': [], 'error': '',
               'sha256': chat_pictures.source_validation.digest(chat_pictures.source_validation.chat_picture(d)[0]), 'status': chat_pictures.UNSTORED}
        c.table(chat_pictures.TABLE).insert(row).execute()
        return row

    def refused(*_):
        raise RuntimeError('storage')
    monkeypatch.setattr(chat_pictures, '_store', refused)
    with pytest.raises(chat_pictures.Refused):
        between(picture((4, 5, 6)), begun)
    assert [r[2] for r in rows(w, 'and id = %s', first['got']['id'])] == [None]
    # a row of its own that could not be stored is gone, as before
    with pytest.raises(chat_pictures.Refused):
        chat_pictures.add(c, w['ws'], chat, 'third.png', picture((7, 8, 9)))
    assert len(chat_pictures.listing(c, w['ws'], chat)) == 2


def test_an_unsent_upload_is_taken_out_through_the_recovery_action_and_can_be_added_again(world):
    from services import chat_pictures
    w = world
    for who, chat in ((w['owner'], w['chat_owner']), (w['member'], w['chat_member'])):      # a member too
        c = w['client'](who, w['ws'])
        data = picture((10, 200, 10) if who is w['owner'] else (10, 10, 200))
        first = chat_pictures.add(c, w['ws'], chat, 'b.png', data)
        assert chat_pictures.discard(c, w['ws'], chat, first['id']) is True
        assert chat_pictures.one(c, w['ws'], chat, first['id']) is None
        again = chat_pictures.add(c, w['ws'], chat, 'b.png', data)
        assert again['id'] != first['id'], 'a new row: the deleted one stays recoverable'
        assert [r['id'] for r in chat_pictures.listing(c, w['ws'], chat) if r['id'] == again['id']] == [again['id']]
    assert any(r[2] is not None for r in rows(w)), 'the deleted rows are kept, marked'


def test_a_member_who_is_not_the_author_reaches_nothing_of_the_authors_chat(world):
    from services import chat_pictures
    w = world
    mine = w['client'](w['owner'], w['ws'])
    held = chat_pictures.add(mine, w['ws'], w['chat_owner'], 'private.png', picture((9, 9, 9)))
    m = w['client'](w['member'], w['ws'])
    assert chat_pictures.one(m, w['ws'], w['chat_owner'], held['id']) is None
    assert chat_pictures.listing(m, w['ws'], w['chat_owner']) == []
    with pytest.raises(chat_pictures.Refused):
        chat_pictures.add(m, w['ws'], w['chat_owner'], 'x.png', picture((1, 2, 3)))
    with pytest.raises(chat_pictures.Refused):
        chat_pictures.bind(m, w['ws'], w['chat_owner'], str(uuid.uuid4()), [held['id']])
    s = w['s']
    for method, path in (('GET', ''), ('GET', f"/{held['id']}"), ('DELETE', f"/{held['id']}")):
        r = s.call(method, f"/brain/v2/chats/{w['chat_owner']}/pictures{path}", w['member'].token, workspace=w['ws'])
        assert r.status_code in (403, 404), (method, path, r.status_code, r.text)
    r = s.call('POST', f"/brain/v2/chats/{w['chat_owner']}/pictures?name=x.png", w['member'].token, workspace=w['ws'],
               content=picture((1, 2, 3)), headers={'content-type': 'image/png'})
    assert r.status_code in (403, 404), r.text


def test_a_person_of_another_business_reaches_nothing_and_binds_nothing(world):
    from services import chat_pictures
    w = world
    mine = w['client'](w['owner'], w['ws'])
    held = chat_pictures.add(mine, w['ws'], w['chat_owner'], 'private2.png', picture((8, 8, 80)))
    for ws in (w['ws'], w['other_ws']):             # the other business's token, naming either business
        o = w['client'](w['other'], ws)
        assert chat_pictures.one(o, w['ws'], w['chat_owner'], held['id']) is None
        assert chat_pictures.listing(o, w['ws'], w['chat_owner']) == []
        with pytest.raises(chat_pictures.Refused):
            chat_pictures.add(o, w['ws'], w['chat_owner'], 'x.png', picture((3, 2, 1)))
        with pytest.raises(chat_pictures.Refused):
            chat_pictures.bind(o, w['other_ws'], w['chat_other'], str(uuid.uuid4()), [held['id']])
    r = w['s'].call('GET', f"/brain/v2/chats/{w['chat_owner']}/pictures/{held['id']}", w['other'].token, workspace=w['other_ws'])
    assert r.status_code in (403, 404)
    with pytest.raises(Exception):                   # the stored bytes: the storage rules refuse the other business's token
        other = w['client'](w['other'], w['other_ws'])
        other.storage.from_('kalmex-work-private').download(f"sources/{w['ws']}/{'0' * 64}")


def test_deleting_a_chat_and_a_business_removes_their_pictures(world):
    from services import chat_pictures
    w = world
    c = w['client'](w['owner'], w['ws'])
    chat = w['chat'](w['owner'], w['ws'])
    added = chat_pictures.add(c, w['ws'], chat, 'gone.png', picture((70, 70, 7)))
    assert rows(w, 'and conversation_id = %s', chat)
    trashed = w['s'].call('DELETE', f'/chats/{chat}', w['owner'].token, workspace=w['ws'])        # trash first, erase from there
    assert trashed.status_code == 200, trashed.text
    r = w['s'].call('DELETE', f'/chats/{chat}/erase', w['owner'].token, workspace=w['ws'])
    assert r.status_code == 200, r.text
    assert rows(w, 'and conversation_id = %s', chat) == [], r.text
    # a business: a trusted deletion of the business removes every row of it (the foreign keys cascade)
    chat_pictures.add(w['client'](w['other'], w['other_ws']), w['other_ws'], w['chat_other'], 'o.png', picture((5, 50, 5)))
    assert rows(w, 'and conversation_id = %s', w['chat_other'])
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as db:
        db.execute('delete from public.workspaces where id = %s', (w['other_ws'],))
    assert rows(w, 'and conversation_id = %s', w['chat_other']) == []
