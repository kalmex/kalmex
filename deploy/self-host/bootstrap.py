"""Generate private installation state once. Never print credentials."""
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sys
import time

from tools.self_host import restore_messages as messages
from tools.self_host.installation_config import CONFIGS, publish_configuration, write_config
from tools.self_host.restore_state import INSTALLATION, maintenance_lock, read_state

MARK = 'folder-id'          # in the installation's private volume
FOLDER_MARK = 'installation-id'     # in the folder it is run from


def folder_belongs(root, folder):
    """An installation's data belongs to one folder. Two folders can have the same name, and Compose then takes them for
    one installation: without this mark a second copy would run its own version on the first one's data."""
    kept, here = root / MARK, folder / FOLDER_MARK
    if kept.is_file() and (not here.is_file() or here.read_text(encoding='utf-8').strip() != kept.read_text(encoding='utf-8').strip()):
        raise messages.StartupRefusal(messages.FOLDER_FOREIGN)


def mark_folder(root, folder):
    """The first start ties the data to the folder. The folder is written first: a start cut in between is finished by
    the next one."""
    kept, here = root / MARK, folder / FOLDER_MARK
    if not kept.is_file():
        if not here.is_file():
            folder.mkdir(parents=True, exist_ok=True)
            write_config(here, secrets.token_hex(16) + '\n', mode=0o644)
        write_config(kept, here.read_text(encoding='utf-8'))


def token(secret, role):
    def enc(value):
        return base64.urlsafe_b64encode(json.dumps(value, separators=(',', ':')).encode()).rstrip(b'=')
    body = enc({'alg': 'HS256', 'typ': 'JWT'}) + b'.' + enc({
        'role': role, 'iss': 'supabase', 'iat': int(time.time()), 'exp': int(time.time()) + 315360000})
    return (body + b'.' + base64.urlsafe_b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).rstrip(b'=')).decode()


def check(state):
    if state.startup_refusal in (messages.JOURNAL_INVALID, messages.LOCK_HELD):
        raise messages.StartupRefusal(state.startup_refusal)
    if state.active_secret == 'absent' and not state.interrupted and (not state.empty or not state.database_empty):
        raise messages.StartupRefusal(messages.INSTALLATION_MISSING)


def initialize(root, public, storage=Path('/storage'), pgdata=Path('/pgdata'), *, inspect=False):
    root, public = Path(root), Path(public)
    disk = read_state(root, storage, pgdata=pgdata)
    check(disk)
    # A restore may need an existing database to diagnose its state. Init leaves
    # all volumes untouched and the database entrypoint enforces that exception.
    if inspect or disk.interrupted:
        return
    path = root / INSTALLATION
    if not disk.database_empty or (disk.active_secret != 'absent' and (public / 'runtime-config.js').is_file()
                                   and all((root / (name + '.env')).is_file() for name in CONFIGS)):
        return json.loads(path.read_text(encoding='utf-8'))

    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with maintenance_lock(root):
        disk = read_state(root, storage, pgdata=pgdata, lock_held=False)
        check(disk)
        if disk.interrupted or not disk.database_empty:
            return
        if disk.empty:
            state = {key: secrets.token_hex(32) for key in ('password', 'jwt', 'admin')}
            state['vault'] = base64.b64encode(secrets.token_bytes(32)).decode()
            state['anon'] = token(state['jwt'], 'anon')
            state['service'] = token(state['jwt'], 'service_role')
            write_config(path, json.dumps(state))
        else:
            state = json.loads(path.read_text(encoding='utf-8'))
        publish_configuration(root, public, state)
        return state


def main(argv, *, root=Path('/secrets'), public=Path('/public'), storage=Path('/storage'),
         pgdata=Path('/pgdata'), folder=Path('/folder')):
    try:
        if argv == ['adopt']:           # this folder takes the installation over: the owner's own decision
            (root / MARK).unlink(missing_ok=True)
        folder_belongs(root, folder)
        if argv == ['folder']:
            return 0
        initialize(root, public, storage, pgdata, inspect=argv == ['inspect'])
        if argv != ['inspect'] and (root / INSTALLATION).is_file():
            mark_folder(root, folder)
    except messages.PublicRefusal as exc:
        messages.emit_refusal(exc)
        return 1
    except (OSError, ValueError, KeyError, TypeError):
        messages.emit(messages.STORAGE_FAILED, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
