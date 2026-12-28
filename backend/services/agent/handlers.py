"""The approved actions of the agent: one handler per outward tool, under S14's approval contract (docs/CHAT.md).

The approval card holds exactly the content the agent proposed (`payload.content`) and its hash. When the thread's
author presses Approve, S14 hands the approval's own stored payload to the handler here, once:

  - the content must still match its hash (the approval is bound to exactly what was shown; any change voids it);
  - nothing runs while the business is paused (the card then says it failed and why; nothing was done);
  - the action runs through the business's connection with the approval's id as its idempotency key, so even a
    repeated call of the connection does it once;
  - the outcome's receipt is updated with what the connection read from the provider's answer (sent, done,
    waiting, failed or unknown) and with the approval that allowed it (its id and who approved); an answer that
    does not confirm the action is never recorded as done, and no answer at all once the provider was asked (a
    timeout, a dropped line, the card's own time limit) is never recorded as failed: both are unknown, the card
    says "Not confirmed", and nothing is repeated by itself. An action the provider only queued says "Waiting for
    the provider", not done.

A rejected or expired card never reaches a handler; its receipt shows the card's state.
"""
from __future__ import annotations

import asyncio
import logging

from services import chat_approvals
from services.agent import connectors
from services.agent import receipts as receipts_mod
from services.agent.gate import APPROVAL_PREFIX, content_hash
from services.agent.tools import BY_NAME, CATALOG

logger = logging.getLogger(__name__)

_memory_stores: dict[str, object] = {}


def use_memory_store(workspace_id: str, store) -> None:
    _memory_stores[str(workspace_id)] = store


def drop_memory_store(workspace_id: str) -> None:
    _memory_stores.pop(str(workspace_id), None)


def store_for(ctx):
    found = _memory_stores.get(str(ctx.workspace_id))
    if found is not None:
        return found
    from services.agent.store import ChatRecords
    return ChatRecords(ctx.client, ctx.workspace_id, ctx.person_id, ctx.conversation_id)


def check(payload) -> dict:
    tool = str((payload or {}).get('tool') or '')
    spec = BY_NAME.get(tool)
    if spec is None or not spec.outward:
        raise ValueError('not an action the agent may propose')
    content = dict(payload.get('content') or {})
    if payload.get('content_hash') != content_hash(tool, content):
        raise ValueError('the action does not match its content')
    out = {'tool': tool, 'content': content, 'content_hash': payload['content_hash']}
    if payload.get('recipients') is not None:
        # the card's recipient list: each value exactly what the action sends, or no card at all (services/agent/
        # card_recipients.py `checked`)
        from services.agent import card_recipients
        out['recipients'] = card_recipients.checked(tool, content, payload['recipients'])
    repeats = payload.get('repeats')
    if isinstance(repeats, dict) and (repeats.get('receipt_id') or repeats.get('key') or repeats.get('approval_id')):
        # the earlier receipt of exactly this action whose result was not confirmed (services/agent/gate.py)
        out['repeats'] = {k: str(repeats[k])[:200] for k in ('receipt_id', 'key', 'approval_id', 'at')
                          if repeats.get(k)}
    return out


async def run(ctx, payload) -> dict:
    from services.agent import autonomy
    tool = str(payload.get('tool') or '')
    content = dict(payload.get('content') or {})
    spec = BY_NAME.get(tool)
    store = store_for(ctx)
    key = f'approval:{ctx.approval_id}'
    allowed = receipts_mod.by_approval(ctx.approval_id, ctx.person_id)      # the card, and who pressed Approve
    asked = False               # from the moment the provider (or the store) is asked, no answer means "not known"
    progress = getattr(ctx, 'progress', None)
    if isinstance(progress, dict):
        progress['asked'] = False       # the card's own time limit reads this (services/chat_approvals.py `execute`)
    try:
        if spec is None or payload.get('content_hash') != content_hash(tool, content):
            raise RuntimeError('This action no longer matches what was shown. Nothing was done.')
        if await autonomy.is_paused(ctx.workspace_id, ctx.client):
            raise RuntimeError('Kalmex is paused, so nothing was done. Ask again after resuming.')
        # the card's run is a step of its own: one fresh snapshot of the business for its tools (S18 -
        # BUSINESS-READ-S1-FIX), never the defaults (UTC, English, no business)
        from services import business_context
        known = await asyncio.to_thread(business_context.read, ctx.client, ctx.workspace_id)
        from services.agent import tool_context
        tctx = tool_context.build(ctx.workspace_id, ctx.person_id, ctx.conversation_id,
                                  client=ctx.client if ctx.client is not None else getattr(store, 'client', None),
                                      business=known, timezone=known.zone, now=known.now(),
                                      **({'language': known.language} if known.language else {}))
        # what the action spends is tagged with the receipt the card already has
        receipt_id = await asyncio.to_thread(_receipt_id, store, key)
        action_key = _act_key(payload, tool, key)
        asked = _asked(progress)
        result = await receipts_mod.carry_out(connectors.for_workspace(ctx.workspace_id), tool, content,
                                              action_key, tctx, receipt_id=receipt_id)
    except BaseException as exc:  # noqa: BLE001 - said on the card and in the receipt, never retried by itself
        reason = (str(exc) or type(exc).__name__)[:300] if isinstance(exc, Exception) else \
            'this run was stopped before the action started'
        unknown = asked and not receipts_mod.refused(exc) and not isinstance(exc, LookupError)
        # once the provider was asked, anything but its own "no" (no answer in time, a dropped line, this run
        # stopped at the card's time limit) leaves the outcome unknown; before that, nothing was done: failed.
        # The receipt is closed here in every case (also while this run is being cancelled: the write is shielded)
        extra = ({**receipts_mod.no_answer(exc), 'allowed_by': allowed} if unknown else
                 {'reason': reason, 'outcome': 'failed', 'allowed_by': allowed})
        await asyncio.shield(asyncio.to_thread(_receipt, store, key, spec, tool, content, 'failed', extra, ctx))
        if not isinstance(exc, Exception):
            raise
        raise RuntimeError(NOT_CONFIRMED if unknown else reason) from exc
    receipt = result.answer
    status, extra = receipts_mod.acted(result)
    extra = {**extra, 'allowed_by': allowed}
    if result.outcome not in ('sent', 'done', 'waiting'):
        # the provider said it failed, or did not say: the receipt keeps that word, and the card does not say done
        await asyncio.to_thread(_receipt, store, key, spec, tool, content, status, extra, ctx)
        raise RuntimeError(NOT_CONFIRMED if result.outcome == 'unknown' else str(extra['reason']))
    # sent or done; or waiting: handed over, and the card says it waits for the provider (never done)
    if isinstance(receipt, dict) and receipt.get('summary_after'):
        # The forget result and receipt record the completed count.
        after = str(receipt['summary_after'])
        await asyncio.to_thread(_receipt, store, key, spec, tool, {}, status, extra, ctx, after)
        return {'summary': f'{spec.label}: {after}', 'receipt': receipt, 'outcome': result.outcome}
    from services.agent.saved import saved_line
    if result.outcome == 'done' and (saved := saved_line(spec, content, receipt, tctx)):
        await asyncio.to_thread(_receipt, store, key, spec, tool, content, status, extra, ctx, saved)
        return {'summary': saved, 'receipt': receipt, 'outcome': result.outcome}
    summary = spec.summary(content) if spec.summary else spec.label
    await asyncio.to_thread(_receipt, store, key, spec, tool, content, status, extra, ctx)
    return {'summary': f'{spec.label}: {summary}', 'receipt': receipt, 'outcome': result.outcome}


# the words the card keeps for an action whose result is not known (services/chat_approvals.py reads them as the
# code `not_confirmed`, and the one reader of outcomes tells the card as unknown, never as failed)
NOT_CONFIRMED = chat_approvals.ACTION_ERRORS['not_confirmed']


def _asked(progress) -> bool:
    """The provider (or the store) is asked now: said on the run's own context too, for the card's time limit."""
    if isinstance(progress, dict):
        progress['asked'] = True
    return True


def _act_key(payload, tool: str, key: str) -> str:
    """The idempotency key the action is carried out with: the card's own receipt key, or, for the approved repeat
    of an action whose earlier result was not confirmed, that earlier receipt's key (a provider that takes an
    idempotency key then does it once)."""
    earlier = payload.get('repeats') if isinstance(payload.get('repeats'), dict) else {}
    return str(earlier['key'])[:200] if earlier.get('key') else key


def _receipt_id(store, key):
    try:
        return store.receipt_id(key)
    except Exception as exc:  # noqa: BLE001 - the action still runs; only its cost tag is missing
        logger.warning('the receipt of %s could not be read before it ran (%s)', key, type(exc).__name__)
        return None


def _receipt(store, key, spec, tool, content, status, extra, ctx, summary=None):
    try:
        store.receipt(key, {'kind': spec.kind if spec else 'send', 'status': status,
                            'action': spec.label if spec else tool,
                            'summary': summary if summary is not None else
                            (spec.summary(content) if spec and spec.summary else tool),
                            'detail': {'tool': tool, 'content': content, **extra}}, approval_id=ctx.approval_id)
    except Exception as exc:  # noqa: BLE001 - the card itself still shows the outcome
        logger.warning('receipt of approval %s not saved (%s)', ctx.approval_id, type(exc).__name__)


def retired(ctx, row):
    """An approval from a prior version can be settled without dispatching its stored tool."""
    payload = row.get('payload') or {}
    tool = str(payload.get('tool') or row.get('kind') or '')
    reason = chat_approvals.ACTION_ERRORS['action_unavailable']
    _receipt(store_for(ctx), f'approval:{ctx.approval_id}', None, tool, payload.get('content') or {}, 'failed',
             {'outcome': 'failed', 'reason': reason, 'reason_code': 'action_unavailable',
              'allowed_by': receipts_mod.by_approval(ctx.approval_id, ctx.person_id)}, ctx)


def register_all() -> None:
    for spec in CATALOG:
        if spec.outward:
            chat_approvals.register(APPROVAL_PREFIX + spec.name, run, title=spec.label, check=check)


register_all()
