"""Local checks of secret generation, compose topology and fail-closed upgrades."""
import ast
import importlib.util
import json
import shlex
import tarfile
import io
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
    assert {key: text.replace('<br>', '\n') for key, text, _ in rows} == expected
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


KEPT = messages.ROWS_KEPT.format(table='public.push_tokens', rows=3)
WORK = messages.WORK_KEPT.format(why='older work is still in the list of jobs. End it (kalmex_jobs of the kind work_item), then start the upgrade again. '
                                     'docs/self-host/SETTINGS.md says more.')


@pytest.mark.parametrize('ended, log, said', [
    ('service "migrate" didn\'t complete successfully: exit 1', KEPT + '\n', KEPT),
    ('service "migrate" didn\'t complete successfully: exit 1', 'an earlier start\n' + WORK + '\n', WORK),
    ('service "migrate" didn\'t complete successfully: exit 1', KEPT.replace('public.push_tokens', 'postgresql://kalmex@db:5432') + '\n', messages.DOCKER_FAILED),
    ('service "migrate" didn\'t complete successfully: exit 1', KEPT + '\nERROR: later\n', messages.DOCKER_FAILED),
    ('service "migrate" didn\'t complete successfully: exit 1', messages.DATABASE_NEWER + '\n', messages.DATABASE_NEWER),
    ('service "migrate" didn\'t complete successfully: exit 1', 'ERROR: the table x holds rows\n', messages.DOCKER_FAILED),
    ('service "migrate" didn\'t complete successfully: exit 1', messages.PROVISION_FAILED + '\n', messages.DOCKER_FAILED),
    ('service "provision" didn\'t complete successfully: exit 1', KEPT + '\n', messages.DOCKER_FAILED),      # said by an earlier start
], ids=['rows', 'older work', 'rows and something that is no table', 'rows said by an earlier start', 'a newer database', 'a raw error', 'another failure', 'another container'])


def test_a_start_that_the_database_stopped_says_what_stopped_it(monkeypatch, capsys, ended, log, said):
    from subprocess import CompletedProcess

    def run(args, **kwargs):
        if 'logs' in args:
            assert args[-1] == 'migrate'
            return CompletedProcess(args, 0, log, '')
        return CompletedProcess(args, 1, '', f'private fixture details\n Container kalmex-migrate-1 Error {ended}\n{ended}')

    monkeypatch.setattr(cli.subprocess, 'run', run)
    with pytest.raises(messages.HostRefusal) as caught:
        cli.compose(ROOT, 'up', '-d', '--force-recreate', '--wait', '--wait-timeout', '300')
    assert str(caught.value) == said
    for text in (messages.ROWS_KEPT, messages.WORK_KEPT):
        assert 'kalmex up in its folder' in text and 'nothing was changed' in text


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
    link to the app's /reset/new and /confirm pages (found by the proof run on v2.199.0)."""
    env = json.loads((ROOT / 'compose.yaml').read_text())['services']['auth']['environment']
    for name, kind in (('confirm-signup', 'CONFIRMATION'), ('reset-password', 'RECOVERY'), ('magic-link', 'MAGIC_LINK')):
        assert env[f'GOTRUE_MAILER_TEMPLATES_{kind}'] == f'http://gateway:8000/mail-templates/{name}.html'
        assert env[f'GOTRUE_MAILER_SUBJECTS_{kind}'].strip()
        page = (ROOT / 'deploy/self-host/mail' / (name + '.html')).read_text(encoding='utf-8')
        assert '{{ .SiteURL }}' in page and '{{ .TokenHash }}' in page


def test_compose_pins_dependencies_and_one_loopback_port():
    compose = json.loads((ROOT / 'compose.yaml').read_text())
    # with a fixed name every unpacked copy would be the same installation, and a second one would land on the first
    assert 'name' not in compose
    services = compose['services']
    assert set(('db', 'auth', 'storage', 'rest', 'backend', 'worker', 'web', 'init', 'migrate')) <= services.keys()
    built = {name: value for name, value in services.items() if 'build' in value}
    assert {'init', 'provision', 'migrate', 'backend', 'worker', 'web', 'recover', 'maintenance'} <= built.keys()
    for name, service in built.items():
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


def test_every_image_carries_the_installation_and_the_version():
    """Two installations never share an image, and neither do two versions of one: the folder of the version before, used again to go back, would
    run the newer program on the data it restored. `docker compose up -d` builds nothing when it finds an image of that name."""
    built = {name: value['image'] for name, value in json.loads((ROOT / 'compose.yaml').read_text())['services'].items() if 'build' in value}
    version, = {image.rpartition(':-')[2] for image in built.values()}
    assert re.fullmatch(r'v\d+\.\d+\.\d+}', version), 'one version, the same in every name'
    kinds = {'init': 'init', 'web': 'web'}
    assert built == {name: '${COMPOSE_PROJECT_NAME:-kalmex}-' + kinds.get(name, 'backend') + ':${KALMEX_RELEASE:-' + version for name in built}
    # a commit that is released under a tag names that tag
    tags = subprocess.run(['git', 'tag', '--points-at', 'HEAD', 'v*'], cwd=ROOT, capture_output=True, text=True)
    assert tags.returncode or not tags.stdout.split() or version[:-1] in tags.stdout.split(), 'compose.yaml names another version than the tag'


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


@pytest.mark.parametrize('tag,named', [(None, r'[0-9a-f]{7,40}'), ('v1.2.3', r'v1\.2\.3')])
def test_a_package_without_git_knows_its_version(tmp_path, monkeypatch, tag, named):
    from services import health
    for name in ('GIT_SHA', 'KALMEX_VERSION'):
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


def test_the_commands_read_what_docker_compose_reads_in_that_folder(tmp_path, monkeypatch):
    """With a file named to it, Compose leaves compose.override.yaml out: memory limits and mounts of a person were gone after `kalmex up`."""
    asked = []
    monkeypatch.setattr(cli.subprocess, 'run', lambda args, **how: asked.append((args, how)) or subprocess.CompletedProcess(args, 0, '', ''))
    monkeypatch.delenv('KALMEX_OFFLINE_ACCEPTANCE', raising=False)
    monkeypatch.setenv('COMPOSE_FILE', 'C:/another/project/docker-compose.yml')          # set in this terminal for another project
    monkeypatch.setenv('KALMEX_PORT', '8090')
    cli.compose(tmp_path, 'up', '-d')
    args, how = asked.pop()
    assert 'COMPOSE_FILE' not in how['env'] and how['env']['KALMEX_PORT'] == '8090'
    assert args == ['docker', 'compose', '--project-directory', str(tmp_path), 'up', '-d'] and how['cwd'] == tmp_path
    monkeypatch.setenv('KALMEX_OFFLINE_ACCEPTANCE', '1')
    cli.compose(tmp_path, 'up', '-d')
    assert [x for x in asked[0][0] if x.endswith('.yaml')] == [str(tmp_path / 'compose.yaml'), str(tmp_path / 'deploy/self-host/acceptance.yaml')]


def test_busy_port_names_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); sock.listen()
        with pytest.raises(RuntimeError, match=str(sock.getsockname()[1])):
            cli.check_port(sock.getsockname()[1])


def config_of(name, port='8080', origin='http://localhost:8080', backups='.'):
    return json.dumps({'name': name, 'services': {
        'web': {'ports': [{'published': port}]}, 'backend': {'environment': {'ALLOWED_ORIGIN': origin}, 'image': f'{name}-backend:v2.0.0'},
        'recover': {'volumes': [{'source': 'kalmex_storage', 'target': '/storage'}, {'source': str(backups), 'target': '/backups'}]}}})


@pytest.mark.parametrize('running, held, image, outcome', [
    (['db', *cli.WRITERS], True, 'kalmex-backend:v2.0.0', 'already'),          # this installation runs
    (['db', *cli.WRITERS], True, 'kalmex-backend:v1.9.0', 'v1.9.0'),           # it runs, out of the folder of another version
    (['db', *cli.WRITERS], True, 'kalmex-backend:local', 'v0.1.1 or older'),   # up to v0.1.1 an image did not say its version
    (['db', *cli.WRITERS], True, 'sha256:0123456789ab', 'already'),            # built again since: Docker then shows a number, also when nothing changed
    ([], True, '', 'busy'),                         # somebody else holds the port
    (['db', 'web'], False, '', 'busy'),             # this one runs on another port, a stranger holds the one asked for
    (['db', 'web'], True, '', 'start'),             # this one runs only in part: it is started as usual
], ids=['running', 'another-version', 'an-unnamed-version', 'built-again', 'stranger', 'other-port', 'partly'])


@pytest.mark.parametrize('listed', ['{}', '[{}]'], ids=['a line each', 'one list'])          # Compose changed its form
def test_up_on_a_held_port_asks_who_holds_it(monkeypatch, capsys, running, held, image, outcome, listed):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); sock.listen()
        port = sock.getsockname()[1]
        origin = f'http://localhost:{port}'
        started = []

        def run(args, **kwargs):
            done = lambda out='': subprocess.CompletedProcess(args, 0, out, '')
            if 'config' in args:
                return done(config_of('kalmex', str(port), origin))
            if args[-2:] == ['json', 'backend']:
                return done(listed.replace('{}', json.dumps({'Service': 'backend', 'Image': image})) + '\n')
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
    elif outcome != 'start':
        assert (code, said.err.strip(), started) == (1, messages.OTHER_RUNNING.format(origin=origin, running=outcome, own='v2.0.0'), [])
        assert outcome in said.err and 'docker compose stop' in said.err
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
    (first / '.env').write_text("KALMEX_PORT=8090\nKALMEX_RELEASE=mine\nKALMEX_SMTP_PASSWORD='a$b#c'\n", encoding='utf-8')     # the name of its images stays its own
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
    project['ConfigFiles'] = f"{old / 'compose.yaml'},{old / 'compose.override.yaml'}"       # started with a file of its own beside it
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


def test_restore_takes_safety_backup_before_restoring(tmp_path):
    calls = []
    (tmp_path / 'snapshot').mkdir()

    def run(root, *args):
        if args[0] == 'config':
            return config_of('kalmex', backups=tmp_path)
        calls.append(args)
    cli.operate('restore', name='snapshot', run=run)
    assert calls[2][-2] == 'backup'
    assert calls[3][-2:] == ('restore', 'snapshot')


@pytest.mark.parametrize('there, said', [(['before-changes', 'baseline', 'baseline-copy', 'baseline-copy.partial-12'], 'baseline, before-changes'), ([], 'none'), (None, 'none')])
def test_a_name_that_is_no_backup_stops_nothing_and_names_those_there_are(tmp_path, there, said):
    """It read as if the backup were damaged, and Kalmex had been stopped for it."""
    calls = []
    for name in there or ():
        (tmp_path / 'backups' / name).mkdir(parents=True)
    if there == []:
        (tmp_path / 'backups').mkdir()

    def run(root, *args):
        calls.append(args[0])
        return config_of('kalmex', backups=tmp_path / 'backups')
    with pytest.raises(messages.HostRefusal) as refused:
        cli.operate('restore', name='basline', run=run)
    assert calls == ['config'] and str(refused.value) == messages.NO_BACKUP.format(name='basline', names=said)


def test_a_name_a_backup_has_already_stops_nothing_either(tmp_path):
    """It was called a fault of the disk, and Kalmex stayed stopped. The README's own example has a name."""
    calls = []
    (tmp_path / 'before-changes').mkdir()

    def run(root, *args):
        calls.append(args[0])
        return config_of('kalmex', backups=tmp_path)
    with pytest.raises(messages.HostRefusal) as refused:
        cli.operate('backup', name='before-changes', run=run)
    assert calls == ['config'] and str(refused.value) == messages.BACKUP_THERE.format(name='before-changes')


@pytest.mark.parametrize('running, started', [
    (['db', *cli.WRITERS], [('start', *cli.WRITERS)]), (['db', 'auth', 'rest', 'storage'], [('start', 'auth', 'storage', 'rest')]), (['db'], [])],
    ids=['all', 'stopped at newer data', 'stopped'])
def test_a_backup_starts_again_what_ran_before_it(tmp_path, running, started):
    """On data of a newer version only a part runs: starting the rest failed, and a backup that was made was called a failure."""
    calls = []

    def run(root, *args):
        if args[0] == 'config':
            return config_of('kalmex', backups=tmp_path)
        calls.append(args)
        return '\n'.join(running) if args[0] == 'ps' else ''
    cli.operate('backup', name='nightly', run=run)
    assert [c for c in calls if c[0] == 'start'] == started and calls.index(('stop', *cli.WRITERS)) < len(calls) - len(started)


@pytest.mark.parametrize('stream', ['stdout', 'stderr'])
def test_restore_refusal_is_visible_without_replaying_container_logs(monkeypatch, capsys, stream, tmp_path):
    from subprocess import CompletedProcess
    (tmp_path / 'fixture').mkdir()

    def run(args, **kwargs):
        if 'config' in args:
            return CompletedProcess(args, 0, config_of('kalmex', backups=tmp_path), '')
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


# ------------------------------------------------------------------ whose request it is, and the page's own rules

def test_the_web_server_names_the_visitor_itself():
    conf = (ROOT / 'deploy/self-host/web.conf').read_text(encoding='utf-8')
    services = json.loads((ROOT / 'compose.yaml').read_text())['services']
    assert services['backend']['environment']['KALMEX_TRUST_PROXY'] == '1'
    # nobody but the container itself is believed about a visitor's address until the operator names a proxy
    assert services['web']['environment']['KALMEX_TRUSTED_PROXY'] == '${KALMEX_TRUSTED_PROXY:-127.0.0.1}'
    assert conf.count('proxy_set_header X-Real-IP $remote_addr;') == conf.count('proxy_set_header X-Forwarded-For $remote_addr;') == 2
    assert '$proxy_add_x_forwarded_for' not in conf and '$http_x_' not in conf


def test_the_browser_asks_for_the_page_each_time_so_an_upgrade_is_seen():
    conf = (ROOT / 'deploy/self-host/web.conf').read_text(encoding='utf-8')
    assert 'map $uri $page_cache { /index.html no-cache; }' in conf and '  add_header Cache-Control $page_cache always;' in conf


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
    ('/supabase/rest/v1/kalmex_usage_ledger', None), ('/supabase/storage/v1/object/public/a-store/x.html', None),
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
