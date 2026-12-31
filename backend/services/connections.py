"""Per-workspace connections: each business's own accounts, addresses and tokens.

A connection setting belongs to ONE workspace: its non-secret part (an account id, an address, an
origin) lives in workspace_settings.connections, its keys and tokens encrypted in the vault
(services/vault.py). Nothing is read from the server environment.

    from services.connections import connection, holds_keys

    key = connection('ANTHROPIC_API_KEY')      # the ACTIVE workspace's value, or the default
    if holds_keys('TAVILY_API_KEY'): ...       # is it there, without opening it

`connection(name)` answers for the workspace the code works for (request or job) and is empty for
every other one, so no business can reach another business's accounts.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Field:
    group: str
    secret: bool = False


# Every connection setting a workspace can hold. Secrets go to the vault, the rest to the settings.
CATALOG: dict[str, Field] = {
    'PERPLEXITY_API_KEY': Field('web_search', secret=True),
    'TAVILY_API_KEY': Field('web_search', secret=True),
    'WEB_SEARCH_PROVIDER': Field('web_search'),
    'WEB_SEARCH_FALLBACK': Field('web_search'),
    # the business's own Google app, on an own server (services/connectors/google.py): only this business signs in through it
    'GOOGLE_OAUTH_CLIENT_ID': Field('google'),
    'GOOGLE_OAUTH_CLIENT_SECRET': Field('google', secret=True),
    # AI providers: the business's own keys (the model router reads the first three:
    # services/ai/router.py KEY_NAMES)
    'ANTHROPIC_API_KEY': Field('ai_providers', secret=True),
    'OPENAI_API_KEY': Field('ai_providers', secret=True),
    'GOOGLE_API_KEY': Field('ai_providers', secret=True),
}


class UnknownConnection(ValueError):
    pass


def field(name: str) -> Field:
    f = CATALOG.get(name)
    if f is None:
        raise UnknownConnection(f'{name} is not a connection setting (services/connections.py CATALOG)')
    return f


# ------------------------------------------------------------------ reading

def _workspace() -> Optional[str]:
    from services.tenancy import current_workspace_id
    return current_workspace_id()


def _environment_source() -> bool:
    """Tests only (tests/workspace_helpers.py): the current workspace reads its connections from the process
    environment. Never set in production: production workspaces read their own settings and vault."""
    from services.tenancy import current_workspace
    ctx = current_workspace()
    return bool(ctx and ctx.environment_connections)


def connection(name: str, default: Optional[str] = None, workspace_id: Optional[str] = None, *,
               must_read: bool = False) -> Optional[str]:
    """The value of one connection setting for the active (or given) workspace, else the default. `must_read`: a setting
    that could not be read raises, for a caller that tells a person whether a key is there."""
    f = field(name)
    if workspace_id is None and _environment_source():
        return os.getenv(name, default)
    ws = workspace_id or _workspace()
    if not ws:
        return default
    try:
        if f.secret:
            from services import vault
            value = vault.read(name, ws)
        else:
            from services.workspace_settings import load
            value = load(ws).connections.get(name)
    except Exception as exc:  # noqa: BLE001 - an unreadable connection is a missing connection
        if must_read:
            raise
        logger.warning('connection %s unavailable for one workspace: %s', name, type(exc).__name__)
        value = None
    return value if value not in (None, '') else default


def holds_keys(*names: str, workspace_id: Optional[str] = None) -> bool:
    """True when the workspace holds every named setting, judged by key names only: a secret is never
    decrypted (capability lists are built on every prompt; they need to know a key exists, not its value)."""
    for name in names:
        field(name)
    if workspace_id is None and _environment_source():
        return all(os.getenv(n) for n in names)
    ws = workspace_id or _workspace()
    if not ws:
        return False
    secret = [n for n in names if CATALOG[n].secret]
    plain = [n for n in names if not CATALOG[n].secret]
    if secret:
        from services import vault
        if not set(secret) <= vault.held_names(ws):
            return False
    if plain:
        from services.workspace_settings import load
        settings = load(ws).connections
        if not all(settings.get(n) not in (None, '') for n in plain):
            return False
    return True


async def warm(workspace_id: Optional[str], keys: bool = False):
    """Load the workspace's settings (and with keys=True its decrypted keys) into this process's cache
    off the event loop. Requests load only the settings (with the person's token); a key is read from
    the vault only when code actually uses it, so a request that uses no key reads no key."""
    if not workspace_id:
        return
    from services import vault, workspace_settings
    await workspace_settings.warm(workspace_id)
    if keys and vault.configured():
        await vault.warm(workspace_id)


def workspaces_with(name: str) -> list[str]:
    """Every workspace that holds a connection setting (job worker and admin routes: who to poll)."""
    from services.supabase_client import get_supabase as _db   # the job's trusted client
    if field(name).secret:
        rows = (_db().table('workspace_secrets').select('user_id').eq('name', name)
                .eq('status', 'ok').execute().data or [])
    else:
        rows = (_db().table('workspace_settings').select('user_id')
                .filter(f'connections->>{name}', 'not.is', 'null').execute().data or [])
    return sorted({str(r['user_id']) for r in rows})


# ------------------------------------------------------------------ changing (owners and admins)

def set_values(values: dict, workspace_id: Optional[str] = None, person_id: Optional[str] = None) -> dict:
    """Store connection settings for the active workspace: secrets into the vault, the rest into the
    settings. An empty value removes the setting. Returns what changed (names only)."""
    from services import vault, workspace_settings
    ws = workspace_id or _workspace()
    if not ws:
        raise UnknownConnection('no workspace')
    plain, changed = {}, []
    for name, value in (values or {}).items():
        f = field(name)
        text = '' if value is None else str(value).strip()
        if f.secret:
            if text:
                vault.put(name, text, ws, person_id)
            else:
                vault.remove(name, ws)
        else:
            if len(text) > 500:
                raise UnknownConnection(f'{name}: at most 500 characters')
            plain[name] = text
        changed.append(name)
    if plain:
        workspace_settings.save_connections(ws, plain, person_id)
    return {'changed': sorted(changed)}


def listing(workspace_id: Optional[str] = None, *, client=None, keys_only: bool = False) -> list[dict]:
    """Every connection setting with its group key, whether it is set and (for keys) its hint and status.
    Never a key's value; non-secret values are shown."""
    from services import vault, workspace_settings
    ws = workspace_id or _workspace()
    settings = None if keys_only else workspace_settings.load(ws)
    keys = {}
    try:
        # names, hints and status come from the database: shown even when this server cannot open them
        names = [name for name, f in CATALOG.items() if f.secret]
        keys = {k['name']: k for k in (vault.listing(ws, names, client=client) if client is not None else vault.listing(ws, names))}
    except Exception as exc:  # noqa: BLE001
        if client is not None:
            raise
        logger.warning('vault listing unavailable: %s', type(exc).__name__)
    out = []
    for name, f in CATALOG.items():
        if keys_only and not f.secret:
            continue
        item = {'name': name, 'group': f.group, 'secret': f.secret}
        if f.secret:
            k = keys.get(name)
            item.update(set=bool(k), status=(k or {}).get('status'), value_hint=(k or {}).get('hint') or '',
                        updated_at=(k or {}).get('updated_at'))
        else:
            value = settings.connections.get(name)
            item.update(set=bool(value), value=value or '')
        out.append(item)
    return out
