"""What Kalmex keeps: read for every answer, saved in the person's own words, forgotten when they say so.

The store, its rules (who may see and change a fact, what a member's word is worth) and Undo are services/stated_facts;
this is the loop's way to them.
"""
from __future__ import annotations

import asyncio
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from services import db_retry
from services.stated_facts import forget as forget_mod, keep, store, terms

# what the AI names -> scope, category, subject prefix, rule kind of the store
KINDS = {'business': ('business', 'other', '', None),
         'me': ('personal', 'personal', '', None),
         'answer_length': ('personal', 'preference', 'style.chat.', 'length'),
         'answer_style': ('personal', 'preference', 'style.chat.', 'other'),
         'writing_style': ('business', 'policy', 'style.customers.', 'other')}
SHOWN = 24_000        # characters of facts an answer reads at most; the newest first


def kind_of(row: dict) -> str:
    style = store.style_of(row)
    if style == 'customers':
        return 'writing_style'
    if style == 'chat':
        return 'answer_length' if row.get('rule_kind') == 'length' else 'answer_style'
    return 'me' if row.get('scope') == 'personal' else 'business'


def read(client, workspace_id: str, person_id: str, today) -> list[dict]:
    """The facts in force this person may see, newest first (blocking)."""
    viewer = store.viewer(client, str(workspace_id), str(person_id))
    rows = [r for r in store.read(client, viewer, statuses=('active',)) if store.timing(r, today) != 'ended']
    return sorted(rows, key=lambda r: str(r.get('stated_at') or ''), reverse=True)


def _said(row: dict, person_id: str, zone: str) -> str:
    """The day a fact was said, and who said it when it was somebody else: "we are closed next week", "I have the key"."""
    at, by = row.get('stated_at'), row.get('stated_by')
    # a name is typed by its owner and read here by every colleague's AI: only what a name is made of, on one line
    name = ' '.join(re.sub(r"[^\w.' -]+", ' ', str(row.get('stated_by_name') or '')).split())[:60]
    who = '' if not by or str(by) == str(person_id) else f" by {name or 'a colleague'}"
    return f" (said{who} on {datetime.fromisoformat(str(at)).astimezone(ZoneInfo(zone)):%a %Y-%m-%d})" if at else ''


def block(rows: list[dict], person_id: str, zone: str) -> str:
    """The facts as the AI reads them: how to answer, how to write to others, then everything else, each with its id."""
    parts, size, left = {'answer': [], 'writing': [], 'fact': []}, 0, 0
    for r in rows:
        # one line each: a line break in a fact somebody typed can not begin a rule or another fact
        label, value = (' / '.join(row for part in str(r.get(key) or '').splitlines() if (row := part.strip())) for key in ('label', 'value'))
        line = f'[{store.short_id(r)}] {label}: {value}'
        if size + len(line) > SHOWN:
            left += 1
            continue
        kind = kind_of(r)
        line += _said(r, person_id, zone) if kind in ('business', 'me') else ''
        size += len(line)
        parts['answer' if kind.startswith('answer') else 'writing' if kind == 'writing_style' else 'fact'].append(line)
    out = []
    for key, title in (('answer', 'How this person wants to be answered'),
                       ('writing', 'How texts for other people are written'), ('fact', 'Saved facts')):
        if parts[key]:
            out.append(f'{title}:\n' + '\n'.join(parts[key]))
    if left:
        out.append(f'({left} older facts are not shown here.)')
    return '\n\n'.join(out) or 'Nothing is saved yet.'


_TOKEN = re.compile(r'[^\W_]+(?:[.@:/+-][^\W_]+)*')


def tokens(text) -> set[str]:
    """The words of a text that can tell where it came from: four letters or more, or with a digit."""
    return {t.casefold() for t in _TOKEN.findall(str(text or '')) if len(t) > 3 or any(c.isdigit() for c in t)}


def _subject(kind: str, subject: str) -> str:
    """What a fact of this kind is kept under: a rule beside the rules of its kind, how long an answer is only once."""
    _, _, prefix, rule = KINDS[kind]
    if not prefix or subject.startswith(prefix):
        return subject
    return (prefix + ('length' if rule == 'length' else subject.removeprefix('fact.')))[:120]


def same(rows: list[dict], person_id: str, kind: str, about: str) -> list[dict]:
    """The fact in force that one of this name and kind takes the place of."""
    scope, name = KINDS[kind][0], _subject(kind, terms.subject('', about))
    return [r for r in rows if r.get('scope') == scope and (scope != 'personal' or str(r.get('person_id')) == str(person_id))
            and name in (r.get('subject'), _subject(kind, terms.subject('', r.get('label'))) if kind_of(r) == kind else None)][:1]


def used(rows: list[dict], text: str) -> list[str]:
    """The facts whose value shows in this text: a later forget hides the answer from the AI as well."""
    said = tokens(text)
    return [str(r['id']) for r in rows if ((value := tokens(r.get('value'))) - tokens(r.get('label')) or value) & said]


def quoted(rows: list[dict], text: str) -> list[str]:
    """The facts whose whole value stands in what a person wrote."""
    said = tokens(text)
    return [str(r['id']) for r in rows if (value := tokens(r.get('value'))) and value <= said]


async def link(client, workspace_id: str, request_id: str, ids: list[str]) -> None:
    """Note that this exchange holds these facts, so forgetting one finds it. For what has no answer that says so."""
    if ids:
        with db_retry.repeatable():         # noted once, however often it is asked
            await forget_mod.change(client, 'kalmex_mind_used', {'p_user': str(workspace_id), 'p_request': str(request_id),
                                                                 'p_facts': ids})


async def erased(client, workspace_id: str, person_id: str, rows: list[dict], ids: list[str]) -> list[str]:
    """The values of those of these facts that were deleted for good while the answer was being written."""
    if not ids:
        return []
    viewer = await asyncio.to_thread(store.viewer, client, str(workspace_id), str(person_id))
    there = set()
    for start in range(0, len(ids), store.MAX_READ_IDS):
        batch = ids[start:start + store.MAX_READ_IDS]
        got = await asyncio.to_thread(store.by_ids, client, viewer, batch, statuses=store.REVIEW)
        there.update(str(r['id']) for r in got)
    return [str(r['value']) for r in rows if str(r['id']) in ids and str(r['id']) not in there]


def without(value, words: list[str]):
    """Plain data without these words."""
    if isinstance(value, str):
        for word in sorted(words, key=len, reverse=True):
            value = re.sub(re.escape(word), '[forgotten]', value, flags=re.IGNORECASE)
        return value
    if isinstance(value, dict):
        return {k: without(v, words) for k, v in value.items()}
    return [without(v, words) for v in value] if isinstance(value, list) else value


def resolve(ids, rows: list[dict]) -> list[dict]:
    named = set(store.resolve(ids, rows))
    return [r for r in rows if str(r['id']) in named]


async def save(client, workspace_id: str, person_id: str, turn: str, content: dict) -> dict:
    """Keep one fact with the person's own token. `content`: about, value, kind, quote (words of message `turn`),
    replaces (the full id of the fact this changes)."""
    def write(replaces):
        scope, category, _, rule = KINDS[content['kind']]
        subject = terms.subject('', content['about'])
        if old := next((r for r in rows if str(r['id']) == str(replaces)), None):
            scope, category, _, rule = KINDS[kind_of(old)]
            category, subject = old.get('category') or category, str(old.get('subject') or subject)
        elif replaces:
            # A pending card can outlive the fact it showed. Falling back to the label
            # would replace a newer value that the person never saw on this card.
            raise ValueError('The saved fact has changed.')
        subject = _subject(kind_of(old) if old else content['kind'], subject)
        fact = {'scope': scope, 'shared': False, 'subject': subject, 'label': content['about'][:200],
                'value': content['value'][:2000], 'category': category, 'quote': content['quote'][:4000],
                'source': 'direct', 'replaces': str(replaces) if old else ''}
        if rule:
            fact['rule_kind'] = rule
        # Repeating an unchanged fact must preserve its reference and undo history.
        for row in rows:
            if (row.get('subject') == subject and row.get('scope') == scope
                    and str(row.get('stated_by')) == str(person_id)
                    and (scope != 'personal' or str(row.get('person_id')) == str(person_id))
                    and (not replaces or str(row['id']) == str(replaces))
                    and row.get('value') == fact['value'] and not row.get('valid_until')
                    and not row.get('valid_from') and kind_of(row) == content.get('kind')):
                return [{**row, 'unchanged': True}]
        if not rule and not replaces and same(rows, person_id, content['kind'], content['about']):
            raise ValueError('A fact with this name has been saved since the request.')
        return client.rpc('kalmex_fact_remember_v2', {'p_user': str(workspace_id), 'p_turn': str(turn),
                                                      'p_facts': [fact]}).execute().data

    viewer = store.viewer(client, str(workspace_id), str(person_id))
    rows = list(await asyncio.to_thread(store.read, client, viewer, statuses=('active',)))
    got = await asyncio.to_thread(write, content.get('replaces'))
    row = got[0] if got else {}
    if not row.get('id'):
        raise RuntimeError('The fact could not be saved.')
    if row.get('unchanged'):
        return {'id': store.short_id(row), 'in_force': True, 'note': None}
    note = await asyncio.to_thread(keep.describe, client, str(workspace_id), str(person_id), store.short_id(row), str(turn))
    return {'id': store.short_id(row), 'in_force': row.get('status') == 'active', 'note': note}


async def restore(client, workspace_id: str, person_id: str, ids: list[str]) -> bool:
    """Take a forget back, all of it in one step. False, and nothing is touched: one of them is gone for good, or something
    else took its place."""
    try:
        await forget_mod.change(client, 'kalmex_mind_facts_back', {'p_user': str(workspace_id), 'p_person': str(person_id), 'p_facts': ids})
    except Exception as exc:
        if any(why in str(exc) for why in ('fact_restore_conflict', 'fact_not_found', 'not found in this business', 'fact_forget_role')):
            return False
        raise
    return True


async def changed(client, workspace_id: str, person_id: str, ids: list[str]) -> bool:
    """Whether one of these facts, no longer in force itself, is in force with other words: somebody corrected it."""
    viewer = await asyncio.to_thread(store.viewer, client, str(workspace_id), str(person_id))
    todo, seen = list(ids), set(ids)
    while todo:
        batch, todo = todo[:store.MAX_READ_IDS], todo[store.MAX_READ_IDS:]
        rows = await asyncio.to_thread(store.by_ids, client, viewer, batch)
        if any(r['status'] == 'active' for r in rows):
            return True
        later = [str(r['replaced_by_id']) for r in rows if r.get('replaced_by_id') and str(r['replaced_by_id']) not in seen]
        todo, seen = todo + later, seen | set(later)
    return False


async def forget(client, workspace_id: str, person_id: str, ids: list[str], request_id: str | None) -> int:
    for start in range(0, len(ids), 200):
        await forget_mod.forget_soft(client, workspace_id, person_id, ids[start:start + 200], request_id)
    return len(ids)
