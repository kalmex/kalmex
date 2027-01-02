"""How much the agent may do on its own, for one business.

    modes          a mode per kind of action (off, ask first, automatic): table kalmex_agent_settings, changed only by
                   an owner or admin through PUT /agent/settings/modes/{kind} (the row rules hold it too)
    the pause      one switch (POST /agent/pause, /agent/resume): while it is on, nothing outward starts: no approved
                   action runs and background work waits.
"""
from __future__ import annotations

import asyncio
import logging

from services import db_retry
from services.agent import kinds

logger = logging.getLogger(__name__)

TABLE = 'kalmex_agent_settings'


def _read_settings(client, workspace_id: str) -> dict:
    rows = client.table(TABLE).select('modes,paused,paused_at,updated_at,updated_by').eq('user_id', workspace_id) \
        .limit(1).execute().data or []
    return rows[0] if rows else {}


async def is_paused(workspace_id: str, client=None) -> bool:
    """Is the business paused? Fails closed: a switch that cannot be read counts as on. The switch of What Kalmex may
    do is read through the registry's one read (settings.permissions)."""
    return await _pause_state(workspace_id, client)


async def ability_settings(workspace_id, client):
    """The same permissions row supplies both the modes and the pause check."""
    from services.registry import reads
    row = (await asyncio.to_thread(reads.settings_permissions, client, workspace_id))['row']
    return row, await _pause_state(workspace_id, client, row)


async def _pause_state(workspace_id, client, row=None):
    ws = str(workspace_id or '')
    try:
        if client is None:
            from services.supabase_client import get_supabase
            client = get_supabase()
        from services.registry import reads
        if row is None:
            row = (await asyncio.to_thread(reads.settings_permissions, client, ws))['row']
        return bool(row.get('paused'))
    except Exception as exc:  # noqa: BLE001
        logger.warning('agent pause switch unreadable (%s): treated as paused', type(exc).__name__)
        return True


def settings(client, workspace_id: str) -> dict:
    """What the window shows (GET /agent/settings): the registry's one read of settings.permissions
    (services/registry/reads.py settings_permissions), so the window and the chat agree by construction."""
    from services.registry import reads
    row = reads.settings_permissions(client, workspace_id)['row']
    return {'modes': row['modes'], 'paused': row['paused'], 'paused_at': row['paused_at'],
            'paused_by': paused_by(client, workspace_id) if row['paused'] else '',
            'updated_at': row['changed_at']}


def set_mode(client, workspace_id: str, key: str, mode: str) -> dict:
    """An owner's or admin's change (the route checks the role; the row rules check it again)."""
    kinds.check_change(key, mode)
    row = _read_settings(client, workspace_id)
    modes = dict(row.get('modes') or {})
    modes[key] = mode
    _write(client, workspace_id, row, {'modes': modes})
    return settings(client, workspace_id)


def paused_by(client, workspace_id: str) -> str:
    """The current pause stamp names one member. A missing name never becomes a role or id."""
    try:
        name = client.rpc('kalmex_pause_name', {'p_user': str(workspace_id)}).execute().data
        return ' '.join(name.split()) if isinstance(name, str) else ''
    except Exception as exc:  # noqa: BLE001 - an older database or unavailable name
        logger.warning('who paused is not known (%s)', type(exc).__name__)
        return ''


def set_always(client, workspace_id: str, key: str) -> bool:
    """The standing permission of one kind: the one setting, the one function (`set_mode`), so its role check,
    its row rules and its history stay. Only a kind that may offer it (kinds.Kind.standing). True when the kind is
    automatic now (also when it already was: nothing is written twice); False when the change was refused or failed:
    the caller says the setting was not saved."""
    kind = kinds.KINDS.get(key)
    if kind is None or not kind.standing:
        raise ValueError(f'{key!r} has no standing permission')
    try:
        if (_read_settings(client, workspace_id).get('modes') or {}).get(key) == kinds.AUTO:
            return True
        set_mode(client, workspace_id, key, kinds.AUTO)
        return True
    except Exception as exc:  # noqa: BLE001 - the action ran once; the person reads that the setting was not saved
        logger.warning('always allow of %s was not saved (%s)', key, type(exc).__name__)
        return False


def set_paused(client, workspace_id: str, paused: bool) -> dict:
    ws = str(workspace_id)
    with db_retry.repeatable():        # it sets one named state, so asking twice leaves the same one: a pause is never lost
        client.rpc('kalmex_business_pause', {'p_user': ws, 'p_paused': bool(paused)}).execute()
    return settings(client, workspace_id)


def _write(client, workspace_id: str, row: dict, change: dict) -> None:
    if row:
        client.table(TABLE).update(change).eq('user_id', workspace_id).execute()
    else:
        client.table(TABLE).insert({'user_id': workspace_id, **change}).execute()
