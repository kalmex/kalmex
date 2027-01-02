"""What Kalmex says it can do (services/mind/can.json) is what its tools do, and only what works for this person is told as working."""
import pytest

from services.brain import abilities
from services.mind import can, tools

ALL = {'owner': True, 'modes': {}, 'paused': False, 'missing': set(), 'searches': True}
GOOGLE = {'mail', 'drafts', 'calendar'}


def rows_of(**more):
    return abilities.Rows({'key': key, **abilities._state(key, **{**ALL, **more})} for key in abilities.ABILITIES)


def told(searches=True, draws=True, own_computer=False, **more):
    return can.told(rows_of(**more), searches=searches, draws=draws, own_computer=own_computer)


# which tools of the loop do what the list says. A new tool gets a line in can.json and its name here, or stands among QUIET.
DOES = {'mail': ('search_mail', 'read_mail'), 'report': ('job',), 'calendar': ('get_calendar', 'add_calendar_block'),
        'write': ('write_draft', 'save_draft', 'send_draft'), 'document': ('create_document',), 'picture': ('create_picture',), 'web': ('web_search', 'browse_page'),
        'tasks': ('get_tasks', 'save_task', 'today'), 'customers': ('find_customers', 'save_customer'), 'files': ('read_file',),
        'memory': ('remember', 'forget'), 'sums': ('calculate',), 'weather': ('get_weather',), 'open': ('open_page',), 'record': ('action_log', 'cost')}
QUIET = ('stop_answer', 'close_card', 'change_card', 'ask_choices', 'kalmex_help')        # they serve the talk itself; nobody asks what they are for


def test_every_tool_is_named_once_and_nothing_is_promised_that_no_tool_does():
    assert [item['key'] for item in can.LIST['can']] == list(dict.fromkeys(item['key'] for item in can.LIST['can']))
    assert {item['key'] for item in can.LIST['can']} == set(DOES)
    assert sorted([tool for names in DOES.values() for tool in names] + list(QUIET)) == sorted(tools.TOOLS)
    needs = {item['key']: item.get('of', '').split() for item in can.LIST['can']}
    of = {key for some in needs.values() for key in some}
    assert of <= set(abilities.ABILITIES) and set(can.CONNECT) == of & {'read_email', 'send_email', 'calendar_read'}
    for key, names in DOES.items():                         # what a switch stops is told as switched off
        held = {tools.KIND[name] for name in names} & {'read', 'draft'}
        assert held <= {abilities.ABILITIES[one][0] for one in needs[key]}, key


def test_with_everything_connected_all_of_it_works_now():
    got = told()
    assert len(got['can_do_now']) == len(can.LIST['can']) and 'after_connecting_in_Connections' not in got and 'not_available' not in got
    assert 'What is new in my mail?' in got['to_try_now'] and len(got['to_try_now']) >= 3


def test_a_mailbox_that_is_not_connected_is_offered_and_not_claimed():
    got = told(missing=GOOGLE)
    assert {x['connect'] for x in got['after_connecting_in_Connections']} == {'Gmail', 'Google Calendar'}
    assert not any('mailbox' in line or 'calendar' in line for line in got['can_do_now'] if 'customers' not in line)
    assert not any('mail' in line or 'calendar' in line for line in got['to_try_now']) and len(got['to_try_now']) >= 3


@pytest.mark.parametrize('more, why', [({'searches': False}, 'key of OpenAI or Anthropic'), ({'draws': False}, 'key of OpenAI or Google'), ({'off': True}, 'not available here'),
                                       ({'modes': {'send': 'off'}}, 'switched off in What Kalmex may do'), ({'owner': False}, 'only the owner'),
                                       ({'modes': {'read': 'off'}}, 'switched off in What Kalmex may do'),
                                       ({'modes': {'draft': 'off'}, 'missing': GOOGLE}, 'switched off in What Kalmex may do')])
def test_what_is_switched_off_here_is_said_with_its_reason(more, why):
    if more.pop('off', False):                              # the operator took the search off
        got = can.told(rows_of(searches=False), searches=True, draws=True, own_computer=False)
    else:
        got = told(**more)
    assert any(why in x['why'] for x in got['not_available'])
    assert not {x['does'] for x in got['not_available']} & set(got['can_do_now'])


def test_with_reading_or_drafting_off_nothing_to_try_needs_it():
    for kind, left in (('read', ['write', 'document', 'picture', 'memory', 'sums', 'record']), ('draft', ['mail', 'calendar', 'web', 'tasks', 'memory', 'sums', 'weather', 'record'])):
        tries = told(modes={kind: 'off'})['to_try_now']
        assert tries == [item['try'] for item in can.LIST['can'] if item['key'] in left], kind


def test_a_model_on_their_own_computer_is_said_only_where_it_can_be():
    assert 'own computer' not in str(told()['sets_it_apart']) and 'own computer' in str(told(own_computer=True)['sets_it_apart'])


def test_the_words_are_a_business_owners():
    lines = [item['does'] for item in can.LIST['can']] + can.LIST['apart'] + [c['what'] + ' ' + c['nearest'] for c in can.LIST['cannot']]
    for word in ('markdown', ' api', ' tool', 'json', 'query'):
        assert word not in ' '.join(lines).lower(), word


def test_asked_what_it_can_do_three_things_to_try_stand_under_the_answer(monkeypatch):
    import asyncio
    from services.mind.context import Ctx
    rows = rows_of(missing=GOOGLE)
    rows.accounts = {'mail': ['me@example.com']}

    async def build(ws, person, **how):
        return rows
    monkeypatch.setattr(abilities, 'build', build)
    monkeypatch.setattr(can, '_searches', lambda: True)

    async def draws(ctx):
        return True
    monkeypatch.setattr(can, '_draws', draws)
    ctx = Ctx('space', 'person', 'chat', question='What can you do?')
    got = asyncio.run(tools.run('kalmex_help', {'overview': True}, ctx))
    field, = ctx.form['fields']
    assert field['options'] == got['to_try_now'][:3] and len(field['options']) == 3 and field['label'].endswith('?')
    assert got['accounts'] == {'mail': ['me@example.com']} and 'Customers' in got['windows'] and not ctx.read_now
    ctx = Ctx('space', 'person', 'chat', question='Where do I add a key?')
    assert 'how' not in asyncio.run(tools.run('kalmex_help', {'overview': False}, ctx)) and ctx.form is None


def test_the_web_is_not_promised_with_an_account_that_is_empty(monkeypatch):
    """Found with a Google key beside an OpenAI account without credit: a report was offered as something that works now."""
    from services.ai import selection
    read = selection.Inputs.of({'role': 'owner', 'keys': ['GOOGLE_API_KEY', 'OPENAI_API_KEY'], 'refused': ['openai']})
    monkeypatch.setattr(selection, 'current', lambda kind: selection.decide(kind, read))
    assert can._searches() is False
    read.refused = frozenset()
    assert can._searches() is True


def test_a_picture_is_promised_only_with_a_key_that_can_make_one(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from services.ai import health
    from services.mind import pictures
    held, said = [('google', 'k')], {}

    async def keys(ctx):
        return held
    monkeypatch.setattr(pictures, '_keys', keys)
    monkeypatch.setattr(health, 'read', lambda ws: said)
    draws = lambda: asyncio.run(can._draws(SimpleNamespace(workspace_id='ws', keys=1)))  # noqa: E731
    assert draws() and not asyncio.run(can._draws(SimpleNamespace(workspace_id='ws', keys=None)))
    said['google'] = 'no_credit'
    assert not draws()
    held.append(('openai', 'k'))
    assert draws()
    held.clear()
    assert not draws()
