"""Regenerate Compose inputs and the operator reference from the runtime list."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
from services.feature_flags import SWITCHES
from services.runtime_settings import SETTINGS, WEB, BACKGROUND

ON_AT_FIRST = {'agent_web_search', 'agent_page_reading', 'connections', 'soft_delete'}      # the rows of a new database


def switch(key, on):
    return ('docker compose exec db psql -h 127.0.0.1 -U postgres -c "insert into kalmex_feature_flags (key, enabled, everyone) '
            f"values ('{key}', {on}, {on}) on conflict (key) do update set enabled = {on}, everyone = {on}\"")


def inputs(program):
    return {s.name: s.compose or '${' + s.name + ':-}' for s in SETTINGS
            if program in s.programs and s.compose is not None}


def guide():
    rows = ['# Server settings', '', 'Generated with `python tools/self_host/settings.py`.',
            'In a Docker installation the program web is the service `backend` and background is the service `worker`. The installer supplies the required values.',
            '',
            'A setting that `compose.yaml` takes from outside (it stands there as `${NAME`) goes into the `.env` file beside it. Any other name of this list is not passed on from `.env`: '
            'write it with its value under `environment` of the services that need it in a file named `compose.override.yaml` in the same folder. '
            'Then run `docker compose up -d`. For example:',
            '', '```yaml', 'services:', '  backend:', '    environment:', '      KALMEX_MONTHLY_AI_BUDGET_USD: "50"',
            '  worker:', '    environment:', '      KALMEX_MONTHLY_AI_BUDGET_USD: "50"', '```', '',
            'Optional overrides use the product default when absent. An optional feature without a default stays off.',
            '', '| Name | Program | Need | Affected feature | Setup |', '|---|---|---|---|---|']
    for s in SETTINGS:
        name = s.name + (' or ' + s.alias if s.alias else '')
        need = 'Required' if s.required else 'Optional override' if s.default else 'Optional'
        rows.append(f"| {name} | {', '.join(s.programs)} | {need} | {s.effect} | {s.how} |")
    rows += ['', '## Switches', '', 'A switch is on or off for the whole installation. It is a row in the database, not a setting of the environment.',
             '', '| Switch | At first | When it is on |', '|---|---|---|']
    rows += [f"| {key} | {'on' if key in ON_AT_FIRST else 'off'} | {what} |" for key, what in SWITCHES.items()]
    rows += ['', 'In a Docker installation this line switches one on:', '', '```sh', switch('advanced_settings', 'true'), '```', '',
             'The same line with `false` switches it off:', '', '```sh', switch('advanced_settings', 'false'), '```', '',
             'Wait 15 seconds, then load Kalmex anew in the browser. If the change does not show, load it once more.',
             '', '## Sign-in with Google or Apple', '',
             'The sign-in page shows a button for each of the two that the sign-in service knows. None is set up by the installer. Give the service `auth` these settings '
             'in `compose.override.yaml` (for Apple the same names with `APPLE`):',
             '', '```yaml', 'services:', '  auth:', '    environment:', '      GOTRUE_EXTERNAL_GOOGLE_ENABLED: "true"',
             '      GOTRUE_EXTERNAL_GOOGLE_CLIENT_ID: "..."', '      GOTRUE_EXTERNAL_GOOGLE_SECRET: "..."',
             '      GOTRUE_EXTERNAL_GOOGLE_REDIRECT_URI: "<address of Kalmex>/supabase/auth/v1/callback"', '```', '',
             'Register the same redirect address at the provider. The project has not tried this with a real provider.']
    return chr(10).join(rows) + chr(10)


if __name__ == '__main__':
    path = ROOT / 'compose.yaml'
    services = json.loads(path.read_text())['services']
    for name, program in [('backend', WEB), ('worker', BACKGROUND)]:
        services[name]['environment'].update(inputs(program))
    # Keep the rest of the installer intact, including compact command arrays.
    text = path.read_text()
    for name in ('backend', 'worker'):
        start = text.index('      "environment": {', text.index('    "' + name + '": {'))
        end = text.index(chr(10) + '      },', start)
        entries = json.dumps(services[name]['environment'], indent=2).splitlines()[1:-1]
        text = text[:start] + '      "environment": {' + ''.join(chr(10) + '      ' + e for e in entries) + text[end:]
    path.write_bytes(text.encode())
    (ROOT / 'docs/self-host/SETTINGS.md').write_bytes(guide().encode())
