"""The model setting's writes: one model per level and
kind of work, read by one reader (services/ai/selection.py resolve) on every request.

    PUT    /models/chats/{cid}/{kind}              the chat's author: this chat and the personal default ({"model"})
    DELETE /models/chats/{cid}/{kind}              back to the default
    PUT    /models/mine/{kind}                     every member: their own default ({"model"})
    DELETE /models/mine/{kind}
    PUT    /models/business/{kind}                 owners and admins: the business default ({"model"})
    DELETE /models/business/{kind}
    GET    /models?chat={cid}                      every member: the view both model screens read (S10 - MODEL-SELECTOR-M4,
                                                   services/ai/model_view.py): the kinds shown, each level's value, the
                                                   model a request runs on, the models this person may see and choose,
                                                   their warnings, and the mover's notices (M5)
    POST   /models/moves/{mid}/seen                the reader of one of the mover's notices closes it (S10 -
                                                   MODEL-SELECTOR-M5): their own, or the business default's for the
                                                   managers (the row rules decide; anyone else's answers 404)

Every write is checked by the functions the reader uses (selection.refusal over the same one read): the kind is one of
this deployment's (the rule of "what can you do", catalog.kinds_shown), the model can do it and can run now, and for a
member's own pick it is allowed. A refusal answers with its code and the models that can be chosen, never a 200 that
changed nothing: 422 kind_unknown or kind_not_shown, 409 cannot_do, no_key, retired, cannot_run or not_allowed. Every
row is written with the person's own token (the row rules decide again: a member's business write, a pick on another
person's chat or by a reader of a shared chat changes nothing and answers 403 role_required). The answer is the saved
value ("Saved" on the screen).
"""
from __future__ import annotations

import asyncio
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from services.auth import current_user, principal
from services.refusals import Refused
from services.supabase_client import get_supabase

router = APIRouter(prefix='/models', tags=['models'])
TABLE = 'kalmex_model_settings'
MOVES = 'kalmex_model_moves'
MODEL_ID = r'^[A-Za-z0-9][A-Za-z0-9._:/_-]{0,119}$'


class Pick(BaseModel):
    model_config = ConfigDict(extra='forbid')
    model: str = Field(min_length=1, max_length=120, pattern=MODEL_ID)


def _person() -> str:
    who = principal()
    if who is None or not who.person_id:
        raise Refused(401, 'session_ended')
    return str(who.person_id)


async def _kind(user: str, person: str, kind: str) -> None:
    """The kind is a kind of work of the catalogue and this deployment shows it (design Part 4: the rule of 'what can
    you do', from the ability rows read fresh)."""
    from services.ai import catalog
    from services.brain import abilities
    cat = catalog.default()
    if kind not in cat.setting_kinds():
        raise Refused(422, 'kind_unknown')
    rows = await abilities.build(user, person)
    if kind not in catalog.default().kinds_shown(rows):
        raise Refused(422, 'kind_not_shown')


def _inputs(user: str, kind: str, chat: str | None) -> dict:
    from services.ai import selection
    return selection.read_inputs(get_supabase(), user, kind, chat, selection.candidates(kind))


def _check(user: str, kind: str, level: str, model: str, chat: str | None = None) -> dict:
    """The reader's own checks for this write; a refusal answers 409 with the models that can be chosen."""
    from services.ai import selection
    inputs = _inputs(user, kind, chat)
    if level == 'chat' and not inputs.get('chat_author'):
        raise Refused(403, 'role_required')
    why = selection.refusal(kind, model, level, inputs)
    if why is not None:
        raise Refused(409, why, {'code': why, 'models': selection.choosable(kind, level, inputs)})
    return inputs


def _match(q, level: str, kind: str, person: str | None, chat: str | None):
    q = q.eq('level', level).eq('kind', kind)
    q = q.eq('person_id', person) if person else q.is_('person_id', 'null')
    return q.eq('chat_id', chat) if chat else q.is_('chat_id', 'null')


def _save(user: str, level: str, kind: str, model: str, person: str | None, chat: str | None) -> None:
    """One row per level, person, chat and kind (the table's unique key): changed when it exists, else added; two
    tabs at once leave one row (the second add finds the first and changes it)."""
    client = get_supabase()
    for _ in range(2):
        rows = _match(client.table(TABLE).update({'model': model}).eq('user_id', user), level, kind, person,
                      chat).execute().data or []
        if rows:
            return
        try:
            client.table(TABLE).insert({'user_id': user, 'level': level, 'kind': kind, 'model': model,
                                        'person_id': person, 'chat_id': chat}).execute()
            return
        except Exception as exc:  # noqa: BLE001 - another tab added it first: change that row
            if '23505' not in str(exc) and 'duplicate' not in str(exc).lower():
                if '42501' in str(exc) or 'row-level security' in str(exc).lower():
                    raise Refused(403, 'role_required') from None
                raise
    raise Refused(409, 'request_conflict')


def _clear(user: str, level: str, kind: str, person: str | None, chat: str | None) -> None:
    _match(get_supabase().table(TABLE).delete().eq('user_id', user), level, kind, person, chat).execute()


def _saved(level: str, kind: str, model: str | None) -> dict:
    return {'level': level, 'kind': kind, 'model': model, 'saved': True}


async def _put(user: str, level: str, kind: str, model: str, chat: str | None = None) -> dict:
    person = _person()
    await _kind(user, person, kind)
    if model.startswith('local:'):
        return await _put_own(user, person, level, kind, model, chat)
    inputs = await asyncio.to_thread(_check, user, kind, level, model, chat)
    if level == 'chat':
        from services.ai import model_view
        previous = model_view.chat_default(kind, model_view.to_inputs(inputs))
        params = {'p_user': user, 'p_chat': chat, 'p_kind': kind, 'p_model': model, 'p_previous': previous}
        result = await asyncio.to_thread(get_supabase().rpc('kalmex_pick_model', params).execute)
        if result.data is not True:
            raise Refused(409, 'request_conflict')
    else:
        await asyncio.to_thread(_save, user, level, kind, model, None if level == 'business' else person, None)
    if level != 'business' and kind == 'conversation':
        await asyncio.to_thread(_own_model_steps_back, user, person)
    return _saved(level, kind, model)


async def _put_own(user: str, person: str, level: str, kind: str, model: str, chat: str | None) -> dict:
    """The person's own model picked for this chat and the next ones, in the same place as every other pick: earlier chats keep the model
    that answered them."""
    from services.ai import local_models, model_view
    setup = await asyncio.to_thread(local_models.setup_of, user, person) if local_models.self_hosted() else None
    if level != 'chat' or kind != 'conversation' or setup is None or model != setup.model:
        raise Refused(409, 'cannot_do')          # nobody's own model answers for the business, for every chat or for a picture
    inputs = await asyncio.to_thread(_inputs, user, kind, chat)
    try:
        await asyncio.to_thread(local_models.set_switch, user, chat_on=True, person_id=person)
    except local_models.Refused as exc:
        raise Refused(409, exc.code, 'The local model request was refused') from None
    previous = model_view.chat_default(kind, model_view.to_inputs(inputs)) or model
    params = {'p_user': user, 'p_chat': chat, 'p_kind': kind, 'p_model': model, 'p_previous': previous}
    if (await asyncio.to_thread(get_supabase().rpc('kalmex_pick_model', params).execute)).data is not True:
        raise Refused(409, 'request_conflict')
    return _saved(level, kind, model)


def picks_follow_the_switch(user: str, person: str, everything: bool) -> None:
    """"Use it as" in AI models is for all chats: with Everything no chat and no job keeps another model from before, with Guide only none
    keeps the own one."""
    table = get_supabase().table(TABLE).delete().eq('user_id', user).eq('person_id', person)
    if everything:
        table.in_('level', ['chat', 'person']).in_('kind', ['conversation', 'jobs']).execute()
    else:
        table.in_('level', ['chat', 'person']).like('model', 'local:%').execute()


def others_kept(user: str, person: str) -> bool:
    """Whether a chat or the jobs of this person still use a model of a company, picked before their own model was."""
    got = (get_supabase().table(TABLE).select('model').eq('user_id', user).eq('person_id', person).in_('level', ['chat', 'person'])
           .in_('kind', ['conversation', 'jobs']).not_.like('model', 'local:%').limit(1).execute())
    return bool(got.data)


def _own_model_steps_back(user: str, person: str) -> None:
    """One choice, the last one made: a model of a company picked for the answers takes the place of the person's own model, which is a
    guide again. The two switches stood side by side, and the own one won however often the other was pressed (owner's test, 27 Dec 2026)."""
    from services.ai import local_models
    if local_models.self_hosted() and (setup := local_models.setup_of(user, person)) and setup.chat_on:
        local_models.set_switch(user, chat_on=False, person_id=person)


async def _delete(user: str, level: str, kind: str, chat: str | None = None) -> dict:
    person = _person()
    from services.ai import catalog
    cat = catalog.default()
    if kind not in cat.setting_kinds():
        raise Refused(422, 'kind_unknown')
    if level == 'chat':
        inputs = await asyncio.to_thread(_inputs, user, kind, chat)
        if not inputs.get('chat_author'):
            raise Refused(403, 'role_required')
    await asyncio.to_thread(_clear, user, level, kind, None if level == 'business' else person, chat)
    return _saved(level, kind, None)


def _chat_author(cid: UUID, user=Depends(current_user)) -> None:
    """A chat's pick is its author's (the S13 rule for a write into a chat): anyone else, a reader of the shared chat or
    a person the chat is hidden from, gets the same refusal before the kind or the body is read, whatever they send.
    A dependency, so it runs before FastAPI reads the body. Read with the person's own token (the row rules decide
    which chats the person sees)."""
    person = _person()
    rows = (get_supabase().table('kalmex_chat_directory').select('author_id').eq('user_id', user).eq('id', str(cid))
            .limit(1).execute().data or [])
    if not rows or str(rows[0].get('author_id') or '') != person:
        raise Refused(403, 'role_required')


@router.put('/chats/{cid}/{kind}', dependencies=[Depends(_chat_author)])
async def put_chat(cid: UUID, kind: str, value: Pick, user=Depends(current_user)):
    return await _put(user, 'chat', kind, value.model, str(cid))


@router.delete('/chats/{cid}/{kind}', dependencies=[Depends(_chat_author)])
async def delete_chat(cid: UUID, kind: str, user=Depends(current_user)):
    return await _delete(user, 'chat', kind, str(cid))


@router.put('/mine/{kind}')
async def put_mine(kind: str, value: Pick, user=Depends(current_user)):
    return await _put(user, 'person', kind, value.model)


@router.delete('/mine/{kind}')
async def delete_mine(kind: str, user=Depends(current_user)):
    return await _delete(user, 'person', kind)


@router.put('/business/{kind}')
async def put_business(kind: str, value: Pick, user=Depends(current_user)):
    return await _put(user, 'business', kind, value.model)


@router.delete('/business/{kind}')
async def delete_business(kind: str, user=Depends(current_user)):
    return await _delete(user, 'business', kind)


def _view(user: str, person: str, chat: str | None, rows: list) -> dict:
    """The one view of both screens: per kind shown, the same one read every request makes (selection.read_inputs
    with the person's own token), then services/ai/model_view.build. The chat's last reply and the retiring dates
    are read only for what they add (the switching cost, W7)."""
    from services.ai import catalog, health, model_view, selection
    from services.registry import reads
    cat = catalog.default()
    client = get_supabase()
    shown = list(cat.kinds_shown(rows))
    inputs = {kind: selection.Inputs.of(selection.read_inputs(client, user, kind, chat, selection.candidates(kind, cat)))
              for kind in shown}
    author = bool(chat and any(i.chat_author for i in inputs.values()))
    state = model_view.chat_state(client, user, chat) if author else None
    return model_view.build(cat, inputs, shown=shown, honoured=set(reads.honoured_model_kinds()), chat=chat,
                            chat_state=state, retiring=model_view.retiring_models(client, user),
                            notices=model_view.moved_notices(client, user),
                            measured=model_view.measured_models(client, user),
                            refused={p: word for p, word in health.read(user).items() if word in health.KINDS.values()})


@router.get('')
async def view(chat: UUID | None = Query(default=None), user=Depends(current_user)):
    """What the quick select and the full menu show (design Part 7): both read only this, and write only through the
    routes above. A chat of another person or business reads as no chat pick (the read function's own rules)."""
    from services.brain import abilities
    person = _person()
    rows = await abilities.build(user, person)
    return await asyncio.to_thread(_view, user, person, str(chat) if chat else None, rows)


def _seen(user: str, mid: str) -> bool:
    """One of the mover's notices closed by its reader, with the person's own token (the row rules let a person close
    only their own, and the managers the business default's); the time is the server's."""
    from datetime import datetime, timezone
    rows = (get_supabase().table(MOVES).update({'seen_at': datetime.now(timezone.utc).isoformat()})
            .eq('user_id', user).eq('id', mid).is_('seen_at', 'null').execute().data or [])
    return bool(rows)


@router.post('/moves/{mid}/seen')
async def seen(mid: UUID, user=Depends(current_user)):
    """Close one notice of the mover: it is seen once. A notice this person may
    not read, or one closed already, answers 404."""
    _person()
    if not await asyncio.to_thread(_seen, user, str(mid)):
        raise Refused(404, 'not_found')
    return {'id': str(mid), 'seen': True}
