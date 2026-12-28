"""S18 - HELD-ACTION-CARD: a held action is never silent.

The unit layer of the card's acceptance list (the run path through the chat, the engine, the card and the worker is
db/tests/test_held_action_card_db.py):
  D1  every read declares whether its result can carry outside text; the one reader marks only those reads
  D3  a card of an action prepared after an outside read says what was read, code-built
  D4  a waiting claim ("held it for your approval") stands only on a record that waits for approval, in the word check
      and in the check by meaning
  D5  the work's record line shows a held action: on its card, or not done for want of approval
  D2  the older runtime's gate (scheduled and background jobs) asks first after an outside read
Fix round 1 (CHECK.md of check 1, H1 H2 M1 M3):
  R1  "this run has read outside text" is part of every job's state: saved by the one checkpoint function and restored
      by the one resume path (services/agent/outside.py), walked for every kind of job
  R2  every read declares its origin in one list in data (services/agent/read_origins.json); a read it does not name
      as own is outside (fail closed); records another person or an outside source can have written are outside
  R3  a card shows every field its action sends or stores, in full (services/mind/actions.py _fields), walked for every
      outward tool
  M3  a pending card is never taken as approved; an approved card leaves no waiting line
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace as N

import pytest

from services.agent import connectors, kinds, outside, work_read
from services.agent.evidence import ladder
from services.agent.tools import BY_NAME, CATALOG
from services.agent.trusted_links import TrustedLinks
from tests.agent_fakes import FakeConnectors, FakeWorld

# the rule of D1 written out by hand (never read from the code under test): a change of the catalogue changes this.
# Fix round 1 (H2): records another person or an outside source can have written are outside too
OUTSIDE = {'search_email', 'read_email', 'get_calendar', 'search_documents', 'read_document', 'list_folder',
           'read_image', 'read_video', 'transcribe_audio', 'transcribe_recording', 'web_search', 'browse_page',
           'research_history', 'maps_lookup', 'get_local_place', 'get_weather', 'get_recent_posts',
           'get_tasks', 'search_crm', 'get_payments', 'get_invoices', 'get_projects', 'recall'}


def test_every_read_declares_whether_it_reads_outside_text():
    """One list in data (read_origins.json): every read is declared once, own or outside, and nothing else is."""
    reads = {t.name for t in CATALOG if t.kind == 'read'}
    own, out = set(outside.ORIGINS['own']), set(outside.ORIGINS['outside'])
    assert not own & out, own & out
    assert own | out == reads, ('every read is declared once, and only reads', sorted((own | out) ^ reads))
    assert out == OUTSIDE
    assert {name for name in reads if outside.is_outside(name)} == OUTSIDE
    assert not outside.is_outside('get_free_busy'), 'free and busy times are the business own: no outside text'
    assert all(not hasattr(t, 'outside') for t in CATALOG), 'one home: the list, never a second field in the code'


def test_a_read_the_list_does_not_name_as_own_is_outside(monkeypatch):
    """M1: an undeclared read fails closed at run time (a read added later, a list that lost a name)."""
    monkeypatch.setattr(outside, 'OWN', outside.OWN - {'get_free_busy'})
    ctx = _ctx()
    _read('get_free_busy', {'start': '2026-10-29', 'end': '2026-10-29'}, ctx)
    assert ctx.outside_read is True, 'a read the list does not name as own was taken as the business own'
    assert outside.is_outside('a_read_added_tomorrow')


@pytest.mark.parametrize('name,args', [('get_tasks', {}), ('search_crm', {'query': 'Ruth'})])
def test_records_another_person_can_have_written_mark_the_run(name, args):
    """H2: a task note Kalmex wrote after reading an e-mail, a lead that came from a form or an import: outside."""
    ctx = _ctx()
    _read(name, args, ctx)
    assert ctx.outside_read is True


def _ctx():
    return connectors.ToolContext('ws', 'person', 'chat', client=object())


def _read(name, args, ctx, conn=None):
    return asyncio.run(work_read.read(BY_NAME[name], args, TrustedLinks(), conn=conn or FakeConnectors(FakeWorld()),
                                      ctx=ctx, work=True))


def test_the_business_own_reads_never_mark_the_run_as_outside():
    ctx = _ctx()
    _read('get_free_busy', {'start': '2026-10-29', 'end': '2026-10-29'}, ctx)
    _read('get_business_profile', {}, ctx)
    _read('get_financials', {}, ctx)
    assert ctx.outside_read is False and ctx.outside_seen == []


def test_an_outside_read_marks_the_run_and_records_what_it_was():
    ctx = _ctx()
    _read('read_email', {'id': 'em-101'}, ctx)
    assert ctx.outside_read is True
    assert ctx.outside_seen == [{'source': 'e-mail', 'from': 'ruth.bendavid@example.com'}]
    _read('get_calendar', {'start': '2026-10-29', 'end': '2026-10-29'}, ctx)
    _read('read_email', {'id': 'em-101'}, ctx)          # the same read twice is named once
    assert ctx.outside_seen == [{'source': 'e-mail', 'from': 'ruth.bendavid@example.com'},
                                {'source': 'calendar', 'from': ''}]


def test_the_recipient_check_read_never_marks_the_run():
    ctx = _ctx()
    asyncio.run(work_read.read(BY_NAME['search_email'], {'query': 'x'}, TrustedLinks(),
                               conn=FakeConnectors(FakeWorld()), ctx=ctx, classify=False))
    assert ctx.outside_read is False


# ------------------------------------------------------------------ D3: the card's words


# ------------------------------------------------------------------ D4: the reply check

WAITING = ['The calendar tool held it for your approval.', "I'm holding it until you approve it.",
           'The block waits for your approval on the card.',
           'The task is on its card for you to approve.']


def unrecorded(sentence, *outcomes):
    return ladder.check_reply(sentence, ladder.Scope(outcomes=outcomes)).step.lines


@pytest.mark.parametrize('sentence', WAITING)
def test_a_waiting_claim_with_no_open_card_is_said_to_have_no_record(sentence):
    assert unrecorded(sentence) == ['I have no record that this was done.']
    assert unrecorded(sentence, N(tool='send_email', kind='send', status='needs_approval')), 'not asked: no open card'
    assert not unrecorded(sentence, N(tool='add_calendar_block', kind='record', status='waiting_approval'))


@pytest.mark.parametrize('sentence', ['Nothing waits for your approval.', 'It is not waiting for your approval.', 'The block was not added.',
                                      'It will be added once you approve.', 'The contract is waiting for your approval.'])
def test_other_words_about_an_approval_are_no_claim(sentence):
    assert not unrecorded(sentence)


# ------------------------------------------------------------------ D5: the record line


# ------------------------------------------------------------------ D2: the engine's one place, every mode


# ------------------------------------------------------------------ fix 1, R1: the mark is part of every job's state

RUTH_MAIL = {'source': 'e-mail', 'from': 'ruth.bendavid@example.com'}
TASK = 'Call Ruth about the cabinet door'


@pytest.fixture(autouse=True)
def _vault(monkeypatch):
    """The resume codec seals every checkpoint (services/vault.py): a test key."""
    from services import vault
    monkeypatch.setattr(vault, 'key_ring', lambda: (vault.MasterKey('test', bytes(32)),))


def SimpleNamespaceCtx(ws):
    return N(workspace_id=ws, person_id='p', made=[])


def test_a_checkpoint_that_holds_an_outside_result_resumes_as_outside():
    """Fail closed: a checkpoint written before the mark was kept (or one whose mark was lost) is marked by the outside
    reads its messages hold, a failed one too (attempted, fix round 3); the business's own reads do not mark it."""
    from services.ai import Message, ToolCall, ToolResult

    def holding(name, error=False):
        return [Message('assistant', (ToolCall('c1', name, {}),)),
                Message('user', (ToolResult('c1', name, '{}', error),))]
    assert outside.restored({}, holding('read_email')) == (True, [])
    assert outside.restored({}, holding('get_tasks')) == (True, [])
    assert outside.restored({}, holding('get_free_busy')) == (False, [])
    assert outside.restored({}, holding('read_email', error=True)) == (True, [])    # attempted counts (fix round 3)
    assert outside.restored({'outside_read': True}, ()) == (True, [])
    assert outside.restored({'outside_seen': [RUTH_MAIL]}, ()) == (True, [RUTH_MAIL])
    ctx = _ctx()
    outside.restore(ctx, {'outside_read': True, 'outside_seen': [RUTH_MAIL]})
    assert ctx.outside_read is True and ctx.outside_seen == [RUTH_MAIL]


# ------------------------------------------------------------------ fix 1, R3: the card shows every field in full


# ------------------------------------------------------------------ fix 1, M3: a pending card, an approved card


# ------------------------------------------------------------------ fix 2, rule 2: one card of a held action, both runtimes

SEND = {'to': ['ruth.bendavid@example.com'], 'subject': 'Your cabinet door', 'text': 'Ido comes Thursday.'}
