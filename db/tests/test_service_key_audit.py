"""Go / no-go test 3 of feature 1.2: every use of the service key.

The service key passes every database row rule. This test finds every place that can reach it and
checks each against the reviewed allowlist (backend/services/service_key_allowlist.py):

  static   the key is read in exactly one module (services/supabase_client.py); every trusted scope in
           the code names a reviewed category (job, admin, callback, startup); admin and callback scope
           names are the reviewed routes of ROUTE_RULES; no web app file mentions the key; the
           migration runner connects to the database directly (no key);
  runtime  inside an API request the service key cannot be obtained at all (it raises), the database
           client a request gets carries the person's own token, and a run of signed-in routes uses
           the service key 0 times; an unnamed use outside any scope is refused in strict mode, which
           every database test runs in.

Pass: 0 request handlers use the service key; every remaining use is on the allowlist.
"""
import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / 'backend'


def code_files():
    for p in sorted(BACKEND.rglob('*.py')):
        rel = p.relative_to(BACKEND).as_posix()
        if rel.startswith(('tests/', 'scripts/')) or '/tests/' in rel:
            continue
        yield rel, p.read_text(encoding='utf-8')


def test_the_key_is_read_in_one_place_only():
    readers = [rel for rel, src in code_files() if 'SUPABASE_SERVICE_ROLE_KEY' in src]
    print(f'\n[service key] modules that read it: {readers}')
    # runtime_settings.py lists the names of the settings (what is set and what is not), it reads no value
    assert not re.search(r'environ\W+get|getenv', dict(code_files())['services/runtime_settings.py'])
    assert [r for r in readers if r != 'services/runtime_settings.py'] == ['services/supabase_client.py'], readers
    web = [p.relative_to(ROOT).as_posix() for p in (ROOT / 'frontend' / 'src').rglob('*')
           if p.is_file() and p.suffix in ('.js', '.jsx', '.mjs') and re.search(
               r'service_role|SERVICE_ROLE', p.read_text(encoding='utf-8', errors='replace'))]
    assert not web, f'web app files mention the service key: {web}'
    runner = (ROOT / 'db' / 'migrate.py').read_text(encoding='utf-8')
    assert 'SERVICE_ROLE' not in runner


# Scope names built at run time; check_scope() validates them when they are used.
DYNAMIC = {
    ('services/auth.py', 'service_scope', "f'{kind}:{method} {template}'"):
        'the auth gate: kind is admin or callback, and the route must be that kind in ROUTE_RULES',
    ('services/supabase_client.py', 'service_scope', 'name'):
        "bound_job (feature 1.4): the job worker's scope for one job, always job:<kind> (checked there), and the "
        "key it gives is bound to that job's business (services/background/job_client.py)",
}


# Feature 1.4 (VERIFY-2.md, round 3, review 1): a job scope gives the plain service key outside a job's bound
# context, so each job scope is reviewed where it is opened. A job's own code opens none: inside its job every
# scope gives its bound client anyway, and a new place that opens one (a job that names `job:dispatcher` in a
# thread of its own, say) fails here.
JOB_SCOPES = {
    ('services/ai/model_lists.py', "f'job:{JOB_KIND}'"): 'the daily model lists outside the worker (the script, '
                                                          'every business in its own context)',
    ('services/auth.py', "'job:socket_access_events'"): 'the process-wide watcher of membership changes',
    ('services/background/worker.py', "'job:startup'"): "the worker's start-up housekeeping",
    ('services/background/worker.py', "f'job:{key}'"): "the worker's platform services, one scope each",
    ('services/background/worker.py', "'job:dispatcher'"): "the worker's dispatcher (queues every schedule)",
    ('services/feature_flags.py', "'job:feature_flags'"): 'the flags snapshot (the flags tables only)',
    ('services/log_store.py', "'job:service_logs'"): "the EU log copy's writer (the log table only)",
    # S123 - LIVE-L2: the scope job:live_marks of services/service_key_allowlist.py (WORKER_FUNCTIONS, kalmex_live_marks)
    ('services/live/watch.py', "'job:live_marks'"): "the live channel's watcher: one call of kalmex_live_marks a second "
                                                    'for the lines of this process, nothing else',
    ('services/mind/jobs.py', "'job:mind_jobs'"): 'the recovery of background jobs: one call of kalmex_mind_jobs_left, nothing else',
    ('services/task_calendar.py', "'job:task_entries'"): 'the follower of tasks in calendars: one call of kalmex_task_entries_due, nothing else',
    ('services/supabase_client.py', "'job:worker'"): "the worker's own calls, with its key (worker_calls)",
    ('services/usage/ledger.py', "'job:system_usage'"): 'a paid call while no business runs (system spend)',
}


def test_every_trusted_scope_is_reviewed():
    import sys
    sys.path.insert(0, str(BACKEND))
    from services.service_key_allowlist import CATEGORIES
    from services.auth import ROUTE_RULES
    uses = []
    for rel, src in code_files():
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, (ast.Name, ast.Attribute)):
                name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr
                if name == 'service_scope' and node.args:
                    arg = node.args[0]
                    text = ast.get_source_segment(src, arg)
                    uses.append((rel, node.lineno, name, text))
                if name == 'service_client' and rel != 'services/supabase_client.py':
                    uses.append((rel, node.lineno, name, ast.get_source_segment(src, node)))
    print('\n[service key] trusted scopes in the code:')
    problems = []
    for rel, line, name, text in uses:
        print(f'  {rel}:{line} {name}({text})')
        if (rel, name, text) in DYNAMIC:
            continue
        literal = re.match(r"""^f?['"]([a-z]+):""", text or '')
        if name == 'service_client':
            if rel != 'services/tenancy.py':
                problems.append(f'{rel}:{line} calls service_client directly')
            continue
        if not literal or literal.group(1) not in CATEGORIES:
            problems.append(f'{rel}:{line} scope {text} has no reviewed category')
        elif literal.group(1) == 'job' and (rel, text) not in JOB_SCOPES:
            problems.append(f'{rel}:{line} job scope {text} is not reviewed for this file (JOB_SCOPES)')
    assert not problems, problems
    # the gate's admin and callback scopes are exactly the reviewed routes
    kinds = {k: r['kind'] for k, r in ROUTE_RULES.items()}
    print(f"[service key] admin routes: {sum(1 for v in kinds.values() if v == 'admin')}, "
          f"verified callbacks: {sum(1 for v in kinds.values() if v == 'callback')}")
    for key, rule in ROUTE_RULES.items():
        if rule['kind'] == 'callback':
            assert len(rule.get('why', '')) > 20, f'{key}: a callback needs its verification written down'
    # every callback is reviewed in the allowlist: how it verifies its caller and which workspace it
    # writes into (the decision recorded in services/service_key_allowlist.py)
    from services.service_key_allowlist import CALLBACKS
    callbacks = {k for k, v in kinds.items() if v == 'callback'}
    assert callbacks == set(CALLBACKS), (callbacks ^ set(CALLBACKS))
    for key, review in CALLBACKS.items():
        assert len(review.get('verifies', '')) > 20 and len(review.get('workspace', '')) > 10, key


# Feature 1.4 (VERIFY-2.md, item 1): a job's code runs in its business's bound context, where every client is
# the job's own. A thread or a fresh context it started itself would leave that context, so they start only in
# these reviewed places, none of them a job's code; a new one is a reviewed change.
FRESH_CONTEXTS = {
    'services/source_validation.py': 'opens uploaded pictures, two at a time: only the bytes go in, nothing there names a '
                                      'business, a person or the database',
    'services/workspace_check.py': 'bounded diagnostics pool: every call runs in copy_context(), retaining '
                                   'the request token and job binding; no trusted scope is opened',
    'services/chat_pdf.py': 'the two PDF readers: each starts one process on the given bytes and waits (no database, no token, '
                            'no scope)',
    'main.py': 'the job worker inside the web process (KALMEX_WORKER_INLINE), in a context of its own',
    'services/auth.py': 'the process-wide watcher of membership changes (scope job:socket_access_events)',
    'services/background/worker.py': 'the job worker: a clean context per job (then bound to its business), '
                                     'one per platform service',
    'services/feature_flags.py': 'the flags refresh thread (scope job:feature_flags, the flags table only)',
    'services/db_retry.py': 'a timer gives back our own place of a lost database call after 20 s: a counter in memory, no '
                            'database, no token, no scope (S18.351, read 14 Dec)',
    'services/logs.py': "the error tracker's sending thread (no database)",
    'services/log_store.py': "the EU log copy's writer thread (scope job:service_logs, the log table only)",
    'services/live/watch.py': "the live channel's watcher task (scope job:live_marks, kalmex_live_marks only), started "
                              "like the access watch of services/auth.py, never inside one person's request",
    'services/agent/evidence/values.py': 'warms the value grammar tables of a language in memory (no database, no request token)',
    'services/agent/evidence/zones.py': 'warms the time-zone name tables of a language in memory (no database, no request token)',
    'services/ai/local_check.py': "the check of a model on the person's own computer: its thread runs in copy_context(), so "
                                  'it holds that person\'s token and opens no trusted scope (read 14 Dec)',
    'services/brain/conversation.py': "the settlers' pool closes a finished answer's hold in copy_context(), the writer's "
                                      'own context; it opens no trusted scope (S18.320, read 14 Dec)',
    'voice_worker/safe_logs.py': "the voice worker's log forwarding threads (its own process, no service key)",
}
STARTERS = {
    'threading': {'Thread', 'Timer'}, 'contextvars': {'Context', 'copy_context'},
    '_thread': {'start_new_thread', 'start_new'}, 'multiprocessing': {'Process', 'Pool'},
    'multiprocessing.pool': {'Pool', 'ThreadPool'}, 'multiprocessing.dummy': {'Pool', 'Process'},
    'concurrent.futures': {'ThreadPoolExecutor', 'ProcessPoolExecutor'},
    'concurrent.futures.thread': {'ThreadPoolExecutor'}, 'concurrent.futures.process': {'ProcessPoolExecutor'},
}
# loop methods that take a context of the caller's choosing (a fresh or a saved one)
CONTEXT_TAKERS = {'create_task', 'call_soon', 'call_soon_threadsafe', 'call_later', 'call_at', 'run'}


def fresh_context_starts(src: str) -> list[int]:
    """Lines that start a raw thread, a process, an executor or a fresh context, in every import form (a module
    or a submodule imported whole or by name, an alias, a class that subclasses one of them), and calls that
    hand the loop a context of their own. asyncio.to_thread and create_task without a context copy the
    caller's context, so they keep a job's binding: not listed."""
    tree = ast.parse(src)
    parents = {m.rsplit('.', i)[0] for m in STARTERS for i in range(m.count('.') + 1)}
    modules, names = {}, {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name in parents:
                    modules[a.asname or a.name] = a.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            for a in node.names:
                if a.name in STARTERS.get(node.module, ()):
                    names[a.asname or a.name] = node.module
                elif f'{node.module}.{a.name}' in parents:
                    modules[a.asname or a.name] = f'{node.module}.{a.name}'

    def module_of(expr) -> str:
        """The module a dotted expression names (`cf.thread` with `import concurrent.futures as cf`)."""
        parts = ast.unparse(expr).split('.')
        for i in range(len(parts), 0, -1):
            head = '.'.join(parts[:i])
            if head in modules:
                return '.'.join([modules[head], *parts[i:]])
        return ''

    def starter(expr) -> bool:
        if isinstance(expr, ast.Name):
            return expr.id in names
        return isinstance(expr, ast.Attribute) and expr.attr in STARTERS.get(module_of(expr.value), ())
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and any(starter(base) for base in node.bases):
            lines.append(node.lineno)
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if starter(f) or (isinstance(f, ast.Attribute) and f.attr == 'run_in_executor'):
            lines.append(node.lineno)
        elif isinstance(f, ast.Attribute) and f.attr in CONTEXT_TAKERS and any(k.arg == 'context' for k in node.keywords):
            lines.append(node.lineno)
    return sorted(set(lines))


def test_only_the_worker_holds_its_key_and_threads_start_only_in_reviewed_places():
    """The static half of the worker's key (services/supabase_client.py, worker_calls): the scope job:worker is
    named in the client module only, its key is issued and used by the job worker only, and no job's code
    starts a thread or a fresh context (where it could name another scope outside its business's context)."""
    assert fresh_context_starts('import threading\nthreading.Thread(target=print).start()\n') == [2]
    assert fresh_context_starts('from contextvars import Context as C\nC().run(print)\n') == [2]
    assert fresh_context_starts('import asyncio\nasyncio.get_event_loop().run_in_executor(None, print)\n') == [2]
    assert fresh_context_starts('import concurrent.futures as cf\ncf.ThreadPoolExecutor(2)\n') == [2]
    assert fresh_context_starts('import asyncio\nasyncio.to_thread(print)\n') == []
    assert fresh_context_starts('class Context:\n    pass\nContext()\n') == []
    # every form the round 3 check found missing (VERIFY-2.md): a submodule by name, a submodule imported whole,
    # a pool of multiprocessing, a subclass of Thread; and a context handed to the loop
    assert fresh_context_starts('from concurrent.futures.thread import ThreadPoolExecutor\nThreadPoolExecutor(2)\n') == [2]
    assert fresh_context_starts('from concurrent.futures import thread\nthread.ThreadPoolExecutor(2)\n') == [2]
    assert fresh_context_starts('import concurrent.futures\nconcurrent.futures.thread.ThreadPoolExecutor(2)\n') == [2]
    assert fresh_context_starts('import multiprocessing.pool\nmultiprocessing.pool.ThreadPool(2)\n') == [2]
    assert fresh_context_starts('from multiprocessing.dummy import Pool\nPool(2)\n') == [2]
    assert fresh_context_starts('import threading\nclass T(threading.Thread):\n    pass\n') == [2]
    assert fresh_context_starts('import asyncio\nasyncio.get_running_loop().create_task(f(), context=c)\n') == [2]
    starts, key_users, scope_namers = {}, [], []
    for rel, src in code_files():
        found = fresh_context_starts(src)
        if found:
            starts[rel] = found
        # the worker's key, its registry and its own calls: the client module and the job worker only
        if re.search(r'\b(issue_worker_key|worker_calls|_worker_keys|_worker_key|WorkerKey|own_calls)\b', src) \
                and rel not in ('services/supabase_client.py', 'services/background/worker.py'):
            key_users.append(rel)
        # a Worker is made only by the worker process and the web process's inline worker
        made = [n.lineno for n in ast.walk(ast.parse(src)) if isinstance(n, ast.Call) and (
            (isinstance(n.func, ast.Name) and n.func.id == 'Worker') or
            (isinstance(n.func, ast.Attribute) and n.func.attr == 'Worker'))]
        if made and rel not in ('worker.py', 'main.py'):
            key_users.append(f'{rel}: a Worker made at line {made[0]}')
        if re.search(r"""['"]job:worker['"]""", src) and rel != 'services/supabase_client.py':
            scope_namers.append(rel)
    print(f'\n[service key] threads and fresh contexts: {starts}')
    unreviewed = {k: v for k, v in starts.items() if k not in FRESH_CONTEXTS}
    assert not unreviewed, f'a thread or a fresh context outside the reviewed places: {unreviewed}'
    assert not key_users, f"the worker's key used outside the job worker: {key_users}"
    assert not scope_namers, f'the scope job:worker named outside services/supabase_client.py: {scope_namers}'


def test_a_request_cannot_reach_the_service_key(app_stack):
    from services import supabase_client as db
    with db.request_access(db.RequestAccess('a-person-token', 'a-workspace', '/x')):
        with pytest.raises(db.ServiceKeyInRequest):
            db.service_client()
        client = db.get_supabase()
        assert isinstance(client, db.ScopedClient) and client.access_token == 'a-person-token'
        assert client.headers['Authorization'] == 'Bearer a-person-token'
        assert client.headers['X-Kalmex-Workspace'] == 'a-workspace'
    with pytest.raises(Exception):
        from services.service_key_allowlist import check_scope
        check_scope('anything:else')
    import os
    saved = os.environ.pop('KALMEX_STRICT_SERVICE_SCOPE', None)
    try:
        with pytest.raises(db.ServiceKeyInRequest):
            db.service_client()                   # outside any named scope: refused by default
    finally:
        if saved is not None:
            os.environ['KALMEX_STRICT_SERVICE_SCOPE'] = saved


def test_signed_in_routes_use_the_service_key_zero_times(app_stack):
    from services import supabase_client as db
    s = app_stack
    person, ws = s.owner_with_workspace('Audit Business')
    db.reset_service_key_uses()
    paths = ['/background/jobs', '/background/schedules', '/background/settings', '/usage', '/history/threads',
             '/history/results', '/chats', '/account/me', '/workspaces', '/usage/ledger']
    statuses = {}
    for path in paths:
        statuses[path] = s.call('GET', path, person.token, ws).status_code
    r = s.call('POST', '/brain/v2/chats', person.token, ws)
    statuses['POST /brain/v2/chats'] = r.status_code
    # the process-wide watcher of membership changes (a reviewed job, never part of a request) may poll
    # while sockets of earlier tests are still open
    uses = {k: v for k, v in db.service_key_uses().items() if k != 'job:socket_access_events'}
    print(f'\n[service key] signed-in requests: {statuses}; service key uses: {uses}')
    assert all(v < 500 for v in statuses.values()), statuses
    assert uses == {}, uses
    # an admin route and a callback use it only under their reviewed names
    db.reset_service_key_uses()
    r = s.call('POST', '/admin/vault/check', headers={'X-Admin-Token': s.admin_token})
    assert r.status_code == 200, r.text
    names = set(db.service_key_uses())
    print(f'[service key] admin route uses: {sorted(names)}')
    assert names and all(n.startswith(('admin:', 'job:')) for n in names), names
