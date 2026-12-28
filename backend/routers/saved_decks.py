"""Saved decks: a workspace-scoped, optimistic, versioned document."""
from services.refusals import Refused, code_for
import json

from fastapi import APIRouter, Depends, Request
from postgrest.exceptions import APIError
from services.auth import current_user
from services.supabase_client import get_supabase
from services.saved_decks import MAX_BYTES, grid, sizes, start, validate


router = APIRouter(prefix='/decks', tags=['decks'])


def answer(row):
    """A deck as the screen gets it: the row and the one table of the card sizes its editor may offer (and the grid
    widths where it holds)."""
    return {**row, 'sizes': sizes(), 'grid': grid()}


def rpc(name, args):
    try:
        return get_supabase().rpc(name, args).execute().data
    except APIError as exc:
        codes = {'PT409': 409, 'PT404': 404, 'PT422': 422, '42501': 403}
        if exc.code in codes:
            status = codes[exc.code]
            deck_codes = {404: 'deck_disabled', 422: 'deck_version_size'}
            code = exc.message if deck_codes.get(status) == exc.message else code_for(status)
            raise Refused(status, code, exc.message) from None
        raise Refused(503, 'deck_unavailable', '') from None


async def body(request):
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > MAX_BYTES:
            raise Refused(413, 'deck_limit', '')
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise Refused(422, 'deck_json', '') from None
    if not isinstance(value, dict):
        raise Refused(422, 'deck_shape', '')
    return value


@router.post('/main')
def open_main(user_id: str = Depends(current_user)):
    args = {'p_user': user_id}
    row = rpc('kalmex_deck_open', args)
    if row['revision'] != 0:
        return answer(row)
    try:
        return answer(rpc('kalmex_deck_change', {
            **args, 'p_deck': row['id'], 'p_expected': 0,
            'p_operation': 'save', 'p_layout': start(), 'p_version': None,
        }))
    except Refused as exc:
        if exc.status_code != 409:
            raise
        return answer(rpc('kalmex_deck_open', args))


@router.get('/{deck_id}/versions')
def versions(deck_id: str, offset: int = 0, user_id: str = Depends(current_user)):
    if offset < 0 or offset > 1000000:
        raise Refused(422, 'deck_offset', '')
    rows = (get_supabase().table('kalmex_deck_versions').select('number,parent,created_at')
            .eq('user_id', user_id).eq('deck_id', deck_id).order('number', desc=True)
            .range(offset, offset + 49).execute().data)
    return {'versions': rows, 'next_offset': offset + 50 if len(rows) == 50 else None}


def brought_back(deck_id, user_id, op, expected, version):
    """The layout a restore or an undo would bring back, read with the person's own client at the revision they name.
    None when the database itself refuses the step (no such version, nothing to undo): it says why."""
    client = get_supabase()
    rows = client.table('kalmex_decks').select('revision,head').eq('user_id', user_id).eq('id', deck_id).execute().data
    if not rows:
        raise Refused(404, 'deck_not_found', '')
    # another revision: the database refuses the step too; refusing here keeps what was read the version that changes
    if rows[0]['revision'] != expected:
        raise Refused(409, 'request_conflict', 'deck_revision')
    number = version
    if op == 'undo':
        head = (client.table('kalmex_deck_versions').select('parent').eq('user_id', user_id).eq('deck_id', deck_id)
                .eq('number', rows[0]['head']).execute().data)
        number = head[0]['parent'] if head else None
    if number is None:
        return None
    found = (client.table('kalmex_deck_versions').select('layout').eq('user_id', user_id).eq('deck_id', deck_id)
             .eq('number', number).execute().data)
    return found[0]['layout'] if found else None


@router.post('/{deck_id}/changes')
async def change(deck_id: str, request: Request, user_id: str = Depends(current_user)):
    data = await body(request)
    op = data.get('operation')
    allowed = {'operation', 'expected_revision'} | ({'layout'} if op == 'save' else {'version'} if op == 'restore' else set())
    if op not in ('save', 'undo', 'restore') or set(data) != allowed:
        raise Refused(422, 'deck_operation', '')
    if type(data.get('expected_revision')) is not int or not 0 <= data['expected_revision'] < 2147483647:
        raise Refused(422, 'deck_revision', '')
    if op == 'restore' and (type(data.get('version')) is not int or not 0 <= data['version'] < 2147483647):
        raise Refused(422, 'deck_version', '')
    from starlette.concurrency import run_in_threadpool
    if op == 'save':
        try:
            validate(data.get('layout'))
        except ValueError as exc:
            raise Refused(422, 'request_invalid', str(exc)) from None
    else:
        # a restore and an undo go through the same table as a save: a version the table refuses now (saved before it,
        # or before it changed) does not come back, and the deck stays as it is
        layout = await run_in_threadpool(brought_back, deck_id, user_id, op, data['expected_revision'], data.get('version'))
        if layout is not None:
            try:
                validate(layout)
            except ValueError as exc:
                raise Refused(422, 'deck_version_size', str(exc)) from None
    return answer(await run_in_threadpool(rpc, 'kalmex_deck_change', {
        'p_user': user_id, 'p_deck': deck_id, 'p_expected': data['expected_revision'],
        'p_operation': op, 'p_layout': data.get('layout'), 'p_version': data.get('version')}))
