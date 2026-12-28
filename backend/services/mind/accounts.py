"""With which Google account a Google site opens. A browser holds several accounts and gives a plain address to the first of them,
which can be one Kalmex does not know. So a site of sites.json with `account` opens as the connected account, the way a mail does
(mail.url): of several the one Kalmex used last for that service, else the first connected. With none it opens as it stands.

Nothing that was read has a say here: the accounts are the rows of Connections this person may see, "used last" is a card that was
carried out, and the address belongs to Google by sites.json, so the account's name goes nowhere else."""
from __future__ import annotations

import asyncio
import logging
from urllib.parse import quote

from services.agent.trusted_links import address_of
from services.connectors import google_tools, store
from services.mind import openable, places

logger = logging.getLogger(__name__)
# the cards that use an account, and the field of a card that names it
USED = {'mail': (('send_draft', 'save_draft'), 'from'), 'calendar': (('add_calendar_block',), 'calendar')}


def last_used(client, workspace_id: str, person_id: str, service: str) -> str:
    """The account of this person's newest carried out card that used this service and named one."""
    if service not in USED:
        return ''
    tools, field = USED[service]
    rows = (client.table('kalmex_chat_approvals').select('payload').eq('user_id', workspace_id).eq('author_id', person_id)
            .eq('kind', 'mind.act').eq('status', 'done').in_('payload->>tool', list(tools)).not_.is_(f'payload->content->>{field}', 'null')
            .order('finished_at', desc=True).limit(1).execute().data or [])
    return str(rows[0]['payload']['content'][field]) if rows else ''


def _rows(client, workspace_id: str, person_id: str) -> list[dict]:
    """The Google accounts this person may see, as the Connections window shows them: an owner's are no colleague's to read."""
    from services.tenancy import author_role_now
    rows = [r for r in store.rows(workspace_id, 'google', client=client) if '@' in store.called(r)]
    role = author_role_now(workspace_id, person_id, client) if rows else None
    return [r for r in rows if store.visible(r, role, person_id)]


def _ways(client, workspace_id: str, person_id: str, site: dict, rows: list[dict] | None = None) -> list[tuple[str, str]]:
    """(address, the account it opens as) of this site, the one to open first. The plain address names no account."""
    home = (address_of(site['address']).text(), '')
    if 'account' not in site or not (rows := _rows(client, workspace_id, person_id) if rows is None else rows):
        return [home]
    service, at = site['account']['of'], site['account']['at']
    # an account that is connected for other services alone is the person's own all the same
    held = google_tools.read_from(rows, service) or sorted(rows, key=lambda r: r.get('status') != 'connected')
    mine = {store.called(r).casefold() for r in held if str(r.get('created_by') or person_id) == str(person_id)}      # older rows name nobody
    names = list(dict.fromkeys(map(store.called, held)))
    last = last_used(client, workspace_id, person_id, service).casefold() if len(names) > 1 else ''
    names.sort(key=lambda n: n.casefold() != last)
    way = [(address_of(f'{at}?authuser={quote(n, safe="")}').text(), n) for n in names]
    # an owner sees a colleague's accounts too; their own open first, and a colleague's never by itself
    return [*(w for w in way if w[1].casefold() in mine), home, *(w for w in way if w[1].casefold() not in mine)]


async def ways(ctx, site: dict) -> list[tuple[str, str]]:
    try:
        return await asyncio.to_thread(_ways, ctx.client, ctx.workspace_id, ctx.person_id, site)
    except Exception as exc:  # noqa: BLE001 - the site still opens, as with no account
        logger.warning('the account of a site was not read (%s)', type(exc).__name__)
        return [(address_of(site['address']).text(), '')]


async def opened_as(ctx, address: str) -> tuple[str, str]:
    """(the address to open for this one, the account it opens as). Only the front page of a site with an account changes: an
    address with a path or a query of its own already says what it wants."""
    site = openable.front(address_of(address))
    if site is None or 'account' not in site:
        return address, ''
    way = (await ways(ctx, site))[0]
    return way if way[1] else (address, '')


def for_screen(client, workspace_id: str, person_id: str) -> dict:
    """What the screen needs to open a site or a page of Kalmex in the very press that sends "open youtube" or "open settings"
    (openable.alone, places.alone): the names, and the one address each site opens at for this person. `several`: the account used
    last can change with a card, so the screen asks again."""
    rows = _rows(client, workspace_id, person_id)
    return {'alone': openable.ALONE, 'longest': openable.LONGEST, **places.for_screen(), 'several': len(rows) > 1, 'sites': [
        {'names': site['names'], 'address': _ways(client, workspace_id, person_id, site, rows)[0][0]} for site in openable.SITES]}
