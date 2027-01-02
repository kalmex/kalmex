"""A page of the History list reads the first messages of its chats once, not once per chat."""
from services import chat_history as history

WS = 'ws-1'


def test_the_shown_titles_of_a_page_are_one_read_not_one_per_chat():
    calls = []

    class Turns:
        def __init__(self):
            self.f = {}

        def select(self, *_a):
            return self

        def eq(self, *_a):
            return self

        def in_(self, key, values):
            self.ids = list(values)
            return self

        def order(self, *_a, **_k):
            return self

        def limit(self, n):
            return self

        def execute(self):
            calls.append(tuple(self.ids))
            return type('R', (), {'data': [{'conversation_id': i, 'message': 'x' * 120} for i in self.ids]})()

    client = type('C', (), {'table': lambda _s, name: Turns()})()
    rows = [{'id': f'c{i}', 'title': 'x' * history.TITLE_CUT, 'title_custom': False} for i in range(50)]
    got = history._title_sources(client, WS, rows)
    assert len(calls) == 1 and len(calls[0]) == 50 and got['c7'] == 'x' * 120


def test_a_page_of_the_chat_list_reads_its_first_messages_once():
    """The History list: 50 auto-named chats, one read of first messages."""
    turn_reads = []

    class Chain:
        def __init__(self, rows):
            self.rows = rows

        def __getattr__(self, name):
            return lambda *a, **k: self

        def execute(self):
            return type('R', (), {'data': self.rows})()

    class TurnQuery(Chain):
        def execute(self):
            turn_reads.append(1)
            return type('R', (), {'data': []})()

    rows = [{'id': f'c{i}', 'title': 'x' * history.TITLE_CUT, 'title_custom': False, 'kind': 'shared',
             'last_message_at': '2026-12-01T00:00:00+00:00'} for i in range(50)]

    class Client:
        def rpc(self, *_a, **_k):
            return Chain(rows)

        def table(self, name):
            assert name == 'kalmex_chat_turns'
            return TurnQuery([])

    got = history.list_threads(Client(), WS, None, limit=50)
    assert len(got['threads']) == 50 and len(turn_reads) == 1, len(turn_reads)
