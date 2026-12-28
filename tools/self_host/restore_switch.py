"""The restore journal and the database decision that drives its replay."""
from dataclasses import dataclass, replace
from enum import Enum
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import uuid

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from tools.recovery.backup import files
from tools.recovery.wal_file import publish, sync_directory
from tools.self_host import restore_messages as messages

from tools.self_host.restore_state import (
    JOURNAL, LockHeld, ids, maintenance_lock, read_state,
)


# The database image's superuser, with the installation's password (provision sets it). Renaming the
# database, ending the image's background workers and setting reserved roles' passwords all need it.
ADMIN = 'supabase_admin'
SWITCH_ATTEMPTS = 5
# Settings whose stored text is already a quoted list (a single literal would change their meaning).
LIST_SETTINGS = {'search_path', 'temp_tablespaces', 'session_preload_libraries', 'local_preload_libraries'}


class ControlUnavailable(Exception):
    """The maintenance connection could not be opened with the known credentials."""


class RecoveryOutcome(Enum):
    FINISHED = 'finished'
    UNDONE = 'undone'
    NOT_STARTED = 'not_started'
    COMMITTED_CLEANUP = 'committed_cleanup'

def storage_ignore(_directory, names):
    return [name for name in names if name.startswith('.restore-')
            or re.fullmatch(r'previous-files-[0-9a-f]{12}', name)]


def move(source, target):
    publish(source, target)
    if source.parent != target.parent:
        sync_directory(source.parent)


@dataclass(frozen=True)
class RestorePaths:
    id: str
    fresh: str
    previous: str
    storage_stage: Path
    secret_stage: Path
    archive: Path
    previous_secret: Path

    @property
    def staged_files(self):
        return self.storage_stage / 'restored'

    @property
    def staged_secret(self):
        return self.secret_stage / 'installation.json'

    @property
    def staged_inventory(self):
        return self.storage_stage / 'file-hashes.json'


class RestoreSwitch:
    def __init__(self, dsn, storage, secrets_root, *, refresh=None):
        self.dsn = dsn
        self.active = conninfo_to_dict(dsn)['dbname']
        self.storage = Path(storage).resolve()
        self.secrets = Path(secrets_root).resolve()
        self.refresh = refresh
        self.secret = self.secrets / 'installation.json'
        self.journal = self.secrets / JOURNAL
        self.pending = self.journal.with_suffix('.tmp')
        self.attempt = None
        self.attempt_phase = None
        self.observed_names = {}

    def paths(self, suffix):
        return RestorePaths(
            suffix, 'restore_' + suffix, 'previous_' + suffix,
            self.storage / ('.restore-' + suffix), self.secrets / ('.restore-' + suffix),
            self.storage / ('previous-files-' + suffix), self.secrets / ('previous-' + suffix),
        )

    def record(self, data, phase, decision=None):
        fd = os.open(self.pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump({'id': data.id, 'phase': phase, 'decision': decision}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        publish(self.pending, self.journal)

    def admin_dsn(self, dbname):
        return make_conninfo(self.dsn, user=ADMIN, dbname=dbname)

    def control(self, data, *, autocommit=False):
        dsn = self.admin_dsn('template1')
        # After the decision, the original env can still carry the old password.
        candidates = (self.secret,) if data is None else (data.staged_secret, self.secret)
        try:
            return psycopg.connect(dsn, autocommit=autocommit, connect_timeout=5)
        except psycopg.OperationalError as first_error:
            for candidate in candidates:
                if not candidate.is_file():
                    continue
                try:
                    password = json.loads(candidate.read_text(encoding='utf-8'))['password']
                    return psycopg.connect(dsn, password=password, autocommit=autocommit, connect_timeout=5)
                except (OSError, ValueError, KeyError, TypeError, psycopg.OperationalError):
                    continue
            raise first_error from None

    def restore_id(self, conn, nonce):
        # Bind the pointer to this database and mount pair, even if staging
        # was interrupted before the first staged object existed.
        system_id = conn.execute('select system_identifier from pg_control_system()').fetchone()[0]
        identity = json.dumps([system_id, self.active, str(self.storage), str(self.secrets), nonce])
        return nonce + hashlib.sha256(identity.encode()).hexdigest()[:6]

    def recovery_control(self, data=None, *, autocommit=False):
        try:
            return self.control(data, autocommit=autocommit)
        except psycopg.OperationalError as exc:
            raise ControlUnavailable from exc

    def database_names(self, conn, data):
        names = [self.active, data.fresh, data.previous]
        found = {name for (name,) in conn.execute('select datname from pg_database where datname = any(%s)', (names,))}
        self.observed_names[data.id] = found
        return found

    def read_state(self, *, lock_held=None):
        """Read disk and attach PostgreSQL facts already observed by this command."""
        disk = read_state(self.secrets, self.storage, attempt_id=self.attempt.id if self.attempt else None,
                          lock_held=lock_held)
        data = self.paths(disk.journal['id']) if disk.journal else self.attempt
        names = self.observed_names.get(data.id) if data else None
        return replace(disk, staged_database=None if names is None else data.fresh in names,
                       committed=bool(data and names == {self.active, data.previous}))

    def database_ready(self):
        # libpq can distinguish a server that rejects logins from one that is down.
        dsn = make_conninfo(self.dsn, dbname='template1', password='', connect_timeout=3)
        return psycopg.pq.PGconn.ping(dsn.encode()) == psycopg.pq.Ping.OK

    def committed_orphan(self, stage_ids):
        # Diagnostic only. Never use a staged password to proceed without its journal.
        for suffix in sorted(stage_ids):
            data = self.paths(suffix)
            try:
                self.check_paths(data)
                if not data.staged_secret.is_file():
                    continue
                with self.control(data) as conn:
                    if (suffix == self.restore_id(conn, suffix[:6])
                            and self.database_names(conn, data) == {self.active, data.previous}):
                        return True
            except (OSError, psycopg.Error, messages.RecoveryRefusal):
                continue
        return False

    def begin(self):
        if self.journal.exists() or self.journal.is_symlink():
            raise messages.RecoveryRefusal(messages.JOURNAL_EXISTS)
        with self.recovery_control() as conn:
            data = self.paths(self.restore_id(conn, uuid.uuid4().hex[:6]))
            if (self.active in (data.fresh, data.previous)
                    or self.database_names(conn, data) != {self.active}
                    or any(p.exists() or p.is_symlink() for p in
                           (data.storage_stage, data.secret_stage, data.archive, data.previous_secret))):
                raise messages.RecoveryRefusal(messages.DECISION)
        self.record(data, 'staging')
        self.attempt = data
        self.attempt_phase = 'staging'
        return data

    def plan(self, data, file_hashes):
        with data.staged_inventory.open('x', encoding='utf-8') as stream:
            json.dump(file_hashes, stream)
            stream.flush()
            os.fsync(stream.fileno())
        sync_directory(data.storage_stage)
        data.archive.mkdir(mode=0o700)
        sync_directory(self.storage)
        self.roll_back(data)
        self.record(data, 'switching')
        self.attempt_phase = 'switching'

    def copy_shell(self, conn, data):
        # The restored database takes the live one's place: the same owner, rights and per-database settings.
        fresh = sql.Identifier(data.fresh)
        owner = conn.execute('select pg_get_userbyid(datdba) from pg_database where datname = %s',
                             (self.active,)).fetchone()[0]
        conn.execute(sql.SQL('alter database {} owner to {}').format(fresh, sql.Identifier(owner)))
        conn.execute(sql.SQL('revoke all on database {} from public').format(fresh))
        for role, right, grantable in conn.execute("""
                select r.rolname, a.privilege_type, a.is_grantable from pg_database d
                cross join lateral aclexplode(coalesce(d.datacl, acldefault('d', d.datdba))) a
                left join pg_roles r on r.oid = a.grantee where d.datname = %s""", (self.active,)).fetchall():
            conn.execute(sql.SQL('grant {} on database {} to {}{}').format(
                sql.SQL(right), fresh, sql.Identifier(role) if role else sql.SQL('public'),
                sql.SQL(' with grant option' if grantable else '')))
        for role, setting in conn.execute("""
                select r.rolname, unnest(s.setconfig) from pg_db_role_setting s
                join pg_database d on d.oid = s.setdatabase left join pg_roles r on r.oid = s.setrole
                where d.datname = %s""", (self.active,)).fetchall():
            name, value = setting.split('=', 1)
            target = (sql.SQL('alter database {}').format(fresh) if role is None
                      else sql.SQL('alter role {} in database {}').format(sql.Identifier(role), fresh))
            value = sql.SQL(value) if name in LIST_SETTINGS else sql.Literal(value)
            conn.execute(sql.SQL('{} set {} to {}').format(target, sql.Identifier(name), value))

    def end_sessions(self, conn, data):
        conn.execute('select pg_terminate_backend(pid) from pg_stat_activity '
                     'where datname = any(%s) and pid <> pg_backend_pid()', ([self.active, data.fresh],))

    def commit(self, data, password):
        # One transaction: end every other session on both databases (the image's pg_cron, pg_net and
        # TimescaleDB workers too), rename at once, and give every login role the restored password.
        # The rename locks the database first and waits up to 5 s for ended sessions to leave; a session
        # still there rolls everything back and the switch tries again. The workers come back by themselves
        # on whatever is now called postgres, and the CLI's `up --force-recreate` restarts the database.
        for attempt in range(SWITCH_ATTEMPTS):
            try:
                with self.control(data) as conn:
                    conn.execute('select pg_advisory_xact_lock(290016)')
                    conn.execute('set local synchronous_commit = on')
                    self.end_sessions(conn, data)
                    for old, new in ((self.active, data.previous), (data.fresh, self.active)):
                        conn.execute(sql.SQL('alter database {} rename to {}').format(sql.Identifier(old), sql.Identifier(new)))
                    for (role,) in conn.execute('select rolname from pg_roles where rolcanlogin order by rolname').fetchall():
                        conn.execute(sql.SQL('alter role {} password {}').format(sql.Identifier(role), sql.Literal(password)))
                    conn.commit()
                break
            except psycopg.errors.ObjectInUse:
                if attempt == SWITCH_ATTEMPTS - 1:
                    raise
        self.observed_names[data.id] = {self.active, data.previous}

    def check_paths(self, data):
        # Recovery reads and removes only ordinary objects under the fixed roots.
        for path in (data.storage_stage, data.secret_stage, data.archive, data.staged_files,
                     data.staged_secret, data.staged_inventory, data.previous_secret, self.secret):
            if path.is_symlink() or path.is_junction():
                raise messages.RecoveryRefusal(messages.STAGED_MISSING)
        for path in (data.storage_stage, data.secret_stage, data.archive, data.staged_files):
            if path.exists() and not path.is_dir():
                raise messages.RecoveryRefusal(messages.STAGED_MISSING)
        for path in (data.staged_secret, data.staged_inventory, data.previous_secret, self.secret):
            if path.exists() and not path.is_file():
                raise messages.RecoveryRefusal(messages.STAGED_MISSING)

    def verify_staged_files(self, data, archived):
        try:
            if not data.staged_inventory.is_file():
                raise ValueError
            expected = json.loads(data.staged_inventory.read_text(encoding='utf-8'))
            actual = files(data.staged_files)
            if archived:
                # Old files have all moved out. Include entries already moved in by an earlier recovery.
                active = files(self.storage, ignore=storage_ignore)
                if actual.keys() & active.keys():
                    raise ValueError
                actual.update(active)
            if actual != expected:
                raise ValueError
        except (OSError, ValueError, RecursionError):
            raise messages.RecoveryRefusal(messages.FILES_INCOMPLETE) from None

    def roll_forward(self, data):
        # The archived installation state marks the end of all archive renames.
        # Before that marker, every live storage entry is old. After it, every
        # remaining staged entry is new, including after an interrupted replay.
        if not data.staged_files.is_dir() or not data.archive.is_dir():
            raise messages.RecoveryRefusal(messages.STAGED_MISSING)
        new = sorted(data.staged_files.iterdir())
        old = sorted(p for p in self.storage.iterdir() if not storage_ignore(self.storage, [p.name]))
        archived = data.previous_secret.exists()
        if not (data.staged_secret.exists() or (archived and self.secret.exists())):
            raise messages.RecoveryRefusal(messages.STATE_MISSING)
        if archived:
            if (data.staged_secret.exists() == self.secret.exists()
                    or (new and self.secret.exists())
                    or any((self.storage / p.name).exists() or (self.storage / p.name).is_symlink() for p in new)):
                raise messages.RecoveryRefusal(messages.STAGED_MISSING)
        elif (not data.staged_secret.is_file() or not self.secret.is_file()
              or any((data.archive / p.name).exists() or (data.archive / p.name).is_symlink() for p in old)):
            raise messages.RecoveryRefusal(messages.STAGED_MISSING)
        self.verify_staged_files(data, archived)

        self.pending.unlink(missing_ok=True)
        if not archived:
            for source in old:
                move(source, data.archive / source.name)
            move(self.secret, data.previous_secret)
        for source in new:
            move(source, self.storage / source.name)
        if data.staged_secret.exists():
            move(data.staged_secret, self.secret)
        if self.refresh:
            self.refresh()
        self.use_active_password()

    def use_active_password(self):
        state = json.loads(self.secret.read_text(encoding='utf-8'))
        self.dsn = make_conninfo(self.dsn, password=state['password'])

    def check_uncommitted(self, data):
        if data.previous_secret.exists() or (data.archive.exists() and any(data.archive.iterdir())):
            raise messages.RecoveryRefusal(messages.STAGED_MISSING)

    def roll_back(self, data):
        # The database decision precedes all renames. An undecided switch
        # needs only cleanup, after confirming the full staged copy still exists.
        self.check_uncommitted(data)
        if (not data.staged_files.is_dir() or not data.staged_secret.is_file()
                or not data.archive.is_dir() or not self.secret.is_file()):
            raise messages.RecoveryRefusal(messages.STAGED_MISSING)

    def remove_stage(self, path):
        if path.exists():
            shutil.rmtree(path)
            sync_directory(path.parent)

    def sweep_orphans(self, current=None):
        # The maintenance lock covers discovery and cleanup. Bind each id to
        # this installation before removing anything from a shared cluster.
        with self.recovery_control(current, autocommit=True) as conn:
            names = {name for (name,) in conn.execute('select datname from pg_database')}
            state = self.read_state(lock_held=False)
            candidates = ids(names, 'restore_') | state.stage_ids
            if state.active_secret == 'absent':
                candidates |= state.archive_ids
            if current:
                candidates.discard(current.id)
            orphans = []
            for suffix in sorted(candidates):
                if suffix != self.restore_id(conn, suffix[:6]):
                    continue
                data = self.paths(suffix)
                self.check_paths(data)
                if (self.active in (data.fresh, data.previous) or data.previous in names
                        or data.previous_secret.exists() or (data.archive.exists() and any(data.archive.iterdir()))):
                    if data.previous in names and data.fresh not in names and self.active in names:
                        raise messages.RecoveryRefusal(messages.ORPHAN_COMMITTED)
                    raise messages.RecoveryRefusal(messages.ORPHAN_UNCERTAIN)
                orphans.append(data)

            for data in orphans:
                self.remove_stage(data.secret_stage)
            for data in orphans:
                if data.fresh in names:
                    conn.execute(sql.SQL('drop database {} with (force)').format(sql.Identifier(data.fresh)))
                self.remove_stage(data.storage_stage)
                if data.archive.exists():
                    data.archive.rmdir()
                    sync_directory(data.archive.parent)
        if orphans:
            messages.emit(messages.ORPHANS_CLEARED, flush=True)

    def cleanup(self, data, decision):
        # Staged secrets are removed before files or database cleanup can block.
        self.remove_stage(data.secret_stage)
        if not decision:
            if data.archive.exists():
                data.archive.rmdir()
                sync_directory(data.archive.parent)
            with self.control(data, autocommit=True) as conn:
                conn.execute(sql.SQL('drop database if exists {} with (force)').format(sql.Identifier(data.fresh)))
            if data.id in self.observed_names:
                self.observed_names[data.id].discard(data.fresh)
        self.remove_stage(data.storage_stage)
        self.journal.unlink()
        sync_directory(self.secrets)

    def finish(self, data, decision):
        self.record(data, 'done', decision)
        self.cleanup(data, decision)
        return RecoveryOutcome.FINISHED if decision else RecoveryOutcome.UNDONE

    def recover(self):
        state = self.read_state(lock_held=False)
        if not state.journal_present:
            if state.active_secret == 'absent' and (state.stage_ids or state.archive_ids):
                if not self.database_ready():
                    raise messages.MaintenanceRefusal(messages.DB_UNAVAILABLE)
                if self.committed_orphan(state.stage_ids | state.archive_ids):
                    raise messages.RecoveryRefusal(messages.ORPHAN_COMMITTED)
                raise messages.RecoveryRefusal(messages.ORPHAN_UNCERTAIN)
            self.sweep_orphans()
            self.pending.unlink(missing_ok=True)
            return
        journal = state.journal
        if journal is None:
            raise messages.RecoveryRefusal(messages.JOURNAL_INVALID)
        data = self.paths(journal['id'])
        if self.active in (data.fresh, data.previous):
            raise messages.RecoveryRefusal(messages.JOURNAL_FOREIGN)
        self.check_paths(data)
        with self.recovery_control(data if journal['phase'] == 'switching' else None) as conn:
            conn.execute('select pg_advisory_xact_lock(290016)')
            if data.id != self.restore_id(conn, data.id[:6]):
                raise messages.RecoveryRefusal(messages.JOURNAL_FOREIGN)
            found = self.database_names(conn, data)

        old = {self.active}
        staged = {self.active, data.fresh}
        committed = {self.active, data.previous}
        phase, decision = journal['phase'], journal['decision']
        if phase == 'switching' and found == committed:
            self.sweep_orphans(data)
            self.roll_forward(data)
            return self.finish(data, True)
        if decision is True:
            if found != committed:
                raise messages.RecoveryRefusal(messages.DECISION)
            if not (self.secret.is_file() and data.previous_secret.is_file() and data.archive.is_dir()):
                raise messages.RecoveryRefusal(messages.STAGED_MISSING)
            self.use_active_password()
        else:
            if found != staged and (phase == 'switching' or found != old):
                raise messages.RecoveryRefusal(messages.DECISION)
            if phase == 'switching':
                self.roll_back(data)
            else:
                self.check_uncommitted(data)

        self.sweep_orphans(data)
        self.pending.unlink(missing_ok=True)
        if phase == 'done':
            self.cleanup(data, decision)
            return RecoveryOutcome.COMMITTED_CLEANUP if decision else RecoveryOutcome.UNDONE
        if found == staged or any(path.exists() for path in (data.secret_stage, data.storage_stage, data.archive)):
            return self.finish(data, False)
        self.journal.unlink()
        sync_directory(self.secrets)
        return RecoveryOutcome.NOT_STARTED
