"""Public messages shared by maintenance, the installer and the recovery guide."""
import json
from pathlib import Path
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
PORT_INVALID = text('port_invalid')
UPGRADE_SOURCE = text('upgrade_source')
UPGRADE_NAME = text('upgrade_name')
FOLDER_FOREIGN = text('folder_foreign')
SERVICE_RECOVERY = text('service_recovery')
INSTALLATION_MISSING = text('installation_missing')
PROVISION_FAILED = text('provision_failed')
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


def emit_message(message_id, **values):
    print(text(message_id).format(**values))


def emit_refusal(refusal):
    if not isinstance(refusal, PublicRefusal):
        raise TypeError('Expected a self-host refusal')
    print(str(refusal), file=sys.stderr)
