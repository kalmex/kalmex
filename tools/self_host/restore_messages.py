"""Public messages shared by maintenance, the installer and the recovery guide."""
import json
from pathlib import Path
import re
import sys

CATALOG = json.loads(Path(__file__).with_name('restore_message_catalog.json').read_text(encoding='utf-8'))
TEXTS = frozenset(entry['text'] for entry in CATALOG.values())


def text(message_id):
    return CATALOG[message_id]['text']


def lines(*groups):
    return frozenset(entry['text'] for entry in CATALOG.values() if entry['group'] in groups)


INTEGRITY = text('integrity')
MANIFEST = text('manifest')
SCHEMA = text('schema')
TABLE = text('table')
ROWS = text('rows')
VERSION = text('version')
ARCHIVE = text('archive')
CONTENTS = text('contents')
INSTALLATION = text('installation')
BACKUP_ROWS = text('backup_rows')
NEWER = text('newer')
FINISHED = text('finished')
UNDONE = text('undone')
NOT_STARTED = text('not_started')
COMMITTED_CLEANUP = text('committed_cleanup')
ORPHANS_CLEARED = text('orphans_cleared')
JOURNAL_INVALID = text('journal_invalid')
JOURNAL_FOREIGN = text('journal_foreign')
JOURNAL_EXISTS = text('journal_exists')
DECISION = text('decision')
STAGED_MISSING = text('staged_missing')
STATE_MISSING = text('state_missing')
FILES_INCOMPLETE = text('files_incomplete')
ORPHAN_COMMITTED = text('orphan_committed')
ORPHAN_UNCERTAIN = text('orphan_uncertain')
DB_UNAVAILABLE = text('db_unavailable')
DB_ACCESS = text('db_access')
LOCK_HELD = text('lock_held')
SWITCH_UNDONE = text('switch_undone')
STAGING_UNDONE = text('staging_undone')
DB_OPERATION_FAILED = text('db_operation_failed')
COMMITTED_PENDING = text('committed_pending')
STORAGE_FAILED = text('storage_failed')
MAINTENANCE_FAILED = text('maintenance_failed')
INVALID_BACKUP_NAME = text('invalid_backup_name')
INVALID_MAINTENANCE = text('invalid_maintenance')
DOCKER_FAILED = text('docker_failed')
DOCKER_UNAVAILABLE = text('docker_unavailable')
DB_START_FAILED = text('db_start_failed')
PORT_BUSY = text('port_busy')
OTHER_RUNNING = text('other_running')
NO_BACKUP = text('no_backup')
BACKUP_THERE = text('backup_there')
PORT_INVALID = text('port_invalid')
UPGRADE_SOURCE = text('upgrade_source')
UPGRADE_NAME = text('upgrade_name')
FOLDER_FOREIGN = text('folder_foreign')
SERVICE_RECOVERY = text('service_recovery')
INSTALLATION_MISSING = text('installation_missing')
PROVISION_FAILED = text('provision_failed')
ROWS_KEPT = text('rows_kept')
WORK_KEPT = text('work_kept')
DATABASE_NEWER = text('database_newer')
PASSWORD_CHANGED = text('password_changed')
PASSWORDS_DIFFER = text('passwords_differ')
PASSWORD_NO_ACCOUNT = text('password_no_account')
PASSWORD_REFUSED = text('password_refused')
PASSWORD_FAILED = text('password_failed')


OUTCOMES = lines('outcome')
RECOVERY_PUBLIC = lines('recovery')
MAINTENANCE_PUBLIC = lines('maintenance', 'recovery')
PUBLIC = lines('backup')
STARTUP_PUBLIC = lines('service', 'startup') | MAINTENANCE_PUBLIC


class PublicRefusal(ValueError):
    def __init__(self, message, **values):
        if message not in self.allowed:
            raise ValueError('Unregistered self-host refusal')
        super().__init__(message.format(**values))


class BackupRefusal(PublicRefusal):
    allowed = PUBLIC


class RecoveryRefusal(PublicRefusal):
    allowed = RECOVERY_PUBLIC


class MaintenanceRefusal(PublicRefusal):
    allowed = lines('maintenance')


class StartupRefusal(PublicRefusal):
    allowed = STARTUP_PUBLIC


class HostRefusal(PublicRefusal, RuntimeError):
    allowed = lines('host') | STARTUP_PUBLIC | PUBLIC


def emit(message, *, file=None, flush=False):
    if message not in TEXTS:
        raise ValueError('Unregistered self-host message')
    print(message, file=file, flush=flush)


def emit_message(message_id, *, file=None, **values):
    print(text(message_id).format(**values), file=file)


# What a container may fill into its sentence: the names and words of our own migrations, never a row, an address or a password.
FILLED = {'table': r'[a-z_]+\.[a-z_]+', 'rows': r'\d+', 'why': r'[\w ,()./-]+'}


def last_said(log, *known):
    """(the sentence, what stands in it) of the one of these a container's log ends with; else None."""
    for message in known:
        seen, parts = set(), re.split(r'\{(\w+)\}', message)
        for n in range(1, len(parts), 2):
            parts[n], _ = (f'(?P={parts[n]})' if parts[n] in seen else f'(?P<{parts[n]}>{FILLED[parts[n]]})'), seen.add(parts[n])
        if found := re.search(''.join(re.escape(part) if n % 2 == 0 else part for n, part in enumerate(parts)) + r'\Z', log.strip()):
            return message, found.groupdict()
    return None


def emit_refusal(refusal):
    if not isinstance(refusal, PublicRefusal):
        raise TypeError('Expected a self-host refusal')
    print(str(refusal), file=sys.stderr)
