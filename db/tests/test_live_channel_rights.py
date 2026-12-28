"""S123 - LIVE-L2 (S18 - LIVE-CHANNEL-DESIGN, slice L2, Part 3): what the live line can never tell a person, on a database
built with every migration in the real order, behind real PostgREST, through the real backend.

    case 4   silence: while owner A works in a private chat for 60 s (100 events), member B's line sends only keepalives
             at the fixed 15 s timer (recorded times) and B's line makes no notes read; A's own line, woken all the
             time, keeps the same fixed keepalive times (a wake never moves the timer)
    case 6   a wrong business header is 403 before the first byte; another person's cursor gives only the person's own
             notes (a reset to their own number, nothing of the other's)
    the watcher's function: kalmex_live_marks is refused to people, to the anonymous key, to a call naming a business
             and to a job's client; the line's code never reaches the service key (a static scan)
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import httpx
import pytest

from db.tests import chat_fakes
from db.tests.live_lines import Line, db, event, lines, newest_note
from db.tests.test_request_record import team  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
REPORT: dict = {}


@pytest.fixture(scope='module')
def here(team, request):
    s = team['s']
    server = chat_fakes.serve(s.main.app)
    request.addfinalizer(server.stop)
    r = s.call('POST', '/brain/v2/chats', team['owner'].token, team['ws'])
    assert r.status_code == 201, r.text
    return {**team, 'here': server.url, 'private': r.json()['conversation_id']}


def _beats(line: Line, since: float) -> list[float]:
    return [round(at - since, 2) for at, f in line.frames if f['type'] == 'keepalive']


# ------------------------------------------------------------------ case 4: silence

def test_case4_a_member_hears_nothing_of_the_owners_private_work_not_even_a_rhythm(here, monkeypatch):
    from services.live import channel, watch
    # Exercise a complete idle window during the same minute of private activity.
    monkeypatch.setattr(channel, 'WINDOW', 60.0)
    t = here
    s, ws, a, b, cid = t['s'], t['ws'], t['owner'], t['member'], t['private']
    with lines(Line(t['here'], b, ws), Line(t['here'], a, ws)) as (bl, al):
        bl.ready(), al.ready()
        b_ready, a_ready = bl.frames[0][0], al.frames[0][0]
        mine = {x.key[1]: x for x in watch.lines() if x.key[0] == ws}
        b_line = mine[b.user_id]
        b_reads, b_wakes = b_line.reads, b_line.wakes  # the ready read, and a wake for a note from before it
        with db(s) as c:
            b_before = newest_note(c, ws, b)
            began = time.monotonic()
            for i in range(100):                       # 60 s of work in A's private chat
                event(c, a, ws, cid)
                time.sleep(max(0.0, began + (i + 1) * 0.6 - time.monotonic()))
            b_after = newest_note(c, ws, b)
        assert bl.wait_for(lambda x: x.ended.is_set(), 10)
        reads_during = b_line.reads - b_reads
        wakes = b_line.wakes - b_wakes
    b_types = bl.types()
    b_beats, a_beats = _beats(bl, b_ready), _beats(al, a_ready)
    REPORT['case4'] = {'owner_events': 100, 'seconds': round(time.monotonic() - began, 1),
                       'member_frames': b_types, 'member_keepalive_s': b_beats, 'member_notes_reads': reads_during,
                       'member_wakes': wakes, 'owner_frames_notes': len(al.notes()), 'owner_keepalive_s': a_beats}
    print(f'\n[live L2 case 4] {json.dumps(REPORT["case4"])}')
    assert b_after == b_before                         # no note was written for him
    # ready, a keepalive at 15, 30 and 45 s (and at 60 s when it comes just before the window's end), then again
    assert b_types[0] == 'ready' and b_types[-1] == 'again' and set(b_types[1:-1]) == {'keepalive'}, b_types
    assert len(b_beats) in (3, 4) and all(abs(x - 15 * i) <= 0.6 for i, x in enumerate(b_beats, start=1)), b_beats
    assert reads_during == 0 and wakes == 0, (reads_during, wakes)
    # the owner's line is woken all the time, and its keepalives keep the same fixed times
    assert len(al.notes()) >= 40
    assert len(a_beats) >= 3 and all(abs(x - 15 * i) <= 0.6 for i, x in enumerate(a_beats[:3], start=1)), a_beats


# ------------------------------------------------------------------ case 6: the wrong business, another's cursor

def test_case6_a_wrong_business_is_403_before_the_first_byte_and_a_cursor_gives_only_own_notes(here):
    t = here
    s, ws, a, b, cid = t['s'], t['ws'], t['owner'], t['member'], t['private']
    other_ws = t['other_ws']
    for header in (other_ws, '00000000-0000-0000-0000-000000000000'):
        r = httpx.get(f"{t['here']}/brain/v2/live", timeout=20,
                      headers={'Authorization': f'Bearer {b.token}', 'X-Kalmex-Workspace': header})
        assert r.status_code == 403 and 'event-stream' not in r.headers.get('content-type', ''), (r.status_code, r.text)
        assert r.json().get('code') in ('not_a_member',), r.text
    with db(s) as c:
        event(c, a, ws, cid)
        a_cursor, b_newest = newest_note(c, ws, a), newest_note(c, ws, b)
    assert a_cursor > b_newest
    with lines(Line(t['here'], b, ws, after=a_cursor)) as (line,):
        assert line.wait_for(lambda x: len(x.frames) >= 2, 5), line.frames
        assert [f for _, f in line.frames][:2] == [{'type': 'ready', 'after': b_newest},
                                                   {'type': 'reset', 'after': b_newest}]
        with db(s) as c:
            for _ in range(5):
                event(c, a, ws, cid)
        time.sleep(2.5)
        assert line.notes() == []
    # a cursor below his own newest replays only his own notes
    with db(s) as c:
        mine = c.execute('select seq from public.kalmex_live_notes where user_id = %s and person_id = %s order by seq',
                         (ws, b.user_id)).fetchall()
    if len(mine) >= 2:
        with lines(Line(t['here'], b, ws, after=mine[0][0])) as (line,):
            assert line.wait_for(lambda x: len(x.notes()) >= 1 or 'reset' in x.types(), 5)
            assert all(f['seq'] <= b_newest for f in line.notes())
    REPORT['case6'] = {'wrong_business': 403, 'another_persons_cursor': 'reset to own newest, no note of the other'}


# ------------------------------------------------------------------ the watcher's function and the service key

def test_the_marks_function_is_refused_to_people_the_anonymous_key_a_named_business_and_a_job(here):
    from services.background.job_client import WorkspaceBoundClient, WorkspaceMismatch
    t = here
    s, ws, a, b = t['s'], t['ws'], t['owner'], t['member']
    url = f'{s.stack.url}/rest/v1/rpc/kalmex_live_marks'
    keys = json.dumps({'p_keys': [[ws, a.user_id], [ws, b.user_id]]})
    for who, token, header in (('owner', a.token, ws), ('member', b.token, ws), ('owner, no business', a.token, None)):
        h = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}
        if header:
            h['X-Kalmex-Workspace'] = header
        r = httpx.post(url, content=keys, headers=h, timeout=20)
        assert r.status_code in (401, 403) and 'permission denied' in r.text, (who, r.status_code, r.text)
    r = httpx.post(url, content=keys, headers={'apikey': s.stack.anon_key, 'Content-Type': 'application/json'}, timeout=20)
    assert r.status_code in (401, 403, 404), r.text
    service = {'apikey': s.stack.service_key, 'Authorization': f'Bearer {s.stack.service_key}',
               'Content-Type': 'application/json'}
    r = httpx.post(url, content=keys, headers={**service, 'X-Kalmex-Workspace': ws}, timeout=20)
    assert r.status_code >= 400 and 'workspace access denied' in r.text, r.text
    r = httpx.post(url, content=keys, headers=service, timeout=20)
    assert r.status_code == 200, r.text
    with db(s) as c:
        want = {(ws, a.user_id): newest_note(c, ws, a), (ws, b.user_id): newest_note(c, ws, b)}
    got = {(x['user_id'], x['person_id']): x['seq'] for x in r.json()}
    assert got == {k: v for k, v in want.items() if v}, (got, want)
    with pytest.raises(WorkspaceMismatch):
        WorkspaceBoundClient(ws, s.stack.url, s.stack.service_key).rpc('kalmex_live_marks', {'p_keys': []})
    for bad in ('{"p_keys": {}}', '{"p_keys": null}'):
        assert httpx.post(url, content=bad, headers=service, timeout=20).status_code >= 400


def test_the_line_reads_with_the_persons_own_client_only():
    """Planted mistake: a line that reads with the service client (a static scan of services/live/channel.py, as the
    design names it). The watcher alone uses the scope job:live_marks, for the marks function alone."""
    text = (ROOT / 'backend' / 'services' / 'live' / 'channel.py').read_text(encoding='utf-8')
    code = re.sub(r'"""[\s\S]*?"""', '', text)
    found = re.findall(r'\b(service_client|service_scope|bound_job|lookup_client|SUPABASE_SERVICE_ROLE_KEY|get_supabase)\b',
                       code)
    assert found == [], found
    watcher = (ROOT / 'backend' / 'services' / 'live' / 'watch.py').read_text(encoding='utf-8')
    assert re.findall(r"service_scope\('([^']*)'\)", watcher) == ['job:live_marks']
    assert re.findall(r"\.rpc\('([^']*)'", watcher) == ['kalmex_live_marks']
    assert '.table(' not in re.sub(r'"""[\s\S]*?"""', '', watcher)


def test_zz_report():
    import os
    if os.getenv('KALMEX_WRITE_EVIDENCE') == '1' and REPORT:
        out = ROOT / 'docs' / 'evidence' / 'live' / 'l2-rights.json'
        out.write_text(json.dumps(REPORT, indent=2) + '\n', encoding='utf-8', newline='\n')
