"""The adapter contract of the connection framework.

One adapter per provider (services/connectors/google.py, later Meta, LinkedIn ...). Built on the idea of
services/social_platforms.py: a screen renders from what the adapter reports, a capability is "active" only
when the code and the configuration are really there, and a refusal is a structured answer, never a crash
or an empty success. docs/evidence/s23/ADAPTER-CONTRACT.md compares the two.

An adapter never stores, caches or logs a token: the framework hands tokens in from the vault and stores
what the adapter returns (services/connectors/store.py).

    class ConnectionAdapter:
        configured()                     -> (bool, reason)   the platform's app credentials are set
        authorize_url(state, code_challenge, scopes, redirect_uri, login_hint) -> str
        exchange(code, code_verifier, redirect_uri) -> Grant
        refresh(refresh_token)           -> Grant, or raises NeedsReconnect / ProviderUnavailable (with a reason)
        probe(access_token, services)    -> Probe   ok | unauthorized | forbidden | unavailable, and a reason
        revoke(token)                    -> Revoke  revoked | already_invalid | unsupported | unreachable

One account, several services (S10 - GOOGLE-SCOPES-MERGE, 7 Dec 2026; one rule for every provider with several
services on one account: Google now, Microsoft next):
  - what an account has granted is what the provider's token response confirms (Grant.scopes), stored whole at every
    sign-in; the sign-in asks the provider to include the earlier grants (authorize_url), so a second service
    connected later adds to the first instead of replacing it;
  - each service's state follows its own scopes (service_state): a service whose scopes are not granted needs
    reconnecting, and a reconnect asks only for it; the other services of the account keep working. The account's
    own status (the row's status) is only about the account: refused grant, a token refused, the provider's problems.

Reason codes. Lost access, which only the person can fix by signing in again,
shows "Needs reconnecting" and a Reconnect button: LOST_ACCESS. Everything else is a problem Kalmex or the
provider must clear (a rate limit, the provider's API switched off for the platform's app, an administrator's
policy, the provider not answering): counted, "Problem" from the third in a row, never a Reconnect button.

The adapters' methods are blocking (httpx.Client); the framework runs them off the event loop.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


RETURN_PATH = '/connections/oauth/return'

# lost access: needs reconnecting (Reconnect shown). The account itself (the grant refused, a token refused again):
# every service of the connection; a permission of one service (its scopes not granted): that service only.
LOST_ACCESS = ('revoked_or_expired', 'scope_missing', 'unauthorized', 'no_token')
SERVICE_LOST = ('scope_missing',)
ACCOUNT_LOST = tuple(r for r in LOST_ACCESS if r not in SERVICE_LOST)
# problems: counted, never a Reconnect button
PROBLEMS = ('provider_unavailable', 'rate_limited', 'api_disabled', 'blocked_by_admin', 'app_refused',
            'provider_refused', 'storage_unavailable')


# The business a provider is asked for, where no request says it (a token renewed in the background).
_business: ContextVar[str] = ContextVar('connector_business', default='')


@contextmanager
def for_business(workspace_id):
    token = _business.set(str(workspace_id or ''))
    try:
        yield
    finally:
        _business.reset(token)


def business() -> str:
    from services.tenancy import current_workspace_id
    return _business.get() or str(current_workspace_id() or '')


def redirect_uri() -> str:
    """Where every provider sends the person back: the backend's public address (KALMEX_BACKEND_URL)
    plus /connections/oauth/return. That route only hands the answer on to the web app."""
    import os
    base = (os.getenv('KALMEX_BACKEND_URL') or '').rstrip('/')
    return f'{base}{RETURN_PATH}' if base else ''


class ConnectorError(Exception):
    """Base of every connection framework error."""


class NotConfigured(ConnectorError):
    """The platform's app for this provider is not set up on this server (client id, secret, address)."""


class NeedsReconnect(ConnectorError):
    """The provider refused the grant itself (revoked, expired, a permission declined): only the person can
    fix it, by signing in again. `reason` is a short code, `detail` a sentence without any token."""

    def __init__(self, reason: str, detail: str = ''):
        super().__init__(detail or reason)
        self.reason, self.detail = reason, detail


class ProviderUnavailable(ConnectorError):
    """The provider could not be reached, limited Kalmex or refused for a reason signing in again does not fix
    (`reason`, one of PROBLEMS); the grant is probably fine."""

    def __init__(self, detail: str = '', reason: str = 'provider_unavailable'):
        super().__init__(detail or 'the provider did not answer')
        self.detail = detail or 'the provider did not answer'
        self.reason = reason if reason in PROBLEMS else 'provider_unavailable'


class ConnectFailed(ConnectorError):
    """A sign-in could not be finished (a used or wrong code, another account, the person said no)."""

    def __init__(self, code: str, detail: str = '', status: int = 409):
        super().__init__(detail or code)
        self.code, self.detail, self.status = code, detail or code, status


@dataclass(frozen=True)
class ConnectionInfo:
    """What a caller and a screen may know about one connection: never a token."""
    id: str
    provider: str
    label: str
    account_name: str
    status: str
    reason: str = ''
    detail: str = ''

    def as_dict(self) -> dict:
        return {'connection_id': self.id, 'provider': self.provider, 'label': self.label,
                'account_name': self.account_name, 'state': self.status, 'reason': self.reason,
                'detail': self.detail}


class ConnectionNeedsReconnect(ConnectorError):
    """Raised to the code that wanted to use a connection: it needs reconnecting (never an empty result)."""

    def __init__(self, info: ConnectionInfo):
        super().__init__(f'the {info.provider} connection "{info.label}" needs reconnecting'
                         + (f' ({info.detail})' if info.detail else ''))
        self.info = info


class ConnectionUnavailable(ConnectorError):
    """Raised to the code that wanted to use a connection: the provider could not be reached just now."""

    def __init__(self, info: ConnectionInfo):
        super().__init__(f'the {info.provider} connection "{info.label}" could not reach the provider'
                         + (f' ({info.detail})' if info.detail else ''))
        self.info = info


class NotConnected(ConnectorError):
    """No connection of this business holds the service asked for."""

    def __init__(self, provider: str, service: str):
        super().__init__(f'no {provider} account with {service} is connected to this business')
        self.provider, self.service = provider, service


@dataclass(frozen=True)
class Service:
    key: str                    # 'mail'
    label: str                  # 'Gmail (read mail)'
    scopes: tuple[str, ...]     # what the provider must grant for it


@dataclass
class Grant:
    access_token: str = field(repr=False)
    expires_at: datetime
    scopes: tuple[str, ...]
    refresh_token: Optional[str] = field(default=None, repr=False)
    account_id: str = ''
    account_name: str = ''


@dataclass(frozen=True)
class Probe:
    outcome: str                # ok | unauthorized | forbidden (a permission of some services gone) | unavailable
    detail: str = ''
    reason: str = ''            # forbidden: 'scope_missing'; unavailable: one of PROBLEMS
    services: tuple[str, ...] = ()   # forbidden: the services the provider refused for a missing permission


# A service losing a scope does not make its account need reconnecting.
_CHECK_STATES = {
    # Stored status:     ok           unavailable (<3)  unavailable (3+)  refused           lost scope
    'connected':       ('connected', 'connected',      'error',           'needs_reconnect', 'connected'),
    'error':           ('connected', 'error',          'error',           'needs_reconnect', 'connected'),
    'needs_reconnect': ('connected', 'needs_reconnect','needs_reconnect', 'needs_reconnect', 'connected'),
}
_OK, _UNAVAILABLE, _OUTAGE, _REFUSED, _LOST_SCOPE = range(5)


def checked_account_status(status: str, result: str, failures: int) -> str:
    column = {'ok': _OK, 'refused': _REFUSED, 'lost_scope': _LOST_SCOPE,
              'unavailable': _OUTAGE if failures >= 3 else _UNAVAILABLE}[result]
    return _CHECK_STATES[status][column]


def account_state(row: dict) -> tuple[str, str, str]:
    """Project a stored check result into the account's (status, reason, detail)."""
    status, reason = str(row.get('status') or ''), str(row.get('status_reason') or '')
    detail = str(row.get('status_detail') or '')
    if status not in _CHECK_STATES:
        return status, reason, detail

    failures = int(row.get('failures') or 0)
    if status == 'needs_reconnect' and reason in SERVICE_LOST:
        if not failures:
            return checked_account_status(status, 'lost_scope', failures), '', ''
        # The database keeps the legacy status and reason during outages but counts them.
        status = checked_account_status(status, 'lost_scope', 0)
        reason, detail = '', ''
    if status == 'needs_reconnect':
        result = 'refused'
    elif failures or status == 'error':
        result = 'unavailable'
    else:
        result = 'ok'
    shown = checked_account_status(status, result, failures)
    if shown == 'error' and not reason:
        reason = 'provider_unavailable'
    return shown, reason, detail


def account_lost(row: dict) -> bool:
    """Only signing in again fixes the account itself (every service of it)."""
    return account_state(row)[0] == 'needs_reconnect'


@dataclass(frozen=True)
class Revoke:
    outcome: str                # revoked | already_invalid | unsupported | unreachable
    detail: str = ''


class ConnectionAdapter:
    provider: str = ''
    label: str = ''
    services: dict[str, Service] = {}
    identity_scopes: tuple[str, ...] = ()
    revocable: bool = False

    def configured(self) -> tuple[bool, str]:
        return False, 'not built'

    def scopes_for(self, services) -> list[str]:
        out = list(self.identity_scopes)
        for key in services:
            for scope in self.services[key].scopes:
                if scope not in out:
                    out.append(scope)
        return out

    def missing(self, services, granted) -> list[str]:
        """The services whose scopes the provider did not grant (a person may decline one at the consent)."""
        have = set(granted or ())
        return [key for key in services if key in self.services
                and not all(s in have for s in self.services[key].scopes)]

    def service_state(self, row: dict, service: str) -> tuple[str, str, str]:
        """(status, reason, detail) of one service of a connection: the account's own state when the account is lost;
        needs reconnecting when the service's scopes are not granted; else the account's state."""
        status, reason, detail = account_state(row)
        if status == 'needs_reconnect':
            return status, reason, detail
        if self.missing([service], row.get('scopes') or ()):
            return 'needs_reconnect', 'scope_missing', ''
        return status, reason, detail

    def service_states(self, row: dict) -> dict[str, dict]:
        """{service: {status, reason}} for every service the connection holds: what a screen and the chat show."""
        out = {}
        for key in row.get('services') or ():
            if key in self.services:
                status, reason, _ = self.service_state(row, key)
                out[key] = {'status': status, 'reason': reason}
        return out

    def to_reconnect(self, row: dict) -> list[str]:
        """What a reconnect asks for: every service when the account itself is lost, else the services whose scopes
        are not granted (the provider includes the earlier grants), else every service (a renewal)."""
        held = [s for s in (row.get('services') or []) if s in self.services]
        if account_lost(row):
            return held
        return self.missing(held, row.get('scopes') or ()) or held

    def authorize_url(self, *, state: str, code_challenge: str, scopes, redirect_uri: str, login_hint: str = '') -> str:
        """The provider's consent for `scopes`, asking it to include what the account granted this app before (so the
        token response confirms the whole grant, not only this sign-in's part)."""
        raise NotConfigured(f'{self.provider}: not built')

    def alone(self, kept: str) -> bool:
        """Whether a kept lasting token was given to an app of this business alone. Most providers have one app for all."""
        return False

    def app_of(self, kept: str):
        """The app a kept lasting token came from, for signing in to that account again. Most providers have one app: nothing to do."""
        return nullcontext()

    def exchange(self, *, code: str, code_verifier: str, redirect_uri: str) -> Grant:
        raise NotConfigured(f'{self.provider}: not built')

    def refresh(self, refresh_token: str) -> Grant:
        raise NotConfigured(f'{self.provider}: not built')

    def probe(self, access_token: str, services=()) -> Probe:
        return Probe('unavailable', 'not built')

    def revoke(self, token: str) -> Revoke:
        return Revoke('unsupported')
