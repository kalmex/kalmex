"""One notice of a kind per business and period, whichever worker gets there first.

The mark is a row of the activity table, so it survives a restart. Its id is made from the business, the notice and the
period: of two workers at the same moment the database accepts one row, and only that worker tells the person.
A mark that cannot be read or written lets the notice go out: told twice is better than never told.
"""
from __future__ import annotations

import asyncio
import logging
import uuid

from postgrest.exceptions import APIError

from services.supabase_client import get_supabase

logger = logging.getLogger(__name__)


def _mark(user_id: str, key: str, period: str) -> bool:
    summary = f'{key}:{period}'
    table = get_supabase().table('activity')
    # marks written before the id was fixed have an id of their own
    if table.select('id').eq('user_id', user_id).eq('kind', 'fired').eq('summary', summary).limit(1).execute().data:
        return False
    try:
        get_supabase().table('activity').insert({
            'id': str(uuid.uuid5(uuid.UUID(user_id), 'fired:' + summary)), 'user_id': user_id, 'kind': 'fired',
            'summary': summary, 'actor': 'system'}).execute()
    except APIError as exc:
        if exc.code == '23505':
            return False
        raise
    return True


async def first_time(user_id: str, key: str, period: str) -> bool:
    """True for the one caller that may send the notice `key` of this business for `period` (such as '2026-07')."""
    try:
        return await asyncio.to_thread(_mark, str(user_id), key, period)
    except Exception as exc:  # noqa: BLE001 - see above: the notice goes out
        logger.warning('the mark of %s could not be kept (%s)', key, type(exc).__name__)
        return True
