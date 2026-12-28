"""The one ledger of the owner's word (BRAIN-TRUST), built like the ledger of links (services/agent/trusted_links.py).

What a draft for someone else says is compared with what the people of the business said themselves
(services/brain/commitments.py: what is not theirs is named under the draft). Their word is this ledger and nothing else.
There are three ways in beside the business profile, and every entry keeps where it came from, who wrote it and when:

  person   a message the person wrote, taken from its stored row                 add_person_message(PersonMessage)
  stated   a fact a person of the business stated, in that person's own words:    add_statement(PersonStatement)
           the quote found word for word in their message, or the value they
           typed in the Facts window; with who said it and when
  record   a row of the business's own records that a person created or last      add_record_result(call, result, rows)
           edited: a PersonRecord that the connection made for a call the gate
           ran, with the ToolResult that answers that ToolCall by id; with who
           wrote the row and when

Nothing else adds to it: the model's words, a reply (also one that was shown), a tool's arguments, the label or the
value the model gave a fact, a task or any row Kalmex wrote, a row nobody is known to have written, the text of a
page, a mail or a file, a summary, a text part of a checkpoint. The ledger never parses a text to find out whether it
is the owner's: a text is the owner's only when it arrives through one of the three typed ways in.

What asks it, and only it:
  recipients   the old flow's gate refuses a recipient that neither the records nor the ledger hold (allows_recipient,
               the base reading of f14c6f3f, unchanged until chat slice 3 deletes that gate); the words reader
               (recipient_from_words) only finds candidates for the approval card's recipient list.
  drafts       commitments.review reads the entries that count today (a stated fact only while it is in force): a value
               or an offer of a draft that stands in none of them is named in the line under it
  approvals    whatever the ledger does not hold waits for the person: on a card they approve, or as a question
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

from services.agent import recipient_words
from services.agent import recipients as recipients_mod
from services.agent.trusted_links import PersonMessage
from services.ai.types import ToolCall, ToolResult

PERSON, STATED, RECORD, PROFILE = 'person', 'stated', 'record', 'profile'
SOURCES = (PERSON, STATED, RECORD, PROFILE)
# the readers of the business's own records. A row one of them returns is the owner's word only as a PersonRecord:
# the connection says which person of the business created or last edited it, and when
RECORD_READERS = frozenset({'search_crm', 'get_calendar', 'get_free_busy', 'get_business_profile', 'get_tasks',
                            'get_projects', 'get_invoices', 'get_payments'})
# names a writer that is not a person goes by: a row written under one of them is never a person's
NOT_A_PERSON = frozenset({'', 'kalmex', 'agent', 'assistant', 'ai', 'model', 'system', 'automation', 'import',
                          'unknown', 'none', 'null'})
ROW_CHARS = 8000            # of one record row


@dataclass(frozen=True)
class PersonStatement:
    """A fact a person of the business stated, in that person's own words (never the label or the value the model
    gave it), with who said it and when. `in_force`: whether the fact is in force today (active, started, not ended)."""
    words: str
    by: str
    at: str
    ref: str = ''
    in_force: bool = False


@dataclass(frozen=True)
class PersonRecord:
    """One row of the business's own records that a person created or last edited. Only a connection makes one, from
    what the record itself says about its writer: `by` is that person, `at` when they wrote it."""
    reader: str             # the tool that read it (one of RECORD_READERS)
    ref: str                # the row's id
    by: str
    at: str
    row: object = None      # the row as the reader returned it


def _person(by) -> bool:
    return isinstance(by, str) and by.strip().lower() not in NOT_A_PERSON


def _time(at) -> bool:
    if not isinstance(at, str) or not at.strip():
        return False
    try:
        datetime.fromisoformat(at.strip().replace('Z', '+00:00'))
    except ValueError:
        return False
    return True


def _terms(item: dict) -> list[str]:
    """The price and the time of a service as the owner set them in My business: his own offer, so a draft may say it."""
    price = str(item.get('price') or '').strip()
    unit = str(item.get('price_unit') or '').strip()
    out = []
    if price:
        start = 'from ' if item.get('starting_price') == 'yes' else ''
        out.append(f'{start}{price}' + (f' {unit}' if unit and unit != 'from' else ''))
    if unit == 'per session' and item.get('duration_minutes'):
        out.append(f"{item['duration_minutes']} minutes a session")
    if unit == 'per job' and item.get('job_time') and item.get('job_unit'):
        out.append(f"usually {item['job_time']:g} {item['job_unit']} a job")
    return out


class OwnerWord:
    def __init__(self):
        self._entries: list[dict] = []          # {'source', 'text', 'by', 'at', 'ref'}
        self._known: recipients_mod.Known | None = None
        self._plain: recipients_mod.Plain | None = None

    # ------------------------------------------------------------------ the three ways in
    def add_person_message(self, message: PersonMessage) -> bool:
        if not isinstance(message, PersonMessage):
            raise TypeError("only a stored message of the person adds the person's words")
        return self._add(PERSON, message.text, '', '', message.ref)

    def add_statement(self, statement: PersonStatement) -> bool:
        if not isinstance(statement, PersonStatement):
            raise TypeError("only a person's own statement adds a fact's words")
        if not _person(statement.by) or not _time(statement.at):
            return False                        # nobody is known to have said it, or not when: it is not on the ledger
        return self._add(STATED, statement.words, statement.by, statement.at, statement.ref,
                         in_force=statement.in_force)

    def add_profile(self, business) -> bool:
        """The business's own profile as the people of the business set it (services/business_context.py
        BusinessContext: its about and what it sells), written here by code from that record only (S18 -
        DRAFTS-NO-PROMISE, DESIGN-DRAFTS-SOURCES 1 (c)): never a text a model wrote."""
        from services.business_context import BusinessContext
        if not isinstance(business, BusinessContext) or business.unavailable:
            return False
        parts = [str(business.about or '').strip()]
        for item in business.sells or ():
            if isinstance(item, dict) and str(item.get('name') or '').strip():
                parts.append(' - '.join(x for x in (str(item.get('name') or '').strip(),
                                                    str(item.get('description') or '').strip(),
                                                    *_terms(item)) if x))
        text = '\n'.join(p for p in parts if p)
        return self._add(PROFILE, text, '', '', 'business_profile') if text else False

    def add_record_result(self, call, result, rows) -> int:
        """The rows of a records reader that a person wrote. `call` is the ToolCall the model made, `result` the
        ToolResult that answers it (the same id) and `rows` what the connection says a person wrote among the rows it
        returned for that call. Anything else (another tool, an id that does not match, a failed result, a row that
        is not a PersonRecord of that reader, a row without its writer or its time) adds nothing."""
        if not isinstance(call, ToolCall) or not isinstance(result, ToolResult):
            return 0
        if call.name not in RECORD_READERS or result.name != call.name or not call.id or result.call_id != call.id:
            return 0
        if result.is_error or not isinstance(rows, (list, tuple)):
            return 0
        added = 0
        for rec in rows:
            if not isinstance(rec, PersonRecord) or rec.reader != call.name:
                continue
            if not _person(rec.by) or not _time(rec.at) or not isinstance(rec.row, (dict, list, str)):
                continue
            text = rec.row if isinstance(rec.row, str) else json.dumps(rec.row, ensure_ascii=False, default=str)
            added += self._add(RECORD, text[:ROW_CHARS], rec.by, rec.at, f'{call.name}:{rec.ref}')
        return added

    # ------------------------------------------------------------------ asking
    def allows_recipient(self, recipient: str) -> bool:
        """Is this exactly an address, a number or a name the ledger holds? Whole and exact (services/agent/
        recipients.py): never a part of a longer address, never a look-alike letter."""
        if not isinstance(recipient, str):
            return False
        if self._known is None:
            self._known = recipients_mod.known([e['text'] for e in self._entries])
        return recipients_mod.matches(recipient, self._known, ascii_only=True)

    def recipient_from_words(self, recipient: str) -> str | None:
        """The words reader (S18 - B6-P2, a candidate finder since the ruling of 24 Nov): the exact address, number
        or name this recipient is, when the ledger holds it written plainly; else None. The plain reading of
        services/agent/recipients.py: an allowlist over the raw text, whole words, a line read in one order. A
        person's message and a stated fact are read raw, never decoded as JSON; a record row (JSON the connection
        returned) is read string by string.

        Only the approval card's recipient list asks it (services/agent/card_recipients.py): what it finds is a
        label on a choice the person sees drawn byte for byte, never an allowance. No automatic send reads it (a
        guard in tests/test_b6_p2_redesign.py)."""
        if not isinstance(recipient, str):
            return None
        if self._plain is None:
            texts: list[str] = []
            for e in self._entries:
                if e['source'] == RECORD:
                    try:
                        recipients_mod._values(json.loads(e['text']), texts)
                    except (ValueError, TypeError):
                        texts.append(e['text'])
                else:
                    texts.append(recipient_words.own_text(e['text']))    # pasted or quoted text is not theirs
            self._plain = recipients_mod.plain_reading(texts)
        return recipients_mod.checked(recipient, self._plain)

    def entries(self) -> list[dict]:
        """What the ledger holds, each with its source, its writer, its time and, for a stated fact, whether it is in
        force."""
        return [dict(e) for e in self._entries]

    def __len__(self) -> int:
        return len(self._entries)

    # ------------------------------------------------------------------ inside
    def _add(self, source: str, text, by: str, at: str, ref: str, *, in_force: bool = True) -> bool:
        if not isinstance(text, str) or not text.strip():
            return False
        self._entries.append({'source': source, 'text': text, 'by': str(by or ''), 'at': str(at or ''),
                              'ref': str(ref or ''), 'in_force': in_force is True})
        self._known = None
        self._plain = None
        return True


def person_messages(rows, author, up_to_seq=None) -> list[str]:
    """The one reading of "the person's own messages in this chat" for the chat and the work (S18 - LINES-RULES-G1,
    CHECK-G1 L3 and M6): the rows the person wrote himself (origin person, never a form tap, a retry or a schedule),
    by this author only (another member's message is not his word), up to the request's own place."""
    out = []
    for r in rows or ():
        if not isinstance(r, dict) or r.get('origin', 'person') != 'person':
            continue
        if str(r.get('author_id') or '') != str(author or '') or not author:
            continue
        if up_to_seq is not None and r.get('seq') is not None and int(r['seq']) > int(up_to_seq):
            continue
        if isinstance(r.get('message'), str) and r['message'].strip():
            out.append(r['message'])
    return out


def of_person(*texts: str) -> OwnerWord:
    """A ledger that holds these stored messages of the person and nothing else."""
    owner = OwnerWord()
    for text in texts:
        owner.add_person_message(PersonMessage(text))
    return owner
