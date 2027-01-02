"""What is new: the page that sees a newer version and the chat say the same."""
import json
from pathlib import Path

from services.mind import can, tools

ROOT = Path(__file__).parents[2]


def test_the_page_and_the_chat_hold_the_same_news():
    assert json.loads((ROOT / 'frontend' / 'news.json').read_text(encoding='utf-8')) == can.NEWS


def test_the_news_are_short_and_the_newest_stand_first():
    days = [entry['on'] for entry in can.NEWS]
    assert days == sorted(days, reverse=True) and len(set(days)) == len(days)
    for entry in can.NEWS:
        assert 1 <= len(entry['new']) <= 5
        assert all(len(line) <= 90 and not line.endswith('.') for line in entry['new'])


def test_the_help_tool_is_the_one_for_what_is_new():
    assert 'what is new' in tools.TOOLS['kalmex_help'][0].description


def ask_today(monkeypatch, day, state, *, question='what is new?', told=0, args=None):
    import asyncio
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from services import preferences
    from services.brain import abilities
    from services.mind import jobs

    async def build(workspace, person):
        if state is None:
            raise RuntimeError('away')
        return [{'key': key, 'status': status} for key, status in state.items()]

    async def none(ctx):
        return []
    kept = {'day': told}
    monkeypatch.setattr(preferences, 'layout', lambda person, name: dict(kept))
    monkeypatch.setattr(preferences, 'save', lambda person, layouts: kept.update(layouts['news_told']))
    monkeypatch.setattr(abilities, 'build', build)
    monkeypatch.setattr(jobs, 'of_person', none)
    monkeypatch.setattr(tools, '_tasks', lambda ctx: [])
    monkeypatch.setattr(tools, '_waiting', lambda ctx: [])
    ctx = SimpleNamespace(now=datetime.fromisoformat(day).replace(tzinfo=timezone.utc), workspace_id='w', person_id='p', question=question)
    return asyncio.run(tools.today(args or {}, ctx)), kept


NEWEST = can.NEWS[0]['on']
CONNECTED = {'read_email': 'yes', 'calendar_read': 'yes'}


def test_the_day_never_calls_an_inbox_empty_that_nobody_connected(monkeypatch):
    got, _ = ask_today(monkeypatch, NEWEST, {'read_email': 'needs_connection', 'calendar_read': 'yes'}, question='my day?')
    assert got['mails'].startswith('No mailbox is connected') and 'get_calendar' in got['calendar']
    got, _ = ask_today(monkeypatch, NEWEST, None)                      # not known is never said as empty
    assert 'search_mail' in got['mails'] and got['due_today'] == []


def test_the_news_are_told_once_and_then_the_business_comes(monkeypatch):
    got, kept = ask_today(monkeypatch, NEWEST, CONNECTED)
    assert got['new_in_kalmex'] == can.NEWS[0]['new'] and kept['day'] == int(NEWEST.replace('-', ''))
    again, _ = ask_today(monkeypatch, NEWEST, CONNECTED, told=kept['day'])
    assert 'new_in_kalmex' not in again and 'belongs to the answer' in again['mails']


def test_only_a_question_for_news_gets_them(monkeypatch):
    got, kept = ask_today(monkeypatch, NEWEST, CONNECTED, question='what waits for me today?')
    assert 'new_in_kalmex' not in got and not kept['day']
    got, _ = ask_today(monkeypatch, NEWEST, CONNECTED, question='was gibt es Neues?', args={'whats_new': True})
    assert got['new_in_kalmex']
    for asked in ('What\u2019s new?', 'whats new', 'anything new today', 'waht is new?'):
        assert tools.asks_news(asked) == 'day'
    for asked in ('waht is new after the updat?', 'what changed in the new version', 'what is new in Kalmex?'):
        assert tools.asks_news(asked) == 'itself'
    assert not tools.asks_news('add a new task') and not tools.asks_news('')


def test_asked_about_the_update_the_news_are_told_again(monkeypatch):
    told = int(NEWEST.replace('-', ''))
    assert ask_today(monkeypatch, NEWEST, CONNECTED, question='what is new after the update?', told=told)[0]['new_in_kalmex']


def test_only_close_settings_closes_a_window():
    from services.mind import places
    assert places.closes('close settings')['place'] == 'settings' and places.closes('Please close the window.') == {}
    assert places.closes('close it') is None and places.closes('close the task week') is None
    assert places.closes('clsoe') == {} == places.closes('close') and places.closes('close settigns')['place'] == 'settings'
    assert places.closes('close the deal') is None and places.closes('closed') is None
    assert places.closes('close settings and open my tasks') is None and places.closes('open settings') is None


def test_old_news_are_no_news(monkeypatch):
    assert 'new_in_kalmex' not in ask_today(monkeypatch, '2027-03-01', {})[0]
