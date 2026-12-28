"""Region selection, current Work weather reads and an explicit owner Save."""
import psycopg

from db.tests.test_chat_history_isolation import as_person


CITY = {'name': 'Mumbai', 'country': 'IN', 'timezone': 'Asia/Kolkata', 'id': 1}
ADDRESS = {'city': 'Netanya', 'country': 'IL'}
PARIS = {'name': 'Paris', 'country': 'FR', 'timezone': 'Europe/Paris', 'id': 2}


def test_region_city_search_and_save_are_workspace_scoped(app_stack, monkeypatch):
    from services.agent import weather

    s = app_stack
    owner, ws = s.owner_with_workspace('Region first business')
    outsider, other = s.owner_with_workspace('Region other business')
    member = s.sign_up()

    async def search(query, country):
        assert (query, country) == ('Mum', 'IN')
        return [CITY]

    monkeypatch.setattr(weather, 'search_cities', search)
    own = s.call('PUT', '/workspace/settings', owner.token, ws, json={'region_city': CITY})
    assert own.status_code == 200, own.text
    with psycopg.connect(s.stack.dsn(), autocommit=True) as conn:
        conn.execute("insert into public.workspace_members(workspace_id,user_id,role) values(%s,%s,'member')",
                     (ws, member.user_id))

    path = '/workspace/settings/cities?country=IN&q=Mum'
    assert s.call('GET', path, owner.token, ws).json() == {'cities': [CITY]}
    assert s.call('GET', path, member.token, ws).status_code == 403
    assert s.call('GET', path, outsider.token, ws).status_code == 403
    assert s.call('PUT', '/workspace/settings', member.token, ws, json={'region_city': PARIS}).status_code == 403
    assert s.call('PUT', '/workspace/settings', outsider.token, ws, json={'region_city': PARIS}).status_code == 403
    forged = {**CITY, 'country': 'DE'}
    assert s.call('PUT', '/workspace/settings', owner.token, ws, json={'region_city': forged}).status_code == 422
    with psycopg.connect(s.stack.dsn()) as conn:
        as_person(conn, outsider, other)
        assert conn.execute('select region_city from public.workspace_settings where user_id=%s', (ws,)).fetchall() == []


def test_location_save_conflict_is_retryable(app_stack, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from services import workspace_settings

    s = app_stack
    owner, ws = s.owner_with_workspace('Region concurrent editors')
    url = '/workspace/settings'
    assert s.call('PUT', url, owner.token, ws, json={'country': 'IL', 'timezone': 'Asia/Jerusalem'}).status_code == 200
    stale = workspace_settings._read
    with monkeypatch.context() as patch:
        def lost_read(workspace_id):
            row = stale(workspace_id)
            return {**row, 'updated_at': '2026-01-01T00:00:00Z'} if row else row
        patch.setattr(workspace_settings, '_read', lost_read)
        conflict = s.call('PUT', url, owner.token, ws, json={'country': 'DE', 'timezone': 'Europe/Berlin'})
    assert conflict.status_code == 409, conflict.text
    assert s.call('GET', url, owner.token, ws).json()['settings']['country'] == 'IL'
    assert s.call('PUT', url, owner.token, ws, json={'country': 'DE', 'timezone': 'Europe/Berlin'}).status_code == 200
    assert s.call('PUT', url, owner.token, ws, json={'country': 'ZZ'}).status_code == 422

    places = [('IL', 'Asia/Jerusalem'), ('DE', 'Europe/Berlin')]

    def save(place):
        country, zone = place
        return s.call('PUT', url, owner.token, ws, json={'country': country, 'timezone': zone}).status_code

    with ThreadPoolExecutor(max_workers=8) as editors:
        statuses = list(editors.map(save, places * 10))
    assert set(statuses) <= {200, 409} and 200 in statuses
    current = s.call('GET', url, owner.token, ws).json()['settings']
    assert (current['country'], current['timezone']) in places
    print(f'20 concurrent Region saves: {statuses.count(200)} success, {statuses.count(409)} conflict')
