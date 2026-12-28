"""The chat's routes: the one path of the chat, for every signed-in person (no switch).

    POST /brain/v2/chats                  a new chat of the signed-in person: 201 {"conversation_id"} (chat screen
                                          slice 1; the same kalmex_chat_sessions insert as services/brain/record.py
                                          create_chat)
    POST /brain/v2/approvals/{aid}/decide approve or reject one pending action of a chat, once (chat screen slice 1):
                                          through services/chat_approvals.decide with the author's rights
    POST /brain/v2/chats/{cid}/requests   send a message (a form, a retry): the one begin trip, then 202; the
                                          chat writer (services/mind/talk.py) writes the answer
    POST /brain/v2/chats/{cid}/pictures   one picture for the composer (raw bytes; ?name=); 201 {id, name, mime}
    GET  /brain/v2/chats/{cid}/pictures   the chat's pictures and the messages they were sent with
    GET  /brain/v2/chats/{cid}/pictures/{pid}  the stored picture (its author only); DELETE: an upload never sent
    POST /brain/v2/chats/{cid}/warm       the screen's warm ping: no body, nothing saved; a model call only to load the person's own local model
    GET  /brain/v2/abilities              the ability list as a chat sees it (B5, P2-SPEC)
    GET  /brain/v2/sites                  what "open youtube" and "open settings" open in the press that sends them: the sites,
                                          each at the address it opens at for this person (services/mind/accounts.py), and
                                          Kalmex's own pages (places.py)
    GET  /brain/v2/stats?from=&to=        the speed and cost numbers for owners and admins (B5, P4B-SPEC)
    GET  /brain/v2/chats/{cid}/stream     the chat's one stream, ?after=<seq> (services/brain/stream.py)
    GET  /brain/v2/chats/{cid}/state      the state the stream builds, as one object (tests, the first paint)
    GET  /brain/v2/live?after=<cursor>    the person's live line in the business: notes of what changed, never data
                                          (services/live/channel.py, S123 - LIVE-L2)
    GET  /brain/v2/requests/{rid}/charge  the model and cost of one request (the price mark of a reply whose replay has
                                          no `request.charged`), through the registry's one read (costs.charges)
    POST /brain/v2/chats/{cid}/requests/{rid}/stop  stop an answer still being written: words kept, "Stopped."

Every route uses the person's own token (the row rules and the function guards decide). No route reads a feature
switch to be reachable: `flow_on` is the plain signed-in dependency (its name is kept for the tests' overrides).
"""
from __future__ import annotations
from services.refusals import Refused

import asyncio
import functools
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from services.chat_outcome import UNAVAILABLE, unavailable
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from services import answer_reads
from services.auth import current_principal, current_user
from services.supabase_client import get_supabase

router = APIRouter(prefix='/brain/v2', tags=['brain-v2'])


def flow_on(user=Depends(current_user)) -> str:
    """The signed-in person's business (chat screen slice 1: one path, no switch; nothing is read here)."""
    return user


def _require_author(user: str, cid, detail: str = 'Only the author of this conversation can write in it') -> None:
    """A shared chat is read only for everyone but its author: a send, a warm ping or a decision in it is refused here
    (403) before anything else is said about it (the database refuses it as well). Read with the person's own token."""
    from services.auth import principal
    who = principal()
    if who is None:
        return
    rows = answer_reads.needed(lambda: get_supabase().table('kalmex_chat_directory').select('author_id')
                               .eq('user_id', user).eq('id', str(cid)).limit(1).execute().data) or []
    if rows and str(rows[0].get('author_id') or '') != str(who.person_id):
        raise Refused(403, 'role_required', detail)


def _author_only(cid: UUID, user=Depends(current_user)) -> None:
    _require_author(user, cid)


def _writes(user: str, cid: str) -> bool:
    """The caller is the chat's author (the steps of an answer are theirs alone)."""
    rows = answer_reads.needed(lambda: get_supabase().table('kalmex_chat_directory').select('author_id')
                               .eq('user_id', user).eq('id', str(cid)).limit(1).execute().data) or []
    return bool(rows) and str(rows[0].get('author_id') or '') == str(_person() or '-')


def _writer(user: str, cid: str, record, rid: str, message: str, **how):
    """The one writer of a message (services/mind/talk.py): the loop, on the person's own rights and the business's own
    AI key."""
    from services.mind import talk

    def keys(provider: str):
        from services.ai.router import KEY_NAMES
        from services.connections import connection
        return connection(KEY_NAMES[provider], None, user, must_read=True)
    return talk.Writer(record, _person(), rid, message, keys=keys, **how)


def _start(writer) -> None:
    from services.mind import talk
    talk.start(writer)


def _person() -> str | None:
    from services.auth import principal
    who = principal()
    return who.person_id if who else None


def _record(user: str, cid: str):
    from services.brain.record import DbRecord
    return DbRecord(get_supabase(), user, cid)


def _readable(user: str, cid: str) -> bool:
    """The chat is readable by the caller (their own or a shared one), asked with their own token before the first
    byte: another person's private chat is not found."""
    rows = answer_reads.needed(lambda: get_supabase().table('kalmex_chat_directory').select('id')
                               .eq('user_id', user).eq('id', cid).limit(1).execute().data) or []
    return bool(rows)


# The answer of a route to each class of services.brain.record.FAULTS: the
# screen's outbox reads only the status. `retry` (an unknown outcome) is 503 and so is any class this table does not
# name: the outbox sends the same id again, and a stored request's replay starts its one writer.
ANSWERS = {
    'model_not_allowed': (409, 'model_not_allowed'),
    'busy': (429, 'busy'),                         # the message waits in the outbox, not counted
    'one_answer': (409, 'already_answered'),
    'conflict': (409, 'request_conflict'),
    'not_found': (404, UNAVAILABLE),             # a chat item: the one outcome (services/chat_outcome.py)
    'state': (409, 'not_now'),
    'invalid': (422, 'invalid'),
    'not_kept': (422, 'invalid'),                # refused for good: sending the same again changes nothing
    'auth': (401, 'signed_out'),
    'retry': (503, 'try_again'),
    # CONTRACT 18.40, 18.49 O4: the ledger says it cannot count the trip's call (class usage_unavailable,
    # services.brain.record.FAULTS): final, with its own plain line on the screen (the contract's screen_answers row
    # `503 usage_unavailable`, outgoing.js); nothing was stored or sent. After the 202 the request fails with
    # `chat.usage_unavailable` (conversation.Writer), never the month-budget words.
    'usage_unavailable': (503, 'usage_unavailable'),
}


def _refused(exc) -> Refused:
    status, detail = ANSWERS.get(exc.code, ANSWERS['retry'])
    # the table's answer is the code itself (the chat's outbox reads it as the reason); a sentence is a note
    return Refused(status, None, detail)


class Choice(BaseModel):
    """A tap on a code-built choice form: the index only (P3A-FRAMES-NOTE 8); the target and the action are read from
    the stored form, never from the body."""
    model_config = ConfigDict(extra='forbid')
    choice: int = Field(ge=0, le=9, strict=True)


class Confirmation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    question: UUID
    kind: str = Field(min_length=1, max_length=64)
    accept: bool = Field(strict=True)


class AskReply(BaseModel):
    """Selection metadata for a model question. Never a tap on an approval card."""
    model_config = ConfigDict(extra='forbid')
    question: UUID
    rows: list[str] = Field(max_length=100)
    pick: bool = Field(strict=True)


class Opened(BaseModel):
    """What the screen opened in the very press that sent a message that is only "open youtube" or "open settings" (GET /sites,
    services/mind/opens.by_the_screen): the address of the site or the name of the page of Kalmex, and whether the browser let the
    tab open. It decides the words of the answer and nothing else."""
    model_config = ConfigDict(extra='forbid')
    address: str = Field(min_length=1, max_length=2000)
    tab: bool = Field(strict=True)


class NewRequest(BaseModel):
    """What the screen sends (docs/evidence/b5/frames.schema.json send.person, send.retry, send.form): any other field
    is refused (422). No model: the model of a reply is the one setting's (S10 - MODEL-SELECTOR-M2, services/ai/
    selection.resolve), never the caller's; a `model` field is refused like any other."""
    model_config = ConfigDict(extra='forbid')
    id: UUID
    message: str | None = Field(default=None, min_length=1, max_length=32000)    # left out: a retry repeats the stored words
    origin: str = Field(default='person', pattern=r'^(person|form|retry)$')
    origin_ref: UUID | None = None
    values: Choice | None = None
    regenerate: UUID | None = None
    confirmation: Confirmation | None = None
    ask_reply: AskReply | None = None
    opened: Opened | None = None
    client_free_ms: int | None = Field(default=None, ge=0, le=60000, strict=True)
    pictures: list[UUID] = Field(default_factory=list, max_length=5)   # the pictures of this chat that go with the message

    @model_validator(mode='after')
    def _values_only_on_a_tap(self):
        if self.regenerate and (self.origin != 'person' or self.confirmation or self.ask_reply or self.pictures or self.origin_ref):
            raise ValueError('regenerate a reply separately')
        if self.confirmation and (self.origin != 'person' or self.ask_reply or self.pictures or self.origin_ref):
            raise ValueError('confirm a question separately')
        if self.opened and (self.origin != 'person' or self.origin_ref or self.confirmation or self.ask_reply or self.pictures
                            or self.regenerate):
            raise ValueError('an opened site belongs to a message that says nothing else')
        if self.ask_reply is not None and self.origin != 'person':
            raise ValueError('question answers belong to person messages')
        if self.values is not None and self.origin != 'form':
            raise ValueError('values belong to a form tap')
        if self.message is None and not (self.origin == 'retry' and self.origin_ref):
            raise ValueError('a message needs its words')
        return self


@router.post('/chats', status_code=201)
async def new_chat(user=Depends(flow_on)):
    """A new chat of the signed-in person (chat screen slice 1): one kalmex_chat_sessions row written with the person's
    own token (the row rules set its business and author). No body; 201 {"conversation_id": "<uuid>"}."""
    from services.brain.record import create_chat, refusal
    try:
        cid = await asyncio.to_thread(create_chat, get_supabase(), user)
    except Exception as exc:  # noqa: BLE001 - the database's refusal, said as the route's answer
        raise _refused(refusal(exc)) from exc
    return {'conversation_id': cid}


class Decision(BaseModel):
    """The decision and its optional idempotency key. `always`: approve this card and let the business always
    allow the kind of action it is (the one setting, What Kalmex may do); only with an approval."""
    approve: bool
    click: UUID | None = None
    always: bool = False

    @model_validator(mode='after')
    def _always_is_an_approval(self):
        if self.always and not self.approve:
            raise ValueError('always allow goes with an approval')
        return self


def _approvals_on(user: str) -> None:
    from services.chat_approvals import enabled
    if not enabled(user):
        from services.feature_flags import known
        if not known():          # the switches could not be read: that is not "off"
            raise Refused(503, 'try_again', '')
        raise Refused(404, None, 'Approvals in the chat are switched off right now')


def _approval_chat(user: str, aid: str, loop: bool = True) -> str | None:
    """The chat of an approval the person may read (their own chat's, or a shared chat's), with their own token. `loop`
    False: not a card of the loop, whose one door asks which card was seen (decide_action)."""
    query = get_supabase().table('kalmex_chat_approvals').select('conversation_id').eq('user_id', user).eq('id', aid)
    rows = (query if loop else query.neq('kind', 'mind.act')).limit(1).execute().data or []
    return str(rows[0]['conversation_id']) if rows and rows[0].get('conversation_id') else None


@router.post('/approvals/{aid}/decide')
async def decide_approval(aid: UUID, value: Decision, user=Depends(flow_on)):
    """Approve or reject one pending action, once (the old decide route's answers): approved, it runs exactly once; a
    double click, a second tab or a retried request gets the decision that stands (409 already_decided, or the same
    answer for the same click) and runs nothing; an expired action is refused (409 expired). Only the chat's author
    decides (403 for a reader of a shared chat); an approval the person may not read is 404."""
    from services import db_retry
    from services.chat_approvals import ApprovalError, decide
    cid = await asyncio.to_thread(_approval_chat, user, str(aid), False)
    if cid is None:
        raise unavailable()
    await asyncio.to_thread(_require_author, user, cid, 'Only the author of this conversation can change it')
    _approvals_on(user)
    standing = await _standing_asked(user, str(aid), value) if value.always else None
    try:
        # an approved action runs inside this request: the request's end must not cut it between the stored yes and the
        # action, so each of its calls has its own end, as a writer's
        with db_retry.caller('writer'):
            got = await decide(get_supabase(), user, cid, str(aid), approve=value.approve,
                               click=str(value.click) if value.click else None)
    except ApprovalError as exc:
        # `expired` is this call's own outcome (the database closed the pending approval now); a repeat of a decision
        # already made (409 already_decided) says nothing again: the stream holds that line once (G1)
        if exc.code == 'expired':
            await asyncio.to_thread(_say_decided, user, cid, str(aid))
        body = {'detail': exc.code, 'code': exc.code}
        if exc.approval:
            body['approval'] = exc.approval
        elif exc.code in ('already_decided', 'forgotten', 'stopped'):
            body['message'] = exc.message
        return JSONResponse(body, status_code=exc.status)
    always = None
    if standing and (got or {}).get('outcome') in ('approved', 'repeat') \
            and (got or {}).get('status') in ('approved', 'done', 'failed'):
        # the second thing the one call does, only after the approval stands: a refused, expired or already
        # decided card never reaches here. A repeated click finds the kind already automatic and writes nothing
        always = await asyncio.to_thread(_always_allow, user, cid, str(aid), standing)
    if (got or {}).get('outcome') in SAID_ONCE:
        await asyncio.to_thread(_say_decided, user, cid, str(aid))
    return {**got, 'always': always} if always else got


async def _standing_asked(user: str, aid: str, value: Decision) -> str:
    """The kind an "always allow" click may set, or a refusal before anything is decided: the approval's tool must be of
    a kind that offers it (services/agent/kinds.py `standing`), the card must not be one prepared after outside text
    (it would ask again next time: not offered), and the person must be an owner or admin (the settings route's own
    rule; the database's row rules hold it again)."""
    from services.auth import principal
    who = principal()
    if who is None or who.role not in ('owner', 'admin'):
        raise Refused(403, 'needs_role', 'This needs the admin role in this business')
    kind = await asyncio.to_thread(standing_kind, get_supabase(), user, aid)
    if kind is None:
        raise Refused(422, 'not_allowed', 'This kind of action cannot be allowed for good')
    return kind


def standing_kind(client, user: str, aid: str) -> str | None:
    """The kind of action a card's tool is when its card may offer "always allow", else None."""
    from services.agent.kinds import KINDS
    from services.agent.tools import BY_NAME
    rows = (client.table('kalmex_chat_approvals').select('kind,payload').eq('user_id', user).eq('id', aid)
            .limit(1).execute().data or [])
    if not rows:
        return None
    payload = rows[0].get('payload') or {}
    spec = BY_NAME.get(str(payload.get('tool') or ''))
    if spec is None or not KINDS[spec.kind].standing or payload.get('outside'):
        return None
    return spec.kind


def _always_allow(user: str, cid: str, aid: str, kind: str) -> dict:
    """Set the kind to automatic through the one setting and say it on the work's request, so every screen of the chat
    draws the confirmation (where to take it back) or the line that it was not saved."""
    from services.agent import autonomy
    saved = autonomy.set_always(get_supabase(), user, kind)
    out = {'kind': kind, 'saved': saved}
    return out


# the outcomes of a decide call that made the decision (said on the stream once); `repeat` (the same click again) and
# `already_decided` are the decision that stands, already said
SAID_ONCE = ('approved', 'rejected')


def _say_decided(user: str, cid: str, aid: str) -> None:
    """The chat's stream says the decision that stands (chat screen slice 1): `approval.decided` under the request the
    approval was asked in, when that request is the runtime's, so every screen of the chat closes its approval card
    (the screen's decision item settles on it, outgoing.js). Written with the person's own token; a failure to say it
    never changes the decision (a reload reads the approval's own row through History)."""
    try:
        from services import chat_approvals
        rows = (get_supabase().table('kalmex_chat_approvals')
                .select('turn_id,status,kind,result,error,decided_at,payload').eq('user_id', user).eq('id', aid)
                .limit(1).execute().data or [])
        if not rows or rows[0].get('status') == 'pending':
            return
        row = rows[0]
        if row.get('kind') == 'mind.act':            # an action of the loop, decided from another window
            from services.mind import actions
            return actions.say(get_supabase(), user, actions.one(get_supabase(), user, aid))
        rid = row.get('turn_id')
        if not rid:
            return
        card = chat_approvals.view(row, None)
        data = {'approval_id': aid, 'state': card['state']}
        if card['error_code']:
            data['error_code'] = card['error_code']
        if row.get('status') in ('done', 'failed'):
            data['action_outcome'] = card['action_outcome']
        _record(user, cid).event(str(rid), 'approval.decided', data)
        from services.brain import stream as stream_mod
        stream_mod.wake(cid)
    except Exception:  # noqa: BLE001 - not a runtime request, or the record refused: the decision stands as saved
        return


class ActionDecision(BaseModel):
    model_config = ConfigDict(extra='forbid')
    decision: str = Field(pattern=r'^(approve|reject)$')
    always: bool = False
    seen: str = Field(default='', max_length=64)            # the mark of the card on the screen; a yes needs it


class ActionChange(BaseModel):
    model_config = ConfigDict(extra='forbid')
    key: str = Field(min_length=1, max_length=64)
    value: str = Field(max_length=2000)


async def _action(user: str, aid: UUID, work):
    """One of the two calls on an action of the chat (services/mind/actions.py), by the chat's author only."""
    from services import db_retry
    from services.mind import actions
    cid = await asyncio.to_thread(_approval_chat, user, str(aid))
    if cid is None:
        raise unavailable()
    await asyncio.to_thread(_require_author, user, cid, 'Only the author of this conversation can change it')
    try:
        with db_retry.caller('writer'):          # a yes is carried out here, past the page's own patience
            return await asyncio.shield(asyncio.ensure_future(work(actions)))
    except actions.Refused as exc:
        if exc.status == 404:
            raise unavailable() from None
        raise Refused(exc.status, exc.code, '') from None


@router.post('/actions/{aid}/decide')
async def decide_action(aid: UUID, value: ActionDecision, user=Depends(flow_on)):
    """The yes or no on one action's card, once; a second press gets the card as it stands and runs nothing."""
    return await _action(user, aid, lambda actions: actions.decide(
        get_supabase(), user, str(aid), value.decision == 'approve', seen=value.seen, always=value.always))


@router.post('/actions/{aid}/change')
async def change_action(aid: UUID, value: ActionChange, user=Depends(flow_on)):
    """Another listed value for one field of an action that still waits."""
    return await _action(user, aid, lambda actions: actions.change(get_supabase(), user, str(aid), value.key, value.value))


@router.post('/actions/{aid}/undo')
async def undo_action(aid: UUID, user=Depends(flow_on)):
    """Undo on the card and in the Action log: a new task or block out again, a changed task as it was, a saved fact taken
    out. 409 when it was changed since."""
    return await _action(user, aid, lambda actions: actions.undo(get_supabase(), user, str(aid)))


@router.get('/actions/{aid}/draft')
async def draft_state(aid: UUID, user=Depends(flow_on)):
    """What became in Gmail of the draft this card saved: 'gone' (deleted there), 'sent' (sent there) or null."""
    async def look(actions):
        cid = await asyncio.to_thread(_approval_chat, user, str(aid))
        return {'became': await actions.draft_state(get_supabase(), user, _person(), cid, str(aid))}
    return JSONResponse(await _action(user, aid, look), headers={'Cache-Control': 'no-store'})


class DraftPress(BaseModel):
    """A button under a draft: its mail goes on a card, with the text as the person changed it on the screen."""
    model_config = ConfigDict(extra='forbid')
    request_id: UUID                                   # the message whose answer shows the draft
    do: str = Field(pattern=r'^(save|send|keep)$')       # keep: the draft is what stands on their screen, and nobody is asked anything
    text: str | None = Field(default=None, min_length=1, max_length=100_000)
    to: str | None = Field(default=None, min_length=3, max_length=320)            # chosen or typed on the draft
    subject: str | None = Field(default=None, min_length=1, max_length=998)       # with the name chosen there
    sender: str | None = Field(default=None, min_length=3, max_length=320)        # one of the connected mailboxes
    filled: dict[Annotated[str, Field(max_length=100)], Annotated[str, Field(max_length=2000)]] | None = Field(default=None, max_length=60)      # its other open places


@router.get('/people')
async def people(q: str = Query(default='', max_length=200), user=Depends(flow_on)):
    """Whom a mail can go to besides the customers, the people of the person's own mailbox (services/mind/mail.py `people`), and the mailboxes it can
    leave through."""
    from services.mind import context, mail
    ctx = context.Ctx(str(user), str(_person()), '', client=get_supabase())
    known, boxes = await asyncio.gather(mail.people(ctx, q), mail.mailboxes(ctx))
    return {'people': known, 'mailboxes': boxes}


@router.get('/places')
async def fits_a_place(q: str = Query(min_length=1, max_length=100), lang: str = Query(default='en', pattern='^(en|he)$'), user=Depends(flow_on)):
    """What Kalmex knows that can stand in an open place of a mail, such as "due date" (services/mind/open_places.py), in the mail's language."""
    from services.auth import principal
    from services.mind import context, open_places
    who = principal()
    return {'options': await open_places.options(context.Ctx(str(user), str(_person()), '', client=get_supabase()), q, lang, who.signup_name if who else '')}


@router.get('/chats/{cid}/drafts/{did}', dependencies=[Depends(_author_only)])
async def one_draft(cid: UUID, did: UUID, user=Depends(flow_on)):
    """A written mail as it stands now, with what the person changed in it themself."""
    from services.agent.connectors import ToolFailed
    from services.mind import context, mail
    try:
        return JSONResponse(await mail.stored(context.Ctx(str(user), str(_person()), str(cid), client=get_supabase()), str(did)), headers={'Cache-Control': 'no-store'})
    except ToolFailed:
        raise unavailable() from None


@router.post('/chats/{cid}/drafts/{did}/ask', dependencies=[Depends(_author_only)])
async def ask_for_draft(cid: UUID, did: UUID, value: DraftPress, user=Depends(flow_on)):
    """Save to Gmail or Send under a draft: the same card the assistant would open, and no AI has to read a button. 200
    {"action_id", "state"}; the card arrives on the stream. 422 with the reason when the mail can not go out."""
    from services import db_retry
    from services.mind import talk
    with db_retry.caller('writer'):
        got = await talk.press_draft(_record(user, str(cid)), _person(), str(value.request_id), str(did), value.do, value.text, value.to, value.subject, value.filled, value.sender)
    if 'error' in got:
        code = got.get('code') or 'draft_refused'           # no_mailbox: the screen offers to connect one
        return JSONResponse({'detail': code, 'code': code, 'message': got['error']}, status_code=422)
    return got


def _resume_actions(user: str, cid: str) -> None:
    """Beside a read of the chat: a yes whose server stopped before it was carried out is carried out now, once."""
    from services.mind import actions
    actions.resume_soon(get_supabase(), user, cid, _person())
    from services.mind import jobs
    jobs.reconnect(get_supabase(), user, cid, _person())


@router.post('/chats/{cid}/requests', status_code=202, dependencies=[Depends(_author_only)])
async def send(cid: UUID, value: NewRequest, user=Depends(flow_on)):
    """The one begin trip (begin, writer lease, the first call's month reservation: one transaction), then 202 with the
    request's id and its place in the chat; its events arrive on the stream. The same id again is the same request and
    starts nothing while its writer's lease serves (`alive`: no second model call, no second reservation); a stored
    request whose writer is gone is taken over by the replay (`started`)."""
    from services.brain.record import RecordRefused
    record = _record(user, str(cid))
    rid = str(value.id)
    if value.message is None:
        value.message = await asyncio.to_thread(_words_again, user, str(cid), str(value.origin_ref))
    elif value.origin == 'retry' and value.origin_ref:
        await asyncio.to_thread(_may_go_again, user, str(value.origin_ref), value.message)
    if value.pictures or (value.origin == 'retry' and value.origin_ref):
        await _bind_pictures(user, str(cid), rid, value)
    writer = _writer(user, str(cid), record, rid, value.message, origin=value.origin,
                     origin_ref=str(value.origin_ref) if value.origin_ref else None,
                     regenerate=str(value.regenerate) if value.regenerate else None,
                     answers=str(value.ask_reply.question) if value.ask_reply else None,
                     opened=value.opened.model_dump() if value.opened else None)
    try:
        got = await writer.begin()
    except RecordRefused as exc:
        raise _refused(exc) from exc
    except asyncio.TimeoutError as exc:
        raise Refused(503, 'try_again', '') from exc
    from services.brain import stream as stream_mod
    stream_mod.wake(str(cid))            # followers in this process read the new request at once, before its words
    told = got.get('writer')
    if told == 'yours':
        told = 'started'
        _start(writer)
    elif told == 'released':
        raise Refused(503, 'try_again', '')
    elif told != 'alive':
        told = None                                              # the request already ended
    return JSONResponse({'request_id': rid, 'seq': got.get('seq'), 'replay': bool(got.get('replay')),
                         'writer': told}, status_code=202)

def _words_again(user: str, cid: str, rid: str) -> str:
    """The words of this person's own failed message of this chat, for its retry from another screen."""
    rows = (get_supabase().table('kalmex_requests').select('message').eq('user_id', user).eq('conversation_id', cid)
            .eq('id', rid).eq('author_id', str(_person())).eq('state', 'failed').limit(1).execute().data or [])
    if not rows:
        raise unavailable()
    return _may_go_again(user, rid, rows[0]['message'])


def _may_go_again(user: str, rid: str, message: str) -> str:
    """A message is never sent again by a button when it holds what the person asked to forget since."""
    from services.words_shown import shown
    if shown(get_supabase(), user, [(rid, message)]) != [message]:
        raise Refused(409, 'message_forgotten', '')
    return message


async def _bind_pictures(user: str, cid: str, rid: str, value: NewRequest) -> None:
    """The pictures a message names become its own (services/chat_pictures.bind): only pictures of this business and
    this chat, at most five; a retry takes the pictures of the message it repeats."""
    from services import chat_pictures
    try:
        await asyncio.to_thread(chat_pictures.bind, get_supabase(), user, cid, rid, [str(p) for p in value.pictures],
                                origin_ref=str(value.origin_ref) if value.origin == 'retry' and value.origin_ref else None)
    except chat_pictures.Refused as exc:
        raise Refused(400 if exc.code != 'failed' else 422, PICTURE_CODES[exc.code], '') from None


PICTURE_CODES = {'type': 'picture_type', 'too_large': 'picture_too_large', 'failed': 'picture_failed',
                 'too_many': 'picture_limit', 'pdf_invalid': 'pdf_invalid', 'pdf_scan': 'pdf_scan',
                 'pdf_limit': 'pdf_limit', 'text_invalid': 'text_invalid', 'text_limit': 'text_limit'}
PICTURE_UPLOAD_MAX = 12 * 1024 * 1024


@router.post('/chats/{cid}/pictures', status_code=201, dependencies=[Depends(_author_only)])
async def upload_picture(cid: UUID, request: Request, name: str = Query(default='', max_length=300),
                         confirmed: bool = False,
                         user=Depends(flow_on)):
    """Attach a picture, text file, CSV or PDF. A long PDF returns 202 with its count before extraction or storage.
    Only pictures start background reads. A successful upload returns 201 with its attachment id."""
    from services import chat_pictures
    declared = request.headers.get('content-length')
    if declared and declared.isdigit() and int(declared) > PICTURE_UPLOAD_MAX:
        raise Refused(413, 'picture_too_large', '')
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > PICTURE_UPLOAD_MAX:
            raise Refused(413, 'picture_too_large', '')
    client = get_supabase()
    try:
        row = await chat_pictures.upload(client, user, str(cid), name, bytes(data), confirmed=confirmed)
    except chat_pictures.Refused as exc:
        raise Refused(413 if exc.code == 'too_large' else 400 if exc.code == 'type' else 422, PICTURE_CODES[exc.code], '') from None
    if row.get('confirm'):
        return JSONResponse(row, status_code=202)
    if row['mime'].startswith('image/'):
        chat_pictures.start_reads(user, str(cid), row['id'])
    return JSONResponse(row, status_code=201)


@router.get('/chats/{cid}/pictures', dependencies=[Depends(_author_only)])
async def list_pictures(cid: UUID, user=Depends(flow_on)):
    """The pictures of this chat with the messages they were sent with: [{id, name, mime, request_ids}]."""
    from services import chat_pictures
    return await asyncio.to_thread(chat_pictures.listing, get_supabase(), user, str(cid))


@router.get('/chats/{cid}/pictures/{pid}')
async def read_picture(cid: UUID, pid: UUID, user=Depends(flow_on)):
    """A stored picture of this chat, its bytes as they are kept. One the person attached is for the chat's author only; one Kalmex
    made is a part of its answer, so whoever may read the chat may read it."""
    from fastapi.responses import Response
    from services import chat_pictures
    if not await asyncio.to_thread(_readable, user, str(cid)):
        raise unavailable()
    client = get_supabase()
    row = await asyncio.to_thread(chat_pictures.one, client, user, str(cid), str(pid))
    if row is None:
        raise unavailable()
    if not row.get('made_in'):
        await asyncio.to_thread(_require_author, user, cid)
    try:
        data = await asyncio.to_thread(chat_pictures.fetch, client, user, row)
    except Exception:  # noqa: BLE001 - stored bytes missing or changed: no picture, never other bytes
        raise unavailable() from None
    return Response(data, media_type=row['mime'], headers={'Cache-Control': 'private, max-age=3600',
                                                           'X-Content-Type-Options': 'nosniff',
                                                           'Content-Disposition': 'inline'})


@router.delete('/chats/{cid}/pictures/{pid}', status_code=204, dependencies=[Depends(_author_only)])
async def discard_picture(cid: UUID, pid: UUID, user=Depends(flow_on)):
    """An upload the person took out of the composer before sending. A picture of a sent message is not removed here."""
    from services import chat_pictures
    done = await asyncio.to_thread(chat_pictures.discard, get_supabase(), user, str(cid), str(pid))
    if not done:
        raise unavailable()


WAITING_FAILS = ('no_model', 'key_refused', 'provider_quota')


def resume_id(rid: str) -> str:
    """The id of the request that sends a waiting one again: the same every time, so two asks are one request."""
    import uuid as uuid_mod
    return str(uuid_mod.uuid5(uuid_mod.NAMESPACE_URL, f'kalmex:resume:{rid}'))


def waiting_reason(state: dict, rid: str, new_id: str) -> str | None:
    """None when request `rid` is the waiting message: the newest request of the chat, failed for the AI, a plain message of
    the person (not a form tap), with words. Else why not (already_sent when its resend exists, already_tried when it is a
    resend itself: the AI that seemed to work refused it again; not_waiting otherwise)."""
    rows = [(k, r) for k, r in state['requests'].items() if r.get('seq') is not None]
    if any(k == new_id for k, _ in rows):
        return 'already_sent'
    if not rows:
        return 'not_waiting'
    last_id, last = max(rows, key=lambda kr: kr[1]['seq'])
    if (last_id != rid or last.get('state') != 'failed' or last.get('origin') == 'form'
            or (last.get('failure') or {}).get('plain_key') not in WAITING_FAILS or not last.get('message')):
        return 'not_waiting'
    if last.get('origin_ref') and resume_id(str(last['origin_ref'])) == rid:
        return 'already_tried'
    return None


@router.post('/chats/{cid}/requests/{rid}/resume', dependencies=[Depends(_author_only)])
async def resume(cid: UUID, rid: UUID, user=Depends(flow_on), who=Depends(current_principal)):
    """The waiting message (S10.33 E3 point 4): a message that failed because no AI key could answer is sent once by itself
    when a key works. The SERVER decides "once": only the newest request of the chat, written by this person, failed for the
    AI, with a working state now; the new request's id comes from the waiting one (uuid5), so a second tab, a second ask or a
    retry of this call is the same request and starts nothing (`alive` or ended). The words are the stored ones, never the
    caller's. Answers {sent, reason?, request_id?}; nothing here ever starts work or an approval (it is a plain message)."""
    from routers import ai_models
    from services.brain import stream as stream_mod
    from services.brain.record import RecordRefused, REPLAY_LIMIT
    if not await asyncio.to_thread(_readable, user, str(cid)):
        raise unavailable()
    record = _record(user, str(cid))
    newest = await asyncio.to_thread(record.newest_seq)
    events, after = [], max(0, newest - REPLAY_LIMIT)
    while True:
        batch = await asyncio.to_thread(record.events_after, after)
        if not batch:
            break
        events += batch
        after = batch[-1]['seq']
    state = stream_mod.state_of(await asyncio.to_thread(stream_mod._filled, record, events))
    new_id = resume_id(str(rid))
    why = waiting_reason(state, str(rid), new_id)
    if why == 'already_sent':
        return {'sent': False, 'reason': why, 'request_id': new_id}
    if why:
        return {'sent': False, 'reason': why}
    last = state['requests'][str(rid)]
    await asyncio.to_thread(_may_go_again, user, str(rid), last['message'])
    from services.tenancy import current_workspace_id
    ai = await ai_models.compute_state(str(current_workspace_id()), user, who.has_role('admin'))
    if ai['state'] != 'works':
        return {'sent': False, 'reason': 'no_working_key'}
    writer = _writer(user, str(cid), record, new_id, last['message'], origin='retry', origin_ref=str(rid))
    try:
        got = await writer.begin()
    except RecordRefused as exc:
        raise _refused(exc) from exc
    except asyncio.TimeoutError as exc:
        raise Refused(503, 'try_again', '') from exc
    stream_mod.wake(str(cid))
    if got.get('writer') == 'yours':
        _start(writer)
    return {'sent': True, 'request_id': new_id}



def cloud_reason(state: dict, rid: str, new_id: str) -> str | None:
    """None when request `rid` was answered by the person's model on their computer as a guide, talk only (the answer's
    own note says so, written by the server), and nothing was sent again yet. Else why not (already_sent, not_a_guide)."""
    requests = state['requests']
    if new_id in requests and requests[new_id].get('seq') is not None:
        return 'already_sent'
    got = requests.get(rid) or {}
    notes = ((got.get('answer') or {}).get('notes')) or []
    if got.get('origin') == 'form' or not got.get('message') or not any(
            isinstance(n, dict) and n.get('key') == 'local.guide' for n in notes):
        return 'not_a_guide'
    return None


@router.post('/chats/{cid}/requests/{rid}/cloud', dependencies=[Depends(_author_only)])
async def do_with_cloud(cid: UUID, rid: UUID, user=Depends(flow_on), who=Depends(current_principal)):
    """The button "Do this with a cloud model" (S10.33 E5 point 6): the message that a model on this computer answered as a
    guide goes ONCE to a cloud model, because the person pressed it. The SERVER decides: only a request whose answer carries
    the guide's own note, only with a cloud key that works now (a local model that works for everything is not one), the
    stored words and never the caller's, and one id made from the request (uuid5) so a second press, a second tab or a retry
    of this call is the same request (`already_sent`) and never a second paid call. The new request runs on a cloud model
    only (its id says so: conversation.cloud_request_id). Answers {sent, reason?, request_id?}."""
    from routers import ai_models
    from services.brain import stream as stream_mod
    from services.mind.talk import cloud_request_id
    from services.brain.record import RecordRefused, REPLAY_LIMIT
    if not await asyncio.to_thread(_readable, user, str(cid)):
        raise unavailable()
    record = _record(user, str(cid))
    newest = await asyncio.to_thread(record.newest_seq)
    events, after = [], max(0, newest - REPLAY_LIMIT)
    while True:
        batch = await asyncio.to_thread(record.events_after, after)
        if not batch:
            break
        events += batch
        after = batch[-1]['seq']
    state = stream_mod.state_of(await asyncio.to_thread(stream_mod._filled, record, events))
    new_id = cloud_request_id(str(rid))
    why = cloud_reason(state, str(rid), new_id)
    if why == 'already_sent':
        return {'sent': False, 'reason': why, 'request_id': new_id}
    if why:
        return {'sent': False, 'reason': why}
    from services.tenancy import current_workspace_id
    ai = await ai_models.compute_state(str(current_workspace_id()), user, who.has_role('admin'))
    if not any(row.get('provider') != 'local' and row.get('state') in ('works', 'not_tried') for row in ai.get('providers') or ()):
        return {'sent': False, 'reason': 'no_working_key'}
    message = await asyncio.to_thread(_may_go_again, user, str(rid), state['requests'][str(rid)]['message'])
    writer = _writer(user, str(cid), record, new_id, message, origin='retry', origin_ref=str(rid))
    try:
        got = await writer.begin()
    except RecordRefused as exc:
        raise _refused(exc) from exc
    except asyncio.TimeoutError as exc:
        raise Refused(503, 'try_again', '') from exc
    stream_mod.wake(str(cid))
    if got.get('writer') == 'yours':
        _start(writer)
    return {'sent': True, 'request_id': new_id}


async def _saved_facts(user: str, cid: UUID, rid: UUID) -> list[dict]:
    """The facts of the request's `fact.saved` note, from the stored answer and never from the caller."""
    from services.stated_facts import keep
    if not await asyncio.to_thread(_readable, user, str(cid)):
        raise unavailable()
    answer = await asyncio.to_thread(_record(user, str(cid)).answer_of, str(rid)) or {}
    for note in answer.get('notes') or ():
        if isinstance(note, dict) and note.get('key') == keep.NOTE_SAVED:
            return [f for f in note.get('facts') or () if isinstance(f, dict) and f.get('id')]
    return []


@router.get('/chats/{cid}/requests/{rid}/facts', dependencies=[Depends(_author_only)])
async def saved_facts(cid: UUID, rid: UUID, user=Depends(flow_on)):
    """What each saved line of this answer reads now (saved, undone or changed) and whether the asker may undo it: read
    from the fact store with the person's own token, the one home of the fact's state."""
    from services.stated_facts import keep
    facts = await _saved_facts(user, cid, rid)
    if not facts:
        return {'facts': []}
    return {'facts': await asyncio.to_thread(keep.states, get_supabase(), user, str(_person()), facts)}


@router.post('/chats/{cid}/requests/{rid}/facts/{fid}/undo', dependencies=[Depends(_author_only)])
async def undo_saved_fact(cid: UUID, rid: UUID, fid: UUID, user=Depends(flow_on)):
    """Undo one saved line: a new fact is forgotten, a correction brings back the value it replaced (services/
    stated_facts/keep.py). Only a fact this very message saved (its note names it, or the fact itself does), and only by
    someone the store lets change it; twice is the same answer."""
    from services.stated_facts import keep
    fact = next((f for f in await _saved_facts(user, cid, rid) if str(f['id']) == str(fid)), None)
    if fact is None:             # the note names at most ten, and none of an answer that failed: the fact names its message
        fact = await asyncio.to_thread(keep.saved_in, get_supabase(), user, str(_person()), str(fid), str(rid))
    if fact is None:
        raise unavailable()
    return await keep.undo(get_supabase(), user, str(_person()), fact)


@router.get('/chats/{cid}/requests/{rid}/flow', dependencies=[Depends(_author_only)])
async def answer_steps(cid: UUID, rid: UUID, user=Depends(flow_on)):
    """How this answer was made (services/mind/flow.py): its steps, its author's own sentences on them, and whether the
    stored words are the ones the AI wrote. Its author's only; 404 for everyone else and for an answer without a record."""
    from services.mind import flow
    got = await asyncio.to_thread(answer_reads.needed, lambda: flow.read(_record(user, str(cid)), _person(), str(rid)))
    if got is None:
        raise unavailable()
    return JSONResponse(got, headers={'Cache-Control': 'no-store'})


class StepRemark(BaseModel):
    step: int = Field(ge=1, le=10_000)
    text: str = Field(min_length=1, max_length=500)


@router.post('/chats/{cid}/requests/{rid}/flow/wrong', dependencies=[Depends(_author_only)])
async def step_is_wrong(cid: UUID, rid: UUID, value: StepRemark, user=Depends(flow_on)):
    """The person's sentence on one step, kept with the answer on this installation; sent to nobody."""
    from services.mind import flow
    got = await asyncio.to_thread(flow.read, _record(user, str(cid)), _person(), str(rid))
    await _remark(_record(user, str(cid)), str(rid), got, value)
    return await answer_steps(cid, rid, user)


async def _remark(record, rid: str, got: dict | None, value: StepRemark, job: str | None = None) -> None:
    from services.mind import flow
    if not value.text.strip():
        raise Refused(422, 'empty', '')
    why = 'not_found' if got is None else await asyncio.to_thread(
        flow.remark, record, rid, got['steps'], value.step, value.text.strip(), job)
    if why == 'not_found':
        raise unavailable()
    if why:
        raise Refused(409, why, '')


class JobPress(BaseModel):
    model_config = ConfigDict(extra='forbid')
    do: str = Field(pattern=r'^(stop|go_on|seen)$')


@router.post('/actions/{aid}/job')
async def press_job(aid: UUID, value: JobPress, user=Depends(flow_on)):
    """Stop or Go on of the background job this card started, by its author; the card on the stream says what became of it."""
    from services import db_retry
    from services.mind import jobs
    with db_retry.caller('writer'):
        if not await jobs.press(get_supabase(), user, _person(), str(aid), value.do):
            raise unavailable()
    return {'action_id': str(aid)}


@router.get('/actions/{aid}/flow')
async def job_steps(aid: UUID, user=Depends(flow_on)):
    """The steps of the background job this card started, live and later: the same shape as an answer's, with the job's
    state. The job's row is its author's alone, so everyone else gets 404."""
    from services.mind import jobs
    got = await asyncio.to_thread(jobs.steps, get_supabase(), user, _person(), str(aid))
    if got is None:
        raise unavailable()
    return JSONResponse(got[1], headers={'Cache-Control': 'no-store'})


@router.post('/actions/{aid}/flow/wrong')
async def job_step_is_wrong(aid: UUID, value: StepRemark, user=Depends(flow_on)):
    from services.mind import jobs
    got = await asyncio.to_thread(jobs.steps, get_supabase(), user, _person(), str(aid))
    row, shown = got or (None, None)
    await _remark(_record(user, str(row['conversation_id'])) if row else None, str(row['request_id']) if row else '', shown, value,
                  str(row['id']) if row else None)
    return await job_steps(aid, user)


@router.post('/chats/{cid}/requests/{rid}/stop', dependencies=[Depends(_author_only)])
async def stop_answer(cid: UUID, rid: UUID, user=Depends(flow_on)):
    """Stop an answer that is still being written: the chat's author only, a request of
    this chat (the gate finds it in the business, the writer here must be of this chat). The call is cancelled at
    once, the words shown stay with "Stopped.", only what was used is charged; the route answers once the stopped
    answer is committed. 409 not_now when nothing of it is being written any more (it answered, or its writer is
    elsewhere: the screen then shows what the record holds)."""
    from services.mind import talk
    got = await talk.stop(str(rid), str(cid))
    if got == 'stopping':
        # taken, but the stopped answer is not stored yet: "stopped" is said only when it is
        return JSONResponse({'request_id': str(rid), 'state': 'stopping'}, status_code=202)
    if got != 'stopped':
        raise Refused(409, None, 'not_now')                     # the stop table's answer: nothing to stop now
    return {'request_id': str(rid), 'state': 'stopped'}


@router.post('/chats/{cid}/warm', status_code=204, dependencies=[Depends(_author_only)])
async def warm(cid: UUID, user=Depends(flow_on)):
    """The screen's warm ping while the person types: their own model on this computer is loaded (self-hosted only). No
    body, nothing saved."""
    from fastapi import Response
    if not await asyncio.to_thread(_readable, user, str(cid)):
        raise unavailable()
    await _warm_local(user)
    return Response(status_code=204)


_WARMING: set = set()


async def _warm_local(workspace: str) -> None:
    """Self-hosted only: the person's own model is loaded while they type (a model call at 0 USD, in the background,
    its failure swallowed), when their switch is on and their check stands. Anyone else: nothing, no extra read."""
    from services.ai import local_models
    if not local_models.self_hosted():
        return
    from services.auth import principal
    who = principal()
    person = _person()
    if who is None or not person:
        return
    ready = await asyncio.to_thread(local_models.ready_of, workspace, str(person), who.has_role('admin'))
    if not isinstance(ready, local_models.Ready):
        return
    task = asyncio.create_task(local_models.warm(ready))
    _WARMING.add(task)
    task.add_done_callback(_WARMING.discard)


@router.get('/sites')
async def sites(user=Depends(flow_on)):
    """The sites a message like "open youtube" opens, the pattern of such a message and the one address each opens at for this
    person (services/mind/accounts.py). The screen reads it once and keeps it, so that a press opens the tab itself."""
    from services.mind import accounts
    return await asyncio.to_thread(accounts.for_screen, get_supabase(), user, str(_person()))


@router.get('/abilities')
async def abilities_list(user=Depends(flow_on)):
    """The ability list as a chat sees it (P2-SPEC 4): read fresh from the gate's own sources."""
    from services.brain import abilities
    return {'items': await abilities.build(user, _person())}


def _day(text: str):
    """A day of the stats range: exactly YYYY-MM-DD (ten characters: digits and two hyphens), a
    real date, years 2000 to 2100; anything else is 422 bad_range before any read."""
    from datetime import date
    ok = (isinstance(text, str) and len(text) == 10 and text[4] == '-' and text[7] == '-'
          and (text[:4] + text[5:7] + text[8:]).isascii() and (text[:4] + text[5:7] + text[8:]).isdigit())
    try:
        day = date.fromisoformat(text) if ok else None
    except ValueError:
        day = None
    if day is None or not 2000 <= day.year <= 2100:
        raise Refused(422, 'bad_range', '')
    return day


@router.get('/stats')
async def stats(from_: str = Query(alias='from'), to: str = Query(), user=Depends(flow_on)):
    """The speed and cost numbers (P4B-SPEC): owners and admins of the business, numbers only."""
    import importlib
    start, end = _day(from_), _day(to)
    try:
        stats_mod = importlib.import_module('services.brain.stats')
    except ImportError as exc:
        raise Refused(501, 'not_built', '') from exc
    try:
        return await asyncio.to_thread(stats_mod.read, user, start, end, client=get_supabase())
    except getattr(stats_mod, 'StatsRefused', LookupError) as exc:
        code = str(exc.args[0] if exc.args else '')
        raise Refused(422 if code == 'bad_range' else 403, code or 'forbidden') from exc
    except getattr(stats_mod, 'StatsShapeError', ValueError) as exc:
        raise Refused(500, 'stats_shape', '') from exc


@router.get('/chats/{cid}/stream')
async def stream(cid: UUID, after: int = Query(default=0, ge=0), user=Depends(flow_on)):
    from services.brain import sse
    from services.brain import stream as stream_mod
    if not await asyncio.to_thread(_readable, user, str(cid)):
        raise unavailable()
    _resume_actions(user, str(cid))
    mine = await asyncio.to_thread(_writes, user, str(cid))
    return sse.response(stream_mod.follow(_record(user, str(cid)), str(cid), after, steps=mine))


# a cursor is a note number (bigint); anything else, a negative number included, is refused before the first byte (422)
LIVE_AFTER_MAX = 2 ** 62


@router.get('/live', response_class=StreamingResponse)       # an event stream (sweeps read it to its first frame)
async def live(after: int | None = Query(default=None, ge=0, le=LIVE_AFTER_MAX), user=Depends(flow_on)):
    """The person's live line in the business: ready, then notes of what changed (kind,
    id, chat), reset, again at the window's end, closed when access ends. Read with the person's own token only; at
    most watch.MAX_LINES lines of one person on one process (the next one is 429, before the first byte)."""
    from services.auth import principal
    from services.brain import sse
    from services.live import channel, watch
    who = principal()
    if who is None:
        raise Refused(401, 'session_ended', 'Sign in first')
    try:
        line = watch.open_line(who)
    except watch.TooManyLines:
        raise Refused(429, 'too_many_live_lines', '', headers={'Retry-After': '5'}) from None
    return sse.response(channel.follow(get_supabase(), line, after))


@router.get('/chats/{cid}/state')
async def state(cid: UUID, user=Depends(flow_on), proof: UUID | None = None, found: UUID | None = None):
    from services.brain import stream as stream_mod
    from services.brain.record import REPLAY_LIMIT
    if not await asyncio.to_thread(_readable, user, str(cid)):
        raise unavailable()
    record = _record(user, str(cid))
    if proof is not None:
        from services.brain.search_proof import private_for
        return {'sources': await asyncio.to_thread(private_for, record, str(proof), _person())}
    if found is not None:               # what the work of this message had found when it ended without its result
        from services.brain.search_proof import unfinished
        return {'sources': await asyncio.to_thread(functools.partial(
            unfinished, get_supabase(), user, _person(), request=str(found), chat=str(cid)))}
    newest = await asyncio.to_thread(record.newest_seq)
    events, after = [], max(0, newest - REPLAY_LIMIT)
    while True:
        batch = await asyncio.to_thread(record.events_after, after)
        if not batch:
            break
        events += batch
        after = batch[-1]['seq']
    events = await asyncio.to_thread(stream_mod._filled, record, events)
    out = stream_mod.state_of(events)
    out['live'] = await asyncio.to_thread(record.live_parts)
    return out


@router.post('/chats/{cid}/requests/{rid}/open-items')
async def open_items(cid: UUID, rid: UUID, mode: str = Query(pattern='^(claim|check|dismiss)$'),
                     user=Depends(flow_on)):
    from services.brain.open_items import delivery
    return await delivery(get_supabase(), user, str(cid), str(rid), mode)


@router.get('/requests/{rid}/charge')
async def charge(rid: UUID, user=Depends(flow_on)):
    """The price mark of one request, read with the person's own token through services.registry.look.charge (the
    read the lookup and `request.charged` use), its answer as the read gives it: the figures of the settled charges,
    `recorded: false, why: open` while none is settled, and a request whose cost this person may not read answers as
    nothing recorded; never a zero."""
    from services.registry import look
    got = await asyncio.to_thread(answer_reads.needed, lambda: look.charge(get_supabase(), user, str(rid)))
    return got or {'recorded': False}
