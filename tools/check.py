"""One command for every check of Kalmex Core 0. The workflow .github/workflows/tests.yml runs these steps.

    python tools/check.py                         # everything
    python tools/check.py --only secrets,db
    python tools/check.py --history               # the secret scan reads the whole git history
    python tools/check.py --only backend --shard 1/2
    python tools/check.py --only db,isolation --shard 1/4   # a quarter of the database tests (they take hours in one go)
    python tools/check.py --only suite-green      # strict serial suites
    python tools/check.py --only frontend-suite   # strict frontend suite only
    python tools/check.py --only flood           # five minutes, backend/database on at most two CPUs

Steps (each prints its own summary; the run fails if any step fails):
  secrets    gitleaks + credential patterns + .env checks      tools/guards/secret_scan.py
  shipped    the published source is complete: package.json scripts and document links   tools/shipped_check.py
  db         migrations, repeat/interrupted runs, pgvector, backend smoke on a fresh database
  isolation  every isolation test in db/tests (file name with "isolation", or marked `isolation`), each
             file in its own process: one account or workspace never reads another's data
  backend    every backend test file
  lint       eslint over the web app (errors only)
  frontend   every frontend *.test.mjs file, and the production build
  kit        the interface kit (packages/kalmex-ui): logic tests, screen guard, browser checks (these
             need a graphics card; CI skips them, see KALMEX_KIT_BROWSER)
  frontend-suite  every frontend test in one invocation, with any failure blocking the check
  suite-green  strict serial backend, database and frontend suites
  flood      five minutes of requests from many businesses at once (a machine of its own)
A checkout of the maintainers has steps for their own files beside these (check_ours.py); the published source has none of
them.

Known failures (tools/known-failures.json) fail on the original code base too. They are listed per test,
not per file: a file whose failing tests are all on its list is reported and passes; any other failing
test in it fails the run. A listed file that passes again fails the run too, until its entry is removed,
so the list only shrinks. A test file that fails under parallel load is retried once on its own.
A full check writes backend and frontend file times to .local-checks/test-times.json and fails files that take more
than half their limit.

Requirements: Python with backend/requirements.txt, backend/requirements-dev.txt and db/requirements.txt;
Node 20+ (Node 24 for full checks, suite-green and frontend-suite) with `npm ci` done in frontend/ and packages/kalmex-ui/.
Chrome or Edge for the kit browser checks.

Settings (environment variables):
  KALMEX_GITLEAKS           full path to the gitleaks executable. Without it gitleaks is looked for on
                            PATH and in tools/gitleaks next to the repo folder. --history FAILS (exit
                            code 2, before anything else runs) when gitleaks cannot be found; a plain
                            run warns and runs the pattern scan only.
  KALMEX_REQUIRE_GITLEAKS   1 = a plain run also fails without gitleaks (CI).
  KALMEX_PG_BIN             PostgreSQL bin folder (initdb, pg_ctl, postgres) whose server has pgvector;
                            default: the pgserver package (PostgreSQL 16.2, pgvector 0.6.2). On Windows,
                            db/pgvector_windows.py prepares PostgreSQL 16 with pgvector 0.8.0.
  KALMEX_POSTGREST_BIN      the PostgREST executable (backend smoke, isolation).
  KALMEX_DB_TESTS_REQUIRED  1 = no database is a failure, not "pending" (CI).
  KALMEX_PGVECTOR_REQUIRED  1 = a pgvector older than the live database's is a failure (CI).
  KALMEX_ISOLATION_REQUIRED 1 = finding no isolation test is a failure (CI).
  KALMEX_TEST_TIMEOUT       seconds one database test may take (default 1200, 0 = no limit): a test that runs
                            longer prints the stack of every thread and ends its run with exit code 3, so a
                            check that waits for an answer under load cannot hang the run (db/tests/conftest.py).
  KALMEX_SLOWER             how many times longer a backend or screen test file may take than the usual 5 minutes
                            (default 1, on CI 3): for a slow computer, for example KALMEX_SLOWER=3.
  KALMEX_JOURNEYS_REQUIRED  1 = a missing browser fails the kit browser checks instead of leaving them pending (CI).
  KALMEX_BROWSER            Chrome or Edge executable for the kit checks.
  KALMEX_KIT_BROWSER        0 = skip the kit's 60 browser checks (CI: its runners have no graphics card, so the
                            frame-rate and WebGL checks cannot pass there; run them on a machine with one).
On GitHub Actions every failure is also written as an annotation and the step table goes to the job summary.
"""
import argparse
import glob
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace


def ours():
    """The maintainers' own steps, in their checkout only: the published source has no such file."""
    path = Path(__file__).with_name('check_ours.py')
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location('check_ours', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ROOT = Path(__file__).resolve().parents[1]
OURS = ours()
PY = sys.executable
KNOWN = json.loads((ROOT / 'tools' / 'known-failures.json').read_text(encoding='utf-8'))
STEPS = OURS.STEPS if OURS else ['secrets', 'shipped', 'db', 'isolation', 'backend', 'lint', 'frontend', 'kit']
# steps that need a machine of their own, run only when named (`--only flood`; CI runs each on its own runner):
# the strict five-minute flood (db/load/test_flood.py); the whole check runs its short version
OWN_MACHINE_STEPS = ['flood']
# steps run only when named: the strict suites, whole, for the daily and the merge check
NAMED_STEPS = ['suite-green', 'frontend-suite']
# A time limit ends a file that hangs. It must not end honest work on a slow machine: GitHub's machine for a private
# repository has one physical core, and the longest screen files need more than twice their usual time there.
SLOWER = float(os.getenv('KALMEX_SLOWER') or (3 if os.getenv('CI') else 1))
FILE_TIMEOUT = 300 * SLOWER
FRONTEND_TEST_TIMEOUT = int(300000 * SLOWER)
STRICT_PYTEST = ['-u', '-m', 'pytest', '-q', '-p', 'no:cacheprovider', '-rfEs',
                 '-o', 'faulthandler_timeout=120']
NODE_TIMING_REPORTER = Path(__file__).with_name('test-times-reporter.mjs').resolve().as_uri()
CLEAN_ENV_KEYS = ('PATH', 'HOME', 'LANG', 'LC_ALL', 'SYSTEMROOT', 'TEMP', 'TMP', 'USERPROFILE', 'HOMEDRIVE',
                  'HOMEPATH', 'APPDATA', 'LOCALAPPDATA', 'PROGRAMDATA', 'PROGRAMFILES', 'COMSPEC', 'PATHEXT', 'WINDIR')
ON_GITHUB = os.getenv('GITHUB_ACTIONS') == 'true'
NPX = 'npx.cmd' if os.name == 'nt' else 'npx'
ISOLATION_MARK = ['-o', 'markers=isolation: one account or workspace never reads another one\'s data']
# How a failing test names itself: pytest summary, unittest, node:test, and the hand-written checkers.
FAIL_LINES = [
    re.compile(r'^(?:FAILED|ERROR) [^\s:]+::(\S+)', re.M),
    re.compile(r'^(?:FAIL|ERROR): (\w+) \(', re.M),
    re.compile(r'^\s*\u2716 (.+?) \(\d+(?:\.\d+)?m?s\)\s*$', re.M),
    re.compile(r'^\s*FAIL(?:ED \d+:|:)?\s+(\S.*?)\s*$', re.M),
]


def clean_env(**extra):
    env = {k: v for k, v in os.environ.items() if k in CLEAN_ENV_KEYS}
    env.update(PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1', KALMEX_SLOWER=f'{SLOWER:g}', **extra)
    return env


def annotate(kind, title, msg, file=None):
    if ON_GITHUB:
        msg = msg.replace('%', '%25').replace('\r', '').replace('\n', '%0A')
        where = f' file={file},' if file else ' '
        print(f'::{kind}{where}title={title}::{msg}', flush=True)


def shown(capture) -> str:
    """What a held back command printed (the maintainers' checkout takes its settings out of it)."""
    if OURS:
        return OURS.scrubbed(capture)
    capture.seek(0)
    return capture.read().decode('utf-8', 'replace')


def step(title, cmd, *, exit_status=None, failure_output=None, **kw):
    """Run one command. With a list as `failure_output` what it prints is held back, shown whole at its end, and kept in the
    list when it fails."""
    print(f'\n=== {title}', flush=True)
    cwd = kw.pop('cwd', ROOT)
    try:
        if failure_output is None:
            r = subprocess.run(cmd, cwd=cwd, **kw)
        else:
            with tempfile.TemporaryFile() as capture:
                r = None
                try:
                    r = subprocess.run(cmd, cwd=cwd, stdout=capture, stderr=subprocess.STDOUT, **kw)
                finally:
                    if r is None or r.returncode:
                        output = shown(capture)
                        failure_output.append(f'\n=== {title}\n{output}')
                        print(output, end='', flush=True)
                    else:
                        capture.seek(0)
                        sys.stdout.write(''.join(line.decode('utf-8', 'replace') for line in capture))
                        sys.stdout.flush()
    except subprocess.TimeoutExpired as exc:
        print(f'check failed: {title} (timeout after {exc.timeout:g} s)', flush=True)
        annotate('error', 'check failed', f'{title}: timeout after {exc.timeout:g} s')
        return False
    if exit_status is not None:
        exit_status(r.returncode)
    if r.returncode != 0:
        print(f'check failed: {title} (exit {r.returncode})', flush=True)
        annotate('error', 'check failed', f'{title}: failed (exit {r.returncode})')
    return r.returncode == 0


def backend_command(path):
    """Discover every named test, with collection coverage; keep assertion-only scripts isolated."""
    if str(ROOT / 'backend') not in sys.path:
        sys.path.insert(0, str(ROOT / 'backend'))
    from tests.guard_commands import command
    cmd = command(path, PY)
    if cmd[1:3] == ['-m', 'pytest']:
        return cmd[:3] + ['-rfE', '-p', 'no:cacheprovider', '-p', 'tests.guard_collection'] + cmd[3:]
    # a script-style file runs in the same offline test world as the pytest files (backend/tests/offline_world.py)
    return [cmd[0], str(ROOT / 'backend' / 'tests' / 'offline_world.py'), *cmd[1:]]


def failing_names(output: str) -> set:
    names = set()
    for pattern in FAIL_LINES:
        names.update(m.group(1).strip() for m in pattern.finditer(output))
    return {n for n in names if n and not n.lower().startswith('failing tests')}


def known_entry(table: dict, name: str):
    entry = table.get(name)
    if not entry or (entry.get('platforms') and sys.platform not in entry['platforms']):
        return None
    return entry


def classify(ok: bool, output: str, entry):
    """-> ('pass' | 'known' | 'fixed' | 'new', detail)."""
    if ok:
        return ('fixed', 'listed as a known failure but passes now') if entry else ('pass', '')
    if not entry:
        return 'new', ''
    if entry['tests'] == '*':
        return 'known', ''
    names = failing_names(output)
    if not names:
        return 'new', 'failed, but no failing test name could be read from its output'
    unknown = sorted(n for n in names if not any(t in n for t in entry['tests']))
    if unknown:
        return 'new', 'new failing tests: ' + '; '.join(unknown)
    gone = [t for t in entry['tests'] if not any(t in n for n in names)]
    return 'known', (f'listed tests that pass now, shrink the entry: {gone}' if gone else '')


def tests_twice(title, args, **kw):
    """One pytest run; what failed in it runs once more, alone and on a fresh database, as the files of the backend and of
    the screens do (run_files). A pass then counts, and is said. The isolation tests get no second try."""
    with tempfile.TemporaryDirectory(prefix='kalmex-check-') as kept:
        cmd = [PY, '-m', 'pytest', *args, '-o', f'cache_dir={kept}']
        if step(title, cmd, **kw):
            return True
        if not step(f'{title}: what failed, once more alone', [*cmd, '--lf', '--lfnf=none'], **kw):
            return False
    print('passed on retry: the tests named above as failed', flush=True)
    annotate('warning', f'{title}: passed on retry', 'a test failed in the full run and passed alone; its name stands in the log')
    return True


def first_failure(out):
    """The part of a test file's output that says what failed: from its list of failing tests on, or its end."""
    lines = [line for line in out[out.find('failing tests') if 'failing tests' in out else 0:].splitlines()
             if line.strip() and 'node:internal' not in line]
    return '\n'.join(line[:300] for line in (lines[:14] if 'failing tests' in out else lines[-14:]))


def run_files(files, make_cmd, cwd, env, workers, retry):
    def one(f):
        started = time.monotonic()
        try:
            r = subprocess.run(make_cmd(f), cwd=cwd, env=env, capture_output=True, timeout=FILE_TIMEOUT)
            ok = r.returncode == 0
            out = (r.stdout + r.stderr).decode('utf-8', 'replace')
        except subprocess.TimeoutExpired as exc:
            ok = False
            out = f'TIMEOUT after {FILE_TIMEOUT:g} s\n'
            out += ((exc.stdout or b'') + (exc.stderr or b'')).decode('utf-8', 'replace')
        return f, ok, out, time.monotonic() - started

    with ThreadPoolExecutor(workers) as ex:
        results = {f: (ok, out, [seconds]) for f, ok, out, seconds in ex.map(one, files)}
    if retry:
        for f in [f for f, (ok, _, _) in results.items() if not ok]:   # once more, alone
            _, ok, out, seconds = one(f)
            if ok:      # a second try that passes can still hide a fault: say why the first one failed
                print(f'--- PASSED ON RETRY {Path(f).name}, the first try said:\n{first_failure(results[f][1])}', flush=True)
            results[f] = (ok, out, [*results[f][2], seconds])
    return results


def suite(title, files, make_cmd, cwd, env, known, workers, label, file_root):
    print(f'\n=== {title}', flush=True)
    t0 = time.time()
    results = run_files(files, make_cmd, cwd, env, workers, retry=True)
    counts = {'pass': 0, 'known': 0, 'fixed': 0, 'new': 0}
    notes, flaky = [], []
    for f, (ok, out, attempts) in sorted(results.items()):
        name = label(f)
        kind, detail = classify(ok, out, known_entry(known, name))
        counts[kind] += 1
        if ok and len(attempts) > 1:
            flaky.append(name)
        if kind == 'new':
            print(f'--- NEW FAILURE {name} {detail}\n{out[-1500:]}')
            annotate('error', f'{title}: new failure', f'{name}: {detail or out[-400:]}',
                     (file_root / name).relative_to(ROOT).as_posix())
        elif kind == 'fixed':
            print(f'--- KNOWN FAILURE PASSES NOW {name}: remove it from tools/known-failures.json')
            annotate('error', f'{title}: a known failure passes', f'{name} passes now: remove it from tools/known-failures.json')
        elif detail:
            notes.append(f'{name}: {detail}')
    print(f'{counts["pass"]} / {len(results)} passed in {time.time() - t0:.0f}s; known failures (pre-existing): '
          f'{counts["known"]}; passed on retry: {flaky or "none"}; NEW failures: {counts["new"]}; '
          f'known failures that pass now: {counts["fixed"]}')
    for n in notes:
        print('  note:', n)
    return counts['new'] == 0 and counts['fixed'] == 0


def write_test_times(timings):
    path = ROOT / '.local-checks' / 'test-times.json'
    path.parent.mkdir(exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as output:
            temp = Path(output.name)
            json.dump(timings, output, indent=2, sort_keys=True)
            output.write('\n')
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    print(f'test times: {len(timings)} files in {path.relative_to(ROOT).as_posix()}', flush=True)


def test_time_budget(timings):
    slow = False
    for path, entry in sorted(timings.items()):
        seconds, limit = max(entry['attempt_seconds']), entry['limit_seconds']
        if seconds > limit / 2:
            print(f'test time budget exceeded: {path} took {seconds:.2f} s (half of {limit:g} s)', flush=True)
            slow = True
    return not slow


def shard(files, spec):
    if not spec:
        return files
    k, n = (int(x) for x in spec.split('/'))
    return [f for i, f in enumerate(sorted(files)) if i % n == k - 1]


def database_files(spec):
    """What the database step gives pytest: the folder, or the files of one part."""
    if not spec:
        return ['db/tests']
    return shard([p.relative_to(ROOT).as_posix() for p in (ROOT / 'db' / 'tests').rglob('test_*.py')
                  if 'isolation' not in p.name], spec)


def isolation_files():
    return [p for p in sorted((ROOT / 'db' / 'tests').rglob('test_*.py'))
            if 'isolation' in p.name or re.search(r'mark\.isolation\b', p.read_text(encoding='utf-8'))]


def browser_path():
    for c in [os.getenv('KALMEX_BROWSER'), 'C:/Program Files/Google/Chrome/Application/chrome.exe',
              'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
              'C:/Program Files/Microsoft/Edge/Application/msedge.exe', '/usr/bin/google-chrome',
              '/usr/bin/chromium', '/usr/bin/chromium-browser',
              '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome']:
        if c and Path(c).exists():
            return c
    return None


def frontend_test_files(frontend):
    return sorted(str(p) for p in frontend.rglob('*.test.mjs') if 'node_modules' not in p.parts and 'dist' not in p.parts)


def record_suite_times(timings, cwd, seconds_by_file, limit):
    for file, seconds in seconds_by_file.items():
        path = (cwd / file).relative_to(ROOT).as_posix()
        timings[path] = {'attempt_seconds': [seconds], 'limit_seconds': limit}


def retry_suite_files(timings, cwd, files, make_cmd, env):
    recovered = True
    for file in sorted(files):
        name = (cwd / file).relative_to(ROOT).as_posix()
        entry = timings[name]
        first, = entry['attempt_seconds']
        print(f'--- {name}: attempt 1 FAILED ({first:.2f} s)', flush=True)
        started = time.monotonic()
        ok = step(f'nightly retry: {name}', make_cmd(file), cwd=cwd, env=env,
                  timeout=entry['limit_seconds'])
        elapsed = time.monotonic() - started
        entry['attempt_seconds'].append(elapsed)
        entry['attempt_passed'] = [False, ok]
        print(f'--- {name}: attempt 2 {"PASSED" if ok else "FAILED"} ({elapsed:.2f} s)', flush=True)
        recovered = ok and recovered
    return recovered


def frontend_parts(files):
    """The screen tests drive browsers of their own and take most of the suite's time: they run beside the process that
    holds every other file. The stages of the chat size sweep (exchangeSizeStages.mjs) share one browser sweep only when
    all their files are in one process, in order, so they are a part of their own. In each process the files still share
    one Node process, one after the other, so a leak between files still shows."""
    kind = lambda f: ('sweep' if '.browser.sizes-' in Path(f).name
                      else 'screen' if '.browser.' in Path(f).name or '.walk.' in Path(f).name else 'rest')
    return [part for part in ([f for f in files if kind(f) == k] for k in ('rest', 'sweep', 'screen')) if part]


def frontend_suite(timings, *, retry=False, failure_output=None):
    frontend = ROOT / 'frontend'
    files = frontend_test_files(frontend)
    if not files:
        print('check failed: no frontend tests found', flush=True)
        return False
    env = clean_env()
    if browser := browser_path():
        env['KALMEX_BROWSER'] = browser
    parts = frontend_parts(files)
    if len(parts) == 1:
        return frontend_part(timings, files, 'full frontend suite', env, retry, failure_output)
    failed = [[] for _ in parts]                  # each part's output is held back and shown whole, never mixed
    with ThreadPoolExecutor(len(parts)) as pool:
        ok = list(pool.map(lambda n: frontend_part(
            timings, parts[n], f'full frontend suite, part {n + 1} of {len(parts)}', env, retry, failed[n]),
            range(len(parts))))
    if failure_output is not None:
        failure_output.extend(text for part in failed for text in part)
    return all(ok)


def frontend_part(timings, files, title, env, retry, failure_output=None):
    frontend = ROOT / 'frontend'
    cmd = ['node', '--test', '--test-isolation=none', '--test-concurrency=1',
           f'--test-timeout={FRONTEND_TEST_TIMEOUT}']
    if timings is None:
        return step(title, [*cmd, *files], cwd=frontend, env=env, timeout=1800, failure_output=failure_output)
    with tempfile.TemporaryDirectory() as temp:
        report = Path(temp) / 'node-times.jsonl'
        exits = []
        ok = step(title, [
            *cmd, '--test-reporter=spec', '--test-reporter-destination=stdout',
            f'--test-reporter={NODE_TIMING_REPORTER}', f'--test-reporter-destination={report}', *files,
        ], cwd=frontend, env=env, timeout=1800,
                  **({'exit_status': exits.append} if retry else {}))
        if not report.is_file() or not report.stat().st_size:
            print('check failed: frontend timing report is missing', flush=True)
            return False
        seconds = defaultdict(float)
        failed = set()
        with report.open(encoding='utf-8') as events:
            for event in events:
                if not event.endswith('\n'):
                    break  # The suite watchdog can interrupt the last write.
                file, duration_ms, passed = json.loads(event)
                seconds[file] += duration_ms / 1000
                if not passed:
                    failed.add(file)
        record_suite_times(timings, frontend, seconds, FRONTEND_TEST_TIMEOUT / 1000)
        missing = sorted(set(files) - seconds.keys())
        if missing:
            print('check failed: no frontend test timings for ' +
                  ', '.join(Path(file).relative_to(frontend).as_posix() for file in missing), flush=True)
        if not ok and not missing and retry and exits == [1] and failed:
            return retry_suite_files(timings, frontend, failed, lambda file: [*cmd, file], env)
        return ok and not missing


def backend_suite(timings, workers, shard_spec=None, *, retry=False):
    backend = ROOT / 'backend'
    env = clean_env(PYTHONPATH=str(backend))
    if timings is None:
        files = shard(sorted(str(p) for p in (backend / 'tests').rglob('test_*.py')), shard_spec)
        return suite('backend tests', files, backend_command, backend, env, KNOWN['backend'],
                     workers, lambda f: Path(f).name, backend / 'tests')
    if browser := browser_path():
        env['KALMEX_BROWSER'] = browser
    cmd = [PY, *STRICT_PYTEST, '--tb=short', '-p', 'tests.guard_collection']
    with tempfile.TemporaryDirectory() as temp:
        report = Path(temp) / 'pytest.xml'
        exits = []
        ok = step('suite green: backend', [*cmd, 'tests', '-o', 'junit_family=xunit1', f'--junitxml={report}'],
                  cwd=backend, env=env, timeout=3600,
                  **({'exit_status': exits.append} if retry else {}))
        if not report.is_file():
            print('check failed: backend timing report is missing', flush=True)
            return False
        seconds = defaultdict(float)
        failed = set()
        for case in ET.parse(report).iter('testcase'):
            if file := case.get('file'):
                seconds[file] += float(case.attrib['time'])
            if case.find('failure') is not None or case.find('error') is not None:
                failed.add(file)
        record_suite_times(timings, backend, seconds, FILE_TIMEOUT)
        # A collection error, watchdog, or unattributed failure has no reliable file to retry.
        if not ok and retry and exits == [1] and failed and None not in failed:
            return retry_suite_files(timings, backend, failed, lambda file: [*cmd, file], env)
        return ok


def suite_green(timings, *, retry=False):
    db_settings = {key: os.environ[key] for key in (
        'KALMEX_PG_BIN', 'KALMEX_PG_PORT', 'KALMEX_POSTGREST_BIN', 'KALMEX_TEST_TIMEOUT',
    ) if key in os.environ}
    test_env = clean_env()
    if browser := browser_path():
        test_env['KALMEX_BROWSER'] = browser
    db_env = dict(test_env, **db_settings, KALMEX_DB_TESTS_REQUIRED='1', KALMEX_PGVECTOR_REQUIRED='1')

    backend_ok = backend_suite(timings, 1, retry=retry)
    # The full database run includes the isolation and repeated-migration cases. Its own watchdog
    # bounds each case separately, so the total budget can cover hours on a shared host.
    db_ok = step('suite green: database', [PY, *STRICT_PYTEST, '--tb=line', 'db/tests', *ISOLATION_MARK],
                 env=db_env, timeout=14400)
    frontend_ok = frontend_suite(timings, retry=retry)
    return backend_ok and db_ok and frontend_ok


def run_step(name, a, hist, utf8, timings):
    if OURS and name in OURS.OWN:
        return OURS.run_step(SimpleNamespace(**globals()), name, a, hist, utf8, timings)
    retry = a.nightly
    if name == 'suite-green':
        return suite_green(timings, retry=retry)
    if name == 'frontend-suite':
        return frontend_suite(timings, retry=retry)
    if name == 'secrets':
        return step('secret scan regression tests', [PY, '-m', 'unittest', 'tools.guards.test_secret_scan'],
                    env=utf8) and \
            step('secret scan', [PY, 'tools/guards/secret_scan.py'], env=utf8) and \
            (not a.history or step('... history', [PY, 'tools/guards/secret_scan.py', *hist], env=utf8))
    if name == 'shipped':
        return step('published source: every package.json script and document link is in it',
                    [PY, 'tools/shipped_check.py'], env=utf8)
    if name == 'lint':
        eslint = 'node_modules/eslint/bin/eslint.js'
        if not (ROOT / 'frontend' / eslint).is_file():
            print('check failed: eslint is not installed, run `npm ci` in frontend/', flush=True)
            return False
        return step('lint: undefined names, unused code, hooks', ['node', eslint, '.', '--quiet'],
                    cwd=ROOT / 'frontend')
    if name == 'db':
        first = not a.shard or a.shard.startswith('1/')      # what only reads the files runs once
        # The lock order of a chat, read from the migrations, before any database starts
        locks = not first or step('migrations: the lock order of a chat (db/tools/lock_order.py)',
                                  [PY, 'db/tools/lock_order.py'], env=utf8)
        more = SimpleNamespace(**globals())
        return (not first or not OURS or OURS.before_database(more, utf8)) and \
            tests_twice('database: fresh build, repeat and interrupted runs, schema parity, pgvector, backend smoke',
                        [*database_files(a.shard), '-q', '-rsf', '-m', 'not isolation', '--ignore-glob=*isolation*',
                         *ISOLATION_MARK], env=utf8) and \
            (not first or not OURS or OURS.after_database(more, utf8)) and locks
    if name == 'flood':
        # Strict: five minutes of flood, on a machine nothing else uses
        from cpu_limit import limit_cpus
        cpus = limit_cpus(2)
        print(f'Flood CPU affinity: {cpus}; inherited by the backend, database and load generator', flush=True)
        # PostgREST's GHC runtime needs an explicit capability count on constrained hosts.
        # OS affinity alone does not describe that runtime's worker budget.
        env = dict(utf8, KALMEX_FLOOD_SECONDS=os.getenv('KALMEX_FLOOD_SECONDS') or '300',
                   GHCRTS=f'-N{len(cpus)}')
        return step('the five-minute flood (strict; a machine of its own)',
                    [PY, '-m', 'pytest', 'db/load', '-q', '-s', '-rs', '-p', 'no:cacheprovider'], env=env)
    if name == 'isolation':
        files = shard(isolation_files(), a.shard)
        print(f'\n=== isolation: {len(files)} test files: {[f.name for f in files]}', flush=True)
        if not files:
            required = os.getenv('KALMEX_ISOLATION_REQUIRED') == '1'
            print('no isolation tests found' + (' (KALMEX_ISOLATION_REQUIRED=1: failure)' if required else ''))
            return not required
        results = [step(f'isolation: {f.name}', [PY, '-m', 'pytest', f.relative_to(ROOT).as_posix(), '-q', '-s', '-rs',
                                                 '-p', 'no:cacheprovider', '-W', 'ignore', *ISOLATION_MARK], env=utf8)
                   for f in files]
        return all(results)
    if name == 'backend':
        return backend_suite(timings, a.workers, a.shard, retry=retry)
    if name == 'frontend':
        fe = ROOT / 'frontend'
        node = shutil.which('node')
        files = frontend_test_files(fe)
        if timings is None:
            good = suite('frontend tests', shard(files, a.shard), lambda f: [node, f], fe, clean_env(),
                         KNOWN['frontend'], a.workers, lambda f: Path(f).relative_to(fe).as_posix(), fe)
        else:
            good = frontend_suite(timings, retry=retry)
        if not a.shard or a.shard.startswith('1/'):
            built = step('frontend build', [NPX, 'vite', 'build', '--logLevel', 'warn'], cwd=fe)
            good = built and step('no remote fonts in the built frontend',
                                  [node, 'fontPrivacy.test.mjs', '--dist'], cwd=fe) and good
        return good
    if name == 'kit':
        kit = ROOT / 'packages' / 'kalmex-ui'
        good = step('interface kit: logic tests', ['node', '--test', *sorted(glob.glob(str(kit / 'test' / '*.test.mjs')))],
                    cwd=kit) and step('interface kit: screen guard on the demo', ['node', 'scripts/check-screens.mjs'], cwd=kit)
        browser = browser_path()
        if os.getenv('KALMEX_KIT_BROWSER') == '0':
            print('interface kit browser checks: skipped (KALMEX_KIT_BROWSER=0). They need a real graphics card: '
                  'frame-rate budgets and WebGL time out on CI runners without one. Run them on a machine with '
                  'a GPU: python tools/check.py --only kit')
            return good
        if browser:
            return step('interface kit: browser checks (bundle up to date)', ['node', 'scripts/bundle.mjs', '--check'],
                        cwd=kit) and \
                step('... in headless Chrome', ['node', '--test', '--test-concurrency=1',
                                                *sorted(glob.glob(str(kit / 'test' / 'browser' / '*.test.mjs'))),
                                                *(OURS.SCREEN_TESTS if OURS else ())],
                     cwd=kit, env=dict(os.environ, KALMEX_BROWSER=browser)) and good
        required = os.getenv('KALMEX_JOURNEYS_REQUIRED') == '1'
        print('interface kit browser checks: ' + ('FAILED' if required else 'pending') + ', no Chrome or Edge found')
        return good and not required
    raise ValueError(name)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--only', default=','.join(STEPS))
    ap.add_argument('--history', action='store_true')
    ap.add_argument('--workers', type=int, default=6)
    ap.add_argument('--shard', help='K/N: run only every Nth test file (backend, frontend, db, isolation), starting at K')
    a = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):          # test output carries any character; never crash on it
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass
    asked = [s for s in a.only.split(',') if s]
    unknown_steps = sorted(set(asked) - set(STEPS) - set(OWN_MACHINE_STEPS) - set(NAMED_STEPS))
    if unknown_steps:
        print(f'unknown steps: {unknown_steps}; the steps are {STEPS + OWN_MACHINE_STEPS + NAMED_STEPS}')
        return 2
    if a.shard and {'suite-green', 'frontend-suite'}.intersection(asked):
        ap.error('suite-green and frontend-suite require whole suites and cannot be sharded')
    only = [s for s in STEPS + OWN_MACHINE_STEPS + NAMED_STEPS if s in asked]
    hist = ['--history'] if a.history else []
    if 'secrets' in only and (a.history or os.getenv('KALMEX_REQUIRE_GITLEAKS') == '1'):
        # Fail loudly and first: a history run without gitleaks must never look like a pass.
        sys.path.insert(0, str(ROOT / 'tools' / 'guards'))
        from secret_scan import gitleaks_bin
        exe, problem = gitleaks_bin()
        if not exe:
            print('=' * 78, file=sys.stderr)
            print(f'ERROR: {"--history" if a.history else "KALMEX_REQUIRE_GITLEAKS=1"} needs gitleaks: {problem}.',
                  file=sys.stderr)
            print('No check was run. Set KALMEX_GITLEAKS to the gitleaks executable and run again.', file=sys.stderr)
            print('=' * 78, file=sys.stderr)
            return 2
        print(f'gitleaks: {exe}')
    utf8 = dict(os.environ, PYTHONIOENCODING='utf-8')
    ok, took = {}, {}
    both_suites = 'backend' in only and ('frontend' in only or 'frontend-suite' in only)
    a.nightly = not a.shard and ('suite-green' in only or set(STEPS).issubset(only)
                                 or (both_suites and not (OURS and 'release' in only)))
    timings = {} if a.nightly else None
    for name in only:
        t0 = time.time()
        ok[name] = run_step(name, a, hist, utf8, timings)
        took[name] = time.time() - t0
    if timings:
        write_test_times(timings)
        t0 = time.monotonic()
        ok['test-time-budget'] = test_time_budget(timings)
        took['test-time-budget'] = time.monotonic() - t0
    print('\n=== summary: ' + ', '.join(f'{k} {"ok" if v else "FAILED"} ({took[k]:.0f}s)' for k, v in ok.items()))
    summary = os.getenv('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as f:
            f.write('| check | result | seconds |\n|---|---|---|\n')
            f.writelines(f'| {k} | {"ok" if v else "**FAILED**"} | {took[k]:.0f} |\n' for k, v in ok.items())
    return 0 if all(ok.values()) else 1


if __name__ == '__main__':
    sys.path.insert(0, str(ROOT))
    sys.exit(OURS.main(sys.modules[__name__]) if OURS else main())
