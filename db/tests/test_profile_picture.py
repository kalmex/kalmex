"""Profile picture bucket: the real gate, caller-scoped PostgREST and membership cascades."""
import base64
import io

import httpx
import psycopg
import pytest
from PIL import Image

pytestmark = pytest.mark.isolation
PATH = '/profile/picture'
TABLE = 'kalmex_profile_pictures'


def sample(color='red'):
    out = io.BytesIO()
    photo = Image.new('RGB', (240, 130), color)
    exif = Image.Exif()
    exif[34853] = {1: 'N', 2: (32, 5, 7)}
    photo.save(out, format='JPEG', exif=exif)
    assert Image.open(io.BytesIO(out.getvalue())).getexif().get_ifd(34853)
    return out.getvalue()


def verify(reply):
    data = base64.b64decode(reply.json()['picture'].split(',')[1])
    pic = Image.open(io.BytesIO(data))
    assert not pic.getexif() and b'Exif' not in data, 'location metadata retained'
    assert pic.format == 'JPEG' and pic.size == (128, 128)
    assert 'no-store' in reply.headers['cache-control']
    return pic.getpixel((64, 64))


def test_picture_lifecycle(app_stack):
    s = app_stack
    person, ws = s.owner_with_workspace()
    other = s.new_workspace(person, 'Second workspace')

    def call(method, data=None, workspace=ws):
        return s.call(method, PATH, person.token, workspace, content=data)

    assert call('GET').json() == {'picture': None}
    assert call('PUT', b'not an image').status_code == 422
    assert call('PUT', sample() + bytes(2097152)).status_code == 413
    hidden = io.BytesIO()
    Image.new('RGBA', (200, 200), (255, 0, 0, 0)).save(hidden, 'PNG')
    assert verify(call('PUT', hidden.getvalue())) == (0, 0, 0)
    assert verify(call('PUT', sample()))[0] > 240
    assert verify(call('GET'))[0] > 240
    assert call('GET', workspace=other).json() == {'picture': None}
    assert call('PUT', b'broken').status_code == 422
    assert verify(call('GET'))[0] > 240
    assert verify(call('PUT', sample('blue')))[2] > 240
    assert verify(call('GET'))[2] > 240
    assert call('DELETE').json() == {'picture': None}
    assert call('GET').json() == {'picture': None}


def test_picture_read_write_isolation(app_stack):
    s = app_stack
    owner, ws = s.owner_with_workspace()
    stranger, outside = s.owner_with_workspace()
    colleague = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id,user_id,role) values (%s,%s,'member')",
                  (ws, colleague.user_id))
    assert s.call('PUT', PATH, owner.token, ws, content=sample()).status_code == 200
    url = s.stack.url + '/rest/v1/' + TABLE

    def direct(person, active, method='GET', **kw):
        return httpx.request(method, url, headers=s.headers(person.token, active, {
            'apikey': s.stack.anon_key, 'Prefer': 'return=representation'}), **kw)

    got = direct(colleague, ws).json()
    assert len(got) == 1 and got[0]['person_id'] == owner.user_id
    pixels = bytes.fromhex(got[0]['pixels'][2:])
    assert len(pixels) == 128 * 128 * 3
    assert pixels[:3] == pixels[-3:] == bytes(3)
    assert s.call('GET', PATH, colleague.token, ws).json() == {'picture': None}
    target = PATH + '?person_id=' + owner.user_id
    assert verify(s.call('GET', target, colleague.token, ws))[0] > 240
    assert s.call('GET', target, stranger.token, outside).json() == {'picture': None}
    assert s.call('GET', target, stranger.token, ws).status_code == 403
    assert s.call('GET', PATH).status_code == 401
    for method in ('GET', 'PUT', 'DELETE'):
        assert s.call(method, PATH, stranger.token, ws, content=sample()).status_code == 403
    for active in (None, ws, outside):
        assert direct(stranger, active).json() == []
    for who, active in ((stranger, outside), (colleague, ws)):
        assert direct(who, active, 'DELETE').json() == []
        assert direct(who, active, 'PATCH', json={'pixels': got[0]['pixels']}).json() == []
        assert direct(who, active, 'POST', json=got[0]).status_code == 403
    assert direct(owner, ws, 'PATCH', json={'pixels': r'\x00'}).status_code == 400
    assert verify(s.call('GET', PATH, owner.token, ws))[0] > 240
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        assert s.call('PUT', PATH, colleague.token, ws, content=sample()).status_code == 200
        c.execute('delete from auth.users where id=%s', (colleague.user_id,))
        assert c.execute('select count(*) from public.kalmex_profile_pictures where user_id=%s', (ws,)).fetchone()[0] == 1
        c.execute('delete from public.workspaces where id=%s', (ws,))
        assert c.execute('select count(*) from public.kalmex_profile_pictures where user_id=%s', (ws,)).fetchone()[0] == 0
