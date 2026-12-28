"""The database client of one background job: the service key, bound to the job's own business.

A job runs without a person's token, so the database row rules cannot narrow it the way they narrow a
person's request. This client does it instead, for every call the job's code makes through
`get_supabase()` or `service_client()` while the job runs (services/supabase_client.py, `bound_job`):

  - every table read, update and delete is sent with exactly `<tenant key> = <the job's business>`; a
    filter of the job's code on the tenant key that names another business is refused, and so is an
    update that would set another business in the tenant key;
  - every inserted or upserted row is given the job's business as its tenant key, and a row that names
    another one is refused (the database also refuses to move an existing row to another business:
    kalmex_private.keep_tenant_key);
  - every database function call carries the job's business in X-Kalmex-Workspace, so the guarded
    functions refuse a call that names another business, and a call whose own workspace argument
    names another business is refused here before it is sent;
  - the job worker's own functions (WORKER_FUNCTIONS: claim, retry, release, requeue, enqueue, expiry)
    are refused: they serve the worker, never one job (the database refuses them too when a call names a
    business);
  - stored files: only paths inside the business's own folder: its id as the first segment, or as the
    second after one folder name (`sources/<id>/...`), and no `.` or `..` segment, backslash or escape
    (`sources/<A>/../<B>/x` would be sent as `sources/<B>/x`);
  - account administration (auth.admin) is not available.

So a job for business A that asks for B's rows gets none, and cannot write any.
Platform tables without a tenant key (heartbeats, fire claims) stay reachable: they hold no business data.
"""
from __future__ import annotations

import os
import re
import threading
from typing import Any

TENANT_COLUMN = {
    'workspaces': 'id', 'workspace_members': 'workspace_id', 'workspace_invites': 'workspace_id',
    'workspace_access_events': 'workspace_id', 'meta_deletion_requests': 'owner_id',
}
PLATFORM_TABLES = frozenset({'fire_claims', 'loop_heartbeats'})
WORKSPACE_ARGS = ('p_user', 'p_user_id', 'uid', 'p_workspace', 'p_workspace_id')
UUID_LIKE = re.compile(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')

_http = None
_http_lock = threading.Lock()


class WorkspaceMismatch(PermissionError):
    """A job tried to read or change another business's data."""


def _shared_http():
    global _http
    if _http is None:
        with _http_lock:
            if _http is None:
                from services import db_retry
                _http = db_retry.http_client(max_connections=40, max_keepalive=20)
    return _http


def _rows(value) -> list:
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return value
    raise WorkspaceMismatch('a job writes rows as objects')


class BoundQuery:
    """A query builder of the job's client. Chaining works as usual; before it is sent, the tenant key
    filter is made exactly `= <the job's business>`. (PostgREST does not AND two filters on the same
    column: the last one wins, so appending ours could be overridden by the caller's. A filter of the
    caller's that names another business, or any other operator on the tenant key, is refused.)"""

    def __init__(self, builder, column: str | None, workspace_id: str, narrow: bool):
        self._b, self._column, self._ws, self._narrow = builder, column, workspace_id, narrow

    def _wrap(self, value):
        if hasattr(value, 'request') and hasattr(value, 'execute') and not isinstance(value, BoundQuery):
            return BoundQuery(value, self._column, self._ws, self._narrow)
        return value

    def _guard(self):
        if self._column is None or not self._narrow:
            return
        import httpx
        items = list(self._b.request.params.multi_items())
        mine = f'eq.{self._ws}'
        for k, v in items:
            if k == self._column and v != mine:
                raise WorkspaceMismatch(f'a job cannot filter {self._column} for another business')
        self._b.request.params = httpx.QueryParams([(k, v) for k, v in items if k != self._column]
                                                   + [(self._column, mine)])

    def execute(self, *a, **kw):
        self._guard()
        return self._b.execute(*a, **kw)

    def __getattr__(self, name):
        attr = getattr(self._b, name)
        if callable(attr) and not hasattr(attr, 'request'):
            def call(*a, **kw):
                return self._wrap(attr(*a, **kw))
            return call
        return self._wrap(attr)


class BoundTable:
    def __init__(self, builder, table: str, workspace_id: str):
        self._b, self.table, self.workspace_id = builder, table, workspace_id
        self.column = None if table in PLATFORM_TABLES else TENANT_COLUMN.get(table, 'user_id')

    def _stamp(self, value):
        if self.column is None:
            return value
        rows = _rows(value)
        out = []
        for row in rows:
            row = dict(row)
            named = row.get(self.column)
            if named is not None and str(named) != self.workspace_id:
                raise WorkspaceMismatch(f'a job of one business cannot write {self.table} rows of another')
            row[self.column] = self.workspace_id
            out.append(row)
        return out if isinstance(value, list) else out[0]

    def _query(self, builder, narrow=True):
        return BoundQuery(builder, self.column, self.workspace_id, narrow)

    def select(self, *columns, **kw):
        return self._query(self._b.select(*columns, **kw))

    def update(self, json, **kw):
        if (self.column is not None and isinstance(json, dict) and json.get(self.column) is not None
                and str(json[self.column]) != self.workspace_id):
            raise WorkspaceMismatch(f'a job cannot move {self.table} rows to another business')
        return self._query(self._b.update(json, **kw))

    def delete(self, **kw):
        return self._query(self._b.delete(**kw))

    def insert(self, json, **kw):
        return self._query(self._b.insert(self._stamp(json), **kw), narrow=False)

    def upsert(self, json, **kw):
        return self._query(self._b.upsert(self._stamp(json), **kw), narrow=False)


class BoundBucket:
    def __init__(self, bucket, workspace_id: str):
        self._b, self.workspace_id = bucket, workspace_id

    def _own(self, path) -> str:
        raw = str(path or '')
        parts = raw.split('/')
        if '\\' in raw or '%' in raw or any(p in ('.', '..') for p in parts):
            raise WorkspaceMismatch("a job's file path may not climb out of its folder")
        parts = [p for p in parts if p]
        own = bool(parts) and (parts[0] == self.workspace_id or (
            len(parts) > 1 and parts[1] == self.workspace_id and not UUID_LIKE.match(parts[0])))
        if not own:
            raise WorkspaceMismatch("a job works only inside its business's own folder")
        return path

    def __getattr__(self, name):
        method = getattr(self._b, name)
        if name in ('upload', 'update', 'download', 'create_signed_url', 'get_public_url', 'exists', 'info'):
            return lambda path, *a, **kw: method(self._own(path), *a, **kw)
        if name == 'remove':
            return lambda paths, *a, **kw: method([self._own(p) for p in paths], *a, **kw)
        if name in ('move', 'copy'):
            return lambda src, dst, *a, **kw: method(self._own(src), self._own(dst), *a, **kw)
        if name == 'list':
            return lambda path=None, *a, **kw: method(self._own(path), *a, **kw)
        if name == 'create_signed_urls':
            return lambda paths, *a, **kw: method([self._own(p) for p in paths], *a, **kw)
        raise WorkspaceMismatch(f'storage {name} is not available to a job')


class BoundStorage:
    def __init__(self, storage, workspace_id: str):
        self._s, self.workspace_id = storage, workspace_id

    def from_(self, bucket: str):
        return BoundBucket(self._s.from_(bucket), self.workspace_id)

    def __getattr__(self, name):
        raise WorkspaceMismatch(f'storage {name} is not available to a job')


class _NoAdmin:
    def __getattr__(self, name):
        if name == 'admin':
            raise WorkspaceMismatch('account administration is not available to a job')
        raise AttributeError(name)


class WorkspaceBoundClient:
    """The supabase client surface (table, from_, rpc, storage) for one job's business."""

    def __init__(self, workspace_id: str, url: str | None = None, key: str | None = None):
        if not url or not key:
            from services.supabase_client import _service_credentials
            url, key = _service_credentials()
        url = url.rstrip('/')
        if not workspace_id:
            raise WorkspaceMismatch('a job needs its business')
        self.workspace_id = str(workspace_id)
        self.supabase_url = url
        self._headers = {'apikey': key, 'Authorization': f'Bearer {key}', 'X-Kalmex-Workspace': self.workspace_id}
        self._postgrest = None
        self._storage = None
        self.auth = _NoAdmin()

    @property
    def postgrest(self):
        if self._postgrest is None:
            from postgrest import SyncPostgrestClient
            self._postgrest = SyncPostgrestClient(f'{self.supabase_url}/rest/v1', headers=dict(self._headers),
                                                  http_client=_shared_http())
        return self._postgrest

    def table(self, name: str) -> BoundTable:
        return BoundTable(self.postgrest.from_(name), name, self.workspace_id)

    from_ = table

    def schema(self, name: str):
        raise WorkspaceMismatch(f'schema {name} is not available to a job')

    def rpc(self, fn: str, params: dict | None = None, count=None, head: bool = False, get: bool = False) -> Any:
        from services.service_key_allowlist import WORKER_FUNCTIONS
        if fn in WORKER_FUNCTIONS:
            raise WorkspaceMismatch(f"{fn}: the job worker's own function, not available to a job")
        params = dict(params or {})
        for arg in WORKSPACE_ARGS:
            if params.get(arg) is not None and str(params[arg]) != self.workspace_id:
                raise WorkspaceMismatch(f'{fn}: a job of one business cannot call it for another')
        return self.postgrest.rpc(fn, params, count, head, get)

    @property
    def storage(self) -> BoundStorage:
        if self._storage is None:
            from storage3 import SyncStorageClient
            self._storage = SyncStorageClient(f'{self.supabase_url}/storage/v1/', dict(self._headers),
                                              http_client=_shared_http())
        return BoundStorage(self._storage, self.workspace_id)

    def __repr__(self):
        return f'<WorkspaceBoundClient workspace={self.workspace_id}>'
