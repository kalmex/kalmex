"""A small stand-in of the data API for the registry's tests: tables in memory, the query
methods the registry's reads use (select, eq, in_, gte, lt, order, range, limit) and the four ledger functions
(kalmex_usage_bounds, kalmex_usage_figures_v2, kalmex_usage_open_charges, kalmex_usage_summary). No
database, no network.

`readable`: the request ids whose turn this caller can read (the turns table's row rules); a ledger row tagged with a
turn the caller cannot read is not returned, as the ledger's own read rule does (20261114100000)."""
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
        if name == 'kalmex_work_settled_charges':
            visible = {str(turn['id']) for turn in self.rows('kalmex_chat_turns')
                       if str(turn['user_id']) == str(p['p_user'])}
            out = {}
            for rid in visible.intersection(p['p_requests']):
                rows = [row for row in self.rows('kalmex_usage_ledger')
                        if str(row['user_id']) == str(p['p_user']) and row['build'] == f'turn:{rid}'
                        and row.get('specialist') == 'work']
                settled = [Decimal(str(row['cost_usd'])) for row in rows if row.get('cost_usd') is not None]
                open_count = len(rows) - len(settled)
                out[rid] = {'charges': len(rows)}
                if settled:
                    out[rid]['cost_usd'] = float(sum(settled))
                if open_count:
                    out[rid]['open'] = open_count
            return out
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


class Raising:
    """A client that fails the test on any call: proves a refused slip reads nothing."""

    def __getattr__(self, name):
        raise AssertionError(f'the database was asked ({name}) for a slip that is refused')


def charge(rid: str, cost, *, model='claude-sonnet-5-5', part='conversation', status='settled', basis='measured',
           at='2026-11-23T10:00:00+00:00', feature='conversation', n=0, provider='anthropic') -> dict:
    """One ledger row of a request (tag turn:<rid>)."""
    return {'id': f'{rid}-{part}-{n}', 'user_id': 'ws-1', 'build': f'turn:{rid}', 'provider': provider,
            'model': model, 'specialist': part, 'feature': feature, 'status': status,
            'basis': basis if status != 'reserved' else '', 'cost_usd': None if status == 'reserved' else cost,
            'estimate_usd': 0.01, 'reserved_at': at, 'period': '2026-11-01'}


# ------------------------------------------------------------------ slice 2: the work department over a record in memory

class _Not:
    def __init__(self, q):
        self.q = q

    def in_(self, k, vs):
        vs = {str(v) for v in vs}
        self.q.filters.append(lambda r: str(r.get(k)) not in vs)
        return self.q


_Query.not_ = property(lambda self: _Not(self))


class MemoryWorkClient(FakeClient):
    """The person's client over a MemoryRecord (services/brain/record.py): its work items, steps, outputs, answers
    and plans as the tables kalmex_work_items, kalmex_work_steps, kalmex_request_outputs, kalmex_request_answers and
    kalmex_work_plans; the chat is the person's own, so every row is theirs to read (the row rule chat_read). The
    overview answers as a member unless business rows are given. Ledger charges are under the
    record's turn tags (`charge(...)` rows), readable as the chat's turns are."""

    def __init__(self, record, ledger=(), *, overview=None):
        super().__init__([{**r, 'user_id': record.workspace_id} for r in ledger], workspace=record.workspace_id)
        self.record, self.overview = record, overview

    def _visible(self, r) -> bool:
        cause, _, ref = str(r.get('build') or '').partition(':')
        return cause != 'turn' or ref in self.record.requests

    def rows(self, table):
        rec, ws = self.record, self.record.workspace_id
        with rec.lock:
            if table == 'kalmex_work_items':
                return [{**w, 'user_id': ws, 'conversation_id': rec.cid, 'item_number': w.get('number'),
                         'created_at': w.get('created_at') or f"2026-11-25T10:00:{int(w.get('number') or 0):02d}+00:00",
                         'waiting_for': w.get('waiting_for')} for w in rec.work.values()]
            if table == 'kalmex_work_steps':
                return [{**s, 'user_id': ws, 'work_item_id': k[0]} for k, s in rec.steps.items()]
            if table == 'kalmex_request_outputs':
                return [{**o, 'user_id': ws} for o in rec.outputs.values()]
            if table == 'kalmex_request_answers':
                return [{**a, 'user_id': ws, 'request_id': rid} for rid, a in rec.answers.items()]
            if table == 'kalmex_work_plans':
                return [{**p, 'user_id': ws, 'work_item_id': wid} for wid, w in rec.work.items()
                        for p in w.get('plans') or []]
            if table == 'kalmex_chat_turns':
                return [{'id': rid, 'user_id': ws} for rid in rec.requests]
        return super().rows(table)

    def rpc_answer(self, name, p):
        if name == 'kalmex_model_visible_ids':
            rows = self.record.work if p['p_kind'] == 'work' else self.record.requests
            return [rid for rid in p['p_ids'] if rid in rows]
        if name == 'kalmex_actions_registry_v4':
            return {'scope': 'readable', 'items': [], 'attention': [], 'cut': False}
        return super().rpc_answer(name, p)
