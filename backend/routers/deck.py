"""The board of the Command deck (services/deck.py). Every figure is read with the person's own token.

    GET  /deck/today    the numbers of the day and the day as a line, from what is kept: Google is asked behind it
    GET  /deck/mails    the mails nobody answered, the longest waiting first
    POST /deck/mails/{mail_id}/draft    asks for a reply in the chat of this conversation: {chat_id, request_id}. Pressed twice: the
                                        same one. The AI gets the mail's id with it (services/mind/context.py), never its words
    POST /deck/mails/{mail_id}/later    the mail is out of the list until the next morning at seven: {until}
    DELETE /deck/mails/{mail_id}/later  it is back
"""
import asyncio
import re

from fastapi import APIRouter, Depends

from routers import brain_v2 as chat
from services import deck
from services.auth import current_principal, current_user, require_role
from services.refusals import Refused
from services.supabase_client import get_supabase

router = APIRouter(prefix='/deck', tags=['deck'])
MAIL = re.compile(r'[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}:[A-Za-z0-9_-]{1,200}')


@router.get('/today')
async def today(user: str = Depends(current_user), who=Depends(current_principal)):
    return await deck.today(get_supabase(), user, who)


@router.get('/mails')
async def mails(user: str = Depends(current_user), who=Depends(current_principal)):
    return await deck.mails(get_supabase(), user, who)


async def _mail(user: str, mail_id: str) -> dict:
    found = await asyncio.to_thread(deck.one, get_supabase(), user, mail_id) if MAIL.fullmatch(mail_id) else None
    if not found:
        raise Refused(404, 'not_found')
    return found


@router.post('/mails/{mail_id}/draft', status_code=202, dependencies=[Depends(require_role('owner'))])
async def draft(mail_id: str, user: str = Depends(current_user), who=Depends(current_principal)):
    from services.brain.record import RecordRefused
    from services.mind import words
    mail = await _mail(user, mail_id)
    cid, rid = await asyncio.to_thread(deck.place, get_supabase(), user, who.person_id, mail)
    record = chat._record(user, cid)
    writer = chat._writer(user, cid, record, rid, words('deck.ask'))
    try:
        got = await writer.begin()
        if got.get('writer') == 'yours':
            try:
                await asyncio.to_thread(record.routing_add, rid, {'mail': {
                    'id': mail_id, 'thread': f"{mail['account']}:{mail['thread']}"}})
            except RecordRefused as exc:
                if not (got.get('replay') and exc.code == 'state'):      # taken over from a server that stopped: it stands there
                    await writer._give_up()
                    raise
            chat._start(writer)
    except RecordRefused as exc:
        raise chat._refused(exc) from exc
    except asyncio.TimeoutError as exc:
        raise Refused(503, 'try_again') from exc
    return {'chat_id': cid, 'request_id': rid}


@router.post('/mails/{mail_id}/later', dependencies=[Depends(require_role('owner'))])
async def later(mail_id: str, user: str = Depends(current_user), who=Depends(current_principal)):
    until = await asyncio.to_thread(deck.later, get_supabase(), user, who.person_id, await _mail(user, mail_id))
    return {'until': until.isoformat()}


@router.delete('/mails/{mail_id}/later', dependencies=[Depends(require_role('owner'))])
async def not_later(mail_id: str, user: str = Depends(current_user), who=Depends(current_principal)):
    if not MAIL.fullmatch(mail_id):
        raise Refused(404, 'not_found')
    await asyncio.to_thread(deck.now_again, get_supabase(), user, who.person_id, mail_id)
    return {}
