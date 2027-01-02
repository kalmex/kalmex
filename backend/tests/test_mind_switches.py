"""Reading and drafting that are switched off in What Kalmex may do stop every tool that reads or writes, on every way to it."""
import asyncio
from types import SimpleNamespace

import pytest

from services.agent import custom_tools
from services.connectors import gmail
from services.mind import actions, ask_web, inbox, jobs, loop, mail, refused, tools
from services.mind.context import Ctx

# the tools no switch of reading or drafting stops, and why. A new tool names its kind where it is declared; one without a switch stands here too
OPEN = {
    tools.ASKS: {'save_draft', 'send_draft', 'add_calendar_block', 'save_task', 'save_customer', 'forget', 'change_card',       # its card, by actions.MODE
                 'remember', 'job'},                                                                                            # actions.ASKED: never off
    tools.FREE: {'calculate', 'read_file',                                          # a sum; what the person put into this chat
                 'open_page', 'close_card', 'ask_choices', 'stop_answer',           # Kalmex's own windows, cards, questions and answers
                 'action_log', 'kalmex_help', 'cost'},                              # what Kalmex did, can do and costs
}
STOPPED = [(name, kind) for name, kind in tools.KIND.items() if kind in ('read', 'draft')]


def chat(question='What is new?', **modes):
    return Ctx('space', 'person', 'chat', question=question, modes=modes)


def test_every_tool_names_its_switch_or_stands_here_without_one():
    assert set(tools.KIND) == set(tools.TOOLS)
    assert {kind: {name for name, its in tools.KIND.items() if its == kind} for kind in OPEN} == OPEN
    with pytest.raises(TypeError, match='kind'):
        tools.tool('read_bank', 'The bank account.')
    with pytest.raises(ValueError, match='no kind'):
        tools.tool('read_bank', 'The bank account.', kind='look')


@pytest.mark.parametrize('name, kind', STOPPED)
def test_a_switched_off_kind_runs_none_of_its_tools(monkeypatch, name, kind):
    ran = []

    async def run(args, ctx):
        ran.append(name)
        return {'found': 'something'}
    monkeypatch.setitem(tools.TOOLS, name, (tools.TOOLS[name][0], run))
    args = {k: 'x' for k in tools.TOOLS[name][0].parameters['required']}
    ctx = chat(**{kind: 'off'})
    got = asyncio.run(tools.run(name, args, ctx))
    assert got == actions.off() and 'What Kalmex may do' in got['error'] and not ran and not ctx.read_now and not ctx.outside
    other = {'read': 'draft', 'draft': 'read'}[kind]
    assert asyncio.run(tools.run(name, args, chat(**{kind: 'auto', other: 'off'}))) == {'found': 'something'} and ran == [name]


def test_a_mail_stands_under_the_switches_of_what_it_needs(monkeypatch):
    """An answer reads the mail it answers; a mail given whole to be sent is words of the AI. A draft that is there may still be sent."""
    asked = []

    async def write(args, ctx):
        asked.append(args)
        return {'error': 'far enough'}
    for name in ('write_draft', 'send_draft', 'save_draft', 'change_draft'):
        monkeypatch.setattr(mail, name, write)

    async def whole(args, ctx):
        return args
    monkeypatch.setattr(mail, 'whole', whole)
    words = {'subject': 'Offer', 'text': 'Here it is.'}
    call = lambda name, args, **modes: asyncio.run(tools.run(name, args, chat(**modes)))['error'] == 'far enough'  # noqa: E731
    assert not call('write_draft', {**words, 'mail_id': 'box:1'}, read='off') and call('write_draft', {**words, 'to': ['a@example.com']}, read='off')
    for name in ('send_draft', 'save_draft'):
        assert not call(name, {**words, 'to': ['a@example.com']}, draft='off') and call(name, {'draft_id': 'd'}, draft='off', read='off')
    assert len(asked) == 3


def test_nobody_is_looked_up_for_a_mail_while_reading_is_off(monkeypatch):
    async def never(*a, **k):
        raise AssertionError('a mailbox was searched')
    monkeypatch.setattr(gmail, 'search', never)
    ctx = chat(read='off')
    assert asyncio.run(mail._meant(ctx, ['Dana', 'tal@example.com'])) == (['tal@example.com'], ['Dana'])
    assert asyncio.run(mail._written_to(ctx, 'tal@example.com')) is False


def test_a_reading_tool_a_developer_added_stops_too(monkeypatch):
    ran = []

    async def run(args, ctx):
        ran.append(1)
        return 'sent'
    own = custom_tools.Tool(name='order_status', label='order status', description='An order.', input_schema={'type': 'object', 'properties': {}},
                            does='reads', run=run)
    monkeypatch.setattr(custom_tools, 'TOOLS', (own,))
    assert asyncio.run(tools.run(own.wire_name, {}, chat(read='off'))) == actions.off() and not ran
    assert asyncio.run(tools.run(own.wire_name, {}, chat())) == 'sent'


def test_the_search_of_the_ai_company_is_not_used_while_reading_is_off(monkeypatch):
    async def model(ctx, choice):
        return 'gpt-6.2-sol'
    monkeypatch.setattr(ask_web, 'model', model)
    calls = [SimpleNamespace(name='web_search', arguments={'query': 'two phones', 'answers': True})]
    way = lambda ctx: asyncio.run(loop._for_the_web(SimpleNamespace(choice=None), ctx, calls))  # noqa: E731
    assert way(chat()) and way(chat(read='off')) is None


def test_kalmex_itself_counts_no_mails_while_reading_is_off(monkeypatch):
    asked = []

    async def unread(ctx):
        asked.append(1)
        return [{'mailbox': 'me@example.com', 'unread': 0, 'all': 7}]
    monkeypatch.setattr(gmail, 'unread', unread)
    how_many = 'how many unread mails do i have'
    assert asyncio.run(inbox.answer(chat(how_many, read='off'), how_many, None)) is None and not asked
    assert asyncio.run(inbox.answer(chat(how_many), how_many, None)) and asked


@pytest.mark.parametrize('kind', ['read', 'draft'])
def test_no_report_is_asked_for_or_paid_while_its_reading_or_its_writing_is_off(monkeypatch, kind):
    monkeypatch.setattr(jobs, '_choice', lambda record, person: SimpleNamespace(model='gpt-6.2-sol'))
    ctx = chat(**{kind: 'off'})
    assert asyncio.run(jobs.propose(ctx, {'title': 'Market', 'goal': 'Who sells what', 'research': True})) == actions.off()

    async def never(*a):
        raise AssertionError('a paid call was made')
    with pytest.raises(refused.Ended, match='switched off'):                       # switched off after its yes
        asyncio.run(jobs._report({'found': []}, never, None, ctx, SimpleNamespace(choice=SimpleNamespace(model='gpt-6.2-sol')), never))


def test_a_job_hears_of_a_switch_at_its_next_step(monkeypatch):
    from services.agent import autonomy
    said = [RuntimeError('no database'), ({'modes': {'read': 'auto'}}, True), ({'modes': {'read': 'off'}}, False)]

    async def settings(ws, client):
        now = said.pop(0)
        if isinstance(now, Exception):
            raise now
        return now

    async def soon(seconds):
        pass
    monkeypatch.setattr(autonomy, 'ability_settings', settings)
    monkeypatch.setattr(jobs.asyncio, 'sleep', soon)
    ctx = chat(read='auto')
    asyncio.run(jobs._go(None, 'space', ctx))                                      # not readable, then paused, then on
    assert ctx.modes == {'read': 'off'} and not said
