"""Remember and forget in the conversation of the new runtime.

Why it failed: the new chat had no way to keep a fact, so "Please remember ..." was answered "OK" while nothing
was stored, a loss from the old engine. The general feature: the conversation keeps, corrects and
forgets facts through the one fact store and its rights, the same writers the Facts window and the old engine use:

    remember(...)   services/stated_facts/provider.StatedFactsMemory.remember: the quote checked against THIS
                    message, then kalmex_fact_remember_v2 with the person's own token and the request's own chat turn
                    (the request begin writes it with the person as its author); a correction is a remember that
                    names the fact it replaces (`replaces`, its short id from the business block)
    forget(...)     forget_soft by default, forget_fact (begin, scan, finish) only on a confirmed explicit erase.
                    Both use the Facts window's writer with the person's own token (only the
                    person who said it, or an owner or admin, may), and only as What Kalmex may do allows deleting
                    (the registry's settings.permissions read: off refuses, Pause all holds it, and ask first, the
                    default, asks IN THE CHAT: the first call removes nothing and hands the facts to the conversation,
                    which adds Kalmex's own question line under the answer and keeps a `forget_confirm` note with it;
                    the person's answer to the open question, tagged by the model and checked against the record,
                    forgets exactly those facts, as they were when asked: S15.30)

Every result says plainly whether anything was kept or forgotten (`saved`, `forgotten`); a failure keeps or removes
nothing and says so. Recall needs nothing here: the business block of every message carries the standing facts the
asker may see (services/mind/facts.py), and business.facts lists them all.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from types import SimpleNamespace

logger = logging.getLogger(__name__)

WORDS = {
    'not_in_use': 'Nothing was kept or forgotten: no signed-in person is asking.',
    'no_ids': 'Nothing on record matched the facts named (they may already be forgotten); nothing more was removed.',
    'paused': 'Kalmex is paused (Pause all), so nothing was forgotten.',
    'off': 'What Kalmex may do does not allow deleting, so nothing was forgotten.',
    # forgetting in the chat when deleting is "Ask first": Kalmex itself adds the question as its own line under the reply
    'ask': ('Nothing was forgotten yet: Kalmex asks first before deleting (What Kalmex may do). Kalmex asks the person '
            'in its own line under your reply, naming exactly what would be forgotten, so do not ask it yourself: say '
            'only that confirmation is needed, without repeating any fact. Use the confirmation tag on their later answer.'),
    'no_question': 'Nothing was forgotten. Open What Kalmex knows to review the fact and confirm removal.',
    'changed': 'Skipped {n} because they changed or were already gone when you confirmed.',
    'changed_all': 'Nothing was forgotten. The facts changed or were already gone when you confirmed.',
    'untrusted': ('Nothing was forgotten: this turn read outside text (an e-mail, a page or a file), and only the '
                  "person's own yes in their own message can confirm a forget. Ask them in your own words."),
    'failed': 'The forget could not be completed, so nothing was removed.',
    'limited': 'Too many forgets in the last hour, so nothing more was forgotten now. Try again later.',
    'not_theirs': 'Only the person who said it, or an owner or admin, can forget this; nothing was forgotten.',
    # a held style in the chat: Kalmex itself adds the question as its own line under the reply (check 2 H1)
    'held': ('Nothing was changed yet: this would replace a saved style (would_replace). Kalmex asks the person to '
             'confirm in its own line under your reply, so do not ask it yourself: say in one short line what would '
             'change. Use the confirmation tag on their later answer.'),
}


def _ctx(client, workspace_id: str, person_id: str, request_id: str, message: str, chat: str = ''):
    """What the fact store's remember reads of the turn: the person's own client, the request's chat turn and its chat
    (where the earlier turn that asked to confirm a style is found: provider._held_style)."""
    return SimpleNamespace(client=client, workspace_id=str(workspace_id), person_id=str(person_id),
                           turn_id=str(request_id), job_id=None, question=message or '', business=None,
                           conversation_id=str(chat or '') or None, records='requests')


async def remember(client, workspace_id: str, person_id: str | None, request_id: str, message: str,
                   args: dict, *, chat: str = '', asked: list | None = None, saved_into: list | None = None,
                   confirmation: dict | None = None, keep_field: str | None = None) -> str:
    """Keep one fact the person stated in this message (or correct one, by `replaces`). The result's `saved` is the
    store's own answer: true only when the fact was written and read back. A style that would replace a saved one is
    held: what the person is asked to confirm goes into `asked` (the request keeps it as a note of its answer through
    provider.asked_metrics), never into the model's result; their confirmation in a later request of `chat` then
    replaces the style (S18 - CAUSE-G-SHORT-ANSWERS check 1 H2)."""
    from services.stated_facts.provider import StatedFactsMemory
    if not person_id or client is None:
        return json.dumps({'saved': False, 'note': WORDS['not_in_use']})
    details = {k: str(v) if v is not None and not isinstance(v, bool) else v for k, v in (args or {}).items()}
    fact = details.pop('fact', '') or details.get('label') or ''
    try:
        ctx = _ctx(client, workspace_id, person_id, request_id, message, chat)
        ctx.confirmation = confirmation
        ctx.keep_field = keep_field
        got = await StatedFactsMemory().remember(ctx, fact, **details)
    except Exception as exc:  # noqa: BLE001 - nothing is said to be kept that was not
        logger.warning('a fact from the chat was not kept (%s)', type(exc).__name__)
        got = {'saved': False, 'note': 'The fact could not be kept right now; nothing was saved.'}
    out = {k: got[k] for k in ('saved', 'conflict', 'already', 'fact', 'id', 'status', 'in_force', 'note', 'needs_confirmation', 'would_replace',
                               'compare_first', 'saved_styles') if k in got}
    out['saved'] = bool(got.get('saved'))
    if out['saved'] and out.get('id'):
        await _line(client, workspace_id, person_id, request_id, out['id'], saved_into)
    if got.get('needs_confirmation') and isinstance(got.get('confirm'), dict) and asked is not None:
        # the conversation adds the question itself, with its committed answer (`old`: the person's own saved words it
        # would replace, from the store's one rule, store.person_words; check 3 M2)
        asked.append(dict(got['confirm']))
        out['note'] = WORDS['held']
    return json.dumps(out, default=str)


async def _line(client, workspace_id: str, person_id: str, request_id: str, short: str, saved_into: list | None) -> None:
    """The saved line of a fact kept in this request (`fact.saved` note, S18.387): once per fact, read back from the
    store, so what the line says is what the store holds. A fact whose row cannot be read has no line."""
    if saved_into is None:
        return
    from services.stated_facts import keep
    try:
        got = await asyncio.to_thread(keep.describe, client, workspace_id, person_id, short, request_id)
    except Exception as exc:  # noqa: BLE001 - no line is better than a line the store did not give
        logger.warning('a saved fact could not be read back for its line (%s)', type(exc).__name__)
        return
    if got is not None and not any(x['id'] == got['id'] for x in saved_into):
        saved_into.append(got)


def _delete_mode(client, workspace_id: str) -> str:
    """'paused', or the mode of deleting in What Kalmex may do ('auto', 'ask', 'off'), by the registry's one read."""
    from services.registry import reads
    row = reads.settings_permissions(client, str(workspace_id))['row']
    if row.get('paused'):
        return 'paused'
    return str((row.get('modes') or {}).get('delete') or 'ask')


def _forget_ids(client, workspace_id: str, person_id: str, ids, erase=False) -> list[str]:
    from services.stated_facts import provider, store
    viewer = provider._viewer(client, str(workspace_id), str(person_id))
    rows = store.read(client, viewer, statuses=('active', 'unconfirmed', 'forgotten') if erase else ('active', 'unconfirmed'))
    return store.resolve(ids, rows)


FORGET_KEY = 'forget_confirm'     # the note of an answer that asked to forget (read by open_form.pending_changes)
SHOWN_MAX = 5                     # facts named in the question line; the rest are "and N more"
def mark(row: dict) -> str:
    """What a fact was when it was asked about: a change of its words, its dates, or a newer value of it changes this."""
    keys = ('id', 'label', 'value', 'valid_from', 'valid_until', 'status', 'replaced_by_id')
    return hashlib.sha256('\x1f'.join(str(row.get(k)) for k in keys).encode('utf-8')).hexdigest()[:16]


def forget_metrics(asked) -> dict:
    """What a turn keeps of the forgets it asked the person to confirm: {forget_confirm: [{ids, marks}]}, the
    one writer of what `_held_forget` reads. The database links the ids and clears the note at finish."""
    out = [{k: a[k] for k in ('ids', 'marks', 'erase', 'scopes') if k in a} for a in asked or () if isinstance(a, dict) and a.get('ids')]
    return {FORGET_KEY: out} if out else {}


def _may_forget(viewer, row: dict, rows: list[dict]) -> bool:
    """The store's own rule (kalmex_private.fact_may_change), for the question only: the database decides again when
    the forget runs. Personal: only the person. Business: owners and admins, or the member who stated every value."""
    if row.get('scope') == 'personal':
        return str(row.get('person_id')) == str(viewer.person_id)
    if viewer.manager:
        return True
    return not any(r.get('scope') == 'business' and r.get('subject') == row.get('subject')
                   and str(r.get('stated_by')) != str(viewer.person_id) for r in rows)


def _describe(client, workspace_id: str, person_id: str, ids: list[str]) -> tuple[list[dict], int]:
    """(the facts this person may forget among `ids`, as {id, mark, shown}; how many they may not)."""
    from services.stated_facts import provider, store
    viewer = provider._viewer(client, str(workspace_id), str(person_id))
    rows = list(store.read(client, viewer, statuses=store.REVIEW))
    mine = []
    refused = 0
    for r in rows:
        if str(r['id']) not in ids:
            continue
        if not _may_forget(viewer, r, rows):
            refused += 1
            continue
        text = (store.person_words(r) or ': '.join(str(r.get(k)) for k in ('label', 'value') if r.get(k))).strip()
        if r.get('status') == 'forgotten':
            text = f"{r['label']}: {r['value']}"
        mine.append({'id': str(r['id']), 'mark': mark(r), 'shown': text if r.get('status') == 'forgotten' else text[:200]})
    order = {i: n for n, i in enumerate(ids)}
    return sorted(mine, key=lambda m: order[m['id']]), refused


def _now(client, workspace_id: str, person_id: str, ids: list[str]) -> dict:
    from services.stated_facts import provider, store
    viewer = provider._viewer(client, str(workspace_id), str(person_id))
    return {str(r['id']): r for r in store.by_ids(client, viewer, ids, statuses=store.REVIEW)}


async def _ask(client, workspace_id: str, person_id: str, ids: list[str], asked: list | None, erase=False) -> str:
    """The first call: nothing is removed. What would go is handed to the conversation (`asked`), which adds Kalmex's
    own question line under the answer and keeps `forget_confirm` with it, both or neither."""
    if asked is None:
        return json.dumps({'forgotten': False, 'note': WORDS['no_question']})
    mine, refused = await asyncio.to_thread(_describe, client, workspace_id, person_id, ids)
    if not mine:
        return json.dumps({'forgotten': False, 'note': WORDS['not_theirs'] if refused else WORDS['no_ids']})
    asked.append({'ids': [m['id'] for m in mine], 'marks': [m['mark'] for m in mine],
                  'shown': [m['shown'] for m in mine]})
    if erase:
        from services.stated_facts.forget import preview
        removing, staying, scopes = {}, {}, {}
        try:
            for item in mine:
                plan = await asyncio.to_thread(preview, client, workspace_id, item['id'])
                scopes[item['id']] = plan['mark']
                for row in plan['removing']:
                    removing[row['id']] = f"{row['label']}: {row['value']}"
                for row in plan['staying']:
                    staying[row['id']] = f"{row['label']}: {row['value']}"
        except Exception:
            asked.pop()
            return json.dumps({'forgotten': False, 'note': WORDS['failed']})
        asked[-1].update(erase=True, scopes=scopes, shown=list(removing.values()),
                         staying=[v for k, v in staying.items() if k not in removing])
    from services.stated_facts import trail
    try:
        asked[-1]['copies'] = await asyncio.to_thread(trail.copies, client, workspace_id, asked[-1]['ids'])
    except Exception as exc:
        logger.warning('Copy count unavailable (%s)', type(exc).__name__)
    note = WORDS['ask'] + (' ' + WORDS['not_theirs'] if refused else '')
    return json.dumps({'forgotten': False, 'asked': len(mine), 'note': note})


async def _confirm(client, workspace_id: str, person_id: str, held: dict, named: list) -> str:
    """The person said yes to the question just asked: forget exactly those facts (all of them, or those the model
    names among them), each only if it is still what it was when asked."""
    from services.stated_facts import store
    held_ids = [str(i) for i in held.get('ids') or []]
    marks = [str(m) for m in held.get('marks') or []]
    if len(marks) != len(held_ids):
        return json.dumps({'forgotten': False, 'note': WORDS['failed']})
    chosen = set(store.resolve(named, [{'id': i} for i in held_ids])) if named else set(held_ids)
    chosen = chosen or set(held_ids)
    try:
        now = await asyncio.to_thread(_now, client, workspace_id, person_id, held_ids)
    except Exception as exc:  # noqa: BLE001 - unreadable: nothing is removed
        logger.warning('the facts of a forget question could not be read (%s)', type(exc).__name__)
        return json.dumps({'forgotten': False, 'note': WORDS['failed']})
    erase = held.get('erase') is True
    statuses = ('active', 'unconfirmed', 'forgotten') if erase else ('active', 'unconfirmed')
    go, changed = [], 0
    for fid, was in zip(held_ids, marks):
        if fid not in chosen:
            continue
        row = now.get(fid)
        if row is None or row.get('status') not in statuses or mark(row) != was:
            changed += 1
        else:
            go.append(fid)
    if not go:
        return json.dumps({'forgotten': False, 'changed': changed, 'note': WORDS['changed_all']})
    return await _run(client, workspace_id, person_id, go, changed, erase=erase, request=held.get('turn'),
                      scopes=held.get('scopes'))


async def forget(client, workspace_id: str, person_id: str | None, args: dict, *, chat: str = '', request_id: str = '',
                 message: str = '', asked: list | None = None, tainted: bool = False,
                 confirmation: dict | None = None) -> str:
    """Forget the facts the person named (their short ids), by the Facts window's own forget, as What Kalmex may do
    allows deleting. The result's `forgotten` counts what the database removed; anything else removed nothing.
    Ask first (the default): the first call only asks (`asked`); the conversation resolves a tagged answer
    against this person's open question and passes only its stored ids and marks. `tainted`: this turn read outside
    text; it can ask, never confirm."""
    if not person_id or client is None:
        return json.dumps({'forgotten': False, 'note': WORDS['not_in_use']})
    try:
        how = await asyncio.to_thread(_delete_mode, client, workspace_id)
    except Exception as exc:  # noqa: BLE001 - an unreadable setting is a pause (fails closed)
        logger.warning('What Kalmex may do could not be read for a forget (%s)', type(exc).__name__)
        how = 'paused'
    if how not in ('paused', 'off'):
        # the one pause reader of the engine too (it also counts the older background switch; fails closed: RL6)
        from services.agent import autonomy
        try:
            if await autonomy.is_paused(str(workspace_id), client):
                how = 'paused'
        except Exception:  # noqa: BLE001 - unreadable is a pause
            how = 'paused'
    if how in ('paused', 'off'):
        return json.dumps({'forgotten': False, 'note': WORDS[how]})
    named = list((args or {}).get('ids') or [])
    if confirmation is not None:
        if tainted:
            return json.dumps({'forgotten': False, 'note': WORDS['untrusted']})
        return await _confirm(client, workspace_id, person_id, confirmation, named)
    erase = (args or {}).get('erase') is True
    ids = await asyncio.to_thread(_forget_ids, client, workspace_id, person_id, named, erase)
    if not ids:
        return json.dumps({'forgotten': False, 'note': WORDS['no_ids']})
    if how == 'ask' or erase:
        return await _ask(client, workspace_id, person_id, ids, asked, erase)
    return await _run(client, workspace_id, person_id, ids, 0)


async def _run(client, workspace_id: str, person_id: str, ids: list[str], changed: int, *, erase=False, request=None, scopes=None) -> str:
    """Soft forget is atomic. Explicit erase runs the existing scan for each named fact."""
    from services.stated_facts import forget as one_forget, store
    # `ids`: the short id of each fact the database removed, so every receipt names its own fact (a claim about N
    # facts needs N of them: services/brain/conversation.fact_outcomes, services/agent/checks.claims)
    done: list[str] = []
    extra = {'changed': changed} if changed else {}
    if not erase:
        try:
            await one_forget.forget_soft(client, workspace_id, person_id, ids, request)
        except Exception as exc:
            note = WORDS['not_theirs'] if 'fact_forget_role' in str(exc) else WORDS['failed']
            return json.dumps({'forgotten': False, 'note': note})
        done = [store.short_id({'id': fid}) for fid in ids]
    for fid in ids if erase else ():
        try:
            out = await one_forget.forget_fact(client, str(workspace_id), str(person_id), fid, (scopes or {})[fid])
        except one_forget.ForgetLimited:
            return json.dumps({'forgotten': bool(done), 'facts': len(done), 'ids': done, 'note': WORDS['limited'], **extra})
        except Exception as exc:  # noqa: BLE001 - one forget finishes in one transaction: this one removed nothing
            note = WORDS['not_theirs'] if 'fact_forget_role' in str(exc) else WORDS['failed']
            logger.warning('a forget from the chat failed (%s)', type(exc).__name__)
            return json.dumps({'forgotten': bool(done), 'facts': len(done), 'ids': done, 'note': note, **extra})
        if (out or {}).get('code') == 'forget_expired':
            return json.dumps({'forgotten': bool(done), 'facts': len(done), 'ids': done,
                               'note': str(out.get('detail') or WORDS['failed']), **extra})
        done.append(store.short_id({'id': fid}))
    n = len(done)
    from services.brain.words import words
    if erase:
        note = words('chat.state.erased_one' if n == 1 else 'chat.state.erased_many', count=n)
    else:
        note = words('chat.state.forgot_one' if n == 1 else 'chat.state.forgot_many', count=n)
    if changed:
        note += ' ' + WORDS['changed'].format(n=changed)
    return json.dumps({'forgotten': True, 'facts': n, 'ids': done, 'note': note, **extra})
