"""The defaults table: the ONE place in the backend that names regions, time zones and
currencies.

Every other module asks the active workspace (services/workspace_settings.py) and formats through
services/locale_format.py. The hard-code sweep (tools/guards/locale_scan.py) allows a time zone name
or a currency code or sign only here and in test files.

    from services.locale_defaults import DEFAULTS, PRESETS, CURRENCIES

DEFAULTS     what a new workspace starts with until an owner or admin chooses (UTC, US dollars,
             English): neutral on purpose, so no business silently inherits another country.
PRESETS      one-click starting points for the settings screen and for importing the single-business
             era's configuration (`POST /admin/connections/import` with a preset). A preset only
             fills the settings once; the workspace owns them afterwards.
CURRENCIES   per currency: its sign, how many decimals it shows, its spoken names, and other ways
             people write it (parsing "350 NIS" or "350 shekels" as an amount in that currency).
RATE_SOURCES the official representative-rate source to use for payments in a currency, when one
             exists (an authority's own rate beats a market feed for bookkeeping).
"""
from __future__ import annotations

from functools import lru_cache
from importlib.resources import files

DEFAULTS = {
    'timezone': 'UTC',
    'currency': 'USD',
    'report_currency': None,          # None = the same as currency
    'language': 'en',
    'country': None,
    'week_start': 'monday',
}

# Product-owned country choices, seeded from the previous settings service's ISO list.
# Extending this list is a product decision.
COUNTRY_CODES = frozenset((
    'AD', 'AE', 'AF', 'AG', 'AI', 'AL', 'AM', 'AO', 'AQ', 'AR', 'AS', 'AT', 'AU', 'AW', 'AX',
    'AZ', 'BA', 'BB', 'BD', 'BE', 'BF', 'BG', 'BH', 'BI', 'BJ', 'BL', 'BM', 'BN', 'BO', 'BQ',
    'BR', 'BS', 'BT', 'BV', 'BW', 'BY', 'BZ', 'CA', 'CC', 'CD', 'CF', 'CG', 'CH', 'CI', 'CK',
    'CL', 'CM', 'CN', 'CO', 'CR', 'CU', 'CV', 'CW', 'CX', 'CY', 'CZ', 'DE', 'DJ', 'DK', 'DM',
    'DO', 'DZ', 'EC', 'EE', 'EG', 'EH', 'ER', 'ES', 'ET', 'FI', 'FJ', 'FK', 'FM', 'FO', 'FR',
    'GA', 'GB', 'GD', 'GE', 'GF', 'GG', 'GH', 'GI', 'GL', 'GM', 'GN', 'GP', 'GQ', 'GR', 'GS',
    'GT', 'GU', 'GW', 'GY', 'HK', 'HM', 'HN', 'HR', 'HT', 'HU', 'ID', 'IE', 'IL', 'IM', 'IN',
    'IO', 'IQ', 'IR', 'IS', 'IT', 'JE', 'JM', 'JO', 'JP', 'KE', 'KG', 'KH', 'KI', 'KM', 'KN',
    'KP', 'KR', 'KW', 'KY', 'KZ', 'LA', 'LB', 'LC', 'LI', 'LK', 'LR', 'LS', 'LT', 'LU', 'LV',
    'LY', 'MA', 'MC', 'MD', 'ME', 'MF', 'MG', 'MH', 'MK', 'ML', 'MM', 'MN', 'MO', 'MP', 'MQ',
    'MR', 'MS', 'MT', 'MU', 'MV', 'MW', 'MX', 'MY', 'MZ', 'NA', 'NC', 'NE', 'NF', 'NG', 'NI',
    'NL', 'NO', 'NP', 'NR', 'NU', 'NZ', 'OM', 'PA', 'PE', 'PF', 'PG', 'PH', 'PK', 'PL', 'PM',
    'PN', 'PR', 'PT', 'PW', 'PY', 'QA', 'RE', 'RO', 'RS', 'RU', 'RW', 'SA', 'SB', 'SC', 'SD',
    'SE', 'SG', 'SH', 'SI', 'SJ', 'SK', 'SL', 'SM', 'SN', 'SO', 'SR', 'SS', 'ST', 'SV', 'SX',
    'SY', 'SZ', 'TC', 'TD', 'TF', 'TG', 'TH', 'TJ', 'TK', 'TL', 'TM', 'TN', 'TO', 'TR', 'TT',
    'TV', 'TW', 'TZ', 'UA', 'UG', 'UM', 'US', 'UY', 'UZ', 'VA', 'VC', 'VE', 'VG', 'VI', 'VN',
    'VU', 'WF', 'WS', 'YE', 'YT', 'ZA', 'ZM', 'ZW',
))

# CLDR 48.0 supplemental weekData.firstDay, read through Node 24.15.0 / ICU 78.2.
# Monday is the world default and applies to every unlisted territory.
FIRST_DAY = {
    **dict.fromkeys((
        'MV',
    ), 'friday'),
    **dict.fromkeys((
        'AF', 'BH', 'DJ', 'DZ', 'EG', 'IQ', 'IR', 'JO', 'KW', 'LY', 'OM', 'QA',
        'SD', 'SY',
    ), 'saturday'),
    **dict.fromkeys((
        'AG', 'AS', 'BD', 'BR', 'BS', 'BT', 'BW', 'BZ', 'CA', 'CO', 'DM', 'DO',
        'ET', 'GT', 'GU', 'HK', 'HN', 'ID', 'IL', 'IN', 'IS', 'JM', 'JP', 'KE',
        'KH', 'KR', 'LA', 'MH', 'MM', 'MO', 'MT', 'MX', 'MZ', 'NI', 'NP', 'PA',
        'PE', 'PH', 'PK', 'PR', 'PT', 'PY', 'SA', 'SG', 'SV', 'TH', 'TT', 'TW',
        'UM', 'US', 'VE', 'VI', 'WS', 'YE', 'ZA', 'ZW',
    ), 'sunday'),
}

WEEK_STARTS = ('monday', 'sunday', 'saturday', 'friday')


def location_country(value) -> str | None:
    code = str(value or '').strip().upper()
    return code if code in COUNTRY_CODES else None


def week_start(country: str | None) -> str:
    return FIRST_DAY.get(country, DEFAULTS['week_start'])


@lru_cache(maxsize=1)
def _country_zone_data() -> tuple[dict[str, set[str]], dict[str, str]]:
    zoneinfo = files('tzdata') / 'zoneinfo'
    links = {}
    for line in (zoneinfo / 'tzdata.zi').read_text(encoding='utf-8').splitlines():
        if line.startswith('L '):
            _, target, alias = line.split()
            links[alias] = target
    by_country: dict[str, set[str]] = {}
    for table in ('zone.tab', 'zone1970.tab'):
        for line in (zoneinfo / table).read_text(encoding='utf-8').splitlines():
            if not line or line.startswith('#'):
                continue
            countries, _, zone, *_ = line.split('\t')
            for country in countries.split(','):
                by_country.setdefault(country, set()).add(links.get(zone, zone))
    return by_country, links


def zone_belongs_to_country(zone: str, country: str) -> bool:
    by_country, links = _country_zone_data()
    return links.get(zone, zone) in by_country.get(country, ())


# Languages the interface and the formatting helpers speak, with their month and weekday names (Monday
# first) and the phrase for a city's time. Right to left is decided by the language.
LANGUAGES = {
    'en': {'name': 'English', 'native': 'English', 'dir': 'ltr', 'speech': 'en-US', 'time_word': '{city} time',
           'months': ('January', 'February', 'March', 'April', 'May', 'June')
                     + ('July', 'August', 'September', 'October', 'November', 'December'),
           'weekdays': ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday')},
    'he': {'name': 'Hebrew', 'native': 'עברית', 'dir': 'rtl', 'speech': 'he-IL', 'time_word': 'שעון {city}',
           'months': ('ינואר', 'פברואר', 'מרץ', 'אפריל', 'מאי', 'יוני')
                     + ('יולי', 'אוגוסט', 'ספטמבר', 'אוקטובר', 'נובמבר', 'דצמבר'),
           'weekdays': ('יום שני', 'יום שלישי', 'יום רביעי', 'יום חמישי', 'יום שישי', 'שבת', 'יום ראשון')},
}

PRESETS = {
    'IL': {'label': 'Israel', 'country': 'IL', 'timezone': 'Asia/Jerusalem', 'currency': 'ILS',
           'language': 'he'},
    'US-NY': {'label': 'United States (New York)', 'country': 'US', 'timezone': 'America/New_York',
              'currency': 'USD', 'language': 'en'},
    'US-LA': {'label': 'United States (Los Angeles)', 'country': 'US', 'timezone': 'America/Los_Angeles',
              'currency': 'USD', 'language': 'en'},
    'GB': {'label': 'United Kingdom', 'country': 'GB', 'timezone': 'Europe/London', 'currency': 'GBP',
           'language': 'en'},
    'DE': {'label': 'Germany', 'country': 'DE', 'timezone': 'Europe/Berlin', 'currency': 'EUR',
           'language': 'en'},
    'UTC': {'label': 'Neutral (UTC, US dollars)', 'country': None, 'timezone': 'UTC', 'currency': 'USD',
            'language': 'en'},
}

# The single-business era ran for one business with these settings (its owner counts money in
# dollars while customers pay in the local currency). Used only by the one-time import of the
# environment configuration (services/connections.import_from_environment), never as a default.
SINGLE_BUSINESS_ERA = {'preset': 'IL', 'report_currency': 'USD'}

CURRENCIES = {
    'USD': {'sign': '$', 'decimals': 2, 'names': {'en': ('dollar', 'dollars'), 'he': ('דולר', 'דולרים')},
            'aliases': ('US$', 'USD', 'DOLLAR', 'DOLLARS', 'דולר', 'דולרים')},
    'ILS': {'sign': '₪', 'decimals': 2, 'names': {'en': ('shekel', 'shekels'), 'he': ('שקל', 'שקלים')},
            'aliases': ('ILS', 'NIS', 'SHEKEL', 'SHEKELS', 'ש"ח', 'ש״ח', 'שקל', 'שקלים')},
    'EUR': {'sign': '€', 'decimals': 2, 'names': {'en': ('euro', 'euros'), 'he': ('אירו', 'אירו')},
            'aliases': ('EUR', 'EURO', 'EUROS', 'אירו')},
    'GBP': {'sign': '£', 'decimals': 2, 'names': {'en': ('pound', 'pounds'), 'he': ('ליש"ט', 'ליש"ט')},
            'aliases': ('GBP', 'POUND', 'POUNDS')},
    'CAD': {'sign': 'CA$', 'decimals': 2, 'names': {'en': ('Canadian dollar', 'Canadian dollars')},
            'aliases': ('CAD',)},
    'AUD': {'sign': 'A$', 'decimals': 2, 'names': {'en': ('Australian dollar', 'Australian dollars')},
            'aliases': ('AUD',)},
    'JPY': {'sign': '¥', 'decimals': 0, 'names': {'en': ('yen', 'yen')}, 'aliases': ('JPY', 'YEN')},
    'CHF': {'sign': 'CHF', 'decimals': 2, 'names': {'en': ('Swiss franc', 'Swiss francs')}, 'aliases': ('CHF',)},
}

CURRENCY_DISPLAY_FALLBACKS = {
    'SLE': {'name': 'Sierra Leonean Leone', 'sign': 'Le'},
    'XCG': {'name': 'Caribbean Guilder', 'sign': 'Cg'},
    'ZWG': {'name': 'Zimbabwe Gold', 'sign': 'ZiG'},
}


def money_tokens() -> tuple[list, list]:
    """(signs, words) of every currency of the table: its sign, its aliases and its names in every language, for code
    that must recognise an amount of money in a text (the agent's grounding check, the router's judge)."""
    signs, words = set(), set()
    for info in CURRENCIES.values():
        signs.add(info['sign'])
        words.update(a.lower() for a in info.get('aliases', ()))
        for pair in info.get('names', {}).values():
            words.update(w.lower() for w in pair)
    return sorted(signs, key=len, reverse=True), sorted(words, key=len, reverse=True)


# A sign that several currencies share ($) belongs to the first currency listed for it here.
SIGN_OWNER = {'$': 'USD', '₪': 'ILS', '€': 'EUR', '£': 'GBP', '¥': 'JPY'}

# Official representative rates for bookkeeping (payments converted on their own date).
RATE_SOURCES = {
    'ILS': {'name': 'Bank of Israel', 'kind': 'boi',
            'url': 'https://edge.boi.gov.il/FusionEdgeServer/sdmx/v2/data/dataflow/BOI.STATISTICS/EXR/1.0/RER_USD_ILS',
            'series': 'RER_USD_ILS'},
}
# Market feeds for display conversion between any two currencies (cached for half a day).
MARKET_FEEDS = (
    'https://open.er-api.com/v6/latest/{base}',
    'https://api.frankfurter.dev/v1/latest?base={base}',
)
# Plausible ranges of units per US dollar, so a broken feed cannot price a currency absurdly.
PLAUSIBLE_PER_USD = {'ILS': (2.0, 6.0), 'EUR': (0.5, 1.5), 'GBP': (0.4, 1.3), 'JPY': (50.0, 300.0),
                     'CAD': (0.9, 2.0), 'AUD': (1.0, 2.5), 'CHF': (0.5, 1.5)}
# Last-resort units per US dollar when every feed is down; always labelled as a fixed rate.
FALLBACK_PER_USD = {'USD': 1.0, 'ILS': 3.65, 'EUR': 0.93, 'GBP': 0.79, 'JPY': 150.0, 'CAD': 1.37,
                    'AUD': 1.52, 'CHF': 0.88}


# Country names for prompts and labels ("a bakery in the United States"); other codes are shown as is.
COUNTRIES = {
    'IL': 'Israel', 'US': 'the United States', 'GB': 'the United Kingdom', 'DE': 'Germany', 'FR': 'France',
    'CA': 'Canada', 'AU': 'Australia', 'NL': 'the Netherlands', 'ES': 'Spain', 'IT': 'Italy',
}


# The decimals of every currency whose amounts do not have two, as the browser's Intl (CLDR) writes them,
# so the server and the web app show the same number of decimals (and round the same way: one rule,
# locale_format.round_money). Listed from Intl.supportedValuesOf('currency') on Node 24.
CURRENCY_DECIMALS = {
    **dict.fromkeys(('AFN', 'ALL', 'BIF', 'CLP', 'COP', 'DJF', 'GNF', 'HUF', 'IDR', 'IQD', 'IRR', 'ISK', 'JPY',
                     'KMF', 'KPW', 'KRW', 'LAK', 'LBP', 'MGA', 'MMK', 'PKR', 'PYG', 'RWF', 'SLL', 'SOS', 'SYP',
                     'UGX', 'VND', 'VUV', 'XAF', 'XOF', 'XPF', 'YER'), 0),
    **dict.fromkeys(('BHD', 'JOD', 'KWD', 'LYD', 'OMR', 'TND'), 3),
}

# Every currency the browser's Intl knows (Intl.supportedValuesOf('currency') on Node 24): a starting setting
# outside this list is a code nobody can format, so a new business keeps the default instead (S14 -
# NEW-BUSINESS-SETTINGS).
KNOWN_CURRENCIES = frozenset((
    'AED', 'AFN', 'ALL', 'AMD', 'ANG', 'AOA', 'ARS', 'AUD', 'AWG', 'AZN', 'BAM', 'BBD', 'BDT', 'BGN', 'BHD', 'BIF',
    'BMD', 'BND', 'BOB', 'BRL', 'BSD', 'BTN', 'BWP', 'BYN', 'BZD', 'CAD', 'CDF', 'CHF', 'CLP', 'CNY', 'COP', 'CRC',
    'CUC', 'CUP', 'CVE', 'CZK', 'DJF', 'DKK', 'DOP', 'DZD', 'EGP', 'ERN', 'ETB', 'EUR', 'FJD', 'FKP', 'GBP', 'GEL',
    'GHS', 'GIP', 'GMD', 'GNF', 'GTQ', 'GYD', 'HKD', 'HNL', 'HRK', 'HTG', 'HUF', 'IDR', 'ILS', 'INR', 'IQD', 'IRR',
    'ISK', 'JMD', 'JOD', 'JPY', 'KES', 'KGS', 'KHR', 'KMF', 'KPW', 'KRW', 'KWD', 'KYD', 'KZT', 'LAK', 'LBP', 'LKR',
    'LRD', 'LSL', 'LYD', 'MAD', 'MDL', 'MGA', 'MKD', 'MMK', 'MNT', 'MOP', 'MRU', 'MUR', 'MVR', 'MWK', 'MXN', 'MYR',
    'MZN', 'NAD', 'NGN', 'NIO', 'NOK', 'NPR', 'NZD', 'OMR', 'PAB', 'PEN', 'PGK', 'PHP', 'PKR', 'PLN', 'PYG', 'QAR',
    'RON', 'RSD', 'RUB', 'RWF', 'SAR', 'SBD', 'SCR', 'SDG', 'SEK', 'SGD', 'SHP', 'SLE', 'SLL', 'SOS', 'SRD', 'SSP',
    'STN', 'SVC', 'SYP', 'SZL', 'THB', 'TJS', 'TMT', 'TND', 'TOP', 'TRY', 'TTD', 'TWD', 'TZS', 'UAH', 'UGX', 'USD',
    'UYU', 'UZS', 'VES', 'VND', 'VUV', 'WST', 'XAF', 'XCD', 'XCG', 'XDR', 'XOF', 'XPF', 'XSU', 'YER', 'ZAR', 'ZMW',
    'ZWG', 'ZWL',
))


def currency(code: str | None) -> dict:
    c = str(code or '').upper()
    return CURRENCIES.get(c, {'sign': c, 'decimals': CURRENCY_DECIMALS.get(c, 2), 'names': {}, 'aliases': (c,)})


def preset(name: str | None) -> dict | None:
    return PRESETS.get(str(name or ''))


# ------------------------------------------------------------------ money conversion (services/currency.py)
# An official source publishes units of its own currency per one unit of `per`, as a daily series (`url`,
# payments converted on their own date) and as one latest value (`latest_url`, today's display rate).
RATE_SOURCES['ILS'].setdefault('per', 'USD')
RATE_SOURCES['ILS'].setdefault('latest_url', 'https://www.boi.org.il/PublicApi/GetExchangeRate?key=USD')
# Market feeds with dates, for a pair no official source publishes: one day's rate (a payment converted
# on its own date; a weekend or holiday answers with the last business day before it) and the latest one.
HISTORICAL_FEED = {'name': 'European Central Bank reference rate (Frankfurter)',
                   'url': 'https://api.frankfurter.dev/v1/{day}?base={base}&symbols={to}'}
LATEST_FEED = {'name': 'European Central Bank reference rate (Frankfurter)',
               'url': 'https://api.frankfurter.dev/v1/latest?base={base}&symbols={to}'}
# AI providers, hosting and the tools Kalmex runs on bill in US dollars: their costs are counted in this
# currency in every workspace (not a workspace setting, and never converted).
PROVIDER_CURRENCY = 'USD'

# Country names for a printed postal address (services/addresses.py), English, without an article; other
# codes print as the code.
ADDRESS_COUNTRY_NAMES = {
    'US': 'United States', 'CA': 'Canada', 'BR': 'Brazil', 'IN': 'India', 'MX': 'Mexico', 'AU': 'Australia',
    'IL': 'Israel', 'DE': 'Germany', 'FR': 'France', 'ES': 'Spain', 'IT': 'Italy', 'NL': 'Netherlands',
    'BE': 'Belgium', 'AT': 'Austria', 'CH': 'Switzerland', 'SE': 'Sweden', 'NO': 'Norway', 'DK': 'Denmark',
    'FI': 'Finland', 'PL': 'Poland', 'PT': 'Portugal', 'CZ': 'Czechia', 'GB': 'United Kingdom', 'IE': 'Ireland',
    'NZ': 'New Zealand', 'SG': 'Singapore', 'ZA': 'South Africa', 'AE': 'United Arab Emirates',
}
