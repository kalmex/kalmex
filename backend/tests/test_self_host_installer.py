"""Local checks of secret generation, compose topology and fail-closed upgrades."""
import ast
import importlib.util
import json
import shlex
import tarfile
import io
from urllib.parse import unquote, urlsplit

from pathlib import Path
import re
import socket
import os
import shutil
import subprocess
import sys
import pytest
ROOT = Path(os.environ.get('KALMEX_TEST_UNPACKED_SOURCE') or Path(__file__).resolve().parents[2]).resolve()
sys.path.insert(0, str(ROOT))

from tools.self_host import cli, maintenance, restore_messages as messages, restore_switch
from tools.self_host.restore_state import read_state
from tools.self_host.check_logs import clean
spec = importlib.util.spec_from_file_location('bootstrap', ROOT / 'deploy/self-host/bootstrap.py')
bootstrap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bootstrap)


def guide_states(tmp_path):
    from dataclasses import replace

    suffix = '012345abcdef'
    states = {}
    for name in ('empty', 'installed', 'invalid_journal', 'journal_only', 'journal_staged',
                 'journal_archived', 'staged', 'archived', 'pending_only', 'stage_database_only',
                 'locked_empty', 'locked_installed', 'missing_installation'):
        secrets_root = tmp_path / name / 'secrets'
        storage = tmp_path / name / 'storage'
        secrets_root.mkdir(parents=True)
        storage.mkdir()
        if name in ('installed', 'journal_only', 'journal_staged', 'staged', 'locked_installed',
                    'stage_database_only'):
            (secrets_root / 'installation.json').touch()
        if name.startswith('journal_'):
            (secrets_root / restore_switch.JOURNAL).write_text(json.dumps({
                'id': suffix, 'phase': 'switching', 'decision': None,
            }))
        if name in ('journal_staged', 'journal_archived', 'staged'):
            (secrets_root / ('.restore-' + suffix)).mkdir()
            (storage / ('.restore-' + suffix)).mkdir()
            if name != 'journal_archived':
                (secrets_root / ('.restore-' + suffix) / 'installation.json').touch()
                (storage / ('.restore-' + suffix) / 'file-hashes.json').touch()
        if name in ('archived', 'journal_archived'):
            (secrets_root / ('previous-' + suffix)).touch()
        if name == 'pending_only':
            (secrets_root / '.restore-journal.tmp').touch()
        if name == 'missing_installation':
            (secrets_root / 'db.env').touch()
        if name == 'invalid_journal':
            (secrets_root / restore_switch.JOURNAL).touch()
        disk = read_state(secrets_root, storage, lock_held=name.startswith('locked_'))
        states[name] = replace(disk, staged_database=True) if name == 'stage_database_only' else disk
    return states


@pytest.mark.skipif(os.name == 'nt', reason='service probes run on Linux only')
def test_service_probes_started_together_do_not_see_each_other(tmp_path):
    import fcntl
    from tools.self_host.restore_state import LOCK, probe_lock
    lock = tmp_path / LOCK
    lock.touch()
    with lock.open('rb') as other_probe:
        fcntl.flock(other_probe, fcntl.LOCK_SH | fcntl.LOCK_NB)
        assert probe_lock(lock) is False
    with restore_switch.maintenance_lock(tmp_path):
        assert probe_lock(lock) is True
    assert probe_lock(lock) is False


def test_recovery_guide_covers_the_message_catalog(tmp_path):
    guide = (ROOT / 'docs/self-host/RECOVERY.md').read_text(encoding='utf-8')
    rows = []
    for line in guide.splitlines():
        if not line.startswith('|') or line in ('| What Kalmex reports | What to do |', '| --- | --- |'):
            continue
        row = re.fullmatch(r'\| <a id="([a-z-]+)"></a>([^|]+) \| ([^|]+) \|', line)
        assert row, line
        rows.append(row.groups())
    expected = {key.replace('_', '-'): entry['text'] for key, entry in messages.CATALOG.items()}
    assert len(rows) == len({key for key, _, _ in rows}), 'Duplicate recovery row id'
    assert len(expected) == len(set(expected.values())), 'Duplicate owner-visible line'
    assert {key: text for key, text, _ in rows} == expected
    assert not re.search(r'contact\s+support', guide, re.IGNORECASE)

    states = guide_states(tmp_path)
    for key, text, step in rows:
        assert step.strip()
        if 'RECOVERY.md#' in text:
            assert text.endswith(f'RECOVERY.md#{key}.')
        applicable = messages.CATALOG[key.replace('-', '_')]['states']
        assert applicable and len(applicable) == len(set(applicable)), key
        # A supplied copy and its destination are not prerequisites on disk.
        existing = re.sub(r'\bsaved journal from this exact restore\b|'
                          r'\bno other restore journal is present\b|'
                          r'\brestore the \.restore-journal\.json file in the secrets volume', '', step)
        existing = re.sub(r'\boriginal staged installation state from this restore\b|'
                          r'\breturn it to its original location under the hidden staging directory\b', '', existing)
        requirements = [
            (r'\.restore-journal\.json|\b(?:restore )?journal\b', lambda state: state.journal_present),
            (r'\.restore-journal\.tmp', lambda state: state.pending),
            (r'file-hashes\.json', lambda state: state.staged_inventory),
            (r'\.restore-(?!journal)|\b(?:restore folders|staging (?:directory|folder))\b',
             lambda state: state.staged_folders),
            (r'\bprevious-(?:files-)?|\barchived installation state\b', lambda state: bool(state.archive_ids)),
            (r'\bstaged installation\.json\b', lambda state: state.staged_secret),
            (r'(?<!staged )installation\.json|\bactive installation state\b',
             lambda state: state.active_secret != 'absent'),
        ]
        for name in (states if applicable == ['any'] else applicable):
            for pattern, present in requirements:
                assert not re.search(pattern, existing, re.IGNORECASE) or present(states[name]), (key, name, step)


def test_startup_output_and_refusals_use_catalog():
    source = ROOT / 'tools/self_host'
    deploy = ROOT / 'deploy/self-host'
    for path in [*source.glob('*.py'), *deploy.glob('*.py')]:
        if path.stem in {'check_logs', 'fake_backend', 'inventory_check'}:
            continue  # Offline verification tools.
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Call):
                sink = ast.unparse(node.func)
                place = (path.name, node.lineno)
                if sink in {'print', 'builtins.print', 'sys.stdout.write', 'sys.stderr.write',
                            'sys.stdout.writelines', 'sys.stderr.writelines'}:
                    assert path.stem == 'restore_messages', place
                    assert ast.unparse(node.args[0]) in {
                        'message', 'text(message_id).format(**values)', 'str(refusal)',
                    }, place
                if sink == 'messages.emit_message':
                    assert isinstance(node.args[0], ast.Constant) and node.args[0].value in messages.CATALOG, place
                if sink == 'messages.emit' or re.fullmatch(r'messages\.\w+Refusal', sink):
                    assert not isinstance(node.args[0], (ast.Constant, ast.JoinedStr)), place
            if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and path.stem != 'restore_messages':
                assert not any(isinstance(arg, (ast.Constant, ast.JoinedStr)) for arg in node.exc.args), (
                    path.name, node.lineno)
    for path in deploy.glob('*.sh'):
        assert not re.search(r'(?:^|[;&|])\s*(?:echo|printf|cat)\s', path.read_text(), re.MULTILINE), path


def test_database_not_ready_with_interrupted_restore(tmp_path, monkeypatch):
    storage = tmp_path / 'storage'
    storage.mkdir()
    journal = tmp_path / restore_switch.JOURNAL
    journal.write_text('{"id":"012345abcdef","phase":"switching","decision":null}', encoding='utf-8')
    pointer = journal.read_bytes()
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
        monkeypatch.setenv('KALMEX_DATABASE_URL', f'postgresql://postgres@127.0.0.1:{port}/fixture')
        with pytest.raises(messages.MaintenanceRefusal, match=messages.DB_UNAVAILABLE):
            maintenance.main(['recover'], storage=storage, secrets_root=tmp_path, refresh=None)
    assert journal.read_bytes() == pointer


def test_compose_relays_service_block_and_hides_private_logs(monkeypatch):
    from subprocess import CompletedProcess

    def run(args, **kwargs):
        return CompletedProcess(args, 1, '', 'private fixture details\n' + messages.SERVICE_RECOVERY)

    monkeypatch.setattr(cli.subprocess, 'run', run)
    with pytest.raises(RuntimeError) as caught:
        cli.compose(ROOT, 'up', '-d')
    assert str(caught.value) == messages.SERVICE_RECOVERY


def test_secrets_unique_stable_and_public_only_anon(tmp_path, capsys):
    first = bootstrap.initialize(tmp_path / 'a', tmp_path / 'public-a')
    second = bootstrap.initialize(tmp_path / 'b', tmp_path / 'public-b')
    assert all(first[key] != second[key] for key in first)
    assert bootstrap.initialize(tmp_path / 'a', tmp_path / 'public-a') == first
    public = (tmp_path / 'public-a/runtime-config.js').read_text()
    assert first['anon'] in public
    assert all(first[key] not in public for key in first if key != 'anon')
    assert capsys.readouterr().out == ''
    assert clean(b'first run complete', first)
    assert all(not clean(value.encode(), first) for value in first.values())


@pytest.mark.parametrize('evidence', ['journal', 'pending', 'secrets-stage', 'storage-stage', 'archived', 'lock'])
def test_bootstrap_preserves_interrupted_installation(tmp_path, evidence):
    suffix = '012345abcdef'
    root, public, storage = (tmp_path / name for name in ('secrets', 'public', 'storage'))
    root.mkdir()
    public.mkdir()
    storage.mkdir()
    (public / 'runtime-config.js').write_text('existing configuration')
    artifacts = {
        'journal': root / restore_switch.JOURNAL,
        'pending': root / '.restore-journal.tmp',
        'secrets-stage': root / ('.restore-' + suffix) / 'installation.json',
        'storage-stage': storage / ('.restore-' + suffix) / 'file-hashes.json',
        'archived': root / ('previous-' + suffix),
    }
    if evidence == 'lock':
        with restore_switch.maintenance_lock(root):
            assert bootstrap.main([], root=root, public=public, storage=storage, folder=tmp_path / 'folder') == 1
    else:
        artifact = artifacts[evidence]
        artifact.parent.mkdir(exist_ok=True)
        artifact.write_text(json.dumps({'id': suffix, 'phase': 'switching', 'decision': None}))
        before = {path: (path.read_bytes(), path.stat().st_mtime_ns)
                  for path in tmp_path.rglob('*') if path.is_file()}
        assert bootstrap.main([], root=root, public=public, storage=storage, folder=tmp_path / 'folder') == 0
        assert {path: (path.read_bytes(), path.stat().st_mtime_ns)
                for path in tmp_path.rglob('*') if path.is_file()} == before
    assert not (root / 'installation.json').exists()
    assert (public / 'runtime-config.js').read_text() == 'existing configuration'


def test_service_shell_checks_storage_before_sourcing_service_configuration(tmp_path):
    shell = shutil.which('sh') or str(Path(os.getenv('ProgramFiles', '/')) / 'Git/bin/sh.exe')
    if not Path(shell).is_file():
        pytest.skip('POSIX shell unavailable')
    runtime = tmp_path / 'runtime'
    runtime.mkdir()
    loader = runtime / 'ld-musl-fixture.so.1'
    loader.write_text('''#!/bin/sh
unset PYTHONHOME PYTHONPATH
exec "$PYTHON_FOR_TEST" -c 'import os, sys; from pathlib import Path; from tools.self_host.restore_state import service_start; sys.exit(service_start(sys.argv[1], *(Path(os.environ[name]) for name in ("TEST_SECRETS", "TEST_STORAGE", "TEST_PGDATA"))))' "$6"
''', newline='\n')
    loader.chmod(0o755)
    root, storage, pgdata = (tmp_path / name for name in ('secrets', 'storage', 'pgdata'))
    pgdata.mkdir()
    bootstrap.initialize(root, tmp_path / 'public', storage, pgdata)
    stage = storage / '.restore-012345abcdef'
    stage.mkdir(parents=True)
    env_path = root / 'backend.env'
    env_path.write_text("printf 'sourced\\n'\n", newline='\n')
    entrypoint = tmp_path / 'entrypoint.sh'
    entrypoint.write_text((ROOT / 'deploy/self-host/entrypoint.sh').read_text().replace(
        'startup=/startup', f'startup="{tmp_path.as_posix()}"').replace('/secrets/', root.as_posix() + '/'),
        newline='\n')
    env = dict(os.environ, PYTHON_FOR_TEST=sys.executable, TEST_SECRETS=str(root), TEST_STORAGE=str(storage),
               TEST_PGDATA=str(pgdata))

    def start(service):
        return subprocess.run([shell, str(entrypoint), service, shell, '-c', 'printf started'],
                              cwd=ROOT, env=env, text=True, capture_output=True, timeout=15)

    assert (result := start('backend')).returncode == 1
    assert (result.stdout, result.stderr.strip()) == ('', messages.SERVICE_RECOVERY)
    assert (result := start('db')).returncode == 1
    assert result.stderr.strip() == messages.SERVICE_RECOVERY
    (pgdata / 'PG_VERSION').touch()
    assert (result := start('db')).returncode == 0
    assert result.stdout == 'started'
    stage.rmdir()
    assert (result := start('backend')).returncode == 0
    assert result.stdout == 'sourced\nstarted'


def test_bootstrap_refuses_missing_state_with_existing_database(tmp_path, capsys):
    pgdata = tmp_path / 'database'
    pgdata.mkdir()
    (pgdata / 'postgresql.conf').touch()
    root, public, storage = (tmp_path / name for name in ('secrets', 'public', 'storage'))
    assert bootstrap.main([], root=root, public=public, storage=storage, folder=tmp_path / 'folder', pgdata=pgdata) == 1
    assert capsys.readouterr().err.strip() == messages.INSTALLATION_MISSING
    assert not root.exists() and not public.exists()


NOTICES = {'PASSWORD_CHANGED': 'password-changed',
           'MFA_FACTOR_ENROLLED': 'mfa-enrolled', 'MFA_FACTOR_UNENROLLED': 'mfa-unenrolled'}


def _notice_problems(services, root=ROOT):
    """Every change to a person's sign-in protection must send a notice (Auth v2.181.0 names, see README)."""
    env, found = services['auth']['environment'], []
    for kind, name in NOTICES.items():
        if env.get(f'GOTRUE_MAILER_NOTIFICATIONS_{kind}_ENABLED') != 'true':
            found.append(f'{kind} not enabled')
        if not str(env.get(f'GOTRUE_MAILER_SUBJECTS_{kind}_NOTIFICATION', '')).strip():
            found.append(f'{kind} has no subject')
        if env.get(f'GOTRUE_MAILER_TEMPLATES_{kind}_NOTIFICATION') != f'http://gateway:8000/mail-templates/{name}.html':
            found.append(f'{kind} template address')
        page = root / 'deploy' / 'self-host' / 'mail' / (name + '.html')
        if not page.is_file():
            found.append(f'{kind} template file missing')
            continue
        html = page.read_text(encoding='utf-8')
        if ('.FactorType' in html) != kind.startswith('MFA') or '{{ .FactorType }}' in html or '{{ .Email }}' not in html:      # the type is read through the code map, never printed raw
            found.append(f'{kind} template fields')
        if 'If this was not you' not in html or '\u2013' in html or '\u2014' in html:
            found.append(f'{kind} template text')
    if '/mail-templates:ro' not in ''.join(services['gateway']['volumes']):
        found.append('gateway does not mount the templates')
    if 'location /verify' not in (root / 'deploy' / 'self-host' / 'gateway.conf').read_text(encoding='utf-8'):
        found.append('gateway does not route /verify to auth')
    if 'location /mail-templates/' not in (root / 'deploy' / 'self-host' / 'gateway.conf').read_text(encoding='utf-8'):
        found.append('gateway does not serve the templates')
    return found


def test_compose_turns_on_the_sign_in_protection_notices():
    services = json.loads((ROOT / 'compose.yaml').read_text())['services']
    image = services['auth']['image']
    assert re.fullmatch(r'supabase/gotrue:v2\.(18[1-9]|19\d|[2-9]\d\d)\.\d+@sha256:[0-9a-f]{64}', image), image   # v2.181.0 is the first with them
    assert _notice_problems(services) == []
    env = services['auth']['environment']
    # No sender set: no mail is sent and sign-in keeps working. The sender is optional and empty by default.
    assert env['GOTRUE_SMTP_HOST'] == '${KALMEX_SMTP_HOST:-}'
    assert env['GOTRUE_SMTP_USER'] == '${KALMEX_SMTP_USER:-}' and env['GOTRUE_SMTP_PASS'] == '${KALMEX_SMTP_PASSWORD:-}'
    # Plant: removing any one setting, subject or template must fail the check.
    for key in [k for k in env if '_NOTIFICATION' in k and 'MFA_FACTOR_UNENROLLED' in k]:
        planted = json.loads(json.dumps(services))
        del planted['auth']['environment'][key]
        assert _notice_problems(planted), key
    planted = json.loads(json.dumps(services))
    planted['auth']['environment']['GOTRUE_MAILER_NOTIFICATIONS_PASSWORD_CHANGED_ENABLED'] = 'false'
    assert _notice_problems(planted) == ['PASSWORD_CHANGED not enabled']


def _limit_and_health_problems(services):
    found = [name for name, value in services.items()
             if any(k in value for k in ('mem_limit', 'memswap_limit', 'cpus', 'cpu_quota', 'mem_reservation'))
             or (value.get('deploy') or {}).get('resources', {}).get('limits')]
    if 'healthcheck' not in services['web']:
        found.append('web has no healthcheck')
    return found


def test_web_has_a_healthcheck_and_no_service_has_a_fixed_limit():
    """No fixed memory or CPU limit (a number that fits one computer kills services on another): operators set their own,
    README "Optional: limit how much memory a service may use". The web service (nginx on built files) is health checked."""
    services = json.loads((ROOT / 'compose.yaml').read_text())['services']
    assert _limit_and_health_problems(services) == []
    assert services['web']['healthcheck']['test'][:2] == ['CMD', 'wget']
    planted = json.loads(json.dumps(services))
    planted['backend']['mem_limit'] = '512m'
    assert _limit_and_health_problems(planted) == ['backend']
    planted = json.loads(json.dumps(services))
    planted['worker']['deploy'] = {'resources': {'limits': {'memory': '1g'}}}
    assert _limit_and_health_problems(planted) == ['worker']
    del planted['web']['healthcheck']
    assert 'web has no healthcheck' in _limit_and_health_problems(planted)


def test_core0_sign_in_mails_use_kalmex_links_not_the_default_verify_address():
    """The default GoTrue mail links to <origin>/verify, which the web app does not route to Auth: Kalmex's own templates
    link to the app's /reset/new and /confirm pages (found by the proof run on v2.199.0, 21 Dec)."""
    env = json.loads((ROOT / 'compose.yaml').read_text())['services']['auth']['environment']
    for name, kind in (('confirm-signup', 'CONFIRMATION'), ('reset-password', 'RECOVERY'), ('magic-link', 'MAGIC_LINK'), ('invite', 'INVITE')):
        assert env[f'GOTRUE_MAILER_TEMPLATES_{kind}'] == f'http://gateway:8000/mail-templates/{name}.html'
        assert env[f'GOTRUE_MAILER_SUBJECTS_{kind}'].strip()
        page = (ROOT / 'deploy/self-host/mail' / (name + '.html')).read_text(encoding='utf-8')
        assert '{{ .SiteURL }}' in page and '{{ .TokenHash }}' in page


@pytest.mark.needs_source('tools/acceptance/notice_proof.py')
def test_the_proof_marks_are_sentences_only_the_kalmex_templates_carry():
    import re
    proof = (ROOT / 'tools/acceptance/notice_proof.py').read_text(encoding='utf-8')
    marks = dict(re.findall(r"^(NOTICE_MARK|RECOVERY_MARK) = '([^']+)'", proof, re.M))
    mail = ROOT / 'deploy/self-host/mail'
    for name in ('password-changed', 'mfa-enrolled', 'mfa-unenrolled'):
        assert marks['NOTICE_MARK'] in (mail / (name + '.html')).read_text(encoding='utf-8')
    assert marks['RECOVERY_MARK'] in (mail / 'reset-password.html').read_text(encoding='utf-8')
    assert 'is_ours(' in proof and 'NOTICE_MARK' in proof.split('def round_')[1]


def test_compose_pins_dependencies_and_one_loopback_port():
    compose = json.loads((ROOT / 'compose.yaml').read_text())
    # with a fixed name every unpacked copy would be the same installation, and a second one would land on the first
    assert 'name' not in compose
    services = compose['services']
    assert set(('db', 'auth', 'storage', 'rest', 'backend', 'worker', 'web', 'init', 'migrate')) <= services.keys()
    built = {name: value for name, value in services.items() if 'build' in value}
    assert {'init', 'provision', 'migrate', 'backend', 'worker', 'web', 'recover', 'maintenance'} <= built.keys()
    for name, service in built.items():
        if 'image' in service:
            assert service['image'] == '${COMPOSE_PROJECT_NAME:-kalmex}-backend:${KALMEX_RELEASE:-local}', name   # two installations never share one
            assert service['pull_policy'] == 'never', name
    assert [(name, value['ports']) for name, value in services.items() if value.get('ports')] == [('web', ['127.0.0.1:${KALMEX_PORT:-8080}:8080'])]
    for name, value in services.items():
        if 'image' in value and not value.get('build'):
            assert re.fullmatch(r'[^@]+:(?!latest@)[^@]+@sha256:[0-9a-f]{64}', value['image'])
        assert not value.get('privileged') and value.get('network_mode') != 'host'
        assert all('docker.sock' not in mount for mount in value.get('volumes', []))
    # Only the processes that call a model on the host computer may name it (local models).
    assert {name: value['extra_hosts'] for name, value in services.items() if value.get('extra_hosts')} == {
        'backend': ['host.docker.internal:host-gateway'], 'worker': ['host.docker.internal:host-gateway']}
    # Docker publishes no port of a container that sits only on an internal network (the test overlay's default):
    # web alone joins a second, ordinary network so its loopback port works there too.
    assert {name: value['networks'] for name, value in services.items() if 'networks' in value} == {
        'web': ['default', 'edge']}
    assert services['backend']['depends_on']['migrate']['condition'] == 'service_completed_successfully'
    assert services['worker']['depends_on']['migrate']['condition'] == 'service_completed_successfully'
    assert services['provision']['depends_on']['recover']['condition'] == 'service_completed_successfully'
    assert services['recover']['depends_on']['db']['condition'] == 'service_healthy'
    assert services['db']['depends_on']['init']['condition'] == 'service_completed_successfully'
    assert 'storage:/storage:ro' in services['init']['volumes']
    assert 'database:/pgdata:ro' in services['init']['volumes']


@pytest.fixture(scope='module')
def source_archive(tmp_path_factory):
    if not (ROOT / '.git').exists():
        pytest.skip('Source archive checks require a Git checkout.')
    temp = tmp_path_factory.mktemp('source-archive')
    archive = temp / 'source.tar.gz'
    subprocess.run(['git', 'archive', '--format=tar.gz', '--prefix=kalmex-test/',
                    '-o', str(archive), 'HEAD'], cwd=ROOT, check=True)
    with tarfile.open(archive) as source:
        source.extractall(temp, filter='data')
    return temp / 'kalmex-test'


def docker_copy_sources(dockerfile):
    lines = [line for line in dockerfile.read_text(encoding='utf-8').splitlines()
             if not line.lstrip().startswith('#')]
    for instruction in re.sub(r'\\\n[ \t]*', ' ', '\n'.join(lines)).splitlines():
        match = re.match(r'\s*COPY\s+(.+)', instruction, re.IGNORECASE)
        if not match:
            continue
        options, operands = re.match(r'((?:--\S+\s+)*)(.*)', match[1]).groups()
        if any(option.startswith('--from=') for option in options.split()):
            continue
        paths = json.loads(operands) if operands.startswith('[') else shlex.split(operands)
        assert len(paths) >= 2, dockerfile.name
        yield from paths[:-1]


def test_installer_configures_every_backend_self_host_setting(tmp_path):
    settings = set()
    for path in (ROOT / 'backend').rglob('*.py'):
        if 'tests' in path.relative_to(ROOT / 'backend').parts:
            continue
        tree = ast.parse(path.read_text(encoding='utf-8-sig'), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if re.fullmatch(r'KALMEX_SELF_HOST[A-Z0-9_]*', node.value):
                    settings.add(node.value)
    assert settings
    bootstrap.initialize(tmp_path / 'secrets', tmp_path / 'public')
    config = dict(shlex.split(line)[1].split('=', 1)
                  for line in (tmp_path / 'secrets' / 'backend.env').read_text().splitlines())
    assert not settings - config.keys(), sorted(settings - config.keys())
    assert config['KALMEX_SELF_HOSTED_LOCAL_MODELS'] == '1'
    from security_rules import operator_id
    assert operator_id(config) == 'installation-owner'


@pytest.mark.needs_source('tools/guards/import_graph.py')
def test_backend_image_copies_every_reachable_python_file():
    if not (ROOT / '.git').exists():
        pytest.skip('Image import tracing uses the private checkout guard.')
    from tools.guards.import_graph import reach

    dockerfile = ROOT / 'deploy/self-host/Backend.Dockerfile'
    sources = {match for source in docker_copy_sources(dockerfile) for match in ROOT.glob(source)}
    reachable = reach([ROOT / 'backend' / name for name in ('main.py', 'worker.py')])
    assert reachable
    missing = sorted(path.relative_to(ROOT).as_posix() for path in reachable
                     if not any(path.is_relative_to(source) for source in sources))
    assert not missing, missing


def archive_path(root, base, relative):
    path = (base / relative).resolve()
    assert path.is_relative_to(root), f'Path escapes source archive: {relative}'
    return path


def test_source_archive_contains_installer_inputs(source_archive):
    import yaml

    root = source_archive
    required = ['.dockerignore', 'compose.yaml', 'deploy/self-host/acceptance.yaml', 'kalmex',
                'kalmex.cmd', 'tools/self_host/cli.py', 'README.md', 'LICENSE']
    for name in required:
        assert (root / name).is_file(), name
    dockerfiles = set()
    for compose_file in ('compose.yaml', 'deploy/self-host/acceptance.yaml'):
        compose = yaml.safe_load((root / compose_file).read_text(encoding='utf-8'))
        # Compose resolves paths in an override relative to the first Compose file.
        for name, service in compose['services'].items():
            for mount in service.get('volumes', []):
                if isinstance(mount, dict):
                    source = mount['source'] if mount['type'] == 'bind' else None
                else:
                    source = mount.split(':', 1)[0] if mount.startswith('.') else None
                # .self-host is the installation's own folder: its first start makes it, no package carries it
                if source not in (None, './.self-host'):
                    assert archive_path(root, root, source).exists(), (name, source)
            if 'build' in service:
                build = service['build']
                if isinstance(build, str):
                    build = {'context': build}
                context = archive_path(root, root, build.get('context', '.'))
                dockerfile = archive_path(root, context, build.get('dockerfile', 'Dockerfile'))
                assert context.is_dir() and dockerfile.is_file(), name
                dockerfiles.add((context, dockerfile))
    for context, dockerfile in dockerfiles:
        for source in docker_copy_sources(dockerfile):
            pattern = source.lstrip('/')
            archive_path(root, context, pattern)
            matches = context.glob(pattern) if pattern not in ('.', '') else [context]
            assert any(matches), f'{dockerfile.name} COPY source missing: {source}'


def test_source_archive_excludes_private_files(source_archive):
    private = [
        '.railway', 'docs/DEPLOY-CHECKLIST.md', 'docs/OPERATIONS.md', 'docs/RECOVERY.md', 'docs/RELEASES.md',
        'docs/STRIP-LIST.md', 'deploy/environments.json', 'deploy/review-approvals.json',
        'tools/guards/strip-list.json', 'tools/guards/allowlist.json', 'tools/guards/name_scan.py',
        'docs/kit/VERIFY.md', 'docs/kit/status.md', 'docs/shell/status.md', 'tools/acceptance', 'tools/nightly',
        'tools/uptime', 'tools/release', 'frontend/public/_staging-gate.js', 'backend/hosted.py',
        '.github/workflows/deploy.yml', 'tools/journeys/daily.py',
    ]
    leaked = [name for name in private if (source_archive / name).exists()]
    assert not leaked, leaked
    provider_ids = set()
    provider_config = ROOT / 'deploy/environments.json'
    if provider_config.is_file():
        config = json.loads(provider_config.read_text(encoding='utf-8'))
        provider_ids = {value.encode() for environment in config['environments'].values()
                        for value in environment['provider_ids'].values() if isinstance(value, str) and value}
    generated = {'node_modules', '.venv', '__pycache__', '.cache', 'dist', '.self-host', 'backups'}
    for path in source_archive.rglob('*'):
        relative = path.relative_to(source_archive)
        if relative.as_posix() != 'packages/kalmex-ui/dist':   # the kit's committed script
            assert path.name not in generated, relative
        if path.name.startswith('.env'):
            assert path.name == '.env.example' and path.is_file(), path.relative_to(source_archive)
        if provider_ids and path.is_file():
            data = path.read_bytes()
            assert not any(identifier in data for identifier in provider_ids), path.relative_to(source_archive)


@pytest.mark.parametrize('tag,named', [(None, r'[0-9a-f]{7,40}'), ('v1.2.3', r'v1\.2\.3')])
def test_a_package_without_git_knows_its_version(tmp_path, monkeypatch, tag, named):
    from services import health
    for name in ('RAILWAY_GIT_COMMIT_SHA', 'GIT_SHA', 'KALMEX_VERSION'):
        monkeypatch.delenv(name, raising=False)
    git = lambda *a: subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.com', *a], cwd=tmp_path,  # noqa: E731
                                    check=True, capture_output=True).stdout
    git('init', '-q')
    for name in ('VERSION', '.gitattributes'):
        shutil.copy(ROOT / name, tmp_path / name)
    git('add', '-A')
    git('commit', '-q', '-m', 'release')
    if tag:
        git('tag', tag)
    monkeypatch.setattr(health, 'PACKAGE', tmp_path / 'VERSION')
    assert health.version() == 'unknown'                 # the checkout itself: the pattern is not filled
    with tarfile.open(fileobj=io.BytesIO(git('archive', 'HEAD'))) as package:
        (tmp_path / 'VERSION').write_bytes(package.extractfile('VERSION').read())
    assert re.fullmatch(named, health.version())
    for image in ('Backend', 'Web'):                     # both images are built from the package and take the file along
        assert re.search(r'^COPY .*\bVERSION\b', (ROOT / f'deploy/self-host/{image}.Dockerfile').read_text(encoding='utf-8'), re.M)


def test_source_archive_has_no_git_metadata(source_archive):
    assert not list(source_archive.rglob('.git'))


def test_source_archive_follows_export_attributes(source_archive):
    files = sorted(path.relative_to(source_archive).as_posix()
                   for path in source_archive.rglob('*') if path.is_file())
    paths = sorted({parent.as_posix() for name in files for parent in Path(name).parents
                    if parent != Path('.')} | set(files))
    attributes = subprocess.run(
        ['git', 'check-attr', '--source=HEAD', '-z', '--stdin', 'export-ignore'],
        input=b''.join(path.encode() + b'\0' for path in paths), capture_output=True,
        cwd=ROOT, check=True,
    ).stdout.split(b'\0')
    assert attributes[-1] == b'' and len(attributes) == 3 * len(paths) + 1
    assert not [name.decode() for name, _, value in
                zip(attributes[0::3], attributes[1::3], attributes[2::3]) if value == b'set']


# Tests and developer scripts run from a checkout, and running them is their proof; the checks below are
# about what an installation runs.
DEVELOPER_CODE = ('backend/tests/', 'db/tests/', 'db/tools/', 'tools/measure/', 'tools/check.py', 'tools/shipped_check.py')


@pytest.mark.needs_source('tools/guards/import_graph.py')
def test_source_archive_python_imports_resolve(source_archive):
    from tools.guards.import_graph import imports_of

    import_roots = (ROOT, ROOT / 'backend')
    tracked = subprocess.check_output(
        ['git', 'ls-tree', '-rz', '--name-only', 'HEAD'], cwd=ROOT).decode().split(chr(0))
    modules = [Path(name).with_suffix('') for name in tracked if name.endswith('.py')]
    local_roots = {path.parts[0] for path in modules}
    local_roots.update(path.parts[1] for path in modules
                       if path.parts[0] == 'backend' and len(path.parts) > 1)
    missing = []
    for path in sorted(source_archive.rglob('*.py')):
        relative = path.relative_to(source_archive)
        if relative.as_posix().startswith(DEVELOPER_CODE):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8-sig'))):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and not node.level:
                names = [node.module]
            else:
                continue
            for name in names:
                parts = name.split('.')
                if parts[0] not in local_roots:
                    continue
                if not any((source_archive / base.relative_to(ROOT)).joinpath(*parts).is_dir()
                           or (source_archive / base.relative_to(ROOT)).joinpath(*parts).with_suffix('.py').is_file()
                           for base in import_roots):
                    missing.append((relative.as_posix(), name))
        for dependency in sorted(imports_of(ROOT / relative)):
            target = dependency.relative_to(ROOT)
            if not (source_archive / target).is_file():
                missing.append((relative.as_posix(), target.as_posix()))
    assert not missing, missing


FILE_READS = {'read_text', 'read_bytes', 'open'}


def built_paths(node, here, names):
    """The paths a path expression of a shipped module may name when it is built from the module's own file:
    Path(__file__), .resolve(), .parent, .parents[n], .with_name, .joinpath and '/' with literal parts, names bound
    to such a path, and `a or b`. A part that is not a literal ends the path at the folder before it."""
    if isinstance(node, ast.Name):
        return names.get(node.id, [])
    if isinstance(node, ast.BoolOp):
        return [path for value in node.values for path in built_paths(value, here, names)]
    if isinstance(node, ast.IfExp):
        return built_paths(node.body, here, names) + built_paths(node.orelse, here, names)
    if isinstance(node, ast.Attribute) and node.attr == 'parent':
        return [path.parent for path in built_paths(node.value, here, names)]
    if (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == 'parents'
            and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, int)):
        return [path.parents[node.slice.value] for path in built_paths(node.value.value, here, names)]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        part = node.right.value if isinstance(node.right, ast.Constant) and isinstance(node.right.value, str) else None
        return [path / part if part else path for path in built_paths(node.left, here, names)]
    if not isinstance(node, ast.Call):
        return []
    if isinstance(node.func, ast.Name) and node.func.id == 'Path' and len(node.args) == 1:
        argument = node.args[0]
        if isinstance(argument, ast.Name) and argument.id == '__file__':
            return [here]
        return built_paths(argument, here, names)
    if not isinstance(node.func, ast.Attribute):
        return []
    bases = built_paths(node.func.value, here, names)
    parts = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
    if node.func.attr in ('resolve', 'absolute') and not node.args:
        return bases
    if node.func.attr == 'with_name' and len(node.args) == len(parts) == 1:
        return [path.with_name(parts[0]) for path in bases]
    if node.func.attr == 'joinpath':
        return [path.joinpath(*parts) if len(parts) == len(node.args) else path for path in bases]
    return []


def file_reads(path):
    """(line, path) for every file a module opens by a path built from its own file (built_paths), at module level
    and in every function, with the names bound in that scope."""
    tree = ast.parse(path.read_text(encoding='utf-8-sig'))

    def bind(statements, names):
        names = dict(names)
        for node in sorted(statements, key=lambda node: node.lineno):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if node.value is not None and len(targets) == 1 and isinstance(targets[0], ast.Name):
                found = built_paths(node.value, path, names)
                if found:
                    names[targets[0].id] = found
        return names

    module = bind([node for node in tree.body if isinstance(node, (ast.Assign, ast.AnnAssign))], {})
    scope = {}
    functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    for function in functions:          # ast.walk visits outer functions first: inner ones win
        names = bind([node for node in ast.walk(function) if isinstance(node, (ast.Assign, ast.AnnAssign))], module)
        for node in ast.walk(function):
            scope[id(node)] = names
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        names = scope.get(id(node), module)
        if isinstance(node.func, ast.Attribute) and node.func.attr in FILE_READS:
            targets = built_paths(node.func.value, path, names)
        elif isinstance(node.func, ast.Name) and node.func.id == 'open' and node.args:
            targets = built_paths(node.args[0], path, names)
        else:
            continue
        for target in targets:
            yield node.lineno, Path(os.path.normpath(target))


def test_source_archive_file_reads_resolve(source_archive):
    """Every file a shipped module opens by a path built from its own location is in the package: a read of a
    file or folder of the private checkout that the package leaves out (a test fixture, a private tool's data)
    fails here, the data-file half of the import closure above. A file neither holds (an optional recording, a
    folder the installation creates) is not a package fault."""
    tracked = subprocess.check_output(
        ['git', 'ls-tree', '-rz', '--name-only', 'HEAD'], cwd=ROOT).decode().split(chr(0))
    private = {name for name in tracked if name} | {
        parent.as_posix() for name in tracked if name for parent in Path(name).parents if parent != Path('.')}
    missing, reads = [], 0
    for module in sorted(source_archive.rglob('*.py')):
        if module.relative_to(source_archive).as_posix().startswith(DEVELOPER_CODE):
            continue
        for line, target in file_reads(module):
            if not target.is_relative_to(source_archive):
                continue
            reads += 1
            probe = target          # the file, or the nearest folder above it, that the checkout holds and the package lacks
            while probe != source_archive and not probe.exists():
                relative = probe.relative_to(source_archive).as_posix()
                if relative in private:
                    missing.append(f'{module.relative_to(source_archive).as_posix()}:{line} reads {relative}')
                    break
                probe = probe.parent
    assert reads, 'no file reads found in the package'
    assert not missing, missing


def test_source_archive_migration_selection_needs_no_review_files(source_archive):
    probe = """
from db import migrate
assert not migrate.with_review()
assert not migrate.REVIEW.exists()
assert not migrate.waiting_files()
assert [migration.path for migration in migrate.list_migrations()] == sorted(migrate.MIGRATIONS.glob('*.sql'))
baseline = migrate.read_baseline()
import json
from_ = json.loads(baseline.path.with_suffix('.json').read_text(encoding='utf-8'))['upgrade_from']
# of what the baseline holds only the files after the last released one are shipped: an older installation needs them
assert ({migration.path.name for migration in migrate.list_migrations()} & set(baseline.files)
        == {name for name in baseline.files if name[:14] > from_})
assert migrate.known_versions()[0] == '20260530000000' and baseline.path.is_file()
"""
    subprocess.run([sys.executable, '-E', '-c', probe], cwd=source_archive,
                   env={key: value for key, value in os.environ.items() if key != 'KALMEX_APPLY_REVIEW'},
                   check=True)


def archive_tool_environment(root):
    # Keep executable lookup separate from the checkout, production configuration and Git.
    env = {key: os.environ[key] for key in ('SystemRoot', 'ComSpec', 'TEMP', 'TMP') if key in os.environ}
    path = [str(Path(sys.executable).parent)]
    if os.name == 'nt':
        sh = shutil.which('sh')
        if not sh:
            git = Path(shutil.which('git')).resolve()
            sh = next((candidate for parent in git.parents
                       if (candidate := parent / 'usr/bin/sh.exe').is_file()), None)
        assert sh, 'POSIX shell unavailable'
        path.append(str(Path(sh).parent))
    else:
        sh = '/bin/sh'
    env.update(PATH=os.pathsep.join(path), PYTHONPATH=os.pathsep.join(map(str, (root, root / 'backend'))),
               PYTHONDONTWRITEBYTECODE='1')
    return env, str(sh)


def test_offline_acceptance_requires_explicit_opt_in():
    env, _ = archive_tool_environment(ROOT)
    result = subprocess.run(
        [sys.executable, '-S', '-m', 'tools.self_host.fake_backend'],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 2
    assert result.stdout == ''
    assert result.stderr.strip() == (
        'Offline acceptance must be explicitly enabled with KALMEX_OFFLINE_ACCEPTANCE=1.'
    )


def test_source_archive_tools_run_without_git(source_archive, tmp_path):
    root = source_archive
    env, shell = archive_tool_environment(root)
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    env['PATH'] = str(bin_dir) + os.pathsep + env['PATH']
    if os.name == 'nt':
        (bin_dir / 'python3').write_text('#!/bin/sh\nexec python "$@"\n', encoding='utf-8', newline='\n')
    else:
        (bin_dir / 'dirname').symlink_to(shutil.which('dirname'))
        (bin_dir / 'python3').symlink_to(sys.executable)
    assert not shutil.which('git', path=env['PATH'])
    commands = [('kalmex', [shell, './kalmex', '--help'])]
    if os.name == 'nt':
        commands.append(('kalmex.cmd', [os.environ['ComSpec'], '/d', '/c', 'kalmex.cmd', '--help']))

    # These scripts include container entry points. Keep their real main blocks, with
    # no network, subprocesses or absolute service mounts from the test host.
    runner = """
import os
from pathlib import Path
import runpy
import socket
import sys

mounts = {'secrets', 'storage', 'public', 'pgdata', 'backups'}

original_socketpair = socket.socketpair
making_pair = False

def socketpair(*args, **kwargs):
    global making_pair
    making_pair = True
    try:
        return original_socketpair(*args, **kwargs)
    finally:
        making_pair = False

socket.socketpair = socketpair

def isolate(event, args):
    if event in {'socket.connect', 'socket.bind'} and making_pair:
        return
    if event in {'socket.connect', 'socket.bind', 'subprocess.Popen', 'os.system'}:
        raise PermissionError('Service access is unavailable in the source archive')
    if event in {'open', 'os.mkdir', 'os.listdir', 'os.scandir'} and isinstance(args[0], (str, bytes)):
        path = Path(os.fsdecode(args[0]))
        if path.root and len(path.parts) > 1 and path.parts[1] in mounts:
            raise FileNotFoundError(path)

script = sys.argv[1]
sys.argv = sys.argv[1:]
sys.path[0] = str(Path(script).resolve().parent)
sys.dont_write_bytecode = True
sys.addaudithook(isolate)
runpy.run_path(script, run_name='__main__')
"""
    for path in sorted(root.rglob('*.py')):
        if path.relative_to(root).as_posix().startswith(DEVELOPER_CODE):
            continue
        tree = ast.parse(path.read_text(encoding='utf-8-sig'))
        if any(isinstance(node, ast.If) and ast.unparse(node.test) == "__name__ == '__main__'"
               for node in ast.walk(tree)):
            relative = path.relative_to(root).as_posix()
            commands.append((relative, [sys.executable, '-c', runner, relative, '--help']))

    failures = []
    catalog = {entry['text'] for entry in messages.CATALOG.values() if '{' not in entry['text']}
    for path, command in commands:
        try:
            result = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True,
                                    encoding='utf-8', errors='replace', timeout=15)
        except subprocess.TimeoutExpired:
            failures.append((path, 'timed out'))
            continue
        output = result.stdout + result.stderr
        error = re.search(r'Traceback|ModuleNotFoundError|FileNotFoundError', output)
        if error:
            failures.append((path, error[0]))
        elif result.returncode and output.strip() not in catalog:
            failures.append((path, f'exit {result.returncode} without a catalog refusal'))
    if failures:
        pytest.fail('\n'.join(f'{path}: {reason}' for path, reason in failures), pytrace=False)


def test_source_archive_markdown_links_resolve(source_archive):
    from markdown_it import MarkdownIt

    parser = MarkdownIt()
    documents = {
        path: parser.parse(path.read_text(encoding='utf-8'))
        for path in source_archive.rglob('*.md')
    }
    for path, tokens in documents.items():
        for token in tokens:
            for child in token.children or []:
                attribute = {'link_open': 'href', 'image': 'src'}.get(child.type)
                if attribute is None:
                    continue
                url = urlsplit(child.attrGet(attribute))
                if url.scheme or url.netloc:
                    continue
                destination = path if not url.path else archive_path(
                    source_archive, path.parent, unquote(url.path))
                assert destination.exists(), (path.relative_to(source_archive), url.geturl())
                if url.fragment and destination in documents:
                    headings = [
                        re.sub(r'[^\w -]', '', heading.content.lower()).replace(' ', '-')
                        for opening, heading in zip(documents[destination], documents[destination][1:])
                        if opening.type == 'heading_open'
                    ]
                    html = ' '.join(t.content for t in documents[destination]
                                    if t.type == 'html_block' or t.type == 'inline')
                    ids = re.findall(r'\bid=["\']([^"\']+)', html)
                    assert unquote(url.fragment) in headings + ids, (
                        path.relative_to(source_archive), url.geturl())


def test_workflows_do_not_publish_container_images():
    registry = re.compile(
        r'docker/login-action@|(?:docker|podman|buildah)\s+(?:(?:image|compose|manifest)\s+)?(?:login|push)\b'
        r'|\b(?:docker\s+buildx|buildctl|nerdctl)\b[^\n]*\s--push\b'
        r'|\btype=registry\b|\bpush=true\b|\bpush\s*:\s*(?:["\']?true\b|\$\{\{)',
        re.IGNORECASE,
    )
    workflows = ROOT / '.github/workflows'
    for path in sorted([*workflows.glob('*.yml'), *workflows.glob('*.yaml')]):
        commands = re.sub(r'\\\n[ \t]*', ' ', path.read_text(encoding='utf-8'))
        for line in commands.splitlines():
            if line.lstrip().startswith('#'):
                continue
            assert not registry.search(line), path.name


def test_busy_port_names_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); sock.listen()
        with pytest.raises(RuntimeError, match=str(sock.getsockname()[1])):
            cli.check_port(sock.getsockname()[1])


def config_of(name, port='8080', origin='http://localhost:8080'):
    return json.dumps({'name': name, 'services': {'web': {'ports': [{'published': port}]},
                                                  'backend': {'environment': {'ALLOWED_ORIGIN': origin}}}})


@pytest.mark.parametrize('running, held, outcome', [
    (['db', *cli.WRITERS], True, 'already'),        # this installation runs
    ([], True, 'busy'),                             # somebody else holds the port
    (['db', 'web'], False, 'busy'),                 # this one runs on another port, a stranger holds the one asked for
    (['db', 'web'], True, 'start'),                 # this one runs only in part: it is started as usual
], ids=['running', 'stranger', 'other-port', 'partly'])
def test_up_on_a_held_port_asks_who_holds_it(monkeypatch, capsys, running, held, outcome):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); sock.listen()
        port = sock.getsockname()[1]
        origin = f'http://localhost:{port}'
        started = []

        def run(args, **kwargs):
            done = lambda out='': subprocess.CompletedProcess(args, 0, out, '')
            if 'config' in args:
                return done(config_of('kalmex', str(port), origin))
            if '--status' in args:
                return done('\n'.join(running) + '\n')
            if args[-3:] == ['port', 'web', '8080']:
                return done(f'127.0.0.1:{port if held else port + 1}\n')
            if 'up' in args:
                started.append(args)
            return done()

        monkeypatch.setattr(cli.subprocess, 'run', run)
        code = cli.main(['up'])
    said = capsys.readouterr()
    if outcome == 'already':
        assert (code, said.out.strip(), started) == (0, f'Kalmex is already running at {origin}', [])
    elif outcome == 'busy':
        assert (code, said.err.strip(), started) == (1, messages.PORT_BUSY.format(port=port), [])
    else:
        assert code == 0 and started and said.out.strip() == messages.text('ready').format(origin=origin)


def test_a_second_folder_of_the_same_name_never_gets_the_data_of_the_first(tmp_path, capsys):
    root, first, second = tmp_path / 'secrets', tmp_path / 'first', tmp_path / 'second'
    places = {'root': root, 'public': tmp_path / 'public', 'storage': tmp_path / 'storage', 'pgdata': tmp_path / 'pgdata'}
    assert bootstrap.main([], **places, folder=first) == 0
    state = (root / 'installation.json').read_bytes()
    assert bootstrap.main([], **places, folder=first) == 0                 # the next start of the same folder
    for command in ([], ['inspect'], ['folder']):
        capsys.readouterr()
        assert bootstrap.main(command, **places, folder=second) == 1
        assert capsys.readouterr().err.strip() == messages.FOLDER_FOREIGN
    assert not second.exists() and (root / 'installation.json').read_bytes() == state
    # an installation from before the mark belongs to the folder that starts it next
    (root / 'folder-id').unlink()
    assert bootstrap.main([], **places, folder=second) == 0
    assert bootstrap.main([], **places, folder=first) == 1
    # the owner moves it on purpose
    assert bootstrap.main(['adopt'], **places, folder=first) == 0
    assert bootstrap.main([], **places, folder=second) == 1
    assert (root / 'installation.json').read_bytes() == state


def test_an_upgrade_goes_on_as_the_same_installation_and_never_as_another(tmp_path, monkeypatch):
    first, following = tmp_path / 'first', tmp_path / 'next'
    first.mkdir(), following.mkdir()
    (first / 'compose.yaml').write_text('services: {}')
    (following / 'compose.yaml').write_text('services: {}')
    (first / '.self-host').mkdir()
    (first / '.self-host/installation-id').write_text('one\n')
    (first / '.env').write_text("KALMEX_PORT=8090\nKALMEX_SMTP_PASSWORD='a$b#c'\n", encoding='utf-8')
    monkeypatch.setattr(cli, 'ROOT', first)
    calls = []

    def run(root, *args):
        calls.append(args)
        if args[0] == 'config':
            named = root / '.env'
            lines = named.read_text(encoding='utf-8').splitlines() if named.exists() else []
            return config_of(next((x.partition('=')[2] for x in lines if x.startswith('COMPOSE_PROJECT_NAME=')), root.name))
    cli.operate('upgrade', source=following, run=run)
    carried = (following / '.env').read_text(encoding='utf-8').splitlines()
    assert carried == ['COMPOSE_PROJECT_NAME=first', 'KALMEX_PORT=8090', "KALMEX_SMTP_PASSWORD='a$b#c'",
                       f"KALMEX_BACKUP_DIR='{(first / 'backups').as_posix()}'"]
    assert (following / '.self-host/installation-id').read_text() == 'one\n'
    # a folder that is another installation is refused before anything stops
    (following / '.env').write_text('COMPOSE_PROJECT_NAME=other\n', encoding='utf-8')
    calls.clear()
    with pytest.raises(messages.HostRefusal, match='another installation'):
        cli.operate('upgrade', source=following, run=run)
    assert {args[0] for args in calls} == {'config'}


def test_old_release_upgrade_checks_dockers_folder_before_stopping(tmp_path, monkeypatch):
    old, new = tmp_path / 'old', tmp_path / 'new'
    for folder in (old, new):
        folder.mkdir()
        (folder / 'compose.yaml').touch()
    monkeypatch.setattr(cli, 'ROOT', new)
    calls = []
    project = {'Name': 'second', 'ConfigFiles': str(tmp_path / 'other' / 'compose.yaml')}

    def run(root, *args):
        if args[0] == 'config':
            return config_of('second')
        if args[0] == 'ls':
            return json.dumps([project])
        calls.append((root, args))

    with pytest.raises(messages.HostRefusal):
        cli.operate('upgrade', previous=old, run=run)
    assert not calls and not (new / '.env').exists()
    project['ConfigFiles'] = str(old / 'compose.yaml')
    cli.operate('upgrade', previous=old, run=run)
    assert calls[0] == (old, ('stop', *cli.WRITERS))
    assert calls[1][0] == old and 'backup' in calls[1][1]
    assert calls[2] == (new, ('build',))
    assert 'COMPOSE_PROJECT_NAME=second' in (new / '.env').read_text()


def test_upgrade_backup_happens_before_any_change_and_failure_stops(tmp_path):
    (tmp_path / 'compose.yaml').write_text('services: {}')
    calls = []

    def run(root, *args):
        if args[0] == 'config':
            return config_of('kalmex-first')
        calls.append(args)
    cli.operate('upgrade', source=tmp_path, run=run)
    assert calls[0][-1] == 'folder'
    assert calls[1] == ('stop', *cli.WRITERS)
    assert 'backup' in calls[2]
    assert calls[3] == ('build',)
    assert calls[4] == ('pull', '--ignore-buildable')
    assert calls[5][0] == 'up'
    calls.clear()
    def fail(root, *args):
        run(root, *args)
        if args[0] == 'config':
            return config_of('kalmex-first')
        if 'backup' in args:
            raise RuntimeError('failed backup')
    with pytest.raises(RuntimeError, match='failed backup'):
        cli.operate('upgrade', source=tmp_path, run=fail)
    assert len(calls) == 3


def test_restore_takes_safety_backup_before_restoring():
    calls = []
    cli.operate('restore', name='snapshot', run=lambda root, *args: calls.append(args))
    assert calls[2][-2] == 'backup'
    assert calls[3][-2:] == ('restore', 'snapshot')


@pytest.mark.parametrize('stream', ['stdout', 'stderr'])
def test_restore_refusal_is_visible_without_replaying_container_logs(monkeypatch, capsys, stream):
    from subprocess import CompletedProcess

    def run(args, **kwargs):
        if 'restore' in args:
            output = {'stdout': '', 'stderr': ''}
            output[stream] = 'fixture secret\n' + messages.SCHEMA + '\n'
            return CompletedProcess(args, 1, **output)
        return CompletedProcess(args, 0, '', '')

    monkeypatch.setattr(cli.subprocess, 'run', run)
    assert cli.main(['restore', 'fixture']) == 1
    assert capsys.readouterr().err.strip() == messages.SCHEMA


@pytest.mark.parametrize('refusal', [
    messages.JOURNAL_INVALID,
    messages.FILES_INCOMPLETE,
    messages.STATE_MISSING,
    messages.DB_UNAVAILABLE,
    messages.LOCK_HELD,
])
def test_up_only_starts_services_after_recovery(monkeypatch, capsys, refusal):
    from subprocess import CompletedProcess

    calls = []
    failed = True

    def run(args, **kwargs):
        calls.append(args)
        if 'maintenance' in args:
            if failed:
                return CompletedProcess(args, 1, '', 'private fixture details\n' + refusal)
            return CompletedProcess(args, 0, messages.ORPHANS_CLEARED + '\n' + messages.FINISHED, '')
        if 'config' in args:
            calls.pop()
            return CompletedProcess(args, 0, config_of('kalmex', origin=origin), '')
        return CompletedProcess(args, 0, '', '')

    monkeypatch.setattr(cli, 'check_port', lambda port: None)
    monkeypatch.setattr(cli.subprocess, 'run', run)
    origin = 'http://localhost:40101'
    assert cli.main(['up']) == 1
    assert [args[-1] for args in calls] == ['inspect', 'db', 'recover']
    assert capsys.readouterr().err.strip() == refusal
    calls.clear()
    failed = False
    assert cli.main(['up']) == 0
    assert [args[-1] for args in calls] == ['inspect', 'db', 'recover', '300']
    assert capsys.readouterr().out.splitlines() == [
        messages.ORPHANS_CLEARED, messages.FINISHED, messages.text('ready').format(origin=origin),
    ]


def test_cli_checks_interrupted_volume_before_starting_postgres(tmp_path, monkeypatch, capsys):
    (tmp_path / restore_switch.JOURNAL).write_text('malformed pointer')
    calls = []

    def run(args, **kwargs):
        calls.append(args[-1])
        assert args[-1] == 'inspect', 'CLI started PostgreSQL before reading the volume'
        code = bootstrap.main(['inspect'], root=tmp_path, public=tmp_path / 'public', folder=tmp_path / 'folder')
        return subprocess.CompletedProcess(args, code, '', capsys.readouterr().err)

    monkeypatch.setattr(cli.subprocess, 'run', run)
    assert cli.main(['up']) == 1
    assert calls == ['inspect']
    assert capsys.readouterr().err.strip() == messages.JOURNAL_INVALID
    assert not (tmp_path / '.maintenance-lock').exists()


@pytest.mark.parametrize('argv', [('recover',), ('backup', 'fixture'), ('restore', 'fixture')],
                         ids=['recover', 'backup', 'restore'])
def test_every_maintenance_command_refuses_unreadable_journal_first(tmp_path, monkeypatch, capsys, argv):
    journal = tmp_path / restore_switch.JOURNAL
    journal.write_bytes(b'{"phase":')
    monkeypatch.setenv('KALMEX_DATABASE_URL', 'postgresql://postgres@127.0.0.1/fixture')

    def unexpected(*args):
        pytest.fail('Maintenance work ran before recovery')

    monkeypatch.setattr(maintenance, 'backup', unexpected)
    monkeypatch.setattr(maintenance, 'stage_and_switch', unexpected)
    with pytest.raises(messages.RecoveryRefusal) as caught:
        maintenance.main(list(argv), storage=tmp_path / 'storage', secrets_root=tmp_path,
                         backup_root=tmp_path / 'backups', refresh=None)
    assert str(caught.value) == messages.JOURNAL_INVALID
    assert capsys.readouterr().out == ''
    assert journal.read_bytes() == b'{"phase":'
    assert not (tmp_path / '.maintenance-lock').exists()


def test_storage_metadata_rebuilt_from_verified_database_rows(tmp_path, monkeypatch):
    rows = tmp_path / 'rows'; rows.mkdir()
    (rows / 'storage.objects.json').write_text(json.dumps([{
        'bucket_id': 'files', 'name': 'picture.png', 'version': 'one',
        'metadata': {'mimetype': 'image/png', 'cacheControl': 'max-age=60'}}]))
    calls = []
    monkeypatch.setattr(maintenance.os, 'setxattr', lambda *args: calls.append(args), raising=False)
    maintenance.restore_file_metadata(tmp_path, tmp_path / 'target')
    assert [(attribute, value) for _, attribute, value in calls] == [
        ('user.supabase.content-type', b'image/png'), ('user.supabase.cache-control', b'max-age=60')]
    assert calls[0][0].relative_to(tmp_path / 'target').as_posix() == 'kalmex/kalmex/files/picture.png-$v-one'


@pytest.mark.needs_source('tools/self_host/inventory_check.py')
def test_table_classes_name_every_table_once_and_prove_each_system_table():
    from tools.self_host import inventory_check
    declared = json.loads((ROOT / 'tools/self_host/table_classes.json').read_text(encoding='utf-8'))
    data, system = inventory_check.load_classes()
    assert len(data) == len(declared['data']) and not data & system
    assert all(inventory_check.entry(name, (data, system)) == name for name in declared['data'])
    assert system == {'kalmex_private.worker_heartbeats', 'public.kalmex_jobs', 'public.ai_provider_models',
                      'public.ai_provider_health', 'kalmex_private.account_mails', 'kalmex_private.mind_job_keys'}
    assert all(len(reason) > 40 for reason in declared['system'].values())
    for name in ('auth.users', 'storage.objects', 'public.workspaces', 'supabase_migrations.schema_migrations'):
        assert name in data


@pytest.mark.needs_source('tools/self_host/inventory_check.py')
def test_inventory_check_exact_data_growing_system_and_unlisted_tables():
    from tools.self_host import inventory_check
    classes = ({'public.workspaces', 'auth.users'}, {'public.kalmex_jobs'})

    def inventory(rows, keys, extra=()):
        tables = [['public', 'workspaces', rows], ['auth', 'users', 1], ['public', 'kalmex_jobs', 2], *extra]
        return {'schemas': ['public', 'auth'], 'tables': tables,
                'keys': [['public', 'workspaces', keys], ['auth', 'users', 'u'], ['public', 'kalmex_jobs', 'j']]}

    before = inventory(3, 'a')
    grown = inventory(3, 'a')
    grown['tables'][2][2] = 5
    assert inventory_check.compare(before, grown, classes) == ([], ['public.kalmex_jobs 2 -> 5'])
    shrunk = inventory(3, 'a')
    shrunk['tables'][2][2] = 1
    assert inventory_check.compare(before, shrunk, classes)[0] == ['public.kalmex_jobs shrank 2 -> 1']
    assert inventory_check.compare(before, inventory(4, 'a'), classes)[0] == ['public.workspaces rows 3 -> 4']
    # Same count, other rows: the key checksum catches a replaced row.
    assert inventory_check.compare(before, inventory(3, 'b'), classes)[0] == ['public.workspaces keys differ (3 rows)']
    # A retired table named only by the sha256 of its name is listed all the same.
    import hashlib
    hashed = ({'public.workspaces', 'auth.users', 'sha256:' + hashlib.sha256(b'public.old_feature').hexdigest()},
              {'public.kalmex_jobs'})
    retired = inventory(3, 'a', extra=[['public', 'old_feature', 0]])
    retired['keys'].append(['public', 'old_feature', 'z'])
    assert inventory_check.compare(retired, retired, hashed) == ([], [])
    unlisted = inventory(3, 'a', extra=[['public', 'new_table', 0]])
    assert inventory_check.compare(before, unlisted, classes)[0] == ['UNLISTED public.new_table None -> 0']
    gone = inventory(3, 'a')
    gone['tables'] = gone['tables'][:2]
    assert inventory_check.compare(before, gone, classes)[0] == ['public.kalmex_jobs is gone (2 rows before)']
    no_keys = dict(before, keys=[])
    assert 'public.workspaces has no key checksum' in inventory_check.compare(before, no_keys, classes)[0]


def test_a_backup_made_while_a_job_ran_counts_none_of_the_rows_it_leaves_out(tmp_path):
    """v0.1.0 counted the sealed sign-in of a running job, although its archive never held the row: such a backup was
    refused by every restore. db/tests/test_self_host_isolation.py restores one made by this version."""
    from tools.recovery import backup
    from tools.self_host import backup_inventory as inventory
    assert backup.LEFT_OUT == {('kalmex_private', 'mind_job_keys')}
    (tmp_path / inventory.INVENTORY).write_text(json.dumps({
        'version': 1, 'schemas': ['kalmex_private', 'public'], 'keys': [],
        'tables': [['kalmex_private', 'mind_job_keys', 2], ['public', 'kalmex_mind_jobs', 2]]}), encoding='utf-8')
    counts = inventory.load(tmp_path, {'hashes': {inventory.INVENTORY: 'x'}})[1]
    assert counts == {('kalmex_private', 'mind_job_keys'): 0, ('public', 'kalmex_mind_jobs'): 2}


def test_a_backup_needs_only_the_client_programs_an_installed_copy_has(tmp_path, monkeypatch):
    """The installed image holds pg_dump and pg_restore and no server (Backend.Dockerfile, KALMEX_PG_BIN=/usr/bin)."""
    from db import cluster
    for tool in ('pg_dump', 'pg_restore'):
        (tmp_path / (tool + cluster.EXE)).write_bytes(b'')
    monkeypatch.setenv('KALMEX_PG_BIN', str(tmp_path))
    assert cluster.find_bin(('pg_dump',)) == cluster.find_bin(('pg_restore',)) == tmp_path.resolve()
    with pytest.raises(RuntimeError):
        cluster.find_bin()      # a test cluster still needs the server
    assert 'find_bin((tool,))' in (ROOT / 'tools' / 'recovery' / 'backup.py').read_text(encoding='utf-8')


@pytest.mark.needs_source('tools/self_host/inventory_check.py')
def test_every_table_the_migrations_make_has_its_class_for_the_restore_check():
    """A table missing from table_classes.json fails the clean-computer run, forty minutes later than here."""
    from services.registry.guard import migration_tables
    from tools.self_host import inventory_check
    data, system = inventory_check.load_classes()
    made = {name if '.' in name else f'public.{name}' for name in migration_tables(ROOT)}
    assert made and sorted(name for name in made if inventory_check.entry(name, (data, system)) not in data | system) == []


# ------------------------------------------------------------------ whose request it is, and the page's own rules

def test_the_web_server_names_the_visitor_itself():
    conf = (ROOT / 'deploy/self-host/web.conf').read_text(encoding='utf-8')
    services = json.loads((ROOT / 'compose.yaml').read_text())['services']
    assert services['backend']['environment']['KALMEX_TRUST_PROXY'] == '1'
    # nobody but the container itself is believed about a visitor's address until the operator names a proxy
    assert services['web']['environment']['KALMEX_TRUSTED_PROXY'] == '${KALMEX_TRUSTED_PROXY:-127.0.0.1}'
    assert conf.count('proxy_set_header X-Real-IP $remote_addr;') == conf.count('proxy_set_header X-Forwarded-For $remote_addr;') == 2
    assert '$proxy_add_x_forwarded_for' not in conf and '$http_x_' not in conf


@pytest.mark.needs_source('frontend/vercel.json')
def test_the_web_server_sends_the_hosted_page_policy():
    conf = (ROOT / 'deploy/self-host/web.conf').read_text(encoding='utf-8')
    hosted = json.loads((ROOT / 'frontend/vercel.json').read_text())['headers'][0]['headers']
    policy = next(h['value'] for h in hosted if h['key'] == 'Content-Security-Policy').replace('; upgrade-insecure-requests', '')
    assert f'add_header Content-Security-Policy "{policy}" always;' in conf


def test_the_sign_in_service_counts_each_visitor_and_makes_codes_nobody_guesses():
    env = json.loads((ROOT / 'compose.yaml').read_text())['services']['auth']['environment']
    assert env['GOTRUE_RATE_LIMIT_HEADER'] == 'X-Forwarded-For'
    # the web server writes that header itself, and the gateway between them passes it on as it came
    gateway = (ROOT / 'deploy/self-host/gateway.conf').read_text(encoding='utf-8')
    assert 'X-Forwarded-For' not in gateway and 'proxy_pass_request_headers' not in gateway
    # ten digits is the longest code; the page with six boxes is never shown here, because no address is confirmed by mail
    assert env['GOTRUE_MAILER_OTP_LENGTH'] == 10 and env['GOTRUE_MAILER_AUTOCONFIRM'] == 'true'


@pytest.mark.parametrize('path,goes_to', [
    ('/supabase/auth/v1/token', 'http://gateway_now/auth/v1/'), ('/supabase/verify', 'http://gateway_now/verify'),
    ('/supabase/rest/v1/kalmex_usage_ledger', None), ('/supabase/storage/v1/object/public/instagram-uploads/x.html', None),
    ('/supabase/mail-templates/invite.html', None), ('/supabase/', None), ('/supabase/verify/x', None),
])
def test_a_visitor_reaches_only_the_sign_in_service_behind_kalmex(path, goes_to):
    conf = (ROOT / 'deploy/self-host/web.conf').read_text(encoding='utf-8')
    rules = [(exact, prefix, body) for exact, prefix, body in re.findall(r'location (= )?(/\S*) \{([^}]*)\}', conf)
             if path == prefix or (not exact and path.startswith(prefix))]
    body = max(rules, key=lambda r: (bool(r[0]), len(r[1])))[2]          # nginx: an exact one first, then the longest
    assert (f'proxy_pass {goes_to};' in body) if goes_to else body.strip() == 'return 404;'


@pytest.mark.parametrize('self_host,header,seen', [
    ('1', '192.168.1.20', '192.168.1.20'), ('1', '8.8.8.8', '8.8.8.8'), ('1', 'nonsense', '172.18.0.5'),
    ('', '192.168.1.20', '172.18.0.5'),        # a hosted proxy never vouches for a private address
])
def test_a_visitor_of_the_local_network_counts_on_a_self_hosted_install(monkeypatch, self_host, header, seen):
    from services.geo import client_ip
    monkeypatch.setenv('KALMEX_TRUST_PROXY', '1')
    monkeypatch.setenv('KALMEX_SELF_HOST', self_host)
    assert client_ip({'client': ('172.18.0.5', 1), 'headers': [(b'x-real-ip', header.encode())]}) == seen


# ------------------------------------------------------------------ a new password without mail

def _reset(answer, passwords=('a new password', 'a new password')):
    calls, typed = [], iter(passwords)

    def run(root, *args, given=None):
        calls.append((args, given))
        if isinstance(answer, Exception):
            raise answer
        return answer
    cli.reset_password(ask=lambda _: ' Person@Example.test ', ask_hidden=lambda _: next(typed), run=run)
    return calls


def test_reset_password_asks_here_and_hands_the_password_over_unseen(capsys):
    (args, given), = _reset('noise\n' + messages.PASSWORD_CHANGED + '\n')
    assert args[:3] == ('exec', '-T', 'backend') and not any('password' in a and a != 'tools.self_host.reset_password' for a in args)
    assert json.loads(given) == {'email': 'Person@Example.test', 'password': 'a new password'}
    assert capsys.readouterr().out.strip() == messages.PASSWORD_CHANGED


@pytest.mark.parametrize('answer,said', [
    (messages.PASSWORD_NO_ACCOUNT, messages.PASSWORD_NO_ACCOUNT), (messages.PASSWORD_REFUSED, messages.PASSWORD_REFUSED),
    ('Traceback postgresql://secret', messages.PASSWORD_FAILED), ('', messages.PASSWORD_FAILED),
    (messages.HostRefusal(messages.DOCKER_FAILED), messages.PASSWORD_FAILED)])
def test_reset_password_says_why_nothing_changed(answer, said):
    with pytest.raises(messages.HostRefusal) as refused:
        _reset(answer)
    assert str(refused.value) == said


def test_reset_password_stops_when_the_two_differ():
    with pytest.raises(messages.HostRefusal, match='not the same'):
        _reset(messages.PASSWORD_CHANGED, ('one password', 'another one'))
