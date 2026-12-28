"""Cross-platform CLI. Python standard library only on the host."""
import argparse
from datetime import datetime, timezone
import getpass
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

if __package__:
    from tools.self_host import restore_messages as messages
else:
    import restore_messages as messages

ROOT = Path(__file__).resolve().parents[2]
WRITERS = ['web', 'backend', 'worker', 'gateway', 'auth', 'storage', 'rest']


def compose(root, *args, given=None):
    """Compose reads the name, the port and every other setting itself: from the shell, else from the .env file beside
    compose.yaml, else the folder's name and the defaults. Nothing is filled in here, so a command run in the folder of
    a second installation can never stop, back up or restore the first."""
    files = ['-f', str(root / 'compose.yaml')]
    if os.getenv('KALMEX_OFFLINE_ACCEPTANCE') == '1':
        files += ['-f', str(root / 'deploy/self-host/acceptance.yaml')]
    result = subprocess.run(['docker', 'compose', '--project-directory', str(root), *files, *args],
                            capture_output=True, encoding='utf-8', errors='replace',
                            **({} if given is None else {'input': given}))
    lines = [line.strip() for line in (*result.stderr.splitlines(), *result.stdout.splitlines())]
    if 'maintenance' in args:
        for line in lines:
            if line in messages.OUTCOMES:
                messages.emit(line)
    if result.returncode:
        if 'maintenance' in args:
            public = messages.MAINTENANCE_PUBLIC
            if len(args) >= 2 and args[-2] == 'restore':
                public |= messages.PUBLIC
            for line in lines:
                if line in public:
                    raise messages.HostRefusal(line)
            raise messages.HostRefusal(messages.MAINTENANCE_FAILED)
        if any('invalid hostPort' in line for line in lines):
            raise messages.HostRefusal(messages.PORT_INVALID)
        for line in lines:
            if line in messages.STARTUP_PUBLIC:
                raise messages.HostRefusal(line)
        if args[0] == 'up' and args[-1] == 'db':
            raise messages.HostRefusal(messages.DB_START_FAILED)
        # Container errors may contain connection strings. Never replay raw output.
        raise messages.HostRefusal(messages.DOCKER_FAILED)
    return result.stdout


def installation(run=compose):
    """The name, port and address of the installation of this folder, as Compose resolved them."""
    config = json.loads(run(ROOT, 'config', '--format', 'json'))
    services = config['services']
    return {'name': config['name'], 'port': int(services['web']['ports'][0]['published']),
            'origin': services['backend']['environment']['ALLOWED_ORIGIN']}


def carry_settings(target, name, root):
    """The next release's folder goes on as the same installation: it gets this folder's .env and its name."""
    own = root / '.env'
    text = own.read_text(encoding='utf-8') if own.is_file() else ''
    kept = [line for line in text.splitlines() if line.partition('=')[0].strip() != 'COMPOSE_PROJECT_NAME']
    if not any(line.partition('=')[0].strip() == 'KALMEX_BACKUP_DIR' for line in kept):
        kept.append(f"KALMEX_BACKUP_DIR='{(root / 'backups').as_posix()}'")
    # it can hold a mail password: only its owner may read it
    with os.fdopen(os.open(target / '.env', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as stream:
        stream.write('\n'.join([f'COMPOSE_PROJECT_NAME={name}', *kept]) + '\n')
    mark = root / '.self-host' / 'installation-id'
    if mark.is_file():
        (target / '.self-host').mkdir(exist_ok=True)
        (target / '.self-host' / 'installation-id').write_text(mark.read_text(encoding='utf-8'), encoding='utf-8')


def check_port(port):
    if not 1 <= port <= 65535:
        raise messages.HostRefusal(messages.PORT_INVALID)
    with socket.socket() as sock:
        try:
            sock.bind(('127.0.0.1', port))
        except OSError:
            raise messages.HostRefusal(messages.PORT_BUSY, port=port) from None


def running_on(port, run=compose):
    """The services of this installation that run now, when its own web server holds `port`; else none."""
    running = set(run(ROOT, 'ps', '--status', 'running', '--services').split())
    if 'web' not in running or run(ROOT, 'port', 'web', '8080').strip().rpartition(':')[2] != str(port):
        return set()
    return running


def operate(action, *, name=None, source=None, previous=None, run=compose):
    root = Path(previous).resolve() if previous else ROOT
    name = name or datetime.now(timezone.utc).strftime('backup-%Y%m%dT%H%M%S%fZ')
    target = Path(source).resolve() if source else ROOT
    if action == 'upgrade' and not all((folder / 'compose.yaml').is_file() for folder in (root, target)):
        raise messages.HostRefusal(messages.UPGRADE_SOURCE)
    if action == 'upgrade':
        current = json.loads(run(root, 'config', '--format', 'json'))['name']
        if previous:
            # The old CLI forced a default project name and had no folder marker.
            # Require Docker's own record of the source before touching any project.
            projects = json.loads(run(root, 'ls', '-a', '--format', 'json'))
            if not any(row['Name'] == current and Path(row['ConfigFiles']) == root / 'compose.yaml'
                       for row in projects):
                raise messages.HostRefusal(messages.FOLDER_FOREIGN)
            if root == target or (target / '.self-host').exists() or (target / '.env').exists():
                raise messages.HostRefusal(messages.UPGRADE_NAME)
        if not (target / '.env').exists():
            carry_settings(target, current, root)
        if json.loads(run(target, 'config', '--format', 'json'))['name'] != current:
            raise messages.HostRefusal(messages.UPGRADE_NAME)
    # before anything stops: this folder must be the one the installation belongs to
    if not previous or (root / '.self-host' / 'installation-id').exists():
        run(root, 'run', '--build', '--rm', '--no-deps', 'init', 'python', 'deploy/self-host/bootstrap.py', 'folder')
    run(root, 'stop', *WRITERS)
    # Failure here prevents restore, build, pull and migrations, with writers still stopped.
    snapshot = name if action == 'backup' else 'before-' + action + '-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    run(root, 'run', '--rm', '--no-deps', 'maintenance', 'python', '-m', 'tools.self_host.maintenance', 'backup', snapshot)
    if action == 'restore':
        run(root, 'run', '--rm', '--no-deps', 'maintenance', 'python', '-m', 'tools.self_host.maintenance', 'restore', name)
    if action == 'upgrade':
        run(target, 'build')
        run(target, 'pull', '--ignore-buildable')
    if action == 'backup':
        run(root, 'start', *WRITERS)
    else:
        run(target, 'up', '-d', '--force-recreate', '--wait', '--wait-timeout', '300')
    return snapshot


def reset_password(*, ask=input, ask_hidden=getpass.getpass, run=compose):
    """A new password for an account, asked for on this computer. For an installation that sends no mail."""
    email = ask('Email of the account: ').strip()
    password = ask_hidden('New password (it does not show as you type): ')
    if password != ask_hidden('The same password again: '):
        raise messages.HostRefusal(messages.PASSWORDS_DIFFER)
    try:
        out = run(ROOT, 'exec', '-T', 'backend', '/startup/sh', '/startup-entrypoint.sh', 'backend',
                  'python', '-m', 'tools.self_host.reset_password', given=json.dumps({'email': email, 'password': password}))
    except messages.HostRefusal:
        raise messages.HostRefusal(messages.PASSWORD_FAILED) from None
    line = ((out or '').strip().splitlines() or [''])[-1]
    if line != messages.PASSWORD_CHANGED:
        raise messages.HostRefusal(line if line in (messages.PASSWORD_NO_ACCOUNT, messages.PASSWORD_REFUSED)
                                   else messages.PASSWORD_FAILED)
    messages.emit(messages.PASSWORD_CHANGED)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='kalmex')
    sub = parser.add_subparsers(dest='action', required=True)
    sub.add_parser('up')
    sub.add_parser('backup').add_argument('--name')
    sub.add_parser('restore').add_argument('name')
    upgrade = sub.add_parser('upgrade').add_mutually_exclusive_group(required=True)
    upgrade.add_argument('--source', help='folder of the next release')
    upgrade.add_argument('--from-folder', help='upgrade an older installation into this fresh release folder')
    sub.add_parser('reset-password', help='choose a new password for an account of this installation')
    args = parser.parse_args(argv)
    try:
        if args.action == 'up':
            compose(ROOT, 'run', '--build', '--rm', '--no-deps', 'init',
                    'python', 'deploy/self-host/bootstrap.py', 'inspect')
            here = installation()
            try:
                check_port(here['port'])
            except messages.HostRefusal:
                running = running_on(here['port'])
                if not running:                     # a stranger holds the port
                    raise
                if running >= {'db', *WRITERS}:
                    messages.emit_message('already_running', origin=here['origin'])
                    return 0
            compose(ROOT, 'up', '-d', '--build', '--wait', '--wait-timeout', '300', 'db')
            compose(ROOT, 'run', '--build', '--rm', '--no-deps', 'maintenance',
                    'python', '-m', 'tools.self_host.maintenance', 'recover')
            compose(ROOT, 'up', '-d', '--build', '--wait', '--wait-timeout', '300')
            messages.emit_message('ready', origin=here['origin'])
        elif args.action == 'reset-password':
            reset_password()
        else:
            snapshot = operate(args.action, name=getattr(args, 'name', None), source=getattr(args, 'source', None),
                               previous=getattr(args, 'from_folder', None))
            messages.emit_message('backup_complete', snapshot=snapshot)
    except messages.PublicRefusal as exc:
        messages.emit_refusal(exc)
        return 1
    except OSError:
        messages.emit(messages.DOCKER_UNAVAILABLE, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
