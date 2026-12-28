"""The Google tools, connection selection and authenticated provider requests."""

import asyncio
import re
from urllib.parse import quote
from uuid import UUID

import httpx

from services.agent.connectors import ToolFailed
from services.connectors import flow, store, use
from services.connectors.base import ConnectionUnavailable, NotConnected
from services.connectors.google import REFUSAL_DETAIL, refusal
from services.private_account_access import require_owner

DRAFTS = 'drafts'

SERVICE = {
    'search_email': 'mail',
    'read_email': 'mail',
    'get_calendar': 'calendar',
    'get_free_busy': 'calendar',
    'add_calendar_block': 'calendar',
}
# the tools that write into the mailbox, by the permission they use: sending is what the compose permission (the drafts
# service) allows. Owner only, like the reads (OWNER_TOOLS is the one table of the tools of the connected accounts)
WRITES = {'send_email': DRAFTS}
OWNER_TOOLS = {**SERVICE, **WRITES}


def owner_only() -> str:
    from services.brain.words import words
    return words('ability.way.owner_only')


def allowed(ctx, service: str, holds=None) -> str | None:
    try:
        require_owner(ctx.workspace_id, service, person_id=ctx.person_id or '')
    except PermissionError:
        return 'owner_only'
    if not flow.flag_on(ctx.workspace_id) or not (holds or use.holds)(ctx.workspace_id, 'google', service):
        return 'not_connected'
    return None


def require(ctx, service: str) -> None:
    reason = allowed(ctx, service)
    if reason == 'owner_only':
        raise ToolFailed(owner_only())
    if reason:
        raise NotConnected('google', service)


def read_from(rows: list, service: str) -> list[dict]:
    """Of the business's Google connections, the ones the tools of this service read: every one that holds it, those
    whose service is connected first (use.state: its own scopes, not another service's). The one rule for the tools
    (connections below) and the Connections window (registry `reads`)."""
    held = [row for row in rows if service in (row.get('services') or ())]
    return sorted(held, key=lambda row: use.state(row, service) != 'connected')


def write_to(rows: list, service: str) -> dict | None:
    """The one connection an acting tool of this service writes to (a calendar block): the first connected by time,
    so a failure that changes a connection's health never moves the target. The one rule for the tools
    (calendar._calendar) and the Connections window (registry `writes`)."""
    held = read_from(rows, service)
    return min(held, key=lambda row: (str(row.get('created_at') or ''), str(row['id']))) if held else None


def connections(ctx, service: str) -> list[dict]:
    require(ctx, service)
    rows = read_from(store.rows(ctx.workspace_id, 'google'), service)
    if not rows:
        raise NotConnected('google', service)
    return rows


def qualify(connection_id, google_id: str) -> str:
    return f'{connection_id}:{google_id}'


def parse(qualified: str, ctx) -> tuple[dict, str]:
    connection_id, _, google_id = qualified.partition(':')
    try:
        connection_id = str(UUID(connection_id))
    except ValueError:
        raise ToolFailed('Use the e-mail id returned by a mailbox read.') from None
    if not re.fullmatch(r'[\w-]+', google_id, re.ASCII):
        raise ToolFailed('Use the e-mail id returned by a mailbox read.')
    row = store.row(ctx.workspace_id, connection_id)
    if not row or row.get('provider') != 'google':
        raise ToolFailed('The e-mail id could not be found in this business.')
    return row, google_id


def path_id(value: str) -> str:
    return quote(str(value), safe='')


class GoogleRequest:
    def __init__(self, ctx, row: dict, service: str, *, background: bool = False):
        """`background`: nobody pressed for it. "Too many" then is our own pace and no fault of the account."""
        self.background = background
        if service not in (row.get('services') or ()):
            raise NotConnected('google', service)
        self.ws, self.row, self.service = ctx.workspace_id, row, service
        self.token = ''
        self._refresh = asyncio.Lock()

    async def open(self):
        self.token = await asyncio.to_thread(use.access_token, self.ws, self.row, service=self.service)
        return self

    @staticmethod
    def reason(response) -> str:
        try:
            body = response.json()
        except ValueError:
            body = {}
        return refusal(response.status_code, body)

    async def request(self, client, method, url, *, retry_auth=True, **kwargs):
        token = self.token
        response = await client.request(method, url, headers={'Authorization': f'Bearer {token}'}, **kwargs)
        if response.status_code == 401 and retry_auth:
            async with self._refresh:
                if self.token == token:
                    self.token = await asyncio.to_thread(use.unauthorized, self.ws, self.row, token, self.service)
            token = self.token
            response = await client.request(method, url, headers={'Authorization': f'Bearer {token}'}, **kwargs)
            if response.status_code == 401:
                await asyncio.to_thread(use.refused, self.ws, self.row, 'unauthorized',
                                        'Google keeps refusing the access token', self.service)
        if response.status_code == 403 and self.reason(response) == 'scope_missing':
            # a missing permission blocks only the service it belongs to: reading mail goes on without drafts
            await asyncio.to_thread(use.service_refused, self.ws, self.row, 'scope_missing',
                                    'a permission Kalmex needs was not given', self.service, token)
        return response

    async def fail(self, response, what: str):
        reason = self.reason(response) if response is not None else 'provider_unavailable'
        answer = f'Google answered {response.status_code}' if response is not None else 'Google did not answer'
        detail = f'{what}: {REFUSAL_DETAIL.get(reason, "Google did not answer")} ({answer})'
        if self.background and reason == 'rate_limited':
            raise ConnectionUnavailable(store.info({**self.row, 'status_reason': reason, 'status_detail': detail}))
        await asyncio.to_thread(use.unreachable, self.ws, self.row, detail, self.service, reason)

    async def checked(self, client, method, url, what, *, accept=(200,), **kwargs):
        try:
            response = await self.request(client, method, url, **kwargs)
        except httpx.HTTPError:
            await self.fail(None, what)
        if response.status_code not in accept:
            await self.fail(response, what)
        if response.is_success:
            await asyncio.to_thread(use.worked, self.ws, self.row)
        return response
