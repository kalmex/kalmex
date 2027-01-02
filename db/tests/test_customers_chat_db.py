"""The customers through the chat: the card, the job that asks for one, and what a job reads."""
from __future__ import annotations

import pytest

from db.tests.chat_record_helpers import db
from db.tests.test_mind_db import ask, chat, decide, say, state, world as world
from db.tests.test_mind_doors_db import job, of, until

pytestmark = pytest.mark.isolation


@pytest.fixture(autouse=True)
def nothing_left_to_say(world):
    """A test that stopped half way leaves no line of the scripted AI to the next one."""
    world['ai'].lines.clear()

FIELDS = 'created_by,id,name,company,phone,email,notes'


def rows(w) -> list[dict]:
    with db(w) as c:
        return c.execute(f'select {FIELDS} from public.kalmex_customers where user_id = %s order by created_at',
                         (w['ws'],)).fetchall()


def test_the_card_shows_every_word_that_is_saved(world):
    w, cid = world, chat(world)
    notes = 'Prefers e-mail. ' * 40 + 'Never call on Friday.'
    aid = ask(w, cid, say(w, cid, 'Hello'), 'save_customer', {'name': 'Tom Baker', 'phone': '050-1234567', 'notes': notes})['action_id']
    shown = [f['value'] for f in state(w, cid)['actions'][aid]['fields']]
    assert 'Tom Baker' in shown and notes in shown
    assert decide(w, aid, 'reject').json()['state'] == 'rejected'


def test_customer_job_approval_is_once_only_and_a_new_name_is_seen_before_the_yes(world):
    w = world
    contact = {'name': 'Test Bakery', 'email': 'orders@bakery.example'}

    def offer(fields, instead=None):
        before = rows(w)
        _, jid = job(w, [('save_customer', fields)], 'Finished.')
        until(lambda: of(w, jid, 'waiting'))
        aid, = of(w, jid, 'waiting')
        assert rows(w) == before
        with db(w) as c:
            card = c.execute("select payload -> 'shown' ->> 'instead' as instead from public.kalmex_chat_approvals where id = %s", (aid,)).fetchone()
        assert card['instead'] == instead
        for _ in range(2):
            assert decide(w, aid, 'approve').json()['state'] == 'done'
        until(lambda: of(w, jid, 'state') == 'done')
        only, = rows(w)
        return only

    saved = offer(contact)
    assert saved['email'] == contact['email'] and saved['name'] == contact['name']
    assert offer(contact) == saved
    key = str(saved['id'])
    updated = offer({'id': key, 'name': contact['name'], 'notes': 'Delivery on Monday'})
    assert updated == {**saved, 'notes': 'Delivery on Monday'}
    renamed = offer({'id': key, 'name': 'Another bakery'}, f"Name: {contact['name']}")      # the card says which customer it is about
    assert renamed == {**updated, 'name': 'Another bakery'}


def test_customer_job_lists_only_this_business(world):
    w = world
    _, other = w['s'].owner_with_workspace()
    with db(w) as c:
        for ws, name in ((other, 'Another business secret'), (w['ws'], 'First shop'), (w['ws'], 'Second shop')):
            c.execute('insert into public.kalmex_customers (user_id, name) values (%s, %s)', (ws, name))
    _, jid = job(w, [('find_customers', {'query': ''})], 'Finished.')
    until(lambda: of(w, jid, 'state') == 'done')
    result = str(of(w, jid, 'found')[0]['calls'][0]['result'])
    assert 'First shop' in result and 'Second shop' in result
    assert 'Another business secret' not in result
