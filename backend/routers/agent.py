"""The agent runtime's own routes: its settings (a mode per kind of action, the one pause switch, the
suggestions from its track record) and the Facts window.

Every route is a workspace route with the person's own token as its database credential (the row rules decide);
changing a mode or the pause needs the owner or admin role (ROLE_RULES), and the database refuses it too.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from services.refusals import Refused
from services.auth import current_user
from services.supabase_client import get_supabase

router = APIRouter(tags=['agent'])


def _catalog() -> list[dict]:
    from services.agent.kinds import KINDS
    return [{'kind': k.key, 'default': k.default, 'modes': list(k.modes), 'outward': k.outward, 'label': k.label}
            for k in KINDS.values()]


@router.get('/agent/settings')
async def settings(user=Depends(current_user)):
    from services.agent import autonomy
    client = get_supabase()

    def read():
        s = autonomy.settings(client, user)
        return {**s, 'kinds': _catalog(), 'suggestions': autonomy.suggestions(client, user, s['modes'])}
    return await asyncio.to_thread(read)


class Mode(BaseModel):
    mode: str = Field(pattern='^(off|ask|auto)$')


@router.put('/agent/settings/modes/{kind}')
async def set_mode(kind: str, value: Mode, user=Depends(current_user)):
    from services.agent import autonomy
    try:
        return await asyncio.to_thread(autonomy.set_mode, get_supabase(), user, kind, value.mode)
    except ValueError as exc:
        raise Refused(422, 'agent_mode_invalid', 'Agent mode invalid') from exc


@router.post('/agent/pause')
async def pause(user=Depends(current_user)):
    from services.agent import autonomy
    return await asyncio.to_thread(autonomy.set_paused, get_supabase(), user, True)


@router.post('/agent/resume')
async def resume(user=Depends(current_user)):
    from services.agent import autonomy
    return await asyncio.to_thread(autonomy.set_paused, get_supabase(), user, False)


# The Facts window (feature 3.2, S15 rebuilt): the facts the agent keeps, mounted with the agent's own routes
from routers import facts as _facts  # noqa: E402
router.include_router(_facts.router)
