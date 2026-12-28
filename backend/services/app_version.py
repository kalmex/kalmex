"""The phone app's minimum version: an old app never breaks against a changed server; it
gets a clear "please update" instead.

The app names itself in every request with the header

    X-Kalmex-App: <platform>/<version>          for example  X-Kalmex-App: ios/1.4.2

(platform ios, android or web; the version is numbers with dots, a "-beta.1" or "+build" tail is
ignored). The web app sends it with its start-up check; the phone app sends it on every call, the
WebSocket handshake included.

Settings (the deploy sets them; empty = no minimum for that platform):
  KALMEX_MIN_APP_VERSION_IOS, KALMEX_MIN_APP_VERSION_ANDROID, KALMEX_MIN_APP_VERSION_WEB
  KALMEX_LATEST_APP_VERSION_IOS / _ANDROID / _WEB   optional: "a newer version is available" (never blocks)
  KALMEX_APP_UPDATE_URL_IOS / _ANDROID              store pages the update screen opens (web: reload)

Below the minimum, every request with that header is answered before any other check runs:
  HTTP   426 Upgrade Required, JSON {"error": "app_update_required", "title", "message", "platform",
         "version", "minimum_version", "update_url"}, header X-Kalmex-Min-App-Version
  socket closed with code 4426, reason "app_update_required" (or, where the server supports it, the
         same 426 answer to the handshake)
The words follow the app's language (the `lang` of the check, else the Accept-Language header): English
and Hebrew today, English otherwise.
GET /app/version-check?platform=ios&version=1.0.0 answers the same question with 200 at any version
(status ok | update_available | update_required), so the app can show the screen before it does
anything else. /health and the check itself are never blocked, and a request without the header (the
website tracker, webhooks, older web pages) is never blocked either. A version that cannot be read is
let through and logged: blocking a working app over a typo in its version would be worse.
"""
from __future__ import annotations

import json
import logging
import os
import re

logger = logging.getLogger(__name__)

HEADER = 'x-kalmex-app'
MIN_HEADER = 'X-Kalmex-Min-App-Version'
PLATFORMS = ('ios', 'android', 'web')
EXEMPT_PATHS = ('/health', '/app/version-check')
WS_CLOSE_CODE = 4426
ERROR_CODE = 'app_update_required'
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
    """'ios/1.4.2' -> ('ios', '1.4.2'); None when absent or not of that shape."""
    raw = str(value or '').strip()
    if not raw or '/' not in raw:
        return None
    platform, _, version = raw.partition('/')
    platform = platform.strip().lower()
    return (platform, version.strip()) if platform else None


def _setting(prefix: str, platform: str) -> str:
    return (os.getenv(f'{prefix}_{platform.upper()}') or '').strip()


def policy(platform: str) -> dict:
    """The deploy's settings for one platform."""
    minimum = parse_version(_setting('KALMEX_MIN_APP_VERSION', platform))
    latest = parse_version(_setting('KALMEX_LATEST_APP_VERSION', platform))
    url = _setting('KALMEX_APP_UPDATE_URL', platform) or None
    return {'minimum': minimum, 'latest': latest, 'update_url': url}


LANGUAGES = ('en', 'he')
TEXT = {
    'en': {
        'title': 'Please update Kalmex',
        'store': {'ios': 'the App Store', 'android': 'Google Play'},
        'how_app': 'Update it from {where} to carry on.',
        'how_web': 'Reload the page to get the new version.',
        'message': 'This version of the Kalmex app ({version}) no longer works with Kalmex. Version {minimum} or '
                   'newer is needed. {how} Nothing you have saved is lost.',
        'available': 'Kalmex {latest} is available. Update when it suits you.',
    },
    'he': {
        'title': 'נא לעדכן את Kalmex',
        'store': {'ios': 'ה-App Store', 'android': 'Google Play'},
        'how_app': 'אפשר לעדכן אותה מ{where} כדי להמשיך.',
        'how_web': 'יש לטעון מחדש את הדף כדי לקבל את הגרסה החדשה.',
        'message': 'הגרסה הזו של אפליקציית Kalmex ({version}) כבר לא עובדת עם Kalmex. '
                   'נדרשת גרסה {minimum} ומעלה. {how} שום דבר ששמרת לא אבד.',
        'available': 'Kalmex {latest} זמינה. אפשר לעדכן מתי שנוח.',
    },
}


def language(value) -> str:
    """'he-IL,he;q=0.9,en;q=0.8' or 'he' -> 'he'; the first language we have words for, else English."""
    for part in str(value or '').split(','):
        base = part.split(';')[0].strip().lower().replace('_', '-').split('-')[0]
        if base == 'iw':
            base = 'he'
        if base in LANGUAGES:
            return base
    return 'en'


def check(platform, version, lang: str = 'en') -> dict:
    """-> {'status': 'ok' | 'update_available' | 'update_required' | 'unknown', ...} for one app, its words
    in `lang` (English or Hebrew)."""
    lang = language(lang)
    platform = str(platform or '').strip().lower()
    if platform not in PLATFORMS:
        return {'status': 'unknown', 'reason': 'unknown platform', 'platform': platform}
    p = policy(platform)
    have = parse_version(version)
    out = {'platform': platform, 'version': str(version or '').strip()[:40],
           'minimum_version': show(p['minimum']) or None, 'latest_version': show(p['latest']) or None,
           'update_url': p['update_url'], 'lang': lang}
    if have is None:
        return {**out, 'status': 'unknown', 'reason': 'the version cannot be read'}
    if p['minimum'] and have < p['minimum']:
        return {**out, 'status': 'update_required', **update_required_text(platform, out['version'],
                                                                             show(p['minimum']), lang)}
    if p['latest'] and have < p['latest']:
        return {**out, 'status': 'update_available',
                'message': TEXT[lang]['available'].format(latest=show(p['latest']))}
    return {**out, 'status': 'ok'}


def update_required_text(platform: str, version: str, minimum: str, lang: str = 'en') -> dict:
    t = TEXT[language(lang)]
    where = t['store'].get(platform)
    how = t['how_app'].format(where=where) if where else t['how_web']
    return {'title': t['title'], 'message': t['message'].format(version=version, minimum=minimum, how=how)}


def update_required_body(result: dict) -> dict:
    return {'error': ERROR_CODE, 'title': result.get('title'), 'message': result.get('message'),
            'platform': result.get('platform'), 'version': result.get('version'),
            'minimum_version': result.get('minimum_version'), 'update_url': result.get('update_url'),
            'lang': result.get('lang', 'en')}


class AppVersionGate:
    """Pure ASGI middleware: answers an app below its platform's minimum version before anything else
    runs (sign-in, routing, body parsing). Sits just inside CORS, so the browser can read the answer."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] not in ('http', 'websocket'):
            return await self.app(scope, receive, send)
        if scope['type'] == 'http' and scope.get('method') == 'OPTIONS':
            return await self.app(scope, receive, send)
        path = scope.get('path') or ''
        if path in EXEMPT_PATHS:
            return await self.app(scope, receive, send)
        raw, accept = None, ''
        for k, v in scope.get('headers') or []:
            name = k.decode('latin-1').lower()
            if name == HEADER:
                raw = v.decode('latin-1')
            elif name == 'accept-language':
                accept = v.decode('latin-1')
        app = parse_app_header(raw)
        if app is None:
            return await self.app(scope, receive, send)
        result = check(*app, lang=accept)
        if result['status'] == 'unknown' and result.get('platform') in PLATFORMS:
            logger.info('app version gate: %s', result.get('reason'))
        if result['status'] != 'update_required':
            return await self.app(scope, receive, send)
        body = update_required_body(result)
        logger.info('app version gate: %s %s is below the minimum %s', result['platform'], result['version'],
                    result['minimum_version'])
        payload = json.dumps(body, ensure_ascii=False).encode('utf-8')
        headers = [(b'content-type', b'application/json; charset=utf-8'), (b'cache-control', b'no-store'),
                   (b'content-language', body['lang'].encode('latin-1')), (b'vary', b'Accept-Language'),
                   (MIN_HEADER.lower().encode('latin-1'), (result['minimum_version'] or '').encode('latin-1'))]
        if scope['type'] == 'http':
            await send({'type': 'http.response.start', 'status': 426, 'headers': headers})
            await send({'type': 'http.response.body', 'body': payload})
            return
        # WebSocket: answer the handshake with the same 426 where the server supports it, else open
        # and close at once with an application close code the app recognises.
        if 'websocket.http.response' in (scope.get('extensions') or {}):
            await send({'type': 'websocket.http.response.start', 'status': 426, 'headers': headers})
            await send({'type': 'websocket.http.response.body', 'body': payload})
            return
        message = await receive()
        if message.get('type') != 'websocket.connect':
            return
        await send({'type': 'websocket.accept'})
        await send({'type': 'websocket.close', 'code': WS_CLOSE_CODE, 'reason': ERROR_CODE})
