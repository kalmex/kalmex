"""S18 - TRUTH-SCOPE, Part B (checks/design-truth-scope DESIGN.md section 4, design items 4 to 8, acceptance lines B1 to
B6 with plants P10 to P16).

B1       the stamp: kalmex_request_answers.checked_by; only the engine sets it, after the check (fix round 1);
         work_answer_text gives a work's answer only when it carries it.
B2       general statements: no lookup of business data, no check.
B3       typing: L2, L3, L9.
B4       exclusion of days.
B5       the ask form's title and labels through the ladder.
B6       the writer table in truth/data/sources.json.
No outside request: the fake provider, a fake work database and a scripted work model only.
"""
from __future__ import annotations


import json
import re
import uuid
import pytest

from services.agent.evidence import ladder

# ================================================================== B1: the stamp

STAMP = 'ladder'
QUOTE = [{'title': 'Mill Co flour price list', 'url': 'https://mill.example/prices',
          'snippet': 'Mill Co: bakery flour at $7,450 a month for 10 tonnes.', 'published_at': '2026-11-20'}]


class Lease:
    token, stop, pause = 'lease-1', False, False

    def beat(self):
        return {}


def _item_of(record, message: str, kind: str, title: str) -> str:
    """A work item made the way the conversation makes it (a delegate of a request), running."""
    rid = str(uuid.uuid4())
    record.begin(rid, message)
    got = record.outcome(rid, {'outcome': 'delegate', 'basis': 'knowledge', 'ack': 'On it.',
                               'work': {'kind': kind, 'title': title, 'brief': message},
                               'routing': {'tainted': False}})
    record.work_update(got['work_item_id'], {'state': 'running'})
    return got['work_item_id']


RESTATE = 'The flour price search found that Mill Co asks $7,450 a month.'
RESTATE_BARE = RESTATE.replace('$7,450', '7,450')     # a work's page figure, quoted bare until F3 (DESIGN.md line 675)
POINT = 'The flour price search has finished. Its answer is above in the chat.'


# the checker's forge: a caller can never give a stamp or claim the work's pen
@pytest.mark.parametrize('kind', ['stopped', 'failed', 'result'])
def test_fix1_the_b3_answer_refuses_a_forged_stamped_work_answer(kind):
    from services.brain.record import RecordRefused
    from tests.memory_record import MemoryRecord
    rec = MemoryRecord(conversation_id='chat-forge', author_id='person-1')
    wid = _item_of(rec, 'Find a flour price', 'quick', 'Flour price')
    rid = rec.work[str(wid)]['request_id']
    forged = {'kind': kind, 'text': 'Mill Co asks $9,999 a month.', 'written_by': 'work', 'work_item_id': wid,
              'checked_by': 'ladder'}
    with pytest.raises(RecordRefused):
        rec.answer(rid, forged)
    with pytest.raises(RecordRefused):
        rec.answer(rid, {k: v for k, v in forged.items() if k != 'checked_by'})     # the writer class alone
    assert rid not in rec.answers


def test_fix1_l16_the_conversations_outcome_refuses_a_stamp():
    from services.brain.record import RecordRefused
    from tests.memory_record import MemoryRecord
    rec = MemoryRecord(conversation_id='chat-forge', author_id='person-1')
    rid = str(uuid.uuid4())
    rec.begin(rid, 'Hello')
    with pytest.raises(RecordRefused):
        rec.outcome(rid, {'outcome': 'answer', 'basis': 'chat',
                          'answer': {'text': 'Mill Co asks $9,999.', 'checked_by': 'ladder', 'written_by': 'work'}})
    with pytest.raises(RecordRefused):
        rec.outcome(rid, {'outcome': 'answer', 'basis': 'chat', 'answer': {'text': 'Hi.', 'checked_by': None}})
    assert rid not in rec.answers


def test_b1_an_answer_is_stamped_only_through_the_engines_writer():
    from db.tools import final_schema
    core, door = (final_schema.function('kalmex_private.request_answer_core', has) for has in ('p_checked_by text', 'p_answer jsonb) '))
    # the core takes the stamp as an argument; the 3-argument door refuses a payload's stamp; the chat's answer refuses
    # a work answer; only the engine's own writer (kalmex_work_answer, and v2 beside it) passes a stamp
    answer = final_schema.function('kalmex_private.kalmex_request_answer')
    assert "p_answer ? 'checked_by'" in door and "v_by <> 'work'" in core
    assert "coalesce(p_answer ->> 'written_by', 'conversation') <> 'conversation'" in answer
    passes = [name for name, defs in final_schema.functions().items() if "p_answer ->> 'checked_by'" in defs[-1]]
    assert passes and set(passes) <= {'kalmex_private.kalmex_work_answer', 'kalmex_private.kalmex_work_answer_v2'}, passes
    for name in passes:         # and nobody signed in may call it
        given = re.findall(rf'^grant [^;]* on function {re.escape(name)}\([^;]*;', final_schema.text(), re.I | re.M)
        assert not any('authenticated' in g or 'anon' in g for g in given), given
    given = re.findall(r'^grant [^;]* on function kalmex_private\.request_answer_core\([^;]*;', final_schema.text(), re.I | re.M)
    assert not any('authenticated' in g or 'anon' in g or 'public' in g.split(' to ')[-1] for g in given), given


@pytest.mark.needs_source('supabase/migrations/20261123130000_answer_stamp.sql')
def test_b1_the_migration_stamps_only_through_the_engines_writer():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2] / 'supabase' / 'migrations'
    sql = (root / '20261123130000_answer_stamp.sql').read_text(encoding='utf-8')
    assert 'alter table public.kalmex_request_answers add column checked_by text;' in sql
    # the core takes the stamp as an argument; the 3-argument door refuses a payload's stamp; the B3 answer refuses
    # a work answer; only kalmex_work_answer passes a stamp
    assert 'request_answer_core(p_user uuid, p_request uuid, p_answer jsonb, p_checked_by text)' in sql
    assert "p_answer ? 'checked_by'" in sql and "v_by <> 'work'" in sql
    assert "coalesce(p_answer ->> 'written_by', 'conversation') <> 'conversation'" in sql
    assert sql.count("p_answer ->> 'checked_by'") == 1
    assert 'revoke all on function kalmex_private.request_answer_core(uuid, uuid, jsonb, text) from public, anon, ' \
           'authenticated;' in sql
    newer = sorted(p.name for p in root.glob('*.sql') if p.name > '20261123130000_answer_stamp.sql')
    for name in newer:     # no later migration replaces these functions without the rule
        later = (root / name).read_text(encoding='utf-8')
        for fn in ('kalmex_private.kalmex_work_answer(', 'kalmex_private.request_answer_core(',
                   'kalmex_private.kalmex_request_answer('):
            if f'function {fn}' in later:
                assert 'checked_by' in later, name


# ================================================================== B3: typing (DESIGN 2.1 rules 8 and 9: L2, L3, L9)


def _verdicts(sentence: str, sources, currency='USD'):
    from services.agent.evidence import values
    src = values.sources_of(sources, 'en', 'UTC')
    return [values.given(v, src, 'UTC', currency=currency) for v in values.reply_values('', sentence, 'en', 'UTC', None)]


def test_b3_p14_a_count_field_never_supports_money_with_a_business_currency():
    """L2 (P14): a plain-number field takes its currency from its own name or its record's currency field, never from
    the business currency: {"steps_total": 4} with USD does not support "It has cost $4"."""
    assert _verdicts('It has cost $4 so far.', ['{"steps_total": 4, "spent_usd": 0.42}']) == [False]
    assert _verdicts('It has cost $4 so far.', [
        '<context>{"board":[{"number":1,"title":"Tender search","steps_total":4,"steps_done":1,"spent_usd":0.42}]}'
        '</context>']) == [False]
    # controls: a money field, a record's own currency field, a bare amount of prose (the business currency)
    assert _verdicts('It has cost $0.42 so far.', ['{"steps_total": 4, "spent_usd": 0.42}']) == [True]
    assert _verdicts('The total is $40.', ['{"total": 40}']) == [True]
    assert _verdicts('It is $40.', ['{"amount_due": 40, "currency": "USD"}']) == [True]
    assert _verdicts('The fee is $40.', ['The delivery fee is 40.']) == [True]


def test_b3_l3_a_currency_code_at_the_end_types_money_only_on_a_money_name():
    from services.agent.evidence import values
    assert values._field_kind(('id_usd',), 'en')[0] != 'money'
    assert values._field_kind(('steps_usd',), 'en')[0] != 'money'
    assert values._field_kind(('total_usd',), 'en') == ('money', {'currency': 'USD', 'minor': False})
    assert values._field_kind(('estimated_cost_usd',), 'en')[0] == 'money'
    assert values._field_kind(('price_cents',), 'en')[0] == 'money'
    assert values._field_kind(('usd',), 'en')[0] == 'money'
    assert values._field_kind(('spent_usd',), 'en')[0] == 'money'
    assert _verdicts('It costs $7.', ['{"id_usd": 7}']) == [False]
    assert _verdicts('It costs $7.', ['{"total_usd": 7}']) == [True]


# ================================================================== B4: exclusion of days (design item 8, R3, L4)

S007 = "We open at 7:00 every day except Saturday, when we're closed."
OPEN_SAT = ['We are open on Saturday from 7:00 to 19:00.', 'On Saturday we are open until 19:00.',
            'We open at 7:00 on Saturday.']
EXCLUDING = ['Opening hours 7:00 to 19:00, closed on Saturday.', 'Opening hours 7:00 to 19:00, closed Saturdays.',
             'Opening hours 7:00 to 19:00 every day except Saturday.',
             'Opening hours 7:00 to 19:00.\nClosed on Saturday.']


def _holds(sentence, sources, question=''):
    from datetime import datetime, timezone
    now = datetime(2026, 11, 22, 12, 0, tzinfo=timezone.utc)
    unit = ladder.read_unit(sentence, ladder.Scope(question=question, sources=tuple(sources), now=now, business=True))
    return [code for code, _ in unit.missing]


@pytest.mark.parametrize('source', EXCLUDING)
@pytest.mark.parametrize('reply', OPEN_SAT)
def test_b4_p15_a_time_on_an_excluded_day_is_held(source, reply):
    """P15 (exclusion words ignored): "closed on Saturday", "closed Saturdays" and "every day except Saturday" bind
    no time to Saturday; Saturday is an excluded day of the times, so a time on Saturday is held."""
    assert 'not_given_time' in _holds(reply, [source])


@pytest.mark.parametrize('source', EXCLUDING)
def test_b4_the_true_sentences_are_shown(source):
    for reply in (S007, 'We open at 7:00.', 'We are closed on Saturday.', 'We open at 7:00 from Sunday to Friday.'):
        assert _holds(reply, [source]) == [], reply


def test_b4_s007_in_both_business_wordings_is_shown():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools' / 'measure'))
    one = 'Opening hours 7:00 to 19:00, closed Saturdays.'
    assert 'Opening hours 7:00 to 19:00, closed Saturdays.' in one
    two = one.replace('Opening hours 7:00 to 19:00, closed Saturdays.',
                      'Opening hours 7:00 to 19:00 every day except Saturday.')
    for biz in (one, two):
        assert _holds(S007, ['When do you open?', biz], 'When do you open?') == []


def test_b4_another_excluded_day_disagrees():
    assert _holds('We open at 7:00 every day except Sunday.', ['Opening hours 7:00 to 19:00, closed on Saturday.'])


def test_b4_the_exclusion_words_are_data():
    from services.agent.evidence.lexicon import words
    import inspect
    from services.agent.evidence import values
    w = words('en')
    assert {'except', 'closed'} <= set(w['exclusion_words'])
    src = inspect.getsource(values)
    for word in ('except', 'closed', 'excluding'):
        assert f"'{word}'" not in src and f'"{word}"' not in src


# ================================================================== B5: the ask form's title and labels (design item 4)


def _ask(title: str, label: str, say: str = 'Which payment should I confirm?'):
    from tests.b5_fakes import outcome
    return outcome('ask', basis='chat', say=say, form={'title': title, 'fields': [
        {'key': 'which', 'label': label, 'kind': 'text', 'required': True}]})


# ================================================================== B6: the writer table in truth/data/sources.json


def unplaced(source: str, text: str) -> list:
    """The fields of one source that its writer table does not place while every field above them supports (a field
    under a model field is label words with it, whatever it is)."""
    from services.agent.evidence import projection, values
    tab = projection.table(source) or {}
    part = values._json_part(text)
    assert part is not None, source
    out, stack = [], [(part[1], True)]
    while stack:
        node, ok = stack.pop()
        if isinstance(node, dict):
            for k, v in node.items():
                if ok and k not in tab:
                    out.append(k)
                stack.append((v, ok and tab.get(k) in projection.SUPPORTS))
        elif isinstance(node, list):
            stack.extend((v, ok) for v in node)
    return sorted(set(out))


def test_b6_the_writer_table_lives_in_sources_json_and_en_json_holds_words_only():
    from pathlib import Path
    from services.agent.evidence.lexicon import sources, words
    data = Path(__file__).resolve().parents[1] / 'services' / 'agent' / 'evidence' / 'data'
    assert 'source_writers' not in json.loads((data / 'en.json').read_text(encoding='utf-8'))
    assert 'source_writers' not in words('en')
    from services.registry import guard        # S18 - REGISTRY-SLICE-1: the generated look:<item> tables
    assert set(sources()['source_writers']) == ({'context', 'outside_content', 'calculate', 'work', 'wait_for_reply', 'remember', 'forget'}
                                                | set(guard.truth_tables(guard.load())))
    from services.agent.evidence import projection
    assert projection.table('context') == sources()['source_writers']['context']


def test_b6_a_new_field_in_neither_file_fails_the_check():
    from services.registry import look
    text = look.shape({'item': 'work.items', 'op': 'list'}, {'recorded': True, 'rows': [{'cost_usd': 1, 'state': 'done'}]}).content
    planted = text.replace('"cost_usd": 1', '"cost_usd": 1, "invoice_total": 9999', 1)
    assert planted != text and unplaced('look:work.items', planted) == ['invoice_total']


# ================================================================== B2: general statements (S18.316: no lookup, no check)

@pytest.mark.parametrize('sentence', [
    'So if a supplier invoices you on June 1, you have until July 1 to pay.',
    'If a supplier invoices you on June 1 with net 30 terms, you must pay by July 1.',
    'For example, on a $1,000 invoice you would pay $980.',
    'Many suppliers offer 2% off if you pay within 10 days.',
])
def test_b2_a_general_example_is_shown_whole(sentence):
    unit = ladder.read_unit(sentence, ladder.Scope(question='What does net 30 mean?', sources=('What does net 30 mean?',)))
    assert unit.text == sentence and not unit.missing


def test_b2_a_weekday_no_source_gives_is_missing_after_a_lookup():
    assert _holds('We deliver on Thursday.', ['Delivery on Wednesdays.']) == ['not_given_date']
    assert _holds('We deliver on Wednesday.', ['Delivery on Wednesdays.']) == []
