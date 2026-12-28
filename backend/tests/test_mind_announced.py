"""Words the AI writes before a tool are right while it works and noise beside the answer (services/mind/loop.py announced)."""
import asyncio
from types import SimpleNamespace

import pytest

from services.brain import stream
from services.mind import loop, talk

SAYS = "I'll check your newest emails and list the five most recent."
FOUND = 'Your five newest emails are from Dana, Nora and three shops.'
HALF = 'Harbor Engineering designs parts and products.\nIt goes from a first sketch to the drawing for the shop floor.'


def thought(*said, last=''):
    return loop.Thought([{'say': say, 'calls': [{}]} for say in said], last)


@pytest.mark.parametrize('said, last, text', [
    ((SAYS,), FOUND, FOUND),
    ((SAYS, 'I will open the first one.'), FOUND, FOUND),                              # each look-up announced
    ((HALF,), FOUND, HALF + '\n\n' + FOUND),                                          # half an answer, then a look-up, then the rest
    ((SAYS, HALF), FOUND, HALF + '\n\n' + FOUND),
    (('word ' * 60,), FOUND, ('word ' * 60).strip() + '\n\n' + FOUND),               # too long to be only an announcement
    ((SAYS,), '', SAYS), ((HALF, SAYS), '', HALF + '\n\n' + SAYS), ((SAYS, HALF), '', HALF),       # nothing was said after it: it is all there is
    ((SAYS, ''), '  ', SAYS), ((), FOUND, FOUND), ((), '', ''),
])
def test_what_was_only_announced_goes_and_every_part_of_an_answer_stays(said, last, text):
    assert thought(*said, last=last).text == text


class Record:
    workspace_id, cid, client = 'space', 'chat', None


def writer(rid):
    got = talk.Writer(Record(), 'person', rid, 'What is new?', keys=None)
    got.ctx = SimpleNamespace(seq=0)
    return got


def frames_of(rounds, rid):
    """Every state of the words a screen is sent, while `rounds` of words come: a list for each round, None: the round starts again."""
    w, seen = writer(rid), []
    live = stream.live_start(rid, 'chat')

    def look():
        now = live.snapshot()
        if not seen or seen[-1] != (now[2], now[1]):
            seen.append((now[2], now[1]))
    try:
        steps = []
        for n, pieces in enumerate(rounds):
            for piece in pieces:
                if piece is None:
                    w._again()
                else:
                    w._words(piece)
                look()
            if n + 1 < len(rounds):
                steps.append({'say': ''.join(p for p in pieces if p).strip(), 'calls': []})
                asyncio.run(w._step(loop.Thought(steps)))
    finally:
        stream.live_end(rid)
    return w, seen


def test_the_first_words_of_the_answer_take_the_place_of_the_announcement_in_one_step():
    w, seen = frames_of([["I'll check ", 'your mail.'], ['\n\nYour newest', ' is from Dana.']], 'r1')
    assert seen == [((1, 1), "I'll check "), ((1, 1), "I'll check your mail."), ((1, 2), 'Your newest'), ((1, 2), 'Your newest is from Dana.')]
    assert w.shown == 'Your newest is from Dana.' and w.shown[w.before:] == w.shown


def test_half_an_answer_stays_on_the_screen_while_the_rest_comes():
    w, seen = frames_of([[HALF], ['\n\nNora asks for lunch.']], 'r2')
    assert {key for key, _ in seen} == {(1, 1)} and w.shown == HALF + '\n\nNora asks for lunch.'
    assert w.shown[w.before:].strip() == 'Nora asks for lunch.', 'a stopped answer keeps what this round wrote'


def test_the_last_key_of_a_request_is_never_passed():
    """The record takes three keys. With more announcements than that the last one stays until the answer is stored."""
    w, seen = frames_of([['One.'], ['\n\nTwo.'], ['\n\nThree.'], ['\n\nThe answer.']], 'r3')
    assert max(key for key, _ in seen) == (1, 3) and w.shown == 'Three.\n\nThe answer.'


def test_a_round_that_starts_again_brings_back_only_what_stood_before_it():
    w, seen = frames_of([["I'll check."], ['\n\nYour new', None, '\n\nYour newest is from Dana.']], 'r4')
    assert w.shown.endswith('Your newest is from Dana.') and 'Your new\n' not in w.shown


def test_a_screen_never_sees_an_empty_answer_between_the_two():
    """What a connection sends (stream.follow): the new words with their own key, and no drop before them."""
    from tests.memory_record import MemoryRecord
    rec = MemoryRecord(conversation_id='chat', author_id='person')
    rec.begin('5b0f0c56-3f0b-4d56-9a37-4b1f7f1f0a01', 'What is new?')
    rid, got = '5b0f0c56-3f0b-4d56-9a37-4b1f7f1f0a01', []

    async def go():
        w = writer(rid)
        w._words("I'll check.")
        async for frame in stream.follow(rec, 'chat', 0, window=0.6, poll_active=0.05, poll_idle=0.05, keepalive=10):
            if frame.get('type') in ('text', 'drop'):
                got.append((frame['type'], frame['attempt'], frame.get('at'), frame.get('text')))
                if len(got) == 1:
                    await w._step(thought("I'll check."))
                    w._words('\n\nDana wrote.')
            if frame.get('type') == 'again':
                break
    try:
        asyncio.run(asyncio.wait_for(go(), 10))
    finally:
        stream.live_end(rid)
    assert got == [('text', 1, 0, "I'll check."), ('text', 2, 0, 'Dana wrote.')]
