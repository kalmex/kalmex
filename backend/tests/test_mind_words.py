"""Nothing of the machine's own reaches a card or a step: every part of Kalmex's own tools has a person's words or is hidden
on purpose, and a new one that has neither fails here."""
import json
from pathlib import Path

from services.mind import WORDS, actions, facts, flow, tools

EN = json.loads((Path(__file__).resolve().parents[2] / 'frontend/src/shell/i18n/locales/en.json').read_text(encoding='utf-8'))
# arguments of Kalmex's own tools that no step shows, each on purpose
HIDDEN = ('id', 'ids', 'action_id', 'file_id', 'draft_id', 'mail_id', 'text_asked', 'remove_files', 'another', 'replaces', 'files', 'kind', 'quote', 'goal', 'known', 'research', 'answers',
          'other_titles', 'instead_of', 'confirmed', 'start_from', 'transparent',
          'also_fits', 'overview', 'show',
          'set', 'remove',          # of a card that is changed: the card itself shows it
          'close', 'everything', 'whats_new')          # of Kalmex's own windows and news: the screen shows them


def test_every_argument_of_a_tool_is_shown_with_words_or_hidden():
    assert set(flow.SHOWN) == set(tools.TOOLS)
    for name, (tool, _) in tools.TOOLS.items():
        given = set(tool.parameters.get('properties') or {})
        shown = set(flow.SHOWN[name])
        assert shown <= given, name
        hidden = given - shown - set(HIDDEN)
        assert not hidden or (name, hidden) in (('read_file', {'start'}), ('create_document', {'text'}), ('remember', {'change'})), (name, hidden)
        assert f'hud.flow.tool.{name}' in EN, name
        for key in shown:
            assert f'hud.flow.key.{key}' in EN, key


def test_every_part_of_an_action_has_words_on_its_card():
    fields = {'send_draft': ('from', 'to', 'cc', 'subject', 'text', 'files'), 'add_calendar_block': ('title', 'start', 'end'),
              'create_task': ('title', 'due', 'note'), 'save_customer': tools.TOOLS['save_customer'][0].parameters['properties'],
              'start_job': ('title', 'goal', 'known', 'steps', 'estimate_usd', 'limit_usd')}
    for tool, keys in fields.items():
        assert f'act.{tool}' in WORDS
        for key in keys:
            assert key in actions._LABELS or key in actions._HIDDEN or key in ('start', 'limit_usd'), (tool, key)


def card(tool, content, **shown):
    fields = actions.view({'id': 'a', 'status': 'pending', 'payload': {'tool': tool, 'content': content, 'shown': shown}})['fields']
    return {f['label']: f['value'] for f in fields}


def test_a_tool_of_the_owners_own_shows_every_argument_whatever_its_name_and_shape():
    assert card('custom_refund', {'id': 'R-7', 'amount': 90, 'reason': 'late', 'done': False, 'start': 'x', 'limit_usd': {'a': 1}}) == {
        'Id': 'R-7', 'Amount': '90', 'Reason': 'late', 'Done': 'no', 'Start': 'x', 'Limit usd': 'A: 1'}
    assert card('custom_share', {'files': ['a.pdf', 'b.pdf'], 'due': 'soon'}) == {'Files': 'a.pdf, b.pdf', 'Due': 'soon'}
    assert card('custom_share', {'files': [{'id': 1}], 'end': ['x']}) == {'Files': 'Id: 1', 'End': 'x'}


def test_a_card_says_what_a_saved_thing_steers_and_what_a_job_is_told():
    for kind in facts.KINDS:
        assert card('remember', {'about': 'Tone', 'value': 'short', 'kind': kind}, fact='Tone: short')['Used for'], kind
    assert 'every email' in card('remember', {'kind': 'writing_style'}, fact='Tone: short')['Used for']
    assert card('start_job', {'title': 'T', 'goal': 'G', 'known': 'Pay to DE89'})['What it is told from this chat'] == 'Pay to DE89'


def done(tool, content, receipt, **shown):
    row = {'id': 'a', 'status': 'done', 'finished_at': '2026-12-24T10:03:00+00:00', 'result': {'receipt': receipt},
           'payload': {'tool': tool, 'content': content, 'shown': shown}}
    return actions.view(row)['result']


def test_a_task_opens_only_the_task_left_by_the_card():
    receipt = {'task_id': 'task-1'}
    assert done('create_task', {'title': 'Check paper'}, receipt)['task_id'] == 'task-1'
    assert done('update_task', {'title': 'Check ink'}, receipt)['task_id'] == 'task-1'
    assert 'task_id' not in done('update_task', {'done': 'dismissed'}, receipt)


def test_the_line_of_an_ended_card_is_true():
    fact = {'about': 'Tone', 'value': 'short', 'kind': 'business'}
    assert done('remember', fact, {'in_force': True})['text'] == 'Saved in what Kalmex knows at 10:03.'
    assert done('remember', fact, {'in_force': False})['text'] == 'Noted at 10:03. It counts once an owner or admin confirms it.'
    old = {'id': 'c', 'version': 'v', 'name': 'Ada Holt'}
    assert done('save_customer', {**old, 'phone': '+1'}, {'saved': 'changed'}, instead='Phone: +2')['text'] == 'Customer changed at 10:03. Phone: +1.'
    assert done('save_customer', {**old, 'name': 'Ada Lind'}, {'saved': 'changed'}, instead='Name: Ada Holt')['text'] == (
        'Customer changed at 10:03. Name: Ada Lind.')
    block = {'title': 'x', 'start': '2026-12-25T10:00', 'end': '2026-12-25T11:00'}
    for link, ok in (('https://www.google.com/calendar/event?eid=1', True), ('https://calendar.google.com/e?eid=1', True),
                     ('https://evil.example/?google.com', False), ('https://google.com.evil.example/', False), ('http://www.google.com/x', False)):
        assert bool(done('add_calendar_block', block, {'calendar': 'a@b.example', 'link': link})['link']) is ok, link


def test_a_day_of_another_year_says_its_year(monkeypatch):
    monkeypatch.setattr(actions, '_this_year', lambda zone: 2026)
    assert [card('create_task', {'title': 'x', 'due': d})['Due'] for d in ('2026-12-24', '2027-01-08', '2027-01-08 10:00')] == [
        'Thursday 24 Dec', 'Friday 8 Jan 2027', 'Friday 8 Jan 2027, 10:00']
    assert card('add_calendar_block', {'title': 'x', 'start': '2027-01-08T10:00', 'end': '2027-01-08T11:00'})['When'] == 'Friday 8 Jan 2027, 10:00 - 11:00'


def test_a_block_of_whole_days_shows_the_days_that_are_written(monkeypatch):
    monkeypatch.setattr(actions, '_this_year', lambda zone: 2026)
    block = lambda start, end: card('add_calendar_block', {'title': 'Fair', 'start': start, 'end': end})['When']  # noqa: E731
    assert block('2026-12-24', '2026-12-25') == 'Thursday 24 Dec'                       # the end of whole days is not part of them
    assert block('2026-12-24', '2026-12-27') == 'Thursday 24 Dec - Saturday 26 Dec'
    assert block('2026-12-24T10:00', '2026-12-24T11:00').endswith('10:00 - 11:00')


def test_the_card_of_a_job_reads_like_a_sentence():
    card = {f['key']: f for f in actions._fields({
        'title': 'Compare the offers', 'goal': 'g ' * 200, 'known': 'x', 'steps': ['Read the offers and their revisions.', 'Compare'],
        'estimate_usd': 0.288, 'limit_usd': 1.0}, {}, {}, 'UTC')}
    assert set(card) == {'title', 'steps', 'cost', 'goal', 'known'}
    assert card['cost']['value'] == 'about $0.29, it stops at $1.00'
    assert card['steps']['items'] == ['Read the offers and their revisions.', 'Compare'] and card['goal']['long'] is True


def test_a_step_names_a_mail_by_the_address_it_really_came_from():
    says = lambda sender, name: flow.brief(name, {'messages': [{'sender': sender, 'subject': 'Offer'}]} if name == 'search_mail' else {  # noqa: E731
        'sender': sender, 'subject': 'Offer', 'body': 'x'})[2][0]['label']
    for name in ('search_mail', 'read_mail'):
        assert says('Dana Levi <eve@strange.example>', name) == 'Dana Levi <eve@strange.example>: Offer'
        assert says('"Dana Levi <dana@firm.example>" <eve@strange.example>', name) == 'eve@strange.example: Offer'


def test_a_mail_search_is_told_in_words():
    assert flow.asked_words('has:attachment newer_than:7d from:dana@y.example offer') == 'with a file from the last 7 days from dana@y.example offer'
    assert flow.asked_words('(subject:"Offer" OR subject:quote) is:unread') == 'about Offer or about quote unread'
    assert flow.asked_words('{from:a from:b} -in:spam') == 'from a or from b not in spam'


def test_a_short_line_has_no_signs_of_the_ais_formatting():
    assert flow.unmarked('**Choose A.** See [the offer](https://x.example).\n\n| Offer | Total |\n|---|---:|\n| A | 575 ILS |\n\n## Next\n- ask `B`') == (
        'Choose A. See the offer. Offer, Total; A, 575 ILS; Next ask B')


def test_what_a_tool_gave_never_shows_its_own_fields():
    out, _, _ = flow.brief('write_draft', {'draft_id': 'd', 'revision': 1, 'to': ['dana@y.example'], 'subject': 'Hello', 'text': 'Hi'})
    assert out == ['dana@y.example: Hello']
    out, _, _ = flow.brief('find_customers', {'total': 0, 'matches': []})
    assert out == []
    found = [{'id': 'c1', 'name': 'Dana Levi', 'email': 'dana@y.example'}, {'id': 'c2', 'name': 'Dana Mizrahi', 'phone': '03-5550123'}]
    out, _, _ = flow.brief('find_customers', {'total': 2, 'shown': 2, 'matches': found})        # as customers.find gives it: a count
    assert out == ['Dana Levi, dana@y.example', 'Dana Mizrahi']
    assert flow.brief('own_tool', {'shown': 3}) == (['Shown: 3'], 0, [])
    assert flow.brief('ask_choices', {'shown': True, 'note': 'x'}) == flow.brief('search_mail', {'shown': 'x', 'messages': [{'subject': 'y'}]}) == ([], 0, [])
    out, _, _ = flow.brief('own_tool', {'stock_level': 4, 'reserved': True, 'by_place': {'north': 2}})
    assert out == ['Stock level: 4', 'Reserved: yes', 'By place: North: 2']
