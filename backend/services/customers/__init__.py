"""The customers of a business: the one service every reader and writer uses.

The Customers window, the tools of the chat (find, save) and the names a mail or a task is matched with all go
through the functions here, with the caller's own client (the person's token: the row rules of kalmex_customers decide
who sees and who changes). Finding is done by the database: the text parts (name, company, email) on the generated
column `search_text`, the phone on the generated column `phone_digits`. Nothing in the text a person types reaches the
query language: every word is escaped for LIKE and quoted for PostgREST, and a sign such as a comma, a bracket or a
percent sign is only a character to look for.

Customer details are private data of the business: nothing here logs a value, and no function returns the whole list
to a model (the tool gets at most TOOL_ROWS rows of a search).
"""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import quote

from postgrest.exceptions import APIError

from services import phones, workspace_settings

TABLE = 'kalmex_customers'
PAGE = 50                 # rows of one page of the list
TOOL_ROWS = 10            # rows a search gives the chat
NAME_ROWS = 100           # names a word of a request is matched with
WORDS = 6                 # words of a search that count
MAX_WORD = 60
NET = 800                 # length of the pattern that looks for called names: about sixty words, 0.1 s with 10,000 customers
NET_ROWS = 2000
LIST_FIELDS = 'id,name,company,kind,phone,email,updated_at'
ONE_FIELDS = 'id,name,company,kind,phone,email,address,notes,created_at,updated_at'
KINDS = ('individuals', 'families', 'small businesses', 'companies', 'public bodies', 'other')
LIMITS = {'kind': 20, 'name': 200, 'company': 200, 'phone': 60, 'email': 254, 'address': 400, 'notes': 4000}
FIELDS = tuple(LIMITS)
NOBODY = '00000000-0000-0000-0000-000000000000'
TAIL = 9                  # numbers of this many digits or more are compared by their last TAIL digits
EMAIL = re.compile(r'^[^@\s,;<>()\[\]"\\]+@[^@\s,;<>()\[\]"\\]+\.[^@\s,;<>()\[\]"\\]+$')
PHONE_SIGNS = re.compile(r'^[\d\s+\-().]+$')
EXTENSION = re.compile(r'\s*(ext|extension|x|#).*$')


class Invalid(ValueError):
    """A value that cannot be saved; `field` names it and `reason` says why (required, long, form, digits)."""

    def __init__(self, field: str, reason: str):
        super().__init__(f'{field}: {reason}')
        self.field, self.reason = field, reason


def why(exc: Invalid, value='') -> str:
    """What is wrong, for the person: "unknown" is no email address."""
    shown = f'"{str(value)[:60]}"' if str(value or '').strip() else 'It'
    if exc.reason == 'required':
        return f'the {exc.field} is missing'
    if exc.reason == 'long':
        return f'the {exc.field} is too long'
    return {'email': f'{shown} is no email address', 'phone': f'{shown} is no phone number'}.get(exc.field, f'the {exc.field} can not be read')


class Missing(LookupError):
    """The customer is not in this business (deleted, or never was)."""


class Changed(RuntimeError):
    """Someone changed the customer after the version the caller read."""


class Refused(PermissionError):
    """The database refused the write for the caller's role."""


def digits_of(phone: str | None) -> str:
    """The digits of a phone number before an extension: the same rule as the generated column phone_digits."""
    return re.sub(r'\D', '', EXTENSION.sub('', str(phone or '').lower()))


def clean(fields: dict, *, partial: bool = False) -> dict:
    """The fields as they are stored: text trimmed, control characters out, limits and the form of email and phone checked."""
    out = {}
    for key in FIELDS:
        if key not in fields:
            continue
        value = fields[key]
        if value is None:
            value = ''
        if not isinstance(value, str):
            raise Invalid(key, 'form')
        value = ''.join(c for c in unicodedata.normalize('NFC', value) if c in '\n\t' or unicodedata.category(c)[0] != 'C').strip()
        if key != 'notes':
            value = ' '.join(value.split())
        if len(value) > LIMITS[key]:
            raise Invalid(key, 'long')
        out[key] = value
    if 'name' in out and not out['name']:
        raise Invalid('name', 'required')
    if not partial and not out.get('name'):
        raise Invalid('name', 'required')
    if out.get('email') and not EMAIL.match(out['email']):
        raise Invalid('email', 'form')
    if out.get('kind') and out['kind'] not in KINDS:
        raise Invalid('kind', 'form')
    return out


# ------------------------------------------------------------------ the query language never sees the person's text

def _plain(text: str) -> str:
    """The text with every sign of the LIKE pattern language made a plain character."""
    return re.sub(r'([\\%_])', r'\\\1', text)


def _like(word: str) -> str:
    """A LIKE pattern that finds the word anywhere."""
    return '%' + _plain(word) + '%'


def _quote(value: str) -> str:
    """A value inside a PostgREST condition list: quoted, so a comma or a bracket is a character."""
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'


def _words(query: str) -> list[str]:
    text = unicodedata.normalize('NFC', str(query or '')).lower()
    text = ''.join(' ' if (c == '*' or unicodedata.category(c)[0] == 'C') else c for c in text)
    return [w[:MAX_WORD] for w in text.split()][:WORDS]


def _phone_condition(digits: str) -> str:
    if digits.startswith('0') and 4 <= len(digits) < 8:
        return f'phone_digits.like.{_quote("%" + digits[1:] + "%")}'
    if digits.startswith('0') and len(digits) >= 8:
        return f'phone_digits.like.{_quote("%" + digits[1:])}'
    if len(digits) >= TAIL:
        return f'phone_digits.like.{_quote("%" + digits[-TAIL:])}'
    return f'phone_digits.like.{_quote("%" + digits + "%")}'


def _search(request, query: str):
    """The search applied to a request of the table (every word must be found; a number is found by its digits)."""
    text = str(query or '').strip()
    if not text:
        return request
    digits = digits_of(text)
    if PHONE_SIGNS.match(text) and len(digits) >= 3:
        # one number, whatever its spaces and signs
        return request.or_(f'search_text.ilike.{_quote(_like(text.lower()))},{_phone_condition(digits)}')
    words = _words(text)
    if not words:
        return request.eq('id', NOBODY)      # only signs of the query language: nothing to look for, so nothing found
    for word in words:
        parts = [f'search_text.ilike.{_quote(_like(word))}']
        word_digits = digits_of(word)
        if re.fullmatch(r'[\d+\-().]+', word) and len(word_digits) >= 3:
            parts.append(_phone_condition(word_digits))
        request = request.or_(','.join(parts))
    return request


def _refused(exc: APIError) -> Exception:
    if exc.code in ('42501',) or 'row-level security' in str(exc.message or ''):
        return Refused('refused by the row rules')
    if exc.code in ('23514', '22001'):
        return Invalid('name', 'form')
    return exc


# ------------------------------------------------------------------ reading

def list_page(client, workspace_id: str, query: str = '', offset: int = 0, kind: str = '', recent: bool = False) -> dict:
    """One page of the list (name order), the whole count of what was found, and whether more follow."""
    offset = max(0, int(offset or 0))
    request = client.table(TABLE).select(LIST_FIELDS, count='exact').eq('user_id', str(workspace_id))
    if kind and kind not in KINDS:
        raise Invalid('kind', 'form')
    if kind:
        request = request.eq('kind', kind)
    # After a save keep the changed row visible even beyond the first alphabetical page.
    if recent:
        request = request.order('updated_at', desc=True)
    result = _search(request, query).order('name').order('id').range(offset, offset + PAGE - 1).execute()
    rows = result.data or []
    total = result.count if result.count is not None else offset + len(rows)
    return {'customers': rows, 'total': total, 'offset': offset, 'limit': PAGE, 'more': offset + len(rows) < total}


def get(client, workspace_id: str, customer_id: str) -> dict:
    rows = (client.table(TABLE).select(ONE_FIELDS).eq('user_id', str(workspace_id)).eq('id', str(customer_id))
            .limit(1).execute().data or [])
    if not rows:
        raise Missing(customer_id)
    return rows[0]


def find(client, workspace_id: str, query: str, limit: int = TOOL_ROWS) -> dict:
    """At most ten matching rows. An empty search lists the newest customers and the full breakdown."""
    listing = not str(query or '').strip()
    request = client.table(TABLE).select(ONE_FIELDS, count='exact').eq('user_id', str(workspace_id))
    request = _search(request, query)
    request = request.order('created_at', desc=True) if listing else request.order('name')
    result = request.order('id').limit(max(0, min(int(limit), TOOL_ROWS))).execute()
    rows = result.data or []
    answer = {'total': result.count, 'shown': len(rows), 'matches': rows}
    if listing:
        if result.count == len(rows):
            counts = {k: sum(r.get('kind') == k for r in rows) for k in KINDS}
        else:
            counts = {k: client.table(TABLE).select('id', count='exact', head=True)
                      .eq('user_id', str(workspace_id)).eq('kind', k).execute().count for k in KINDS}
        answer['kind_counts'] = {k: n for k, n in counts.items() if n}
    return answer


def names(client, workspace_id: str, limit: int = NAME_ROWS) -> list[str]:
    """Only the names, for matching the words of a request with, at most `limit`."""
    rows = (client.table(TABLE).select('name').eq('user_id', str(workspace_id)).order('name').order('id')
            .limit(limit).execute().data or [])
    return [r['name'] for r in rows]


def addresses(client, workspace_id: str) -> list[tuple[str, str]]:
    """(name, address) of every customer who has one, the whole list and nothing else of them: to find whom a name means."""
    rows = []
    while True:
        page = (client.table(TABLE).select('name,email', count='exact').eq('user_id', str(workspace_id)).neq('email', '')
                .order('id').range(len(rows), len(rows) + 999).execute())
        rows += page.data or []
        if not page.data or len(rows) >= (page.count or 0):
            return [(r['name'], r['email']) for r in rows if r['email']]


def _net(words) -> str:
    """One pattern for the names that may hold one of these folded words (services/mind/near.py), the first words first, as many
    as fit. It also lets through a letter with an accent and one slip: one half of the word is then still right. A letter is
    told from the sign beside it without the language settings of the database, which know no accents in every installation."""
    whole, starts, ends, size = [], [], [], 0
    for word in words:
        if not word.isalnum() or len(word) > MAX_WORD:
            continue
        half, plain = max(3, len(word) // 2), word.isascii()
        short = ([word[:i] + '.' + word[i + 1:] for i in range(len(word))] if plain else [word]) if len(word) < 5 else \
            [word[:2] + '.' + word[3:]] if len(word) == 5 else []
        long = [word[:half], word[-half:]] if len(word) > 4 else []
        size += sum(len(quote(part)) + 3 for part in (*short, *long))
        if size > NET:
            break
        whole += short
        starts += long[:1]
        ends += long[1:]
    before, after = '(^|[^a-z0-9])', '($|[^a-z0-9])'
    return '|'.join([*([f"{before}({'|'.join(whole)}){after}"] if whole else []),
                     *([f"{before}({'|'.join(starts)})", f"({'|'.join(ends)}){after}"] if starts else [])])


def maybe_called(client, workspace_id: str, words) -> list[dict]:
    """The id and name of the customers whose name may hold one of these words, the newest first: a rough net the database
    casts in one read, whatever the number of customers. Who is really called is decided by near.called."""
    pattern = _net(words)
    if not pattern:
        return []
    return (client.table(TABLE).select('id,name').eq('user_id', str(workspace_id)).filter('name', 'imatch', pattern)
            .order('created_at', desc=True).order('id').limit(NET_ROWS).execute().data or [])


def names_of(client, workspace_id: str, ids) -> dict:
    """{id: name} of these customers as they stand now; one that is gone is not there."""
    ids = sorted({str(i) for i in ids})
    rows = (client.table(TABLE).select('id,name').eq('user_id', str(workspace_id)).in_('id', ids).execute().data or []) if ids else []
    return {str(r['id']): r['name'] for r in rows}


def duplicate(client, workspace_id: str, fields: dict, *, but: str | None = None) -> dict | None:
    """A customer of the business with the same phone number or the same email (case ignored), else None."""
    ws = str(workspace_id)
    digits = digits_of(fields.get('phone'))
    email = (fields.get('email') or '').strip()
    conditions = []
    if len(digits) >= 3:
        conditions.append(f'phone_digits.eq.{_quote(digits)}')
    if email:
        conditions.append(f'email.ilike.{_quote(_plain(email))}')
    if not conditions:
        return None
    request = client.table(TABLE).select(ONE_FIELDS).eq('user_id', ws).or_(','.join(conditions))
    if but:
        request = request.neq('id', str(but))
    rows = request.order('name').order('id').limit(5).execute().data or []
    for row in rows:
        same_phone = len(digits) >= 3 and digits == digits_of(row.get('phone'))
        same_email = bool(email) and row.get('email', '').lower() == email.lower()
        if same_phone or same_email:
            return {**row, 'same': 'phone' if same_phone else 'email'}
    return None


def _stored(client, workspace_id, fields, *, partial=False):
    row = clean(fields, partial=partial)
    phone = row.get('phone')
    if phone:
        country = None
        if not phone.startswith('+'):
            settings = (client.table(workspace_settings.TABLE).select('country').eq('user_id', str(workspace_id))
                        .limit(1).execute().data or [{}])
            country = settings[0].get('country')
        try:
            row['phone'] = phones.international(phone, country, LIMITS['phone'])
        except phones.PhoneError as exc:
            raise Invalid('phone', str(exc)) from None
    return row


def checked(client, workspace_id: str, fields: dict) -> tuple[dict, dict]:
    """(the parts that can be saved, {part: what is wrong with it}): asked before a card is shown, so that no yes ends in a refusal.
    A phone number without its country is left as it is: the refusal of the save says what to do."""
    good, wrong = {k: v for k, v in fields.items() if k in FIELDS and v not in (None, '')}, {}
    for _ in FIELDS:
        try:
            _stored(client, workspace_id, good, partial=True)
            break
        except Invalid as exc:
            if (exc.field, exc.reason) == ('phone', 'country') or exc.field == 'name' or exc.field not in good:
                break
            wrong[exc.field] = why(exc, good.pop(exc.field))
    return good, wrong


def add(client, workspace_id: str, fields: dict, *, force: bool = False, approver: str | None = None) -> dict:
    """Add a customer. With the same phone number or email already held, nothing is written and the answer names that
    customer ({'added': False, 'existing': row}) unless `force` (the person pressed Add anyway)."""
    row = _stored(client, workspace_id, fields)
    if approver:
        row["created_by"] = str(approver)
    if not force:
        found = duplicate(client, workspace_id, row)
        if found:
            return {'added': False, 'existing': found}
    try:
        made = client.table(TABLE).insert({'user_id': str(workspace_id), **row}).execute().data or []
    except APIError as exc:
        raise _refused(exc) from None
    if not made:
        raise Refused('refused by the row rules')
    return {'added': True, 'customer': get(client, workspace_id, made[0]['id'])}


def holds(client, workspace_id: str, row: dict, fields: dict) -> bool:
    """Whether this customer already stands as these fields would leave it."""
    return all((row.get(k) or '') == (v or '') for k, v in _stored(client, workspace_id, fields, partial=True).items())


def change(client, workspace_id: str, customer_id: str, fields: dict, version: str | None) -> dict:
    """Change a customer, only if it still stands at `version` (its updated_at as the caller read it)."""
    row = _stored(client, workspace_id, fields, partial=True)
    current = get(client, workspace_id, customer_id)
    if version is not None and str(version) != str(current['updated_at']):
        raise Changed(customer_id)
    if not row:
        return current
    request = client.table(TABLE).update(row).eq('user_id', str(workspace_id)).eq('id', str(customer_id))
    if version is not None:
        request = request.eq('updated_at', str(version))
    try:
        made = request.execute().data or []
    except APIError as exc:
        raise _refused(exc) from None
    if not made:
        # nothing was written: the customer is gone (Missing), was changed by a second person meanwhile, or the role
        # does not allow a change (the row rules show the row but refuse the write)
        again = get(client, workspace_id, customer_id)
        if version is not None and str(again['updated_at']) != str(version):
            raise Changed(customer_id)
        raise Refused('refused by the row rules')
    return get(client, workspace_id, customer_id)


def remove(client, workspace_id: str, customer_id: str) -> None:
    """Delete a customer for real. A customer that is not there (already deleted) is Missing."""
    get(client, workspace_id, customer_id)
    try:
        made = (client.table(TABLE).delete().eq('user_id', str(workspace_id)).eq('id', str(customer_id)).execute().data or [])
    except APIError as exc:
        raise _refused(exc) from None
    if not made:
        raise Refused('refused by the row rules')
