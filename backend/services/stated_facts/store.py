"""The one reader of the fact store: which facts a person may see.

    viewer = store.Viewer(workspace_id, person_id, role, name)
    rows = store.read(client, viewer)                 # in force, unconfirmed and replaced, the person may see

Who sees what (the database's row rules say the same; `may_see` is the second check, for code that reads with a
job's or the server's client): every business fact; one's own personal facts; for the owner and admins, the personal
facts a person shared with the business while that person is still a member; another person's detail told
second-hand only to its teller and the owner and admins. Never another member's personal facts.

What the AI gets of them is written in services/mind/facts.py.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime

COLUMNS = ('id,user_id,scope,person_id,shared,subject,rule_kind,label,value,category,valid_from,valid_until,status,'
           'unconfirmed_reason,authority,source_kind,source_thread_id,source_turn_id,source_quote,stated_at,'
           'stated_by,stated_by_name,stated_by_role,replaces_id,replaced_by_id,replaced_at,confirmed_by,'
           'confirmed_at,created_at,forgotten_at,forgotten_by,forgotten_reason')
STATUSES = ('active', 'unconfirmed', 'replaced')
REVIEW = (*STATUSES, 'forgotten')
SHORT = 8                    # the short id the model names a fact by: the first characters of its id
ROLE_WORDS = {'owner': 'owner', 'admin': 'admin', 'member': 'member'}
SOURCE_WORDS = {'chat': 'in chat', 'pasted': 'in text they pasted or forwarded', 'reported': 'about someone else',
                'screen': 'in What Kalmex knows'}
REASON_WORDS = {
    'owner_only': 'waits for the owner or an admin (members do not set prices, discounts, payment terms, hours or '
                  'policies)',
    'outranked': 'conflicts with what a higher role stated, which stays in force',
    'lower_source': 'pasted text that conflicts with what a person stated directly, which stays in force',
    'pasted': 'from pasted or forwarded text, not from a person directly; waits for the owner or an admin',
    'reported': "another person's personal detail told by someone else; waits for the owner or an admin",
}


@dataclass(frozen=True)
class Viewer:
    workspace_id: str
    person_id: str
    role: str = 'member'
    name: str = ''

    @property
    def manager(self) -> bool:
        return self.role in ('owner', 'admin')


def may_see(viewer: Viewer, row: dict, members: set | None = None) -> bool:
    """`members`: the business's people now, when known (a shared fact of a person who left is nobody's to read)."""
    if str(row.get('user_id') or viewer.workspace_id) != str(viewer.workspace_id):
        return False
    if (row.get('unconfirmed_reason') or row.get('forgotten_reason')) == 'reported':
        # another person's detail told second-hand: its teller and the owners and admins (who confirm it)
        return viewer.manager or str(row.get('stated_by')) == str(viewer.person_id)
    if row.get('scope') == 'business':
        return True
    if str(row.get('person_id')) == str(viewer.person_id):
        return True
    if members is not None and str(row.get('person_id')) not in members:
        return False
    return bool(row.get('shared')) and viewer.manager


FIELDS = tuple(COLUMNS.split(','))
READER_RPC = 'kalmex_fact_read_v3'
READ_CAP = 5000
MAX_READ_IDS = 200


class Facts(list):
    """Visible rows with the underlying reader's truncation flag."""

    def __init__(self, rows=(), *, cut: bool = False):
        super().__init__(rows)
        self.cut: bool = cut


def _read_visible(client, viewer: Viewer, statuses, **filters) -> Facts:
    rows = client.rpc(READER_RPC, {'p_user': viewer.workspace_id,
                                  'p_statuses': list(statuses), **filters}).execute().data or []
    visible = [{k: r.get(k) for k in FIELDS} for r in rows[:READ_CAP] if may_see(viewer, r)]
    visible.sort(key=lambda row: (row['stated_at'] or '', row['id'] or ''))
    return Facts(visible, cut=len(rows) > READ_CAP)


def read(client, viewer: Viewer, *, statuses=STATUSES, subject=None) -> Facts:
    """The facts this person may see, oldest first (blocking; call with asyncio.to_thread from async code).

    The reader waits for open fact changes and excludes facts from trashed chats for every database role.
    may_see applies the person's visibility rules to the returned rows, including in a background job.
    """
    filters = {'p_subject': subject} if subject is not None else {}
    return _read_visible(client, viewer, statuses, **filters)


def by_ids(client, viewer: Viewer, ids, *, statuses=STATUSES) -> list[dict]:
    """Read up to 200 named facts with the same visibility rules as the list."""
    ids = list(ids) if ids is not None else []
    if len(ids) > MAX_READ_IDS:
        raise ValueError('fact_read_too_many_ids')
    if not ids:
        return []
    return list(_read_visible(client, viewer, statuses, p_ids=ids))


def short_id(row: dict) -> str:
    return str(row.get('id') or '').replace('-', '')[:SHORT]


def resolve(ids, rows: list[dict]) -> list[str]:
    """The full ids of the facts the model named by their short ids (or full ids), among the rows the person may see;
    a short id that names no fact, or more than one, is left out."""
    out = []
    for raw in ids or []:
        key = re.sub(r'[^0-9a-f]', '', str(raw or '').lower())
        if len(key) < 6:
            continue
        found = [str(r['id']) for r in rows if str(r['id']).replace('-', '').startswith(key)]
        if len(found) == 1 and found[0] not in out:
            out.append(found[0])
    return out


# ------------------------------------------------------------------ dates

def _day(value) -> date | None:
    if not value:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def when(value, zone=None) -> str:
    """The day and time something was said, in the business's time zone ("2026-11-04 15:40"); the day alone when no
    time is on record."""
    text = str(value or '')
    if len(text) <= 10:
        return text
    try:
        at = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        return text[:10]
    if zone is not None and at.tzinfo is not None:
        at = at.astimezone(zone)
    return at.strftime('%Y-%m-%d %H:%M')


def timing(row: dict, today: date) -> str:
    """'now' (in force today), 'later' (starts after today) or 'ended'."""
    start, end = _day(row.get('valid_from')), _day(row.get('valid_until'))
    if end is not None and end < today:
        return 'ended'
    if start is not None and start > today:
        return 'later'
    return 'now'


# ------------------------------------------------------------------ choosing what to give

_WORD = re.compile(r'[\w֐-׿]{3,}', re.U)


def _words(text: str) -> set:
    return {w.lower() for w in _WORD.findall(text or '')}


def _same_value(a, b) -> bool:
    return re.sub(r'\s+', ' ', str(a or '')).strip().lower() == re.sub(r'\s+', ' ', str(b or '')).strip().lower()


def fact_text(label, value) -> str:
    """Cards and log titles, also for older facts. Keep the value verbatim and add only a distinct label."""
    def phrase(text):
        return re.sub(r'[\s@.,!?:;]+', ' ', re.sub(r"['\u2019]", '', text.lower())).strip()

    name, text = (str(part).strip() if part is not None else '' for part in (label, value))
    key = phrase(name)
    if name == text or key and f' {key} ' in f' {phrase(text)} ':
        return text
    return ': '.join(part for part in (name, text) if part)


def changed(r: dict, by_id: dict | None = None):
    """Did this fact change an earlier value? None for a first statement and for the same value said again (unless
    that value itself changed an earlier one); else the row whose different value it replaced when it is among the
    rows read (True when it is not). Only these count as changes."""
    seen = set()
    while r.get('replaces_id') and str(r.get('id')) not in seen:
        seen.add(str(r.get('id')))
        earlier = (by_id or {}).get(str(r['replaces_id']))
        if earlier is None:
            return True
        if not _same_value(earlier.get('value'), r.get('value')):
            return earlier
        r = earlier                           # the same value said again: what counts is what that one replaced
    return None


def index(rows: list[dict]) -> dict:
    return {str(r.get('id')): r for r in rows}


def teller(r: dict, viewer: Viewer) -> str:
    """Who stated a fact, as the asking person is told it: their own words are theirs, never a third person's."""
    if r.get('stated_by') and str(r['stated_by']) == str(viewer.person_id):
        return 'you, the person in this chat,'
    return f"{r.get('stated_by_name') or 'someone'} ({ROLE_WORDS.get(r.get('stated_by_role') or '', 'member')})"


_STYLE = re.compile(r'repl|answer|respon|writ|style|language|format|bullet|sentence|tone|short|brief|long|'
                    r'english|hebrew|תשוב|תענ|לענות|כתוב|תכתוב|שפה|עברית|אנגלית|קצר|ארוך|משפט|תבליט', re.I)


# Two styles, kept apart. An entry carries its scope in its subject and its
# place: `style.chat.*` is a person's own (how Kalmex talks to them), `style.customers.*` is the business's (how
# messages, drafts and posts for other people are written). The remember tool's `style` puts an entry there.
STYLE_SUBJECT = {'chat': 'style.chat', 'customers': 'style.customers'}
STYLE_PLACE = {'chat': ('personal', 'preference'), 'customers': ('business', 'policy')}
STYLE_FOR = {'chat': 'this person, in chat', 'customers': 'customers, in messages, drafts and posts'}


def style_of(r: dict) -> str | None:
    """Which of the two styles a fact is: 'chat', 'customers' or None (not a style). An entry kept as a style says
    so in its subject; a person's own preference kept before the two were told apart (no style subject) counts as
    their chat style when its words are about how to answer. A business fact is a customers style only by its
    subject, and a person's own entry is never one."""
    subject = str(r.get('subject') or '')
    if r.get('scope') == 'business':
        return 'customers' if subject.startswith(STYLE_SUBJECT['customers']) else None
    if subject.startswith(STYLE_SUBJECT['customers']):
        return None
    if subject.startswith(STYLE_SUBJECT['chat']):
        return 'chat'
    text = f'{subject} {r.get("label") or ""} {r.get("value") or ""}'
    return 'chat' if r.get('category') in ('preference', 'personal') and _STYLE.search(text) else None


def same_style(viewer: Viewer, rows: list[dict], kind: str, today: date) -> list[dict]:
    """The styles of one kind in force that this person's turn follows: their own chat styles, or the business's
    styles for customers."""
    return [r for r in rows if may_see(viewer, r) and r.get('status') == 'active' and timing(r, today) != 'ended'
            and style_of(r) == kind and (kind == 'customers' or str(r.get('person_id')) == str(viewer.person_id))]


COMMON_SHARE, COMMON_MIN = 0.2, 5      # a word in a fifth of the facts, and in five of them, is no name of one


def person_words(r: dict) -> str | None:
    """The person's own words of one fact, or None: a fact said in chat gives its quote (found word for word in their
    message), a value typed in the Facts window gives that value; the model's label and value of a chat fact, and
    pasted or reported text, are never the person's words. The one rule owner_words and the chat's confirm line read
    (S18 - FIX-ANSWER-RULE-CONFIRM M2)."""
    kind = r.get('source_kind')
    words = r.get('source_quote') if kind == 'chat' else r.get('value') if kind == 'screen' else None
    return str(words) if words else None


def recall_matches(viewer: Viewer, rows: list[dict], query: str, *, today: date, limit: int = 30,
                   require_words: bool = False) -> list[dict]:
    """The facts in force (and those not in force or ended, labelled by the caller) that match the words of a query,
    best first (all of them for a query without words, unless `require_words`)."""
    words = _words(query)
    if require_words and not words:
        return []
    texts = [(r, _words(' '.join(str(r.get(k) or '') for k in ('label', 'value', 'subject', 'source_quote'))))
             for r in rows if may_see(viewer, r) and r.get('status') in ('active', 'unconfirmed')]
    # a word that stands in many facts ("the", the business's own name) does not say which fact is meant: a word counts by
    # how rare it is, and one that is everywhere does not count for a message that names no fact by itself
    held = Counter(w for _, own in texts for w in own & words)
    if require_words:
        words = {w for w in words if held[w] < max(COMMON_MIN, len(texts) * COMMON_SHARE)}
    out = []
    for r, own in texts:
        overlap = sum(1 / held[w] for w in own & words) if words or require_words else 1
        if overlap:
            out.append((overlap, str(r.get('stated_at') or ''), r))
    out.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [x[2] for x in out[:limit]]
