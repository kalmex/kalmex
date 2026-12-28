"""A local stand-in of Google's OAuth 2.0 endpoints (and the few Gmail and Calendar reads Kalmex makes), for
the connection framework's tests. Nothing here talks to Google; it only behaves like it.

The owner's Google Cloud project, consent screen and test accounts do not exist yet (his tasks 13.2 and 13.3),
so Kalmex's Google sign-in is built and tested against this. What it does, and how each behaviour compares
with Google's own documentation (read 26 Oct 2026), is in docs/evidence/s23/STANDIN-VS-GOOGLE.md:

  GET  /o/oauth2/v2/auth        the authorization endpoint: checks the client, the redirect address (exact
                                match), response_type=code, the scopes, PKCE (S256 or plain); shows a consent
                                page (choose an account, untick a permission: granular consent, Allow, Cancel);
                                with include_granted_scopes=true the code also covers the scopes the account still
                                grants this app (incremental authorization)
  POST /o/oauth2/v2/auth/decide the consent page's answer: back to the redirect address with code and state,
                                or error=access_denied
  POST /token                   authorization_code (client secret, redirect address, code_verifier; a code works
                                once, 10 minutes; a reused code is refused and the tokens it gave are revoked; a
                                code_verifier for a code made without a code_challenge is refused: RFC 9700's
                                PKCE downgrade rule) and refresh_token; Google's error bodies (invalid_grant,
                                invalid_client, admin_policy_enforced ...)
  POST /revoke                  200 and the whole grant of that account for this app is revoked (every refresh
                                and access token); 400 invalid_token for a token that is not live. Google says a
                                revocation may take some time to have full effect: with a revoke lag set, access
                                tokens issued before it keep working at the APIs for that long, while the token
                                endpoint refuses the grant at once
  GET  /tokeninfo               an access token's scopes and expiry, 400 invalid_token otherwise
  GET  /v1/userinfo             sub and email of the token's account, 401 otherwise
  GET  /gmail/v1/users/me/...   profile, messages (list, one), threads: 401 UNAUTHENTICATED for a token that is not
                                live, 403 PERMISSION_DENIED without a Gmail scope; on demand (faults) the other
                                refusals of the Gmail API's error guide: 403 rateLimitExceeded,
                                userRateLimitExceeded, dailyLimitExceeded, domainPolicy, accessNotConfigured (the
                                API switched off in the project), 429, 500 backendError, 503, also for single
                                messages while the list works
  GET  /calendar/v3/users/me/calendarList

Google's rules it keeps: access tokens live 3599 s; a refresh token comes only with access_type=offline, on the
first consent or with prompt=consent; a project in "Testing" lets only its test users sign in and its refresh
tokens expire 7 days after they were issued (unless only name, e-mail and profile scopes were asked); revoking one
token revokes every token of that account for this app; a person revoking access in their Google account does the
same; an unused refresh token expires after 6 months; 100 live refresh tokens per account and app, the oldest
dropped without warning.

Controls for tests (never part of Google): /_standin/... (add an account, revoke an account's access, move the
clock, expire access tokens, count token calls, hold the token endpoint, read the live tokens, put mail in a box,
set the revoke lag, make an endpoint refuse the way Google can).

    python -m tools.oauth_standin.google --port 8790 --client-id x --client-secret y --redirect-uri http://.../return
"""
from __future__ import annotations

import asyncio

import argparse
import base64
import hashlib
import hmac
import html
import json
import secrets
import socket
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode

from fastapi import Request    # at module level: the routes' annotations are read from here

ACCESS_SECONDS = 3599
CODE_SECONDS = 600
TESTING_REFRESH_SECONDS = 7 * 24 * 3600
UNUSED_REFRESH_SECONDS = 183 * 24 * 3600
MAX_REFRESH_TOKENS = 100
IDENTITY_ONLY = {'openid', 'email', 'profile', 'https://www.googleapis.com/auth/userinfo.email',
                 'https://www.googleapis.com/auth/userinfo.profile'}
GMAIL_SCOPES = {'https://www.googleapis.com/auth/gmail.readonly', 'https://www.googleapis.com/auth/gmail.modify',
                'https://mail.google.com/'}
UNAUTHENTICATED = {'error': {'code': 401, 'message': 'Request had invalid authentication credentials. Expected OAuth 2 '
                             'access token, login cookie or other valid authentication credential.',
                             'errors': [{'message': 'Invalid Credentials', 'domain': 'global', 'reason': 'authError',
                                         'location': 'Authorization', 'locationType': 'header'}],
                             'status': 'UNAUTHENTICATED'}}
INSUFFICIENT = {'error': {'code': 403, 'message': 'Request had insufficient authentication scopes.',
                          'errors': [{'message': 'Insufficient Permission', 'domain': 'global',
                                      'reason': 'insufficientPermissions'}], 'status': 'PERMISSION_DENIED'}}


INSUFFICIENT['error']['details'] = [{'@type': 'type.googleapis.com/google.rpc.ErrorInfo',
                                    'reason': 'ACCESS_TOKEN_SCOPE_INSUFFICIENT', 'domain': 'googleapis.com',
                                    'metadata': {'service': 'gmail.googleapis.com', 'method': 'standin'}}]


def api_error(kind: str) -> tuple[int, dict]:
    """(status, body) of a refusal of a Google API, in the shapes of the Gmail API's error guide (read 26 Oct
    2026) and Google's API error model (error.errors[].reason, an ErrorInfo in error.details)."""
    def body(code, message, reason, status, domain='usageLimits', details=None):
        out = {'error': {'code': code, 'message': message,
                         'errors': [{'message': message, 'domain': domain, 'reason': reason}], 'status': status}}
        if details:
            out['error']['details'] = details
        return code, out
    if kind == 'insufficientPermissions':
        return 403, INSUFFICIENT
    if kind in ('rateLimitExceeded', 'userRateLimitExceeded', 'dailyLimitExceeded'):
        words = {'rateLimitExceeded': 'Rate Limit Exceeded', 'userRateLimitExceeded': 'User Rate Limit Exceeded',
                 'dailyLimitExceeded': 'Daily Limit Exceeded'}[kind]
        return body(403, words, kind, 'PERMISSION_DENIED')
    if kind == 'domainPolicy':
        return body(403, 'The domain administrators have disabled Gmail apps.', kind, 'PERMISSION_DENIED', 'global')
    if kind == 'accessNotConfigured':
        message = ('Gmail API has not been used in project 1000000000 before or it is disabled. Enable it by visiting '
                   'https://console.developers.google.com/apis/api/gmail.googleapis.com/overview?project=1000000000 '
                   'then retry.')
        return body(403, message, kind, 'PERMISSION_DENIED', details=[
            {'@type': 'type.googleapis.com/google.rpc.ErrorInfo', 'reason': 'SERVICE_DISABLED',
             'domain': 'googleapis.com', 'metadata': {'service': 'gmail.googleapis.com',
                                                      'consumer': 'projects/1000000000'}}])
    if kind == 'tooManyRequests':
        return body(429, 'Too many concurrent requests for user', 'rateLimitExceeded', 'RESOURCE_EXHAUSTED')
    if kind == 'backendError':
        return body(500, 'Backend Error', 'backendError', 'INTERNAL', 'global')
    if kind == 'unavailable':
        return body(503, 'The service is currently unavailable.', 'backendError', 'UNAVAILABLE', 'global')
    raise ValueError(kind)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip('=')


@dataclass
class Account:
    email: str
    sub: str
    name: str


@dataclass
class Token:
    value: str
    kind: str                    # 'access' | 'refresh'
    sub: str
    client: str
    scopes: tuple
    issued: float
    expires: float | None
    refresh: str = ''            # an access token's refresh token (empty for one without)
    code: str = ''
    revoked: bool = False
    last_used: float = 0.0
    revoked_at: float = 0.0


@dataclass
class Code:
    value: str
    client: str
    sub: str
    scopes: tuple
    redirect_uri: str
    challenge: str
    method: str
    offline: bool
    consent: bool
    issued: float
    used: bool = False
    tokens: list = field(default_factory=list)


class GoogleStandIn:
    def __init__(self, client_id: str, client_secret: str, redirect_uris, *, publishing: str = 'testing',
                 test_users=(), app_name: str = 'Kalmex'):
        self.client_id, self.client_secret = client_id, client_secret
        self.redirect_uris = set(redirect_uris)
        self.publishing = publishing
        self.test_users = {u.lower() for u in test_users}
        self.app_name = app_name
        self.key = secrets.token_bytes(32)
        self.lock = threading.RLock()
        self.offset = 0.0
        self.accounts: dict[str, Account] = {}
        self.codes: dict[str, Code] = {}
        self.tokens: dict[str, Token] = {}
        self.calls: list[dict] = []
        self.mail: dict[str, list[dict]] = {}
        self.drafts: dict[str, dict] = {}
        self.sent: dict[str, list] = {}              # the raw messages each account sent (tests count them)
        self.send_faults: dict[str, dict] = {}       # how the next sends of an account go (/_standin/send-fault)
        self.events: dict[str, dict] = {}
        self.calendar_shares: dict[tuple[str, str], str] = {}
        self.delay = 0.0
        self.revoke_lag = 0.0                     # seconds an access token keeps working at the APIs after a revoke
        self.faults: dict[tuple[str, str], dict] = {}   # (account e-mail, endpoint) -> how it refuses
        self.holding = threading.Event()          # set: the token endpoint holds authorization_code answers
        self.held = threading.Event()             # set while one is being held
        self.release = threading.Event()

    # ------------------------------------------------------------------ helpers
    def now(self) -> float:
        return time.time() + self.offset

    def account(self, email: str, name: str = '') -> Account:
        email = email.strip().lower()
        with self.lock:
            a = self.accounts.get(email)
            if a is None:
                a = self.accounts[email] = Account(email, str(10 ** 20 + secrets.randbelow(10 ** 20)),
                                                   name or email.split('@')[0])
                self.mail.setdefault(email, [
                    {'id': f'm{secrets.token_hex(6)}', 'from': 'Dana <dana@example.com>', 'subject': 'Quote for the spring order',
                     'snippet': 'Could you send the price for 40 units?', 'body': 'Could you send the price for 40 units?'},
                    {'id': f'm{secrets.token_hex(6)}', 'from': 'Omer <omer@example.com>', 'subject': 'Meeting on Thursday',
                     'snippet': 'Does 10:00 work for you?', 'body': 'Does 10:00 work for you?'}])
            return a

    def _live(self, value: str, kind: str | None = None, *, at_api: bool = False) -> Token | None:
        """The token when it is live. `at_api`: asked by an API (Gmail, userinfo): an access token revoked less
        than revoke_lag seconds ago still works there (Google: a revocation may take some time)."""
        t = self.tokens.get(value or '')
        if t is None or (kind and t.kind != kind):
            return None
        if t.revoked and not (at_api and t.kind == 'access' and self.now() < t.revoked_at + self.revoke_lag):
            return None
        if t.kind == 'access' and t.expires is not None and t.expires <= self.now():
            return None
        if t.kind == 'refresh':
            if t.expires is not None and t.expires <= self.now():
                return None
            if self.now() - (t.last_used or t.issued) > UNUSED_REFRESH_SECONDS:
                return None
        return t

    def _revoke_grant(self, sub: str, client: str) -> int:
        n = 0
        for t in self.tokens.values():
            if t.sub == sub and t.client == client and not t.revoked:
                t.revoked, t.revoked_at = True, self.now()
                n += 1
        return n

    def fault(self, sub: str, endpoint: str, item: str = ''):
        """The refusal set for this account and endpoint (and item: one message id), or None. Counted down."""
        with self.lock:
            email = next((a.email for a in self.accounts.values() if a.sub == sub), '')
            f = self.faults.get((email, endpoint))
            if not f or (f.get('ids') and item not in f['ids']):
                return None
            if f.get('count') is not None:
                if f['count'] <= 0:
                    return None
                f['count'] -= 1
            f['hits'] = f.get('hits', 0) + 1
            return f

    def _issue(self, kind: str, sub: str, client: str, scopes, *, refresh: str = '', code: str = '') -> Token:
        now = self.now()
        if kind == 'access':
            value = 'ya29.a0' + secrets.token_urlsafe(96)
            expires = now + ACCESS_SECONDS
        else:
            value = '1//0' + secrets.token_urlsafe(72)
            limited = self.publishing == 'testing' and not set(scopes) <= IDENTITY_ONLY
            expires = now + TESTING_REFRESH_SECONDS if limited else None
            live = sorted((t for t in self.tokens.values() if t.kind == 'refresh' and t.sub == sub
                           and t.client == client and not t.revoked), key=lambda t: t.issued)
            for old in live[:max(0, len(live) - MAX_REFRESH_TOKENS + 1)]:
                old.revoked = True           # the oldest goes, without warning
        t = Token(value, kind, sub, client, tuple(scopes), now, expires, refresh=refresh, code=code)
        self.tokens[value] = t
        return t

    def _id_token(self, a: Account, client: str) -> str:
        head = _b64(json.dumps({'alg': 'HS256', 'kid': 'standin', 'typ': 'JWT'}).encode())
        now = int(self.now())
        body = _b64(json.dumps({'iss': 'https://accounts.google.com', 'azp': client, 'aud': client, 'sub': a.sub,
                                'email': a.email, 'email_verified': True, 'iat': now, 'exp': now + 3600}).encode())
        sig = _b64(hmac.new(self.key, f'{head}.{body}'.encode(), hashlib.sha256).digest())
        return f'{head}.{body}.{sig}'

    def _log(self, **kw):
        with self.lock:
            self.calls.append({**kw, 'at': self.now()})

    # ------------------------------------------------------------------ the app
    def app(self):
        from fastapi import FastAPI
        from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
        api = FastAPI(title='Google OAuth stand-in')
        s = self

        def page(status: int, title: str, text: str):
            return HTMLResponse(f'<!doctype html><title>{html.escape(title)}</title><h1>{html.escape(title)}</h1>'
                                f'<p>{html.escape(text)}</p>', status_code=status)

        def check_request(q) -> tuple[str, str] | None:
            if q.get('client_id') != s.client_id:
                return 'invalid_client', 'The OAuth client was not found.'
            if q.get('redirect_uri') not in s.redirect_uris:
                return 'redirect_uri_mismatch', "You can't sign in because this app sent an invalid request."
            if q.get('response_type') != 'code':
                return 'invalid_request', 'Invalid response_type.'
            if not (q.get('scope') or '').split():
                return 'invalid_request', 'Missing required parameter: scope'
            if q.get('code_challenge_method') and q.get('code_challenge_method') not in ('S256', 'plain'):
                return 'invalid_request', 'Invalid code_challenge_method.'
            return None

        @api.get('/o/oauth2/v2/auth')
        async def authorize(request: Request):
            q = dict(request.query_params)
            problem = check_request(q)
            if problem:
                return page(400 if problem[0] != 'invalid_client' else 401, f'Error {400 if problem[0] != "invalid_client" else 401}: {problem[0]}', problem[1])
            scopes = q['scope'].split()
            hidden = ''.join(f'<input type="hidden" name="{html.escape(k)}" value="{html.escape(v)}">' for k, v in q.items())
            with s.lock:
                accounts = sorted(s.accounts)
            hint = (q.get('login_hint') or '').lower()
            choices = ''.join(
                f'<label><input type="radio" name="account" value="{html.escape(e)}"{" checked" if e == hint or (not hint and i == 0) else ""}> '
                f'{html.escape(e)}</label><br>' for i, e in enumerate(accounts))
            perms = ''.join(
                f'<label><input type="checkbox" name="granted" value="{html.escape(sc)}" checked'
                f'{" disabled" if sc in IDENTITY_ONLY else ""}> {html.escape(sc)}</label><br>'
                for sc in scopes)
            return HTMLResponse(
                f'<!doctype html><meta charset="utf-8"><title>Sign in - Google Accounts (stand-in)</title>'
                f'<h1>Choose an account</h1><p>to continue to {html.escape(s.app_name)}</p>'
                f'<form method="post" action="/o/oauth2/v2/auth/decide">{hidden}{choices}'
                f'<label>Use another account <input type="email" name="other" id="other-account"></label>'
                f'<h2>{html.escape(s.app_name)} wants to access your Google Account</h2>{perms}'
                f'<button type="submit" name="decision" value="allow" id="allow">Allow</button> '
                f'<button type="submit" name="decision" value="deny" id="deny">Cancel</button></form>')

        @api.post('/o/oauth2/v2/auth/decide')
        async def decide(request: Request):
            form = dict((await request.form()).multi_items())
            granted = [v for k, v in (await request.form()).multi_items() if k == 'granted']
            q = {k: v for k, v in form.items() if k not in ('account', 'other', 'decision', 'granted')}
            problem = check_request(q)
            if problem:
                return page(400, f'Error 400: {problem[0]}', problem[1])
            state = q.get('state')
            back = q['redirect_uri']
            if form.get('decision') != 'allow':
                return RedirectResponse(back + '?' + urlencode({'error': 'access_denied', **({'state': state} if state else {})}), 302)
            email = (form.get('other') or form.get('account') or '').strip().lower()
            if not email:
                return page(400, 'Choose an account', 'No account was chosen.')
            if s.publishing == 'testing' and email not in s.test_users:
                return page(403, 'Error 403: access_denied', f'{s.app_name} has not completed the Google verification '
                            'process. The app is currently being tested, and can only be accessed by developer-approved testers.')
            a = s.account(email)
            asked = q['scope'].split()
            scopes = tuple(sc for sc in asked if sc in IDENTITY_ONLY or sc in granted)
            if q.get('include_granted_scopes') == 'true':
                # incremental authorization (Google's web server flow, read 7 Dec 2026): the new tokens also cover every
                # scope the account still grants this app, and the token response's `scope` lists them all
                with s.lock:
                    earlier = [sc for t in s.tokens.values() if t.kind == 'refresh' and t.sub == a.sub
                               and t.client == q['client_id'] and s._live(t.value, 'refresh') for sc in t.scopes]
                scopes = tuple(dict.fromkeys((*scopes, *earlier)))
            challenge = q.get('code_challenge') or ''
            code = '4/0A' + secrets.token_urlsafe(60)
            with s.lock:
                s.codes[code] = Code(code, q['client_id'], a.sub, scopes, back, challenge,
                                     q.get('code_challenge_method') or ('plain' if challenge else ''),
                                     q.get('access_type') == 'offline', 'consent' in (q.get('prompt') or '').split(), s.now())
            params = {'code': code, 'scope': ' '.join(scopes), 'authuser': '0', 'prompt': 'consent'}
            if state:
                params['state'] = state
            return RedirectResponse(back + '?' + urlencode(params), 302)

        def client_ok(form, request) -> bool:
            cid, secret = form.get('client_id'), form.get('client_secret')
            auth = request.headers.get('authorization', '')
            if auth.lower().startswith('basic '):
                try:
                    cid, secret = base64.b64decode(auth[6:]).decode().split(':', 1)
                except ValueError:
                    return False
            return cid == s.client_id and secret == s.client_secret

        @api.post('/token')
        async def token(request: Request):
            form = dict((await request.form()).items())
            grant = form.get('grant_type')
            if not client_ok(form, request):
                s._log(grant_type=grant, outcome='invalid_client')
                return JSONResponse({'error': 'invalid_client', 'error_description': 'Unauthorized'}, 401)
            if grant == 'authorization_code':
                if s.holding.is_set():
                    s.held.set()
                    import asyncio
                    while s.holding.is_set() and not s.release.is_set():
                        await asyncio.sleep(0.05)
                    s.held.clear()
                with s.lock:
                    c = s.codes.get(form.get('code') or '')
                    if c is None:
                        s._log(grant_type=grant, outcome='invalid_grant')
                        return JSONResponse({'error': 'invalid_grant', 'error_description': 'Malformed auth code.'}, 400)
                    if c.used or s.now() - c.issued > CODE_SECONDS:
                        for v in c.tokens:              # a reused code: the tokens it gave are revoked
                            if v in s.tokens:
                                s.tokens[v].revoked = True
                        s._log(grant_type=grant, outcome='invalid_grant', sub=c.sub)
                        return JSONResponse({'error': 'invalid_grant', 'error_description': 'Bad Request'}, 400)
                    if form.get('redirect_uri') != c.redirect_uri:
                        s._log(grant_type=grant, outcome='redirect_uri_mismatch', sub=c.sub)
                        return JSONResponse({'error': 'redirect_uri_mismatch', 'error_description': 'Bad Request'}, 400)
                    if c.challenge:
                        v = form.get('code_verifier') or ''
                        made = _b64(hashlib.sha256(v.encode()).digest()) if c.method == 'S256' else v
                        if not v or not hmac.compare_digest(made, c.challenge):
                            s._log(grant_type=grant, outcome='invalid_grant', sub=c.sub)
                            return JSONResponse({'error': 'invalid_grant', 'error_description': 'Invalid code verifier.'}, 400)
                    elif form.get('code_verifier'):
                        # RFC 9700 2.1.1: a code_verifier for a code whose request had no code_challenge is refused
                        # (a code injected without PKCE cannot be passed off as one made with it)
                        s._log(grant_type=grant, outcome='invalid_grant', sub=c.sub, pkce='downgrade')
                        return JSONResponse({'error': 'invalid_grant', 'error_description':
                                             'code_verifier sent for a code issued without a code_challenge.'}, 400)
                    c.used = True
                    a = next(x for x in s.accounts.values() if x.sub == c.sub)
                    live_refresh = any(t.kind == 'refresh' and t.sub == c.sub and t.client == c.client and s._live(t.value)
                                       for t in s.tokens.values())
                    rt = None
                    if c.offline and (c.consent or not live_refresh):
                        rt = s._issue('refresh', c.sub, c.client, c.scopes, code=c.value)
                    at = s._issue('access', c.sub, c.client, c.scopes, refresh=rt.value if rt else '', code=c.value)
                    c.tokens += [at.value] + ([rt.value] if rt else [])
                    body = {'access_token': at.value, 'expires_in': ACCESS_SECONDS, 'scope': ' '.join(c.scopes),
                            'token_type': 'Bearer', 'id_token': s._id_token(a, c.client)}
                    if rt:
                        body['refresh_token'] = rt.value
                    s._log(grant_type=grant, outcome='ok', sub=c.sub, email=a.email)
                    return JSONResponse(body)
            if grant == 'refresh_token':
                with s.lock:
                    t = s._live(form.get('refresh_token') or '', 'refresh')
                    if t is None:
                        known = s.tokens.get(form.get('refresh_token') or '')
                        s._log(grant_type=grant, outcome='invalid_grant', sub=known.sub if known else '')
                        return JSONResponse({'error': 'invalid_grant', 'error_description': 'Token has been expired or revoked.'}, 400)
                    f = s.fault(t.sub, 'refresh')
                    if f:
                        s._log(grant_type=grant, outcome=f['error'], sub=t.sub)
                        return JSONResponse({'error': f['error'], 'error_description': f.get('description', '')},
                                            int(f.get('status', 400)))
                    t.last_used = s.now()
                    at = s._issue('access', t.sub, t.client, t.scopes, refresh=t.value)
                    s._log(grant_type=grant, outcome='ok', sub=t.sub)
                    return JSONResponse({'access_token': at.value, 'expires_in': ACCESS_SECONDS, 'scope': ' '.join(t.scopes),
                                         'token_type': 'Bearer'})
            return JSONResponse({'error': 'unsupported_grant_type', 'error_description': 'Invalid grant_type: ' + str(grant)}, 400)

        @api.post('/revoke')
        async def revoke(request: Request):
            form = dict((await request.form()).items())
            value = form.get('token') or request.query_params.get('token') or ''
            with s.lock:
                t = s._live(value)
                if t is None:
                    s._log(grant_type='revoke', outcome='invalid_token')
                    return JSONResponse({'error': 'invalid_token', 'error_description': 'Token expired or revoked'}, 400)
                n = s._revoke_grant(t.sub, t.client)
                s._log(grant_type='revoke', outcome='ok', sub=t.sub, revoked=n)
            return JSONResponse({})

        def bearer(request) -> Token | None:
            auth = request.headers.get('authorization', '')
            if not auth.lower().startswith('bearer '):
                return None
            with s.lock:
                return s._live(auth[7:].strip(), 'access', at_api=True)

        def refused(t, endpoint: str, item: str = ''):
            f = s.fault(t.sub, endpoint, item)
            if not f:
                return None
            code, body = api_error(f['kind'])
            s._log(grant_type='gmail' if endpoint not in ('userinfo', 'calendar') else endpoint,
                   outcome=f['kind'], sub=t.sub, endpoint=endpoint)
            return JSONResponse(body, code)

        @api.api_route('/tokeninfo', methods=['GET', 'POST'])
        async def tokeninfo(request: Request):
            value = request.query_params.get('access_token') or dict((await request.form()).items()).get('access_token', '')
            with s.lock:
                t = s._live(value, 'access', at_api=True)
                if t is None:
                    return JSONResponse({'error': 'invalid_token', 'error_description': 'Invalid Value'}, 400)
                a = next(x for x in s.accounts.values() if x.sub == t.sub)
                return JSONResponse({'azp': t.client, 'aud': t.client, 'sub': t.sub, 'scope': ' '.join(t.scopes),
                                     'exp': str(int(t.expires)), 'expires_in': str(int(t.expires - s.now())),
                                     'email': a.email, 'email_verified': 'true', 'access_type': 'offline'})

        @api.get('/v1/userinfo')
        async def userinfo(request: Request):
            t = bearer(request)
            if t is None:
                return JSONResponse({'error': 'invalid_request', 'error_description': 'Invalid Credentials'}, 401,
                                    headers={'WWW-Authenticate': 'Bearer realm="https://accounts.google.com/", error="invalid_token"'})
            no = refused(t, 'userinfo')
            if no:
                return no
            a = next(x for x in s.accounts.values() if x.sub == t.sub)
            return JSONResponse({'sub': a.sub, 'name': a.name, 'email': a.email, 'email_verified': True})

        def gmail(request) -> tuple[Token | None, JSONResponse | None]:
            t = bearer(request)
            if t is None:
                return None, JSONResponse(UNAUTHENTICATED, 401)
            if not set(t.scopes) & GMAIL_SCOPES:
                return None, JSONResponse(INSUFFICIENT, 403)
            s._log(grant_type='gmail', outcome='ok', sub=t.sub, path=request.url.path.rpartition('/me/')[2],
                   format=request.query_params.get('format') or '')
            return t, None

        from tools.oauth_standin import google_apis

        def box(t) -> list[dict]:
            a = next(x for x in s.accounts.values() if x.sub == t.sub)
            return [google_apis.normalise(dict(item), a.email) for item in s.mail.get(a.email, [])]

        @api.get('/gmail/v1/users/me/profile')
        async def profile(request: Request):
            t, no = gmail(request)
            if no or (no := refused(t, 'profile')):
                return no
            a = next(x for x in s.accounts.values() if x.sub == t.sub)
            return JSONResponse({'emailAddress': a.email, 'messagesTotal': len(box(t)), 'threadsTotal': len(box(t)),
                                 'historyId': '1000'})

        @api.get('/gmail/v1/users/me/labels/{lid}')
        async def label(lid: str, request: Request):
            """The numbers Gmail's own screen shows beside a label: conversations, not mails."""
            t, no = gmail(request)
            if no or (no := refused(t, 'labels')):
                return no
            threads: dict = {}
            for m in box(t):
                if lid in m['labels']:
                    threads.setdefault(m.get('thread', m['id']), []).append('UNREAD' in m['labels'])
            return JSONResponse({'id': lid, 'name': lid, 'type': 'system', 'threadsTotal': len(threads),
                                 'threadsUnread': sum(map(any, threads.values()))})

        @api.get('/gmail/v1/users/me/messages')
        async def messages(request: Request):
            await asyncio.sleep(s.delay)
            t, no = gmail(request)
            if no or (no := refused(t, 'messages')):
                return no
            query = request.query_params.get('q') or ''
            items = [m for m in sorted(box(t), key=lambda m: m['date'], reverse=True)
                     if google_apis.matches(m, query, s.now())]
            return JSONResponse(google_apis.page(request, 'messages',
                                               [{'id': m['id'], 'threadId': m['thread']} for m in items]))

        @api.get('/gmail/v1/users/me/messages/{mid}')
        async def one(mid: str, request: Request):
            await asyncio.sleep(s.delay)
            t, no = gmail(request)
            if no or (no := refused(t, 'message', mid)):
                return no
            for m in box(t):
                if m['id'] == mid:
                    return JSONResponse(google_apis.in_format(google_apis.render(m), request))
            return JSONResponse({'error': {'code': 404, 'message': 'Requested entity was not found.', 'status': 'NOT_FOUND'}}, 404)

        @api.get('/gmail/v1/users/me/threads/{tid}')
        async def thread(tid: str, request: Request):
            t, no = gmail(request)
            if no or (no := refused(t, 'thread', tid)):
                return no
            got = [google_apis.in_format(google_apis.render(m), request) for m in box(t) if m.get('thread', m['id']) == tid]
            return JSONResponse({'id': tid, 'messages': got}) if got else JSONResponse(
                {'error': {'code': 404, 'message': 'Requested entity was not found.', 'status': 'NOT_FOUND'}}, 404)

        google_apis.install(api, s, bearer, refused, UNAUTHENTICATED, INSUFFICIENT)

        # ------------------------------------------------------------------ controls for tests (not Google)
        @api.post('/_standin/accounts')
        async def add_account(request: Request):
            body = await request.json()
            a = s.account(body['email'], body.get('name', ''))
            if body.get('test_user', True):
                s.test_users.add(a.email)
            if 'mail' in body:
                s.mail[a.email] = body['mail']
            return {'email': a.email, 'sub': a.sub}

        @api.post('/_standin/revoke-access')
        async def revoke_access(request: Request):
            """The person removed the app in their Google account (Security, Third-party access)."""
            body = await request.json()
            with s.lock:
                a = s.accounts.get(body['email'].lower())
                n = s._revoke_grant(a.sub, s.client_id) if a else 0
            return {'revoked': n}

        @api.post('/_standin/expire-access')
        async def expire_access(request: Request):
            body = await request.json()
            with s.lock:
                a = s.accounts.get(body['email'].lower())
                n = 0
                for t in s.tokens.values():
                    if a and t.sub == a.sub and t.kind == 'access' and not t.revoked:
                        t.expires = s.now() - 1
                        n += 1
            return {'expired': n}

        @api.post('/_standin/clock')
        async def clock(request: Request):
            body = await request.json()
            with s.lock:
                s.offset += float(body.get('advance_seconds') or 0)
            return {'offset': s.offset}

        @api.post('/_standin/revoke-lag')
        async def revoke_lag(request: Request):
            """How long an access token keeps working at the APIs after its grant was revoked (Google: a revocation
            may take some time to have full effect). The token endpoint refuses at once."""
            body = await request.json()
            with s.lock:
                s.revoke_lag = float(body.get('seconds') or 0)
            return {'revoke_lag': s.revoke_lag}

        @api.post('/_standin/faults')
        async def set_fault(request: Request):
            """Make one endpoint refuse for one account the way Google can: {email, endpoint (profile, messages,
            message, thread, userinfo, calendar, refresh), kind (an api_error kind) or error (a refresh refusal),
            ids (only these message or thread ids), count (only so many times)}; {email, clear: true} clears."""
            body = await request.json()
            email = body['email'].lower()
            with s.lock:
                if body.get('clear'):
                    for k in [k for k in s.faults if k[0] == email]:
                        s.faults.pop(k)
                    return {'faults': 0}
                if body['endpoint'] != 'refresh':
                    api_error(body['kind'])          # a known kind, or a 500 here
                s.faults[(email, body['endpoint'])] = {
                    'kind': body.get('kind'), 'error': body.get('error'), 'status': body.get('status', 400),
                    'description': body.get('description', ''), 'ids': list(body.get('ids') or []),
                    'count': body.get('count'), 'hits': 0}
                return {'faults': len([k for k in s.faults if k[0] == email])}

        @api.get('/_standin/faults')
        async def faults(email: str):
            with s.lock:
                return {k[1]: dict(v) for k, v in s.faults.items() if k[0] == email.lower()}

        @api.post('/_standin/publishing')
        async def publishing(request: Request):
            body = await request.json()
            s.publishing = body['status']
            return {'publishing': s.publishing}

        @api.post('/_standin/hold')
        async def hold(request: Request):
            body = await request.json()
            if body.get('on'):
                s.release.clear()
                s.holding.set()
            else:
                s.holding.clear()
                s.release.set()
            return {'holding': s.holding.is_set()}

        @api.get('/_standin/held')
        async def held():
            return {'held': s.held.is_set()}

        @api.get('/_standin/calls')
        async def calls(grant_type: str = '', email: str = ''):
            with s.lock:
                sub = s.accounts[email.lower()].sub if email and email.lower() in s.accounts else ''
                rows = [c for c in s.calls if (not grant_type or c.get('grant_type') == grant_type)
                        and (not email or c.get('sub') == sub)]
            return {'count': len(rows), 'ok': sum(1 for c in rows if c.get('outcome') == 'ok'), 'calls': rows[-200:]}

        @api.get('/_standin/tokens')
        async def tokens(email: str):
            """The tokens ever issued to an account for this app, and whether each is live (tests only)."""
            with s.lock:
                a = s.accounts.get(email.lower())
                rows = [{'kind': t.kind, 'value': t.value, 'live': s._live(t.value) is not None, 'issued': t.issued}
                        for t in s.tokens.values() if a and t.sub == a.sub]
            return {'tokens': rows}

        return api


@dataclass
class Running:
    standin: GoogleStandIn
    url: str
    server: object
    thread: threading.Thread

    def stop(self):
        self.server.should_exit = True
        self.thread.join(10)

    def admin(self, method: str, path: str, **kw):
        import httpx
        r = httpx.request(method, f'{self.url}/_standin/{path}', timeout=20, **kw)
        r.raise_for_status()
        return r.json()


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def serve(standin: GoogleStandIn, port: int | None = None) -> Running:
    """Run the stand-in in a thread of this process (tests)."""
    import uvicorn
    port = port or free_port()
    config = uvicorn.Config(standin.app(), host='127.0.0.1', port=port, log_level='warning', access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    import httpx
    url = f'http://127.0.0.1:{port}'
    for _ in range(200):
        try:
            if httpx.get(f'{url}/_standin/held', timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.05)
    return Running(standin, url, server, thread)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='Google OAuth stand-in (tests only)')
    ap.add_argument('--port', type=int, required=True)
    ap.add_argument('--client-id', required=True)
    ap.add_argument('--client-secret', required=True)
    ap.add_argument('--redirect-uri', action='append', required=True)
    ap.add_argument('--publishing', default='testing')
    ap.add_argument('--test-user', action='append', default=[])
    a = ap.parse_args(argv)
    import uvicorn
    standin = GoogleStandIn(a.client_id, a.client_secret, a.redirect_uri, publishing=a.publishing, test_users=a.test_user)
    for user in a.test_user:
        standin.account(user)
    uvicorn.run(standin.app(), host='127.0.0.1', port=a.port, log_level='warning', access_log=False)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
