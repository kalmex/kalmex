"""A new calendar block whose answer from Google was lost: added, not added, or not known - never a guess (connectors/calendar.py)."""
import asyncio
from types import SimpleNamespace

import httpx
import pytest

from services.agent.connectors import ToolFailed
from services.connectors import calendar, store, use

CONTENT = {'title': 'Visit', 'start': '2027-01-04 10:00', 'end': '2027-01-04 11:00'}


@pytest.fixture
def google(monkeypatch):
    """Google's calendar as it answers: one word for the new block, one for the look at it."""
    said = SimpleNamespace(post=None, get=None, asked=[])
    row = {'id': 'c1', 'services': ['calendar'], 'account_name': 'a@x.example'}

    async def one(ctx, name=''):
        return row

    async def opened(self):
        self.token = 't'
        return self

    def answer(request):
        said.asked.append(request.method)
        word = said.post if request.method == 'POST' else said.get
        if isinstance(word, Exception):
            raise word
        if word == 200:
            eid = calendar.event_id('w', 'k')
            return httpx.Response(200, json={'id': eid, 'summary': 'Visit', 'start': {'dateTime': '2027-01-04T10:00:00Z'}, 'end': {'dateTime': '2027-01-04T11:00:00Z'}})
        return httpx.Response(word, json={'error': {'message': 'x'}})
    client = httpx.AsyncClient
    monkeypatch.setattr(calendar, '_calendar', one)
    monkeypatch.setattr(calendar.tools.GoogleRequest, 'open', opened)
    monkeypatch.setattr(calendar.httpx, 'AsyncClient', lambda **k: client(transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(store, 'called', lambda r: r['account_name'])
    monkeypatch.setattr(use, 'worked', lambda *a: None)

    def unreachable(*a):
        raise ToolFailed('Google could not be reached.')
    monkeypatch.setattr(use, 'unreachable', unreachable)
    return said


def add():
    return asyncio.run(calendar.add_event(SimpleNamespace(workspace_id='w', person_id='p', timezone='UTC'), CONTENT, 'k'))


LOST = [httpx.ReadTimeout('x'), httpx.RemoteProtocolError('x'), 500, 503]


@pytest.mark.parametrize('lost', LOST)
def test_a_block_that_arrived_is_told_as_added(google, lost):
    google.post, google.get = lost, 200
    assert add()['status'] == 'created' and google.asked == ['POST', 'GET']


@pytest.mark.parametrize('lost', LOST)
def test_a_block_that_is_not_there_was_not_added(google, lost):
    google.post, google.get = lost, 404
    with pytest.raises(ToolFailed, match='not in the calendar'):
        add()


@pytest.mark.parametrize('lost', LOST)
@pytest.mark.parametrize('look', [httpx.ReadTimeout('x'), 503, 403])
def test_what_nobody_knows_is_neither(google, lost, look):
    google.post, google.get = lost, look
    with pytest.raises(calendar.NoAnswer):
        add()


@pytest.mark.parametrize('never', [httpx.ConnectError('x'), httpx.ConnectTimeout('x'), 400, 403])
def test_a_clear_no_and_a_line_that_never_stood_are_plain_failures(google, never):
    google.post, google.get = never, 200
    with pytest.raises(ToolFailed):
        add()
    assert google.asked == ['POST']


def test_the_card_calls_it_not_known(google):
    """What is no ToolFailed reaches the card as unsure (mind/actions._run)."""
    assert not issubclass(calendar.NoAnswer, (ToolFailed, httpx.HTTPError))
