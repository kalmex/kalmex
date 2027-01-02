"""The person's background jobs as the Work window and the lines under an answer read them (services/registry/reads.py work_items)."""
from __future__ import annotations

from services.registry import reads


def test_the_background_route_is_the_one_read_of_work_with_the_person(monkeypatch):
    import asyncio
    from routers import background
    from services import auth
    seen = {}

    def fake(client, ws, person):
        seen.update(client=client, ws=ws, person=person)
        return {'items': [], 'running': 0, 'cut': False, 'scope': 'person'}
    monkeypatch.setattr(reads, 'work_items', fake)
    monkeypatch.setattr(background, 'get_supabase', lambda: 'the-persons-client')
    monkeypatch.setattr(background, 'principal', lambda: auth.Principal(person_id='p-9', access_token='t'))
    got = asyncio.run(background.jobs(user_id='ws-9'))
    assert got['running'] == 0 and seen == {'client': 'the-persons-client', 'ws': 'ws-9', 'person': 'p-9'}


def test_job_list_and_counts_share_the_person_and_cost(monkeypatch):
    from services.mind import jobs

    def on_screen(client, workspace, person, limit):
        assert (client, workspace, person) == ('client', 'business', 'mine')
        return {'counts': {'waiting_approval': 1, 'running': 50, 'done': 2},
                'rows': [{'job': 'card', 'state': 'waiting_approval', 'cost_usd': 0.25}]}

    monkeypatch.setattr(jobs, 'on_screen', on_screen)
    got = reads.work_items('client', 'business', 'mine')
    assert got['running'] == 51 and got['waiting_approval'] == 1 and got['cut']
    assert got['items'][0]['cost_usd'] == 0.25


def test_work_screen_never_reports_zero_when_the_database_is_away(monkeypatch):
    import httpx
    from services.mind import jobs

    def unavailable(*args, **kwargs):
        raise httpx.ReadTimeout('offline')

    monkeypatch.setattr(jobs, 'on_screen', unavailable)
    assert reads.work_items(None, 'business', 'mine') == {'unavailable': ['items']}
