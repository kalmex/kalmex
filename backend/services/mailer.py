"""Account e-mails sent by Kalmex itself: over the web when a mail service is set, else through a mail server (SMTP).

Sign-up confirmation, password reset and most account-change notices are sent by the Auth server (its GOTRUE_SMTP_*
settings); this module sends what the backend writes (sign-in alerts, the address-changed and two-step removed notices).

  KALMEX_MAIL_API_URL   the address of a mail service that takes one mail as a JSON POST, for example
                        https://api.resend.com/emails. For servers whose host lets no SMTP connection out.
  KALMEX_MAIL_API_KEY   its key, sent as a bearer token. Both set: every mail of this module goes this way.
  KALMEX_SMTP_HOST      the mail server. Neither way set: nothing is sent and nothing with an address is logged.
  KALMEX_SMTP_PORT      default 587 (STARTTLS when the server offers it); 465 is implicit TLS
  Without TLS (no STARTTLS offered, port not 465) a message goes only to 127.0.0.1, localhost or ::1, or to a host named
  in KALMEX_SMTP_PLAIN_HOSTS (comma list of exact host names: an in-network mail catcher that has no TLS). Never with a login.
  KALMEX_SMTP_PLAIN_HOSTS  empty by default
  KALMEX_SMTP_USER      with KALMEX_SMTP_PASSWORD, only sent over an encrypted connection
  KALMEX_SMTP_FROM      the sender address, whichever way a mail goes

send() waits for the other side, so only the job worker calls it (services/account_security.send_due_mails), never a
request. KALMEX_MAIL_CAPTURE_DIR is a test substitute (tests and throwaway stacks): each message is written to a JSON
file there.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import smtplib
import ssl
import time
import uuid
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from services.email_templates import render

ASSETS = Path(__file__).parent / 'mail_assets'     # copies of frontend/public/email (a test keeps them equal)
INLINE = {'kalmex-head': 'kalmex-head.png', 'kalmex-button': 'kalmex-button.png'}   # the CIDs a mail may reference

logger = logging.getLogger(__name__)
TIMEOUT = 15
LOCAL_HOSTS = ('127.0.0.1', 'localhost', '::1')   # the local mail catcher: a place a message may go unencrypted
DEFAULT_FROM = 'noreply@localhost'   # the Auth server's fallback is the same (compose.yaml GOTRUE_SMTP_ADMIN_EMAIL; a test keeps them equal)
SENDER_NAME = 'Kalmex'               # and the same display name (GOTRUE_SMTP_SENDER_NAME): one sender for all system mail
PLAIN_HOSTS_SETTING = 'KALMEX_SMTP_PLAIN_HOSTS'   # plus the exact host names listed here (an in-compose catcher)


def plain_hosts() -> set[str]:
    """Hosts that may receive a message without TLS: loopback, and the exact names in KALMEX_SMTP_PLAIN_HOSTS."""
    listed = {h.strip().lower() for h in (os.getenv(PLAIN_HOSTS_SETTING) or '').split(',') if h.strip()}
    return set(LOCAL_HOSTS) | listed


def way(env=None) -> str | None:
    """How a mail leaves: 'web' (a mail service over HTTPS), 'smtp', or None when neither is set."""
    env = os.environ if env is None else env
    if (env.get('KALMEX_MAIL_API_URL') or '').strip() and (env.get('KALMEX_MAIL_API_KEY') or '').strip():
        return 'web'
    return 'smtp' if (env.get('KALMEX_SMTP_HOST') or '').strip() else None


def configured() -> bool:
    """True when send() would deliver or capture: callers that must not log an address skip the send otherwise."""
    return bool(os.getenv('KALMEX_MAIL_CAPTURE_DIR') or way())


def inline_pictures(html: str) -> list[str]:
    """The CIDs a mail's html refers to, in order, each once. An unknown CID is a bug: nothing is sent with a broken picture."""
    found = list(dict.fromkeys(re.findall(r'cid:([A-Za-z0-9_-]+)', html)))
    unknown = [cid for cid in found if cid not in INLINE]
    if unknown:
        raise ValueError('unknown inline picture ' + unknown[0])
    return found


def sender() -> str:
    """The one From of all system mail: KALMEX_SMTP_FROM with the display name Kalmex (the Auth server uses the same two)."""
    return formataddr((SENDER_NAME, (os.getenv('KALMEX_SMTP_FROM') or '').strip() or DEFAULT_FROM))


def build_message(to: str, subject: str, text: str, html: str) -> EmailMessage:
    """multipart/alternative (text, html); the html part is multipart/related with its pictures attached as CID parts,
    so opening the mail fetches nothing from any server."""
    message = EmailMessage()
    message['From'], message['To'], message['Subject'] = sender(), to, subject
    message['Date'], message['Message-ID'] = formatdate(localtime=False), make_msgid()
    message.set_content(text)
    message.add_alternative(html, subtype='html')
    html_part = message.get_payload()[1]
    for cid in inline_pictures(html):
        html_part.add_related((ASSETS / INLINE[cid]).read_bytes(), 'image', 'png', cid=f'<{cid}>', filename=INLINE[cid], disposition='inline')
    return message


class Refused(Exception):
    """A delivery refused for a reason that is ours or a fixed code of the mail service: safe to log."""


def _deliver_web(to: str, subject: str, text: str, html: str, key: str | None) -> dict:
    """One mail as a JSON POST, in the shape of Resend's API (https://resend.com/docs/api-reference/emails/send-email).
    `key` makes a second try of the same mail one mail."""
    url = os.environ['KALMEX_MAIL_API_URL'].strip()
    where = urlsplit(url)
    if where.scheme != 'https' and where.hostname not in LOCAL_HOSTS:
        raise Refused('the mail service address must be https')
    headers = {'Authorization': 'Bearer ' + os.environ['KALMEX_MAIL_API_KEY'].strip()}
    if key:
        headers['Idempotency-Key'] = key
    body = {'from': sender(), 'to': [to], 'subject': subject, 'text': text, 'html': html,
            'attachments': [{'filename': INLINE[cid], 'content': base64.b64encode((ASSETS / INLINE[cid]).read_bytes()).decode(),
                             'content_type': 'image/png', 'content_id': cid} for cid in inline_pictures(html)]}
    answer = httpx.post(url, json=body, headers=headers, timeout=TIMEOUT, follow_redirects=False)
    if answer.status_code == 409 and key:      # this mail was taken on an earlier try whose answer was lost
        return {'delivered': 'sent'}
    if not answer.is_success:
        raise Refused(f'the mail service answered {answer.status_code}')      # never its text: it can repeat the address
    return {'delivered': 'sent'}


def _deliver_smtp(to: str, subject: str, text: str, html: str) -> dict:
    host = os.getenv('KALMEX_SMTP_HOST', '').strip()
    port = int(os.getenv('KALMEX_SMTP_PORT') or 587)
    user, password = os.getenv('KALMEX_SMTP_USER', ''), os.getenv('KALMEX_SMTP_PASSWORD', '')
    message = build_message(to, subject, text, html)
    context = ssl.create_default_context()
    client = smtplib.SMTP_SSL(host, port, timeout=TIMEOUT, context=context) if port == 465 else smtplib.SMTP(host, port, timeout=TIMEOUT)
    with client:
        client.ehlo()
        encrypted = port == 465
        if not encrypted and client.has_extn('starttls'):
            client.starttls(context=context)
            client.ehlo()
            encrypted = True
        if user and not encrypted:
            raise smtplib.SMTPNotSupportedError('no encrypted connection for the login')
        if not encrypted and host.lower() not in plain_hosts():
            raise smtplib.SMTPNotSupportedError('no encrypted connection: plain text only to loopback or a host in ' + PLAIN_HOSTS_SETTING)
        if user:
            client.login(user, password)
        client.send_message(message)
    return {'delivered': 'sent'}


def _reason(exc: Exception) -> str:
    """Why a delivery failed, for the log: only our own refusal texts (no address, no secret); anything else is its type."""
    return str(exc) if isinstance(exc, (smtplib.SMTPNotSupportedError, Refused)) else 'see the type'


def send(to: str, subject: str, text: str, html: str | None = None, kind: str = 'account',
         key: str | None = None) -> dict:
    """Hand one mail over now (this waits for the other side). Never raises; a failure is logged by kind and reason."""
    if html is None:
        html = render('account', app_url(), app_url(), title=subject, text=text, address=to, embed=True)[2]
    capture = os.getenv('KALMEX_MAIL_CAPTURE_DIR')
    if capture:
        message = {'to': to, 'subject': subject, 'text': text, 'html': html, 'kind': kind, 'at': time.time(),
                   'inline': inline_pictures(html), 'eml': build_message(to, subject, text, html).as_string()}
        folder = Path(capture)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f'{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}.json'
        path.write_text(json.dumps(message), encoding='utf-8')
        return {'delivered': 'captured', 'path': str(path)}
    how = way()
    if how is None:
        logger.info('mailer: no mail way is set; a %s e-mail was not sent', kind)
        return {'delivered': False, 'status': 'no provider'}
    try:
        return _deliver_web(to, subject, text, html, key) if how == 'web' else _deliver_smtp(to, subject, text, html)
    except Exception as exc:  # noqa: BLE001 - never the address or the text: only what failed
        logger.warning('mailer: a %s e-mail was not sent (%s: %s)', kind, type(exc).__name__, _reason(exc))
        return {'delivered': False, 'status': type(exc).__name__}


def app_url() -> str:
    return (os.getenv('KALMEX_APP_URL') or 'http://localhost:5173').rstrip('/')
