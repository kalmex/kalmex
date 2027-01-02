"""A repeated preference, a replacement and a forget must leave one consistent store."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from db.tests.test_mind_db import a_new_minute, chat, decide, say, sql, state, world  # noqa: F401


def active(w):
    return sql(w, "select id::text, value from kalmex_stated_facts where user_id=%s and status='active'", w['ws'])


@pytest.mark.parametrize('same_chat', [True, False])
def test_repeat_change_and_forget(world, same_chat):
    w, cid = world, chat(world)
    fact = {'about': 'Delivery', 'value': 'Five days', 'kind': 'business', 'quote': 'Delivery takes five days'}
    say(w, cid, fact['quote'], [('remember', fact)], 'Saved.')
    saved = active(w)
    assert len(saved) == 1 and saved[0][1] == fact['value']
    other = cid if same_chat else chat(w)
    say(w, other, fact['quote'], [('remember', fact)], 'Already saved.')
    assert active(w) == saved
    changed = dict(fact, value='Two days', quote='Delivery takes two days', change='correction', replaces=saved[0][0].replace('-', '')[:8])
    say(w, other, changed['quote'], [('remember', changed)], 'Updated.')
    current = active(w)
    assert len(current) == 1 and current[0][1] == changed['value']
    ref = current[0][0].replace('-', '')[:8]
    say(w, other, 'Forget delivery time', [('forget', {'ids': [ref]})], 'Please confirm.')
    card = next(a for a in state(w, other)['actions'].values() if a['tool'] == 'forget')
    say(w, other, 'yes', 'Waiting for approval.')
    assert active(w) == current
    separate = {'about': 'Warehouse', 'value': 'Haifa', 'kind': 'business', 'quote': 'Warehouse is in Haifa'}
    say(w, chat(w), separate['quote'], [('remember', separate)], 'Saved.')
    assert len(active(w)) == 2
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: decide(w, card['action_id'], 'approve'), range(2)))
    assert all(r.status_code == 200 for r in results)
    assert state(w, other)['actions'][card['action_id']]['state'] == 'done'
    remaining, = active(w)
    assert remaining[1] == separate['value']
    say(w, other, 'Forget warehouse', [('forget', {'ids': [remaining[0].replace('-', '')[:8]]})], 'Confirm.')
    pending = next(a for a in state(w, other)['actions'].values() if a['action_id'] != card['action_id'])
    assert decide(w, pending['action_id'], 'approve').json()['state'] == 'done'
    assert not active(w)


def test_a_pending_forget_cannot_remove_a_new_preference(world):
    w, cid = world, chat(world)
    first = {'about': 'Reply length', 'value': 'Three sentences', 'kind': 'answer_length',
             'quote': 'Three sentences per answer'}
    say(w, cid, first['quote'], [('remember', first)], 'Saved.')
    old, = active(w)
    ref = old[0].replace('-', '')[:8]
    say(w, cid, 'Forget my preference', [('forget', {'ids': [ref]})], 'Please confirm.')
    card = next(a for a in state(w, cid)['actions'].values() if a['tool'] == 'forget')
    changed = dict(first, about='Word limit', value='50 words', quote='Limit answers to 50 words', change='correction', replaces=ref)
    say(w, chat(w), changed['quote'], [('remember', changed)], 'Updated.')
    current, = active(w)
    assert current[0] != old[0] and current[1] == changed['value']
    got = decide(w, card['action_id'], 'approve').json()
    assert got['state'] == 'failed' and 'nothing was forgotten' in got['result']['text']      # it says so, and never tells it as forgotten
    assert active(w) == [current]
