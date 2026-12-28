"""Check disposable first-run logs without printing any log text or secrets."""
import json
from pathlib import Path
import sys


def clean(logs, state):
    return all(value.encode() not in logs for value in state.values())


if __name__ == '__main__':
    command = 'docker compose logs --no-color | docker compose exec -T backend python -m tools.self_host.check_logs'
    if sys.argv[1:] in (['--help'], ['-h']):
        print(f'Usage: {command}')
        sys.exit(0)
    try:
        installation = json.loads(Path('/secrets/installation.json').read_text())
    except FileNotFoundError:
        print(f'Run this check inside the backend container: {command}', file=sys.stderr)
        sys.exit(2)
    safe = clean(sys.stdin.buffer.read(), installation)
    print('Generated secrets in first-run logs: ' + ('none' if safe else 'found'))
    sys.exit(int(not safe))
