"""Per-workspace settings: time zone, currency, language, business basics, report
recipients and the non-secret parts of connections. Personal preferences of one person (language,
sounds, layout) live in person_preferences (services/preferences.py), keys and tokens in the vault
(services/vault.py).

    from services.workspace_settings import current
    s = current()               # the ACTIVE workspace's settings (a Settings), defaults filled in
    s.timezone, s.currency, s.report_currency, s.language, s.country, s.week_start
    s.business['legal_name'], s.report_recipients, s.connections

Format dates and money through services/locale_format.py, never by hand.

Reading: inside a request with the person's own token (the row rules let every member read the
active workspace's settings), in a job with the job's trusted scope. Values are cached per process
for CACHE_SECONDS; a change made through this module clears the cache at once in this process.
Writing (`update`): owners and admins only - the route checks the role, and the database row rules
refuse a member's write on their own (workspace_settings: insert and update need the admin role).
"""
from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Optional

from services import phones, addresses, locale_defaults as defaults

logger = logging.getLogger(__name__)

CACHE_SECONDS = 30.0
TABLE = 'workspace_settings'

# Business basics an owner or admin fills in once (the assistant and the e-mails use them).
BUSINESS_FIELDS = {
    'legal_name': 120, 'about': 2000, 'industry': 120, 'address': 300, 'city': 120, 'phone': 40,
    'email': 320, 'website': 300, 'tax_id': 40, 'team_size': 20,
}
# basics chosen from a list, never typed (the owner's design rule): the stored key is one of these
BUSINESS_CHOICES = {'team_size': ('just_me', '2_5', '6_20', '21_50', 'over_50')}
WEEK_STARTS = defaults.WEEK_STARTS
EMAIL = re.compile(r'^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,63}$')
MAX_RECIPIENTS = 10


@dataclass(frozen=True)
class Settings:
    workspace_id: Optional[str] = None
    timezone: str = defaults.DEFAULTS['timezone']
    currency: str = defaults.DEFAULTS['currency']
    report_currency: Optional[str] = defaults.DEFAULTS['report_currency']
    language: str = defaults.DEFAULTS['language']
    country: Optional[str] = defaults.DEFAULTS['country']
    week_start: str = defaults.DEFAULTS['week_start']
    week_start_manual: bool = False
    region_city: dict | None = None
    business: dict = field(default_factory=dict)
    address: dict = field(default_factory=dict)      # services/addresses.py: street, unit, city, region, postal_code, country
    connections: dict = field(default_factory=dict)
    report_recipients: tuple = ()
    updated_at: Optional[str] = None
    saved: bool = False                 # False: no row yet, every value is a default

    def public(self) -> dict:
        """What the settings screen and GET /workspace/settings show (no secrets live here)."""
        return {
            'timezone': self.timezone, 'currency': self.currency,
            'report_currency': self.report_currency or self.currency, 'language': self.language,
            'country': defaults.location_country(self.country), 'week_start': self.week_start,
            'week_start_manual': self.week_start_manual,
            'region_city': self.region_city,
            'business': dict(self.business),
            'address': dict(self.address),
            'report_recipients': list(self.report_recipients), 'updated_at': self.updated_at,
            'saved': self.saved,
        }

    @property
    def city(self) -> str:
        """The business's city: from its address, else from the one city field of before."""
        return (self.address.get('city') or self.business.get('city') or '').strip()

    @property
    def local_place(self) -> tuple[str, str | None]:
        return (self.region_city or {}).get('name', ''), defaults.location_country(self.country)



DEFAULT = Settings()

_cache: dict[str, tuple[float, Settings]] = {}
_lock = threading.Lock()
# tests and offline tools pin settings for a workspace id here (never set by production code)
_pinned: dict[str, Settings] = {}


@lru_cache(maxsize=1)
def zones() -> frozenset:
    import zoneinfo
    try:
        return frozenset(zoneinfo.available_timezones())
    except Exception:  # noqa: BLE001 - no time zone database: only UTC is safe
        return frozenset({'UTC'})


def valid_zone(name) -> bool:
    return isinstance(name, str) and (name == 'UTC' or name in zones())


def valid_currency(code) -> bool:
    return isinstance(code, str) and bool(re.fullmatch(r'[A-Z]{3}', code))


def from_row(workspace_id: Optional[str], row: Optional[dict]) -> Settings:
    if not row:
        return replace(DEFAULT, workspace_id=workspace_id)
    tz = row.get('timezone')
    cur = (row.get('currency') or '').upper()
    rep = (row.get('report_currency') or '').upper() or None
    language = (row.get('language') or '').lower()
    business = row.get('business') if isinstance(row.get('business'), dict) else {}
    conns = row.get('connections') if isinstance(row.get('connections'), dict) else {}
    country = defaults.location_country(row.get('country'))
    business_clean = {k: v for k, v in business.items() if k in BUSINESS_FIELDS and isinstance(v, str)}
    # a business saved before the structured address: its one line is the street (nothing is lost)
    stored_address = row.get('address')
    address = addresses.read(stored_address)
    if isinstance(stored_address, dict) and stored_address.get('country') and not address.get('country'):
        # Do not print a retired country from the legacy, preformatted copy of a structured address.
        business_clean.pop('address', None)
        if address:
            business_clean['address'] = addresses.one_line(address)[:BUSINESS_FIELDS['address']]
    if not address:
        address = addresses.from_legacy(business_clean, country)
    recipients = tuple(r for r in (row.get('report_recipients') or []) if isinstance(r, str) and EMAIL.match(r))
    return Settings(
        workspace_id=workspace_id,
        timezone=tz if valid_zone(tz) else DEFAULT.timezone,
        currency=cur if valid_currency(cur) else DEFAULT.currency,
        report_currency=rep if valid_currency(rep) else None,
        language=language if language in defaults.LANGUAGES else DEFAULT.language,
        country=country,
        week_start=row.get('week_start') if row.get('week_start') in WEEK_STARTS else DEFAULT.week_start,
        week_start_manual=_manual_week(row),
        region_city=_read_city(row.get('region_city'), country),
        business=business_clean,
        address=address,
        connections={k: v for k, v in conns.items() if isinstance(k, str) and isinstance(v, str)},
        report_recipients=recipients,
        updated_at=str(row.get('updated_at')) if row.get('updated_at') else None,
        saved=True,
    )


def _read(workspace_id: str) -> Optional[dict]:
    from services.supabase_client import get_supabase
    rows = (get_supabase().table(TABLE).select('*').eq('user_id', workspace_id).limit(1).execute().data or [])
    return rows[0] if rows else None


def fresh(workspace_id: Optional[str]) -> bool:
    if not workspace_id:
        return True
    if str(workspace_id) in _pinned:
        return True
    hit = _cache.get(str(workspace_id))
    return bool(hit) and time.monotonic() - hit[0] < CACHE_SECONDS


def load(workspace_id: Optional[str], *, force: bool = False) -> Settings:
    """The settings of one workspace (blocking on a cache miss). Never raises: on a read failure the
    last known settings are used, else the defaults table (and the failure is logged)."""
    if not workspace_id:
        return DEFAULT
    ws = str(workspace_id)
    if ws in _pinned:
        return _pinned[ws]
    hit = _cache.get(ws)
    if hit and not force and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    try:
        settings = from_row(ws, _read(ws))
    except Exception as exc:  # noqa: BLE001 - formatting must keep working while the database blips
        if hit:
            logger.warning('workspace settings could not be refreshed, keeping the last ones: %s', type(exc).__name__)
            return hit[1]
        logger.warning('workspace settings unavailable, using the defaults: %s', type(exc).__name__)
        return replace(DEFAULT, workspace_id=ws)
    if _shared_view(ws):
        with _lock:
            _cache[ws] = (time.monotonic(), settings)
    return settings


def load_many(workspace_ids) -> int:
    """Background work only (blocking): the settings of many businesses in one read for every 100, into the same cache
    `load` uses, so a loop over all businesses asks the database once and not once for each (14 Dec: 188 reads a minute
    with nobody on the site). A failed read changes nothing: `load` then does as before. Returns how many were read."""
    from services.supabase_client import get_supabase
    wanted = [ws for ws in dict.fromkeys(str(w) for w in workspace_ids if w) if ws not in _pinned and not fresh(ws)]
    for start in range(0, len(wanted), 100):
        part = wanted[start:start + 100]
        rows = get_supabase().table(TABLE).select('*').in_('user_id', part).execute().data or []
        by_id = {str(r['user_id']): r for r in rows}
        for ws in part:
            settings = from_row(ws, by_id.get(ws))
            if _shared_view(ws):
                with _lock:
                    _cache[ws] = (time.monotonic(), settings)
    return len(wanted)


def _shared_view(workspace_id: str) -> bool:
    """Whether this read saw the business as its members do, so its answer may stand for every request of
    the process. The row rules hide the row from a session the database keeps out of the business for now
    (an owner or admin before their second step) and from a request that names another business; such a
    read comes back as "nothing saved", which must not be cached as the business's settings."""
    from services.auth import principal, two_step_problem
    from services.supabase_client import current_scope, in_request
    who = principal()
    if who is None:     # a job or a trusted server call sees the row; a public route's anonymous key does not
        return not in_request() or current_scope() is not None
    if str(who.workspace_id or '') != str(workspace_id):
        return False
    return two_step_problem(who) is None


def current() -> Settings:
    """The active workspace's settings (request or job); outside any workspace: the defaults."""
    from services.tenancy import current_workspace_id
    return load(current_workspace_id())


def forget(workspace_id: Optional[str] = None):
    with _lock:
        if workspace_id is None:
            _cache.clear()
        else:
            _cache.pop(str(workspace_id), None)


def pin(workspace_id: str, settings: Optional[Settings] = None, **values):
    """Tests and offline tools: fix the settings of one workspace id in this process."""
    base = settings or replace(DEFAULT, workspace_id=str(workspace_id), saved=True)
    _pinned[str(workspace_id)] = replace(base, workspace_id=str(workspace_id), **values)
    return _pinned[str(workspace_id)]


def pinned(workspace_id: Optional[str]) -> Optional[Settings]:
    """The settings a test or an offline tool pinned for this workspace id (None: not pinned)."""
    return _pinned.get(str(workspace_id)) if workspace_id else None


def unpin(workspace_id: Optional[str] = None):
    if workspace_id is None:
        _pinned.clear()
    else:
        _pinned.pop(str(workspace_id), None)


async def warm(workspace_id: Optional[str]):
    """Load the settings into the cache off the event loop (the auth gate and the job loops call
    this, so formatting inside a route never waits on the database)."""
    if workspace_id and not fresh(workspace_id):
        import asyncio
        await asyncio.to_thread(load, workspace_id)


# ------------------------------------------------------------------ changing settings

class SettingsError(ValueError):
    pass


class SettingsConflict(SettingsError):
    """The compare-and-swap lost to another editor."""


class BusinessFieldError(SettingsError):
    def __init__(self, field, reason):
        self.detail = {'field': field, 'reason': reason, 'limit': BUSINESS_FIELDS[field]}
        super().__init__(f'business.{field}: {reason}')


def clean_changes(changes: dict) -> dict:
    """The validated columns to write from a settings form; raises SettingsError naming the field."""
    out: dict = {}
    if not isinstance(changes, dict):
        raise SettingsError('settings must be an object')
    if 'timezone' in changes:
        tz = changes['timezone']
        if not valid_zone(tz):
            raise SettingsError('timezone: choose a time zone from the list (for example America/New_York)')
        out['timezone'] = tz
    for key in ('currency', 'report_currency'):
        if key in changes:
            value = (changes[key] or '').upper() or None
            if value is None and key == 'report_currency':
                out[key] = None
                continue
            if not valid_currency(value):
                raise SettingsError(f'{key}: use a three-letter currency code (for example USD)')
            out[key] = value
    if 'language' in changes:
        language = str(changes['language'] or '').lower()
        if language not in defaults.LANGUAGES:
            raise SettingsError(f'language: one of {", ".join(defaults.LANGUAGES)}')
        out['language'] = language
    if 'country' in changes:
        country = (changes['country'] or '').upper() or None
        if country is not None and defaults.location_country(country) is None:
            raise SettingsError('country: choose a country from the list')
        out['country'] = country
    if 'region_city' in changes:
        out['region_city'] = clean_city(changes['region_city'])
    if 'week_start' in changes:
        if changes['week_start'] not in WEEK_STARTS:
            raise SettingsError(f'week_start: one of {", ".join(WEEK_STARTS)}')
        out['week_start'] = changes['week_start']
    if 'business' in changes:
        business = changes['business'] or {}
        if not isinstance(business, dict):
            raise SettingsError('business: an object of text fields')
        clean = {}
        for key, value in business.items():
            if key not in BUSINESS_FIELDS:
                raise SettingsError(f'business.{key}: not a business field')
            text = '' if value is None else str(value).strip()
            if len(text) > BUSINESS_FIELDS[key]:
                raise BusinessFieldError(key, 'long')
            if text:
                clean[key] = text
        for key, allowed in BUSINESS_CHOICES.items():
            if clean.get(key) and clean[key] not in allowed:
                raise SettingsError(f'business.{key}: one of {", ".join(allowed)}')
        if clean.get('email') and not EMAIL.match(clean['email']):
            raise BusinessFieldError('email', 'form')
        out['business'] = clean
    if 'address' in changes:
        try:
            out['address'] = addresses.clean(changes['address']) or None
        except addresses.AddressError as exc:
            raise SettingsError(str(exc)) from None
    if 'report_recipients' in changes:
        raw = changes['report_recipients'] or []
        if isinstance(raw, str):
            raw = [x for x in re.split(r'[\s,;]+', raw) if x]
        recipients = []
        for item in raw:
            address = str(item).strip().lower()
            if not EMAIL.match(address):
                raise SettingsError(f'report_recipients: {address[:80]!r} is not an e-mail address')
            if address not in recipients:
                recipients.append(address)
        if len(recipients) > MAX_RECIPIENTS:
            raise SettingsError(f'report_recipients: at most {MAX_RECIPIENTS} addresses')
        out['report_recipients'] = recipients
    if 'preset' in changes and changes['preset']:
        preset = defaults.preset(changes['preset'])
        if not preset:
            raise SettingsError('preset: unknown')
        for key in ('timezone', 'currency', 'language', 'country'):
            out.setdefault(key, preset.get(key))
    return out


STARTING = ('timezone', 'currency', 'language', 'country', 'week_start')


def known_countries() -> frozenset[str]:
    return defaults.COUNTRY_CODES


def starting_settings(suggested: dict) -> tuple[dict, list]:
    """Validated starting columns and skipped suggestions. The country's calendar is authoritative."""
    columns: dict = {}
    skipped: list = []
    for key in STARTING:
        value = suggested.get(key)
        if value in (None, '') or key == 'week_start':
            continue
        try:
            cleaned = clean_changes({key: value})
        except SettingsError:
            skipped.append(key)
            continue
        if key == 'currency' and cleaned[key] not in defaults.KNOWN_CURRENCIES:
            skipped.append(key)
            continue
        columns.update(cleaned)
    week = defaults.week_start(columns.get('country'))
    if columns.get('country'):
        columns['week_start'] = week
    if suggested.get('week_start') not in (None, '', week):
        skipped.append('week_start')
    return columns, sorted(skipped)


def _manual_week(row: dict) -> bool:
    return row.get('week_start_manual') is True


def clean_city(value) -> dict | None:
    if value is None:
        return None
    if not isinstance(value, dict) or not isinstance(value.get('name'), str):
        raise SettingsError('region_city: choose a city from the list')
    name = ' '.join(value['name'].split())
    country = defaults.location_country(value.get('country'))
    tz = value.get('timezone')
    city_id = value.get('id')
    if not name or len(name) > 120 or not country or not valid_zone(tz) or type(city_id) is not int or city_id <= 0:
        raise SettingsError('region_city: choose a city from the list')
    if not defaults.zone_belongs_to_country(tz, country):
        raise SettingsError('region_city: the time zone must belong to the city country')
    city = {'name': name, 'country': country, 'timezone': tz, 'id': city_id}
    area = value.get('area')
    if isinstance(area, str) and area.strip():
        city['area'] = area.strip()[:120]
    return city


def _read_city(value, country) -> dict | None:
    try:
        city = clean_city(value)
    except SettingsError:
        return None
    return city if city and city['country'] == country else None


def region_changes(columns: dict, row: dict) -> dict:
    columns = dict(columns)
    city = columns.get('region_city')
    if city:
        columns.update(country=city['country'], timezone=city['timezone'])
    if ('country' in columns and columns['country'] != row.get('country')
            and row.get('region_city') and 'region_city' not in columns):
        columns['region_city'] = None
    if 'week_start' in columns:
        return {**columns, 'week_start_manual': True}
    if ('country' in columns or 'timezone' in columns) and not _manual_week(row):
        country = defaults.location_country(columns.get('country', row.get('country')))
        return {**columns, 'week_start': defaults.week_start(country), 'week_start_manual': False}
    return columns


def save(workspace_id: str, columns: dict, person_id: Optional[str] = None) -> Settings:
    """Write validated columns (blocking). With the person's token the database refuses members."""
    from datetime import datetime, timezone
    from services.supabase_client import get_supabase
    row = {**columns, 'user_id': str(workspace_id), 'updated_at': datetime.now(timezone.utc).isoformat()}
    if person_id:
        row['updated_by'] = str(person_id)
    forget(workspace_id)            # before the write too: no read that began before it is kept (business_context)
    get_supabase().table(TABLE).upsert(row, on_conflict='user_id', returning='minimal').execute()
    forget(workspace_id)
    return load(workspace_id, force=True)


def update(workspace_id: str, changes: dict, person_id: Optional[str] = None) -> Settings:
    columns = clean_changes(changes)
    phone = columns.get('business', {}).get('phone')
    if phone:
        country = columns.get('country')
        if not country and not phone.startswith('+'):
            country = load(workspace_id, force=True).country
        try:
            columns['business']['phone'] = phones.international(phone, country, BUSINESS_FIELDS['phone'])
        except phones.PhoneError as exc:
            raise BusinessFieldError('phone', str(exc)) from None
    if 'address' in columns:
        # the business basics keep the address as one formatted line for every place that prints it; the
        # city lives in the address now
        business = dict(columns['business'] if 'business' in columns else load(workspace_id, force=True).business)
        line = addresses.one_line(columns['address'] or {})
        business.pop('city', None)
        if line:
            business['address'] = line[:BUSINESS_FIELDS['address']]
        else:
            business.pop('address', None)
        columns['business'] = business
    if any(key in columns for key in ('country', 'timezone', 'region_city')):
        return _save_region(workspace_id, columns, person_id)
    return save(workspace_id, region_changes(columns, {}), person_id)


def _save_region(workspace_id: str, columns: dict, person_id: Optional[str]) -> Settings:
    """Apply the derived week only while its provenance still matches the row we read."""
    from datetime import datetime, timezone
    from services.supabase_client import get_supabase

    db = get_supabase()
    forget(workspace_id)            # before the write too: no read that began before it is kept (business_context)
    for _ in range(3):
        current = _read(workspace_id)
        changes = region_changes(columns, current or {})
        changes['updated_at'] = datetime.now(timezone.utc).isoformat()
        if person_id:
            changes['updated_by'] = str(person_id)
        if current is None:
            result = db.table(TABLE).upsert(
                {**changes, 'user_id': workspace_id}, on_conflict='user_id', ignore_duplicates=True).execute()
        else:
            query = db.table(TABLE).update(changes).eq('user_id', workspace_id)
            result = query.eq('updated_at', current['updated_at']).execute()
        if result.data:
            forget(workspace_id)
            return load(workspace_id, force=True)
    raise SettingsConflict('Location changed while saving. Try again.')


def save_connections(workspace_id: str, values: dict, person_id: Optional[str] = None) -> Settings:
    """Replace the non-secret connection settings (services/connections.py validates the names)."""
    current_row = load(workspace_id, force=True)
    merged = {**current_row.connections}
    for key, value in values.items():
        if value is None or value == '':
            merged.pop(key, None)
        else:
            merged[key] = str(value)
    return save(workspace_id, {'connections': merged}, person_id)


def options() -> dict:
    """What the settings screen offers (time zones and currencies come from the browser's own lists;
    these are the presets and the languages)."""
    return {
        'presets': [{'key': k, **v, 'week_start': defaults.week_start(v['country'])} for k, v in defaults.PRESETS.items()],
        'languages': [{'code': k, **{f: v[f] for f in ('name', 'native', 'dir', 'speech')}} for k, v in defaults.LANGUAGES.items()],
        'countries': sorted(known_countries()),
        'dialing_codes': phones.DIALING_CODES,
        'country_week_starts': {code: defaults.week_start(code) for code in sorted(defaults.COUNTRY_CODES)},
        'currencies': [{'code': code, 'sign': defaults.CURRENCIES.get(code, {}).get('sign'),
                        **defaults.CURRENCY_DISPLAY_FALLBACKS.get(code, {})}
                       for code in sorted(defaults.KNOWN_CURRENCIES)],
        'week_starts': list(WEEK_STARTS),
        'business_fields': dict(BUSINESS_FIELDS),
        'business_choices': {k: list(v) for k, v in BUSINESS_CHOICES.items()},
        'defaults': {k: v for k, v in defaults.DEFAULTS.items()},
    }
