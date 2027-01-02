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
from dataclasses import dataclass
from datetime import date

from services import db_retry

COLUMNS = ('id,user_id,scope,person_id,shared,subject,rule_kind,label,value,category,valid_from,valid_until,status,'
           'unconfirmed_reason,authority,source_kind,source_thread_id,source_turn_id,source_quote,stated_at,'
           'stated_by,stated_by_name,stated_by_role,replaces_id,replaced_by_id,replaced_at,confirmed_by,'
           'confirmed_at,created_at,forgotten_at,forgotten_by,forgotten_reason')
STATUSES = ('active', 'unconfirmed', 'replaced')
REVIEW = (*STATUSES, 'forgotten')
SHORT = 8                    # the short id the model names a fact by: the first characters of its id


@dataclass(frozen=True)
class Viewer:
    workspace_id: str
    person_id: str
    role: str = 'member'
    name: str = ''

    @property
    def manager(self) -> bool:
        return self.role in ('owner', 'admin')


def viewer(client, workspace_id: str, person_id: str) -> Viewer:
    """The person asking, with their role in this business now and the name they are shown by; the least access when it is not known."""
    from services import tenancy
    from services.auth import principal
    who = principal()
    if who is not None and str(who.workspace_id) == str(workspace_id) and str(who.person_id) == str(person_id):
        return Viewer(str(workspace_id), str(person_id), who.role or 'member', (getattr(who, 'email', '') or '').split('@', 1)[0])
    try:
        role = tenancy.member_role(client, workspace_id, person_id) or 'member'
    except Exception:  # noqa: BLE001 - the least access
        role = 'member'
    return Viewer(str(workspace_id), str(person_id), role, '')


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
    with db_retry.repeatable():         # it only reads; the database can not say so of a function that waits for a lock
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


def timing(row: dict, today: date) -> str:
    """'now' (in force today), 'later' (starts after today) or 'ended'."""
    start, end = _day(row.get('valid_from')), _day(row.get('valid_until'))
    if end is not None and end < today:
        return 'ended'
    if start is not None and start > today:
        return 'later'
    return 'now'


# ------------------------------------------------------------------ choosing what to give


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


def index(rows: list[dict]) -> dict:
    return {str(r.get('id')): r for r in rows}


_STYLE = re.compile(r'repl|answer|respon|writ|style|language|format|bullet|sentence|tone|short|brief|long|'
                    r'english|hebrew|תשוב|תענ|לענות|כתוב|תכתוב|שפה|עברית|אנגלית|קצר|ארוך|משפט|תבליט', re.I)


# Two styles, kept apart. An entry carries its scope in its subject and its
# place: `style.chat.*` is a person's own (how Kalmex talks to them), `style.customers.*` is the business's (how
# messages, drafts and posts for other people are written). The remember tool's `style` puts an entry there.
STYLE_SUBJECT = {'chat': 'style.chat', 'customers': 'style.customers'}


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


def person_words(r: dict) -> str | None:
    """The person's own words of one fact, or None: a fact said in chat gives its quote (found word for word in their
    message), a value typed in the Facts window gives that value; the model's label and value of a chat fact, and
    pasted or reported text, are never the person's words. The one rule for who said it"""
    kind = r.get('source_kind')
    words = r.get('source_quote') if kind == 'chat' else r.get('value') if kind == 'screen' else None
    return str(words) if words else None
