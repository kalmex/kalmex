"""Read restore evidence without PostgreSQL or writes to the mounted volumes."""
from contextlib import contextmanager
from dataclasses import dataclass
import errno
import json
import os
from pathlib import Path
import re
import sys

from tools.self_host import restore_messages as messages

JOURNAL = '.restore-journal.json'
PENDING = '.restore-journal.tmp'
LOCK = '.maintenance-lock'
INSTALLATION = 'installation.json'


class LockHeld(messages.MaintenanceRefusal):
    def __init__(self):
        super().__init__(messages.LOCK_HELD)


def acquire(handle, *, shared=False):
    # A probe takes a shared lock: probes started together by Compose never
    # block each other, and any of them still sees a maintenance command.
    try:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            raise
        raise LockHeld from None


@contextmanager
def maintenance_lock(secrets_root):
    # Keep the lock file in place so all processes lock the same inode.
    with (secrets_root / LOCK).open('ab') as handle:
        acquire(handle)
        yield


def probe_lock(path):
    if path.is_symlink():
        return True
    try:
        with path.open('rb') as handle:
            acquire(handle, shared=True)
    except FileNotFoundError:
        return False
    except LockHeld:
        return True
    return False


def read_journal(path):
    def unique_fields(pairs):
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError
        return fields

    try:
        if not path.is_file() or path.is_symlink():
            raise ValueError
        journal = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique_fields)
        if not isinstance(journal, dict) or journal.keys() != {'id', 'phase', 'decision'}:
            raise ValueError
        suffix, phase, decision = journal['id'], journal['phase'], journal['decision']
        if not isinstance(suffix, str) or not re.fullmatch(r'[0-9a-f]{12}', suffix):
            raise ValueError
        if phase not in ('staging', 'switching', 'done'):
            raise ValueError
        if not (type(decision) is bool if phase == 'done' else decision is None):
            raise ValueError
    except (OSError, ValueError, RecursionError):
        raise messages.RecoveryRefusal(messages.JOURNAL_INVALID) from None
    return journal


def entries(root):
    try:
        return {path.name for path in root.iterdir()}
    except FileNotFoundError:
        return set()


def ids(names, prefix):
    return {name[len(prefix):] for name in names
            if re.fullmatch(re.escape(prefix) + r'[0-9a-f]{12}', name)}


@dataclass(frozen=True)
class RestoreState:
    journal_present: bool
    journal: dict | None
    pending: bool
    stage_ids: set[str]
    archive_ids: set[str]
    staged_folders: bool
    staged_secret: bool
    staged_inventory: bool
    active_secret: str
    lock_held: bool
    empty: bool
    database_initialized: bool = False
    database_empty: bool = True
    staged_database: bool | None = None
    committed: bool = False

    @property
    def phase(self):
        return self.journal['phase'] if self.journal else None

    @property
    def interrupted(self):
        return bool(self.journal_present or self.pending or self.stage_ids or self.staged_database
                    or self.lock_held or (self.active_secret == 'absent' and self.archive_ids))

    @property
    def startup_refusal(self):
        if self.lock_held:
            return messages.LOCK_HELD
        if self.journal_present and self.journal is None:
            return messages.JOURNAL_INVALID
        if self.interrupted:
            return messages.SERVICE_RECOVERY
        if self.active_secret == 'absent':
            return messages.INSTALLATION_MISSING


def read_state(secrets_root, storage, *, pgdata=None, attempt_id=None, lock_held=None):
    secrets_root, storage = Path(secrets_root), Path(storage)
    secret_names, storage_names = entries(secrets_root), entries(storage)
    journal_present = JOURNAL in secret_names
    try:
        journal = read_journal(secrets_root / JOURNAL) if journal_present else None
    except messages.RecoveryRefusal:
        journal = None
    stage_ids = ids(secret_names | storage_names, '.restore-')
    archive_ids = ids(secret_names, 'previous-') | ids(storage_names, 'previous-files-')
    suffix = journal['id'] if journal else attempt_id
    relevant = {suffix} if suffix else stage_ids
    active = secrets_root / INSTALLATION
    active_secret = 'absent'
    if active.is_file() and not active.is_symlink():
        active_secret = 'unknown'
        if suffix:
            active_secret = 'staged' if (secrets_root / ('previous-' + suffix)).is_file() else 'original'
    return RestoreState(
        journal_present=journal_present, journal=journal, pending=PENDING in secret_names,
        stage_ids=stage_ids, archive_ids=archive_ids, staged_folders=bool(relevant & stage_ids),
        staged_secret=any((secrets_root / ('.restore-' + key) / INSTALLATION).is_file() for key in relevant),
        staged_inventory=any((storage / ('.restore-' + key) / 'file-hashes.json').is_file() for key in relevant),
        active_secret=active_secret,
        lock_held=probe_lock(secrets_root / LOCK) if lock_held is None else lock_held,
        empty=not (secret_names - {LOCK} or storage_names),
        database_initialized=pgdata is not None and (pgdata / 'PG_VERSION').is_file(),
        database_empty=pgdata is None or not entries(pgdata),
    )


def service_start(service, secrets_root, storage, pgdata):
    try:
        state = read_state(secrets_root, storage, pgdata=pgdata if service == 'db' else None)
        if state.database_initialized:
            # Recovery needs PostgreSQL. An existing cluster can start without
            # changing its credentials or initializing a replacement cluster.
            return 0
        refusal = state.startup_refusal
        if not refusal and not state.database_empty:
            refusal = messages.DB_START_FAILED
    except OSError:
        refusal = messages.STORAGE_FAILED
    if refusal:
        messages.emit(refusal, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(service_start(sys.argv[1], Path('/secrets'), Path('/storage'),
                           Path(os.getenv('PGDATA', '/var/lib/postgresql/data'))))
