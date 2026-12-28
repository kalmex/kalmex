"""S18.376 part A at the routes: the person-visible result of each hard case of the upload road."""
from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from starlette.exceptions import HTTPException as StarletteHTTPException

from tests.pictures_fakes import FakeDb, jpeg, png

BUSINESS = 'ws-1'


@pytest.fixture
def api(monkeypatch):
    from routers import brain_v2
    from services import chat_pictures
    from services.refusals import refusal_response, refusal_validation
    db = FakeDb()
    app = FastAPI()
    app.include_router(brain_v2.router)
    app.add_exception_handler(StarletteHTTPException, refusal_response)
    app.add_exception_handler(RequestValidationError, refusal_validation)
    app.dependency_overrides[brain_v2.flow_on] = lambda: BUSINESS
    app.dependency_overrides[brain_v2._author_only] = lambda: None
    monkeypatch.setattr(brain_v2, '_readable', lambda user, cid: True)
    monkeypatch.setattr(brain_v2, '_require_author', lambda user, cid: None)
    monkeypatch.setattr(brain_v2, 'get_supabase', lambda: db)
    started = []
    monkeypatch.setattr(chat_pictures, 'start_reads', lambda *a: started.append(a))
    return TestClient(app), db, started


def url(cid, tail=''):
    return f'/brain/v2/chats/{cid}/pictures{tail}'


def test_a_picture_is_stored_and_its_reads_start(api):
    client, db, started = api
    cid = str(uuid.uuid4())
    r = client.post(url(cid) + '?name=lunch.jpg', content=jpeg((3000, 2000)), headers={'content-type': 'image/jpeg'})
    assert r.status_code == 201 and r.json()['name'] == 'lunch.jpg' and len(started) == 1
    assert client.get(url(cid)).json()[0]['id'] == r.json()['id']
    got = client.get(url(cid, '/' + r.json()['id']))
    assert got.status_code == 200 and got.headers['content-type'] == 'image/jpeg'
    assert got.headers['x-content-type-options'] == 'nosniff'


def test_a_renamed_non_picture_is_a_picture_type_refusal(api):
    client, _, started = api
    r = client.post(url(uuid.uuid4()) + '?name=cat.png', content=b'%PDF-1.4 not a picture', headers={'content-type': 'image/png'})
    assert r.status_code == 400 and r.json().get('code') == 'picture_type' and started == []


def test_a_30_mb_picture_is_refused_with_its_code_before_it_is_kept(api):
    client, db, _ = api
    r = client.post(url(uuid.uuid4()) + '?name=big.jpg', content=b'\xff\xd8' + b'0' * (30 * 1024 * 1024),
                    headers={'content-type': 'image/jpeg'})
    assert r.status_code == 413 and r.json().get('code') == 'picture_too_large' and not db.files


def test_the_picture_of_another_chat_is_not_found_by_its_id(api):
    client, _, _ = api
    mine, other = str(uuid.uuid4()), str(uuid.uuid4())
    pid = client.post(url(mine) + '?name=a.png', content=png(), headers={'content-type': 'image/png'}).json()['id']
    assert client.get(url(other, '/' + pid)).status_code == 404
    assert client.delete(url(other, '/' + pid)).status_code == 404
    assert client.get(url(other)).json() == []


def test_an_unsent_upload_is_taken_out_and_gone(api):
    client, _, _ = api
    cid = str(uuid.uuid4())
    pid = client.post(url(cid) + '?name=a.png', content=png(), headers={'content-type': 'image/png'}).json()['id']
    assert client.delete(url(cid, '/' + pid)).status_code == 204
    assert client.get(url(cid, '/' + pid)).status_code == 404


def test_every_picture_route_is_for_the_chats_author_only_but_the_one_that_reads_what_an_answer_made(api, monkeypatch):
    from routers import brain_v2
    from services import chat_pictures
    from services.refusals import Refused
    found = [r for r in brain_v2.router.routes if '/pictures' in r.path]
    assert len(found) == 4
    assert {r.endpoint.__name__ for r in found if not any(d.call is brain_v2._author_only for d in r.dependant.dependencies)} == {'read_picture'}

    def reader(user, cid):
        raise Refused(403, 'role_required', '')
    monkeypatch.setattr(brain_v2, '_require_author', reader)
    client, db, _ = api
    cid = str(uuid.uuid4())
    attached = chat_pictures.add(db, BUSINESS, cid, 'mine.jpg', jpeg())['id']
    made = chat_pictures.keep_made(db, BUSINESS, cid, str(uuid.uuid4()), 'plan.png', png(), 'image/png')['id']
    assert (client.get(url(cid, '/' + attached)).status_code, client.get(url(cid, '/' + made)).status_code) == (403, 200)
    monkeypatch.setattr(brain_v2, '_readable', lambda user, cid: False)
    assert client.get(url(cid, '/' + made)).status_code == 404


def test_a_send_that_names_more_than_five_pictures_is_refused_by_its_shape():
    from routers import brain_v2
    with pytest.raises(Exception):
        brain_v2.NewRequest(id=uuid.uuid4(), message='hi', pictures=[uuid.uuid4() for _ in range(6)])
