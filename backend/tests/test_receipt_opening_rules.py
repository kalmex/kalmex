"""What names an action on its receipt, and which tags of the ledger a caller may read. Offline: stand-ins of the data API.

  hash   a receipt holds the name of exactly the action it is about.
  tags   one malformed tag on a ledger page never makes the other tags of the page readable.
  pages  every page of GET /usage/ledger shows only the tags its caller may read, not only the first.
"""
from __future__ import annotations

import asyncio
import uuid

from postgrest.exceptions import APIError

from services.agent import receipts
from services.agent.gate import content_hash
from tests.older_rows import by_rule

MAIL = {'to': ['ruth.bendavid@example.com'], 'subject': 'Visit', 'text': 'Hi Ruth, we come to fix it.'}


# ------------------------------------------------------------------ the action a receipt names

OPENING = {'kind': 'send', 'status': 'running', 'action': 'Send', 'summary': 'x',
           'detail': {'tool': 'send_email', 'content': MAIL, 'allowed_by': by_rule('send'), 'claim': True}}


def test_the_claim_is_the_hash_of_exactly_the_action():
    sealed = receipts.seal(OPENING, turn_id='t')
    assert sealed['detail']['content_hash'] == content_hash('send_email', MAIL)
    assert 'receipt' not in sealed['detail'] and sealed['status'] == 'running'


# ------------------------------------------------------------------ The usage routes' own check

UUIDISH = __import__('re').compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')


class DataApi:
    """What the data API answers the caller's own client: ledger rows of the business (`rows`, newest first) and,
    under the caller's row rules, the ids of the turns, receipts and jobs they can read. An id that is not a uuid in
    a filter on a uuid column is refused as PostgREST refuses it (22P02), for the whole request."""

    def __init__(self, rows, readable):
        self.rows, self.readable = rows, {str(x) for x in readable}

    def table(self, name):
        return _Ask(self, name)


class _Ask:
    def __init__(self, api, name):
        self.api, self.name, self.ids, self.eqs, self.window, self.most = api, name, None, {}, None, None

    def select(self, *_, **__):
        return self

    def eq(self, column, value):
        if column == 'id' and self.name != 'kalmex_usage_ledger':
            self.ids = [str(value)]
        else:
            self.eqs[column] = value
        return self

    def in_(self, column, values):
        self.ids = [str(v) for v in values]
        return self

    def order(self, *_, **__):
        return self

    def limit(self, n):
        self.most = n
        return self

    def range(self, start, end):
        self.window = (start, end)
        return self

    def execute(self):
        if self.name == 'kalmex_usage_ledger':
            found = [r for r in self.api.rows if all(r.get(k) == v for k, v in self.eqs.items())]
            if self.window:
                found = found[self.window[0]:self.window[1] + 1]
        else:
            if any(not UUIDISH.match(i) for i in self.ids or ()):
                raise APIError({'code': '22P02', 'message': 'invalid input syntax for type uuid', 'hint': None,
                                'details': None})
            found = [{'id': i, 'conversation_id': 'c'} for i in self.ids or () if i in self.api.readable]
        if self.most:
            found = found[:self.most]

        class Out:
            data = found
        return Out()


OWNERS = [str(uuid.uuid4()) for _ in range(4)]        # the owner's private turns
MINE = str(uuid.uuid4())                               # the member's own turn


def charge(n, build):
    return {'id': f'l{n}', 'user_id': 'ws', 'build': build, 'cost_usd': f'0.0{n}', 'status': 'settled',
            'basis': 'measured'}


def test_one_malformed_tag_on_a_page_never_makes_the_other_tags_readable():
    """When one tag of a page is not a well-formed id, the page's ids are asked one by one; a mistake
    there that takes the whole page as readable showed the owner's private turns to a member."""
    from services.usage.ledger import shown
    rows = [charge(1, f'turn:{OWNERS[0]}'), charge(2, 'turn:not-an-id'), charge(3, f'turn:{MINE}'),
            charge(4, f'turn:{OWNERS[1]}'), charge(5, '')]
    seen = shown(DataApi(rows, readable=[MINE]), 'ws', rows)
    assert [r['build'] for r in seen] == ['', '', f'turn:{MINE}', '', '']
    assert [r['cost_usd'] for r in seen] == [r['cost_usd'] for r in rows]


def test_every_page_of_the_ledger_route_shows_only_the_tags_its_caller_may_read(monkeypatch):
    """Checked on every page, not on the first alone."""
    from routers import usage as routes
    rows = [charge(1, f'turn:{MINE}'), charge(2, ''), charge(3, f'turn:{OWNERS[0]}'), charge(4, f'turn:{OWNERS[1]}'),
            charge(5, f'turn:{OWNERS[2]}'), charge(6, f'turn:{MINE}')]
    monkeypatch.setattr(routes, 'get_supabase', lambda: DataApi(rows, readable=[MINE]))
    pages, offset = [], 0
    while offset is not None:
        page = asyncio.run(routes.ledger_rows(limit=2, offset=offset, user_id='ws'))
        pages.append([r['build'] for r in page['charges']])
        offset = page['next_offset']
    assert pages == [[f'turn:{MINE}', ''], ['', ''], ['', f'turn:{MINE}']]
