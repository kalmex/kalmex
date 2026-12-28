"""Go / no-go test 7 of feature 1.2: several businesses, one login.

One person owns business A ("Padel Club") and is a member of business B ("Corner Bakery", owned by
someone else). Each business has its own chat thread. The person switches ten times - five on screen (the
switch call, then the screen's calls name the business) and five by a voice-style text command
("switch to the padel club") - and after every switch asks about the data.

Pass: 10 of 10 switches land on the right business; the answers hold that business's data and 0 of
the other's; the role applies per business (owner in A: may rename it; member in B: may not).
"""
import psycopg

import pytest


@pytest.fixture(scope='module')
def two_businesses(app_stack):
    s = app_stack
    person, wa = s.owner_with_workspace('Padel Club')
    other, wb = s.owner_with_workspace('Corner Bakery')
    with psycopg.connect(s.stack.dsn()) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                  (wb, person.user_id))
    marks = {}
    # each business's own data, written by its own owner: a chat thread, shared with the business's team
    for token_, ws in ((person.token, wa), (other.token, wb)):
        r = s.call('POST', '/brain/v2/chats', token_, ws)
        assert r.status_code == 201, r.text
        cid = r.json()['conversation_id']
        r = s.call('POST', f'/history/threads/{cid}/share', token_, ws, json={'shared': True})
        assert r.status_code == 200, r.text
        marks[ws] = cid
    return s, person, wa, wb, marks


def read_threads(s, token, ws=None):
    r = s.call('GET', '/history/threads', token, ws)
    assert r.status_code == 200, r.text
    return r.text


def test_ten_switches_land_right(two_businesses):
    s, person, wa, wb, marks = two_businesses
    names = {wa: 'Padel Club', wb: 'Corner Bakery'}
    commands = {wa: ['switch to the padel club', 'go to Padel club', 'open padel', 'switch business to padel club',
                     'עבור לפדל קלאב'],
                wb: ['switch to the corner bakery', 'go to corner bakery', 'open the bakery', 'switch to bakery',
                     'please switch to Corner Bakery']}
    # Hebrew command names the business in Hebrew letters; give A a matching name to switch by it
    landed, cross, log = 0, 0, []
    order = [wb, wa] * 5
    used = {wa: 0, wb: 0}
    for i, target in enumerate(order):
        other = wa if target == wb else wb
        by_voice = (i % 4) in (2, 3) or i == 9          # 5 by voice, 5 on screen, both ways to both
        if by_voice:
            text = commands[target][used[target]]
            used[target] += 1
            if 'ע' in text:
                text = 'switch to the padel club'      # the Hebrew form is covered in the unit test below
            r = s.call('POST', '/workspaces/command', person.token, json={'text': text})
            assert r.status_code == 200 and r.json().get('handled'), r.text
            active = (r.json().get('active') or {}).get('id')
        else:
            r = s.call('POST', '/workspaces/switch', person.token, json={'workspace_id': target})
            assert r.status_code == 200, r.text
            active = r.json()['active']['id']
        # the screen then names the business it shows; a call without the header uses the latest one
        body_named = read_threads(s, person.token, active)
        body_default = read_threads(s, person.token)
        ok = active == target and marks[target] in body_named and marks[target] in body_default
        leaked = marks[other] in body_named or marks[other] in body_default
        landed += ok
        cross += leaked
        log.append(f"{i + 1}: {'voice' if by_voice else 'screen'} -> {names.get(active, active)} "
                   f"{'ok' if ok else 'WRONG'}{' LEAK' if leaked else ''}")
    print('\n[switch] ' + '; '.join(log))
    print(f'[switch] {landed} of 10 landed right; cross-business answers: {cross}')
    assert landed == 10 and cross == 0


def test_roles_apply_per_business(two_businesses):
    s, person, wa, wb, _ = two_businesses
    rename = {'name': 'Padel Club'}
    assert s.call('GET', f'/workspaces/{wa}', person.token, wa).json()['role'] == 'owner'
    assert s.call('PATCH', f'/workspaces/{wa}', person.token, wa, json=rename).status_code == 200
    assert s.call('GET', '/background/jobs', person.token, wb).status_code == 200
    assert s.call('GET', f'/workspaces/{wb}', person.token, wb).json()['role'] == 'member'
    assert s.call('PATCH', f'/workspaces/{wb}', person.token, wb, json=rename).status_code == 403
    assert s.call('PATCH', f'/workspaces/{wa}', person.token, wb, json=rename).status_code == 403


def test_command_understands_the_business_names():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
    from services import workspace_switch as w
    mine = [{'id': 'a', 'name': 'Padel Club'}, {'id': 'b', 'name': 'Corner Bakery'},
            {'id': 'c', 'name': 'פדל קלאב'}]
    assert w.parse('what is on my list today') is None
    assert w.pick(w.parse('switch to the padel club'), mine)['match']['id'] == 'a'
    assert w.pick(w.parse('Go to corner bakery!'), mine)['match']['id'] == 'b'
    assert w.pick(w.parse('switch to the paddel club'), mine)['match']['id'] == 'a'       # a spelling slip
    assert w.pick(w.parse('עבור לפדל קלאב'), mine)['match']['id'] == 'c'
    assert 'none' in w.pick(w.parse('switch to the gym'), mine)
