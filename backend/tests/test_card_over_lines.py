"""Run from the worktree's backend folder. A card number that a reply breaks over lines must never be readable whole."""
import asyncio
import re

from services.agent.fields import checked_release
from services.agent.evidence import ladder

CARD = '4111 1111 1111 1111'


def shown(text, business):
    async def go():
        r = checked_release(None, ladder.Scope(question='what is on the card', sources=(f'card {CARD}',), business=business), None)
        await r.piece(text)
        await r.close()
        return r.said
    return asyncio.run(go())


def digits(text):
    return re.sub(r'\D', '', text)


def test_last_group_on_its_own_line():
    assert digits(shown('The card is 4111 1111 1111\n1111', False)) != digits(CARD)


def test_groups_as_a_list():
    assert digits(shown('The card number:\n- 4111\n- 1111\n- 1111\n- 1111', False)) != digits(CARD)
