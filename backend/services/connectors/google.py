"""The Google adapter of the connection framework.

The web server flow of Google's OAuth 2.0 (authorization code with PKCE S256, offline access, consent each
time so a lasting refresh token always comes back), checked against Google's documentation on 26 Oct 2026

    authorization  https://accounts.google.com/o/oauth2/v2/auth
    token          https://oauth2.googleapis.com/token        (code exchange and refresh)
    revoke         https://oauth2.googleapis.com/revoke       (200 revoked, 400 invalid_token)
    identity       https://openidconnect.googleapis.com/v1/userinfo, or the ID token of the exchange

On an own server a business can bring its own app instead (the Connect Google page): its ID in the settings, its secret in the
vault, used for that business alone. The platform's app (one Google Cloud project for every business): GOOGLE_OAUTH_CLIENT_ID and
GOOGLE_OAUTH_CLIENT_SECRET, and the backend's public address KALMEX_BACKEND_URL (the redirect address is
<KALMEX_BACKEND_URL>/connections/oauth/return). docs/evidence/s23/GOOGLE-SETUP.md says what to create.

For tests only, KALMEX_GOOGLE_BASE points every Google address at the local stand-in
(tools/oauth_standin/google.py); it is honoured only for an address on this machine, so a server can never
be pointed at another host by it.
"""
from __future__ import annotations

import base64
import json
import os
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit

from services.connectors.base import (ConnectionAdapter, ConnectFailed, Grant, NeedsReconnect, NotConfigured, Probe,
                                      ProviderUnavailable, Revoke, Service, business, redirect_uri)
from services.provider_http import tls

# On an own server every Google account may bring its own app (Google's personal use lets in only the account that made the app), and
# a lasting token works only with the app it came from. So the two are kept as one sealed value: a second account with a second app
# never touches the first. A token kept before 27 Dec 2026 stands alone; it takes the business's app with it at its next renewal.
WITH_APP = 'kalmex-app:'
_app: ContextVar[tuple | None] = ContextVar('google_app', default=None)


@contextmanager
def _using(app):
    held = _app.set(app or _app.get())
    try:
        yield
    finally:
        _app.reset(held)


def _pack(token: str, app) -> str:
    _mask(token, app[1])
    return WITH_APP + json.dumps({'id': app[0], 'secret': app[1], 'token': token})


def _unpack(kept) -> tuple[str, tuple | None]:
    kept = str(kept or '')
    if not kept.startswith(WITH_APP):
        return kept, None
    try:
        held = json.loads(kept[len(WITH_APP):])
        token, app = held['token'], (held['id'], held['secret'])
    except (ValueError, KeyError, TypeError):
        return '', None                                       # can not be read any more: the person signs in again, and it can be removed
    _mask(token, app[1])
    return token, app


def _mask(*values):
    """Each of them alone is masked in logs and answers too, not only the sealed value they stand in."""
    from services import vault
    for value in values:
        vault._remember(business(), value, 'conn:google:app')


IDENTITY = ('openid', 'email')
APP = ('GOOGLE_OAUTH_CLIENT_ID', 'GOOGLE_OAUTH_CLIENT_SECRET')
GMAIL_READ = 'https://www.googleapis.com/auth/gmail.readonly'
GMAIL_COMPOSE = 'https://www.googleapis.com/auth/gmail.compose'
CALENDAR = 'https://www.googleapis.com/auth/calendar.events'
TIMEOUT = 20.0


@dataclass(frozen=True)
class Endpoints:
    auth: str
    token: str
    revoke: str
    userinfo: str
    gmail: str
    calendar: str
    drive: str


REAL = Endpoints(auth='https://accounts.google.com/o/oauth2/v2/auth', token='https://oauth2.googleapis.com/token',
                 revoke='https://oauth2.googleapis.com/revoke',
                 userinfo='https://openidconnect.googleapis.com/v1/userinfo',
                 gmail='https://gmail.googleapis.com/gmail/v1/users/me',
                 calendar='https://www.googleapis.com/calendar/v3', drive='https://www.googleapis.com/drive/v3')


def _local(base: str) -> bool:
    try:
        return urlsplit(base).hostname in ('127.0.0.1', 'localhost', '::1')
    except ValueError:
        return False


def endpoints() -> Endpoints:
    base = (os.getenv('KALMEX_GOOGLE_BASE') or '').rstrip('/')
    if base and _local(base):
        return Endpoints(auth=f'{base}/o/oauth2/v2/auth', token=f'{base}/token', revoke=f'{base}/revoke',
                         userinfo=f'{base}/v1/userinfo', gmail=f'{base}/gmail/v1/users/me',
                         calendar=f'{base}/calendar/v3', drive=f'{base}/drive/v3')
    return REAL


def _client():
    import httpx
    return httpx.Client(verify=tls(), timeout=TIMEOUT, follow_redirects=False)


def _json(r) -> dict:
    try:
        body = r.json()
        return body if isinstance(body, dict) else {}
    except ValueError:
        return {}


# Why a Google API refused a request (the Gmail API's error guide, read 26 Oct 2026, and Google's API error
# model): the `reason` of each entry of error.errors, the `reason` of an ErrorInfo in error.details, the status
SCOPE_REASONS = {'insufficientPermissions', 'ACCESS_TOKEN_SCOPE_INSUFFICIENT'}
RATE_REASONS = {'rateLimitExceeded', 'userRateLimitExceeded', 'dailyLimitExceeded', 'quotaExceeded',
                'RATE_LIMIT_EXCEEDED', 'RESOURCE_EXHAUSTED'}
DISABLED_REASONS = {'accessNotConfigured', 'SERVICE_DISABLED', 'API_DISABLED'}
POLICY_REASONS = {'domainPolicy'}
# lasting refusals of a refresh that signing in again does not fix (Google's OAuth 2.0 error codes)
REFRESH_PROBLEMS = {'admin_policy_enforced': 'blocked_by_admin', 'unauthorized_client': 'app_refused',
                    'deleted_client': 'app_refused', 'invalid_client': 'app_refused',
                    'org_internal': 'blocked_by_admin', 'disabled_client': 'app_refused'}


def refusal(status: int, body) -> str:
    """The reason code of a Google API's refusal: 'scope_missing' (a permission is gone: lost access) or one of
    base.PROBLEMS (a rate limit, the API switched off for the platform's app, an administrator's policy, the
    provider not answering). Only a missing permission means the person must reconnect."""
    err = body.get('error') if isinstance(body, dict) and isinstance(body.get('error'), dict) else {}
    reasons = {str(e.get('reason') or '') for e in (err.get('errors') or []) if isinstance(e, dict)}
    reasons |= {str(d.get('reason') or '') for d in (err.get('details') or []) if isinstance(d, dict)}
    reasons.add(str(err.get('status') or ''))
    message = str(err.get('message') or '').lower()
    if status == 403:
        if reasons & SCOPE_REASONS or 'insufficient authentication scopes' in message:
            return 'scope_missing'
        if reasons & RATE_REASONS or 'rate limit' in message:
            return 'rate_limited'
        if reasons & POLICY_REASONS:
            return 'blocked_by_admin'
        if reasons & DISABLED_REASONS or 'has not been used in project' in message:
            return 'api_disabled'
        return 'provider_refused'
    if status == 429:
        return 'rate_limited'
    return 'provider_unavailable'


REFUSAL_DETAIL = {
    'scope_missing': 'a permission Kalmex needs was taken away',
    'rate_limited': 'Google is limiting how often Kalmex may ask; Kalmex tries again later',
    'api_disabled': "the Google service is switched off for Kalmex's app; Kalmex's team must switch it on",
    'blocked_by_admin': "the account's administrator does not allow Kalmex",
    'app_refused': "Google refused Kalmex's app",
    'provider_refused': 'Google refused the request',
    'provider_unavailable': 'Google did not answer',
}


def _id_claims(id_token: str) -> dict:
    """The claims of the ID token the token endpoint returned over TLS (OpenID Connect allows using it
    without checking its signature when it comes straight from the token endpoint); aud is checked."""
    try:
        body = id_token.split('.')[1]
        return json.loads(base64.urlsafe_b64decode(body + '=' * (-len(body) % 4)))
    except (IndexError, ValueError):
        return {}


class GoogleAdapter(ConnectionAdapter):
    provider = 'google'
    label = 'Google'
    services = {
        'mail': Service('mail', 'Gmail: read mail', (GMAIL_READ,)),
        'drafts': Service('drafts', 'Gmail: write reply drafts', (GMAIL_COMPOSE,)),
        'calendar': Service('calendar', 'Google Calendar', (CALENDAR,)),
        # no Drive in Core 0: no tool reads or writes files there, so the permission is never asked (release review, 20 Dec)
    }
    identity_scopes = IDENTITY
    revocable = True

    def of_server(self) -> bool:
        return all(os.getenv(name, '').strip() for name in APP)

    def own_app(self) -> bool:
        """On an own server a business may bring its own Google app; the server's, when it has one, goes first."""
        return os.getenv('KALMEX_SELF_HOST') == '1' and not self.of_server()

    def alone(self, kept) -> bool:
        """Whether this access was given to an app of the business's own: ending it ends no other business's."""
        return _unpack(kept)[1] is not None

    def app_of(self, kept):
        """Signing in again to an account goes through the account's own app."""
        return _using(_unpack(kept)[1])

    def _credentials(self) -> tuple[str, str]:
        if app := _app.get():
            return app
        if self.own_app() and (mine := business()):
            from services.connections import connection
            return tuple((connection(name, workspace_id=mine) or '').strip() for name in APP)
        return tuple(os.getenv(name, '').strip() for name in APP)

    def setup(self) -> dict | None:
        """What the Connect Google page needs, for whoever may change it: never the secret."""
        if not self.own_app():
            return None
        cid, secret = self._credentials()
        return {'redirect': redirect_uri(), 'id': cid, 'secret_set': bool(secret)}

    def configured(self) -> tuple[bool, str]:
        cid, secret = self._credentials()
        if not cid or not secret:
            return False, 'Google is not set up on this server yet (GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET)'
        if not redirect_uri():
            return False, "the backend's public address is not set on this server (KALMEX_BACKEND_URL)"
        return True, ''

    def authorize_url(self, *, state, code_challenge, scopes, redirect_uri, login_hint=''):
        cid, _ = self._credentials()
        if not cid:
            raise NotConfigured(self.configured()[1])
        params = {'client_id': cid, 'redirect_uri': redirect_uri, 'response_type': 'code', 'scope': ' '.join(scopes),
                  'access_type': 'offline', 'prompt': 'select_account consent', 'state': state, 'code_challenge': code_challenge,
                  'code_challenge_method': 'S256',
                  # incremental authorization (Google's web server flow, read 7 Dec 2026): the new tokens also cover
                  # every scope the account granted this app before, and the token response's `scope` lists them all
                  'include_granted_scopes': 'true'}
        if login_hint:
            params['login_hint'] = login_hint
        return endpoints().auth + '?' + urlencode(params)

    def _token_call(self, data: dict) -> dict:
        cid, secret = self._credentials()
        if not cid or not secret:
            raise NotConfigured(self.configured()[1])
        import httpx
        try:
            with _client() as c:
                r = c.post(endpoints().token, data={**data, 'client_id': cid, 'client_secret': secret},
                           headers={'Accept': 'application/json'})
        except httpx.HTTPError as exc:
            raise ProviderUnavailable(f'Google did not answer ({type(exc).__name__})') from None
        body = _json(r)
        if r.status_code == 200 and body.get('access_token'):
            return body
        error = str(body.get('error') or '')
        if r.status_code in (400, 401) and error:
            return {'_error': error, '_status': r.status_code, '_description': str(body.get('error_description') or '')[:200]}
        raise ProviderUnavailable(f'Google answered {r.status_code}',
                                  'rate_limited' if r.status_code == 429 else 'provider_unavailable')

    def _grant(self, body: dict, fallback_scopes=()) -> Grant:
        expires = datetime.now(timezone.utc) + timedelta(seconds=max(60, int(body.get('expires_in') or 3599)) - 30)
        scopes = tuple(str(body.get('scope') or '').split()) or tuple(fallback_scopes)
        account_id = account_name = ''
        if body.get('id_token'):
            claims = _id_claims(body['id_token'])
            cid, _ = self._credentials()
            if claims.get('aud') == cid and claims.get('iss') in ('https://accounts.google.com', 'accounts.google.com'):
                account_id, account_name = str(claims.get('sub') or ''), str(claims.get('email') or '')
        return Grant(access_token=body['access_token'], expires_at=expires, scopes=scopes,
                     refresh_token=body.get('refresh_token') or None, account_id=account_id, account_name=account_name)

    def exchange(self, *, code, code_verifier, redirect_uri):
        body = self._token_call({'grant_type': 'authorization_code', 'code': code, 'code_verifier': code_verifier,
                                 'redirect_uri': redirect_uri})
        if '_error' in body:
            if body['_error'] == 'invalid_client' and self.own_app():
                raise ConnectFailed('own_app_refused', 'Google did not accept the ID or the secret of this app', 409)
            if body['_error'] == 'invalid_client':
                raise NotConfigured('Google refused the platform app (invalid_client): check the client id and secret')
            raise ConnectFailed('code_refused', 'Google did not accept the sign-in (it may have been used already); '
                                'start again from Connections', 409)
        grant = self._grant(body)
        if not grant.account_id:
            grant.account_id, grant.account_name = self._who(grant.access_token)
        if not grant.account_id:
            raise ConnectFailed('no_account', 'Google did not say which account signed in', 502)
        if grant.refresh_token and (_app.get() or self.own_app()):          # an account keeps the app it was signed in with
            grant.refresh_token = _pack(grant.refresh_token, self._credentials())
        return grant

    def _who(self, access_token: str) -> tuple[str, str]:
        import httpx
        try:
            with _client() as c:
                r = c.get(endpoints().userinfo, headers={'Authorization': f'Bearer {access_token}'})
        except httpx.HTTPError:
            return '', ''
        body = _json(r) if r.status_code == 200 else {}
        return str(body.get('sub') or ''), str(body.get('email') or '')

    def refresh(self, refresh_token):
        token, app = _unpack(refresh_token)
        if not token:
            raise NeedsReconnect('revoked_or_expired', 'The access that was kept can not be read')
        with _using(app):
            grant = self._refresh(token)
            if (app or self.own_app()) and (grant.refresh_token or not app):
                grant.refresh_token = _pack(grant.refresh_token or token, self._credentials())
            return grant

    def _refresh(self, refresh_token):
        body = self._token_call({'grant_type': 'refresh_token', 'refresh_token': refresh_token})
        if '_error' in body:
            if body['_error'] == 'invalid_grant':
                raise NeedsReconnect('revoked_or_expired', 'Google says the access was removed or has expired')
            reason = REFRESH_PROBLEMS.get(body['_error'], 'provider_refused')
            raise ProviderUnavailable(f"{REFUSAL_DETAIL[reason]} ({body['_error'][:40]})", reason)
        return self._grant(body)

    def probe(self, access_token, services=()):
        """Who am I (the grant still works), then one cheap read of each service asked (a permission taken back or a
        service's rules changed show here, at the scheduled check). A missing permission is the service's own: the
        other services are still read, and the answer names every service refused for it."""
        import httpx
        ep = endpoints()
        checks = [('identity', ep.userinfo, {})]
        if 'mail' in services:
            checks.append(('mail', f'{ep.gmail}/profile', {}))
        if 'drafts' in services:
            checks.append(('drafts', f'{ep.gmail}/drafts', {'maxResults': '1'}))
        if 'calendar' in services:
            checks.append(('calendar', f'{ep.calendar}/calendars/primary/events', {'maxResults': '1'}))
        forbidden, details = [], []
        try:
            with _client() as c:
                for name, url, params in checks:
                    r = c.get(url, headers={'Authorization': f'Bearer {access_token}'}, params=params)
                    if r.status_code == 401:
                        return Probe('unauthorized', f'{name}: Google answered 401')
                    if r.status_code != 200:
                        reason = refusal(r.status_code, _json(r))
                        detail = f'{name}: {REFUSAL_DETAIL[reason]} ({r.status_code})'
                        if reason == 'scope_missing' and name != 'identity':
                            forbidden.append(name)
                            details.append(detail)
                            continue
                        return Probe('unavailable', detail, reason if reason != 'scope_missing' else 'provider_refused')
        except httpx.HTTPError as exc:
            return Probe('unavailable', f'Google did not answer ({type(exc).__name__})', 'provider_unavailable')
        if forbidden:
            return Probe('forbidden', '; '.join(details), 'scope_missing', tuple(forbidden))
        return Probe('ok')

    def revoke(self, token):
        import httpx
        token, _ = _unpack(token)
        if not token:
            return Revoke('already_invalid', 'The access that was kept can not be read')
        try:
            with _client() as c:
                r = c.post(endpoints().revoke, data={'token': token},
                           headers={'Content-Type': 'application/x-www-form-urlencoded'})
        except httpx.HTTPError as exc:
            return Revoke('unreachable', f'Google did not answer ({type(exc).__name__})')
        if r.status_code == 200:
            return Revoke('revoked')
        if r.status_code == 400 and _json(r).get('error') in ('invalid_token', 'invalid_request'):
            return Revoke('already_invalid', 'Google says the token was already invalid')
        return Revoke('unreachable', f'Google answered {r.status_code}')
