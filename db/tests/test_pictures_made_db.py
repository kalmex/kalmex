"""A picture an answer made, on the real database, the real routes and the real ledger: the company is a stand-in on this
computer, the AI a script. Who may see it, what it costs, what is left when it is stopped, and what is gone with the chat."""
from __future__ import annotations

import time

import httpx
import psycopg
import pytest

from db.tests.test_mind_db import a_new_minute as a_new_minute, chat, say, sql, state  # noqa: PLC0414
from db.tests.test_mind_db import world as world  # noqa: PLC0414 - module-scoped fixture

BUCKET = 'kalmex-work-private'
WISH = 'create a pic of a plan'
DRAW = [('create_picture', {'description': 'A floor plan of a bakery', 'title': 'Bakery plan', 'shape': 'wide', 'quote': WISH})]


@pytest.fixture
def company(world, monkeypatch):
    from tests.picture_company import PictureCompany, in_place
    with PictureCompany('openai') as openai:
        in_place(monkeypatch, openai)
        r = world['api'].put('/workspace/connections', headers=world['h'], json={'values': {'OPENAI_API_KEY': 'sk-stand-in-of-the-tests-000000'}})
        assert r.status_code == 200, r.text
        yield openai


@pytest.fixture(scope='module')
def member(world):
    person = world['s'].sign_up()
    sql(world, "insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')", world['ws'], person.user_id)
    return person


def heads(w, person, ws=None):
    return {'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws or w['ws']}


def note_of(w, cid, rid):
    return next((n for n in state(w, cid)['requests'][rid]['answer']['notes'] if n['key'] == 'picture'), None)


def picture(w, cid, pid, headers=None):
    return w['api'].get(f'/brain/v2/chats/{cid}/pictures/{pid}', headers=headers or w['h'])


def share(w, cid, on=True):
    sql(w, f"update public.kalmex_chat_directory set shared_at = {'now()' if on else 'null'} where id = %s", cid)


def stored(w, method, path, person):
    s = w['s'].stack
    if method == 'DELETE':
        path, _, name = path.partition('/')
    return httpx.request(method, f'{s.url}/storage/v1/object/{path}', timeout=30, **({'json': {'prefixes': [name]}} if method == 'DELETE' else {}),
                         headers={'apikey': s.anon_key, **heads(w, person)})


def file_of(w, pid) -> str:
    (sha,), = sql(w, 'select sha256 from public.kalmex_conversation_sources where id = %s', pid)
    return f"{BUCKET}/sources/{w['ws']}/{sha}"


def test_a_wish_becomes_a_picture_in_the_answer_counted_in_usage_under_its_own_name(world, company):
    w, cid = world, chat(world)
    rid = say(w, cid, WISH, DRAW, 'Here is the plan.')
    answer, note = state(w, cid)['requests'][rid]['answer'], note_of(w, cid, rid)
    assert answer['text'] == 'Here is the plan.' and (note['width'], note['height'], note['name']) == (1536, 1024, 'Bakery plan.png')
    got = picture(w, cid, note['id'])
    assert got.status_code == 200 and got.content == company.made[0] and got.headers['content-type'] == 'image/png'
    (feature, provider, cost, basis, build), = sql(w, "select feature, provider, cost_usd, basis, build from public.kalmex_usage_ledger "
                                                      "where user_id = %s and model like 'gpt-image%%'", w['ws'])
    assert (feature, provider, basis, build) == ('picture', 'openai', 'measured', f'turn:{rid}') and float(cost) == pytest.approx((70 * 5 + 1132 * 30) / 1e6)
    assert any(f['feature'] == 'picture' for f in w['api'].get('/usage', headers=w['h']).json()['by_feature'])
    charge = w['api'].get(f'/brain/v2/requests/{rid}/charge', headers=w['h']).json()
    assert any(m['model'].startswith('gpt-image') and m['cost_usd'] for m in charge['models'])


def test_the_next_message_knows_the_picture_and_nobody_is_said_to_have_attached_it(world, company):
    w, cid = world, chat(world)
    pid = note_of(w, cid, say(w, cid, WISH, DRAW, 'Here it is.'))['id']
    say(w, cid, 'make it blue', [('create_picture', {'description': 'The same plan in blue', 'title': 'Blue plan', 'quote': 'make it blue', 'start_from': [pid]})], 'Blue now.')
    from services.ai.sealed import open_text
    asked = [open_text(p.text) for m in w['ai'].asked[-2].messages for p in m.parts if hasattr(p, 'text')]
    assert any('Pictures made in this chat' in t and pid in t for t in asked) and not any(t.startswith('Attached') for t in asked)
    assert company.asked[1]['path'] == '/v1/images/edits' and company.asked[1]['body']['size'] == '1536x1024'
    listed = w['api'].get(f'/brain/v2/chats/{cid}/pictures', headers=w['h']).json()
    assert [p['request_ids'] for p in listed] == [[], []] and all(p['made_in'] for p in listed)


def test_a_colleague_sees_it_only_while_the_chat_is_shared_and_never_what_was_attached(world, company, member):
    from tests.pictures_fakes import png
    w, cid = world, chat(world)
    made = note_of(w, cid, say(w, cid, WISH, DRAW, 'Here it is.'))['id']
    mine = w['api'].post(f'/brain/v2/chats/{cid}/pictures?name=mine.png', headers={**w['h'], 'content-type': 'image/png'}, content=png()).json()['id']
    colleague, path = heads(w, member), file_of(w, made)
    assert picture(w, cid, made, colleague).status_code == 404 and stored(w, 'GET', path, member).status_code >= 400
    share(w, cid)
    got = picture(w, cid, made, colleague)
    assert got.status_code == 200 and got.content == company.made[-1] and stored(w, 'GET', path, member).status_code == 200
    assert picture(w, cid, mine, colleague).status_code in (403, 404) and stored(w, 'GET', file_of(w, mine), member).status_code >= 400
    # seeing is all they may do
    assert stored(w, 'DELETE', path, member).json() == [] and picture(w, cid, made).status_code == 200
    assert w['api'].delete(f'/brain/v2/chats/{cid}/pictures/{made}', headers=colleague).status_code in (403, 404)
    assert w['api'].delete(f'/brain/v2/chats/{cid}/pictures/{made}', headers=w['h']).status_code == 404, 'a picture of an answer stays with it'
    share(w, cid, False)
    assert picture(w, cid, made, colleague).status_code == 404 and stored(w, 'GET', path, member).status_code >= 400


def test_another_business_reaches_nothing_of_it(world, company):
    w, cid = world, chat(world)
    made = note_of(w, cid, say(w, cid, WISH, DRAW, 'Here it is.'))['id']
    share(w, cid)
    stranger, theirs = w['s'].owner_with_workspace('Elsewhere')
    for ws in (theirs, w['ws']):
        assert picture(w, cid, made, heads(w, stranger, ws)).status_code in (403, 404)
        assert stored({**w, 'ws': ws}, 'GET', file_of(w, made), stranger).status_code >= 400


def test_it_is_gone_with_the_chat_row_and_file(world, company):
    from services import chat_memory
    from services.supabase_client import service_scope
    w, cid = world, chat(world)
    made = note_of(w, cid, say(w, cid, WISH, DRAW, 'Here it is.'))['id']
    path = file_of(w, made).partition('/')[2]
    assert sql(w, 'select 1 from storage.objects where name = %s', path)
    assert w['api'].delete(f'/chats/{cid}', headers=w['h']).status_code == 200 and picture(w, cid, made).status_code == 404
    assert w['api'].delete(f'/chats/{cid}/erase', headers=w['h']).status_code == 200
    assert not sql(w, 'select 1 from public.kalmex_conversation_sources where id = %s', made)
    with service_scope('job:chat_memory'):
        chat_memory.cleanup_blobs(user_id=w['ws'])
    assert not sql(w, 'select 1 from storage.objects where name = %s', path)


def test_one_that_is_stopped_says_it_may_still_be_charged_and_counts_it(world, company):
    w, cid = world, chat(world)
    company.next('slow')
    rid = say(w, cid, WISH, DRAW, wait=False)
    for _ in range(200):
        if company.asked:
            break
        time.sleep(.1)
    assert w['api'].post(f'/brain/v2/chats/{cid}/requests/{rid}/stop', headers=w['h']).status_code == 200
    for _ in range(100):
        if (request := state(w, cid)['requests'][rid])['state'] != 'received':
            break
        time.sleep(.1)
    assert request['answer']['text'] == 'Stopped. OpenAI had begun to make the picture and may still charge for it.' and note_of(w, cid, rid) is None
    for _ in range(100):
        rows = sql(w, "select basis, cost_usd from public.kalmex_usage_ledger where build = %s and feature = 'picture'", f'turn:{rid}')
        if rows and rows[0][0]:
            break
        time.sleep(.1)
    (basis, cost), = rows
    assert basis == 'estimated' and 0.03 < float(cost) < 0.05
    w['ai'].lines.clear()


def test_a_picture_that_was_made_stands_whatever_broke_after_it(world, company):
    from services import ai
    w, cid = world, chat(world)
    broken = ai.BadRequestError('x', provider='anthropic')
    rid = say(w, cid, WISH, DRAW, broken, broken, broken)
    got = state(w, cid)['requests'][rid]
    assert got['state'] == 'answered' and got['answer']['text'] == 'Here it is.' and note_of(w, cid, rid)
    w['ai'].lines.clear()


def test_the_screen_hears_its_shape_first_and_then_the_picture(world, company):
    """Over the chat's own stream, as the page reads it."""
    import json
    w, cid = world, chat(world)
    company.next('slow')                                    # until the page has heard the shape: a page that opens later gets the picture at once
    say(w, cid, WISH, DRAW, 'Here it is.', wait=False)
    drawn = []
    with w['api'].stream('GET', f'/brain/v2/chats/{cid}/stream', headers=w['h'], params={'after': 0}) as s:
        for line in s.iter_lines():
            frame = json.loads(line[5:]) if line.startswith('data:') else {}
            if frame.get('type') == 'doing':
                drawn.append(frame.get('picture'))
                if frame.get('picture'):
                    company.release.set()
            if frame.get('type') == 'answer.committed':
                break
    drawn = [d for d in drawn if d]
    assert drawn[0] == {'width': 1536, 'height': 1024} and drawn[-1]['id'] and drawn[-1]['about'] == 'A floor plan of a bakery'
