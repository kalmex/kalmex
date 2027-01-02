"""Who may read which chat: the reads give exactly the rows the rule allows, row by row.

The rule is written once more here (ALLOWED), as a plain read of the tables by the database's owner: a person reads the
chats they wrote and the shared ones, the server every chat, nobody a chat in the trash. Both run for every reader: the
owner, the admin, the member, the server, an outsider and the owner of an empty business.

    P1  one page: every scope, page size and offset (a page past the end too), all columns, in the same order
    P2  one chat by its id: every chat of the business and a chat of another business
    P3  the sets the row rules ask for (readable_chats, own_chats, chats_readable_by)
    P4  the page is cut in the database: the function itself gives no row more than the page
    P5  the screens' own functions: list_threads over several pages, thread, resume
    P6  an outsider and nobody are refused
"""
from __future__ import annotations

import uuid

import psycopg
import pytest

from db.tests.test_request_record import as_person, begin, db, new_chat, team  # noqa: F401
from db.tests.test_registry_results_chats_rights import client_of

ALLOWED = """select d.* from public.kalmex_chat_directory d where d.user_id = %(ws)s
              and (%(reader)s::uuid is null or d.author_id = %(reader)s or d.shared_at is not null)
              and not exists (select 1 from public.kalmex_chat_trash t where t.user_id = d.user_id and t.chat_id = d.id)"""
PAGE = ALLOWED + """ and d.kind = 'shared' {}
              order by d.last_message_at desc, d.id limit %(limit)s offset %(offset)s"""
SCOPES = {'all': '', 'mine': 'and d.author_id = %(me)s', 'shared': 'and d.shared_at is not null and d.author_id <> %(me)s'}
PAGES = [(21, 0), (1, 0), (3, 2), (5, 11), (21, 40), (21, 500)]


@pytest.fixture(scope='module')
def many(team):
    """A business whose chats differ in everything the rule, the filter and the order look at."""
    t = team
    s, ws = t['s'], t['ws']
    people = (t['owner'], t['admin'], t['member'])
    chats = {}
    for p in people:
        for what in ('private', 'shared', 'trash', 'shared trash', 'way', 'tie', 'old kind'):
            chats[(p.user_id, what)] = new_chat(s, p, ws)
        for n in range(6):
            chats[(p.user_id, f'more {n}')] = new_chat(s, p, ws)
    foreign = new_chat(s, t['other'], t['other_ws'])
    empty = s.new_workspace(t['other'], 'Empty business')
    with db(s) as c:
        for n, ((who, what), cid) in enumerate(chats.items()):
            c.execute("update public.kalmex_chat_directory set title = %s, title_custom = true, "
                      "last_message_at = now() - make_interval(mins => %s) where id = %s",
                      (f'{what} cake {n}' if n % 3 else f'{what} {n}', 7 if what == 'tie' else n, cid))
            if 'shared' in what:
                c.execute('update public.kalmex_chat_directory set shared_at = now(), shared_by = %s where id = %s', (who, cid))
            if what == 'old kind':
                c.execute("update public.kalmex_chat_directory set kind = 'historical' where id = %s", (cid,))
            if 'trash' in what:
                c.execute('insert into public.kalmex_chat_trash (user_id, chat_id, author_id, trashed_by) '
                          'values (%s, %s, %s, %s)', (ws, cid, who, who))
        for p in people:        # a request the model is still answering
            begin(c, p, ws, chats[(p.user_id, 'way')])
    yield {**t, 'chats': chats, 'foreign': foreign, 'empty': empty, 'people': people}
    with db(s) as c:
        c.execute('delete from public.kalmex_chat_trash where user_id = %s', (ws,))


def readers(m):
    return [('owner', m['owner'], m['ws']), ('admin', m['admin'], m['ws']), ('member', m['member'], m['ws']),
            ('server', None, m['ws']), ('empty business', m['other'], m['empty'])]


def rows_of(c, person, ws, query, args):
    """What this reader gets: a person with their own rights, or the server with no person at all."""
    if person is None:
        with c.transaction():
            c.execute('set local role service_role')
            c.execute("select set_config('request.jwt.claims', '{\"role\": \"service_role\"}', true)")
            return c.execute(query, args).fetchall()
    with as_person(c, person, ws):
        return c.execute(query, args).fetchall()


def allowed(c, person, query, args):
    """What the rule gives this reader (the server when no person is named), read from the tables by their owner."""
    return c.execute(query, {**args, 'reader': person.user_id if person else None}).fetchall()


def test_p1_every_page_is_the_page_the_rule_gives(many):
    m, compared, shown = many, 0, {}
    with db(m['s']) as c:
        for name, person, ws in readers(m):
            me = (person or m['owner']).user_id
            for scope, narrowed in SCOPES.items():
                for limit, offset in PAGES:
                    args = {'ws': ws, 'me': me, 'limit': limit, 'offset': offset, 'scope': scope}
                    want = allowed(c, person, PAGE.format(narrowed), args)
                    new = rows_of(c, person, ws, 'select * from public.kalmex_chat_page(%(ws)s, %(scope)s, %(me)s, '
                                                 '%(limit)s, %(offset)s)', args)
                    assert new == want, (name, scope, limit, offset)
                    compared += 1
                    shown[(name, scope)] = max(shown.get((name, scope), 0), len(want))
    print(f'\n[chat page] {compared} pages equal; most rows of one page: {shown}')
    # the comparison compared something: each person sees their own and the shared ones, the server all that is listed
    each = len([k for k in many['chats'] if k[0] == m['owner'].user_id and k[1] not in ('trash', 'shared trash', 'old kind')])
    assert shown[('member', 'mine')] == each + 1 and shown[('member', 'shared')] == 2     # team made one more chat each
    assert shown[('admin', 'all')] == each + 2 and shown[('server', 'all')] == 21 and shown[('empty business', 'all')] == 0


def test_p2_every_chat_by_its_id_is_the_row_the_rule_gives(many):
    m, found = many, {}
    with db(m['s']) as c:
        for name, person, ws in readers(m):
            for cid in [*m['chats'].values(), m['foreign'], str(uuid.uuid4())]:
                want = allowed(c, person, ALLOWED + ' and d.id = %(chat)s', {'ws': ws, 'chat': cid})
                assert rows_of(c, person, ws, 'select * from public.kalmex_chat_read(%s, %s)', (ws, cid)) == want, (name, cid)
                found[name] = found.get(name, 0) + len(want)
    # of 39 chats: 11 own (two in the trash) and one shared by each of the two others; the server every one not in the trash
    assert found == {'owner': 13, 'admin': 13, 'member': 13, 'server': 33, 'empty business': 0}, found


def test_p4_the_database_sends_the_page_and_nothing_more(many):
    m = many
    with db(m['s']) as c, as_person(c, m['owner'], m['ws']):
        def page(limit, offset):
            return c.execute('select id from public.kalmex_chat_page(%s, %s, null, %s, %s)', (m['ws'], 'all', limit, offset)).fetchall()
        every = page(101, 0)
        assert len(every) > 12
        assert page(5, 0) == every[:5] and page(5, 5) == every[5:10] and len(page(1, 3)) == 1
        assert len(page(None, None)) == 1 and page(0, -4) == every[:1]
    from services import chat_history
    seen = []
    real = client_of(m, m['owner'])

    class Counting:
        def rpc(self, name, params):
            seen.append((name, params['p_limit'], len(real.rpc(name, params).execute().data)))
            return real.rpc(name, params)

        def table(self, name):
            return real.table(name)

    got = chat_history.list_threads(Counting(), m['ws'], m['owner'].user_id, limit=5)
    assert len(got['threads']) == 5 and got['next_offset'] == 5
    assert seen == [('kalmex_chat_page', 6, 6)], seen            # one read, the page and the row that says there is more


def test_p5_the_screens_read_the_same_chats(many):
    m = many
    from services import chat_history
    with db(m['s']) as c:
        for person in m['people']:
            client = client_of(m, person)
            args = {'ws': m['ws'], 'me': person.user_id, 'limit': 100, 'offset': 0}
            for scope, narrowed in SCOPES.items():
                want = [str(r[0]) for r in allowed(c, person, PAGE.format(narrowed).replace('d.*', 'd.id'), args)]
                new, offset = [], 0
                while offset is not None and len(new) <= len(want):
                    got = chat_history.list_threads(client, m['ws'], person.user_id, scope=scope, offset=offset, limit=4)
                    new, offset = new + [t['id'] for t in got['threads']], got['next_offset']
                assert new == want, scope
            # opening the chat: the newest own one, its head and its page as the two routes give them
            newest = allowed(c, person, PAGE.format(SCOPES['mine']), {**args, 'limit': 1})[0]
            opened = chat_history.resume(client, m['ws'], person.user_id)
            head = chat_history.thread(client, m['ws'], person.user_id, opened['thread']['id'])
            assert opened['thread'] == {k: head[k] for k in opened['thread']}
            compact = chat_history.resume(client, m['ws'], person.user_id, compact=True)['thread']      # the one the screen reads
            assert compact == chat_history.thread(client, m['ws'], person.user_id, compact['id'], compact=True)
            assert opened['page'] == chat_history.messages_page(client, m['ws'], person.user_id, opened['thread']['id'])
            assert opened['thread']['id'] in {str(v) for v in newest}
            for what in ('trash', 'shared trash'):
                with pytest.raises(chat_history.NotFound):
                    chat_history.thread(client, m['ws'], person.user_id, m['chats'][(person.user_id, what)])
    nobody = client_of({**m, 'ws': m['empty']}, m['other'])
    assert chat_history.resume(nobody, m['empty'], m['other'].user_id) == {'thread': None}
    assert chat_history.list_threads(nobody, m['empty'], m['other'].user_id)['threads'] == []


def test_p6_an_outsider_is_refused(many):
    m = many
    calls = ("select * from public.kalmex_chat_page(%(ws)s, 'all', null, 5, 0)",
             'select * from public.kalmex_chat_read(%(ws)s, %(chat)s)')
    args = {'ws': m['ws'], 'chat': m['chats'][(m['owner'].user_id, 'shared')]}
    with db(m['s']) as c:
        for query in calls:
            for named in (m['ws'], m['other_ws'], None):
                with pytest.raises(psycopg.errors.InsufficientPrivilege, match='workspace access denied'):
                    rows_of(c, m['other'], named, query, args)
        for fn in ('kalmex_private.chats_readable(uuid,uuid,boolean)', 'kalmex_private.kalmex_chat_page(uuid,text,uuid,integer,integer)',
                   'kalmex_private.kalmex_chat_read(uuid,uuid)'):
            for role in ('anon', 'authenticated', 'service_role'):
                assert c.execute('select has_function_privilege(%s, %s, %s)', (role, fn, 'execute')).fetchone() == (False,), (role, fn)
        for fn in ('public.kalmex_chat_page(uuid,text,uuid,integer,integer)', 'public.kalmex_chat_read(uuid,uuid)'):
            assert c.execute("select has_function_privilege('anon', %s, 'execute')", (fn,)).fetchone() == (False,), fn
        with pytest.raises(psycopg.errors.InvalidParameterValue), as_person(c, m['owner'], m['ws']):
            c.execute("select * from public.kalmex_chat_page(%s, 'everyone', null, 5, 0)", (m['ws'],))


def test_p7_naming_another_person_gives_none_of_their_private_chats(many):
    """p_person only narrows: whoever it names, a person gets no chat the rule does not give them."""
    m = many
    with db(m['s']) as c:
        for person in m['people']:
            mine = {r[0] for r in allowed(c, person, ALLOWED.replace('d.*', 'd.id'), {'ws': m['ws']})}
            for other in m['people']:
                for scope in SCOPES:
                    got = {r[0] for r in rows_of(c, person, m['ws'], 'select id from public.kalmex_chat_page(%s, %s, %s, 101, 0)',
                                                 (m['ws'], scope, other.user_id))}
                    assert got <= mine, (person.user_id, other.user_id, scope)
