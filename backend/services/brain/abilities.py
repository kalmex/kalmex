"""What Kalmex can do for this person right now: which of its abilities work, and which accounts are connected.

    rows = await build(workspace_id, person_id)     [{key, status, reason_code}], and rows.accounts
        yes                                         it works
        needs_connection                            an account it needs is not connected
        switched_off                                owner_only, mode_off (What Kalmex may do), operator_off or paused

data/abilities.json is the other half: what a connected account lets Kalmex do, line by line, for the Connections window.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from services.agent import kinds

DATA = Path(__file__).with_name('data')
CONFIG = json.loads((DATA / 'abilities.json').read_bytes())
OWNER_ONLY = json.loads((DATA / 'en.json').read_bytes())['connected_accounts.owner_only']
# each ability: the kind of action it is (None: no switch of What Kalmex may do covers it), and the service of a connected account it needs
ABILITIES = {'read_email': ('read', 'mail'), 'calendar_read': ('read', 'calendar'), 'send_email': ('send', 'drafts'),
             'web_search': ('read', None), 'look_up': ('read', None), 'draft': ('draft', None),
             'create_task': ('record', None), 'customer_save': ('record', None),
             'read_image': (None, None), 'remember': (None, None), 'long_work': (None, None)}


class Rows(list):
    """The abilities, carrying the connected accounts read with them."""
    accounts: dict = {}


async def build(workspace_id, person_id) -> Rows:
    """Read fresh, each time: a switch or a connection that was changed a moment ago counts."""
    from services.agent import autonomy
    from services.feature_flags import flag_on
    from services.private_account_access import is_owner
    from services.supabase_client import get_supabase
    from services.tenancy import workspace_context
    with workspace_context(workspace_id, person_id=person_id):
        (settings, paused), missing, searches, connected, owner = await asyncio.gather(
            autonomy.ability_settings(workspace_id, get_supabase()), asyncio.to_thread(_missing, workspace_id, person_id),
            asyncio.to_thread(flag_on, 'agent_web_search', workspace_id), asyncio.to_thread(_connections, workspace_id),
            asyncio.to_thread(is_owner, workspace_id, person_id))
    rows = Rows({'key': key, **_state(key, owner=owner, modes=settings['modes'], paused=paused, missing=missing, searches=searches)}
                for key in ABILITIES)
    rows.accounts = connected_accounts(connected, owner=owner)
    return rows


def _state(key, *, owner, modes, paused, missing, searches) -> dict:
    kind, service = ABILITIES[key]
    why = ('owner_only' if service and not owner else
           'mode_off' if kind and modes.get(kind, kinds.KINDS[kind].default) == kinds.OFF else
           'not_connected' if service in missing else
           'operator_off' if key == 'web_search' and not searches else
           'paused' if paused and kind and kinds.KINDS[kind].outward else None)
    return {'status': 'yes' if why is None else 'needs_connection' if why == 'not_connected' else 'switched_off', 'reason_code': why}


def _missing(workspace_id, person_id) -> set:
    """The services no account of this business gives this person."""
    from functools import cache
    from services.connectors import google_tools, use
    held = cache(use.held_services)
    who = SimpleNamespace(workspace_id=workspace_id, person_id=person_id)
    return {service for service in {s for _, s in ABILITIES.values() if s}
            if google_tools.allowed(who, service, lambda ws, provider, one: one in held(ws, provider))}


def _connections(ws) -> list[dict]:
    from services.auth import principal
    from services.registry import reads
    from services.tenancy import author_role_now, current_workspace
    who = principal()
    scope = current_workspace()
    author = scope.person_id if scope else None
    same_author = who is not None and str(who.workspace_id) == ws and str(who.person_id) == str(author)
    return reads.connections_accounts(None, ws, role=who.role if same_author else author_role_now(ws, author), person_id=author)


ACCOUNTS_NOTE = ('When more than one account of a service is connected, name the account on every email or event '
                 'you show. When you ask which account, give these accounts as the options of the question.')


def connected_accounts(rows, owner: bool = True) -> dict:
    """Which accounts are connected, per service, from the connection rows the ability read already holds (no second
    read): {service: [account label]} for every service whose own state on the connection is connected, plus
    `needs_reconnecting` ({service: [account label]}) and `has_a_problem` for the accounts whose service is not
    connected (so "which accounts are connected" can name both), `new_calendar_blocks_go_to` (the one connection a
    calendar write uses, google_tools.write_to) and a short note when more than one account of a service is
    connected. For a person who is not an owner the rows are only the accounts they connected themselves, and
    `not_shown` says, in the one sentence the Connections window shows, that only an owner sees which accounts are
    connected: the same whether or not any exists. {} when nothing is connected and nothing is hidden. """
    from services.connectors import store, use
    from services.connectors.google_tools import write_to
    out: dict = {}
    off: dict = {'needs_reconnecting': {}, 'has_a_problem': {}}
    for row in rows or ():
        label = store.called(row) or str(row.get('provider') or '').strip()
        for service in sorted(row.get('services') or ()):
            try:
                state = use.state(row, service)
            except Exception:  # noqa: BLE001 - an unknown provider or service is simply not listed
                continue
            if state == 'connected':
                if label not in out.setdefault(service, []):
                    out[service].append(label)
            else:
                lane = off['needs_reconnecting' if state == 'needs_reconnect' else 'has_a_problem'].setdefault(service, [])
                if label not in lane:
                    lane.append(label)
    out = {k: v for k, v in out.items() if v}
    target = write_to([r for r in rows if r.get('provider') == 'google'], 'calendar') if 'calendar' in out else None
    if target:
        out['new_calendar_blocks_go_to'] = store.called(target)
    if any(len(v) > 1 for k, v in out.items() if isinstance(v, list)):
        out['note'] = ACCOUNTS_NOTE
    out.update({k: v for k, v in off.items() if v})
    if not owner:
        out['not_shown'] = OWNER_ONLY
    return out


def connection_tools(provider) -> dict:
    """{service: [tool, ...]} for one provider: what a connection of it gives Kalmex (data/abilities.json). The Connections window
    lists a service only when it has a tool here, with one line per tool."""
    out: dict = {}
    for tool, service in CONFIG['connection_services'].items():
        if provider in (CONFIG['connectable'].get(tool), CONFIG['connection_extends'].get(tool)):
            out.setdefault(service, []).append(tool)
    return out


def connection_kind(tool) -> str:
    """The kind of action a tool of a connection is: reading, unless the table says otherwise."""
    return CONFIG['connection_kinds'].get(tool, 'read')


def connection_asks(service) -> list[str]:
    """The provider services a Connect of this row asks for: the row's own and its `connection_needs` (Gmail: mail and its reply
    drafts, one consent)."""
    return [service, *(n for n in CONFIG['connection_needs'].get(service, ()) if n != service)]
