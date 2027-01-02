"""A small stand-in of the data API for the registry's tests: tables in memory, the query
methods the registry's reads use (select, eq, in_, gte, lt, order, range, limit) and the four ledger functions
(kalmex_usage_bounds, kalmex_usage_figures_v2, kalmex_usage_open_charges, kalmex_usage_summary). No
database, no network.

`readable`: the request ids whose turn this caller can read (the turns table's row rules); a ledger row tagged with a
turn the caller cannot read is not returned, as the ledger's own read rule does."""
from __future__ import annotations

from decimal import Decimal


class _Result:
    def __init__(self, data, count=None):
        self.data, self.count = data, count


class _Query:
    def __init__(self, client, table):
        self.c, self.table, self.filters, self.orders, self.lo, self.hi = client, table, [], [], 0, None

    def select(self, *_a, **_k):
        return self

    def eq(self, k, v):
        self.filters.append(lambda r: str(r.get(k)) == str(v))
        return self

    def in_(self, k, vs):
        vs = {str(v) for v in vs}
        self.filters.append(lambda r: str(r.get(k)) in vs)
        return self

    def gte(self, k, v):
        self.filters.append(lambda r: str(r.get(k)) >= str(v))
        return self

    def lt(self, k, v):
        self.filters.append(lambda r: str(r.get(k)) < str(v))
        return self

    def neq(self, k, v):
        self.filters.append(lambda r: str(r.get(k)) != str(v))
        return self

    def order(self, k, desc=False):
        self.orders.append((k, desc))
        return self

    def range(self, lo, hi):
        self.lo, self.hi = lo, hi
        return self

    def limit(self, n):
        self.hi = self.lo + n - 1
        return self

    def execute(self):
        self.c.calls.append(('table', self.table))
        rows = [dict(r) for r in self.c.rows(self.table) if all(f(r) for f in self.filters)]
        for k, desc in reversed(self.orders):
            rows.sort(key=lambda r: str(r.get(k) or ''), reverse=desc)
        rows = rows[self.lo:(self.hi + 1) if self.hi is not None else None]
        return _Result(rows, len(rows))


class _Rpc:
    def __init__(self, client, name, params):
        self.c, self.name, self.params = client, name, params

    def execute(self):
        self.c.calls.append(('rpc', self.name))
        return _Result(self.c.rpc_answer(self.name, dict(self.params)))


class FakeClient:
    """The caller's own client over in-memory tables. `business`: the caller is an owner (the period function's
    business figures over every row of the business) or a member (`readable` rows only)."""

    def __init__(self, ledger=(), *, readable=(), business=True, workspace='ws-1', cap=150.0,
                 bounds=('2026-11-01T00:00:00+00:00', '2026-12-01T00:00:00+00:00')):
        self.ledger = [dict(r) for r in ledger]
        self.readable = {str(x) for x in readable}
        self.business, self.workspace, self.cap, self.bounds = business, workspace, cap, bounds
        self.calls: list = []

    def _visible(self, r) -> bool:
        tag = str(r.get('build') or '')
        cause, _, ref = tag.partition(':')
        return cause not in ('turn', 'receipt', 'job', 'person') or ref in self.readable

    def rows(self, table):
        if table == 'kalmex_usage_ledger':
            return [r for r in self.ledger if self._visible(r)]
        if table == 'kalmex_chat_turns':
            return [{'id': x, 'user_id': self.workspace} for x in self.readable]
        if table == 'kalmex_requests':
            return [{'id': x, 'user_id': self.workspace, 'conversation_id': 'chat-1'} for x in sorted(self.readable)]
        return []

    def business_rows(self):
        """Every ledger row of the business, read by the period function for owners and admins (as a sum only)."""
        return self.ledger

    def table(self, name):
        return _Query(self, name)

    def rpc(self, name, params):
        return _Rpc(self, name, params)

    def rpc_answer(self, name, p):
        if name == 'kalmex_words_shown':
            return [item['text'] for item in p['p_items']]
        starts, ends = self.bounds
        if name == 'kalmex_usage_bounds':
            return [{'starts_at': starts, 'ends_at': ends, 'timezone': 'UTC'}]
        if name == 'kalmex_usage_figures_v2':
            rows = [r for r in (self.business_rows() if self.business else self.rows('kalmex_usage_ledger'))
                    if starts <= str(r['reserved_at']) < ends]
            feats: dict = {}
            for r in rows:
                g = feats.setdefault(r['feature'], [Decimal(0), 0])
                g[0] += Decimal(str(r['cost_usd'])) if r.get('cost_usd') is not None else Decimal(0)
                g[1] += 1
            by = [{'feature': k, 'cost_usd': float(v[0]), 'calls': v[1]} for k, v in feats.items()]
            return {'spent_usd': float(sum((Decimal(str(g['cost_usd'])) for g in by), Decimal(0))),
                    'scope': 'business' if self.business else 'member', 'timezone': 'UTC', 'by_feature': by}
        if name == 'kalmex_usage_open_charges':
            # owners and admins only (as the period function's business figures): the open charges per feature
            assert self.business, 'kalmex_usage_open_charges is for owners and admins'
            feats: dict = {}
            for r in self.business_rows():
                if starts <= str(r['reserved_at']) < ends and r.get('status') == 'reserved':
                    feats[r['feature']] = feats.get(r['feature'], 0) + 1
            return {'by_feature': [{'feature': k, 'open': v} for k, v in sorted(feats.items())]}
        if name == 'kalmex_usage_summary':
            base = {'period': '2026-11-01', 'cap_usd': self.cap, 'cap_is_default': True, 'cap_reached': False}
            return {**base, 'scope': 'business', 'spent_usd': 1.0} if self.business else {**base, 'scope': 'member'}
        raise AssertionError(f'no stand-in for {name}')


def charge(rid: str, cost, *, model='claude-sonnet-5-5', part='conversation', status='settled', basis='measured',
           at='2026-11-23T10:00:00+00:00', feature='conversation', n=0, provider='anthropic') -> dict:
    """One ledger row of a request (tag turn:<rid>)."""
    return {'id': f'{rid}-{part}-{n}', 'user_id': 'ws-1', 'build': f'turn:{rid}', 'provider': provider,
            'model': model, 'specialist': part, 'feature': feature, 'status': status,
            'basis': basis if status != 'reserved' else '', 'cost_usd': None if status == 'reserved' else cost,
            'estimate_usd': 0.01, 'reserved_at': at, 'period': '2026-11-01'}
