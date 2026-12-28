"""Chat history: threads, long histories in pages, saved results, sharing, retry.

    GET  /history/threads?scope=all|mine|shared&offset=&limit=   threads the person may read
    GET  /history/resume                                          the person's latest thread, page and context
    GET  /history/threads/{cid}                                   one thread: owner, sharing, counts, results
    GET  /history/threads/{cid}/messages?before=&limit=           one page, newest first (cursor, not offset)
    GET  /history/threads/{cid}/results                           the thread's saved results
    POST /history/threads/{cid}/share        {"shared": bool}     author only
    POST /history/threads/{cid}/turns/{tid}/retry  {"id": uuid}   author only: answer the same words again
    GET  /history/results?scope=all|mine|shared&offset=&limit=   saved results (without their text)
    GET  /history/results/{rid}                                   reopen one result: no model call, no charge
    POST /history/results/{rid}/share        {"shared": bool}     author only

Every route is a workspace route (services/auth.py): the gate checks the sign-in and the business,
and checks the thread, turn and result ids in the path against the active business with the caller's
own token (OBJECT_RULES), so a thread the person may not read answers 404 before the route runs. The
routes read with the caller's own token: the row rules decide (own threads, shared threads).
"""
from __future__ import annotations

import asyncio
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from services import chat_history as history
from services.refusals import Refused
from services.auth import Principal, current_principal
from services.supabase_client import get_supabase

router = APIRouter(prefix='/history', tags=['history'])


class Share(BaseModel):
    shared: bool


def _who(who: Principal) -> tuple[str, str]:
    if not who.workspace_id:
        raise Refused(403, 'no_workspace', 'Create or join a business first')
    return who.workspace_id, who.person_id


from services.chat_outcome import unavailable  # noqa: E402 - every chat item this router cannot give


async def _run(fn, *args, **kwargs):
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except history.NotFound as exc:
        raise unavailable() from exc
    except ValueError as exc:
        raise Refused(400, 'history_change_invalid', 'History change invalid') from exc
    except Exception as exc:
        from postgrest.exceptions import APIError
        if isinstance(exc, APIError):
            if exc.code == '42501':
                raise unavailable() from exc
            raise Refused(409, 'history_change_refused', 'History change refused') from exc
        raise


@router.get('/threads')
async def threads(scope: str = Query('all'), offset: int = Query(0, ge=0, le=100000),
                  limit: int = Query(history.THREAD_PAGE, ge=1, le=50), who: Principal = Depends(current_principal)):
    ws, me = _who(who)
    return await _run(history.list_threads, get_supabase(), ws, me, scope=scope, offset=offset, limit=limit)


@router.get('/resume')
async def resume(who: Principal = Depends(current_principal), compact: bool = False):
    ws, me = _who(who)
    return await _run(history.resume, get_supabase(), ws, me, compact=compact)


@router.get('/threads/{cid}')
async def thread(cid: UUID, who: Principal = Depends(current_principal), compact: bool = False):
    ws, me = _who(who)
    return await _run(history.thread, get_supabase(), ws, me, str(cid), compact=compact)


@router.get('/threads/{cid}/messages')
async def messages(cid: UUID, before: str | None = Query(None, max_length=200),
                   limit: int = Query(history.PAGE_TURNS, ge=1, le=history.MAX_PAGE_TURNS),
                   who: Principal = Depends(current_principal)):
    ws, me = _who(who)
    return await _run(history.messages_page, get_supabase(), ws, me, str(cid), before=before, limit=limit)


@router.get('/threads/{cid}/results')
async def thread_results(cid: UUID, offset: int = Query(0, ge=0, le=100000),
                         who: Principal = Depends(current_principal)):
    ws, me = _who(who)
    return await _run(history.list_results, get_supabase(), ws, me, conversation=str(cid), offset=offset)


@router.post('/threads/{cid}/share')
async def share_thread(cid: UUID, value: Share, who: Principal = Depends(current_principal)):
    ws, _ = _who(who)
    return await _run(history.share_thread, get_supabase(), ws, str(cid), value.shared)


@router.get('/results')
async def results(scope: str = Query('all'), offset: int = Query(0, ge=0, le=100000),
                  limit: int = Query(history.RESULT_PAGE, ge=1, le=50), who: Principal = Depends(current_principal)):
    ws, me = _who(who)
    return await _run(history.list_results, get_supabase(), ws, me, scope=scope, offset=offset, limit=limit)


@router.get('/results/{rid}')
async def result(rid: UUID, who: Principal = Depends(current_principal)):
    ws, me = _who(who)
    return await _run(history.result, get_supabase(), ws, me, str(rid))


@router.post('/results/{rid}/share')
async def share_result(rid: UUID, value: Share, who: Principal = Depends(current_principal)):
    ws, _ = _who(who)
    return await _run(history.share_result, get_supabase(), ws, str(rid), value.shared)
