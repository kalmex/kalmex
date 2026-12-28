"""The one date, time and money formatting helper of the backend.

Every time the backend shows, stamps or schedules a wall-clock time, and every money amount it shows,
goes through here, in the ACTIVE WORKSPACE's time zone, currency and language
(services/workspace_settings.py). Nothing else in the backend names a time zone or a currency
(tools/guards/locale_scan.py checks it; the only exception is the defaults table,
services/locale_defaults.py).

    from services import locale_format as lf

    lf.now()                         # aware datetime, now, in the workspace's zone
    lf.today()                       # the workspace's calendar day
    lf.to_local(dt)                  # any datetime (naive = UTC) in the workspace's zone
    lf.at_local(day, '09:00')        # 09:00 on that day in the workspace's zone, as an aware UTC
                                     #   datetime: correct on both sides of a clock change
    lf.stored_instant('2026-11-02T09:00')  # a wall-clock moment as the instant the database stores
    lf.fmt_datetime(dt)              # 'Mon 24 Oct 2026, 09:00' (Hebrew in a Hebrew workspace)
    lf.fmt_date(d), lf.fmt_time(dt), lf.fmt_weekday_time(dt)
    lf.zone_label()                  # 'New York time'
    lf.model_stamp()                 # the date line for a model prompt, local time, no zone or offset
    lf.currency(), lf.report_currency()
    lf.fmt_money(1234.5)             # '$1,234.50' in a US dollar workspace
    lf.fmt_money(350, 'EUR')         # an amount in its own currency, whatever the workspace's is
    lf.sign(), lf.money_word(2)      # '$', 'dollars'

All helpers take an explicit `settings=` (a workspace_settings.Settings) when the code works for a
workspace other than the current one, or outside any workspace (then the defaults table applies).
"""
from __future__ import annotations

from datetime import date, datetime, time as dtime, timedelta, timezone
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, localcontext
from functools import lru_cache
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from services import locale_defaults as defaults

UTC = timezone.utc

# month and weekday names and the 'New York time' phrase of each language: the defaults table
_MONTHS = {code: info['months'] for code, info in defaults.LANGUAGES.items()}
_WEEKDAYS = {code: info['weekdays'] for code, info in defaults.LANGUAGES.items()}
_TIME_WORD = {code: info['time_word'] for code, info in defaults.LANGUAGES.items()}


def _settings(settings=None):
    if settings is not None:
        return settings
    from services.workspace_settings import current
    return current()


@lru_cache(maxsize=256)
def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo('UTC')


def zone(settings=None) -> ZoneInfo:
    """The workspace's time zone."""
    return _zone(_settings(settings).timezone)


def zone_name(settings=None) -> str:
    return _settings(settings).timezone


def lang(settings=None, language: Optional[str] = None) -> str:
    code = (language or _settings(settings).language or 'en').lower().split('-')[0]
    return code if code in defaults.LANGUAGES else 'en'


# ------------------------------------------------------------------ time

def now(settings=None) -> datetime:
    return datetime.now(UTC).astimezone(zone(settings))


def today(settings=None) -> date:
    return now(settings).date()


def parse(value) -> Optional[datetime]:
    """An ISO string, a datetime or a date as an AWARE datetime (naive values are UTC)."""
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime.combine(value, dtime(0, 0))
    else:
        try:
            dt = datetime.fromisoformat(str(value).strip().replace('Z', '+00:00'))
        except ValueError:
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def to_local(value, settings=None) -> Optional[datetime]:
    dt = parse(value)
    return dt.astimezone(zone(settings)) if dt else None


def local_day(value, settings=None) -> Optional[date]:
    """The workspace's calendar day of an instant."""
    dt = to_local(value, settings)
    return dt.date() if dt else None


def at_local(day: date | str, hhmm: str | dtime = '09:00', settings=None) -> datetime:
    """The instant (aware, UTC) of a wall-clock time on a calendar day in the workspace's zone.

    Uses the zone's rules for THAT day, so 09:00 New York is 13:00 UTC in summer and 14:00 UTC in
    winter. A time that does not exist on a spring-forward day (02:30) moves forward by the gap; an
    ambiguous time on a fall-back day (01:30) is the first one."""
    if isinstance(day, str):
        day = date.fromisoformat(day[:10])
    if isinstance(hhmm, dtime):
        h, m = hhmm.hour, hhmm.minute
    else:
        parts = str(hhmm or '09:00').strip().split(':')
        h, m = int(parts[0]), int(parts[1]) if len(parts) > 1 else 0
    tz = zone(settings)
    local = datetime(day.year, day.month, day.day, h, m, tzinfo=tz)
    # a non-existent wall time comes back with an offset that does not round-trip: move it forward
    back = local.astimezone(UTC).astimezone(tz)
    if (back.hour, back.minute) != (h, m):
        local = (datetime(day.year, day.month, day.day, h, m) + timedelta(hours=1)).replace(tzinfo=tz)
    return local.astimezone(UTC)


def wall_clock(value, settings=None) -> Optional[datetime]:
    """The workspace's wall-clock digits of an instant as a NAIVE datetime (for code that compares
    local hours and minutes). Prefer aware datetimes everywhere else."""
    dt = to_local(value, settings)
    return dt.replace(tzinfo=None) if dt else None


def from_wall_clock(naive: datetime, settings=None) -> datetime:
    """A naive wall-clock datetime of the workspace's zone as an aware UTC instant (DST-correct)."""
    if naive.tzinfo is not None:
        return naive.astimezone(UTC)
    return at_local(naive.date(), dtime(naive.hour, naive.minute), settings) + timedelta(
        seconds=naive.second, microseconds=naive.microsecond)


def stored_instant(value, settings=None) -> Optional[str]:
    """A moment as the database stores it: an ISO instant in UTC ('2026-11-02T14:00:00+00:00').

    A value WITHOUT an offset is the workspace's wall clock, which is what the web app and the Telegram
    intake send ('2026-11-02T09:00:00' is 09:00 in the business's zone, by that day's rules); a value
    with an offset is already an instant. None and '' stay None; text that is no date comes back
    unchanged, so the database refuses it as before."""
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).strip().replace('Z', '+00:00'))
        except ValueError:
            return value
    if dt.tzinfo is None:
        dt = from_wall_clock(dt, settings)
    return dt.astimezone(UTC).isoformat(timespec='seconds')


def utc_offset(value=None, settings=None) -> str:
    dt = to_local(value, settings) if value is not None else now(settings)
    off = dt.utcoffset() or timedelta(0)
    total = int(off.total_seconds() // 60)
    sign = '+' if total >= 0 else '-'
    total = abs(total)
    return f'UTC{sign}{total // 60:02d}:{total % 60:02d}'


def zone_city(settings=None) -> str:
    name = zone_name(settings)
    if name in ('UTC', 'Etc/UTC'):
        return 'UTC'
    return name.split('/')[-1].replace('_', ' ')


def zone_label(settings=None, language: Optional[str] = None) -> str:
    """'New York time' (the zone's city); 'UTC' for the neutral default."""
    city = zone_city(settings)
    if city == 'UTC':
        return 'UTC'
    return _TIME_WORD[lang(settings, language)].format(city=city)


def _hm(dt: datetime) -> str:
    return f'{dt.hour:02d}:{dt.minute:02d}'


def fmt_time(value, settings=None) -> str:
    dt = to_local(value, settings)
    return _hm(dt) if dt else ''


def fmt_date(value, settings=None, language: Optional[str] = None, style: str = 'medium') -> str:
    """'24 Oct 2026' (medium), '24 October 2026' (long), '2026-10-24' (iso), 'Mon 24 Oct' (short)."""
    if isinstance(value, date) and not isinstance(value, datetime):
        d = value
    else:
        dt = to_local(value, settings)
        if not dt:
            return ''
        d = dt.date()
    code = lang(settings, language)
    if style == 'iso':
        return d.isoformat()
    month = _MONTHS[code][d.month - 1]
    weekday = _WEEKDAYS[code][d.weekday()]
    if code == 'en':
        if style == 'weekday':
            return f'{weekday} {d.day} {month[:3]}'
        if style == 'long':
            return f'{d.day} {month} {d.year}'
        if style == 'short':
            return f'{weekday[:3]} {d.day} {month[:3]}'
        if style == 'full':
            return f'{weekday}, {d.day} {month} {d.year}'
        return f'{d.day} {month[:3]} {d.year}'
    if style in ('short', 'weekday'):
        return f'{weekday} {d.day} ב{month}'
    if style == 'full':
        return f'{weekday}, {d.day} ב{month} {d.year}'
    return f'{d.day} ב{month} {d.year}'


def fmt_datetime(value, settings=None, language: Optional[str] = None, style: str = 'medium',
                 with_zone: bool = False) -> str:
    """'24 Oct 2026, 09:00' in the workspace's zone; with_zone is ignored for old callers."""
    dt = to_local(value, settings)
    if not dt:
        return ''
    text = f'{fmt_date(dt, settings, language, style)}, {_hm(dt)}'
    return text


def fmt_weekday_time(value, settings=None, language: Optional[str] = None) -> str:
    """'Monday 24 October at 09:00' (reminders, confirmations)."""
    dt = to_local(value, settings)
    if not dt:
        return ''
    code = lang(settings, language)
    if code == 'en':
        return f'{_WEEKDAYS["en"][dt.weekday()]} {dt.day} {_MONTHS["en"][dt.month - 1]} at {_hm(dt)}'
    return f'{_WEEKDAYS["he"][dt.weekday()]} {dt.day} ב{_MONTHS["he"][dt.month - 1]} בשעה {_hm(dt)}'


def model_stamp(settings=None, at=None) -> str:
    """The authoritative 'now' line for a model prompt: weekday, date and time on the business clock, always English
    month names so the model reads it the same way in every workspace. No zone name and no offset (owner, 9 Dec:
    Kalmex never talks about time zones): a value the model is never given is a value it cannot repeat; every time it
    writes is on this clock and code places it. `at`: the instant to stamp (the business context's clock), else now."""
    dt = to_local(at, settings) if at is not None else now(settings)
    return f'{_WEEKDAYS["en"][dt.weekday()]}, {dt.day} {_MONTHS["en"][dt.month - 1]} {dt.year}, {_hm(dt)}'


def iso_local(value, settings=None) -> str:
    """ISO 8601 with the workspace's offset ('2026-10-24T09:00:00-04:00')."""
    dt = to_local(value, settings)
    return dt.isoformat(timespec='seconds') if dt else ''


# ------------------------------------------------------------------ place

def where(prefix: str = ' in ', settings=None) -> str:
    """The operating city or its country, prefixed for a sentence."""
    s = _settings(settings)
    city, country = s.local_place
    place = city or (defaults.COUNTRIES.get(country, country) if country else '')
    return f'{prefix}{place}' if place else ''


def language_name(settings=None, language: Optional[str] = None) -> str:
    """The business's language in English words ('English', 'Hebrew'), for briefs and ad copy."""
    return defaults.LANGUAGES.get(lang(settings, language), {}).get('name', 'English')


def business_line(settings=None) -> str:
    """A short description of the business for prompts, from its settings: what it does and where."""
    s = _settings(settings)
    what = (s.business.get('about') or s.business.get('industry') or '').strip()
    return ((what[:200] if what else 'the business') + where(settings=s)).strip()


# ------------------------------------------------------------------ money

def currency(settings=None) -> str:
    """The business's own currency (prices, quotes, orders)."""
    return (_settings(settings).currency or defaults.DEFAULTS['currency']).upper()


def report_currency(settings=None) -> str:
    """The currency totals and dashboards are shown in (the business's currency unless an owner chose
    another one)."""
    s = _settings(settings)
    return (s.report_currency or s.currency or defaults.DEFAULTS['currency']).upper()


def sign(code: Optional[str] = None, settings=None) -> str:
    return defaults.currency(code or currency(settings))['sign']


def decimals(code: Optional[str] = None, settings=None) -> int:
    return int(defaults.currency(code or currency(settings))['decimals'])


def money_word(count: float = 2, code: Optional[str] = None, settings=None, language: Optional[str] = None) -> str:
    """'dollars' / 'euro' ... for speech; the code itself when the language has no word for it."""
    c = (code or currency(settings)).upper()
    names = defaults.currency(c).get('names') or {}
    pair = names.get(lang(settings, language)) or names.get('en')
    if not pair:
        return c
    return pair[0] if abs(float(count or 0)) == 1 else pair[1]


def round_money(value, places: int = 2) -> Decimal:
    """THE rounding rule of every amount shown, the same on the server and in the web app (lib/format.js,
    Intl's default): the amount's shortest decimal form ('2.675', not the binary 2.67499...) rounded
    HALF AWAY FROM ZERO to the currency's decimals. 1234.5 JPY is 1,235, 2.5 is 3, -0.5 is -1;
    2.675 USD is 2.68. (Python's own format() rounds halves to even on the binary value: 2 and 1,234.)"""
    places = max(0, int(places))
    return Decimal(repr(float(value))).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def fmt_number(value: float, places: int = 0) -> str:
    places = max(0, int(places))
    return f'{round_money(value, places):,.{places}f}'


def fmt_money(amount, code: Optional[str] = None, settings=None, language: Optional[str] = None,
              places: Optional[int] = None, compact: bool = False) -> str:
    """One amount in a currency (the workspace's currency by default): '$1,234.50', in Hebrew
    '1,234.50 $'. places=None shows the currency's decimals, dropping '.00' when compact."""
    if amount is None or amount == '':
        return ''
    try:
        value = float(amount)
    except (TypeError, ValueError):
        return str(amount)
    c = (code or currency(settings)).upper()
    info = defaults.currency(c)
    p = info['decimals'] if places is None else places
    if compact and p and float(value).is_integer():
        p = 0
    number = fmt_number(abs(value), p)
    minus = '-' if value < 0 else ''
    s = info['sign']
    if lang(settings, language) == 'he':
        return f'{minus}{number} {s}'
    if len(s) > 1 and s.isalpha():
        return f'{minus}{s} {number}'
    return f'{minus}{s}{number}'


COST_CENT = Decimal('0.01')
COST_FLOOR = Decimal('0.0001')      # under this a cost is shown as "under $0.0001" (the words), never as its digits


def _decimal(amount) -> Decimal:
    """An amount as the Decimal of its shortest decimal form ('0.00415', never the binary 0.004149999...)."""
    return amount if isinstance(amount, Decimal) else Decimal(repr(float(amount)))


def fmt_cost(amount, code: str = 'USD', settings=None, language: Optional[str] = None, under=None) -> str:
    """THE cost of AI work as every screen shows it: the server twin of lib/format.js formatCost (S18 - FIGURES-F1,
    checks/design-figures-by-reference DESIGN.md 5.4). Zero, and from one cent up, whole cents (`fmt_money`, two
    places); under a cent two significant digits ($0.0041 for 0.00412, $0.005 for 0.005), never a row of zeros for
    work that cost something; under a hundredth of a cent `under(floor)` words it ("under $0.0001"), else
    "< $0.0001" as formatCost writes it with no words. Rounded half away from zero on the shortest decimal form (Intl's
    'halfExpand'). The parity test runs it over the 200 values the web app's own formatCost was run on."""
    if amount is None or amount == '':
        return ''
    try:
        d = _decimal(amount)
    except (TypeError, ValueError, ArithmeticError):
        return str(amount)
    a = abs(d)
    if a == 0 or a >= COST_CENT:
        return fmt_money(d, code, settings, language, places=2)
    if a < COST_FLOOR:
        floor = fmt_money(COST_FLOOR, code, settings, language, places=4)
        return under(floor) if under is not None else f'< {floor}'
    q = a.quantize(Decimal(1).scaleb(a.adjusted() - 1), rounding=ROUND_HALF_UP)
    return _placed(format(q.normalize(), 'f'), '-' if d < 0 else '', code, settings, language)


def fmt_ceiling(amount, code: str = 'USD', settings=None, language: Optional[str] = None) -> str:
    """An approval as every place shows it: the most work may spend, rounded UP to
    the currency's decimals on the shortest decimal form, never below the approval (0.823716 is $0.83): the server twin
    of the web app's `ceiling` format (shell/i18n/format.js, Intl's roundingMode 'ceil')."""
    if amount is None or amount == '':
        return ''
    try:
        d = _decimal(amount)
    except (TypeError, ValueError, ArithmeticError):
        return str(amount)
    places = defaults.currency(code.upper())['decimals']
    return fmt_money(d.quantize(Decimal(1).scaleb(-places), rounding=ROUND_CEILING), code, settings, language,
                     places=places)


def fmt_amount(amount, code: str = 'USD', settings=None, language: Optional[str] = None) -> str:
    """An amount at the precision its size needs (money figures round 3, CHECK-R3 M1): zero, and from one unit of the
    currency's smallest coin up, `fmt_money` (the currency's places, '.00' dropped when whole); under that coin two
    significant digits with no floor ($0.0001, $0.002, $0.000035), so a value that is not zero is never written as
    zero. Rounded half away from zero on the shortest decimal form, as `fmt_cost`."""
    if amount is None or amount == '':
        return ''
    try:
        d = _decimal(amount)
    except (TypeError, ValueError, ArithmeticError):
        return str(amount)
    a = abs(d)
    coin = Decimal(1).scaleb(-defaults.currency(code.upper())['decimals'])
    if a == 0 or a >= coin:
        return fmt_money(d, code, settings, language, compact=True)
    q = a.quantize(Decimal(1).scaleb(a.adjusted() - 1), rounding=ROUND_HALF_UP)
    return _placed(format(q.normalize(), 'f'), '-' if d < 0 else '', code, settings, language)


def fmt_rate(amount, code: Optional[str] = None, settings=None, language: Optional[str] = None) -> str:
    """A unit rate at currency precision or three significant digits, whichever keeps more detail."""
    if amount is None or amount == '':
        return ''
    try:
        d = _decimal(amount)
    except (TypeError, ValueError, ArithmeticError):
        return str(amount)
    if not d.is_finite():
        return str(amount)
    c = code or currency(settings)
    minimum = decimals(c, settings)
    a = abs(d)
    places = max(minimum, 2 - a.adjusted()) if a else minimum
    with localcontext() as ctx:
        ctx.prec = max(ctx.prec, a.adjusted() + places + 2)
        rounded = a.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    whole, _, fraction = format(rounded, ',f').partition('.')
    fraction = fraction.rstrip('0').ljust(minimum, '0')
    number = f'{whole}.{fraction}' if fraction else whole
    return _placed(number, '-' if d < 0 else '', c, settings, language)


MONEY_FORMATS = {
    'money': fmt_money,
    'cost': fmt_cost,
    'approval': fmt_ceiling,
    'worked': fmt_amount,
    'rate': fmt_rate,
}


def format_money(kind: str, amount, code=None, settings=None, language=None, **options) -> str:
    """Choose the presentation by what the amount represents."""
    return MONEY_FORMATS[kind](amount, code or currency(settings), settings, language, **options)


def _placed(number: str, minus: str, code: str, settings=None, language: Optional[str] = None) -> str:
    """A number written as money in `code`: the sign on the language's side (fmt_money's own rule)."""
    s = defaults.currency(code.upper())['sign']
    if lang(settings, language) == 'he':
        return f'{minus}{number} {s}'
    if len(s) > 1 and s.isalpha():
        return f'{minus}{s} {number}'
    return f'{minus}{s}{number}'


def fmt_month(value: date, settings=None, language: Optional[str] = None) -> str:
    """'November 2026': one month of a breakdown by month, in the language's month names."""
    return f'{_MONTHS[lang(settings, language)][value.month - 1]} {value.year}'


def fmt_report_money(amount, settings=None, **kw) -> str:
    return format_money('money', amount, report_currency(settings), settings, **kw)


def known_code(text: str) -> Optional[str]:
    """The currency a sign, code or word names ('€', 'US$', 'euros', 'usd'), or None."""
    t = str(text or '').strip()
    if not t:
        return None
    if t in defaults.SIGN_OWNER:
        return defaults.SIGN_OWNER[t]
    up = t.upper()
    for code, info in defaults.CURRENCIES.items():
        if up == code or up in (a.upper() for a in info.get('aliases', ())):
            return code
    return None


def currency_signs() -> str:
    """Every currency sign of the defaults table, for patterns that find amounts in text."""
    return ''.join(sorted({c['sign'] for c in defaults.CURRENCIES.values() if len(c['sign']) == 1}))


def currency_words() -> list[str]:
    """Every code and word people use for a currency, longest first (for patterns)."""
    words = set()
    for code, info in defaults.CURRENCIES.items():
        words.add(code)
        words.update(info.get('aliases', ()))
        for pair in (info.get('names') or {}).values():
            words.update(pair)
    return sorted(words, key=len, reverse=True)


# ------------------------------------------------------------------ the workspace's zone as a tzinfo

from datetime import tzinfo as _tzinfo  # noqa: E402


class WorkspaceZone(_tzinfo):
    """A tzinfo that is always the ACTIVE workspace's zone, decided at each use (not at import), for
    modules that keep a zone constant (`LOCAL = lf.WORKSPACE_ZONE`; dt.astimezone(LOCAL)). Offsets,
    names and clock changes are the real zone's (zoneinfo). Prefer lf.to_local() in new code."""

    def _real(self):
        return zone()

    def utcoffset(self, dt):
        return None if dt is None else self._real().utcoffset(dt.replace(tzinfo=None))

    def dst(self, dt):
        return None if dt is None else self._real().dst(dt.replace(tzinfo=None))

    def tzname(self, dt):
        return None if dt is None else self._real().tzname(dt.replace(tzinfo=None))

    def fromutc(self, dt):
        real = self._real()
        return real.fromutc(dt.replace(tzinfo=real)).replace(tzinfo=self)

    def __repr__(self):
        return 'WorkspaceZone()'


WORKSPACE_ZONE = WorkspaceZone()
