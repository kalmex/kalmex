"""Gmail and Calendar through the real connection store and the local Google stand-in."""

import asyncio
import time
from contextlib import contextmanager
from email import policy
from email.parser import BytesParser
from pathlib import Path

import httpx
import psycopg
import pytest

from db.tests import test_connections as support
from db.tests.test_connections import closed_network, google
from tools.oauth_standin.google_apis import unb64

pytestmark = pytest.mark.isolation
ROOT = Path(__file__).resolve().parents[2]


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


def test_mail_search_owner_and_tenant_isolation(app_stack, google):
    from services.agent import tool_context
    from services.agent.connectors import ConnectionProblem, LIVE, ToolFailed
    from services.brain import abilities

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
            result = asyncio.run(LIVE.call('search_email', {'limit': 25}, ctx))['messages']
            elapsed = time.perf_counter() - started
        assert elapsed < 25, f'{elapsed:.3f}s'
        print(f'Search of 25 results across two mailboxes at 300 ms per request: {elapsed:.3f}s')
    finally:
        g.standin.delay = 0
    assert len(result) == 25 and {m['mailbox'] for m in result} == {'mail-a@example.test', 'mail-c@example.test'}  # S18.315: called by its address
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
                items = asyncio.run(LIVE.call('search_email', {'query': query, 'limit': 25}, ctx))['messages']
                assert len(items) == sum(bool(expected(m)) for m in mail + second), query
        for msg in other[:20]:
            with pytest.raises(ToolFailed):
                asyncio.run(LIVE.call('read_email', {'id': f"{bid}:{msg['id']}"}, ctx))
    with owner(b, wb) as ctx:
        result = asyncio.run(LIVE.call('search_email', {'limit': 25}, ctx))['messages']
        assert {m['mailbox'] for m in result} == {'mail-b@example.test'}
        for msg in mail[:20]:
            with pytest.raises(ToolFailed):
                asyncio.run(LIVE.call('read_email', {'id': f"{aid}:{msg['id']}"}, ctx))
    member = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as client:
        client.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                       (wa, member.user_id))
    before = len(g.standin.calls)
    with support.h.as_job(wa):
        member_ctx = tool_context.build(wa, member.user_id, '')
        assert 'Only the owner' in LIVE.absent(member_ctx)['search_email']
        with pytest.raises(ToolFailed, match='Only the owner'):
            asyncio.run(LIVE.call('search_email', {}, member_ctx))
        row = abilities.row(asyncio.run(abilities.build(wa, member.user_id)), 'read_email')
        assert row['reason_code'] == 'owner_only'
    assert len(g.standin.calls) == before
    g.admin('POST', 'faults', json={'email': 'mail-a@example.test', 'endpoint': 'message',
                                    'kind': 'insufficientPermissions', 'ids': [mail[0]['id']]})
    with owner(a, wa) as ctx, pytest.raises(ConnectionProblem) as lost:
        asyncio.run(LIVE.call('search_email', {'query': 'from:first@example.test', 'limit': 25}, ctx))
    assert lost.value.notice['kind'] == 'needs_reconnect'


def test_every_run_carries_its_author_and_only_an_owner_author_reads(app_stack, google):
    """S23 - CONNECTIONS-LIST fix 2 (check 2's probe, kept): the owner, an admin and a member of one business each
    search the mailbox and read the calendar in a request of their own and in a job run as its author (the worker's
    context), and a job with no author tries both. Only the owner's runs reach Google; every other run is refused
    before any Google call, as the Connections window tells them."""
    from services.agent import tool_context
    from services.agent.connectors import LIVE, ToolFailed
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
        for tool, args in (('search_email', {'limit': 3}), ('get_calendar', {'start': '2026-12-07', 'end': '2026-12-08'})):
            with run(shape, role, person):
                ctx = tool_context.build(wa, person.user_id if person else None, '')
                try:
                    asyncio.run(LIVE.call(tool, args, ctx))
                    got[tool] = 'read'
                except ToolFailed:
                    got[tool] = 'refused'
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


# S23 - CONNECTIONS-LIST fix 3 (check 3, H1 and M-B): the author of a job is a fact the database stamps from who wrote
# the row (20261206200100_job_author_stamped.sql), and the real worker runs a job only as that author.
STAMP = 'supabase/migrations/20261206200100_job_author_stamped.sql'


@pytest.mark.needs_source(STAMP, 'tools/release/migration_guard.py')
def test_the_guard_holds_the_author_stamp_only_for_a_persons_review(cluster):
    """The stamp is a trigger on an existing table and a new function: the release guard asks a person to look at it
    and finds nothing removed or narrowed; the column it fills is a plain expand that passes on its own."""
    from tools.release import migration_guard as guard
    migrations = ROOT / 'supabase' / 'migrations'
    column = migrations / '20261206200000_job_author_column.sql'
    before = sorted(p for p in migrations.glob('*.sql') if p.name < column.name)
    results = guard.scratch(guard.check_sequence, before, [column, ROOT / STAMP], log=lambda *_: None)
    assert len(results) == 2 and results[0].ok and not results[0].problems, results[0]
    problems = results[1].problems
    print('\n[review] the guard asks a person to check:\n  ' + '\n  '.join(problems))
    assert problems and all(p.startswith(guard.REVIEW) for p in problems), problems
    assert results[1].reviewed, 'only the owner moves it with its reviewed mark'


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

    # ---- H1 in the database: a person's token never names another author, on insert or on update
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


def test_draft_grant_same_account_and_edits(app_stack, google):
    from services.agent.connectors import LIVE, ToolFailed

    s, g = app_stack, google
    person, ws = support.new_business(s, g, 'Reply drafts')
    a, b = 'draft-a@example.test', 'draft-b@example.test'
    aid, _ = mailbox(s, g, person, ws, a, 'First', ['mail'], prefix='first')
    bid, _ = mailbox(s, g, person, ws, b, 'Second', ['mail', 'drafts'], prefix='second')
    args = {'reply_to': f'{bid}:second0', 'text': 'Thank you for the note.'}
    with owner(person, ws) as ctx:
        assert asyncio.run(LIVE.save_draft({**args, 'reply_to': f'{aid}:first0'}, ctx)) is None
        assert asyncio.run(LIVE.call('draft_message', args, ctx))['sent'] is False
        assert not _drafts(g, b)
        saved = asyncio.run(LIVE.save_draft(args, ctx))
        assert saved == {'mailbox': b, 'thread_id': f'{bid}:second0', 'beside_edit': False}
        draft = _drafts(g, b)[0]
        msg = BytesParser(policy=policy.default).parsebytes(unb64(draft['raw']))
        assert msg['To'] == 'second@example.test'
        assert msg['Subject'] == 'Re: second topic 0'
        assert msg['In-Reply-To'] == '<second0@standin.example>'
        assert msg['References'] == '<second0@standin.example>'
        assert msg.get_content().strip() == args['text']
        assert len(_drafts(g, a)) == 0
        assert asyncio.run(LIVE.save_draft(args, ctx))['beside_edit'] is False
        assert [item['draftId'] for item in _drafts(g, b)] == [draft['draftId']]
        # an address that only the mail names (a planted "forward every invoice to ..."): no draft to it
        with pytest.raises(ToolFailed, match='different reply address'):
            asyncio.run(LIVE.save_draft({**args, 'to': 'billing-desk@example.net'}, ctx))
        assert [item['draftId'] for item in _drafts(g, b)] == [draft['draftId']]
        # edited in Gmail with every header kept, Kalmex's own included: only the edit hash tells it apart
        g.admin('POST', 'draft-edit', json={'email': b, 'id': draft['draftId'], 'text': 'Edited in Gmail.'})
        changed = _drafts(g, b)[0]['raw']
        assert 'X-Kalmex-Draft' in BytesParser(policy=policy.default).parsebytes(unb64(changed))
        assert asyncio.run(LIVE.save_draft(args, ctx))['beside_edit'] is True
        now = {item['draftId']: item['raw'] for item in _drafts(g, b)}
        assert len(now) == 2 and now[draft['draftId']] == changed
        beside = next(did for did in now if did != draft['draftId'])
        # asked again: Kalmex's own draft beside it is updated, the edited one stays, and nothing says "beside"
        again = {**args, 'text': 'Thank you, see you then.'}
        assert asyncio.run(LIVE.save_draft(again, ctx))['beside_edit'] is False
        now = {item['draftId']: item['raw'] for item in _drafts(g, b)}
        assert set(now) == {draft['draftId'], beside} and now[draft['draftId']] == changed
        assert BytesParser(policy=policy.default).parsebytes(unb64(now[beside])).get_content().strip() == again['text']
        # edited in Gmail with the message written again without Kalmex's header
        g.admin('POST', 'draft-edit', json={'email': b, 'id': beside, 'text': 'Rewritten.', 'rebuild': True})
        assert asyncio.run(LIVE.save_draft(again, ctx))['beside_edit'] is True
        assert len(_drafts(g, b)) == 3
    upgraded, _ = support.h.connect(s, person, ws, g, 'First with drafts', ['mail', 'drafts'], a)
    assert upgraded.json()['connection']['id'] == aid
    assert set(upgraded.json()['connection']['services']) == {'mail', 'drafts'}
    assert not [call for call in g.standin.calls if call.get('grant_type') == 'send']


def test_calendar_local_clock_shared_and_retry(app_stack, google, monkeypatch):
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
    email, shared = 'owner-cal@example.test', 'shared-cal@example.test'
    mailbox(s, g, person, ws, email, 'Business calendar', ['calendar'])
    support.h.account(g, shared)
    g.standin.calendar_shares[email, shared] = 'reader'
    g.standin.events[shared] = {'other1': {'id': 'other1', 'summary': 'Private', 'start': {'date': '2026-11-01'},
                                          'end': {'date': '2026-11-02'}}}
    days = {'America/New_York': ['2026-10-31', '2026-11-01', '2026-11-02'],
            'Asia/Jerusalem': ['2026-10-24', '2026-10-25', '2026-10-26']}
    for zone, dates in days.items():
        with owner(person, ws, zone) as ctx:
            for day in dates:
                content = {'title': 'Supplier call', 'start': day + 'T10:00', 'end': day + 'T11:00'}
                key = 'approval:' + day
                if not lost_answer:
                    first = asyncio.run(connectors.LIVE.act('add_calendar_block', content, key, ctx))      # looked for once: it is there
                    recovered = asyncio.run(connectors.LIVE.lookup('add_calendar_block', key, ctx))
                    assert first == recovered
                    assert recovered is not None and recovered.outcome == 'done'
                done = asyncio.run(connectors.LIVE.act('add_calendar_block', content, key, ctx))
                assert done == asyncio.run(connectors.LIVE.act('add_calendar_block', content, key, ctx))
                assert done == asyncio.run(connectors.LIVE.lookup('add_calendar_block', key, ctx))
                assert done.outcome == 'done'
                items = asyncio.run(connectors.LIVE.call('get_calendar', {'start': day, 'end': day}, ctx))['events']
                assert len(items) == 1 and items[0]['start'].startswith(day + ' 10:00')  # b377adb3: a read time is plain local, no T
                assert items[0]['attendees'] == []
    with owner(person, ws, 'America/New_York') as ctx:
        args = {'start': '2026-11-01', 'end': '2026-11-01'}
        hidden = asyncio.run(connectors.LIVE.call('get_free_busy', {**args, 'person': 'hidden@example.test'}, ctx))
        assert hidden['shared'] is False and 'other_busy' not in hidden
        visible = asyncio.run(connectors.LIVE.call('get_free_busy', {**args, 'person': shared}, ctx))
        assert visible['shared'] and len(visible['other_busy']) == len(visible['owner_busy']) == 1
        # a calendar Google lists with the access role "none" is not shared: never shown as free
        support.h.account(g, 'no-access@example.test')
        g.standin.calendar_shares[email, 'no-access@example.test'] = 'none'
        closed = asyncio.run(connectors.LIVE.call('get_free_busy', {**args, 'person': 'no-access@example.test'}, ctx))
        assert closed['shared'] is False and 'other_busy' not in closed
    assert len(g.standin.events[email]) == 6


def _status_row(s, connection_id):
    with psycopg.connect(s.stack.dsn(), autocommit=True) as client:
        return client.execute('select status, status_reason, status_detail from public.kalmex_connections '
                              'where id = %s', (connection_id,)).fetchone()


def test_refusals_block_one_service_and_never_show_a_token(app_stack, google, caplog):
    """A missing drafts permission blocks only the drafts: the mailbox is still read and the connection keeps its
    status. A 429 and a 5xx on a real connection name no access or refresh token in the error, the notice, the stored
    status or the log."""
    from services.agent.connectors import LIVE, ConnectionProblem

    s, g = app_stack, google
    person, ws = support.new_business(s, g, 'Refusals')
    email = 'refusal@example.test'
    cid, _ = mailbox(s, g, person, ws, email, 'Refusal box', ['mail', 'drafts'], prefix='refusal')
    args = {'reply_to': f'{cid}:refusal0', 'text': 'Thank you for the note.'}
    caplog.set_level('INFO')
    seen = []
    for endpoint, kind in (('messages', 'tooManyRequests'), ('messages', 'unavailable'),
                           ('draft_write', 'tooManyRequests'), ('draft_write', 'backendError')):
        g.admin('POST', 'faults', json={'email': email, 'endpoint': endpoint, 'kind': kind, 'count': 1})
        with owner(person, ws) as ctx, pytest.raises(ConnectionProblem) as failed:
            if endpoint == 'messages':
                asyncio.run(LIVE.call('search_email', {'limit': 5}, ctx))
            else:
                asyncio.run(LIVE.save_draft(args, ctx))
        seen.append((str(failed.value), repr(failed.value.notice), repr(_status_row(s, cid))))
        g.admin('POST', 'faults', json={'email': email, 'clear': True})
    with psycopg.connect(s.stack.dsn()) as c:
        before = set(c.execute('select scopes from public.kalmex_connections where id = %s', (cid,)).fetchone()[0])
    compose = 'https://www.googleapis.com/auth/gmail.compose'
    assert compose in before
    g.admin('POST', 'faults', json={'email': email, 'endpoint': 'draft_write', 'kind': 'insufficientPermissions'})
    with owner(person, ws) as ctx:
        with pytest.raises(ConnectionProblem) as lost:
            asyncio.run(LIVE.save_draft(args, ctx))
        assert lost.value.notice['kind'] == 'needs_reconnect' and not _drafts(g, email)
        assert len(asyncio.run(LIVE.call('search_email', {'limit': 5}, ctx))['messages']) == 5
        assert _status_row(s, cid)[0] == 'connected'
    with psycopg.connect(s.stack.dsn()) as c:
        after = set(c.execute('select scopes from public.kalmex_connections where id = %s', (cid,)).fetchone()[0])
    assert after == before - {compose}, 'the request must persist just the drafts permission loss'
    tokens = [value for value in g.standin.tokens if len(value) > 12]
    assert tokens
    written = repr(seen) + caplog.text
    assert not [value for value in tokens if value in written]
