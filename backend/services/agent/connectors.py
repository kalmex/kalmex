"""What a connected account answers, and what an approved card does outside the chat's own tables.

    act(tool, content, key, ctx)     carry one out: a calendar block, a customer, a tool a developer added. `key` is the action's own:
                                     it is done at most once
    entry_made(key, ctx)             the calendar entry an earlier run under this key made, None when there is none
    google_problem(ctx, service, w)  around a call to Google: its failure as the sentence the chat says
    said(exc, service, undone)       that sentence of an account that failed at use

A connection the business does not have is a `NotConnected`, which is said plainly; an account that failed is a `ConnectionProblem`; any
other refusal is a `ToolFailed`.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from services.agent import custom_tools
from services.agent.tool_context import ToolContext as ToolContext

NO_CALENDAR = 'Connect Google Calendar to block time.'
SEARCH_OFF = 'Web search is not available right now.'
SEARCH_NEEDS_KEY = 'Web search needs an Anthropic or OpenAI key. An owner or admin can add one in AI models.'


class NotConnected(Exception):
    """The business has no connection for this tool (said plainly to the person)."""


class ToolFailed(Exception):
    """The connection answered with an error (the receipt says the part failed and why)."""


class ConnectionProblem(ToolFailed):
    """A connected account could not be used."""


def said(exc, service: str, undone: str = '') -> str:
    """The sentence of an account that failed at use, '' when the error names none. A read that could not be done is never an empty
    result, and the sentence says so; of an action it says what was not done (`undone`). Signing in again helps for lost access only, so
    nothing else asks for it."""
    from services.connectors import chat
    from services.connectors.base import ConnectionNeedsReconnect
    if getattr(exc, 'info', None) is None:
        return ''
    kind = 'needs_reconnect' if isinstance(exc, ConnectionNeedsReconnect) else 'unavailable'
    return chat.sentence({**exc.info.as_dict(), 'kind': kind, 'service': service}, service, undone) + ('' if undone else ' This is not an empty result.')


@asynccontextmanager
async def google_problem(ctx, service, not_connected, undone=''):
    from services.connectors.base import ConnectorError
    try:
        yield
    except ConnectorError as exc:
        if line := said(exc, service, undone):
            raise ConnectionProblem(line) from None
        raise NotConnected(not_connected) from None


async def act(tool: str, content: dict, key: str, ctx: ToolContext) -> dict:
    from services.chat_text import cut
    ctx.require_client()
    if added := next((t for t in custom_tools.TOOLS if t.wire_name == tool), None):
        return await custom_tools.act(added, content, key, ctx)
    if tool == 'save_customer':
        content = {k: cut(str(v).strip(), 4000 if k == 'notes' else 400) for k, v in content.items()
                   if k in ('id', 'version', 'name', 'company', 'phone', 'email', 'address', 'notes') and v not in (None, '')}
        if not content.get('name'):
            raise ToolFailed('A customer needs a name.')
        if len(content.get('notes') or '') > 1000:     # the card shows at most 2,000 characters: nothing unseen is saved
            raise ToolFailed('The notes are too long for a card. Add them in the Customers window.')
        made = await asyncio.to_thread(_save_customer, ctx, content)
        if not made.get('customer_id'):
            raise RuntimeError('not confirmed')
        return made
    if tool == 'add_calendar_block':
        from services.connectors import calendar
        title = cut(str(content.get('title') or '').strip(), 200)
        if not title:
            raise ToolFailed('A calendar block needs a title.')
        async with google_problem(ctx, 'calendar', NO_CALENDAR, 'nothing was added'):
            return await calendar.add_event(ctx, {**content, 'title': title}, key)
    raise ToolFailed('Kalmex cannot do this yet, so nothing was done.')


async def entry_made(key: str, ctx: ToolContext) -> dict | None:
    from services.connectors import calendar
    async with google_problem(ctx, 'calendar', NO_CALENDAR):
        return await calendar.find_event(ctx, key)


def _save_customer(ctx: ToolContext, content: dict) -> dict:
    """Add a customer, or change the one named by `id`, as the approved card says. A phone number or an email a customer
    already holds is not written twice: the answer names that customer (`saved: already_there`)."""
    from services import customers
    fields = {k: content[k] for k in customers.FIELDS if content.get(k) not in (None, '')}
    try:
        if content.get('id'):
            # the card named this customer as it stood then (`version`); one made without it says so by the name
            held = customers.get(ctx.client, ctx.workspace_id, str(content['id']))
            version = content.get('version')
            if version:
                if held['updated_at'] != version and customers.holds(ctx.client, ctx.workspace_id, held, fields):
                    return {'customer_id': held['id'], 'name': held['name'], 'saved': 'changed'}      # written before a server stop
            elif ' '.join(held['name'].casefold().split()) != ' '.join(fields.pop('name').casefold().split()):
                raise ToolFailed('The customer on the card is not the saved one, so nothing was changed.')
            if not fields:
                return {'customer_id': held['id'], 'name': held['name'], 'saved': 'already_there'}
            row = customers.change(ctx.client, ctx.workspace_id, str(content['id']), fields, version)
            return {'customer_id': row['id'], 'name': row['name'], 'saved': 'changed'}
        made = customers.add(ctx.client, ctx.workspace_id, fields, approver=ctx.person_id)
    except customers.Invalid as exc:
        if (exc.field, exc.reason) == ('phone', 'country'):
            raise ToolFailed('The phone number has no country code and this business has no country yet. Give the number '
                             'with its code, like +1, or choose the country in Settings.') from None
        raise ToolFailed(f'The customer was not saved: {customers.why(exc, fields.get(exc.field))}.') from None
    except customers.Changed:
        raise ToolFailed('The customer changed since this card was made, so nothing was changed. Check it and ask again.') from None
    except customers.Missing:
        raise ToolFailed('That customer is not there any more, so nothing was changed.') from None
    except customers.Refused:
        raise ToolFailed('Only an owner or admin can change customers, so nothing was saved.') from None
    if not made['added']:
        row = made['existing']
        return {'customer_id': row['id'], 'name': row['name'], 'saved': 'already_there', 'same': row['same']}
    return {'customer_id': made['customer']['id'], 'name': made['customer']['name'], 'saved': 'added'}
