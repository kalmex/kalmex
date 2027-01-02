"""The oldest web page the server still serves: a page that stayed open over many updates gets a clear "please update"
instead of breaking against a changed server.

The page names itself with the header

    X-Kalmex-App: web/<version>          for example  X-Kalmex-App: web/1.4.2

(the version is numbers with dots, a "-beta.1" or "+build" tail is ignored).

Settings (empty = no minimum):
  KALMEX_MIN_APP_VERSION_WEB      the oldest version that is still served
  KALMEX_LATEST_APP_VERSION_WEB   optional: "a newer version is available" (never blocks)

Below the minimum, every request with that header is answered before any other check runs:
         426 Upgrade Required, JSON {"error": "app_update_required", "title", "message", "platform",
         "version", "minimum_version"}, header X-Kalmex-Min-App-Version
GET /app/version-check?platform=web&version=1.0.0 answers the same question with 200 at any version
(status ok | update_available | update_required), so the page can show the screen before it does anything else.
/health and the check itself are never blocked, and a request without the header is never blocked either. A version
that cannot be read is let through and logged: blocking a working page over a typo in its version would be worse.
"""
from __future__ import annotations

import json
import logging
import os
import re

logger = logging.getLogger(__name__)

HEADER = 'x-kalmex-app'
MIN_HEADER = 'X-Kalmex-Min-App-Version'
EXEMPT_PATHS = ('/health', '/app/version-check')
ERROR_CODE = 'app_update_required'
TITLE = 'Please update Kalmex'
MESSAGE = ('This version of the Kalmex app ({version}) no longer works with Kalmex. Version {minimum} or newer is needed. '
           'Reload the page to get the new version. Nothing you have saved is lost.')
AVAILABLE = 'Kalmex {latest} is available. Update when it suits you.'
_VERSION = re.compile(r'^\s*v?(\d{1,6})(?:\.(\d{1,6}))?(?:\.(\d{1,6}))?(?:\.(\d{1,6}))?(?:[-+][0-9A-Za-z.+-]*)?\s*$')


def parse_version(text) -> tuple | None:
    """'1.4.2' -> (1, 4, 2, 0); None when it cannot be read."""
    m = _VERSION.match(str(text or ''))
    if not m:
        return None
    return tuple(int(g or 0) for g in m.groups())


def show(version: tuple | None) -> str:
    if not version:
        return ''
    parts = list(version)
    while len(parts) > 3 and parts[-1] == 0:
        parts.pop()
    return '.'.join(str(p) for p in parts)


def parse_app_header(value) -> tuple[str, str] | None:
    """'web/1.4.2' -> ('web', '1.4.2'); None when absent or not of that shape."""
    raw = str(value or '').strip()
    if not raw or '/' not in raw:
        return None
    platform, _, version = raw.partition('/')
    platform = platform.strip().lower()
    return (platform, version.strip()) if platform else None


def policy() -> dict:
    return {'minimum': parse_version(os.getenv('KALMEX_MIN_APP_VERSION_WEB')),
            'latest': parse_version(os.getenv('KALMEX_LATEST_APP_VERSION_WEB'))}


def check(platform, version) -> dict:
    """-> {'status': 'ok' | 'update_available' | 'update_required' | 'unknown', ...} for one page."""
    platform = str(platform or '').strip().lower()
    if platform != 'web':
        return {'status': 'unknown', 'reason': 'unknown platform', 'platform': platform}
    p = policy()
    have = parse_version(version)
    out = {'platform': platform, 'version': str(version or '').strip()[:40],
           'minimum_version': show(p['minimum']) or None, 'latest_version': show(p['latest']) or None}
    if have is None:
        return {**out, 'status': 'unknown', 'reason': 'the version cannot be read'}
    if p['minimum'] and have < p['minimum']:
        return {**out, 'status': 'update_required', 'title': TITLE,
                'message': MESSAGE.format(version=out['version'], minimum=out['minimum_version'])}
    if p['latest'] and have < p['latest']:
        return {**out, 'status': 'update_available', 'message': AVAILABLE.format(latest=out['latest_version'])}
    return {**out, 'status': 'ok'}


class AppVersionGate:
    """Pure ASGI middleware: answers a page below the minimum version before anything else
    runs (sign-in, routing, body parsing). Sits just inside CORS, so the browser can read the answer."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope.get('method') == 'OPTIONS' or (scope.get('path') or '') in EXEMPT_PATHS:
            return await self.app(scope, receive, send)
        raw = next((v.decode('latin-1') for k, v in scope.get('headers') or [] if k.decode('latin-1').lower() == HEADER), None)
        app = parse_app_header(raw)
        if app is None:
            return await self.app(scope, receive, send)
        result = check(*app)
        if result['status'] == 'unknown' and result['platform'] == 'web':
            logger.info('app version gate: %s', result['reason'])
        if result['status'] != 'update_required':
            return await self.app(scope, receive, send)
        logger.info('app version gate: %s is below the minimum %s', result['version'], result['minimum_version'])
        body = {'error': ERROR_CODE, **{k: result[k] for k in ('title', 'message', 'platform', 'version', 'minimum_version')}}
        headers = [(b'content-type', b'application/json; charset=utf-8'), (b'cache-control', b'no-store'),
                   (MIN_HEADER.lower().encode('latin-1'), result['minimum_version'].encode('latin-1'))]
        await send({'type': 'http.response.start', 'status': 426, 'headers': headers})
        await send({'type': 'http.response.body', 'body': json.dumps(body).encode('utf-8')})
