"""The agent's memory provider (services/agent/memory.py), built on the fact store (feature 3.2, S15 rebuilt).

    remember   the agent's tool, inside the turn of the person's own message: the quote is found in that message (word
               for word), pasted or forwarded text is marked as such, and kalmex_fact_remember_v2 writes it with the
               person's own token (the database takes the speaker, role, time and thread from the turn itself)
    recall     the facts that match a subject, with their origin
    (forget    is not here: the one path is services/stated_facts/forget.forget_fact, from the chat or the Facts window)

Two styles are kept apart: how a person wants Kalmex to talk to them (their
own, `style.chat.*`) and how the business wants messages for other people written (the business's, `style.customers.*`).
A style is never overridden silently: a new one that would replace a saved one is held (`needs_confirmation`), the
reply asks the person, and it is saved only in a later turn of the same chat, by the same person, after the turn
that asked (`_held_style`). Typed rules compare by kind. Only other wishes need the model to say whether
they replace a saved style or stand beside it (`compare_first`).

Everything reads and writes with the client of the request (the person's own token): the row rules decide what a
person sees, and store.may_see checks again. A business whose `facts` flag is off gets the null provider's answers.
"""
from __future__ import annotations

import asyncio
import re
import logging
from datetime import date, timezone
from typing import NamedTuple

from services.brain.answer_rules import RULE_KINDS
from services.agent.memory import NullMemory
from services.stated_facts import mode, store, terms, trail

logger = logging.getLogger('kalmex.facts')

NOT_IN_CHAT = 'Facts are kept only from what a person says in a chat message; nothing was kept.'
NOT_ASKED = ('This business keeps a fact only when the person asks Kalmex to remember it, and this message does not '
             'ask that; nothing was kept.')
NO_QUOTE = ("Not kept: a fact is kept only with the person's own words from this message (quote them exactly).")
RESTATED = ('Not kept: the value repeats the earlier value ("{part}"). Call remember again with a value that states only '
            'what is true now; the earlier value stays on record as history and is never given.')
DROPPED = ('Not kept: the saved value also says "{part}", and the new value leaves it out, so it would be lost (saved now: '
           '"{old}"). Call remember again with the whole value: the part that changed as it is now, and every other part '
           'as it was, with replaces {id}. Only when the person\'s own words end that part too, send the new value as it is with whole true.')
# Two styles and no silent override
STYLE_WAITS = ('Nothing was changed: this would replace a saved style ("{old}"). Tell the person in one line what it '
               'replaces and ask them to confirm. When they confirm, call remember again with replaces {id}.')
STYLE_COMPARE = ('Nothing was kept yet: these styles are already saved for the same thing. If the new instruction '
                 'replaces or contradicts one of them, call remember again with replaces (its id); the person is then '
                 'asked to confirm. If it stands beside them, call remember again with beside true.')
HELD_TURNS = 4               # how far back the turn that asked for the confirmation may be
CONFIRM_KEY = 'style_confirm'
CONFIRM_FIELDS = ('replaces', 'style', 'rule_kind', 'subject', 'label', 'value', 'quote')


def asked_metrics(asked) -> dict:
    """What a turn keeps of the styles it asked the person to confirm (each remember result's `confirm`, one per style
    it would replace): {style_confirm: [...]}, the one writer of what `_held_style` reads. The chat keeps it as a note of its request's answer
    (services/brain/conversation.py), the record the person's own token reads (S18 - CAUSE-G-SHORT-ANSWERS check 1
    H2). Only CONFIRM_FIELDS are kept. {} when it asked nothing."""
    out, seen = [], set()
    for a in asked or ():
        if isinstance(a, dict) and a.get('replaces') and str(a['replaces']) not in seen:
            seen.add(str(a['replaces']))
            out.append({k: a[k] for k in CONFIRM_FIELDS if k in a})
    return {CONFIRM_KEY: out} if out else {}


def _asking(ctx) -> list[dict]:
    """The newest earlier turns of this chat, each {id, message, author_id, asked}: in the chat, its requests and the
    `style_confirm` note of their answers (kalmex_requests, kalmex_request_answers: what the person's own token reads,
    as the chat's history does); in the old runtime, its turns' metrics (kalmex_chat_turns, the server's client)."""
    client, ws, chat = ctx.client, ctx.workspace_id, ctx.conversation_id
    if getattr(ctx, 'records', '') != 'requests':
        from services.brain.model_feed import visible_ids

        rows = (client.table('kalmex_chat_turns')
                .select('id,message,author_id,status,asked:metrics->style_confirm')
                .eq('user_id', ws).eq('conversation_id', chat).eq('status', 'done')
                .neq('id', ctx.turn_id).order('created_at', desc=True).limit(HELD_TURNS).execute().data or [])
        keep = visible_ids(client, ws, 'turn', (r['id'] for r in rows))
        return [r for r in rows if r['id'] in keep]
    from services.brain.model_feed import chat_rows

    rows = [r for r in reversed(chat_rows(client, ws, chat, HELD_TURNS + 1)) if str(r['id']) != str(ctx.turn_id)]
    return [{**r, 'asked': [item
                            for note in (r.get('answer') or {}).get('notes') or []
                            if isinstance(note, dict) and isinstance(note.get(CONFIRM_KEY), list)
                            for item in note[CONFIRM_KEY]]}
            for r in rows[:HELD_TURNS]]


def _held_style(ctx, replaces_id: str) -> dict | None:
    """The earlier turn of this chat, by this person, that asked them to confirm replacing this very style (what
    `asked_metrics` kept when the save was held: `_asking`). None: nobody was asked, so nothing may be replaced yet.
    Never the turn that is running: a style is not held and replaced in one turn."""
    if not replaces_id or not getattr(ctx, 'conversation_id', None):
        return None
    try:
        rows = _asking(ctx)
    except Exception as exc:  # noqa: BLE001 - unreadable: nobody was asked, as far as this turn knows
        logger.warning('the turns that asked to confirm a style could not be read (%s)', type(exc).__name__)
        return None
    for r in rows[:1]:        # a yes answers the question just asked: after another turn it answers something else
        if str(r.get('id')) == str(ctx.turn_id) or str(r.get('author_id') or ctx.person_id) != str(ctx.person_id):
            continue
        for asked in r.get('asked') or []:
            if isinstance(asked, dict) and str(asked.get('replaces')) == str(replaces_id):
                return {'turn': str(r['id']), 'message': str(r.get('message') or ''), **asked}
    return None


def _a_yes_to(held: dict, value: str, quote: str, message: str) -> bool:
    """A held change is confirmed only by a yes that carries the person's own words of that held change: a quote, and
    that quote stands in the message that held it. Nothing else is a yes: no quote, a paraphrase, a quote of this
    message's own new wish, or the same value without the words (S18.298 M1; before: a quote not found in this
    message counted as the yes). Another style message is its own statement: the held change ends, this one is held
    with its own question, and the held quote never carries over (S18 - FIX-ANSWER-RULE-CONFIRM, check 2 M2)."""
    if not quote or not str(quote).strip():
        return False
    return bool(terms.find_quote(quote, held.get('message') or ''))


STATUS_NOTES = {
    'active': 'Kept; it is in force from now on.',
    'replaced': 'Kept as an earlier value: a newer statement of the same thing stays in force.',
}


def _viewer(client, workspace_id: str, person_id: str) -> store.Viewer:
    """The person asking, with their role in this business now and the name they are shown by."""
    role, name = 'member', ''
    try:
        from services.auth import principal
        who = principal()
        if who is not None and str(who.workspace_id) == str(workspace_id) and str(who.person_id) == str(person_id):
            role = who.role or 'member'
            name = (getattr(who, 'email', '') or '').split('@', 1)[0]
            return store.Viewer(str(workspace_id), str(person_id), role, name)
    except Exception:  # noqa: BLE001 - read the membership below
        pass
    try:
        role = _member_role(client, workspace_id, person_id) or 'member'
    except Exception:  # noqa: BLE001 - the least access
        role = 'member'
    return store.Viewer(str(workspace_id), str(person_id), role, name)


def _member_role(client, workspace_id: str, person_id: str) -> str | None:
    """The person's role in the business now (None: not a member). A person's own token cannot read workspace_members:
    the hosted database grants the signed-in role no SELECT on it. With a person's token the role
    comes from the team list, the guarded function every member may call. A server's client (a background job's) has
    no signed-in person, so the team list refuses it; the membership is then read with the server's own client
    (get_supabase() outside a request: the job's bound client, or the trusted scope's), never with the client handed
    in, and never while serving a person's request."""
    try:
        rows = client.rpc('kalmex_workspace_members', {'p_workspace': str(workspace_id)}).execute().data or []
    except Exception:  # noqa: BLE001 - no signed-in person: a server's client
        rows = None
    if rows is not None:
        return next((str(r['role']) for r in rows if str(r.get('user_id')) == str(person_id) and r.get('role')), None)
    from services import supabase_client
    if supabase_client.in_request():
        return None
    rows = (supabase_client.get_supabase().table('workspace_members').select('role').eq('workspace_id', workspace_id)
            .eq('user_id', person_id).limit(1).execute().data or [])
    return (rows[0].get('role') if rows else None) or None


def _known(known, workspace_id: str):
    """The step's one business snapshot (services/business_context.py, S18 - BUSINESS-READ-S1-FIX2): the memory reads
    its zone and its today from it, never a clock or a zone of its own. A caller with none gives an unavailable one
    (UTC, said as such by the step's own block)."""
    if known is not None:
        return known
    from services import business_context
    return business_context.unavailable(workspace_id)


def _zone(known):
    """The business's time zone, from the step's snapshot (UTC when it is not set or could not be read)."""
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(known.zone)
    except Exception:  # noqa: BLE001
        return timezone.utc


def _today(known) -> date:
    return known.today()


def _label_value(fact: str, details: dict) -> tuple[str, str]:
    """What a remember call keeps as its label and value."""
    label = str(details.get('label') or fact or '').strip()[:200]
    value = str(details.get('value') or fact or '').strip()[:2000]
    return label, value


def _fold(text) -> str:
    return ' '.join(str(text or '').casefold().split())


class _Candidate(NamedTuple):
    label: str
    value: str
    scope: str
    style: str | None
    subject: str
    replaces: str
    earlier: dict | None
    kind: str | None


def _candidate(rows, person, fact, details) -> _Candidate:
    replaces = ''
    if details.get('replaces'):
        found = store.resolve([details.get('replaces')], rows)
        replaces = found[0] if found else ''
    named = next((r for r in rows if str(r.get('id')) == replaces), None) if replaces else None
    label, value = _label_value(fact, details)
    # which of the two styles this is: the one the model names, or the one of the saved entry it replaces
    style = details.get('style') if details.get('style') in store.STYLE_SUBJECT else (
        store.style_of(named) if named else None)
    scope = 'personal' if details.get('scope') == 'personal' else 'business'
    if style:
        scope = store.STYLE_PLACE[style][0]       # a chat style is the person's own, a customers style the business's
    subject = terms.subject(str(details.get('subject') or ''), label)
    kind = details.get('rule_kind', 'other') if style else None
    if named is not None and (not details.get('subject') or kind == 'other'):
        subject = str(named.get('subject') or subject)
    if style and not subject.startswith(store.STYLE_SUBJECT[style] + '.'):
        subject = f'{store.STYLE_SUBJECT[style]}.{subject}'[:120]
    earlier = _in_force_for(rows, scope, person, subject, replaces, style, kind)
    if not style and earlier is not None:
        style = store.style_of(earlier)           # a new value of a saved style, however the call named it
        if style:
            kind = details.get('rule_kind', earlier.get('rule_kind') or 'other')
    return _Candidate(label, value, scope, style, subject, replaces, earlier, kind)


def _check(rows, person, turn_id, today, details, candidate: _Candidate):
    label, value, scope, style, subject, replaces, _, kind = candidate
    start, end = _date(details.get('valid_from')), _date(details.get('valid_until'))
    if start and end and end < start:
        start, end = end, start
    if start and end == start and terms.repeats(f'{label} {value}'):
        end = ''                          # something that repeats starts on its date; it does not end on it
    repeat = _repeat(rows, scope=scope, person=person,
                     subject=subject if details.get('subject') or replaces else None,
                     label=label, value=value, start=start, end=end, today=today, turn=turn_id, style=style, kind=kind)
    return start, end, repeat


def _repeat(rows, *, scope, person, subject, label, value, start, end, today, turn, style, kind):
    """Compare typed rules by kind. Ordinary facts still use subject or folded label and style."""
    folded_value = _fold(value)
    for row in rows:
        if row.get('scope') != scope or (scope == 'personal' and str(row.get('person_id')) != str(person)):
            continue
        if kind and kind != 'other':
            if store.style_of(row) != style or row.get('rule_kind') != kind:
                continue
        elif subject:
            if row.get('subject') != subject:
                continue
        elif _fold(row.get('label')) != _fold(label) or store.style_of(row) != style:
            continue
        if _fold(row.get('value')) != folded_value and not _same_limit(kind, row, value):
            continue
        dates = (str(row.get('valid_from') or ''), str(row.get('valid_until') or ''))
        if dates != (start, end) and (end or dates[1] or start > today.isoformat() or store.timing(row, today) != 'now'):
            continue
        pending = row.get('status') == 'unconfirmed'
        if pending and str(row.get('stated_by')) != str(person):
            continue
        if str(row.get('source_turn_id')) == str(turn):
            return {'saved': True, 'id': store.short_id(row), 'status': row['status'], 'in_force': not pending}
        return {'saved': False, 'already': True, 'status': row['status'],
                'fact': {'id': str(row['id']), 'what': row['label'], 'value': row['value']}}
    return None


def _same_limit(kind: str | None, row: dict, value: str) -> bool:
    """The same limit said in other words ("5 sentences", "five sentences"): one wish, nothing to ask about."""
    from services.brain import answer_rules
    if not kind or kind == 'other':
        return False

    def limits(words):
        return {(r.kind, r.limit) for r in answer_rules.read(str(words or ''), 'en', 'saved')
                if r.measured and r.limit is not None and answer_rules.identity(r.kind) == kind}
    new = limits(value)
    return bool(new) and new == (limits(row.get('source_quote')) or limits(row.get('value')))


def _in_force_for(rows: list[dict], scope: str, person_id: str, subject: str, named: str,
                  style=None, kind=None) -> dict | None:
    """Find a typed rule across subjects and dates. Ordinary facts retain named and subject matching."""
    if kind and kind != 'other':
        matches = [r for r in rows if r.get('status') == 'active' and r.get('scope') == scope
                   and (scope == 'business' or str(r.get('person_id')) == str(person_id))
                   and store.style_of(r) == style and r.get('rule_kind') == kind]
        if matches:
            return matches[-1]
        # A named or same-subject legacy row can still be confirmed before backfill.
        rows = [r for r in rows if not r.get('rule_kind') and store.style_of(r) == style]
    for r in rows:
        if named and str(r.get('id')) == named:
            return r
    if named:
        return None
    for r in rows:
        if (r.get('status') == 'active' and r.get('scope') == scope and str(r.get('subject')) == subject
                and not r.get('valid_until')
                and (scope == 'business' or str(r.get('person_id')) == str(person_id))):
            return r
    return None


def _date(value) -> str:
    try:
        return date.fromisoformat(str(value).strip()[:10]).isoformat() if value else ''
    except ValueError:
        return ''


def _rpc(client, fn: str, params: dict):
    return client.rpc(fn, params).execute().data


def _code(exc: Exception) -> str:
    return str(getattr(exc, 'code', '') or '')


def _conflict():
    from services.brain.words import words
    return {'saved': False, 'conflict': True, 'note': words('chat.rule_changed')}


def _not_kept(why: str, exc: Exception | None, *, road: str, turn, payload: dict, said: str) -> None:
    """One log line when a fact was not kept (remark 88, 21 Dec: a staging failure could not be traced from the log).
    The database's own message and code, the function, the road, and the SHAPE of what was sent: its keys, the turn
    id, the quote's length and whether the quote stands in that turn's message. Never the quote or a value."""
    message = ' '.join(str(getattr(exc, 'message', '') or '').split())[:200] if exc is not None else ''
    quote = str(payload.get('quote') or '')
    logger.warning('a fact was not kept (%s): fn=kalmex_fact_remember_v2 road=%s error=%s code=%s message=%r turn=%s '
                   'keys=%s quote_len=%d quote_in_turn=%s', why, road, type(exc).__name__ if exc else '-',
                   _code(exc) if exc else '-', message, turn, ','.join(sorted(payload)), len(quote),
                   bool(quote) and quote in (said or ''))


class StatedFactsMemory:
    """The fact store as the agent's memory."""

    null = NullMemory()

    # ------------------------------------------------------------------ the tools

    async def recall(self, ctx, query: str) -> dict:
        if not ctx.person_id or ctx.client is None:
            return await self.null.recall(ctx, query)
        viewer = await asyncio.to_thread(_viewer, ctx.client, ctx.workspace_id, ctx.person_id)
        rows = await asyncio.to_thread(store.read, ctx.client, viewer)
        known = _known(getattr(ctx, 'business', None), ctx.workspace_id)
        zone, today = _zone(known), _today(known)
        found = store.recall_matches(viewer, rows, query, today=today)
        try:
            recorded = await asyncio.to_thread(trail.record, ctx.client, ctx.workspace_id, ctx.turn_id,
                                               [item['id'] for item in found])
        except Exception as exc:  # noqa: BLE001 - a fact with no provenance is withheld
            logger.warning('a recall trail failed (%s %s)', type(exc).__name__, _code(exc))
            return {'facts': [], 'complete': False}
        by_id = store.index(rows)
        out = []
        for r in found:
            if str(r['id']) not in recorded:
                continue
            ended = store.timing(r, today) == 'ended'
            said = store.when(r.get('stated_at'), zone)
            how = store.SOURCE_WORDS.get(r.get('source_kind') or '', '')
            item = {'id': store.short_id(r), 'fact': f'{r.get("label")}: {r.get("value")}',
                    'source': f'said by {store.teller(r, viewer)}'
                              f'{" " + how if how else ""} on {said}: "{r.get("source_quote")}"',
                    'saved_at': said, 'in_force': r.get('status') == 'active' and not ended}
            if r.get('status') != 'active':
                item['why_not_in_force'] = store.REASON_WORDS.get(r.get('unconfirmed_reason') or '', 'unconfirmed')
            elif ended:
                item['why_not_in_force'] = 'its dates have passed: true for those dates, history now'
            earlier = store.changed(r, by_id)
            if earlier is not None:
                item['changed_the_value_said_on'] = (store.when(earlier.get('stated_at'), zone)
                                                     if isinstance(earlier, dict) else 'earlier')
            if r.get('valid_from') or r.get('valid_until'):
                item['dates'] = {'from': str(r.get('valid_from') or '')[:10], 'until': str(r.get('valid_until') or '')[:10]}
            out.append(item)
        return {'facts': out, 'complete': True}

    async def remember(self, ctx, fact: str, **details) -> dict:
        how = mode(ctx.workspace_id)
        if ctx.client is None or not ctx.person_id:
            return await self.null.remember(ctx, fact)
        if not ctx.turn_id or ctx.job_id:
            return {'saved': False, 'note': NOT_IN_CHAT}
        message = ctx.question or ''
        viewer = await asyncio.to_thread(_viewer, ctx.client, ctx.workspace_id, ctx.person_id)
        visible = await asyncio.to_thread(store.read, ctx.client, viewer, statuses=('active', 'unconfirmed'))
        if getattr(visible, 'cut', False):
            # A partial read cannot establish that a keep is new or safe to replace.
            return {'saved': False, 'note': 'The facts could not all be checked. Nothing was saved.'}
        rows = [r for r in visible if r.get('status') == 'active']
        pending = [r for r in visible if r.get('status') == 'unconfirmed']
        known = _known(getattr(ctx, 'business', None), ctx.workspace_id)
        today = _today(known)
        candidate = _candidate(rows, ctx.person_id, fact, details)
        label, value, scope, style, subject, replaces, earlier, kind = candidate
        if (style and kind not in RULE_KINDS) or (not style and 'rule_kind' in details):
            return {'saved': False, 'note': 'Choose a valid rule kind for a style.'}
        if style and details.get('replaces') and (
                not earlier or str(earlier['id']) != replaces or store.style_of(earlier) != style
                or (scope == 'personal' and str(earlier.get('person_id')) != str(ctx.person_id))):
            return _conflict()
        # a style the person was asked about in an earlier turn of this chat, and now confirms
        confirmation = getattr(ctx, 'confirmation', None)
        held = confirmation
        if held is None and style and earlier is not None:
            held = await asyncio.to_thread(_held_style, ctx, str(earlier['id']))
        if held and not _a_yes_to(held, value, str(details.get('quote') or ''), message):
            held = None
        if held and (held.get('style') != style or held.get('rule_kind', 'other') != kind):
            return _conflict()
        if confirmation is not None and (not held or not replaces or replaces != held['replaces'] or not style):
            # A stale confirmation must not fall through to saving a new, unrelated rule.
            return {'saved': False, 'note': NO_QUOTE}
        # Only the answer's keep decision or an already verified held change can authorize this write.
        if how == 'when_asked' and held is None and not (
                getattr(ctx, 'keep_field', None) == 'yes' or
                (getattr(ctx, 'keep_field', None) == 'rule' and style == 'chat')):
            return {'saved': False, 'note': NOT_ASKED}
        turn = ctx.turn_id
        quote = terms.find_quote(str(details.get('quote') or ''), message)
        if held is not None:
            # the instruction was stated in the turn that asked; "yes" confirms it and is not its origin
            earlier_words = (terms.find_quote(str(details.get('quote') or ''), held['message'])
                             or terms.find_quote(str(held.get('quote') or ''), held['message']))
            if earlier_words:
                quote, turn = earlier_words, held['turn']
        if not quote:
            return {'saved': False, 'note': NO_QUOTE}
        # A one-letter unit can have several meanings. Do not resolve it by a model's guess.
        if re.search(r'\d\s+[^\W\d_](?!\w)', quote) and value not in quote:
            value = quote
        source = details.get('source') if details.get('source') in ('pasted', 'reported') else 'direct'
        said = message if turn == ctx.turn_id else held['message']
        road = 'confirm' if held is not None else 'model'      # the person's yes to a held fact, or the model's call
        if terms.in_pasted(quote, said):
            source = 'pasted'                 # what the person pasted or forwarded is never their own statement
        if not label or not value:
            return {'saved': False, 'note': 'Not kept: a fact needs what it is about and its value.'}
        start, end, repeat = _check(rows + pending, ctx.person_id, ctx.turn_id, today, details,
                                    candidate._replace(value=value))
        if repeat:
            return repeat
        part = terms.restated_earlier(value, str(earlier.get('value') or '')) if earlier else None
        if part:
            return {'saved': False, 'note': RESTATED.format(part=part)}
        if earlier and not style and details.get('whole') is not True:
            old = str(earlier.get('value') or '')
            lost = await asyncio.to_thread(terms.dropped_parts, value, old)
            if lost:
                return {'saved': False, 'note': DROPPED.format(part='", "'.join(lost[:3])[:160], old=old[:300],
                                                                        id=store.short_id(earlier))}
        if style:
            if earlier is not None and held is None:
                # no silent override: the saved style stays until the person confirms, in a later turn
                return {'saved': False, 'needs_confirmation': True,
                        'would_replace': {'id': store.short_id(earlier), 'what': earlier.get('label'),
                                          'value': earlier.get('value'), 'style_for': store.STYLE_FOR[style],
                                          'said_on': store.when(earlier.get('stated_at'), _zone(known))},
                        # `old`: the person's own saved words, for the question the chat asks in its own line (check 3
                        # M2); never stored with what was asked (CONFIRM_FIELDS), never the model's value
                        'confirm': {'replaces': str(earlier['id']), 'style': style, 'rule_kind': kind,
                                    'subject': subject, 'label': label, 'value': value,
                                    'quote': quote[:500], 'old': (store.person_words(earlier) or '')[:200]},
                        'note': STYLE_WAITS.format(old=str(earlier.get('value') or '')[:200],
                                                   id=store.short_id(earlier))}
            others = [r for r in store.same_style(viewer, rows, style, today)
                      if earlier is None or str(r.get('id')) != str(earlier.get('id'))]
            if kind == 'other' and earlier is None and others and not details.get('beside'):
                return {'saved': False, 'compare_first': True,
                        'saved_styles': [{'id': store.short_id(r), 'what': r.get('label'), 'value': r.get('value')}
                                         for r in others[:8]], 'note': STYLE_COMPARE}
            if earlier is not None:
                replaces = str(earlier['id'])
        category = details.get('category') if details.get('category') in terms.CATEGORIES else 'other'
        if style:
            category = store.STYLE_PLACE[style][1]
        payload = {'scope': scope, 'shared': bool(details.get('shared')) and scope == 'personal',
                   'subject': subject, 'label': label, 'value': value,
                   'category': category, 'valid_from': start, 'valid_until': end, 'quote': quote[:4000],
                   'source': source, 'replaces': replaces}
        if style:
            payload.update(rule_kind=kind, expect_empty=earlier is None)
        try:
            got = await asyncio.to_thread(_rpc, ctx.client, 'kalmex_fact_remember_v2',
                                          {'p_user': ctx.workspace_id, 'p_turn': turn, 'p_facts': [payload]})
        except Exception as exc:  # noqa: BLE001 - said to the model plainly: nothing was kept
            if style and (_code(exc) in ('23505', '40001') or (
                    _code(exc) == 'P0002' and str(getattr(exc, 'message', '')).startswith('fact_replaces:'))):
                return _conflict()
            _not_kept('refused', exc, road=road, turn=turn, payload=payload, said=said)
            return {'saved': False, 'note': 'The fact could not be kept right now; nothing was saved.'}
        row = (got or [{}])[0] if isinstance(got, list) else {}
        status = str(row.get('status') or '')
        if not row.get('id'):
            _not_kept('no row', None, road=road, turn=turn, payload=payload, said=said)
            return {'saved': False, 'note': 'The fact could not be kept right now; nothing was saved.'}
        try:
            recorded = await asyncio.to_thread(trail.record, ctx.client, ctx.workspace_id, ctx.turn_id, [row['id']])
        except Exception as exc:  # noqa: BLE001 - no fact id is given without provenance
            logger.warning('a remember trail failed (%s %s)', type(exc).__name__, _code(exc))
            recorded = set()
        if str(row['id']) not in recorded:
            return {'saved': True, 'note': 'A save ran, but the fact could not be read back.'}
        out = {'saved': True, 'id': str(row['id']).replace('-', '')[:store.SHORT], 'status': status,
               'in_force': status == 'active'}
        if status == 'unconfirmed':
            out['note'] = ('Kept, but NOT in force: it ' + store.REASON_WORDS.get(str(row.get('reason') or ''),
                                                                             'waits for the owner or an admin') + '.')
        else:
            out['note'] = STATUS_NOTES.get(status, 'Kept.')
        return out
