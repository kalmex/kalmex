"""Real database backup round trip and cross-business key boundaries."""
import asyncio
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from io import StringIO
import json
import base64
import importlib.util
import os
import re
import secrets
from pathlib import Path
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace
import uuid
import httpx
import psycopg
import pytest
from db.cluster import Cluster
from db.tests import appstack, chat_state
from tools.self_host import maintenance, cli, restore_messages as messages
from tools.self_host import restore_switch
from tools.self_host.fake_backend import FAKE_KEY, provider
from backend.services.backup_integrity import digest
from tools.recovery import backup as recovery


@contextmanager
def installation_vault(monkeypatch, master):
    """Use this fixture installation's key even inside another app stack."""
    with monkeypatch.context() as patch:
        patch.delenv('KALMEX_VAULT_KEYS', raising=False)
        patch.setenv('KALMEX_VAULT_KEY', master)
        yield patch


def test_backup_restore_and_pre_upgrade_with_real_database(tmp_path, monkeypatch, capsys):
    destination, outside = tmp_path / 'snapshot', tmp_path / 'outside'
    storage = tmp_path / 'storage'
    storage.mkdir()
    state_file = tmp_path / 'installation.json'
    master = base64.b64encode(secrets.token_bytes(32)).decode()

    with Cluster() as cluster:
        source = appstack.start(cluster)
        assert source is not None, 'the installer test requires PostgREST'
        try:
            owner, workspace = source.owner_with_workspace('Local installation')
            with installation_vault(monkeypatch, master):
                response = source.call('PUT', '/workspace/connections', owner.token, workspace,
                                       json={'values': {'ANTHROPIC_API_KEY': FAKE_KEY}})
            assert response.status_code == 200
            dsn = source.stack.dsn()
            name, version = f'{uuid.uuid4()}.png', 'fixture-version'
            with psycopg.connect(dsn) as conn:
                # The test shim omits the upstream Storage object's version column.
                conn.execute('alter table storage.objects add column if not exists version text')
                conn.execute("insert into storage.objects(bucket_id,name,version) values('kalmex-work-private',%s,%s)", (name, version))
                conn.execute('create schema customer_fixture')
                conn.execute('create schema empty_fixture')
                conn.execute('create table customer_fixture.records (id int primary key, value text)')
                conn.execute("insert into customer_fixture.records values (1, 'saved row')")
                running_job(conn, source, owner, workspace)
            obj = storage / maintenance.storage_path({'bucket_id': 'kalmex-work-private', 'name': name, 'version': version})
            obj.parent.mkdir(parents=True)
            obj.write_bytes(b'fake file bytes')
            installation = {'password': secrets.token_hex(32), 'admin': source.admin_token, 'vault': master,
                            'jwt': source.stack.secret, 'anon': source.stack.anon_key, 'service': source.stack.service_key}
            state_file.write_text(json.dumps(installation))
            steps = []

            install = tmp_path / 'installation'
            install.mkdir()
            shutil.copyfile(cli.ROOT / 'compose.yaml', install / 'compose.yaml')
            (install / '.env').write_text('COMPOSE_PROJECT_NAME=test-upgrade\n')

            def execute(root, *args):
                assert root == install
                steps.append(args)
                if args == ('config', '--format', 'json'):
                    return json.dumps({'name': 'test-upgrade'})
                if args[-2:-1] == ('backup',):
                    maintenance.backup(dsn, storage, destination, outside, state_file)
                elif args[0] == 'build':
                    recovery.verify(destination)
                    assert (destination / 'installation.json').read_bytes() == state_file.read_bytes()

            with monkeypatch.context() as local:
                local.setattr(cli, 'ROOT', install)
                cli.operate('upgrade', source=install, run=execute)
            assert [step[0] for step in steps] == ['config', 'config', 'run', 'stop', 'run', 'build', 'pull', 'up']
            assert steps[2][-1] == 'folder' and steps[4][-2] == 'backup'
            # a person copies a backup away: Windows refuses a path of more than 260 letters
            assert max(len(path.relative_to(destination).as_posix()) for path in destination.rglob('*')) < 80
            damaged = damaged_backups(tmp_path, destination, dsn)
            with psycopg.connect(dsn) as conn:
                source_rows = table_hashes(conn)
                assert conn.execute('select count(*) from kalmex_private.mind_job_keys').fetchone()[0] == 1
        finally:
            source.stop()

    # A second real cluster, started after the first is stopped. Provision roles in
    # the control database and restore into a separate, completely empty database.
    with Cluster() as cluster:
        from db.migrate import SHIM
        with psycopg.connect(cluster.dsn(), autocommit=True) as conn:
            conn.execute(SHIM.read_text(encoding='utf-8'))
            conn.execute('create role supabase_storage_admin login')
            # The database image's superuser: the restore switch connects as it.
            conn.execute(f'create role {restore_switch.ADMIN} superuser login')
        cluster.create_db('restored')
        target = cluster.dsn('restored')
        restored_files = tmp_path / 'restored'
        recovery.full_restore(target, destination, restored_files)
        # a backup of v0.1.1 and older holds the files under their own long names
        cluster.create_db('restored_earlier')
        earlier = as_an_earlier_version_made_it(destination, tmp_path / 'earlier')
        recovery.full_restore(cluster.dsn('restored_earlier'), earlier, tmp_path / 'restored-earlier')
        assert maintenance.verified_backup(earlier)[0]['hashes'].keys() >= {'files/' + file for file in recovery.files(storage)}
        assert recovery.files(tmp_path / 'restored-earlier') == recovery.files(storage)
        from services import vault
        with psycopg.connect(target) as conn:
            restored_rows = table_hashes(conn)
            assert restored_rows.keys() == source_rows.keys()
            differ = {table for table in source_rows if restored_rows[table] != source_rows[table]}
            assert differ == {('kalmex_private', 'mind_job_keys')}, 'backup omitted tables or rows'
            assert conn.execute('select count(*) from kalmex_private.mind_job_keys').fetchone()[0] == 0
            row = conn.execute("select to_jsonb(s) from workspace_secrets s where user_id=%s and name='ANTHROPIC_API_KEY'",
                               (workspace,)).fetchone()[0]
            assert FAKE_KEY not in str(row)
            wrong_key = base64.b64encode(secrets.token_bytes(32)).decode()
            with installation_vault(monkeypatch, wrong_key) as restored_keys:
                with pytest.raises(vault.VaultError):
                    vault.decrypt(workspace, 'ANTHROPIC_API_KEY', row)
                restored_keys.setenv('KALMEX_VAULT_KEY', installation['vault'])
                assert vault.decrypt(workspace, 'ANTHROPIC_API_KEY', row) == FAKE_KEY
        assert recovery.files(storage) == recovery.files(restored_files)
        (outside / 'installation.json').write_text('tampered')
        with pytest.raises(ValueError, match='integrity'):
            recovery.verify(outside)
        operational = tmp_path / 'operational'
        operational.mkdir()
        restored_secrets = tmp_path / 'secrets'
        restored_secrets.mkdir()
        assert_restore_refusals_leave_installation_untouched(
            target, destination, damaged, restored_files, restored_secrets, operational, monkeypatch)
        active_inode = (restored_files / 'active-only.txt').stat().st_ino
        # Stands in for the image's background workers (pg_cron, pg_net), which stay connected to the live database.
        worker = psycopg.connect(target, autocommit=True)
        run_maintenance(target, restored_files, restored_secrets, destination.parent,
                        ['restore', destination.name], monkeypatch)
        with pytest.raises(psycopg.OperationalError):
            worker.execute('select 1')
        worker.close()
        promoted = json.loads(capsys.readouterr().out.splitlines()[-1])
        assert promoted['restored'] is True
        restored_state = json.loads((restored_secrets / 'installation.json').read_text())
        assert restored_state == installation
        assert recovery.files(storage) == recovery.files(restored_files, ignore=restore_switch.storage_ignore)
        previous_file = next(restored_files.glob('previous-files-*')) / 'active-only.txt'
        assert previous_file.read_bytes() == b'active file'
        assert previous_file.stat().st_ino == active_inode
        with psycopg.connect(target) as conn:
            assert conn.execute('select 1 from pg_database where datname=%s', (promoted['previous_database'],)).fetchone()
        assert_restored_chat(source, owner, workspace, target, restored_state, monkeypatch)

        for position, committed in (
            ('staging', False), ('before-commit', False), ('after-commit', True), ('between-renames', True),
            ('bootstrap-order', True), ('missing-staged-copies', False),
        ):
            assert_kill_recovery(cluster, tmp_path, position, committed, destination,
                                 installation, source, owner, workspace, monkeypatch, capsys)


def as_an_earlier_version_made_it(backup, folder):
    shutil.copytree(backup, folder)
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    for short, name in manifest.pop('files').items():
        target = folder / 'files' / name
        target.parent.mkdir(parents=True, exist_ok=True)
        (folder / 'files' / short).rename(target)
    manifest['hashes'] = recovery.files(folder)
    manifest['hashes'].pop('manifest.json')
    (folder / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
    return folder


def admin_dsn(cluster):
    """The cluster with the database image's superuser, which the restore switch connects as."""
    with psycopg.connect(cluster.dsn(), autocommit=True) as conn:
        conn.execute(f'create role {restore_switch.ADMIN} superuser login')
    return cluster.dsn()


def run_maintenance(dsn, storage, secrets_root, backup_root, argv, monkeypatch, refresh=None):
    with monkeypatch.context() as patch:
        patch.setenv('KALMEX_DATABASE_URL', dsn)
        maintenance.main(argv, storage=storage, secrets_root=secrets_root, backup_root=backup_root, refresh=refresh)


def assert_bootstrap_order(cluster, folder, target, storage, secrets_root, operational, monkeypatch, capsys):
    from tools.self_host.restore_state import service_start

    spec = importlib.util.spec_from_file_location('bootstrap', cli.ROOT / 'deploy/self-host/bootstrap.py')
    bootstrap = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bootstrap)
    public = folder / 'public'
    public.mkdir()
    (public / 'runtime-config.js').write_text('original configuration')
    paths = dict(root=secrets_root, public=public, storage=storage, pgdata=cluster.data)
    journal = secrets_root / restore_switch.JOURNAL
    saved_journal = journal.read_bytes()
    journal.unlink()

    def snapshot():
        return {path: (path.read_bytes(), path.stat().st_mtime_ns)
                for root in (secrets_root, storage, public) for path in root.rglob('*') if path.is_file()}

    before = snapshot()
    calls = []

    def start(service):
        if service == 'inspect':
            return bootstrap.main(['inspect'], **paths)
        if service == 'db':
            # Compose starts init first and only starts db after init succeeds.
            assert bootstrap.main([], **paths) == 0
            assert service_start('db', secrets_root, storage, cluster.data) == 0
            if not journal.exists():
                assert snapshot() == before
                pg_ctl = cluster.bin / ('pg_ctl.exe' if os.name == 'nt' else 'pg_ctl')
                result = subprocess.run(
                    [str(pg_ctl), 'restart', '-D', str(cluster.data), '-w', '-t', '30',
                     '-m', 'fast', '-l', str(cluster.log)],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=75)
                assert result.returncode == 0, cluster.read_log()
        elif service == 'recover':
            try:
                run_maintenance(target, storage, secrets_root, operational, ['recover'], monkeypatch,
                                refresh=lambda: maintenance.refresh_environment(secrets_root, public))
            except messages.PublicRefusal as exc:
                messages.emit_refusal(exc)
                return 1
        else:
            assert service == '300'
            assert service_start('backend', secrets_root, storage, cluster.data) == 0
        return 0

    def compose(args, **kwargs):
        if args[-3:] == ['config', '--format', 'json']:
            calls.append('config')
            config = {'name': 'restored', 'services': {'web': {'ports': [{'published': '18942'}]},
                      'backend': {'image': 'restored-backend:v0.0.1', 'environment': {'ALLOWED_ORIGIN': 'http://localhost:18942'}}}}
            return subprocess.CompletedProcess(args, 0, json.dumps(config), '')
        calls.append(args[-1])
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = start(args[-1])
        return subprocess.CompletedProcess(args, status, stdout.getvalue(), stderr.getvalue())

    with monkeypatch.context() as patch:
        patch.setattr(cli, 'check_port', lambda port: None)
        patch.setattr(cli, 'subprocess', SimpleNamespace(run=compose))
        capsys.readouterr()
        assert cli.main(['up']) == 1
        assert calls == ['inspect', 'config', 'db', 'recover']
        assert capsys.readouterr().err.strip() == messages.ORPHAN_COMMITTED
        assert snapshot() == before
        assert not (secrets_root / 'installation.json').exists()

        journal.write_bytes(saved_journal)
        calls.clear()
        assert cli.main(['up']) == 0
        assert calls == ['inspect', 'config', 'db', 'recover', '300']
        assert 'http://localhost:18942' in capsys.readouterr().out
        assert (public / 'runtime-config.js').read_text() != 'original configuration'


def assert_kill_recovery(cluster, root, position, committed, backup, restored_state,
                         source, owner, workspace, monkeypatch, capsys):
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    from services import vault

    folder = root / position
    folder.mkdir()
    name = 'active_' + position.replace('-', '_')
    cluster.create_db(name)
    target = cluster.dsn(name)
    storage, secrets_root, operational = (folder / name for name in ('files', 'secrets', 'backups'))
    secrets_root.mkdir()
    operational.mkdir()
    recovery.full_restore(target, backup, storage)
    active_state = dict(restored_state, password=secrets.token_hex(32),
                        vault=base64.b64encode(secrets.token_bytes(32)).decode())
    secret = secrets_root / 'installation.json'
    secret.write_text(json.dumps(active_state), encoding='utf-8')
    (storage / 'active-only.txt').write_bytes(b'active file')
    with installation_vault(monkeypatch, active_state['vault']):
        encrypted = vault.encrypt(workspace, 'ANTHROPIC_API_KEY', FAKE_KEY)
    with psycopg.connect(target) as conn:
        conn.execute("update customer_fixture.records set value='active row'")
        conn.execute("update workspace_secrets set ciphertext=%(ciphertext)s, nonce=%(nonce)s, key_id=%(key_id)s "
                     "where name='ANTHROPIC_API_KEY'", encrypted)
        for role in ('postgres', restore_switch.ADMIN):
            conn.execute(sql.SQL('alter role {} password {}').format(sql.Identifier(role), sql.Literal(active_state['password'])))
        old_oid = conn.execute('select oid from pg_database where datname=%s', (name,)).fetchone()[0]

    hba = cluster.data / 'pg_hba.conf'
    original = hba.read_bytes()
    # Verify the decision window using password auth for the control and active DB.
    with psycopg.connect(cluster.dsn(), autocommit=True) as conn:
        hba.write_bytes(f'host template1,{name} postgres,{restore_switch.ADMIN} 127.0.0.1/32 scram-sha-256\n'.encode()
                        + original)
        conn.execute('select pg_reload_conf()')
    old_dsn = make_conninfo(target, password=active_state['password'])
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                psycopg.connect(target).close()
            except psycopg.OperationalError:
                break
            time.sleep(0.05)
        else:
            pytest.fail('Password authentication did not take effect')

        # Kill the maintenance command that Compose runs against mounted storage.
        kill_point = {'missing-staged-copies': 'before-commit', 'bootstrap-order': 'between-renames'}.get(
            position, position)
        kill_restore_worker(old_dsn, backup, storage, secrets_root, operational, kill_point, folder)
        journal = secrets_root / restore_switch.JOURNAL
        assert journal.exists()
        if position == 'after-commit':
            new_dsn = make_conninfo(target, password=restored_state['password'])
            with pytest.raises(psycopg.OperationalError):
                psycopg.connect(old_dsn).close()
            with psycopg.connect(new_dsn) as conn:
                assert conn.execute('select 1').fetchone() == (1,)
            saved_pointer = journal.read_bytes()
            saved_state = secret.read_bytes()
            saved_files = recovery.files(storage)
            journal.unlink()
            with pytest.raises(messages.RecoveryRefusal, match=messages.ORPHAN_COMMITTED):
                # The container has no password in its initial DSN.
                run_maintenance(target, storage, secrets_root, operational, ['recover'], monkeypatch)
            assert not journal.exists()
            assert secret.read_bytes() == saved_state
            assert recovery.files(storage) == saved_files
            journal.write_bytes(saved_pointer)
        if position == 'missing-staged-copies':
            pointer = json.loads(journal.read_bytes())
            assert pointer.keys() == {'id', 'phase', 'decision'}
            assert pointer['phase'] == 'switching' and pointer['decision'] is None
            shutil.rmtree(storage / ('.restore-' + pointer['id']))
            shutil.rmtree(secrets_root / ('.restore-' + pointer['id']))
            before_files = recovery.files(storage)
            before_secret = secret.read_bytes()
            before_journal = journal.read_bytes()
            with psycopg.connect(old_dsn) as conn:
                before_rows = table_hashes(conn)
                before_names = conn.execute('select oid, datname from pg_database order by oid').fetchall()
            with pytest.raises(messages.RecoveryRefusal) as caught:
                run_maintenance(old_dsn, storage, secrets_root, operational, ['recover'], monkeypatch)
            assert str(caught.value) == messages.STAGED_MISSING
            assert journal.read_bytes() == before_journal
            assert secret.read_bytes() == before_secret
            assert recovery.files(storage) == before_files
            with psycopg.connect(old_dsn) as conn:
                assert table_hashes(conn) == before_rows
                assert conn.execute('select oid, datname from pg_database order by oid').fetchall() == before_names
            return
        if position in ('between-renames', 'bootstrap-order'):
            kill_restore_worker(old_dsn, backup, storage, secrets_root, operational, 'during-recovery', folder)
            assert not secret.exists(), 'The second kill should leave the active state between renames'
        if position == 'bootstrap-order':
            assert_bootstrap_order(cluster, folder, target, storage, secrets_root, operational, monkeypatch, capsys)
        if position == 'between-renames':
            kill_restore_worker(old_dsn, backup, storage, secrets_root, operational, 'recovery-journal-write', folder)
            assert journal.with_suffix('.tmp').exists()
        if position in ('staging', 'after-commit'):
            kill_restore_worker(old_dsn, backup, storage, secrets_root, operational, 'recovery-cleanup', folder)
            assert json.loads(journal.read_bytes())['phase'] == 'done'
        if position != 'bootstrap-order':
            run_maintenance(old_dsn, storage, secrets_root, operational, ['recover'], monkeypatch)
        assert not (secrets_root / restore_switch.JOURNAL).exists()
        assert not list(secrets_root.glob('.restore-*'))
        assert not list(storage.glob('.restore-*'))
        state = json.loads(secret.read_text(encoding='utf-8'))
        assert state == (restored_state if committed else active_state)
        assert bool(list(secrets_root.glob('previous-*'))) == committed
        assert bool(list(storage.glob('previous-files-*'))) == committed
        if committed:
            previous_secret = next(secrets_root.glob('previous-*'))
            assert json.loads(previous_secret.read_text(encoding='utf-8')) == active_state
            previous_files = next(storage.glob('previous-files-*'))
            assert (previous_files / 'active-only.txt').read_bytes() == b'active file'
        with psycopg.connect(target, password=state['password']) as conn:
            assert conn.execute('select value from customer_fixture.records').fetchone()[0] == (
                'saved row' if committed else 'active row')
            active_oid = conn.execute('select oid from pg_database where datname=%s', (name,)).fetchone()[0]
            assert (active_oid != old_oid) == committed
            assert not any(re.fullmatch(r'restore_[0-9a-f]{12}', db)
                           for (db,) in conn.execute('select datname from pg_database'))
            row = conn.execute("select to_jsonb(s) from workspace_secrets s where name='ANTHROPIC_API_KEY'").fetchone()[0]
        with installation_vault(monkeypatch, state['vault']):
            assert vault.decrypt(workspace, 'ANTHROPIC_API_KEY', row) == FAKE_KEY
        active_files = recovery.files(storage, ignore=restore_switch.storage_ignore)
        expected = {name: seen for name, (_, seen) in recovery.stored_files(recovery.verify(backup)).items()}
        if not committed:
            expected['active-only.txt'] = digest(storage / 'active-only.txt')
        assert active_files == expected
    finally:
        with psycopg.connect(cluster.dsn(), autocommit=True) as conn:
            hba.write_bytes(original)
            conn.execute('select pg_reload_conf()')
    with monkeypatch.context() as patch:
        patch.setenv('PGPASSWORD', state['password'])
        assert_restored_chat(source, owner, workspace, target, state, patch)


def kill_restore_worker(dsn, backup, storage, secrets_root, operational, position, root):
    marker = root / ('marker-' + position)
    env = dict(os.environ, KALMEX_DATABASE_URL=dsn)
    args = [sys.executable, '-m', 'db.tests.test_self_host_isolation', str(backup), str(storage),
            str(secrets_root), str(operational), position, str(marker)]
    with subprocess.Popen(args, cwd=cli.ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as child:
        try:
            deadline = time.monotonic() + 90
            while not marker.exists():
                assert child.poll() is None, child.stdout.read().decode(errors='replace')
                if time.monotonic() > deadline:
                    pytest.fail('Restore did not reach ' + position)
                time.sleep(0.05)
        finally:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=15)
    assert child.returncode != 0
    deadline = time.monotonic() + 10
    while True:
        try:
            with restore_switch.maintenance_lock(secrets_root.resolve()):
                break
        except messages.MaintenanceRefusal:
            if time.monotonic() >= deadline:
                pytest.fail('Killed restore did not release the maintenance lock')
            time.sleep(0.05)


def restore_worker(folder, storage, secrets_root, operational, position, marker):
    # Widen the chosen boundary, then let the
    # parent perform a real TerminateProcess (SIGKILL on POSIX).
    from unittest.mock import patch

    def pause():
        Path(marker).touch()
        time.sleep(600)

    copytree = shutil.copytree
    copy2 = shutil.copy2
    commit = restore_switch.RestoreSwitch.commit
    cleanup = restore_switch.RestoreSwitch.cleanup
    move = restore_switch.move
    publish = restore_switch.publish
    recovering = position in ('during-recovery', 'recovery-journal-write', 'recovery-cleanup')
    switching = recovering

    def no_switch_copytree(source, target, *args, **kwargs):
        assert not switching, 'Storage was copied during the switch'
        return copytree(source, target, *args, **kwargs)

    def no_switch_copy(source, target, *args, **kwargs):
        assert not switching, 'A file was copied during the switch'
        result = copy2(source, target, *args, **kwargs)
        if position == 'staging' and 'restored' in Path(target).parts:         # with the files of the backup half there
            pause()
        return result

    def stop_at_transaction(switch, data, password):
        nonlocal switching
        switching = True
        if position == 'before-commit':
            with patch.object(psycopg.Connection, 'commit', lambda conn: pause()):
                commit(switch, data, password)
        else:
            commit(switch, data, password)
        if position == 'after-commit':
            pause()

    def stop_after_rename(source, target):
        move(source, target)
        if position == 'between-renames' or (position == 'during-recovery'
                                             and source == Path(secrets_root) / 'installation.json'):
            pause()

    def stop_in_journal_write(source, target):
        if position == 'recovery-journal-write' and target.name == restore_switch.JOURNAL:
            raw = source.read_bytes()
            assert json.loads(raw)['phase'] == 'done'
            source.write_bytes(raw[:len(raw) // 2])
            pause()
        publish(source, target)

    def stop_after_cleanup_secret(switch, data, decision):
        if position == 'recovery-cleanup':
            shutil.rmtree(data.secret_stage)
            pause()
        cleanup(switch, data, decision)

    with patch.object(shutil, 'copytree', no_switch_copytree), patch.object(shutil, 'copy2', no_switch_copy), \
            patch.object(restore_switch.RestoreSwitch, 'commit', stop_at_transaction), \
            patch.object(restore_switch.RestoreSwitch, 'cleanup', stop_after_cleanup_secret), \
            patch.object(restore_switch, 'publish', stop_in_journal_write), \
            patch.object(restore_switch, 'move', stop_after_rename):
        if recovering:
            maintenance.main(['recover'], storage=Path(storage), secrets_root=Path(secrets_root),
                             backup_root=Path(operational), refresh=None)
        else:
            maintenance.main(['restore', Path(folder).name], storage=Path(storage), secrets_root=Path(secrets_root),
                             backup_root=Path(folder).parent, refresh=None)


def damaged_backups(root, valid, dsn):
    cases = {}
    for name, option, message in (
        ('missing-schema', '--exclude-schema=customer_fixture', messages.SCHEMA),
        ('missing-empty-schema', '--exclude-schema=empty_fixture', messages.SCHEMA),
        ('missing-table', '--exclude-table=customer_fixture.records', messages.TABLE),
        ('missing-rows', '--exclude-table-data=customer_fixture.records', messages.ROWS),
    ):
        folder = root / name
        shutil.copytree(valid, folder)
        archive = folder / 'database.dump'
        recovery.pg('pg_dump', dsn, '--format=custom', '--no-owner', option, '--file=' + str(archive))
        manifest_path = folder / 'manifest.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        manifest['hashes']['database.dump'] = digest(archive)
        manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
        recovery.verify(folder)
        cases[folder] = message
    for name in ('half-written', 'wrong-checksum', 'legacy'):
        folder = root / name
        shutil.copytree(valid, folder)
        manifest_path = folder / 'manifest.json'
        if name == 'half-written':
            archive = folder / 'database.dump'
            with archive.open('r+b') as stream:
                stream.truncate(archive.stat().st_size // 2)
        else:
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            if name == 'wrong-checksum':
                manifest['hashes']['database.dump'] = '0' * 64
            else:
                (folder / 'database-inventory.json').unlink()
                del manifest['hashes']['database-inventory.json']
            manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
        cases[folder] = messages.MANIFEST if name == 'legacy' else messages.INTEGRITY
    return cases


def assert_restore_refusals_leave_installation_untouched(dsn, valid, cases, storage, secrets_root, operational, monkeypatch):
    with psycopg.connect(dsn) as conn:
        conn.execute("update customer_fixture.records set value = 'current row'")
        database_ids = conn.execute('select oid, datname from pg_database order by oid').fetchall()
    (storage / 'active-only.txt').write_bytes(b'active file')
    current_files = recovery.files(storage)
    secret = secrets_root / 'installation.json'
    secret.write_bytes(b'active installation state')
    def assert_unchanged():
        with psycopg.connect(dsn) as conn:
            assert conn.execute('select value from customer_fixture.records').fetchall() == [('current row',)]
            assert conn.execute('select oid, datname from pg_database order by oid').fetchall() == database_ids
        assert recovery.files(storage) == current_files
        assert secret.read_bytes() == b'active installation state'

    for folder, message in cases.items():
        with pytest.raises(messages.BackupRefusal) as caught:
            run_maintenance(dsn, storage, secrets_root, folder.parent, ['restore', folder.name], monkeypatch)
        assert str(caught.value) == message, folder.name
        assert_unchanged()

    def fail_before_commit(*args):
        raise OSError('fixture switch failure')

    with monkeypatch.context() as patch:
        patch.setattr(maintenance.RestoreSwitch, 'commit', fail_before_commit)
        with pytest.raises(messages.MaintenanceRefusal, match=messages.STORAGE_FAILED):
            run_maintenance(dsn, storage, secrets_root, valid.parent, ['restore', valid.name], monkeypatch)
    assert_unchanged()
    assert not list(operational.iterdir())


def running_job(conn, source, owner, workspace):
    """A background job that runs while the backup is made, with the sealed sign-in it holds until it ends."""
    chat = source.call('POST', '/brain/v2/chats', owner.token, workspace=workspace).json()['conversation_id']
    request = uuid.uuid4()
    conn.execute("insert into public.kalmex_chat_turns (id, user_id, conversation_id, author_id, message, status) "
                 "values (%s, %s, %s, %s, 'Compare prices', 'done')", (request, workspace, chat, owner.user_id))
    conn.execute("insert into public.kalmex_requests (id, user_id, conversation_id, author_id, seq, message) "
                 "values (%s, %s, %s, %s, 1, 'Compare prices')", (request, workspace, chat, owner.user_id))
    job, = conn.execute("insert into public.kalmex_mind_jobs (user_id, conversation_id, author_id, request_id, title, goal) "
                        "values (%s, %s, %s, %s, 'Prices', 'Prices') returning id",
                        (workspace, chat, owner.user_id, request)).fetchone()
    conn.execute("insert into kalmex_private.mind_job_keys (job_id, user_id, sealed, session_id, expires_at) "
                 "values (%s, %s, '{\"ciphertext\": \"sealed\"}', gen_random_uuid(), now() + interval '1 hour')", (job, workspace))


def table_hashes(conn):
    tables = conn.execute("select schemaname, tablename from pg_tables where schemaname not in "
                          "('pg_catalog','information_schema') and schemaname not like 'pg_%' order by 1,2").fetchall()
    query = recovery.sql.SQL("select md5(coalesce(string_agg(to_jsonb(t)::text,',' order by to_jsonb(t)::text),'')) from {} t")
    return {(schema, table): conn.execute(query.format(recovery.sql.Identifier(schema, table))).fetchone()[0]
            for schema, table in tables}


@pytest.mark.parametrize('command', ['backup', 'restore'])
def test_every_maintenance_command_ends_an_interrupted_restore_first(tmp_path, monkeypatch, command):
    done = []
    monkeypatch.setenv('KALMEX_DATABASE_URL', 'postgresql://postgres@127.0.0.1/fixture')
    monkeypatch.setattr(maintenance, 'backup', lambda *args: done.append('backup'))
    monkeypatch.setattr(maintenance, 'stage_and_switch', lambda *args: done.append('restore'))
    switch = SimpleNamespace(dsn='', recover=lambda: done.append('recover'))
    maintenance.run_locked(switch, [command, 'nightly'], storage=tmp_path, secrets_root=tmp_path, backup_root=tmp_path)
    assert done == ['recover', command]


def test_recovery_refuses_journal_names_and_foreign_pointer(tmp_path, monkeypatch, capsys):
    storage, secrets_root = tmp_path / 'storage', tmp_path / 'secrets'
    storage.mkdir()
    secrets_root.mkdir()
    (storage / 'active.txt').write_bytes(b'active storage')
    (secrets_root / 'installation.json').write_bytes(b'active installation')
    with Cluster() as cluster:
        dsn = admin_dsn(cluster)
        with psycopg.connect(dsn) as conn:
            conn.execute('create table customer_fixture (id int primary key)')
            conn.execute('insert into customer_fixture values (1)')
            before_rows = table_hashes(conn)
            before_names = conn.execute('select oid, datname from pg_database order by oid').fetchall()
        switch = restore_switch.RestoreSwitch(dsn, storage, secrets_root)
        data = switch.begin()
        journal = switch.journal
        original = journal.read_bytes()
        pointer = json.loads(original)
        assert pointer == {'id': data.id, 'phase': 'staging', 'decision': None}
        with pytest.raises(messages.RecoveryRefusal, match=messages.JOURNAL_EXISTS):
            switch.begin()
        assert journal.read_bytes() == original
        before_storage = recovery.files(storage)

        def ignore_lock(_, names):
            return ['.maintenance-lock'] if '.maintenance-lock' in names else []

        for contents, reason in (
            (dict(pointer, fresh=switch.active), messages.JOURNAL_INVALID),
            (dict(pointer, storage_stage=str(storage)), messages.JOURNAL_INVALID),
            (dict(pointer, secret_stage=str(secrets_root)), messages.JOURNAL_INVALID),
            (dict(pointer, phase='renaming'), messages.JOURNAL_INVALID),
            (dict(pointer, phase='done', decision=1), messages.JOURNAL_INVALID),
            ([], messages.JOURNAL_INVALID),
            (original[:10], messages.JOURNAL_INVALID),
            (dict(pointer, id=data.id[:-1] + ('1' if data.id[-1] == '0' else '0')), messages.JOURNAL_FOREIGN),
        ):
            raw = contents if isinstance(contents, bytes) else json.dumps(contents).encode()
            journal.write_bytes(raw)
            switch.pending.write_bytes(b'unpublished journal')
            before_secrets = recovery.files(secrets_root, ignore=ignore_lock)
            with pytest.raises(messages.RecoveryRefusal) as caught:
                run_maintenance(dsn, storage, secrets_root, tmp_path, ['recover'], monkeypatch)
            assert str(caught.value) == reason
            assert recovery.files(secrets_root, ignore=ignore_lock) == before_secrets
            assert recovery.files(storage) == before_storage
            with psycopg.connect(dsn) as conn:
                assert table_hashes(conn) == before_rows
                assert conn.execute('select oid, datname from pg_database order by oid').fetchall() == before_names

        # A genuine kill just after publishing the journal may leave no staged objects.
        journal.write_bytes(original)
        run_maintenance(dsn, storage, secrets_root, tmp_path, ['recover'], monkeypatch)
        assert capsys.readouterr().out.strip() == messages.NOT_STARTED
        assert not journal.exists()
        assert not switch.pending.exists()
        assert recovery.files(storage) == before_storage


def test_recovery_refuses_missing_undo_source(tmp_path, monkeypatch):
    from psycopg import sql

    storage, secrets_root = tmp_path / 'storage', tmp_path / 'secrets'
    storage.mkdir()
    secrets_root.mkdir()
    (storage / 'active.txt').write_bytes(b'active storage')
    secret = secrets_root / 'installation.json'
    secret.write_bytes(b'active installation')
    with Cluster() as cluster:
        dsn = admin_dsn(cluster)
        switch = restore_switch.RestoreSwitch(dsn, storage, secrets_root)
        data = switch.begin()
        with psycopg.connect(dsn, autocommit=True) as conn:
            conn.execute(sql.SQL('create database {}').format(sql.Identifier(data.fresh)))
            before_names = conn.execute('select oid, datname from pg_database order by oid').fetchall()
        data.staged_files.mkdir(parents=True)
        data.secret_stage.mkdir()
        data.staged_secret.write_bytes(b'restored installation')
        switch.plan(data, {})
        journal = switch.journal.read_bytes()
        assert json.loads(journal)['phase'] == 'switching'
        data.staged_secret.unlink()
        with pytest.raises(messages.RecoveryRefusal, match=messages.STAGED_MISSING):
            run_maintenance(dsn, storage, secrets_root, tmp_path, ['recover'], monkeypatch)
        assert switch.journal.read_bytes() == journal
        assert secret.read_bytes() == b'active installation'
        assert (storage / 'active.txt').read_bytes() == b'active storage'
        assert data.staged_files.is_dir()
        with psycopg.connect(dsn) as conn:
            assert conn.execute('select oid, datname from pg_database order by oid').fetchall() == before_names


def test_orphan_sweep_protects_live_restore(tmp_path, monkeypatch, capsys):
    storage, private = tmp_path / 'storage', tmp_path / 'secrets'
    storage.mkdir()
    private.mkdir()
    secret = private / 'installation.json'
    secret.write_text('{"password": "fixture"}', encoding='utf-8')
    active = storage / 'active.txt'
    active.write_text('original', encoding='utf-8')

    with Cluster() as cluster:
        dsn = admin_dsn(cluster)
        switch = restore_switch.RestoreSwitch(dsn, storage, private)

        def stage():
            data = switch.begin()
            cluster.create_db(data.fresh)
            data.staged_files.mkdir(parents=True)
            data.secret_stage.mkdir()
            data.staged_secret.write_bytes(secret.read_bytes())
            return data

        # Equivalent to a killed staging run with its journal deleted.
        deleted = stage()
        switch.journal.unlink()
        run_maintenance(dsn, storage, private, tmp_path, ['recover'], monkeypatch)
        assert not deleted.secret_stage.exists()
        assert not deleted.storage_stage.exists()
        assert messages.ORPHANS_CLEARED in capsys.readouterr().out

        # Replaying an earlier completed journal must still sweep the later staging run.
        completed = switch.begin()
        cluster.create_db(completed.previous)
        completed.archive.mkdir()
        completed.previous_secret.write_bytes(secret.read_bytes())
        switch.record(completed, 'done', True)
        replay = switch.journal.read_bytes()
        switch.journal.unlink()
        orphan = stage()
        switch.journal.write_bytes(replay)
        run_maintenance(dsn, storage, private, tmp_path, ['recover'], monkeypatch)
        assert not orphan.secret_stage.exists()
        assert not orphan.storage_stage.exists()
        assert capsys.readouterr().out.splitlines() == [messages.ORPHANS_CLEARED, messages.COMMITTED_CLEANUP]

        stray = stage()
        switch.journal.unlink()
        live = stage()
        cleanup = restore_switch.RestoreSwitch.cleanup

        def check_live_before_recovery(switch, data, decision):
            assert live.staged_secret.is_file() and live.staged_files.is_dir(), 'Sweep removed live staged files'
            with switch.control(data) as conn:
                assert live.fresh in switch.database_names(conn, live), 'Sweep removed the live staging database'
            cleanup(switch, data, decision)

        with monkeypatch.context() as patch:
            patch.setattr(restore_switch.RestoreSwitch, 'cleanup', check_live_before_recovery)
            with restore_switch.maintenance_lock(private.resolve()):
                with pytest.raises(messages.MaintenanceRefusal, match=messages.LOCK_HELD):
                    run_maintenance(dsn, storage, private, tmp_path, ['recover'], patch)
                assert live.staged_secret.is_file() and stray.staged_secret.is_file()
            run_maintenance(dsn, storage, private, tmp_path, ['recover'], patch)
        assert not list(private.glob('.restore-*')) and not list(storage.glob('.restore-*'))
        assert active.read_text(encoding='utf-8') == 'original'
        with switch.control(None) as conn:
            names = {db for (db,) in conn.execute('select datname from pg_database')}
            assert not {deleted.fresh, orphan.fresh, stray.fresh, live.fresh} & names
            assert {switch.active, completed.previous} <= names

        # On a shared cluster, a different installation's staging name stays intact.
        other = restore_switch.RestoreSwitch(dsn, storage, tmp_path / 'other-secrets')
        with switch.control(None) as conn:
            other_id = other.restore_id(conn, '012345')
        other_data = other.paths(other_id)
        cluster.create_db(other_data.fresh)
        run_maintenance(dsn, storage, private, tmp_path, ['recover'], monkeypatch)
        with switch.control(None) as conn:
            assert other_data.fresh in switch.database_names(conn, other_data)

        # A previous database plus journal-less staging can indicate a committed switch.
        ambiguous = switch.begin()
        ambiguous.staged_files.mkdir(parents=True)
        cluster.create_db(ambiguous.previous)
        switch.journal.unlink()
        with pytest.raises(messages.RecoveryRefusal, match=messages.ORPHAN_COMMITTED):
            run_maintenance(dsn, storage, private, tmp_path, ['recover'], monkeypatch)
        assert ambiguous.staged_files.is_dir()


def test_committed_recovery_checks_staged_files(tmp_path, monkeypatch, capsys):
    storage, private = tmp_path / 'storage', tmp_path / 'secrets'
    storage.mkdir()
    private.mkdir()
    secret = private / 'installation.json'
    secret.write_text('{"password": "old-fixture"}', encoding='utf-8')
    old_file = storage / 'old.txt'
    old_file.write_bytes(b'old file')

    with Cluster() as cluster:
        dsn = admin_dsn(cluster)
        switch = restore_switch.RestoreSwitch(dsn, storage, private)
        data = switch.begin()
        data.staged_files.mkdir(parents=True)
        data.secret_stage.mkdir()
        staged_state = b'{"password": "new-fixture"}'
        data.staged_secret.write_bytes(staged_state)
        staged = data.staged_files / 'restored.txt'
        staged.write_bytes(b'new file')
        sibling = data.staged_files / 'already-moved.txt'
        sibling.write_bytes(b'first new file')
        switch.plan(data, recovery.files(data.staged_files))
        cluster.create_db(data.previous)
        pointer = switch.journal.read_bytes()

        staged.unlink()
        with pytest.raises(messages.RecoveryRefusal, match=messages.FILES_INCOMPLETE):
            run_maintenance(dsn, storage, private, tmp_path, ['recover'], monkeypatch)
        assert capsys.readouterr().out == ''
        assert old_file.read_bytes() == b'old file'
        assert data.staged_secret.read_bytes() == staged_state
        assert switch.journal.read_bytes() == pointer
        assert list(data.archive.iterdir()) == []

        staged.write_bytes(b'changed file')
        with pytest.raises(messages.RecoveryRefusal, match=messages.FILES_INCOMPLETE):
            run_maintenance(dsn, storage, private, tmp_path, ['recover'], monkeypatch)
        staged.write_bytes(b'new file')

        # The original host credentials may fail after commit. With the staged
        # state removed, recovery names the missing copy instead of the DB decision.
        with monkeypatch.context() as patch:
            def unavailable(*args, **kwargs):
                raise psycopg.OperationalError('fixture database offline')

            patch.setattr(restore_switch.RestoreSwitch, 'control', unavailable)
            patch.setattr(restore_switch.RestoreSwitch, 'database_ready', lambda self: False)
            with pytest.raises(messages.MaintenanceRefusal, match=messages.DB_UNAVAILABLE):
                run_maintenance(dsn, storage, private, tmp_path, ['recover'], patch)
            data.staged_secret.unlink()
            with pytest.raises(messages.MaintenanceRefusal, match=messages.DB_UNAVAILABLE):
                run_maintenance(dsn, storage, private, tmp_path, ['recover'], patch)
            patch.setattr(restore_switch.RestoreSwitch, 'database_ready', lambda self: True)
            with pytest.raises(messages.RecoveryRefusal, match=messages.STATE_MISSING):
                run_maintenance(dsn, storage, private, tmp_path, ['recover'], patch)
        data.staged_secret.write_bytes(staged_state)

        # A second crash can leave some verified files already in their final location.
        restore_switch.move(old_file, data.archive / old_file.name)
        restore_switch.move(secret, data.previous_secret)
        restore_switch.move(sibling, storage / sibling.name)
        run_maintenance(dsn, storage, private, tmp_path, ['recover'], monkeypatch)
        assert capsys.readouterr().out.strip() == messages.FINISHED
        assert secret.read_bytes() == staged_state
        assert (storage / staged.name).read_bytes() == b'new file'
        assert (storage / sibling.name).read_bytes() == b'first new file'
        assert not switch.journal.exists()


def assert_restored_chat(source, owner, workspace, target, installation, monkeypatch):
    from db.smoke.stack import Stack, postgrest_bin
    from psycopg.conninfo import conninfo_to_dict
    from services import supabase_client

    info = conninfo_to_dict(target)
    restored = Stack(int(info['port']), info['dbname'])
    restored.secret = installation['jwt']
    restored.anon_key = installation['anon']
    restored.service_key = installation['service']
    restored.start_postgrest(postgrest_bin())
    try:
        restored.start_gateway()

        session = httpx.post(restored.url + '/auth/v1/token?grant_type=password',
                             headers={'apikey': restored.anon_key}, json={'email': owner.email, 'password': appstack.PASSWORD})
        assert session.status_code == 200

        async def chat():
            headers = source.headers(session.json()['access_token'], workspace)
            transport = httpx.ASGITransport(app=source.main.app)
            async with httpx.AsyncClient(transport=transport, base_url='http://testserver', headers=headers) as client:
                created = await client.post('/brain/v2/chats')
                assert created.status_code == 201, created.text
                cid = created.json()['conversation_id']
                sent = await client.post(f'/brain/v2/chats/{cid}/requests',
                                         json={'id': str(uuid.uuid4()), 'message': 'Hello from the restored installation'})
                assert sent.status_code == 202, sent.text
                async with asyncio.timeout(20):
                    while True:
                        state = await asyncio.to_thread(chat_state.of, headers, cid)
                        answer = state['requests'][sent.json()['request_id']].get('answer')
                        if answer:
                            assert 'Here is the quick answer.' in answer['text']
                            break
                        await asyncio.sleep(0.1)

        with installation_vault(monkeypatch, installation['vault']) as patch, provider():
            for key, value in restored.backend_env().items():
                if key != 'KALMEX_VAULT_KEYS':
                    patch.setenv(key, value)
            patch.setattr(supabase_client, '_client', None)
            asyncio.run(chat())
    finally:
        restored.stop()


def test_other_workspace_cannot_check_or_change_keys(app_stack, monkeypatch):
    s = app_stack
    a, wa = s.owner_with_workspace('Setup A')
    b, wb = s.owner_with_workspace('Setup B')
    assert s.call('PUT', '/workspace/connections', a.token, wa,
                  json={'values': {'ANTHROPIC_API_KEY': 'fake-key-a'}}).status_code == 200
    from routers import self_host
    calls = []
    async def fake(provider, key):
        calls.append((provider, key))
        return {'provider': provider, 'status': 'rejected'}
    monkeypatch.setenv('KALMEX_SELF_HOST', '1')
    monkeypatch.setattr(self_host, 'check_key', fake)
    body = {'provider': 'anthropic', 'key': 'fake-key'}
    assert s.call('POST', '/self-host/check-key', b.token, wa, json=body).status_code == 403
    assert not calls
    assert s.call('PUT', '/workspace/connections', b.token, wa, json={'values': {'ANTHROPIC_API_KEY': 'fake-key'}}).status_code == 403
    assert s.call('POST', '/self-host/check-key', a.token, wa, json=body).json() == {'provider': 'anthropic', 'status': 'rejected'}
    assert len(calls) == 1
    # Direct database credential cannot see another workspace's vault rows either.
    with psycopg.connect(s.stack.dsn()) as conn:
        conn.execute('set local role authenticated')
        conn.execute("select set_config('request.jwt.claims',%s,true)", (json.dumps(b.claims),))
        assert conn.execute('select count(*) from workspace_secrets where user_id=%s', (wa,)).fetchone()[0] == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege), conn.transaction():
            conn.execute("update workspace_secrets set hint='changed' where user_id=%s returning name", (wa,))


def test_older_backup_uses_dump_snapshot_and_migrates_before_switch(tmp_path, monkeypatch):
    from db import migrate
    from tools.self_host import backup_inventory

    migrations = tmp_path / 'migrations'
    migrations.mkdir()
    first = '20200101000000'
    head = '20200201000000'
    (migrations / (first + '_base.sql')).write_text("""
        create schema auth;
        create table auth.users (id int primary key);
        create table auth.sessions (id int primary key);
        create schema storage;
        create table storage.objects (bucket_id text, name text, version text);
        create table workspaces (id int primary key);
        insert into workspaces values (1);
        -- As the database image does for pg_graphql: an event trigger completes an extension while it is created.
        create function public.complete_vector() returns event_trigger language plpgsql as $$
        begin
          if exists (select 1 from pg_event_trigger_ddl_commands() where object_identity like 'public.vector_in(%') then
            create or replace function public.vector_ready() returns int language sql as 'select 1';
          end if;
        end $$;
        create event trigger complete_vector on ddl_command_end when tag in ('CREATE FUNCTION')
          execute function public.complete_vector();
        create extension vector;
        revoke all on function public.vector_ready() from public;
    """)
    (migrations / (head + '_add_table.sql')).write_text('create table upgraded (id int primary key);')
    installed = migrate.known_versions(migrations)
    monkeypatch.setattr(backup_inventory, 'known_versions', lambda: installed)
    monkeypatch.setattr(backup_inventory, 'missing_files', lambda done: migrate.missing_files(done, migrations))
    monkeypatch.setattr(maintenance, 'apply_release', lambda dsn, **kwargs: migrate.apply_release(dsn, migrations, **kwargs))
    monkeypatch.setenv('KALMEX_RELEASE', 'fixture-release')
    storage, secrets_root, backup_root = (tmp_path / name for name in ('storage', 'secrets', 'backups'))
    for path in (storage, secrets_root, backup_root):
        path.mkdir()
    for name in ('.restore-killed', 'previous-files-123456abcdef'):
        (storage / name).mkdir()
        (storage / name / 'leftover').write_text('fixture residue')
    (storage / 'active-file').write_text('backup file')
    secret = secrets_root / 'installation.json'
    secret.write_text(json.dumps({key: 'fixture-' + key for key in ('password', 'jwt', 'admin', 'vault', 'anon', 'service')}))
    older = backup_root / 'older'
    with Cluster() as cluster:
        dsn = admin_dsn(cluster)
        with psycopg.connect(dsn, autocommit=True) as conn:
            for role in ('authenticator', 'supabase_auth_admin', 'supabase_storage_admin'):
                conn.execute(recovery.sql.SQL('create role {} login').format(recovery.sql.Identifier(role)))
        migrate.apply_release(dsn, migrations, until=first)
        write = backup_inventory.write

        def write_after_concurrent_change(path, conn):
            with psycopg.connect(dsn) as writer:
                writer.execute('insert into workspaces values (2)')
            write(path, conn)

        with monkeypatch.context() as patch:
            patch.setattr(backup_inventory, 'write', write_after_concurrent_change)
            run_maintenance(dsn, storage, secrets_root, backup_root, ['backup', 'older'], patch)
        manifest = recovery.verify(older)
        assert manifest['release'] == 'fixture-release'
        assert manifest['migration_head'] == first
        assert recovery.stored_files(manifest).keys() == {'active-file'} and recovery.files(older / 'files').keys() == {'1'}
        assert backup_inventory.load(older, manifest)[1]['public', 'workspaces'] == 1
        with psycopg.connect(dsn) as conn:
            assert conn.execute('select count(*) from workspaces').fetchone()[0] == 2
        migrate.apply_release(dsn, migrations)
        newer = backup_root / 'newer'
        run_maintenance(dsn, storage, secrets_root, backup_root, ['backup', 'newer'], monkeypatch)
        with monkeypatch.context() as patch:
            patch.setattr(backup_inventory, 'known_versions', lambda: installed[:1])
            with pytest.raises(messages.BackupRefusal) as caught:
                run_maintenance(dsn, storage, secrets_root, backup_root, ['restore', 'newer'], patch)
            assert str(caught.value) == messages.NEWER
            assert not (secrets_root / restore_switch.JOURNAL).exists()

        missing_rows = backup_root / 'missing-rows'
        shutil.copytree(newer, missing_rows)
        archive = missing_rows / 'database.dump'
        recovery.pg('pg_dump', dsn, '--format=custom', '--no-owner', '--exclude-table-data=public.workspaces',
                    '--file=' + str(archive))
        manifest_path = missing_rows / 'manifest.json'
        manifest = json.loads(manifest_path.read_bytes())
        manifest['hashes']['database.dump'] = digest(archive)
        manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
        with psycopg.connect(dsn) as conn:
            active_oid = conn.execute('select oid from pg_database where datname = current_database()').fetchone()[0]
        active_inode = (storage / 'active-file').stat().st_ino
        with pytest.raises(messages.BackupRefusal, match=messages.ROWS):
            run_maintenance(dsn, storage, secrets_root, backup_root, ['restore', 'missing-rows'], monkeypatch)
        with psycopg.connect(dsn) as conn:
            assert conn.execute('select oid from pg_database where datname = current_database()').fetchone()[0] == active_oid
        assert {path.name for path in storage.glob('previous-files-*')} == {'previous-files-123456abcdef'}
        assert not (secrets_root / restore_switch.JOURNAL).exists()

        # a file of this version that would throw rows of the backup away stops, says so in one fixed sentence, and the live database stays
        leaves = migrations / '20200301000000_leaves.sql'
        leaves.write_text("""do $$ begin if exists (select from workspaces) then
            raise exception 'the table % still holds rows: nothing was changed', 'workspaces'; end if; end $$;""")
        with monkeypatch.context() as patch:
            patch.setattr(backup_inventory, 'known_versions', lambda: [*installed, '20200301000000'])
            with pytest.raises(messages.BackupRefusal) as caught:
                run_maintenance(dsn, storage, secrets_root, backup_root, ['restore', 'older'], patch)
            assert str(caught.value) == messages.BACKUP_ROWS
        leaves.unlink()
        with psycopg.connect(dsn) as conn:
            assert conn.execute('select oid from pg_database where datname = current_database()').fetchone()[0] == active_oid
        assert not (secrets_root / restore_switch.JOURNAL).exists()

        with monkeypatch.context() as patch:
            def staging_database_error(*args, **kwargs):
                raise psycopg.OperationalError('fixture staging connection lost')

            patch.setattr(maintenance, 'restore', staging_database_error)
            with pytest.raises(messages.MaintenanceRefusal, match=messages.STAGING_UNDONE):
                run_maintenance(dsn, storage, secrets_root, backup_root, ['restore', 'older'], patch)
        assert not (secrets_root / restore_switch.JOURNAL).exists()
        assert {path.name for path in storage.glob('.restore-*')} == {'.restore-killed'}
        assert not list(secrets_root.glob('.restore-*'))
        with psycopg.connect(dsn) as conn:
            assert not conn.execute("select 1 from pg_database where datname like 'restore_%'").fetchone()

        # A session the switch cannot end keeps the rename refused: every attempt rolls back, then the switch is undone.
        with monkeypatch.context() as patch:
            patch.setattr(restore_switch.RestoreSwitch, 'end_sessions', lambda *args: None)
            patch.setattr(restore_switch, 'SWITCH_ATTEMPTS', 2)
            with psycopg.connect(dsn), pytest.raises(messages.MaintenanceRefusal, match=messages.SWITCH_UNDONE):
                run_maintenance(dsn, storage, secrets_root, backup_root, ['restore', 'older'], patch)
        assert not (secrets_root / restore_switch.JOURNAL).exists()
        assert (storage / 'active-file').stat().st_ino == active_inode

        commit = restore_switch.RestoreSwitch.commit

        displaced = tmp_path / 'staged-file'

        def displace_after_commit(switch, data, password):
            commit(switch, data, password)
            (data.staged_files / 'active-file').rename(displaced)

        with monkeypatch.context() as patch:
            patch.setattr(restore_switch.RestoreSwitch, 'commit', displace_after_commit)
            with pytest.raises(messages.RecoveryRefusal, match=messages.FILES_INCOMPLETE) as caught:
                run_maintenance(dsn, storage, secrets_root, backup_root, ['restore', 'older'], patch)
        assert 'did not change the active installation' not in str(caught.value)
        with psycopg.connect(dsn) as conn:
            assert conn.execute('select oid from pg_database where datname = current_database()').fetchone()[0] != active_oid
        journal = secrets_root / restore_switch.JOURNAL
        stage_id = json.loads(journal.read_bytes())['id']
        displaced.rename(storage / ('.restore-' + stage_id) / 'restored' / 'active-file')
        run_maintenance(dsn, storage, secrets_root, backup_root, ['recover'], monkeypatch)
        archive_file, = storage.glob('previous-files-*/active-file')
        assert archive_file.stat().st_ino == active_inode
        with psycopg.connect(dsn) as conn:
            assert conn.execute('select id from workspaces').fetchall() == [(1,)]
            assert conn.execute('select count(*) from upgraded').fetchone()[0] == 0
            assert recovery.schema_signature(conn) == first + ',' + head
            assert conn.execute("select to_regprocedure('public.vector_ready()') is not null").fetchone()[0]


if __name__ == '__main__':
    restore_worker(*sys.argv[1:])
