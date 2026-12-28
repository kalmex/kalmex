"""A message sent while an answer is made gets its own answer, and only that one (owner's test, 27 Dec 2026)."""
import asyncio
from types import SimpleNamespace

from services.mind import talk


def writer(*, drawing=None, notes=(), thinks='openai', rows=()):
    ctx = SimpleNamespace(drawing=drawing, notes=list(notes), thinks_with=thinks, seq=1, running={}, person_id='p', conversation_id='c')
    record = SimpleNamespace(chat_rows=lambda after_seq: list(rows))
    return SimpleNamespace(ctx=ctx, record=record, shown='', newer=True, rid='r', person='p', stopping=False, committing=False,
                           belongs=lambda other: True)


LATER = [{'seq': 2, 'author_id': 'p', 'origin': 'person', 'message': 'wow'}]
PICTURE = {'key': 'picture', 'id': '1'}


def step(it):
    return asyncio.run(talk.Writer._step(it, None))


def test_a_picture_that_is_made_does_not_answer_the_next_message():
    assert step(writer(notes=[PICTURE], rows=LATER)) is None
    assert step(writer(thinks='local', rows=LATER)) is None
    assert 'wow' in step(writer(rows=LATER)).text                 # work that goes on can still take a correction


def test_the_next_message_knows_that_a_picture_is_on_its_way(monkeypatch):
    rows = [{'id': 'r', 'state': 'received', 'seq': 1, 'message': 'a pic of a humanoid'}]
    ctx = SimpleNamespace(seq=2, running={}, person_id='p', conversation_id='c')
    monkeypatch.setattr(talk, '_WRITING', {'r': writer(drawing={'width': 1024})})
    assert 'picture is being made' in talk.running(ctx, rows)[0]['now']
    monkeypatch.setattr(talk, '_WRITING', {'r': writer()})
    assert 'being written' in talk.running(ctx, rows)[0]['now']
