"""Gmail and Calendar through the real connection store and the local Google stand-in."""

import asyncio
import time
from contextlib import contextmanager
from email import policy
from email.parser import BytesParser

import httpx
import psycopg
import pytest

from db.tests import test_connections as support
from db.tests.test_connections import closed_network, google  # noqa: F401
from tools.oauth_standin.google_apis import unb64

pytestmark = pytest.mark.isolation


@contextmanager
def owner(person, ws, zone='UTC', *, background=False):
    from services.agent import tool_context
    from services.supabase_client import RequestAccess, request_access
    from services.tenancy import workspace_context

    if background:
        with support.h.as_job(ws, author=person.user_id):          # a job runs as its author
            yield tool_context.build(ws, person.user_id, '', timezone=zone)
    else:
        with request_access(RequestAccess(person.token, ws, '/test')), workspace_context(ws, 'owner', person.user_id):
            yield tool_context.build(ws, person.user_id, '', timezone=zone)


def mailbox(s, g, person, ws, email, label, services, *, prefix='seed', count=25):
    sender = f'{prefix}@example.test'
    mail = [{'id': f'{prefix}{i}', 'from': sender, 'subject': f'{prefix} topic {i % 5}',
             'body': f'message {i}', 'date': 1796000400 + 86400 * (i % 4),
             'attachments': ['invoice.pdf'] if i % 3 == 0 else []} for i in range(count)]
    support.h.account(g, email, mail=mail)
    done, _ = support.h.connect(s, person, ws, g, label, services, email)
    assert done.status_code == 200 and done.json()['connection']['status'] == 'connected', done.status_code
    return done.json()['connection']['id'], mail


def search(ctx, query='', limit=25) -> list:
    from services.connectors import gmail
    return asyncio.run(gmail.search(ctx, query, limit))


def read(ctx, mail_id) -> dict:
    from services.connectors import gmail
    return asyncio.run(gmail.read(ctx, mail_id))


def agenda(ctx, start, end) -> list:
    from services.connectors import calendar
    return asyncio.run(calendar.events(ctx, start, end))['events']


def test_mail_search_owner_and_tenant_isolation(app_stack, google):
    from services.agent import tool_context
    from services.agent.connectors import ToolFailed
    from services.brain import abilities
    from services.connectors import google_tools
    from services.connectors.base import ConnectionNeedsReconnect

    s, g = app_stack, google
    a, wa = support.new_business(s, g, 'Mail business A')
    b, wb = support.new_business(s, g, 'Mail business B')
    aid, mail = mailbox(s, g, a, wa, 'mail-a@example.test', 'First mailbox', ['mail'], prefix='first')
    cid, second = mailbox(s, g, a, wa, 'mail-c@example.test', 'Second mailbox', ['mail'], prefix='second')
    bid, other = mailbox(s, g, b, wb, 'mail-b@example.test', 'Private mailbox', ['mail'], prefix='private')
    g.standin.delay = 0.3
    try:
        with owner(a, wa) as ctx:
            started = time.perf_counter()
            result = search(ctx)
            elapsed = time.perf_counter() - started
        assert elapsed < 25, f'{elapsed:.3f}s'
        print(f'Search of 25 results across two mailboxes at 300 ms per request: {elapsed:.3f}s')
    finally:
        g.standin.delay = 0
    assert len(result) == 25 and {m['mailbox'] for m in result} == {'mail-a@example.test', 'mail-c@example.test'}  # called by its address
    assert all(item['id'].startswith((aid, cid)) for item in result)
    with owner(a, wa) as ctx:
        for i in range(5):
            tests = [
                (f'from:first@example.test subject:"topic {i}"', lambda m: m['subject'] == f'first topic {i}'),
                (f'subject:"topic {i}"', lambda m: m['subject'].endswith(f'topic {i}')),
                (f'after:2026/12/01 subject:"topic {i}"',
                 lambda m: m['date'] >= 1796083200 and m['subject'].endswith(f'topic {i}')),
                (f'has:attachment subject:"topic {i}"',
                 lambda m: m['attachments'] and m['subject'].endswith(f'topic {i}')),
            ]
            for query, expected in tests:
                items = search(ctx, query)
                assert len(items) == sum(bool(expected(m)) for m in mail + second), query
        for msg in other[:20]:
            with pytest.raises(ToolFailed):
                read(ctx, f"{bid}:{msg['id']}")
    with owner(b, wb) as ctx:
        result = search(ctx)
        assert {m['mailbox'] for m in result} == {'mail-b@example.test'}
        for msg in mail[:20]:
            with pytest.raises(ToolFailed):
                read(ctx, f"{aid}:{msg['id']}")
    member = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as client:
        client.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                       (wa, member.user_id))
    before = len(g.standin.calls)
    with support.h.as_job(wa):
        member_ctx = tool_context.build(wa, member.user_id, '')
        assert google_tools.allowed(member_ctx, 'mail') == 'owner_only'
        with pytest.raises(ToolFailed, match='Only the owner'):
            search(member_ctx)
        row = next(r for r in asyncio.run(abilities.build(wa, member.user_id)) if r['key'] == 'read_email')
        assert row['reason_code'] == 'owner_only'
    assert len(g.standin.calls) == before
    g.admin('POST', 'faults', json={'email': 'mail-a@example.test', 'endpoint': 'message',
                                    'kind': 'insufficientPermissions', 'ids': [mail[0]['id']]})
    with owner(a, wa) as ctx, pytest.raises(ConnectionNeedsReconnect):
        search(ctx, 'from:first@example.test')


def test_every_run_carries_its_author_and_only_an_owner_author_reads(app_stack, google):
    """The owner, an admin and a member of one business each
    search the mailbox and read the calendar in a request of their own and in a job run as its author (the worker's
    context), and a job with no author tries both. Only the owner's runs reach Google; every other run is refused
    before any Google call, as the Connections window tells them."""
    from services.agent import tool_context
    from services.agent.connectors import ToolFailed
    from services.supabase_client import RequestAccess, request_access
    from services.tenancy import workspace_context

    s, g = app_stack, google
    a, wa = support.new_business(s, g, 'Author door business')
    mailbox(s, g, a, wa, 'door-a@example.test', 'Door mailbox', ['mail', 'calendar'], prefix='door', count=3)
    people = {'owner': a, 'admin': s.sign_up(), 'member': s.sign_up()}
    with psycopg.connect(s.stack.dsn(), autocommit=True) as client:
        for role in ('admin', 'member'):
            client.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                           (wa, people[role].user_id, role))

    @contextmanager
    def run(shape, role, person):
        if shape == 'request':
            with request_access(RequestAccess(person.token, wa, '/test')), workspace_context(wa, role, person.user_id):
                yield
        else:
            with support.h.as_job(wa, 'job:agent_job', author=person.user_id if person else None):
                yield

    def outcome(shape, role, person):
        before, got = len(g.standin.calls), {}
        for tool, args in ((search, ('', 3)), (agenda, ('2026-12-07', '2026-12-08'))):
            with run(shape, role, person):
                ctx = tool_context.build(wa, person.user_id if person else None, '')
                try:
                    tool(ctx, *args)
                    got[tool.__name__] = 'read'
                except ToolFailed:
                    got[tool.__name__] = 'refused'
        return got, len(g.standin.calls) - before

    seen = {}
    for role, person in people.items():
        for shape in ('request', 'job'):
            got, calls = outcome(shape, role, person)
            seen[f'{role} {shape}'] = got
            expected = 'read' if role == 'owner' else 'refused'
            assert set(got.values()) == {expected}, (role, shape, got)
            assert (calls > 0) is (role == 'owner'), (role, shape, calls)
    got, calls = outcome('job', None, None)
    seen['no author job'] = got
    assert set(got.values()) == {'refused'} and calls == 0
    print('[author door]', seen)


def _rest(s, method, path, token, **kw):
    headers = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {token}', 'Prefer': 'return=representation',
               'Content-Type': 'application/json'}
    return httpx.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers, timeout=30, **kw)


def test_a_job_runs_only_as_the_author_the_database_stamped(app_stack, google):
    """A person's job gets its database-stamped author on insert and update."""
    import uuid

    s, g = app_stack, google
    a, wa = support.new_business(s, g, 'Stamped jobs')
    member = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s,%s,'member')",
                  (wa, member.user_id))

    # ---- In the database: a person's token never names another author, on insert or on update
    def insert(body):
        return _rest(s, 'POST', 'kalmex_jobs', member.token, json={
            'id': str(uuid.uuid4()), 'user_id': wa, 'kind': 'agent_task', 'request': 'Read the mailbox', **body})
    attacks = {'insert naming the owner in its context': insert({'context': {'author_id': a.user_id}}),
               'insert naming the owner in the column': insert({'context': {}, 'author_id': a.user_id})}
    own = insert({'context': {}})
    assert own.status_code == 201, own.text
    job = own.json()[0]
    assert job['author_id'] == member.user_id, 'a person\'s job is stamped with the person who wrote it'
    attacks['update of the context to the owner'] = _rest(
        s, 'PATCH', f"kalmex_jobs?id=eq.{job['id']}", member.token, json={'context': {'author_id': a.user_id}})
    attacks['update of the column to the owner'] = _rest(
        s, 'PATCH', f"kalmex_jobs?id=eq.{job['id']}", member.token, json={'author_id': a.user_id})
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        kept = c.execute('select author_id, context from public.kalmex_jobs where id = %s', (job['id'],)).fetchone()
        forged = c.execute("select count(*) from public.kalmex_jobs where user_id = %s and author_id = %s "
                           "and kind = 'agent_task'", (wa, a.user_id)).fetchone()[0]
    refused = {name: (r.status_code, (r.json() or {}).get('hint') if r.status_code >= 400 else None)
               for name, r in attacks.items()}
    assert all(code == 403 and hint == 'job_author' for code, hint in refused.values()), refused
    assert str(kept[0]) == member.user_id and 'author_id' not in (kept[1] or {}) and forged == 0, kept


def _drafts(g, email):
    return g.admin('GET', f'drafts?email={email}')['drafts']


def reply(ctx, mail_id, text, *, key='key', save=True, **more) -> dict:
    """An answer to this mail saved as a draft, as an approved card saves it."""
    from services.connectors import gmail
    prep = asyncio.run(gmail.prepare_mail(ctx, {'reply_to': mail_id, **more}))
    return asyncio.run(gmail.send_mail(ctx, {'from': prep['from'], 'to': ', '.join(prep['to']), 'subject': prep['subject'],
                                             'text': text, 'reply_to': mail_id}, key, save=save))


def test_a_draft_goes_into_the_thread_of_its_mailbox_and_needs_the_right_to_write_there(app_stack, google):
    from services.connectors.base import NotConnected

    s, g = app_stack, google
    person, ws = support.new_business(s, g, 'Reply drafts')
    a, b = 'draft-a@example.test', 'draft-b@example.test'
    aid, _ = mailbox(s, g, person, ws, a, 'First', ['mail'], prefix='first')
    bid, _ = mailbox(s, g, person, ws, b, 'Second', ['mail', 'drafts'], prefix='second')
    text = 'Thank you for the note.'
    with owner(person, ws) as ctx:
        with pytest.raises(NotConnected):
            reply(ctx, f'{aid}:first0', text)
        assert not _drafts(g, a) and not _drafts(g, b)
        saved = reply(ctx, f'{bid}:second0', text)
        assert (saved['status'], saved['mailbox']) == ('saved', b)
        draft, = _drafts(g, b)
        msg = BytesParser(policy=policy.default).parsebytes(unb64(draft['raw']))
        assert msg['To'] == 'second@example.test'
        assert msg['Subject'] == 'Re: second topic 0'
        assert msg['In-Reply-To'] == '<second0@standin.example>'
        assert msg['References'] == '<second0@standin.example>'
        assert msg.get_content().strip() == text
        assert len(_drafts(g, a)) == 0
        # a draft the person edited in Gmail stays as they left it beside a new one
        g.admin('POST', 'draft-edit', json={'email': b, 'id': draft['draftId'], 'text': 'Edited in Gmail.'})
        changed = _drafts(g, b)[0]['raw']
        reply(ctx, f'{bid}:second0', 'Thank you, see you then.', key='again')
        now = {item['draftId']: item['raw'] for item in _drafts(g, b)}
        assert len(now) == 2 and now[draft['draftId']] == changed
    upgraded, _ = support.h.connect(s, person, ws, g, 'First with drafts', ['mail', 'drafts'], a)
    assert upgraded.json()['connection']['id'] == aid
    assert set(upgraded.json()['connection']['services']) == {'mail', 'drafts'}
    assert not [call for call in g.standin.calls if call.get('grant_type') == 'send' and call.get('email') in (a, b)]


def test_calendar_local_clock_and_retry(app_stack, google, monkeypatch):
    from services.agent import connectors

    original_request = httpx.AsyncClient.request
    lost_answer = False

    async def interrupt_reply(client, method, url, **kwargs):
        nonlocal lost_answer
        response = await original_request(client, method, url, **kwargs)
        if not lost_answer and method == 'POST' and url.endswith('/calendar/v3/calendars/primary/events'):
            assert response.status_code == 200
            lost_answer = True
            raise httpx.ReadError('The response was lost after the provider wrote the event.')
        return response

    monkeypatch.setattr(httpx.AsyncClient, 'request', interrupt_reply)
    s, g = app_stack, google
    person, ws = support.new_business(s, g, 'Calendar business')
    email = 'owner-cal@example.test'
    mailbox(s, g, person, ws, email, 'Business calendar', ['calendar'])
    days = {'America/New_York': ['2026-10-31', '2026-11-01', '2026-11-02'],
            'Asia/Jerusalem': ['2026-10-24', '2026-10-25', '2026-10-26']}
    for zone, dates in days.items():
        with owner(person, ws, zone) as ctx:
            for day in dates:
                content = {'title': 'Supplier call', 'start': day + 'T10:00', 'end': day + 'T11:00'}
                key = 'approval:' + day
                put = lambda: asyncio.run(connectors.act('add_calendar_block', content, key, ctx))  # noqa: E731
                if not lost_answer:
                    first = put()                                      # its answer was lost; looked for once: it is there
                    assert first and first == asyncio.run(connectors.entry_made(key, ctx))
                done = put()
                assert done == put() == asyncio.run(connectors.entry_made(key, ctx))
                items = agenda(ctx, day, day)
                assert len(items) == 1 and items[0]['start'].startswith(day + ' 10:00')  # a read time is plain local, no T
                assert items[0]['attendees'] == []
            assert asyncio.run(connectors.entry_made('approval:never', ctx)) is None
    assert len(g.standin.events[email]) == 6


def _status_row(s, connection_id):
    with psycopg.connect(s.stack.dsn(), autocommit=True) as client:
        return client.execute('select status, status_reason, status_detail from public.kalmex_connections '
                              'where id = %s', (connection_id,)).fetchone()


def test_refusals_block_one_service_and_never_show_a_token(app_stack, google, caplog):
    """A missing drafts permission blocks only the drafts: the mailbox is still read and the connection keeps its
    status. A 429 and a 5xx on a real connection name no access or refresh token in the error, the sentence the chat
    says, the stored status or the log."""
    from services.agent import connectors
    from services.connectors import gmail
    from services.connectors.base import ConnectionNeedsReconnect

    s, g = app_stack, google
    person, ws = support.new_business(s, g, 'Refusals')
    email = 'refusal@example.test'
    cid, _ = mailbox(s, g, person, ws, email, 'Refusal box', ['mail', 'drafts'], prefix='writer')
    save = lambda ctx: reply(ctx, f'{cid}:writer0', 'Thank you for the note.')  # noqa: E731

    async def told(ctx, ask):
        async with connectors.google_problem(ctx, 'mail', ''):
            return await ask
    caplog.set_level('INFO')
    seen = []
    for endpoint, kind in (('messages', 'tooManyRequests'), ('messages', 'unavailable'),
                           ('draft_write', 'tooManyRequests'), ('draft_write', 'backendError')):
        g.admin('POST', 'faults', json={'email': email, 'endpoint': endpoint, 'kind': kind, 'count': 1})
        wanted = (connectors.ConnectionProblem if endpoint == 'messages' else
                  connectors.ToolFailed if kind == 'tooManyRequests' else gmail.NoAnswer)
        with owner(person, ws) as ctx, pytest.raises(wanted) as failed:
            asyncio.run(told(ctx, gmail.search(ctx, '', 5))) if endpoint == 'messages' else save(ctx)
        seen.append((str(failed.value), repr(failed.value), repr(_status_row(s, cid))))
        g.admin('POST', 'faults', json={'email': email, 'clear': True})
    with psycopg.connect(s.stack.dsn()) as c:
        before = set(c.execute('select scopes from public.kalmex_connections where id = %s', (cid,)).fetchone()[0])
    compose = 'https://www.googleapis.com/auth/gmail.compose'
    assert compose in before
    g.admin('POST', 'faults', json={'email': email, 'endpoint': 'draft_write', 'kind': 'insufficientPermissions'})
    with owner(person, ws) as ctx:
        with pytest.raises(ConnectionNeedsReconnect):
            save(ctx)
        assert not _drafts(g, email) and len(search(ctx, '', 5)) == 5
        assert _status_row(s, cid)[0] == 'connected'
    with psycopg.connect(s.stack.dsn()) as c:
        after = set(c.execute('select scopes from public.kalmex_connections where id = %s', (cid,)).fetchone()[0])
    assert after == before - {compose}, 'the request must persist just the drafts permission loss'
    tokens = [value for value in g.standin.tokens if len(value) > 12]
    assert tokens
    written = repr(seen) + caplog.text
    assert not [value for value in tokens if value in written]
