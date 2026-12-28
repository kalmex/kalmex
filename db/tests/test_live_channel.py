"""S123 - LIVE-L2 (S18 - LIVE-CHANNEL-DESIGN, slice L2): the live line and the wake across backend processes, on a
database built with every migration in the real order, behind real PostgREST, with two backend processes: the one of
this test session (served by uvicorn in a thread) and a second one (uvicorn in a process of its own). No model, no
network outside this machine.

    case 1   two processes on one database: a note written by a worker-bound client reaches a line on each process;
             p95 from commit to frame at most 1.5 s over 50 notes
    case 2   frames: only ready, note, reset, again, closed and the keepalive comment, each in the contract; a note frame
             has exactly type, seq, kind, ref and chat
    case 3   catch-up: after=k replays every note above k, folded per (kind, ref); a cursor below the oldest kept gives
             reset before any note; a cursor above the newest gives reset; a negative one is refused (422)
    case 5   ends: removing B, changing his role and signing him out everywhere each end his lines on both processes
             within 2 s with `closed`, nothing after it
    case 7   the watcher failing (a planted read error): the line still ends at its window and reads its notes on
             reconnect; /health names the watcher as failing
    case 8   load: 300 idle lines on one process: the watcher makes one read a second (counted on that process's
             /health), its memory before and after is recorded; 1,000 notes of one item in 10 s reach a line as at most
             4 frames a second
    case 9   cap: the ninth line of one person on one process gets 429 (another process still takes one)

Cases 4 and 6 (silence, the wrong business, another person's cursor) are in test_live_channel_rights.py. Evidence when
KALMEX_WRITE_EVIDENCE=1: docs/evidence/live/l2-channel.json.
"""
from __future__ import annotations

import json
import os
import random
import time
import uuid
from pathlib import Path

import httpx
import pytest

from db.tests import chat_fakes
from db.tests.live_lines import (Line, db, event, lines, mark, newest_note, p95, second_backend, settings_note)
from db.tests.test_request_record import begin, team  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
REPORT: dict = {}


@pytest.fixture(scope='module')
def two(team, request):
    """The team (owner, admin, member of one business), this process's backend served on a port, and a second backend
    process on the same database."""
    s = team['s']
    here = chat_fakes.serve(s.main.app)
    request.addfinalizer(here.stop)
    other = second_backend(s, {'KALMEX_WS_ACCESS_EVENTS_SECONDS': '0.5'})
    request.addfinalizer(other.stop)
    return {**team, 'here': here.url, 'other': other.url, 'other_proc': other}


def v2_chat(s, person, ws) -> str:
    r = s.call('POST', '/brain/v2/chats', person.token, ws)
    assert r.status_code == 201, r.text
    return r.json()['conversation_id']


def live_frames():
    import sys
    sys.path.insert(0, str(ROOT / 'backend'))
    from tests import live_frames as lf
    return lf


# ------------------------------------------------------------------ case 1: two processes

def test_case1_a_worker_note_reaches_a_line_on_each_process_within_1_5_s(two):
    t = two
    s, ws, a = t['s'], t['ws'], t['owner']
    with lines(Line(t['here'], a, ws), Line(t['other'], a, ws)) as (one, other):
        one.ready(), other.ready()
        time.sleep(1.5)                                    # both watchers have read the marks once
        writes = []
        with db(s) as c:
            for i in range(50):
                time.sleep(random.uniform(1.05, 1.35))     # one note at a time (no fold between two of them)
                started = time.monotonic()
                settings_note(s, ws, paused=bool(i % 2))
                done = time.monotonic()
                writes.append((started, done, newest_note(c, ws, a)))
        assert one.wait_for(lambda x: any(f['seq'] >= writes[-1][2] for f in x.notes()), 5)
        assert other.wait_for(lambda x: any(f['seq'] >= writes[-1][2] for f in x.notes()), 5)
    out = {}
    for name, line in (('this process', one), ('second process', other)):
        frames = [(at, f) for at, f in line.frames if f['type'] == 'note']
        assert all(f['kind'] == 'settings.permissions' and f['ref'] == ws and f['chat'] is None for _, f in frames)
        lat_start, lat_done = [], []
        for started, done, seq in writes:
            got = next(at for at, f in frames if f['seq'] >= seq)
            lat_start.append(got - started)
            lat_done.append(got - done)
        out[name] = {'notes': len(writes), 'frames': len(frames), 'p95_from_write_start_s': round(p95(lat_start), 3),
                     'p95_from_write_return_s': round(p95(lat_done), 3), 'max_from_write_start_s': round(max(lat_start), 3)}
    REPORT['case1'] = out
    print(f'\n[live L2 case 1] {json.dumps(out)}')
    for name, got in out.items():
        assert got['frames'] == 50, (name, got)            # one frame per note: nothing lost, nothing doubled
        assert got['p95_from_write_start_s'] <= 1.5, (name, got)


# ------------------------------------------------------------------ case 2: the frames

def test_case2_every_frame_of_a_real_line_is_in_the_contract(two, monkeypatch):
    from services.live import channel
    t = two
    s, ws, a, member = t['s'], t['ws'], t['owner'], t['member']
    lf = live_frames()
    seen: list[dict] = []
    cid = v2_chat(s, a, ws)
    with db(s) as c:
        start = newest_note(c, ws, a)
        with lines(Line(t['here'], a, ws, after=start)) as (line,):          # ready, then notes
            line.ready()
            begin(c, a, ws, cid, 'A question for the frames')
            event(c, a, ws, cid)
            assert line.wait_for(lambda x: len(x.notes()) >= 3, 10), line.frames
            seen += [f for _, f in line.frames]
    with lines(Line(t['here'], a, ws, after=10 ** 9)) as (line,):            # reset
        assert line.wait_for(lambda x: 'reset' in x.types(), 10), line.frames
        seen += [f for _, f in line.frames]
    monkeypatch.setattr(channel, 'KEEPALIVE', 1.0)
    monkeypatch.setattr(channel, 'WINDOW', 2.5)
    with lines(Line(t['here'], member, ws)) as (line,):                     # keepalive comments, then again
        line.ready()
        assert line.wait_for(lambda x: x.ended.is_set(), 10)
        seen += [f for _, f in line.frames]
    monkeypatch.undo()
    with lines(Line(t['here'], member, ws)) as (line,):                     # closed (a role change)
        line.ready()
        assert s.rpc('kalmex_set_member_role', a, ws, p_workspace=ws, p_user=member.user_id, p_role='admin').is_success
        assert line.wait_for(lambda x: 'closed' in x.types(), 5), line.frames
        seen += [f for _, f in line.frames]
    assert s.rpc('kalmex_set_member_role', a, ws, p_workspace=ws, p_user=member.user_id, p_role='member').is_success
    types = [f['type'] for f in seen]
    assert set(types) == {'ready', 'note', 'reset', 'again', 'closed', 'keepalive'}, sorted(set(types))
    frames = [f for f in seen if f['type'] != 'keepalive']
    bad = {json.dumps(f): lf.problems(f) for f in frames if lf.problems(f)}
    assert not bad, bad
    assert all(tuple(f) == ('type', 'seq', 'kind', 'ref', 'chat') for f in frames if f['type'] == 'note')
    REPORT['case2'] = {'frame_types': sorted(set(types)), 'frames_checked': len(frames)}


# ------------------------------------------------------------------ case 3: catch-up

def test_case3_catch_up_replays_folded_and_resets_an_old_or_impossible_cursor(two):
    t = two
    s = t['s']
    x, ws = s.owner_with_workspace('Catch-up business')
    cid = v2_chat(s, x, ws)
    with db(s) as c:
        k = newest_note(c, ws, x)
        assert k >= 1
        rids = [begin(c, x, ws, cid, f'Question {i}')[0] for i in range(3)]
        for title in ('Orders', 'Orders of December'):                       # the chat itself, changed twice
            c.execute('update public.kalmex_chat_directory set title = %s, title_custom = true where id = %s', (title, cid))
        newest = newest_note(c, ws, x)
    # after=k: every note above k, folded per (kind, ref): three requests and the chat once (its newest number)
    with lines(Line(t['other'], x, ws, after=k)) as (line,):
        assert line.ready() == {'type': 'ready', 'after': newest}
        assert line.wait_for(lambda y: len(y.notes()) >= 4, 5)
        time.sleep(0.5)
        notes = line.notes()
    assert [(f['kind'], f['ref']) for f in notes if f['kind'] == 'chats.requests'] == [('chats.requests', r) for r in rids]
    with db(s) as c:
        chats_newest = c.execute("select max(seq) from public.kalmex_live_notes where user_id = %s and person_id = %s "
                                 "and kind = 'chats.chats'", (ws, x.user_id)).fetchone()[0]
    chats = [f for f in notes if f['kind'] == 'chats.chats']
    assert len(chats) == 1 and chats[0]['seq'] == chats_newest and chats[0]['chat'] == cid, notes
    assert [f['seq'] for f in notes] == sorted(f['seq'] for f in notes) and len(notes) == 4
    # notes up to k+2 are older than an hour and purged: a cursor of k+1 is below the oldest kept
    with db(s) as c:
        c.execute("update public.kalmex_live_notes set created_at = now() - interval '2 hours' "
                  'where user_id = %s and person_id = %s and seq <= %s', (ws, x.user_id, k + 2))
        c.execute('select public.kalmex_live_notes_purge(3600)')
        assert c.execute('select min(seq) from public.kalmex_live_notes where user_id = %s and person_id = %s',
                         (ws, x.user_id)).fetchone()[0] == k + 3
    with lines(Line(t['other'], x, ws, after=k + 1), Line(t['here'], x, ws, after=newest + 5),
               Line(t['here'], x, ws, after=k + 3)) as (old, above, fine):
        for line in (old, above):
            assert line.wait_for(lambda y: len(y.frames) >= 2, 5), line.frames
            assert [f for _, f in line.frames][:2] == [{'type': 'ready', 'after': newest}, {'type': 'reset', 'after': newest}]
        assert fine.wait_for(lambda y: len(y.notes()) >= 1, 5)
        assert 'reset' not in fine.types() and min(f['seq'] for f in fine.notes()) > k + 3
        time.sleep(1.2)
        assert old.notes() == [] and above.notes() == []          # a reset, never a partial replay that looks complete
    for bad in (-1, 'x', 2 ** 63):
        r = httpx.get(f"{t['here']}/brain/v2/live", params={'after': bad}, timeout=20,
                      headers={'Authorization': f'Bearer {x.token}', 'X-Kalmex-Workspace': ws})
        assert r.status_code == 422, (bad, r.status_code, r.text)
    REPORT['case3'] = {'replayed': len(notes), 'folded_from': 6, 'old_cursor': 'reset', 'above_newest': 'reset',
                       'negative': 422}


# ------------------------------------------------------------------ case 5: the line ends with access

def _ended_within(line: Line, began: float, seconds: float = 2.0) -> float:
    assert line.wait_for(lambda x: x.ended.is_set(), seconds + 3), line.frames
    closed = [(at, f) for at, f in line.frames if f['type'] == 'closed']
    assert closed, line.frames
    assert line.frames[-1][1]['type'] == 'closed', line.frames        # nothing after it
    took = closed[0][0] - began
    assert took <= seconds, took
    return round(took, 3)


def test_case5_removal_role_change_and_signing_out_end_the_lines_on_both_processes_within_2_s(two):
    from db.tests import account_helpers as h
    t = two
    s, ws, a = t['s'], t['ws'], t['owner']
    b = s.sign_up()
    with db(s) as c:
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                  (ws, b.user_id, 'member'))
    took = {}
    for what in ('removed', 'role changed', 'signed out everywhere'):
        # a line opened within 2 s after an earlier access change may still be closed by that change's announcement
        # (services/auth.py: opened_before = the change + 2 s); each step opens its lines after that
        time.sleep(3.5)
        with lines(Line(t['here'], b, ws), Line(t['other'], b, ws)) as pair:
            for line in pair:
                line.ready()
            time.sleep(1.5)
            began = time.monotonic()
            if what == 'removed':
                r = s.rpc('kalmex_remove_member', a, ws, p_workspace=ws, p_user=b.user_id)
            elif what == 'role changed':
                r = s.rpc('kalmex_set_member_role', a, ws, p_workspace=ws, p_user=b.user_id, p_role='admin')
            else:
                r = s.auth('logout', token=b.token, params={'scope': 'global'})
            assert r.status_code in (200, 204), r.text
            took[what] = [_ended_within(line, began) for line in pair]
            codes = [line.first('closed')['code'] for line in pair]
            assert codes == ([4401, 4401] if what.startswith('signed') else [4403, 4403]), (what, codes)
        if what == 'removed':
            # his reads return nothing: his notes are not readable without the membership
            with lines(Line(t['here'], b, ws)) as (gone,):
                gone.wait_for(lambda x: x.status is not None, 10)
                assert gone.status == 403, (gone.status, gone.body)
            with db(s) as c:
                c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                          (ws, b.user_id, 'member'))
    after = h.log_in(s, b.email)
    with lines(Line(t['here'], after, ws)) as (line,):
        assert line.ready()['type'] == 'ready'                   # a new sign-in opens a new line
    REPORT['case5'] = {k: {'this process_s': v[0], 'second process_s': v[1]} for k, v in took.items()}
    print(f'\n[live L2 case 5] {json.dumps(REPORT["case5"])}')


# ------------------------------------------------------------------ case 7: the watcher failing

def test_case7_with_the_watcher_failing_a_line_catches_up_at_its_window_and_health_names_it(two, monkeypatch):
    from services.live import channel, watch
    t = two
    s, ws, a = t['s'], t['ws'], t['owner']
    settings_note(s, ws, paused=False)

    def broken(keys):
        raise ConnectionError('planted: the marks cannot be read')
    monkeypatch.setattr(watch, '_read', broken)
    monkeypatch.setattr(channel, 'WINDOW', 4.0)
    with lines(Line(t['here'], a, ws)) as (line,):
        cursor = line.ready()['after']
        time.sleep(1.2)
        settings_note(s, ws, paused=True)
        with db(s) as c:
            wrote = newest_note(c, ws, a)
        assert wrote > cursor
        assert line.wait_for(lambda x: x.ended.is_set(), 10)
        assert [f['type'] for _, f in line.frames if f['type'] != 'keepalive'] == ['ready', 'again'], line.frames
        again = line.first('again')
        assert again == {'type': 'again', 'seq': cursor}         # stale until the window: no wake came
        health = s.call('GET', '/health', headers={'X-Admin-Token': s.admin_token}).json()
        assert health['watchers']['live_marks']['state'] == 'failing', health.get('watchers')
    with lines(Line(t['here'], a, ws, after=again['seq'])) as (line,):
        assert line.wait_for(lambda x: any(f['seq'] >= wrote for f in x.notes()), 5), line.frames
    REPORT['case7'] = {'health': health['watchers']['live_marks'], 'caught_up_on_reconnect': True}
    monkeypatch.undo()
    deadline = time.monotonic() + 5
    while watch.status()['state'] == 'failing' and time.monotonic() < deadline:
        with lines(Line(t['here'], a, ws)) as (line,):
            line.ready()
            time.sleep(1.2)


# ------------------------------------------------------------------ case 8: load

def _health(url: str, admin: str) -> dict:
    return httpx.get(f'{url}/health', headers={'X-Admin-Token': admin}, timeout=20).json()['watchers']['live_marks']


def test_case8_300_idle_lines_cost_one_read_a_second_and_a_burst_folds(two):
    import psutil
    t = two
    s, ws, a = t['s'], t['ws'], t['owner']
    proc = psutil.Process(t['other_proc'].proc.pid)
    proc = (proc.children(recursive=True) or [proc])[-1]      # a virtual environment's python.exe starts the real one
    people = [s.owner_with_workspace(f'Load {i}') for i in range(38)]
    rss_before = proc.memory_info().rss
    opened: list[Line] = []
    try:
        for i, (p, pws) in enumerate(people):
            for _ in range(8 if i < 37 else 4):
                opened.append(Line(t['other'], p, pws))
                if len(opened) == 20:                         # the first 20 load the code paths once
                    for line in opened:
                        line.ready(60)
                    time.sleep(1)
                    rss_warm = proc.memory_info().rss
        for line in opened:
            line.ready(60)
        assert len(opened) == 300 and all(x.status == 200 for x in opened)
        assert _health(t['other'], s.admin_token)['lines'] == 300
        time.sleep(2)
        rss_open = proc.memory_info().rss
        first, t1 = _health(t['other'], s.admin_token), time.monotonic()
        time.sleep(10)
        second, t2 = _health(t['other'], s.admin_token), time.monotonic()
        reads, seconds = second['reads'] - first['reads'], t2 - t1
        assert abs(reads - seconds) <= 1.0, (reads, seconds)     # one read a second, whatever the 300 lines
        assert all(not x.notes() for x in opened)
    finally:
        for line in opened:
            line.close()
    time.sleep(2)
    rss_after = proc.memory_info().rss
    # a burst: 1,000 notes of one item in 10 s reach the owner's line as at most 4 frames a second
    cid = v2_chat(s, a, ws)
    approval, work = str(uuid.uuid4()), str(uuid.uuid4())
    with lines(Line(t['other'], a, ws)) as (line,):
        line.ready()
        time.sleep(1.2)
        with db(s) as c:
            began = time.monotonic()
            for i in range(500):                                  # two notes for the owner each: 1,000
                event(c, a, ws, cid, approval, work)
                time.sleep(max(0.0, began + (i + 1) * 0.02 - time.monotonic()))
            wrote = time.monotonic() - began
            last = newest_note(c, ws, a)
        assert line.wait_for(lambda x: any(f['seq'] >= last for f in x.notes()), 5)
        notes = [(at, f) for at, f in line.frames if f['type'] == 'note']
    per_second: dict[int, int] = {}
    for at, _ in notes:
        per_second[int(at - notes[0][0])] = per_second.get(int(at - notes[0][0]), 0) + 1
    REPORT['case8'] = {'idle_lines': 300, 'watcher_reads': reads, 'seconds': round(seconds, 2),
                       'rss_mb_before_lines': round(rss_before / 2 ** 20, 1), 'rss_mb_300_lines': round(rss_open / 2 ** 20, 1),
                       'rss_mb_20_lines': round(rss_warm / 2 ** 20, 1), 'rss_mb_after_closed': round(rss_after / 2 ** 20, 1),
                       'rss_kb_per_idle_line_after_the_first_20': round((rss_open - rss_warm) / 280 / 1024, 1),
                       'burst_notes': 1000, 'burst_seconds': round(wrote, 2), 'burst_frames': len(notes),
                       'most_frames_in_one_second': max(per_second.values())}
    print(f'\n[live L2 case 8] {json.dumps(REPORT["case8"])}')
    assert {(f['kind'], f['ref']) for _, f in notes} == {('actions.waiting', approval), ('work.items', work)}
    assert max(per_second.values()) <= 4, per_second


# ------------------------------------------------------------------ case 9: the cap

def test_case9_the_ninth_line_of_one_person_on_one_process_gets_429(two):
    t = two
    s, ws, a = t['s'], t['ws'], t['owner']
    eight = [Line(t['here'], a, ws) for _ in range(8)]
    try:
        for line in eight:
            line.ready()
        with lines(Line(t['here'], a, ws), Line(t['other'], a, ws)) as (ninth, elsewhere):
            ninth.wait_for(lambda x: x.status is not None, 10)
            assert ninth.status == 429, (ninth.status, ninth.body)
            assert 'event-stream' not in ninth.content_type
            assert elsewhere.ready()['type'] == 'ready'          # per process: another process takes it
    finally:
        for line in eight:
            line.close()
    time.sleep(0.5)
    with lines(Line(t['here'], a, ws)) as (again,):
        assert again.ready()['type'] == 'ready'                  # closed lines free their places
    REPORT['case9'] = {'ninth_line': 429, 'on_another_process': 200}


def test_zz_report():
    if os.getenv('KALMEX_WRITE_EVIDENCE') == '1' and REPORT:
        out = ROOT / 'docs' / 'evidence' / 'live' / 'l2-channel.json'
        out.write_text(json.dumps(REPORT, indent=2) + '\n', encoding='utf-8', newline='\n')
