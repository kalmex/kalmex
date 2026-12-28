"""What the connected mailboxes and calendars held when they were read last (kalmex_deck_reads), and the one read behind an
open deck that brings it up to date.

    kept(client, ws)                   what is kept, with the accounts themselves: no call to Google
    refresh(client, ws, person, ...)   starts the reads that are due, beside the request that asked

An account is read at most every five minutes, a mailbox with conversations left after one, and never twice at the same
time: the read takes the row's `reading_until` first, in one database step, so a second server or a second press finds it
taken. When a read finds something new the row's own note tells the open decks of the owners (deck.reads). A read that fails
keeps the rows of the last one: a mailbox that does not answer once is shown as it was, for half an hour.

The words of an account that lost its access, or this service, are emptied by the database in the same step (migration
20270107410000), which also takes the row out of the hands of a read that runs then. Old ones go daily (housekeeping)."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from services.connectors import calendar, flow, gmail, store, use
from services.connectors.base import ConnectionNeedsReconnect, NotConnected
from services.private_account_access import require_owner

logger = logging.getLogger(__name__)
TABLE = 'kalmex_deck_reads'
SERVICES = ('mail', 'calendar')
EVERY = timedelta(minutes=5)
NEXT = timedelta(seconds=50)         # the next part of a mailbox that has more; the open deck asks once a minute
STANDS = timedelta(minutes=30)       # how long the last good read stands in for one that failed
HELD = timedelta(minutes=2)          # a read whose server stopped lets go after this
SECONDS = 60                         # one read, all its calls
NEVER = '1970-01-01T00:00:00+00:00'
_RUNNING: dict = {}                  # (account, service) -> its task in this process


def now() -> datetime:
    return datetime.now(timezone.utc)


def moment(value) -> datetime | None:
    return datetime.fromisoformat(str(value).replace('Z', '+00:00')) if value else None


def accounts(ws: str) -> list[dict]:
    return store.rows(ws, 'google') if flow.flag_on(ws) else []


def kept(client, ws: str) -> dict:
    rows = client.table(TABLE).select('*').eq('user_id', ws).execute().data or []
    return {(str(r['connection_id']), r['service']): r for r in rows}


def day(zone: ZoneInfo, at: datetime | None = None) -> datetime:
    """The first moment of the day on the business's clock."""
    return datetime.combine((at or now()).astimezone(zone).date(), time(0), zone)


def state(account: dict, service: str, row: dict | None, zone: ZoneInfo) -> str:
    """What the deck may say of this account: ok (its rows are shown), reading, unknown or connect."""
    if use.state(account, service) == 'needs_reconnect':
        return 'connect'
    if row is None or row['state'] in ('reading', 'connect'):       # connected again since it was refused
        return 'reading'
    read = moment(row['read_at'])
    if row['state'] == 'unknown' and (read is None or now() - read > STANDS):
        return 'unknown'
    if service == 'calendar' and day(zone) > day(zone, read) + timedelta(days=1, hours=2):
        return 'reading'                                            # it held that day and the next one, not today
    return 'ok'


def _due(account: dict, service: str, row: dict | None) -> bool:
    if service not in (account.get('services') or ()) or use.state(account, service) == 'needs_reconnect':
        return False
    if row is None or row['state'] == 'connect':
        return True
    wait = NEXT if row['more'] and row['state'] == 'ok' else EVERY
    return now() - moment(row['tried_at']) >= wait and moment(row['reading_until']) <= now()


def refresh(client, ws: str, person: str, held: list[dict], rows: dict, zone: ZoneInfo) -> None:
    for account in held:
        for service in SERVICES:
            key = (str(account['id']), service)
            if key in _RUNNING or not _due(account, service, rows.get(key)):
                continue
            again = (rows.get(key) or {}).get('state') == 'connect'
            task = _RUNNING[key] = asyncio.create_task(_read(client, ws, person, account, service, zone, again))
            task.add_done_callback(lambda _, key=key: _RUNNING.pop(key, None))


def _take(client, ws: str, account: dict, service: str, again: bool) -> dict | None:
    """The row, held by this read alone; None when another one has it or has just read."""
    mine = {'user_id': ws, 'connection_id': str(account['id']), 'service': service}
    client.table(TABLE).upsert(mine, on_conflict='connection_id,service', ignore_duplicates=True).execute()
    at = now()
    query = client.table(TABLE).update({'reading_until': (at + HELD).isoformat()}).match(mine).lte('reading_until', at.isoformat())
    if not again:
        query = query.or_(f'tried_at.lte."{(at - EVERY).isoformat()}",and(more.is.true,state.eq.ok,tried_at.lte."{(at - NEXT).isoformat()}")')
    got = query.execute().data
    return got[0] if got else None


async def _read(client, ws: str, person: str, account: dict, service: str, zone: ZoneInfo, again: bool) -> None:
    try:
        row = await asyncio.to_thread(_take, client, ws, account, service, again)
        if row is None:
            return
        ctx = SimpleNamespace(workspace_id=ws, person_id=person, timezone=str(zone))
        try:
            await asyncio.to_thread(require_owner, ws, service, person)
            async with asyncio.timeout(SECONDS):
                found = await _look(ctx, account, service, row, zone)
            values = {**found, 'state': 'ok', 'read_at': now().isoformat()}
        except (NotConnected, ConnectionNeedsReconnect):
            values = {'state': 'connect', 'rows': [], 'unread': None, 'more': False}
        except Exception as exc:  # noqa: BLE001 - said as "could not be read", never as a number
            logger.warning('the deck could not read a %s (%s)', service, type(exc).__name__)
            values = {'state': 'unknown'}
        done = {**values, 'tried_at': now().isoformat(), 'reading_until': NEVER}
        await asyncio.to_thread(lambda: client.table(TABLE).update(done).match(
            {'user_id': ws, 'connection_id': str(account['id']), 'service': service, 'reading_until': row['reading_until']}).execute())
    except Exception as exc:  # noqa: BLE001 - nothing waits for it; the next ask tries again
        logger.warning('a read behind the deck was not kept (%s)', type(exc).__name__)


async def _look(ctx, account: dict, service: str, row: dict, zone: ZoneInfo) -> dict:
    if service == 'calendar':
        start = day(zone)
        end = day(zone, start + timedelta(days=2, hours=12))        # two whole days, also when a clock changes in them
        return {'rows': await calendar.entries(ctx, account, start, end)}
    got = await gmail.unanswered(ctx, account, row['rows'], SECONDS * 0.8)
    logger.info('the deck read a mailbox: %s conversations kept, %s Gmail units', len(got['rows']), got['units'])
    return {k: got[k] for k in ('rows', 'unread', 'more')}


def called(account: dict) -> str:
    return store.called(account)
