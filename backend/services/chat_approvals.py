"""Inline approvals in the chat: a business action the agent proposes waits in the thread for its
author's Approve or Reject, and runs exactly once after an approval (docs/CHAT.md, "The approval contract").

    from services import chat_approvals
    chat_approvals.register('email.send', send_email, title='Send an e-mail', check=check_email)
    await chat_approvals.propose(client, workspace, thread, kind='email.send', title='Send the offer to Dana',
                                 summary='To dana@example.com: "Here is the offer ..."', payload={...}, turn=turn_id)

The record (table kalmex_chat_approvals, supabase/migrations/20261027100000_chat_stream_and_approvals.sql) is
per business and follows the thread's per-person rule: only the thread's author decides; another
member, an admin or the owner of the same business cannot see or decide a private thread's actions; another
business never can. The decision is single use and enforced by the database (the row is locked; exactly one
call turns "pending" into "approved" or "rejected"): a double click, a second tab or a retried request gets
the decision that stands and runs nothing. Only the approving call receives the execution claim; the backend
then runs the action's handler once and records its result with that claim (accepted once). A rejected,
expired or already decided approval never runs. The executions column is held to 0 or 1 by a check.

Proposing and recording a result are server functions (service role only, reached inside a request through
the reviewed scope 'approvals:<function>' for the request's own workspace), so nobody forges a proposal that
looks like the agent's or a result of an action that never ran.

Handlers (HANDLERS) are registered by the code that owns the action; today none ship (the agent runtime of
build S18 brings the real ones). A handler gets an ActionContext (the business, the person, the thread, the
approval, the person's own database client) and the approved payload, returns a small JSON-able dict, and
must itself refuse what the person may not do. It runs at most once: a timeout or a crash leaves the
approval "failed" (or "approved" with no result, shown as "outcome unknown"), never retried by itself.
"""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Mapping

logger = logging.getLogger(__name__)

FLAG = 'chat_approvals'
DEFAULT_EXPIRY = 24 * 3600          # a pending action waits a day, then it expires (decided by S14)
MAX_EXPIRY = 7 * 24 * 3600
RUN_TIMEOUT = 60.0                  # seconds one execution may take before it counts as failed
UNKNOWN_AFTER = 600                 # approved but no result after 10 minutes: shown as "outcome unknown"
LIST_LIMIT = 50
FIELDS = ('id,conversation_id,turn_id,author_id,kind,title,summary,payload,status,expires_at,created_at,'
          'decided_by,decided_at,executions,finished_at,result,error')


class ApprovalError(Exception):
    """A decision the backend refuses: `code` and `status` are what the API answers."""

    def __init__(self, code: str, message: str, status: int = 409, approval: dict | None = None):
        super().__init__(message)
        self.code, self.message, self.status, self.approval = code, message, status, approval


@dataclass(frozen=True)
class ActionContext:
    workspace_id: str
    person_id: str | None
    conversation_id: str
    approval_id: str
    client: Any = field(repr=False, default=None)
    # what the action's handler says about its own run while it runs: `asked` is False until the provider (or the
    # store) was asked and True from then on. A handler that never says leaves it empty, and a run stopped at the
    # time limit is then "not known" (the safe side)
    progress: dict = field(default_factory=dict, repr=False, compare=False)


Handler = Callable[[ActionContext, Mapping[str, Any]], Awaitable[Mapping[str, Any] | None]]
Check = Callable[[Mapping[str, Any]], Mapping[str, Any]]
# told that the card was refused or expired (the decision stands; nothing runs): ActionContext, payload, outcome
Settled = Callable[[ActionContext, Mapping[str, Any], str], Awaitable[None]]


@dataclass(frozen=True)
class ActionHandler:
    kind: str
    title: str
    run: Handler
    check: Check | None = None
    settled: Settled | None = None


HANDLERS: dict[str, ActionHandler] = {}


def register(kind: str, run: Handler, *, title: str, check: Check | None = None,
             settled: Settled | None = None) -> ActionHandler:
    """Register the handler of one action kind ("email.send", "calendar.add" ...). `check` validates and
    normalises a payload before it is proposed (raise ValueError to refuse). `settled` (optional) is told when the
    card is refused or expires; it never changes
    the decision and nothing runs."""
    import re
    if not re.fullmatch(r'[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*', kind or '') or len(kind) > 80:
        raise ValueError(f'action kind {kind!r}: lower-case words joined by dots')
    handler = ActionHandler(kind, title, run, check, settled)
    HANDLERS[kind] = handler
    return handler


def unregister(kind: str) -> None:
    HANDLERS.pop(kind, None)


def enabled(workspace_id) -> bool:
    from services.feature_flags import flag_on
    return flag_on(FLAG, workspace_id)


# ------------------------------------------------------------------ what the page shows

def _age(stamp) -> float:
    import time
    from datetime import datetime
    try:
        return time.time() - datetime.fromisoformat(str(stamp).replace('Z', '+00:00')).timestamp()
    except Exception:  # noqa: BLE001
        return 0.0


def _retired_agent_action(kind):
    from services.agent.tools import BY_NAME
    return kind == 'work.send' or (kind.startswith('agent.') and kind[6:] not in BY_NAME)


async def unavailable(ctx, row):
    """Close a retired agent action's receipt after its author's decision claim."""
    if _retired_agent_action(str(row.get('kind') or '')):
        from services.agent import handlers
        await asyncio.to_thread(handlers.retired, ctx, row)
    return ACTION_ERRORS['action_unavailable']


def card_state(status, expires_at, decided_at) -> str:
    """The state a card is shown in: a pending one past its time is expired, an approved one with no result after
    UNKNOWN_AFTER is unknown. The one place of that rule (the chat's card and the Action log read it here)."""
    if status == 'pending' and _age(expires_at) > 0:
        return 'expired'
    if status == 'approved' and _age(decided_at) > UNKNOWN_AFTER:
        return 'unknown'
    return status


def view(row: Mapping[str, Any], me: str | None) -> dict:
    """An approval as the chat shows it: the card's words, its state and whether this person may decide."""
    status = row.get('status')
    shown = card_state(status, row.get('expires_at'), row.get('decided_at'))
    handler = HANDLERS.get(str(row.get('kind') or ''))
    mine = bool(me) and str(row.get('author_id') or '') == str(me)
    code = error_code(row.get('error'))
    # what the card tells is read by the one reader of outcomes (services/agent/receipts.py `told`), from the result
    # its action returned and its error: only sent or done is "done"; an action the provider has not confirmed yet
    # is "waiting"; one whose result is not known (an answer that does not say, the time limit below, no result
    # after UNKNOWN_AFTER) is "unknown", never "failed"
    from services.agent.receipts import told
    said = told(approval={'kind': row.get('kind'), 'state': shown, 'result': row.get('result'), 'error_code': code,
                          'error': row.get('error')})
    shown = said.state               # `action_outcome` below: what the action came to (`outcome` is the decision's)
    return {
        'id': str(row.get('id')), 'conversation_id': str(row.get('conversation_id')),
        'turn_id': str(row['turn_id']) if row.get('turn_id') else None, 'kind': row.get('kind'),
        'action': handler.title if handler else None, 'title': row.get('title') or '',
        'summary': row.get('summary') or '', 'details': row.get('payload') or {}, 'status': status, 'state': shown,
        'expires_at': row.get('expires_at'), 'created_at': row.get('created_at'), 'decided_at': row.get('decided_at'),
        'finished_at': row.get('finished_at'), 'result': row.get('result'), 'error': row.get('error'),
        'error_code': code, 'action_outcome': said.outcome,
        'executions': row.get('executions') or 0, 'mine': mine,
        'can_decide': (mine and shown == 'pending' and row.get('kind') not in ('work.act', 'work.send')
                       and (handler is not None or _retired_agent_action(str(row.get('kind') or '')))),
    }


def list_for_thread(client, workspace_id: str, conversation_id: str, me: str | None) -> list[dict]:
    """The actions of one thread, oldest first (the person's own token: the row rules decide)."""
    rows = client.table('kalmex_chat_approvals').select(FIELDS).eq('user_id', workspace_id) \
        .eq('conversation_id', conversation_id).order('created_at', desc=True).order('id') \
        .limit(LIST_LIMIT).execute().data or []
    return [view(r, me) for r in reversed(rows)]


# ------------------------------------------------------------------ proposing (the agent, S18)

def _rpc(client, fn: str, params: dict):
    return client.rpc(fn, params).execute().data


async def propose(client, workspace_id: str, conversation_id: str, *, kind: str, title: str, summary: str = '',
                  payload: Mapping[str, Any] | None = None, turn_id: str | None = None,
                  expires_in: int = DEFAULT_EXPIRY) -> dict:
    """Put a pending action into a thread. `client` is the request's own client (inside a person's request
    the proposal goes through the reviewed scope approvals:kalmex_chat_approval_propose_v2 for the request's
    own workspace) or the service client of a job. Inside a request only the thread's author can have an
    action proposed in it (the agent works for the person who talks to it)."""
    handler = HANDLERS.get(kind)
    if handler is None:
        raise ValueError(f'no handler is registered for {kind!r}')
    data = dict(payload or {})
    if handler.check is not None:
        data = dict(handler.check(data))
    if len(json.dumps(data, default=str)) > 30000:
        raise ValueError('the action is too large to keep for approval')
    expires_in = int(expires_in)
    if not 60 <= expires_in <= MAX_EXPIRY:
        raise ValueError('an approval expires between one minute and seven days')
    from services.auth import principal
    who = principal()
    if who is not None:
        rows = await asyncio.to_thread(lambda: client.table('kalmex_chat_directory').select('author_id')
                                       .eq('user_id', workspace_id).eq('id', conversation_id).limit(1).execute().data)
        if not rows or str(rows[0].get('author_id') or '') != str(who.person_id):
            raise ApprovalError('not_found', 'Not found in this business', 404)
    row = await asyncio.to_thread(_rpc, client, 'kalmex_chat_approval_propose_v2', {
        'p_user': workspace_id, 'p_conversation': conversation_id, 'p_turn': turn_id, 'p_kind': kind,
        'p_title': title[:200], 'p_summary': (summary or '')[:2000], 'p_payload': json.loads(json.dumps(data, default=str)),
        'p_expires_seconds': expires_in})
    return view(row, who.person_id if who else None)


# ------------------------------------------------------------------ deciding (the person)

def _api_error(exc: Exception) -> ApprovalError:
    from postgrest.exceptions import APIError
    if isinstance(exc, APIError) and exc.code == '42501':
        return ApprovalError('not_found', 'Not found in this business', 404)
    return ApprovalError('failed', 'The decision could not be saved. Try again.', 409)


async def decide(client, workspace_id: str, conversation_id: str, approval_id: str, *, approve: bool,
                 click: str | None = None, still=None, changed: str = '') -> dict:
    """The person approves or rejects one action. Approved: its handler runs once and its result is
    recorded. `still(row)`: whether what was approved is what the person saw; when it is not, nothing runs and the approval
    ends as failed, saying `changed`. Returns the approval as the page shows it, with the outcome of this call."""
    from services.auth import principal
    who = principal()
    me = who.person_id if who else None
    if approve:
        # Never consume an approval whose executor has been retired.
        def retired():
            rows = (client.table('kalmex_chat_approvals').select('kind').eq('user_id', workspace_id)
                    .eq('conversation_id', conversation_id).eq('id', approval_id).limit(1).execute().data or [])
            return rows and rows[0].get('kind') in ('work.act', 'work.send')

        if await asyncio.to_thread(retired):
            raise ApprovalError('stopped', 'This work is no longer available.', 409)
    try:
        answer = await asyncio.to_thread(_rpc, client, 'kalmex_chat_approval_decide', {
            'p_user': workspace_id, 'p_conversation': conversation_id, 'p_approval': approval_id,
            'p_approve': bool(approve), 'p_click': click})
    except Exception as exc:  # noqa: BLE001
        raise _api_error(exc) from exc
    row = answer.get('approval') or {}
    if str(row.get('conversation_id')) != str(conversation_id):
        raise ApprovalError('not_found', 'Not found in this business', 404)
    outcome = answer.get('outcome')
    if outcome in ('expired', 'rejected'):
        await _settled(client, workspace_id, row, me, outcome)
    if outcome == 'expired':
        raise ApprovalError('expired', 'This action expired before it was decided. Nothing was done.', 409, view(row, me))
    if outcome == 'already_decided' and row.get('status') == 'expired' and (row.get('result') or {}).get('closed_reason'):
        raise ApprovalError('already_decided', 'This approval closed without action.', 409)
    if outcome == 'already_decided':
        raise ApprovalError('already_decided', 'This action was already decided.', 409, view(row, me))
    if outcome in ('rejected', 'repeat'):
        return {**view(row, me), 'outcome': outcome}
    if outcome != 'approved' or not answer.get('claim'):
        raise ApprovalError('failed', 'The decision could not be saved. Try again.', 409)
    if still is not None and not still(row):
        final = await asyncio.to_thread(_rpc, client, 'kalmex_chat_approval_finish', {
            'p_user': workspace_id, 'p_approval': approval_id, 'p_claim': answer['claim'], 'p_ok': False, 'p_result': {}, 'p_error': changed})
    else:
        final = await execute(client, workspace_id, row, answer['claim'], me)
    return {**view(final, me), 'outcome': 'approved'}


async def _settled(client, workspace_id: str, row: Mapping[str, Any], me: str | None, outcome: str) -> None:
    """The decision that stands is a refusal or an expiry: the handler that asked to be told is told (once, by the
    call that made the decision). A failure here never changes the decision."""
    handler = HANDLERS.get(str(row.get('kind') or ''))
    if handler is None or handler.settled is None:
        return
    ctx = ActionContext(workspace_id, me, str(row.get('conversation_id')), str(row.get('id')), client)
    try:
        await asyncio.wait_for(handler.settled(ctx, dict(row.get('payload') or {}), outcome), timeout=RUN_TIMEOUT)
    except Exception as exc:  # noqa: BLE001 - the decision stands
        logger.warning('approval %s (%s): %s not told (%s)', row.get('id'), row.get('kind'), outcome,
                       type(exc).__name__)


# The saved error of an action that failed, as a code the screens say in the person's language (never the
# stored English words or the handler's own text).
ACTION_ERRORS = {
    'action_unavailable': 'This action is not available any more. Nothing was done.',
    'action_timeout': 'The action did not finish in time. Check it before asking again.',
    # the time limit fired before the action's handler had asked the provider: nothing was done (the receipt says
    # the same: failed, it never started)
    'action_not_started': 'The action did not start in time. Nothing was done.',
    # the action was handed to the provider and its answer does not say what happened (services/agent/handlers.py)
    'not_confirmed': 'The result was not confirmed. It may have happened; check it before asking again.',
}


def error_code(error) -> str | None:
    if not error:
        return None
    return next((code for code, words in ACTION_ERRORS.items() if error == words), 'action_failed')


async def execute(client, workspace_id: str, row: Mapping[str, Any], claim: str, me: str | None) -> dict:
    """Run the approved action once and record its result with the claim (the database accepts it once)."""
    handler = HANDLERS.get(str(row.get('kind') or ''))
    ok, result, error = False, {}, ''
    ctx = ActionContext(workspace_id, me, str(row.get('conversation_id')), str(row.get('id')), client)
    if handler is None:
        error = await unavailable(ctx, row)
    else:
        try:
            out = await asyncio.wait_for(handler.run(ctx, dict(row.get('payload') or {})), timeout=RUN_TIMEOUT)
            ok, result = True, dict(out or {})
        except asyncio.TimeoutError:
            # the run was stopped at its time limit: what the provider did is not known (the card says so, and
            # the action's own handler has closed its receipt as unknown before the stop went through). Only when
            # the handler itself says the provider was never asked is it "did not start": the card and the receipt
            # then both say failed, nothing was done
            error = ACTION_ERRORS['action_not_started' if ctx.progress.get('asked') is False else 'action_timeout']
        except Exception as exc:  # noqa: BLE001 - the action's own failure, said plainly, never retried
            logger.warning('approved action %s (%s) failed: %s', row.get('id'), row.get('kind'), type(exc).__name__)
            error = (str(exc) or 'The action failed.')[:300]
    try:
        return await asyncio.to_thread(_rpc, client, 'kalmex_chat_approval_finish', {
            'p_user': workspace_id, 'p_approval': str(row.get('id')), 'p_claim': claim, 'p_ok': ok,
            'p_result': json.loads(json.dumps(result, default=str)), 'p_error': error or None})
    except Exception as exc:  # noqa: BLE001
        # the action ran (or failed) but its result could not be saved: it stays "approved" and shows
        # "outcome unknown" after UNKNOWN_AFTER; it is never run again by itself
        logger.error('result of approved action %s not saved (%s)', row.get('id'), type(exc).__name__)
        return {**dict(row), 'status': 'approved'}
