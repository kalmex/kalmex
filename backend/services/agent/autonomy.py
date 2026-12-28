"""How much the agent may do on its own, for one business.

    modes          a mode per kind of action (off, ask first, automatic): table kalmex_agent_settings, changed only by
                   an owner or admin through PUT /agent/settings/modes/{kind} (the row rules hold it too)
    the pause      one switch (POST /agent/pause, /agent/resume): while it is on, nothing outward starts: no approved
                   action runs and background work waits. The older switch of the background loops
                   (the column user_settings.autonomy_paused) counts too, so either one pauses everything. Both are
                   written by one database function (kalmex_business_pause, S18 - REGISTRY-SLICE-3), in one transaction.
    suggestions    from the track record (approvals that ran as shown, none rejected) Kalmex may suggest a higher mode
                   on the settings screen; only the owner's click changes it. Nothing in the agent writes the settings.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from services import db_retry
from services.agent import kinds

logger = logging.getLogger(__name__)

TABLE = 'kalmex_agent_settings'
SUGGEST_AFTER = 10            # approvals of one kind that ran as shown, none rejected, before a suggestion
NEVER_SUGGESTED = ('delete', 'send')

# businesses whose pause lives in memory (the offline tests and the request check)
_memory_pause: dict[str, bool] = {}
# the offline test world (backend/tests/conftest.py): a business with no switch of its own above reads this; None (the
# product) reads the database
_memory_default: bool | None = None


def set_memory_pause(workspace_id: str, paused: bool) -> None:
    _memory_pause[str(workspace_id)] = bool(paused)


def clear_memory_pause(workspace_id: str) -> None:
    _memory_pause.pop(str(workspace_id), None)


def _read_settings(client, workspace_id: str) -> dict:
    rows = client.table(TABLE).select('modes,paused,paused_at,updated_at,updated_by').eq('user_id', workspace_id) \
        .limit(1).execute().data or []
    return rows[0] if rows else {}


async def is_paused(workspace_id: str, client=None) -> bool:
    """Is the business paused? Fails closed: a switch that cannot be read counts as on. The switch of What Kalmex may
    do is read through the registry's one read (settings.permissions); the older background switch counts too (the
    database's kalmex_private.business_paused is the same rule)."""
    return await _pause_state(workspace_id, client)


async def ability_settings(workspace_id, client):
    """The same permissions row supplies both the modes and the pause check."""
    from services.registry import reads
    row = (await asyncio.to_thread(reads.settings_permissions, client, workspace_id, 'one'))['row']
    return row, await _pause_state(workspace_id, client, row)


async def _pause_state(workspace_id, client, row=None):
    ws = str(workspace_id or '')
    if ws in _memory_pause:
        return _memory_pause[ws]
    if _memory_default is not None:
        return _memory_default
    try:
        if client is None:
            from services.supabase_client import get_supabase
            client = get_supabase()
        from services.registry import reads
        if row is None:
            row = (await asyncio.to_thread(reads.settings_permissions, client, ws, 'one'))['row']
        if row.get('paused'):
            return True
        return await asyncio.to_thread(_loops_paused, client, ws)
    except Exception as exc:  # noqa: BLE001
        logger.warning('agent pause switch unreadable (%s): treated as paused', type(exc).__name__)
        return True


def _loops_paused(client, workspace_id: str) -> bool:
    """The older switch of the background loops (user_settings.autonomy_paused); no row means not paused."""
    rows = client.table('user_settings').select('autonomy_paused').eq('user_id', workspace_id).limit(1) \
        .execute().data or []
    return bool(rows and rows[0].get('autonomy_paused'))


def settings(client, workspace_id: str) -> dict:
    """What the window shows (GET /agent/settings): the registry's one read of settings.permissions
    (services/registry/reads.py settings_permissions), so the window and a `look` agree by construction."""
    from services.registry import reads
    row = reads.settings_permissions(client, workspace_id, 'one')['row']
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


def suggestions(client, workspace_id: str, modes: dict) -> list[dict]:
    """Kinds whose approvals the person always let run as shown: a suggestion card (never a change)."""
    since = (datetime.now(timezone.utc) - timedelta(days=60)).isoformat()
    try:
        rows = (client.table('kalmex_chat_approvals').select('kind,status').eq('user_id', workspace_id)
                .like('kind', 'agent.%').gte('created_at', since).limit(1000).execute().data or [])
    except Exception:  # noqa: BLE001
        return []
    from services.agent.tools import BY_NAME
    counts: dict[str, dict] = {}
    for r in rows:
        spec = BY_NAME.get(str(r.get('kind') or '')[len('agent.'):])
        if spec is None:
            continue
        c = counts.setdefault(spec.kind, {'done': 0, 'rejected': 0, 'failed': 0})
        if r.get('status') in c:
            c[r['status']] += 1
    out = []
    for key, c in counts.items():
        if key in NEVER_SUGGESTED or modes.get(key) != kinds.ASK:
            continue
        if c['done'] >= SUGGEST_AFTER and c['rejected'] == 0 and c['failed'] == 0:
            out.append({'kind': key, 'approved': c['done'], 'suggested_mode': kinds.AUTO})
    return out
