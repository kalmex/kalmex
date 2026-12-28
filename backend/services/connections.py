"""Per-workspace connections: each business's own accounts, addresses and tokens.

This replaces `tenancy.business_env()` and the `legacy_connections` flag of feature 1.2. A
connection setting belongs to ONE workspace: its non-secret part (an account id, an address, an
origin) lives in workspace_settings.connections, its keys and tokens encrypted in the vault
(services/vault.py). Nothing is read from the server environment any more, except once, by an owner,
through `import_from_environment` (POST /admin/connections/import), which copies the single-business
era's values into one workspace.

    from services.connections import connection, has_connection

    token = connection('INSTAGRAM_ACCESS_TOKEN')      # the ACTIVE workspace's value, or the default
    if has_connection('TELEGRAM_BOT_TOKEN'): ...

    @router.get('/x', dependencies=[Depends(require_connected('INSTAGRAM_ACCESS_TOKEN'))])

`connection(name)` answers for the workspace the code works for (request or job) and is empty for
every other one, so no business can reach another business's accounts.

Callbacks (an outside service calling in) find the workspace they belong to from what they present,
after verifying it: `workspace_for_secret(name, presented)` (a token or webhook secret, looked up by
its keyed hash) and `workspace_for_setting(name, value)` (an account id such as TWILIO_ACCOUNT_SID).
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Optional

from starlette.requests import HTTPConnection   # the router dependency's parameter (resolved by FastAPI)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Field:
    group: str
    secret: bool = False
    lookup: bool = False        # a callback presents it: store its keyed hash to find the workspace
    hint: str = ''


# Every connection setting a workspace can hold. Secrets go to the vault, the rest to the settings.
CATALOG: dict[str, Field] = {
    'PERPLEXITY_API_KEY': Field('web_search', secret=True),
    'TAVILY_API_KEY': Field('web_search', secret=True),
    'WEB_SEARCH_PROVIDER': Field('web_search'),
    'WEB_SEARCH_FALLBACK': Field('web_search'),
    # Instagram and Facebook (Meta)
    'INSTAGRAM_ACCESS_TOKEN': Field('instagram', secret=True),
    'INSTAGRAM_ACCOUNT_ID': Field('instagram'),
    'INSTAGRAM_USERNAME': Field('instagram'),
    'IG_CONTENT_FOLDER': Field('instagram'),
    'FACEBOOK_PAGE_ID': Field('facebook'),
    'META_ADS_TOKEN': Field('facebook', secret=True),
    'META_AD_ACCOUNT_ID': Field('facebook'),
    # LinkedIn
    'LINKEDIN_ACCESS_TOKEN': Field('linkedin', secret=True),
    'LINKEDIN_PERSON_URN': Field('linkedin'),
    # Google
    'GMAIL_FROM': Field('google'),
    'GDRIVE_REFRESH_TOKEN': Field('google', secret=True),
    # the business's own Google app, on an own server (services/connectors/google.py): only this business signs in through it
    'GOOGLE_OAUTH_CLIENT_ID': Field('google'),
    'GOOGLE_OAUTH_CLIENT_SECRET': Field('google', secret=True),
    # Telegram
    'TELEGRAM_BOT_TOKEN': Field('telegram', secret=True),
    'TELEGRAM_OWNER_CHAT_ID': Field('telegram'),
    'TELEGRAM_WEBHOOK_SECRET': Field('telegram', secret=True, lookup=True,
                                     hint='set when the bot is registered; Telegram sends it with every update'),
    # phone calls (Twilio)
    'TWILIO_ACCOUNT_SID': Field('phone'),
    'TWILIO_AUTH_TOKEN': Field('phone', secret=True),
    'KALMEX_CALLS_OWNER_NUMBER': Field('phone'),
    'KALMEX_CALLS_WHATSAPP_FROM': Field('phone'),
    # the PC of the business
    # code and work log
    'GITHUB_TOKEN': Field('github', secret=True),
    'GH_TOKEN': Field('github', secret=True),
    'DEV_LOG_REPOS': Field('github'),
    # website, leads and payments
    'SITE_ORIGINS': Field('website'),
    'SITE_COLLECT_KEY': Field('website', secret=True, lookup=True),
    'LEADS_INGEST_TOKEN': Field('website', secret=True, lookup=True),
    'PAYME_SELLER_ID': Field('payments', secret=True),
    # e-mail addresses and signature
    'EMAIL_REPLY_TO': Field('e_mail'),
    'LEADS_REPLY_TO': Field('e_mail'),
    'WEBSITE_FORM_FROM': Field('e_mail'),
    'ORDERS_FROM': Field('e_mail'),
    'ORDERS_TO': Field('e_mail'),
    'OWNER_EMAILS': Field('e_mail'),
    'OWNER_DOMAINS': Field('e_mail'),
    'INBOUND_ADDRESSES': Field('e_mail'),
    'SIGNATURE_NAME': Field('e_mail'),
    'SIGNATURE_TITLE': Field('e_mail'),
    'SIGNATURE_PHONE': Field('e_mail'),
    'SIGNATURE_EMAIL': Field('e_mail'),
    'EMAIL_SIGNATURE_PATH': Field('e_mail'),
    # AI providers: the business's own keys (the model router, feature 2.2, reads the first three:
    # services/ai/router.py KEY_NAMES)
    'ANTHROPIC_API_KEY': Field('ai_providers', secret=True),
    'OPENAI_API_KEY': Field('ai_providers', secret=True),
    'GOOGLE_API_KEY': Field('ai_providers', secret=True),
}

# The server's own app may stand under the same names in its environment: it is everybody's and never copied into one business.
OF_THE_SERVER = frozenset({'GOOGLE_OAUTH_CLIENT_ID', 'GOOGLE_OAUTH_CLIENT_SECRET'})

# Moved out of the connections into workspace settings: the business name is the
# workspace name, report recipients are workspace_settings.report_recipients.
MOVED = {'BUSINESS_NAME': 'workspaces.name', 'LEADS_DIGEST_TO': 'workspace_settings.report_recipients'}


class UnknownConnection(ValueError):
    pass


def field(name: str) -> Field:
    f = CATALOG.get(name)
    if f is None:
        raise UnknownConnection(f'{name} is not a connection setting (services/connections.py CATALOG)')
    return f


# S111: settings of channels no built feature uses (Telegram: channels are plan S103). The names stay known so
# old code reads "not connected", but no business can list, set, read or be found by them.
RETIRED = frozenset({'TELEGRAM_BOT_TOKEN', 'TELEGRAM_OWNER_CHAT_ID', 'TELEGRAM_WEBHOOK_SECRET'})


# ------------------------------------------------------------------ reading

def _workspace() -> Optional[str]:
    from services.tenancy import current_workspace_id
    return current_workspace_id()


def _environment_source() -> bool:
    """Tests and offline scripts of the single-business era only (tests/workspace_helpers.py): the
    current workspace reads its connections from the process environment. Never set in production:
    production workspaces read their own settings and vault."""
    from services.tenancy import current_workspace
    ctx = current_workspace()
    return bool(ctx and ctx.environment_connections)


def connection(name: str, default: Optional[str] = None, workspace_id: Optional[str] = None, *,
               must_read: bool = False) -> Optional[str]:
    """The value of one connection setting for the active (or given) workspace, else the default. `must_read`: a setting
    that could not be read raises, for a caller that tells a person whether a key is there."""
    f = field(name)
    if name in RETIRED:
        return default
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


def has_connection(*names: str, workspace_id: Optional[str] = None) -> bool:
    """True when the workspace holds every named connection setting."""
    return all(connection(n, workspace_id=workspace_id) for n in names)


def holds_keys(*names: str, workspace_id: Optional[str] = None) -> bool:
    """True when the workspace holds every named setting, judged by key names only: a secret is never
    decrypted (capability lists are built on every prompt; they need to know a key exists, not its value)."""
    for name in names:
        field(name)
    if RETIRED & set(names):
        return False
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


def callback_setting(workspace_id: str, name: str) -> str:
    """A non-secret connection setting of one workspace, read by a callback while it verifies its
    caller (part of the routing lookup: the origins a site key may come from, for example)."""
    if field(name).secret:
        raise UnknownConnection(f'{name} is a secret')
    if _environment_source():
        return os.getenv(name, '') or ''
    from services.supabase_client import lookup_client
    rows = (lookup_client('connections').table('workspace_settings').select('connections')
            .eq('user_id', str(workspace_id)).limit(1).execute().data or [])
    return str(((rows[0].get('connections') or {}) if rows else {}).get(name) or '')


def require_connected(*names: str, status: int = 404, any_of: bool = False):
    """Router dependency: the active workspace must hold these connections (any_of: at least one of
    them), else 404 (as if the accounts did not exist). Public routes of the router (login redirects)
    pass: they act on no business."""
    async def dependency(request: HTTPConnection):
        from fastapi import HTTPException
        from services.auth import route_rule
        route = request.scope.get('route')
        method = 'WS' if request.scope.get('type') == 'websocket' else request.scope.get('method', 'GET')
        if route is not None and route_rule(method, getattr(route, 'path', '')).get('kind') == 'public':
            return
        ok = any(connection(n) for n in names) if any_of else has_connection(*names)
        if not ok:
            raise HTTPException(status_code=status, detail='This business has no connected accounts here yet')
    dependency.__name__ = 'require_' + '_'.join(n.lower() for n in names)
    return dependency


# ------------------------------------------------------------------ callbacks: which workspace is calling

def workspace_for_secret(name: str, presented: str) -> Optional[str]:
    """The one workspace whose stored secret `name` equals the presented value (None if none or more
    than one). Trusted scope only (a callback, before it reads or writes anything)."""
    if not field(name).lookup:
        raise UnknownConnection(f'{name} is not looked up by callbacks')
    if name in RETIRED:
        return None
    if _environment_source():
        expected = os.getenv(name, '')
        import hmac
        return _workspace() if expected and presented and hmac.compare_digest(expected.encode(), presented.encode()) else None
    from services import vault
    try:
        return vault.workspace_for(name, presented)
    except Exception as exc:  # noqa: BLE001 - fail closed
        logger.warning('callback lookup failed: %s', type(exc).__name__)
        return None


def workspace_for_setting(name: str, value: str) -> Optional[str]:
    """The one workspace whose non-secret connection setting equals value (an account id)."""
    if field(name).secret:
        raise UnknownConnection(f'{name} is a secret; use workspace_for_secret')
    if not value:
        return None
    if _environment_source():
        return _workspace() if os.getenv(name, '') == value else None
    from services.supabase_client import lookup_client
    try:
        rows = (lookup_client('connections').table('workspace_settings').select('user_id')
                .eq(f'connections->>{name}', value).limit(2).execute().data or [])
    except Exception as exc:  # noqa: BLE001
        logger.warning('callback setting lookup failed: %s', type(exc).__name__)
        return None
    return str(rows[0]['user_id']) if len(rows) == 1 else None


def workspace_for_address(address: str) -> Optional[str]:
    """The one workspace whose mailbox (GMAIL_FROM) or INBOUND_ADDRESSES holds this address."""
    addr = str(address or '').strip().lower()
    if '<' in addr and addr.endswith('>'):
        addr = addr[addr.rindex('<') + 1:-1].strip()
    if '@' not in addr:
        return None
    if _environment_source():
        own = {a.strip().lower() for a in [os.getenv('GMAIL_FROM', '')] + os.getenv('INBOUND_ADDRESSES', '').split(',') if a.strip()}
        return _workspace() if addr in own else None
    from services.supabase_client import lookup_client
    try:
        rows = (lookup_client('connections').table('workspace_settings').select('user_id,connections')
                .or_('connections->>GMAIL_FROM.not.is.null,connections->>INBOUND_ADDRESSES.not.is.null')
                .execute().data or [])
    except Exception as exc:  # noqa: BLE001
        logger.warning('inbound address lookup failed: %s', type(exc).__name__)
        return None
    hits = set()
    for r in rows:
        c = r.get('connections') or {}
        own = {a.strip().lower() for a in [c.get('GMAIL_FROM') or ''] + str(c.get('INBOUND_ADDRESSES') or '').split(',') if a.strip()}
        if addr in own:
            hits.add(str(r['user_id']))
    return hits.pop() if len(hits) == 1 else None


def workspaces_with(name: str) -> list[str]:
    """Every workspace that holds a connection setting (job worker and admin routes: who to poll)."""
    from services.supabase_client import get_supabase as _db   # the job's trusted client
    if name in RETIRED:
        return []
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
        if name in RETIRED and str(value or '').strip():
            raise UnknownConnection(f'{name} is not a connection setting Kalmex uses')
        text = '' if value is None else str(value).strip()
        if f.secret:
            if text:
                vault.put(name, text, ws, person_id, lookup=f.lookup)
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
    Never a key's value; non-secret values are shown (they are addresses and account ids)."""
    from services import vault, workspace_settings
    ws = workspace_id or _workspace()
    settings = None if keys_only else workspace_settings.load(ws)
    keys = {}
    try:
        # names, hints and status come from the database: shown even when this server cannot open them
        names = [name for name, f in CATALOG.items() if f.secret and name not in RETIRED]
        keys = {k['name']: k for k in (vault.listing(ws, names, client=client) if client is not None else vault.listing(ws, names))}
    except Exception as exc:  # noqa: BLE001
        if client is not None:
            raise
        logger.warning('vault listing unavailable: %s', type(exc).__name__)
    out = []
    for name, f in CATALOG.items():
        if name in RETIRED or (keys_only and not f.secret):
            continue
        item = {'name': name, 'group': f.group, 'secret': f.secret, 'hint': f.hint}
        if f.secret:
            k = keys.get(name)
            item.update(set=bool(k), status=(k or {}).get('status'), value_hint=(k or {}).get('hint') or '',
                        updated_at=(k or {}).get('updated_at'))
        else:
            value = settings.connections.get(name)
            item.update(set=bool(value), value=value or '')
        out.append(item)
    return out


# ------------------------------------------------------------------ the one-time import

def import_from_environment(workspace_id: str, preset: Optional[str] = None) -> dict:
    """Copy the connection settings of the single-business era from the server environment into one
    workspace (secrets encrypted into its vault), once, by an operator (POST /admin/connections/import).
    Also fills the workspace's settings from a preset of the defaults table when it has none yet
    (time zone, currency, language) and its report recipients from LEADS_DIGEST_TO. A setting or key
    the workspace already holds is kept, never overwritten ("kept"). Returns the NAMES imported and
    kept, never a value. Afterwards remove these values from the server environment."""
    from services import locale_defaults, workspace_settings
    from services.tenancy import workspace_context
    found = {name: os.getenv(name) for name in CATALOG if os.getenv(name) and name not in RETIRED | OF_THE_SERVER}
    with workspace_context(workspace_id):
        held = {item['name'] for item in listing(workspace_id) if item.get('set')}
        kept = sorted(n for n in found if n in held)
        new = {n: v for n, v in found.items() if n not in held}
        if new:
            set_values(new, workspace_id)
        current = workspace_settings.load(workspace_id, force=True)
        changes: dict = {}
        era = locale_defaults.SINGLE_BUSINESS_ERA
        chosen = preset or era['preset']
        if not current.saved or not current.timezone or current.timezone == locale_defaults.DEFAULTS['timezone']:
            changes['preset'] = chosen
            if chosen == era['preset'] and era.get('report_currency'):
                changes['report_currency'] = era['report_currency']
        digest = os.getenv('LEADS_DIGEST_TO')
        if digest and not current.report_recipients:
            changes['report_recipients'] = digest
        if changes:
            workspace_settings.update(workspace_id, changes)
    return {'imported': sorted(new), 'kept': kept, 'settings': sorted(k for k in changes if k != 'preset')
            + (['timezone', 'currency', 'language'] if 'preset' in changes else []),
            'remove_from_environment': sorted(found) + (['LEADS_DIGEST_TO'] if digest else [])}


# ------------------------------------------------------------------ groups and per-workspace caches

# What "this business has its X connected" means, for the checks that used to ask whether the
# workspace held the environment connections.
GROUPS: dict[str, tuple[str, ...]] = {
    'instagram': ('INSTAGRAM_ACCESS_TOKEN', 'INSTAGRAM_ACCOUNT_ID'),
    'facebook': ('INSTAGRAM_ACCESS_TOKEN', 'FACEBOOK_PAGE_ID'),
    'meta': ('INSTAGRAM_ACCESS_TOKEN',),
    'meta_ads': ('META_ADS_TOKEN', 'META_AD_ACCOUNT_ID'),
    'linkedin': ('LINKEDIN_ACCESS_TOKEN',),
    'gmail': ('GMAIL_FROM',),
    'drive': ('GDRIVE_REFRESH_TOKEN',),
    'telegram': ('TELEGRAM_BOT_TOKEN',),          # the owner's chat is pinned here or paired with /start
    'phone': ('TWILIO_ACCOUNT_SID', 'TWILIO_AUTH_TOKEN'),
    'github': ('GITHUB_TOKEN',),
    'website': ('SITE_COLLECT_KEY', 'SITE_ORIGINS'),
    'signature': ('SIGNATURE_NAME',),
    'private_accounts': ('GDRIVE_REFRESH_TOKEN',),
}
ANY_OF = {'private_accounts'}


def holds(group: str, workspace_id: Optional[str] = None) -> bool:
    """True when the current workspace has this group of connections (and, when workspace_id is given,
    it is the current workspace: code acting for one business never answers for another)."""
    current = _workspace()
    if not current or (workspace_id is not None and str(workspace_id) != current):
        return False
    names = GROUPS.get(group)
    if names is None:
        raise UnknownConnection(f'{group} is not a connection group')
    if _environment_source():
        return True        # tests and offline scripts: the environment is this workspace's (as before)
    if group == 'github':
        return bool(connection('GITHUB_TOKEN') or connection('GH_TOKEN'))
    if group in ANY_OF:
        return any(connection(n) for n in names)
    return has_connection(*names)


class WorkspaceDict(dict):
    """A module-level cache of connection data (tokens, probe results, account names) that keeps one
    dict per workspace: code reads and writes it like the old module dict, and each business only
    ever sees its own entries. Outside any workspace it is an empty scratch dict."""

    def __init__(self, name: str, initial: Optional[dict] = None):
        super().__init__()
        self._name = name
        self._initial = dict(initial or {})
        self._by: dict[str, dict] = {}

    def _d(self) -> dict:
        import copy
        ws = _workspace() or ''
        d = self._by.get(ws)
        if d is None:
            d = self._by[ws] = copy.deepcopy(self._initial)
        return d

    def __getitem__(self, k): return self._d()[k]
    def __setitem__(self, k, v): self._d()[k] = v
    def __delitem__(self, k): del self._d()[k]
    def __contains__(self, k): return k in self._d()
    def __iter__(self): return iter(self._d())
    def __len__(self): return len(self._d())
    def __bool__(self): return bool(self._d())
    def __repr__(self): return f'<WorkspaceDict {self._name}>'
    def get(self, k, default=None): return self._d().get(k, default)
    def setdefault(self, k, default=None): return self._d().setdefault(k, default)
    def pop(self, k, *default): return self._d().pop(k, *default)
    def update(self, *a, **kw): return self._d().update(*a, **kw)
    def keys(self): return self._d().keys()
    def values(self): return self._d().values()
    def items(self): return self._d().items()
    def clear(self): return self._d().clear()
    def copy(self): return dict(self._d())

    def clear_all(self):
        self._by.clear()
