"""The chat list: the saved conversations of a business, their titles, a search of their summaries,
and deleting one (with its stored files, through a durable clean-up queue)."""

from uuid import UUID

from fastapi import APIRouter, Depends
from services.refusals import Refused
from services.auth import current_user
from pydantic import BaseModel
import asyncio
import logging

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/chats", tags=["chats"])


class TitleReq(BaseModel):
    title: str


@router.patch("/{cid}/title")
async def set_title(cid: str, req: TitleReq, user_id: str = Depends(current_user)):
    from services.chat_memory import rename_chat, ChatNotYours
    try:
        return await asyncio.to_thread(rename_chat, user_id, cid, req.title)
    except ChatNotYours as exc:
        raise Refused(403, 'history_access_refused', 'History access refused') from exc
    except ValueError as exc:
        raise Refused(400, 'history_change_invalid', 'History change invalid') from exc



async def run_trash_operation(workspace: str, operation: str, cid: str | None = None):
    from postgrest.exceptions import APIError

    from services.chat_memory import ChatNotYours, directory_entry, require_author, trash_operation
    from services.chat_outcome import unavailable

    try:
        if operation == 'trash':
            require_author(await asyncio.to_thread(directory_entry, workspace, cid))
        result = await asyncio.to_thread(trash_operation, workspace, operation, cid)
    except ChatNotYours as exc:
        raise Refused(403, 'not_yours') from exc
    except APIError as exc:
        if exc.code == '42501' and operation in ('restore', 'erase'):
            raise unavailable() from exc
        raise
    except ValueError as exc:
        raise unavailable() from exc
    if isinstance(result, dict):
        outcome = result.get('outcome')
        if outcome in ('not_found', 'unavailable'):
            raise Refused(404, outcome)
        if outcome in ('busy', 'active_schedule'):
            raise Refused(409, outcome)
    return result


@router.get("/trash")
async def list_trash(user_id: str = Depends(current_user)):
    return await run_trash_operation(user_id, 'trash_list')


@router.delete("/{cid:uuid}")
async def delete_chat(cid: UUID, user_id: str = Depends(current_user)):
    return await run_trash_operation(user_id, 'trash', str(cid))


@router.post("/{cid}/restore")
async def restore_chat(cid: str, user_id: str = Depends(current_user)):
    return await run_trash_operation(user_id, 'restore', cid)


@router.delete("/{cid}/erase")
async def erase_chat(cid: str, user_id: str = Depends(current_user)):
    return await run_trash_operation(user_id, 'erase', cid)
