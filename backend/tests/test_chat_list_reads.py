"""S18.317 - CHAT-LIST-SPEED: what the chat's reads ask the database for (a counting client, no database, no network).

The database's side of the same reads, against the old answers: db/tests/test_chat_page_reads_db.py."""
import pytest

from services import chat_history
from services.agent import tool_context

WS, ME, CHAT = 'ws-1', '11111111-1111-4111-8111-111111111111', '22222222-2222-4222-8222-222222222222'
OTHER = '33333333-3333-4333-8333-333333333333'
ROW = {'id': CHAT, 'kind': 'shared', 'title': 'Cake', 'author_id': ME, 'shared_at': None,
       'last_message_at': '2026-12-12T08:00:00+00:00'}


class Query:
    def __init__(self, client, name, rows):
        self.client, self.name, self.rows, self.counting = client, name, rows, False

    def select(self, *_a, count=None, **_k):
        self.counting = count is not None
        return self

    def __getattr__(self, _name):
        return lambda *a, **k: self

    def execute(self):
        self.client.reads.append(self.name + (' count' if self.counting else ''))
        return type('R', (), {'data': self.rows, 'count': 70 if self.counting else None})()


class Client:
    def __init__(self, turns=(), chats=(ROW,)):
        self.reads, self.calls, self.turns, self.chats = [], [], list(turns), list(chats)

    def rpc(self, name, params):
        self.calls.append((name, params))
        return Query(self, name, self.chats)

    def table(self, name):
        return Query(self, name, self.turns if name == 'kalmex_chat_turns' else [])


def turn(n, status='done'):
    return {'id': f'00000000-0000-4000-8000-{n:012d}', 'author_id': ME, 'message': 'Hi', 'reply': 'Hello', 'status': status,
            'metrics': {}, 'created_at': f'2026-12-12T08:00:{59 - n:02d}+00:00'}


def test_opening_the_chat_reads_each_thing_once():
    client = Client(turns=[turn(1), turn(2, 'failed')])
    got = chat_history.resume(client, WS, ME)
    assert sorted(client.reads) == ['kalmex_chat_page', 'kalmex_chat_sessions', 'kalmex_chat_turns', 'kalmex_result_list']
    assert client.calls == [('kalmex_chat_page', {'p_user': WS, 'p_scope': 'mine', 'p_person': ME, 'p_limit': 1, 'p_offset': 0})]
    assert got['thread']['message_count'] == got['page']['message_count'] == 4 == len(got['page']['messages'])


def test_a_long_chat_is_counted_in_the_database_once():
    client = Client(turns=[turn(n) for n in range(chat_history.PAGE_TURNS + 1)])
    got = chat_history.resume(client, WS, ME)
    assert client.reads.count('kalmex_chat_turns count') == 2 and client.reads.count('kalmex_chat_page') == 1
    assert got['thread']['message_count'] == got['page']['message_count'] == 140 and got['page']['next_before']


@pytest.mark.parametrize('worker, row, allowed', [
    (False, ROW, True), (False, None, False), (True, ROW, True), (True, None, False),
    (True, {**ROW, 'author_id': OTHER}, False), (True, {**ROW, 'author_id': OTHER, 'shared_at': '2026-12-12T08:00:00+00:00'}, True),
])
def test_who_may_go_on_with_the_work_of_a_chat(monkeypatch, worker, row, allowed):
    """The database answers for a signed-in person; the worker reads with the server's rights, so the author-or-shared
    rule is applied to the one row it got."""
    monkeypatch.setattr(tool_context, 'member_role', lambda *_: 'member')
    monkeypatch.setattr(tool_context, 'worker_scope', lambda _client: worker)
    client = Client(chats=[row] if row else [])
    assert tool_context.can_read_work(client, WS, ME.upper(), CHAT) is allowed
    assert client.calls == [('kalmex_chat_read', {'p_user': WS, 'p_chat': CHAT})]


def test_the_connection_list_asks_for_the_keys_it_shows(monkeypatch):
    from services import connections, vault, workspace_settings
    asked = []
    monkeypatch.setattr(vault, 'listing', lambda ws, names=None: asked.append((ws, names)) or [])
    monkeypatch.setattr(workspace_settings, 'load', lambda _ws: type('S', (), {'connections': {}})())
    shown = connections.listing(WS)
    assert asked == [(WS, [i['name'] for i in shown if i['secret']])] and asked[0][1]
