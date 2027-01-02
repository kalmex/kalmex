"""A key added in the middle of a chat counts for the next message."""
import asyncio
from types import SimpleNamespace

from services.brain import abilities
from services.mind import can, words


def line(monkeypatch, *, draws, searches, mail, google=False, modes=None):
    async def draw(ctx):
        return draws

    async def build(workspace, person):
        return [{'key': 'read_email', 'status': 'yes' if mail else 'needs_connection'}, {'key': 'calendar_read', 'status': 'needs_connection'}]
    monkeypatch.setattr(can, '_draws', draw)
    monkeypatch.setattr(can, '_searches', lambda: searches)
    monkeypatch.setattr(abilities, 'build', build)
    monkeypatch.setattr(can, 'google_alone', lambda workspace: google)
    return asyncio.run(can.now_line(SimpleNamespace(workspace_id='w', person_id='p', modes=modes or {})))


def test_what_works_now_is_said_with_its_tool(monkeypatch):
    got = line(monkeypatch, draws=True, searches=False, mail=False)
    assert 'Works: pictures (create_picture).' in got and 'Not set up: web search, reading and sending mails (write_draft' in got
    assert 'search_mail' in line(monkeypatch, draws=False, searches=False, mail=True)
    assert 'Works' not in line(monkeypatch, draws=False, searches=False, mail=False)


def test_what_is_switched_off_is_no_missing_account(monkeypatch):
    got = line(monkeypatch, draws=True, searches=True, mail=True, modes={'read': 'off'})
    assert 'Works: pictures (create_picture).' in got and 'Not set up' not in got
    assert 'Switched off in What Kalmex may do: web search, mails, the calendar.' in got
    got = line(monkeypatch, draws=True, searches=True, mail=False, modes={'draft': 'off'})
    assert 'Switched off in What Kalmex may do: pictures.' in got and 'write_draft' not in got


def test_an_earlier_refusal_is_found_in_the_kept_reads():
    kept = {'r': {'mind': [{'calls': [{'name': 'create_picture', 'result': words('picture.no_key')}]}]}}
    assert can.refused_before(kept) and not can.refused_before({'r': {'mind': [{'calls': []}]}}) and not can.refused_before({})


def test_with_only_a_google_key_the_reason_is_told(monkeypatch):
    got = line(monkeypatch, draws=True, searches=False, mail=False, google=True)
    assert words('search.google') in got and 'OpenAI or Anthropic' in got
    assert 'terms' not in line(monkeypatch, draws=True, searches=False, mail=False)
    assert 'terms' not in line(monkeypatch, draws=True, searches=True, mail=False, google=True)


def test_why_google_does_not_search_is_answered_by_kalmex():
    for asked in ('google cant serach?', "why can't Google search?", 'can google search the web'):
        assert can.asks_google_search(asked), asked
    for other in ('open google', 'search for a similar car', 'my google calendar today'):
        assert not can.asks_google_search(other), other
    assert "Google's terms force" in words('search.google.why') and "can't" not in words('search.google.why')
