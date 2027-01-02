"""Runs only in the maintenance container with all writers stopped by the CLI."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import sys

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from db.migrate import RowsKept, apply_release
from tools.recovery import backup as recovery
from tools.recovery.wal_file import sync_directory
from tools.self_host import backup_inventory as inventory, restore_messages as messages
from tools.self_host.installation_config import publish_configuration
from tools.self_host.restore_state import INSTALLATION
from tools.self_host.restore_switch import (
    ControlUnavailable, LockHeld, RecoveryOutcome, RestoreSwitch, maintenance_lock, storage_ignore,
)


def storage_path(row):
    name = f"kalmex/kalmex/{row['bucket_id']}/{row['name']}"
    return name + ('-$v-' + row['version'] if row.get('version') else '')


def backup(dsn, storage, destination, outside, secret_file):
    def capture(folder, conn):
        inventory.write(folder / inventory.INVENTORY, conn)
        head = recovery.schema_signature(conn).split(',')[-1]
        return {'release': os.getenv('KALMEX_RELEASE') or 'migration-' + head, 'migration_head': head}

    # Owners are kept: the restore runs as the image's superuser and recreates each object as it was.
    return recovery.create(dsn, storage, destination, outside, maintenance=True,
                           object_path=storage_path, extra_files={'installation.json': secret_file},
                           capture=capture, ignore=storage_ignore, owners=True)


def verified_backup(folder):
    try:
        manifest = recovery.verify(folder)
        if not (Path(folder) / 'files').is_dir() or any(storage_ignore('', name.split('/')) for name in recovery.stored_files(manifest)):
            raise ValueError
    except (OSError, ValueError, TypeError, AttributeError):
        raise messages.BackupRefusal(messages.INTEGRITY) from None
    expected = inventory.load(folder, manifest)
    inventory.require_structure(expected, {schema for schema, _ in inventory.REQUIRED}, inventory.REQUIRED)
    inventory.check_version(manifest)
    try:
        if 'installation.json' not in manifest['hashes']:
            raise ValueError
        state = json.loads((Path(folder) / 'installation.json').read_text(encoding='utf-8'))
        if (set(state) != {'password', 'jwt', 'admin', 'vault', 'anon', 'service'}
                or any(not isinstance(value, str) or not value for value in state.values())):
            raise ValueError
    except (OSError, ValueError, TypeError, AttributeError):
        raise messages.BackupRefusal(messages.INSTALLATION) from None
    return manifest, expected, state


def restore(dsn, admin_dsn, folder, target_files, *, verified=None):
    # The caller owns this empty staging database. The live name is switched only
    # after the restored data and storage files have both passed verification.
    # The superuser restores owners and event triggers; migrations run as the installation's own role.
    manifest, expected, _ = verified or verified_backup(folder)
    try:
        result = recovery.full_restore(admin_dsn, folder, target_files, owners=True)
    except RuntimeError:
        raise messages.BackupRefusal(messages.ARCHIVE) from None
    with psycopg.connect(dsn) as conn:
        inventory.check_restored(conn, expected, manifest['schema'])
    restore_file_metadata(folder, target_files)
    if verified_backup(folder)[0] != manifest:
        raise messages.BackupRefusal(messages.INTEGRITY)
    if inventory.check_version(manifest):
        try:
            apply_release(dsn, log=lambda *_: None)
        except RowsKept:
            raise messages.BackupRefusal(messages.BACKUP_ROWS) from None
    return result


def restore_file_metadata(folder, target_files):
    # Desktop bind mounts may not preserve Linux extended attributes. The integrity-checked
    # database rows carry the same metadata, so rebuild it on the Linux storage volume.
    if not hasattr(os, 'setxattr'):
        return
    rows = json.loads((Path(folder) / 'rows/storage.objects.json').read_text())
    for row in rows:
        path = recovery.path_in(target_files, storage_path(row))
        metadata = row.get('metadata') or {}
        for attribute, field, fallback in (
            ('user.supabase.content-type', 'mimetype', 'application/octet-stream'),
            ('user.supabase.cache-control', 'cacheControl', 'no-cache'),
        ):
            os.setxattr(path, attribute, str(metadata.get(field) or fallback).encode())


def stage_and_switch(switch, folder):
    verified = verified_backup(folder)
    manifest, _, state = verified
    file_hashes = {name: digest for name, (_, digest) in recovery.stored_files(manifest).items()}
    data = switch.begin()
    try:
        # The storage stage marks an in-progress restore even before the
        # staging database exists, and stays until the database is gone.
        data.storage_stage.mkdir(mode=0o700)
        sync_directory(data.storage_stage.parent)
        data.secret_stage.mkdir(mode=0o700)
        with switch.control(data, autocommit=True) as conn:
            conn.execute(sql.SQL('create database {} template template0').format(sql.Identifier(data.fresh)))
            switch.copy_shell(conn, data)
        fd = os.open(data.staged_secret, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(state, stream)
        restore(make_conninfo(switch.dsn, dbname=data.fresh), switch.admin_dsn(data.fresh), folder,
                data.staged_files, verified=verified)
        recovery.sync_tree(data.storage_stage)
        recovery.sync_tree(data.secret_stage)
        switch.plan(data, file_hashes)
        switch.commit(data, state['password'])
        switch.roll_forward(data)
        switch.finish(data, True)
    except Exception:
        outcome = switch.recover()
        if outcome not in (RecoveryOutcome.FINISHED, RecoveryOutcome.COMMITTED_CLEANUP):
            raise
    return {'restored': True, 'previous_database': data.previous}


def report_recovery(switch):
    outcome = switch.recover()
    if outcome:
        messages.emit(messages.text(outcome.value), flush=True)


def refresh_environment(root=Path('/secrets'), public=Path('/public')):
    state = json.loads((root / INSTALLATION).read_text(encoding='utf-8'))
    publish_configuration(root, public, state)


def refusal(switch, error):
    state = switch.read_state(lock_held=isinstance(error, LockHeld))
    if state.lock_held:
        return messages.MaintenanceRefusal(messages.LOCK_HELD)
    if isinstance(error, messages.PublicRefusal):
        return error
    if isinstance(error, ControlUnavailable):
        if not switch.database_ready():
            return messages.MaintenanceRefusal(messages.DB_UNAVAILABLE)
        if not state.journal_present and switch.committed_orphan(state.stage_ids):
            return messages.RecoveryRefusal(messages.ORPHAN_COMMITTED)
        if state.phase == 'switching' and not state.staged_secret and state.active_secret != 'staged':
            return messages.RecoveryRefusal(messages.STATE_MISSING)
        return messages.MaintenanceRefusal(messages.DB_ACCESS)
    if state.committed:
        return messages.MaintenanceRefusal(messages.COMMITTED_PENDING)
    if isinstance(error, psycopg.Error):
        if not state.journal_present and state.staged_database is False and not state.staged_folders:
            cleared = messages.SWITCH_UNDONE if switch.attempt_phase == 'switching' else messages.STAGING_UNDONE
            return messages.MaintenanceRefusal(cleared)
        if isinstance(error, psycopg.OperationalError) and not switch.database_ready():
            return messages.MaintenanceRefusal(messages.DB_UNAVAILABLE)
        return messages.MaintenanceRefusal(messages.DB_OPERATION_FAILED)
    if isinstance(error, OSError):
        return messages.MaintenanceRefusal(messages.STORAGE_FAILED)
    return messages.MaintenanceRefusal(messages.MAINTENANCE_FAILED)


def run_locked(switch, argv, *, storage, secrets_root, backup_root):
    report_recovery(switch)
    if argv == ['recover']:
        return
    if 'KALMEX_DATABASE_URL' not in os.environ and switch.secret.exists():
        switch.use_active_password()
    if len(argv) != 2 or argv[0] not in ('backup', 'restore'):
        raise messages.MaintenanceRefusal(messages.INVALID_MAINTENANCE)
    action, name = argv
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}', name):
        raise messages.MaintenanceRefusal(messages.INVALID_BACKUP_NAME)
    folder = backup_root / name
    if action == 'backup':
        return backup(switch.dsn, storage, folder, backup_root / (name + '-copy'),
                      secrets_root / 'installation.json')
    return stage_and_switch(switch, folder)


def main(argv, *, storage=Path('/storage'), secrets_root=Path('/secrets'), backup_root=Path('/backups'),
         refresh=refresh_environment):
    dsn = os.getenv('KALMEX_DATABASE_URL', 'postgresql://postgres@db:5432/postgres')
    switch = RestoreSwitch(dsn, storage, secrets_root, refresh=refresh)
    with ExitStack() as locks:
        try:
            state = switch.read_state()
            if state.lock_held:
                raise LockHeld
            if state.journal_present and state.journal is None:
                raise messages.RecoveryRefusal(messages.JOURNAL_INVALID)
            locks.enter_context(maintenance_lock(switch.secrets))
            result = run_locked(switch, argv, storage=storage, secrets_root=secrets_root, backup_root=backup_root)
        except Exception as exc:
            # Observe the aftermath before releasing the lock we acquired.
            diagnosed = refusal(switch, exc)
            if diagnosed is exc:
                raise
            raise diagnosed from exc
    if result is not None:
        messages.emit_message('maintenance_result', result=json.dumps(result))


if __name__ == '__main__':
    os.umask(0o077)
    try:
        main(sys.argv[1:])
    except messages.PublicRefusal as exc:
        messages.emit_refusal(exc)
        sys.exit(1)
    except Exception:
        messages.emit(messages.MAINTENANCE_FAILED, file=sys.stderr)
        sys.exit(1)
