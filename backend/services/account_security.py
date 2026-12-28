"""Account security: recovery codes, device names, sign-in alerts and the alert job.

Two-step sign-in itself (time-based codes and passkeys) is Supabase Auth's: the web app enrols and
confirms factors there, and a session that did its second step carries aal2 in its token. Kalmex adds:

  recovery codes      ten one-time codes, made right after the second step (an aal2 session) and shown
                      once; stored as keyed hashes (HMAC with KALMEX_LINK_SECRET, else a key derived from
                      the service key). A code stands in for a lost second step: the person's factors are
                      removed, every other session ends and an alert e-mail goes out.
  devices             each browser keeps a random key (never sent anywhere but here, as the body of
                      POST /account/devices) and names itself once per sign-in session. A key this person
                      never used before is a new device: an e-mail tells the account's owner, with a
                      "this was not me" link that signs out every session at once. Only the job worker decides
                      that such a mail is due and writes that it was queued: the person's own token, which a
                      thief of the password holds too, can name a device and nothing more.
  mails               a request never waits for a mail server: it leaves a row (kalmex_private.account_mails)
                      and answers, and the job worker sends the mail (send_due_mails), five tries in about
                      three hours. An alert goes to the address the account had when that sign-in began.
  sessions nobody     a sign-in made outside the web app (straight against the sign-in service with a
  claims              stolen password, say) never names a device: the alert job finds such sessions two
                      minutes after they began and sends the same alert.
  kill switch         the feature flag new_device_alerts_off (per business or everyone) stops the e-mails.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import re
import secrets
import time
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

ALERTS_OFF_FLAG = 'new_device_alerts_off'
RECOVERY_CODES = 10
_CODE_ALPHABET = 'abcdefghjkmnpqrstuvwxyz23456789'    # no 0/o, 1/l/i: read aloud and typed without mistakes


# ------------------------------------------------------------------ keys

def _key(purpose: bytes) -> bytes:
    own = os.getenv('KALMEX_LINK_SECRET', '').strip()
    if own:
        return hmac.new(own.encode(), purpose, hashlib.sha256).digest()
    from services.supabase_client import derived_secret
    key = derived_secret(purpose)
    if not key:
        raise RuntimeError('no signing key: set KALMEX_LINK_SECRET (or the service key)')
    return key


def new_recovery_codes(n: int = RECOVERY_CODES) -> list[str]:
    return ['-'.join(''.join(secrets.choice(_CODE_ALPHABET) for _ in range(4)) for _ in range(3)) for _ in range(n)]


def normalize_code(code: str) -> str:
    return re.sub(r'[^a-z0-9]', '', str(code or '').lower())


def recovery_code_hash(person_id: str, code: str) -> str:
    return hmac.new(_key(b'kalmex recovery codes v1'), f'{person_id}:{normalize_code(code)}'.encode(),
                    hashlib.sha256).hexdigest()


def device_key_hash(person_id: str, key: str) -> str:
    # bound to the person: the same browser key of two people is two devices
    return hashlib.sha256(f'kalmex device v1:{person_id}:{key}'.encode()).hexdigest()


def alert_code(alert_id: str) -> str:
    """The one-time code of an alert's mail: made from the alert's id and the server's key, so every try of the mail
    carries the same link and the database, which holds only the code's hash, cannot make it."""
    return hmac.new(_key(b'kalmex alert link v1'), str(alert_id).encode(), hashlib.sha256).hexdigest()


def alert_code_hash(code: str) -> str:
    return hashlib.sha256(f'kalmex sign-in alert v1:{code}'.encode()).hexdigest()


# ------------------------------------------------------------------ the browser, in words
# The User-Agent header has a grammar: product tokens "Name/version" and parenthesised comments of ";"-separated platform
# tokens. A browser is a "Mozilla" product that also carries a known browser product token (most specific token first, since
# Chrome says Safari and Edge says Chrome); the system is the first platform token that names one. Parsing only: nothing
# here guesses a meaning from other words in the string. A client that parses to no browser (python-httpx, curl, a bot) is
# an app or script.

_PRODUCT = re.compile(r'([A-Za-z][A-Za-z0-9._-]*)/[^\s;()]+')
_COMMENT = re.compile(r'\(([^)]*)\)')
_BROWSERS = [('Edg', 'Edge'), ('EdgA', 'Edge'), ('EdgiOS', 'Edge'), ('OPR', 'Opera'), ('OPiOS', 'Opera'),
             ('SamsungBrowser', 'Samsung Internet'), ('FxiOS', 'Firefox'), ('Firefox', 'Firefox'), ('CriOS', 'Chrome'),
             ('Chrome', 'Chrome'), ('Safari', 'Safari')]
_SYSTEMS = [('iPhone', 'iPhone'), ('iPad', 'iPad'), ('Android', 'Android'), ('CrOS', 'ChromeOS'), ('Windows', 'Windows'),
            ('Macintosh', 'macOS'), ('Linux', 'Linux')]


def parse_user_agent(user_agent: str | None) -> dict:
    """{'kind': 'browser' | 'app' | 'other' | 'none', 'browser': 'Chrome', 'system': 'Windows'} (the last two may be '')."""
    ua = str(user_agent or '').strip()
    if not ua:
        return {'kind': 'none', 'browser': '', 'system': ''}
    products = set(_PRODUCT.findall(ua))
    tokens = [t.strip() for c in _COMMENT.findall(ua) for t in c.split(';')]
    system = next((name for key, name in _SYSTEMS if any(t.startswith(key) for t in tokens)), '')
    if 'Mozilla' in products:
        browser = next((name for key, name in _BROWSERS if key in products), '')
        if browser:
            return {'kind': 'browser', 'browser': browser, 'system': system}
    elif 'Kalmex' in products:
        return {'kind': 'app', 'browser': 'Kalmex app', 'system': system}
    return {'kind': 'other', 'browser': '', 'system': system}


def device_label(user_agent: str | None) -> str:
    """'Chrome on Windows', 'Safari on iPhone', 'Kalmex app on Android' ...; a client that is no browser keeps its own
    short string (the sessions list shows it as it is); '' when nothing is known."""
    ua = str(user_agent or '').strip()
    parsed = parse_user_agent(ua)
    if parsed['kind'] in ('browser', 'app'):
        return f"{parsed['browser']} on {parsed['system']}" if parsed['system'] else parsed['browser']
    return ua[:60]


# ------------------------------------------------------------------ alert e-mails

def _alerts_on(workspace_id: str | None) -> bool:
    if os.getenv('KALMEX_SIGN_IN_ALERTS', '1') == '0':
        return False
    if not workspace_id:
        return True
    from services.feature_flags import flag_on
    return not flag_on(ALERTS_OFF_FLAG, workspace_id)


def not_me_link(code: str) -> str:
    base = (os.getenv('KALMEX_APP_URL') or 'http://localhost:5173').rstrip('/')
    # in the fragment: browsers never send it to a server or keep it in a log
    return f'{base}/not-me#alert={code}'


def request_password_reset(email: str | None) -> bool:
    """Ask Supabase Auth to e-mail the account's owner a password reset link (blocking; never raises).
    After "this was not me" the password is cleared, so this e-mail is the way to a new one."""
    if not email:
        return False
    try:
        from services.supabase_client import _anon_key, _shared_user_http
        url = (os.getenv('SUPABASE_URL') or '').rstrip('/')
        base = (os.getenv('KALMEX_APP_URL') or '').rstrip('/')
        params = {'redirect_to': f'{base}/reset/new'} if base else None
        r = _shared_user_http().post(f'{url}/auth/v1/recover', params=params, json={'email': email},
                                     headers={'apikey': _anon_key()})
        return r.status_code < 300
    except Exception as exc:  # noqa: BLE001 - the sessions ended; the person can still ask for the e-mail
        logger.warning('password reset e-mail not requested: %s', type(exc).__name__)
        return False


ALERT_THROTTLE_HOURS = 24


def _network_of(ip: str | None) -> str:
    """The network a sign-in came from: the /24 of an IPv4 address, the /64 of an IPv6 one ('' when there is no address)."""
    import ipaddress
    try:
        address = ipaddress.ip_address(str(ip or '').strip())
    except ValueError:
        return ''
    if address.version == 6 and address.ipv4_mapped:      # a dual-stack socket shows an IPv4 client as ::ffff:a.b.c.d
        address = address.ipv4_mapped
    elif address.version == 6 and address.sixtofour:      # 2002:aabb:ccdd::/48 carries the IPv4 address aa.bb.cc.dd
        address = address.sixtofour
    if address.version == 4:
        return str(ipaddress.ip_network(f'{address}/24', strict=False))
    return str(ipaddress.ip_network(f'{address}/64', strict=False))


def alert_mark(person_id: str, client: str, ip: str | None) -> str:
    """What a sign-in alert is throttled by: the account, the client (the device key, else the client string) and the
    network. One hash, so the database keeps no address and no client string. A different client OR network is a different mark."""
    material = f'{person_id}|{client or ""}|{_network_of(ip)}'
    return hashlib.sha256(f'kalmex alert mark v1:{material}'.encode()).hexdigest()


def throttle_params(person_id: str, client: str, ip: str | None) -> dict:
    return {'p_person': str(person_id), 'p_mark': alert_mark(person_id, client, ip)}


def alert_allowed(rpc, person_id: str, client: str, ip: str | None) -> bool:
    """Ask the database whether this (account, client, network) was NOT alerted in the last 24 hours, and mark it now.
    `rpc(name, params)` is the caller's own database call. An answer of exactly False means throttled; any failure or other
    answer lets the alert go out (a missing alert is worse than a second one)."""
    try:
        answer = rpc('kalmex_alert_throttle_take', throttle_params(person_id, client, ip))
    except Exception as exc:  # noqa: BLE001 - never lose an alert because the throttle failed
        logger.warning('alert throttle not checked: %s', type(exc).__name__)
        return True
    return answer is not False


ALERT_KINDS = ('new_device', 'no_app', 'recovery_code')
MAIL_TRIES = 5                # kalmex_account_mail_take hands a mail out this often
MAIL_SECONDS = 10.0           # how often the worker looks for a waiting mail

# Kalmex enrols only authenticator apps (frontend authClient.js); a removal the database does without naming kinds says so.
DEFAULT_FACTOR_TYPE = 'totp'


def _business_settings(workspace_id: str | None, person_id: str | None = None):
    """The settings (time zone, language) of the business a mail is about: the named one, else the person's most recently
    used one (the alert job works for nobody in particular), else the defaults table. Never raises."""
    from services import workspace_settings as ws
    from services.supabase_client import get_supabase, in_request
    if workspace_id or not person_id:
        return ws.load(workspace_id)
    if in_request():                      # a person may not read the member list
        return ws.DEFAULT
    try:
        rows = (get_supabase().table('workspace_members').select('workspace_id').eq('user_id', str(person_id))
                .order('last_used_at', desc=True, nullsfirst=False).order('created_at').limit(1).execute().data or [])
        workspace_id = rows[0]['workspace_id'] if rows else None
    except Exception as exc:  # noqa: BLE001 - the alert goes out on the default clock rather than not at all
        logger.warning('alert e-mail: business not found: %s', type(exc).__name__)
    return ws.load(workspace_id)


def _when(row_details: dict, person_id: str) -> str:
    """The moment a mail tells about, on the business's own clock, written exactly as the chat writes a time and with no
    zone name (services/locale_format.py)."""
    from services import locale_format as lf
    try:
        at = datetime.fromisoformat(str(row_details.get('at') or ''))
    except ValueError:
        at = datetime.now(timezone.utc)
    return lf.fmt_datetime(at, _business_settings(row_details.get('workspace'), person_id), language='en')


def _alert_message(kind: str, to: str, link: str, details: dict, person_id: str) -> tuple[str, str, str]:
    from services import mailer
    from services.email_templates import COPY, render
    copy = COPY['sign-in-alert']
    user_agent = details.get('user_agent')
    label = device_label(user_agent)
    if parse_user_agent(user_agent)['kind'] == 'other':      # a script or app: say so, and show the raw string in small print
        label = copy['not_browser'] + '\n~ ' + re.sub(r'[\x00-\x1f\x7f]', ' ', str(user_agent))[:200]
    return render('sign-in-alert', link, mailer.app_url(), address=to,
                  what=copy['devices'].get(kind, copy['default_device']), label=label or copy['unknown_device'],
                  place=_country_name(details.get('country')) or copy['unknown_place'],
                  when=_when(details, person_id), embed=True)


def _message(row: dict, link: str | None) -> tuple[str, str, str] | None:
    """Subject, text and html of one waiting mail; None when it makes no sense any more."""
    from services.email_templates import notification_message
    kind, to, details, person = row['kind'], row['sent_to'], row.get('details') or {}, str(row['person_id'])
    if kind in ALERT_KINDS:       # without its link an alert only frightens: the link was used or withdrawn meanwhile
        return _alert_message(kind, to, link, details, person) if link else None
    if kind == 'two-step-removed':
        return notification_message('mfa-unenrolled', email=to, factor_type=details.get('factor_types') or DEFAULT_FACTOR_TYPE,
                                    when=_when(details, person), not_me_link=link, role=details.get('role'),
                                    owner_name=details.get('owner_name'), not_me_used=bool(details.get('not_me_used')))
    return notification_message('email-changed', email=details.get('new_address') or '', old_email=to,
                                when=_when(details, person), not_me_link=link)


def send_due_mails() -> int:
    """Send the security mails that wait (blocking, in the worker's job scope). The database sets a mail's next try before
    it hands it out, so a failure needs no write: it is logged by kind and reason, never with the address, and the mail
    comes back later, five times in all. Returns how many went out."""
    from services import mailer
    from services.supabase_client import get_supabase
    db = get_supabase()
    sent = 0
    while True:
        row = (db.rpc('kalmex_account_mail_take', {}).execute().data or [None])[0]
        if row is None:
            return sent
        try:
            if row['kind'] == 'password-reset':      # the sign-in service writes and sends this one
                out = request_password_reset(row['sent_to'])
            elif not mailer.configured():
                logger.warning('security mail %s not sent: no mail way is set', row['kind'])
                db.rpc('kalmex_account_mail_done', {'p_mail': row['id']}).execute()
                continue
            else:
                link, alert = None, row.get('alert_id')
                if alert:
                    code = alert_code(alert)
                    if db.rpc('kalmex_account_mail_link', {'p_alert': alert, 'p_code_hash': alert_code_hash(code)}).execute().data:
                        link = not_me_link(code)
                message = _message(row, link)
                out = message is None or bool(mailer.send(row['sent_to'], *message[:2], html=message[2],
                                                         kind=('sign-in-alert:' if row['kind'] in ALERT_KINDS else '') + row['kind'],
                                                         key=str(row['id'])).get('delivered'))
                sent += int(out and message is not None)
        except Exception as exc:  # noqa: BLE001 - one mail that cannot be made never holds the others
            logger.warning('security mail %s not sent: %s', row['kind'], type(exc).__name__)
            out = False
        if out:
            db.rpc('kalmex_account_mail_done', {'p_mail': row['id']}).execute()
        elif int(row.get('tries') or 0) >= MAIL_TRIES:
            logger.error('security mail %s given up after %s tries', row['kind'], row['tries'])
            db.rpc('kalmex_account_mail_done', {'p_mail': row['id']}).execute()


def _country_name(code: str) -> str:
    from services.locale_defaults import COUNTRIES, location_country
    code = location_country(code)
    name = COUNTRIES.get(code, code) if code else ''
    return name.removeprefix('the ')


def check_unclaimed_once(settle_seconds: int | None = None) -> int:
    """One round of the alert job (blocking, inside a job scope): every sign-in that named a new device, and every one
    that no device claimed within the settle time, is dealt with once, and its alert e-mail waits to be sent.
    Returns how many alerts were queued."""
    from services.geo import country_of
    from services.supabase_client import get_supabase
    settle = int(os.getenv('KALMEX_SIGN_IN_SETTLE_SECONDS', '120') if settle_seconds is None else settle_seconds)
    db = get_supabase()
    rows = db.rpc('kalmex_sign_ins_to_tell', {'p_settle_seconds': settle, 'p_limit': 100}).execute().data or []
    queued = 0
    for row in rows:
        device = row.get('device_key')
        on = _alerts_on(row.get('workspace_id') if device else None)
        if on:      # at most one alert per (account, client, network) in 24 hours; a new client or network always alerts
            on = alert_allowed(lambda name, params: db.rpc(name, params).execute().data, row['person_id'],
                               f'device:{device}' if device else 'ua:' + str(row.get('user_agent') or ''), row.get('ip'))
        queued += bool(db.rpc('kalmex_queue_sign_in_alert', {'p_sign_in': row['session_id'], 'p_country': country_of(row.get('ip')),
                                                             'p_alert': on}).execute().data)
    return queued


async def run():
    """The loop of the security mails (a platform service of the job worker, services/background/worker.py; scope
    job:sign_in_alerts): new sign-ins every KALMEX_SIGN_IN_CHECK_SECONDS, waiting mails every few seconds."""
    every = max(1.0, float(os.getenv('KALMEX_SIGN_IN_CHECK_SECONDS', '30')))
    from services.background.backoff import Backoff
    retry = Backoff()
    next_check = 0.0
    while True:
        try:
            await asyncio.to_thread(send_due_mails)
            if time.monotonic() >= next_check:
                if await asyncio.to_thread(check_unclaimed_once):
                    await asyncio.to_thread(send_due_mails)
                next_check = time.monotonic() + every
        except Exception as exc:  # noqa: BLE001 - one round failing never stops the job
            logger.warning('sign-in alert job: %s', type(exc).__name__)
            await asyncio.sleep(retry.failed(every))
        else:
            retry.reset()
            await asyncio.sleep(min(every, MAIL_SECONDS))
