"""Database access: the person's own token in requests, the service key only in jobs.

    from services.supabase_client import get_supabase
    get_supabase().table('tasks').select('*').eq('user_id', workspace_id).execute()

`get_supabase()` returns the right client for where the code runs:

  - inside an API request (set by the auth gate, services/auth.py): a client that sends the caller's
    OWN access token and the active workspace (X-Kalmex-Workspace) to the database, so the database
    row rules decide what the request can read and change. Public routes get the anonymous key,
    which reads and writes nothing. A request can never reach the service key: `service_client()`
    raises inside a request.
  - inside a trusted scope (`service_scope(name)`): the service key, which
    passes the row rules. The reviewed uses are listed in services/service_key_allowlist.py: the
    background job worker and loops, admin routes (X-Admin-Token) and verified external callbacks.
  - inside one background job (`bound_job(workspace_id)`, set by the job worker, feature 1.4): the
    service key bound to the job's own business (services/background/job_client.py): every table call
    is narrowed to that business, every row written is stamped with it, every function call carries it,
    so a job for one business reads and changes nothing of another. `service_client()` gives the same
    bound client there, under every scope name.
  - the job worker's own calls (claim, retry, release, requeue, its heartbeat): `worker_calls(key)` with the
    key the Worker holds (`issue_worker_key()`), never inside a job; the scope job:worker opens no other way.
  - an explicit isolated client (`using_database(client)`), for checks that must never touch live data.

Every service-key use is counted per scope name (`service_key_uses()`), which the service key audit
test reads. An unnamed use outside any scope is an error (fail closed); only
KALMEX_STRICT_SERVICE_SCOPE=0 (local scripts that predate the scopes) turns that into a logged warning.
"""
from __future__ import annotations

import logging
import os
import re
import weakref
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from supabase import Client
else:
    Client = Any

logger = logging.getLogger(__name__)

_client: Client | None = None
_client_lock = Lock()
_operation_client = ContextVar('kalmex_operation_database', default=None)
# set by the auth gate for the length of one API request (a RequestAccess); None outside requests
_request_access: ContextVar['RequestAccess | None'] = ContextVar('kalmex_request_access', default=None)
# the name of the trusted scope the code runs in ('job:...', 'admin:...', 'callback:...', 'startup')
_service_scope: ContextVar[str | None] = ContextVar('kalmex_service_scope', default=None)
# set by the job worker for the length of one job: the business that job works for
_job_binding: ContextVar[str | None] = ContextVar('kalmex_job_binding', default=None)
_uses: Counter = Counter()
_uses_lock = Lock()

_user_http = None
_user_http_lock = Lock()


class ServiceKeyInRequest(RuntimeError):
    """Raised when code serving a person's API request asks for the service key."""


def create_client(*args, **kwargs):
    # An explicitly isolated database operation does not need the production SDK.
    from supabase import create_client as factory
    return factory(*args, **kwargs)


@contextmanager
def using_database(client):
    """Trusted operation scope, never selected by a user's message or HTTP input.

    Nested services and asyncio.to_thread share the chosen client. Reset on every
    exit so an isolated check cannot change another concurrent owner's database.
    The supplied client must reject unsupported reads, never fall back to live data.
    """
    if client is None:
        raise ValueError('An explicit database client is required')
    token = _operation_client.set(client)
    try:
        yield client
    finally:
        _operation_client.reset(token)


# ------------------------------------------------------------------ the person's own client

def _anon_key() -> str:
    key = os.getenv('SUPABASE_ANON_KEY') or os.getenv('SUPABASE_PUBLISHABLE_KEY') or ''
    if not key:
        raise RuntimeError('SUPABASE_ANON_KEY (or SUPABASE_PUBLISHABLE_KEY) must be set')
    return key


def _shared_user_http():
    """One connection pool for every person's requests. It carries no headers of its own: each call
    sends its own token, so two people's requests can never mix credentials."""
    global _user_http
    if _user_http is None:
        with _user_http_lock:
            if _user_http is None:
                from services import db_retry
                _user_http = db_retry.http_client(max_connections=80, max_keepalive=40)
    return _user_http


class _AuthFacade:
    """`client.auth` for a scoped client: token checks work, account administration does not."""

    def __init__(self, url: str, key: str):
        self._url, self._key = url, key

    def get_user(self, jwt: str | None = None):
        from supabase_auth import SyncGoTrueClient
        return SyncGoTrueClient(url=f'{self._url}/auth/v1', headers={'apikey': self._key},
                                http_client=_shared_user_http()).get_user(jwt)

    @property
    def admin(self):
        raise ServiceKeyInRequest('account administration needs the service key; run it as a job')


class ScopedClient:
    """The supabase client surface (table, from_, rpc, schema, storage, auth.get_user) bound to one
    caller: the person's access token and active workspace, or the anonymous key alone."""

    def __init__(self, url: str, key: str, access_token: str | None = None, workspace_id: str | None = None):
        self.supabase_url = url.rstrip('/')
        self.supabase_key = key
        self.access_token = access_token
        self.workspace_id = workspace_id
        self.headers = {'apikey': key, 'Authorization': f'Bearer {access_token or key}'}
        if workspace_id:
            self.headers['X-Kalmex-Workspace'] = workspace_id
        self._postgrest = None
        self._storage = None
        self.auth = _AuthFacade(self.supabase_url, key)

    @property
    def postgrest(self):
        if self._postgrest is None:
            from postgrest import SyncPostgrestClient
            self._postgrest = SyncPostgrestClient(f'{self.supabase_url}/rest/v1', headers=dict(self.headers),
                                                  http_client=_shared_user_http())
        return self._postgrest

    def table(self, name: str):
        return self.postgrest.from_(name)

    def from_(self, name: str):
        return self.postgrest.from_(name)

    def schema(self, schema: str):
        from postgrest import SyncPostgrestClient
        return SyncPostgrestClient(f'{self.supabase_url}/rest/v1', schema=schema, headers=dict(self.headers),
                                   http_client=_shared_user_http())

    def rpc(self, fn: str, params: dict | None = None, count=None, head: bool = False, get: bool = False):
        from services.service_key_allowlist import APPROVAL_FUNCTIONS, CONNECTION_FUNCTIONS, LEDGER_FUNCTIONS
        if fn in LEDGER_FUNCTIONS and self.access_token:
            # the ledger is server-only: the person's token cannot call it
            return LedgerRequest(fn, params or {}, self.workspace_id)
        if fn in CONNECTION_FUNCTIONS and self.access_token:
            # what the server learns while using a connected account: server-only too
            return ServerFunctionRequest(fn, params or {}, self.workspace_id)
        if fn in APPROVAL_FUNCTIONS and self.access_token:
            # an action proposed in a thread and its one result: server-only too
            return ServerFunctionRequest(fn, params or {}, self.workspace_id, category='approvals')
        from services.service_key_allowlist import FORGET_FUNCTIONS, WORK_FUNCTIONS
        if fn in FORGET_FUNCTIONS and self.access_token:
            # the scan of a forget (FORGET-F2): reads the business's request texts and proposes rows to hide, which the
            # database checks again; server-only too
            return ServerFunctionRequest(fn, params or {}, self.workspace_id, category='forget')
        if fn in WORK_FUNCTIONS and self.access_token:
            # the work engine of the request (B4: leases, plan versions, the engine's update, reservations, actions,
            # the work's answer): server-only too, each with the engine's lease
            return ServerFunctionRequest(fn, params or {}, self.workspace_id, category='work')
        return self.postgrest.rpc(fn, params or {}, count, head, get)

    @property
    def storage(self):
        if self._storage is None:
            from storage3 import SyncStorageClient
            self._storage = SyncStorageClient(f'{self.supabase_url}/storage/v1/', dict(self.headers),
                                              http_client=_shared_user_http())
        return self._storage

    def __repr__(self):
        who = 'person' if self.access_token else 'anonymous'
        return f'<ScopedClient {who} workspace={self.workspace_id}>'


class LedgerRequest:
    """One call of a server-only ledger function (spending, receipts, guide history, mission
    progress) made while serving a person's request: with the service role, but only for a function
    of LEDGER_FUNCTIONS and only for the request's own workspace. The database binds the call to the
    workspace sent in X-Kalmex-Workspace (kalmex_private.require_workspace_access), and every row id
    the call names must belong to it. Counted as the reviewed scope 'ledger:<function>'."""

    def __init__(self, fn: str, params: dict, workspace_id: str | None):
        from services.service_key_allowlist import LEDGER_FUNCTIONS
        if fn not in LEDGER_FUNCTIONS:
            raise ServiceKeyInRequest(f'{fn} is not a ledger function')
        if not workspace_id:
            raise ServiceKeyInRequest("a ledger call needs the request's workspace")
        named = params.get('p_user', params.get('p_user_id'))
        if named is not None and str(named) != str(workspace_id):
            raise ServiceKeyInRequest("a ledger call can only name the request's own workspace")
        from services.service_key_allowlist import ALLOWANCE_FUNCTIONS
        if fn in ALLOWANCE_FUNCTIONS:
            # feature 1.3 (W4): spending allowances are workspace settings, set by owners and admins only
            from services.auth import principal
            who = principal()
            if who is None or not who.has_role('admin'):
                raise ServiceKeyInRequest('setting a spending allowance needs the owner or admin role')
        self.fn, self.params, self.workspace_id = fn, params, workspace_id

    def execute(self):
        from postgrest import SyncPostgrestClient
        url, key = os.getenv('SUPABASE_URL'), os.getenv('SUPABASE_SERVICE_ROLE_KEY')
        if not url or not key:
            raise RuntimeError('SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set')
        _count(f'ledger:{self.fn}')
        client = SyncPostgrestClient(f'{url.rstrip("/")}/rest/v1', http_client=_shared_user_http(), headers={
            'apikey': key, 'Authorization': f'Bearer {key}', 'X-Kalmex-Workspace': str(self.workspace_id)})
        return client.rpc(self.fn, self.params).execute()


class GateCountRequest:
    """The test site's access password count: one try of one visitor address key, counted and
    decided in the database (GATE_FUNCTIONS, kalmex_gate_try), so every backend process shares it and a restart keeps
    it. Names no business. Counted as 'gate:<function>'. Built only in services/site_gate.py."""

    def __init__(self, address_key: str):
        if not isinstance(address_key, str) or not re.fullmatch(r'[0-9a-f:./]{1,64}', address_key):
            raise ValueError('the gate count takes an address key only')
        self.address_key = address_key

    def execute(self, wrong: bool):
        from postgrest import SyncPostgrestClient
        from services.service_key_allowlist import GATE_FUNCTIONS
        (fn,) = GATE_FUNCTIONS
        url, key = os.getenv('SUPABASE_URL'), os.getenv('SUPABASE_SERVICE_ROLE_KEY')
        if not url or not key:
            raise RuntimeError('SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set')
        _count(f'gate:{fn}')
        client = SyncPostgrestClient(f'{url.rstrip("/")}/rest/v1', http_client=_shared_user_http(), headers={
            'apikey': key, 'Authorization': f'Bearer {key}'})
        return client.rpc(fn, {'p_address': self.address_key, 'p_wrong': bool(wrong)}).execute()


class SignInStateRequest:
    """The password sign-in server-role call: read the wrong-password count of one account
    (LOGIN_FUNCTIONS, kalmex_password_state) for tries left and the countdown. The route never reserves a try. The
    one writer is kalmex_private.password_try, reached by the auth service's password hook in mode "hook", and after
    a wrong password through `after_wrong_password` in mode "route" (in mode "hook" only for an address without an
    account, where no hook runs). The worker uses the same RPC for a bounded clean-up batch. Takes only the account's
    64-character hash and names no business (the database refuses a call that does). Counted as 'login:<function>'.
    Built only in services/security_login.py (backend/tests/test_login_lock.py checks it)."""

    def __init__(self, account_hash: str):
        if not isinstance(account_hash, str) or not re.fullmatch(r'[0-9a-f]{64}', account_hash):
            raise ValueError('the sign-in state takes an account hash only')
        self.account_hash = account_hash

    @classmethod
    def prune(cls) -> int:
        return cls._execute({'p_account': None, 'p_wrong': None, 'p_prune': True}).data

    def status(self):
        return self._execute({'p_account': self.account_hash, 'p_wrong': None, 'p_prune': False})

    def after_wrong_password(self, mode: str):
        """The auth service said "wrong password": in mode "route" this try is counted here; in mode "hook" only an
        address without an account is (the hook counted the rest)."""
        if mode not in ('hook', 'route'):
            raise ValueError('unknown password count mode')
        return self._execute({'p_account': self.account_hash, 'p_wrong': mode, 'p_prune': False})

    @staticmethod
    def _execute(params):
        from postgrest import SyncPostgrestClient
        from services.service_key_allowlist import LOGIN_FUNCTIONS
        (fn,) = LOGIN_FUNCTIONS
        url, key = os.getenv('SUPABASE_URL'), os.getenv('SUPABASE_SERVICE_ROLE_KEY')
        if not url or not key:
            raise RuntimeError('SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set')
        _count(f'login:{fn}')
        client = SyncPostgrestClient(f'{url.rstrip("/")}/rest/v1', http_client=_shared_user_http(), headers={
            'apikey': key, 'Authorization': f'Bearer {key}'})
        return client.rpc(fn, params).execute()


class ServerFunctionRequest:
    """One call of a server-only function made while serving a person's request: a connection framework
    function (CONNECTION_FUNCTIONS: the refresh lease, a refreshed access token, the state a use learned,
    feature 5.1) or an inline approval function (APPROVAL_FUNCTIONS: an action proposed in a thread, its one
    result, feature 4.1). With the service role, but only for one of those functions and only for the
    request's own workspace, which the database binds the call to (X-Kalmex-Workspace). Counted as
    '<category>:<function>'."""

    def __init__(self, fn: str, params: dict, workspace_id: str | None, category: str = 'connections'):
        from services.service_key_allowlist import (APPROVAL_FUNCTIONS, CONNECTION_FUNCTIONS, FORGET_FUNCTIONS,
                                                    WORK_FUNCTIONS)
        allowed = {'connections': CONNECTION_FUNCTIONS, 'approvals': APPROVAL_FUNCTIONS,
                   'work': WORK_FUNCTIONS, 'forget': FORGET_FUNCTIONS}.get(category, frozenset())
        if fn not in allowed:
            raise ServiceKeyInRequest(f'{fn} is not a {category} function')
        if not workspace_id:
            raise ServiceKeyInRequest(f"a {category} call needs the request's workspace")
        named = params.get('p_user')
        if named is None or str(named) != str(workspace_id):
            raise ServiceKeyInRequest(f"a {category} call can only name the request's own workspace")
        self.fn, self.params, self.workspace_id, self.category = fn, params, workspace_id, category

    def execute(self):
        from postgrest import SyncPostgrestClient
        url, key = os.getenv('SUPABASE_URL'), os.getenv('SUPABASE_SERVICE_ROLE_KEY')
        if not url or not key:
            raise RuntimeError('SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set')
        _count(f'{self.category}:{self.fn}')
        client = SyncPostgrestClient(f'{url.rstrip("/")}/rest/v1', http_client=_shared_user_http(), headers={
            'apikey': key, 'Authorization': f'Bearer {key}', 'X-Kalmex-Workspace': str(self.workspace_id)})
        return client.rpc(self.fn, self.params).execute()


class VaultRequest:
    """The encrypted keys of the request's OWN workspace, read with the service role while serving a
    person's request (the reviewed scope 'vault:kalmex_vault_values', feature 1.3): the backend
    decrypts them on the server to USE a key and never returns them. The database binds the call to
    the workspace in X-Kalmex-Workspace (kalmex_private.require_workspace_access)."""

    def __init__(self, workspace_id: str | None):
        from services.service_key_allowlist import VAULT_FUNCTIONS
        if not workspace_id:
            raise ServiceKeyInRequest("a vault read needs the request's workspace")
        access = _request_access.get()
        if access is not None and access.workspace_id and str(access.workspace_id) != str(workspace_id):
            raise ServiceKeyInRequest("a vault read can only name the request's own workspace")
        self.workspace_id = str(workspace_id)
        self.fn = 'kalmex_vault_values'
        assert self.fn in VAULT_FUNCTIONS

    def rows(self, names: list | None = None) -> list:
        from postgrest import SyncPostgrestClient
        url, key = os.getenv('SUPABASE_URL'), os.getenv('SUPABASE_SERVICE_ROLE_KEY')
        if not url or not key:
            raise RuntimeError('SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set')
        _count(f'vault:{self.fn}')
        client = SyncPostgrestClient(f'{url.rstrip("/")}/rest/v1', http_client=_shared_user_http(), headers={
            'apikey': key, 'Authorization': f'Bearer {key}', 'X-Kalmex-Workspace': self.workspace_id})
        return client.rpc(self.fn, {'p_user': self.workspace_id, 'p_names': names}).execute().data or []


class RequestAccess:
    """What one API request may use: its caller's token and workspace (None for public routes)."""

    def __init__(self, access_token: str | None = None, workspace_id: str | None = None, route: str = ''):
        self.access_token = access_token
        self.workspace_id = workspace_id
        self.route = route
        self._client: ScopedClient | None = None

    def client(self) -> ScopedClient:
        if self._client is None:
            url = os.getenv('SUPABASE_URL')
            if not url:
                raise RuntimeError('SUPABASE_URL must be set')
            self._client = ScopedClient(url, _anon_key(), self.access_token, self.workspace_id)
        return self._client


@contextmanager
def request_access(access: RequestAccess):
    """Used by the auth gate around one request. Leaves any trusted scope of the caller behind."""
    t1 = _request_access.set(access)
    t2 = _service_scope.set(None)
    try:
        yield access
    finally:
        _service_scope.reset(t2)
        _request_access.reset(t1)


def in_request() -> bool:
    return _request_access.get() is not None


# ------------------------------------------------------------------ the service key (trusted scopes only)

@contextmanager
def service_scope(name: str):
    """Run trusted work with the service key: a background job, an admin route or a verified
    external callback. `name` must match an entry of services/service_key_allowlist.py."""
    from services.service_key_allowlist import check_scope
    check_scope(name)
    if name == WORKER_SCOPE and _worker_key.get() not in _worker_keys:
        # the job worker's own scope (claim, retry, release, requeue, its heartbeat): only through
        # worker_calls() with the key the worker holds, never by its name alone (a thread or a fresh
        # context started by a job's code has no key)
        raise ServiceKeyInRequest("the scope job:worker is the job worker's own (worker_calls)")
    t1 = _request_access.set(None)
    t2 = _service_scope.set(name)
    try:
        yield
    finally:
        _service_scope.reset(t2)
        _request_access.reset(t1)


def current_scope() -> str | None:
    return _service_scope.get()


@contextmanager
def bound_job(workspace_id: str, name: str = 'job:bound'):
    """Run one background job for one business (the job worker, feature 1.4): inside, every database
    call goes through a service-key client bound to that business (services/background/job_client.py)."""
    global _jobs_running
    if not workspace_id:
        raise ServiceKeyInRequest('a job needs its business')
    if not str(name).startswith('job:') or name == WORKER_SCOPE:
        raise ServiceKeyInRequest("a bound job runs in a job: scope of its own (not the worker's)")
    with service_scope(name):
        token = _job_binding.set(str(workspace_id))
        with _jobs_lock:
            _jobs_running += 1
        try:
            yield
        finally:
            with _jobs_lock:
                _jobs_running -= 1
            _job_binding.reset(token)


def bound_workspace() -> str | None:
    """The business the running job is bound to (None outside a bound job)."""
    return _job_binding.get()


# ------------------------------------------------------------------ the job worker's own calls
#
# The worker's own functions (WORKER_FUNCTIONS: claim, retry, release, requeue, its heartbeat) take no
# business, so they run with the plain service key in the scope job:worker. That scope opens only for the
# worker itself (VERIFY-2.md, item 1: a helper any code could call let a job's code read B's task and
# claim B's job): the Worker gets a private key when it is made, outside every job and before any job
# runs in the process, and holds it; worker_calls(key) is the only way into the scope. Inside a job every
# client is the job's bound one anyway; a thread or a fresh context that a job's code starts has no key,
# and a key is never issued while a job runs.

WORKER_SCOPE = 'job:worker'


class WorkerKey:
    """Held by the job worker (services/background/worker.py) for its own calls; issued by issue_worker_key()."""
    __slots__ = ('__weakref__',)

    def __repr__(self):
        return '<the job worker key>'


_worker_keys: 'weakref.WeakSet[WorkerKey]' = weakref.WeakSet()
_worker_key: ContextVar['WorkerKey | None'] = ContextVar('kalmex_worker_key', default=None)
_jobs_running = 0
_jobs_lock = Lock()


def issue_worker_key() -> WorkerKey:
    """A key for the job worker's own calls: only outside every job and request, while no job runs here."""
    if _job_binding.get() is not None or _request_access.get() is not None:
        raise ServiceKeyInRequest("the worker's key is for the job worker itself, never inside a job or a request")
    with _jobs_lock:
        if _jobs_running:
            raise ServiceKeyInRequest("the worker's key is issued before any job runs in this process")
        key = WorkerKey()
        _worker_keys.add(key)
    return key


@contextmanager
def worker_calls(key: WorkerKey):
    """The job worker's own calls, with the key it holds: the plain service key in the scope job:worker."""
    if _job_binding.get() is not None:
        raise ServiceKeyInRequest("the job worker's own calls never run inside a job")
    if not isinstance(key, WorkerKey) or key not in _worker_keys:
        raise ServiceKeyInRequest("the scope job:worker is the job worker's own (worker_calls)")
    token = _worker_key.set(key)
    try:
        with service_scope('job:worker'):      # named literally: the service key audit reads every scope
            yield
    finally:
        _worker_key.reset(token)


def _service_credentials() -> tuple[str, str]:
    """The project URL and the service key, for the bound client of a job only."""
    url, key = os.getenv("SUPABASE_URL"), os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set")
    return url, key


_bound_clients: dict = {}


def _bound_client():
    from services.background.job_client import WorkspaceBoundClient
    ws = _job_binding.get()
    client = _bound_clients.get(ws)
    if client is None:
        if len(_bound_clients) > 2000:
            _bound_clients.clear()
        client = _bound_clients[ws] = WorkspaceBoundClient(ws)
    return client


def _count(name: str):
    with _uses_lock:
        _uses[name] += 1


def service_key_uses() -> dict:
    with _uses_lock:
        return dict(_uses)


def reset_service_key_uses():
    with _uses_lock:
        _uses.clear()


def service_client(reason: str | None = None) -> Client:
    """The service-key client. Never inside an API request."""
    if _request_access.get() is not None:
        raise ServiceKeyInRequest('the service key is not available while serving a request')
    scope = reason or _service_scope.get()
    if _job_binding.get() is not None:
        # inside a job every scope name gets the job's bound client: no name opens the plain key to a job's
        # code (the worker makes its own calls outside the job's context, with its key: worker_calls)
        _count(scope or 'job:bound')
        return _bound_client()
    if not scope:
        # Feature 1.2: fail closed. Every reviewed use runs inside a named scope.
        if os.getenv('KALMEX_STRICT_SERVICE_SCOPE', '1') != '0':
            raise ServiceKeyInRequest('service key used outside any named scope')
        scope = 'unscoped'
        logger.warning('service key used outside a named scope (KALMEX_STRICT_SERVICE_SCOPE=0)')
    _count(scope)
    return _service_client()


LOOKUPS = {
    'vault': 'the workspace whose stored secret has this keyed hash (workspace_secrets.user_id, lookup_hash)',
    'connections': 'the workspace whose non-secret connection setting has this value (an account id, an address)',
    'call': 'the workspace of one phone call row (kalmex_calls.user_id by id)',
}


def lookup_client(purpose: str) -> Client:
    """The service key for a callback's ROUTING LOOKUP only (feature 1.3, scope 'lookup:<purpose>'):
    finding the one workspace a caller belongs to before verifying it with that workspace's secret.
    Never inside a person's request; the purposes are reviewed in LOOKUPS and in the allowlist."""
    if purpose not in LOOKUPS:
        raise ServiceKeyInRequest(f'{purpose!r} is not a reviewed lookup')
    return service_client(f'lookup:{purpose}')


def _service_client() -> Client:
    global _client
    if _client is not None:
        return _client
    with _client_lock:
        if _client is not None:
            return _client
        url = os.getenv("SUPABASE_URL")
        key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
        if not url or not key:
            raise RuntimeError("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set")
        from supabase.lib.client_options import SyncClientOptions
        from services import db_retry

        # Supabase's default HTTP/2 connection retained a received GOAWAY and
        # failed unrelated auth, notices and task requests thereafter. HTTP/1.1
        # keeps independent pooled connections, including across worker threads.
        # The one rule for a slow database (services/db_retry.py) sits under every client: a read is asked
        # again, a write only when its caller says it names its own id; nothing else retries here.
        # Retire idle service sockets before the 5 s gateway close, which otherwise
        # races a quiet worker's next claim. Active traffic still reuses the pool.
        transport = db_retry.http_client(max_connections=40, max_keepalive=20, keepalive_expiry=4.0)
        try:
            _client = create_client(
                url, key, options=SyncClientOptions(httpx_client=transport)
            )
        except Exception:
            transport.close()
            raise
    return _client


def derived_secret(purpose: bytes) -> bytes | None:
    """Derive a purpose-specific secret without exposing the service key to its caller."""
    import hashlib
    import hmac
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    return hmac.new(key.encode(), purpose, hashlib.sha256).digest() if key else None


def get_supabase() -> Client:
    scoped = _operation_client.get()
    if scoped is not None:
        return scoped
    access = _request_access.get()
    if access is not None:
        return access.client()
    return service_client()
