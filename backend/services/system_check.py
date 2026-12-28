"""The workspace check shared by the entrance and conversation. No paid calls."""
import asyncio
from services import workspace_check as checks
from services.ai.router import PROVIDER_NAMES
from services.runtime_settings import WEB, BACKGROUND, settings_for, configured

STATES = {checks.PASS: 'ok', checks.FAIL: 'failed', checks.UNKNOWN: 'not_tested'}
LABELS = {
    'ai_keys': 'AI keys', 'brain': 'Conversation model', 'jobs': 'Job model',
    'connections': 'Connections', 'spending': 'Spending cap', 'database': 'Database',
    'worker': 'Background worker', 'backup': 'Last backup', 'update': 'Updates',
    'service': 'System check', 'provider_balance': 'Provider balance',
    'credits': 'Credits', 'payment': 'Plan and payment',
}


def line(key, state, words, action, **details):
    return dict(key=key, state=STATES[state], words=words, action=action, **details)


async def worker_settings(workspace):
    def read():
        from services.supabase_client import get_supabase
        return get_supabase().rpc('kalmex_worker_settings', {'p_user': workspace}).execute().data
    try:
        names = await asyncio.wait_for(checks.blocking(read), checks.TIMEOUT)
        return names if isinstance(names, list) else None
    except Exception:
        return None


def settings_lines(background):
    web, off = configured(WEB), []
    for program, names in ((WEB, web), (BACKGROUND, background)):
        if names is None:
            yield line(program, checks.UNKNOWN, 'Background settings', 'background')
            continue
        missing = [s for s in settings_for(program) if not s.default and s.name not in names
                   and not (s.instead and s.instead in names)]
        yield line(program, checks.FAIL if any(s.required for s in missing) else checks.PASS,
                   program.capitalize() + ' required settings', 'service')
        groups = {s.group: s.effect for s in settings_for(program) if s.group}
        for group, effect in groups.items():
            if not any(s.group == group for s in missing):
                yield line(program + '.' + group, checks.PASS, program.capitalize() + ': ' + effect + ' settings', 'service')
        for s in missing:
            # An optional feature missing everywhere is off. Partial configuration needs attention.
            partial = (s.name in (background or []) if program == WEB else s.name in web)
            partial |= any(other.group and other.group == s.group and other.name in names for other in settings_for(program))
            if not s.required and not partial:
                off.append(s.effect.rstrip('.'))
                continue
            yield line(program + '.' + s.name, checks.FAIL if s.required or partial else checks.UNKNOWN,
                       f'{program.capitalize()}: {s.name}. {s.effect}. {s.how}', 'service')
    if off:
        # every optional feature that nobody set up, in one line: nothing is wrong and nothing needs a name of a setting
        yield line('optional', checks.UNKNOWN, 'Kalmex works without these extras. You can switch them on in the server settings: ' + ', '.join(dict.fromkeys(off)), 'service',
                   code='optional')


async def run(workspace, *, role=None, person_id=None):
    """Pass only the authenticated workspace and caller. No arbitrary diagnostic targets."""
    sources = checks.Sources(workspace, verify_providers=True, role=role, person_id=person_id)
    result, background = await asyncio.gather(checks.run(workspace, sources=sources), worker_settings(workspace))
    lines = []
    for item in result['results']:
        key = item['key']
        probes = getattr(sources, 'probes', {})
        if key == 'ai_keys' and any(v is not None for v in probes.values()):
            for provider, value in probes.items():
                if value is None:
                    continue
                state = checks.UNKNOWN if value == checks.UNKNOWN else (
                    checks.PASS if value == 'last_ok' or isinstance(value, list) and value else checks.FAIL)
                label = PROVIDER_NAMES.get(provider, provider) + ' AI key' + (' (last known)' if value == 'last_ok' else '')
                lines.append(line('key.' + provider, state, label, 'keys',
                                  **({'code': 'last_known'} if value == 'last_ok' else {})))
            continue
        if key == 'ai_keys' and item.get('code') == 'not_needed':
            continue
        details = {k: v for k, v in item.items() if k not in ('key', 'state', 'fix')}
        lines.append(line(key, item['state'], LABELS[key], item['fix'], **details))
    if not any(row['key'] == 'service' for row in lines):
        for key in ('backup', 'update'):
            if not sources.available(key):
                lines.append(line(key, checks.UNKNOWN, LABELS[key], checks.FIXES[key], code='source_missing'))
    from services.agent import custom_tools
    lines.extend(line(key, checks.PASS if works else checks.FAIL, words, 'service')
                 for key, works, words in custom_tools.check_lines())
    lines.extend(settings_lines(background))
    return lines
