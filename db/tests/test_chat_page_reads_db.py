"""S18.317 - CHAT-LIST-SPEED (level A, who may read which chat): the new reads give the old answers, row by row.

The old read is the one it replaces: kalmex_chat_list(p_user), filtered, sorted and cut by its caller exactly as
services/chat_history.py did it until this task. The old row-rule sets are the bodies of the migration that wrote them
(20261128210800), made again under another name. Both run for every reader: the owner, the admin, the member, the server, an outsider
and the owner of an empty business.

    P1  one page: every scope, page size and offset (a page past the end too), all columns, in the same order
    P2  one chat by its id: every chat of the business and a chat of another business
    P3  the sets the row rules ask for (readable_chats, own_chats, chats_readable_by)
    P4  the page is cut in the database: the function itself gives no row more than the page
    P5  the screens' own functions: list_threads, a search word over several pages, thread, resume
    P6  an outsider and nobody are refused as before
"""
from __future__ import annotations

import re
import uuid
from pathlib import Path

import psycopg
import pytest

from db.tests.test_request_record import as_person, begin, db, new_chat, team  # noqa: F401
from db.tests.test_registry_results_chats_rights import bare, client_of, look

ROOT = Path(__file__).resolve().parents[2]
SETS = '20261128210800_chat_trash_access.sql'
NEW_SETS = '20261212120200_chat_access_sets.sql'
OLD_PAGE = """select d.* from public.kalmex_chat_list(%(ws)s) d where d.user_id = %(ws)s and d.kind = 'shared' {}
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


def test_p1_every_page_is_the_old_page(many):
    m, compared, shown = many, 0, {}
    with db(m['s']) as c:
        for name, person, ws in readers(m):
            me = (person or m['owner']).user_id
            for scope, narrowed in SCOPES.items():
                for limit, offset in PAGES:
                    args = {'ws': ws, 'me': me, 'limit': limit, 'offset': offset, 'scope': scope}
                    old = rows_of(c, person, ws, OLD_PAGE.format(narrowed), args)
                    new = rows_of(c, person, ws, 'select * from public.kalmex_chat_page(%(ws)s, %(scope)s, %(me)s, '
                                                 '%(limit)s, %(offset)s)', args)
                    assert new == old, (name, scope, limit, offset)
                    compared += 1
                    shown[(name, scope)] = max(shown.get((name, scope), 0), len(old))
    print(f'\n[chat page] {compared} pages equal; most rows of one page: {shown}')
    # the comparison compared something: each person sees their own and the shared ones, the server all that is listed
    each = len([k for k in many['chats'] if k[0] == m['owner'].user_id and k[1] not in ('trash', 'shared trash', 'old kind')])
    assert shown[('member', 'mine')] == each + 1 and shown[('member', 'shared')] == 2     # team made one more chat each
    assert shown[('admin', 'all')] == each + 2 and shown[('server', 'all')] == 21 and shown[('empty business', 'all')] == 0


def test_p2_every_chat_by_its_id_is_the_old_row(many):
    m, found = many, {}
    with db(m['s']) as c:
        for name, person, ws in readers(m):
            for cid in [*m['chats'].values(), m['foreign'], str(uuid.uuid4())]:
                old = rows_of(c, person, ws, 'select * from public.kalmex_chat_list(%s) where user_id = %s and id = %s',
                              (ws, ws, cid))
                assert rows_of(c, person, ws, 'select * from public.kalmex_chat_read(%s, %s)', (ws, cid)) == old, (name, cid)
                found[name] = found.get(name, 0) + len(old)
    # of 39 chats: 11 own (two in the trash) and one shared by each of the two others; the server every one not in the trash
    assert found == {'owner': 13, 'admin': 13, 'member': 13, 'server': 33, 'empty business': 0}, found


def _bodies(name: str) -> dict[str, str]:
    path = next(p for d in ('review', 'migrations') for p in (ROOT / 'supabase' / d).glob(name))
    text = path.read_text(encoding='utf-8')
    return {fn: re.search(r'create or replace function kalmex_private\.' + fn + r'\(.*?\$\$.*?\$\$;', text, re.S).group(0)
            for fn in ('readable_chats', 'own_chats', 'chats_readable_by')}


@pytest.mark.needs_source('supabase/migrations/20261128210600_chat_final_erase.sql')
def test_p3_the_sets_of_the_row_rules_are_the_old_sets(many):
    """Both bodies from their files, so the answer does not depend on whether the new one is applied yet."""
    m = many
    old, new = _bodies(SETS), _bodies(NEW_SETS)
    assert all(old[fn] != new[fn] for fn in old)
    with psycopg.connect(m['s'].stack.dsn()) as c:          # one transaction, taken back at the end
        for label, bodies in (('old', old), ('new', new)):
            for fn, body in bodies.items():
                c.execute(body.replace(f'kalmex_private.{fn}(', f'kalmex_private.{label}_{fn}(', 1))
                c.execute(f'grant execute on function kalmex_private.{label}_{fn} to authenticated, service_role')
        sizes = {}
        for name, person, ws in readers(m) + [('no business named', m['other'], None), ('outsider', m['other'], m['ws'])]:
            for fn in old:
                args = (ws, (person or m['owner']).user_id) if fn == 'chats_readable_by' else ()
                query = 'select x from kalmex_private.{}_' + fn + ('(%s, %s) x' if args else '() x') + ' order by x'
                was, now = (rows_of(c, person, ws, query.format(label), args) for label in ('old', 'new'))
                assert now == was, (name, fn)
                sizes[(name, fn)] = len(was)
        c.rollback()
    print(f'\n[chat sets] {sizes}')
    assert sizes[('member', 'readable_chats')] == 14 and sizes[('member', 'own_chats')] == 12      # the old kind too
    assert sizes[('server', 'readable_chats')] == 0 and sizes[('outsider', 'readable_chats')] == 0
    assert sizes[('no business named', 'readable_chats')] >= 1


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


def test_p5_the_screens_read_the_same_chats(many, monkeypatch):
    m = many
    from services import chat_history
    from services.registry import reads
    with db(m['s']) as c:
        for person in m['people']:
            client = client_of(m, person)
            args = {'ws': m['ws'], 'me': person.user_id, 'limit': 100, 'offset': 0}
            for scope, narrowed in SCOPES.items():
                old = [str(r[0]) for r in rows_of(c, person, m['ws'], OLD_PAGE.format(narrowed).replace('d.*', 'd.id'), args)]
                new, offset = [], 0
                while offset is not None and len(new) <= len(old):
                    got = chat_history.list_threads(client, m['ws'], person.user_id, scope=scope, offset=offset, limit=4)
                    new, offset = new + [t['id'] for t in got['threads']], got['next_offset']
                assert new == old, scope
            # a search word, read over several pages
            monkeypatch.setattr(reads, 'PAGE_ROWS', 4)
            titles = [r[0] for r in rows_of(c, person, m['ws'], OLD_PAGE.format("and d.title ilike '%%cake%%'")
                                            .replace('d.*', 'd.title'), args)]
            words = look(m, person, {'item': 'chats.chats', 'op': 'list', 'filter': {'words': 'cake'}})
            assert titles and words['count'] == len(titles) and [r['title'] for r in words['rows']] == titles[:len(words['rows'])]
            # opening the chat: the newest own one, its head and its page as the two routes give them
            newest = rows_of(c, person, m['ws'], OLD_PAGE.format(SCOPES['mine']), {**args, 'limit': 1})[0]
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
    assert bare(look({**m, 'ws': m['empty']}, m['other'], {'item': 'chats.chats', 'op': 'list'}))['recorded'] is False


def test_p6_an_outsider_is_refused_as_before(many):
    m = many
    calls = ('select * from public.kalmex_chat_list(%(ws)s)', "select * from public.kalmex_chat_page(%(ws)s, 'all', null, 5, 0)",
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
    """p_person only narrows: whoever it names, a person gets no chat the old list did not give them."""
    m = many
    with db(m['s']) as c:
        for person in m['people']:
            mine = {r[0] for r in rows_of(c, person, m['ws'], 'select id from public.kalmex_chat_list(%s)', (m['ws'],))}
            for other in m['people']:
                for scope in SCOPES:
                    got = {r[0] for r in rows_of(c, person, m['ws'], 'select id from public.kalmex_chat_page(%s, %s, %s, 101, 0)',
                                                 (m['ws'], scope, other.user_id))}
                    assert got <= mine, (person.user_id, other.user_id, scope)


@pytest.mark.needs_source('supabase/migrations/20261128210600_chat_final_erase.sql')
def test_live_set_readers_return_the_same_rows(many):
    m = many
    workspace = m['ws']
    owner = m['owner']
    cases = readers(m) + [('other business', m['other'], m['other_ws'])]
    outbox_index = ROOT / 'supabase/migrations/20261213050100_outbox_page_index.sql'
    legacy = next(path for folder in ('review', 'migrations') for path in
                  (ROOT / 'supabase' / folder).glob('20261213050300_legacy_chat_read_sets.sql'))
    old_sessions = ROOT / 'supabase/migrations/20261128210600_chat_final_erase.sql'
    old_search = ROOT / 'supabase/migrations' / SETS
    old_facts = ROOT / 'supabase/migrations/20261212100200_forget_f2_reader.sql'

    with psycopg.connect(m['s'].stack.dsn()) as c:
        job_cases = ('private', 'shared', 'trash', 'shared trash')
        for label in job_cases:
            chat = m['chats'][(owner.user_id, label)]
            job, = c.execute("""
                insert into public.kalmex_jobs (id,user_id,kind,request,context,status)
                values (gen_random_uuid(),%s,'test:list','List fixture',jsonb_build_object('conversation_id',%s::text),'completed')
                returning id
            """, (workspace, chat)).fetchone()
            c.execute("""insert into public.kalmex_outbox(user_id,job_id,channel,payload,release_at)
                         values (%s,%s,'test',jsonb_build_object('body',%s::text),now())""", (workspace, job, label))
        c.execute("""insert into public.kalmex_outbox(user_id,channel,payload,release_at)
                     values (%s,'test','{"body":"no job"}',now())""", (workspace,))
        for label in job_cases:
            chat = m['chats'][(owner.user_id, label)]
            turn, = c.execute("""insert into public.kalmex_chat_turns(id,user_id,conversation_id,author_id,message,status)
                                  values (gen_random_uuid(),%s,%s,%s,'Evidence example','done') returning id""",
                              (workspace, chat, owner.user_id)).fetchone()
            c.execute("""
                insert into public.kalmex_stated_facts
                  (user_id,scope,subject,label,value,authority,source_kind,source_thread_id,source_turn_id,
                   source_quote,stated_at,stated_by,stated_by_role)
                values (%s,'business',%s,'Fact','Value',4,'chat',%s,null,'Quote',now(),%s,'owner'),
                       (%s,'business',%s,'Fact','Value',4,'chat',null,%s,'Quote',now(),%s,'owner')
            """, (workspace, 'thread:' + label.replace(' ', '_'), chat, owner.user_id,
                  workspace, 'turn:' + label.replace(' ', '_'), turn, owner.user_id))
        for label, erased_at in (('trash', True), ('shared', False)):
            chat = m['chats'][(owner.user_id, label)]
            if erased_at:
                c.execute('update public.kalmex_chat_trash set erased_at=now() where chat_id=%s', (chat,))
            else:
                c.execute('update public.kalmex_chat_directory set shared_at=null,shared_by=null where id=%s', (chat,))

        def read(case, query, args):
            _, person, ws = case
            try:
                return rows_of(c, person, ws, query, args)
            finally:
                c.execute('reset role')

        def snapshots():
            rows = {}
            for case in cases:
                label, _, ws = case
                rows[label, 'sessions'] = read(case, 'select * from public.kalmex_chat_session_list(%s) order by id', (ws,))
                for search in ('', 'cake', 'shared', 'no match'):
                    for day in (None, '2026-12-12'):
                        args = (ws, search, day, 3, 1)
                        rows[label, search, day] = read(
                            case, 'select public.kalmex_chat_summaries_search(%s,%s,%s,%s,%s)', args,
                        )
                rows[label, 'outbox'] = read(case, 'select id,payload from public.kalmex_outbox order by id', ())
                rows[label, 'facts'] = read(case, 'select id,subject from public.kalmex_fact_read_v3(%s)', (ws,))
            for call in ('kalmex_chat_session_list(%s)', "kalmex_chat_summaries_search(%s,'cake')",
                         'kalmex_fact_read_v3(%s)'):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    read(('other business', m['other'], workspace), 'select public.' + call, (workspace,))
            return rows

        c.execute('drop index public.kalmex_outbox_workspace_created_at')
        body = re.search(r'create function kalmex_private\.kalmex_chat_session_list\(.*?\$\$;', old_sessions.read_text(), re.S)[0]
        c.execute(body.replace('create function', 'create or replace function', 1))
        body = re.search(r'create or replace function kalmex_private\.kalmex_chat_summaries_search\(.*?\$function\$;', old_search.read_text(), re.S)[0]
        c.execute(body)
        body = re.search(r'create or replace function public\.kalmex_fact_read_v3\(.*?\$\$;', old_facts.read_text(), re.S)[0]
        c.execute(body)
        before = snapshots()
        assert len(before['owner', 'sessions']) > len(before['other business', 'sessions'])
        assert any(payload['body'] == 'no job' for _, payload in before['member', 'outbox'])
        assert all(payload['body'] != 'private' for _, payload in before['member', 'outbox'])
        assert {subject for _, subject in before['member', 'facts'] if subject.startswith(('thread:', 'turn:'))} == {
            'thread:private', 'turn:private', 'thread:shared', 'turn:shared',
        }

        c.execute(outbox_index.read_text())
        c.execute(legacy.read_text())
        assert snapshots() == before
        signed_in = ('member', m['member'], workspace)
        # the set lists only the person's own business, as the other private readers do
        assert {str(row[0]) for row in read(signed_in, 'select * from kalmex_private.fact_hidden_sources(false)', ())} <= {str(workspace)}
        with pytest.raises(psycopg.errors.InvalidParameterValue, match='fact_read_too_many_ids'):
            read(signed_in, 'select * from public.kalmex_fact_read_v3(%s, p_ids => '
                 'array(select gen_random_uuid() from generate_series(1,201)))', (workspace,))
        c.rollback()
