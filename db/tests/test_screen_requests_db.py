"""How often the screen asks the server: the built web app in a real browser, the real routes, the real database with its
live notes; only the AI is a script. Too many of them make the answers themselves wait
behind them (backend/services/db_retry.py lets few database calls run at once, on purpose).

The rule: a list is read when it is first shown and again only when something in that list changed, one read of an address
at a time. KALMEX_SCREEN_SHOTS=<folder> keeps the pictures and the figures."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from db.tests.test_mind_db import a_new_minute as a_new_minute  # noqa: PLC0414
from db.tests.test_mind_db import sql
from db.tests.test_mind_db import world as world  # noqa: PLC0414 - module-scoped fixture

FRONTEND = Path(__file__).resolve().parents[2] / 'frontend'
VITE = FRONTEND / 'node_modules/vite/bin/vite.js'
MOST = 10                       # requests of one message in one window stay under this
WAITING, JOBS, ACTIONS = 'GET /background/open-items', 'GET /background/jobs', 'GET /background/actions'
HEAD, AI = 'GET /history/threads/{id}', 'GET /ai/state'
LISTS = (WAITING, JOBS, ACTIONS, HEAD, AI, 'GET /history/resume', 'GET /brain/v2/chats/{id}/pictures', 'GET /profile/picture',
         'GET /models', 'GET /models?chat')


class Script:
    """The AI by what is asked: the lines of the newest message it knows, one a call, or the job's own lines."""

    def __init__(self, real, lines, job, pace):
        self.real, self.pace = type(real), pace
        self.lines, self.job = {k: list(v) for k, v in lines.items()}, list(job)

    async def __call__(self, request, **kw):
        await asyncio.sleep(self.pace)
        one = self.real()
        words = ' '.join(getattr(p, 'text', '') or '' for m in request.messages for p in m.parts if m.role == 'user')
        if not any(t.name == 'job' for t in request.tools):
            one.lines += [self.job.pop(0)] if self.job else []
        elif known := [k for k in self.lines if k in words]:
            left = self.lines[max(known, key=words.rfind)]
            one.lines += [left.pop(0)] if left else []
        async for event in one(request, **kw):
            yield event


@pytest.fixture(scope='module')
def dist(world, tmp_path_factory):
    node, s = shutil.which('node'), world['s']
    if not node or not VITE.exists():
        pytest.skip('pending: needs the packages of the web app (npm ci in frontend)')
    out = tmp_path_factory.mktemp('web') / 'dist'
    subprocess.run([node, str(VITE), 'build', '--logLevel', 'error', '--outDir', str(out), '--emptyOutDir'], cwd=FRONTEND, check=True, timeout=600,
                   env={**os.environ, 'VITE_SUPABASE_URL': s.stack.url, 'VITE_SUPABASE_ANON_KEY': s.stack.anon_key, 'VITE_BACKEND_URL': str(world['api'].base_url)})
    return out


def browse(world, dist, monkeypatch, steps, lines, job=(), pace=1.0, **more):
    from db.tests.appstack import PASSWORD
    from services.ai import client
    monkeypatch.setattr(client, 'stream_events', Script(world['ai'], lines, job, pace))
    session = world['s'].auth('token', {'email': world['owner'].email, 'password': PASSWORD}, params={'grant_type': 'password'}).json()
    name = steps[-1]['name']
    first = sql(world, 'select coalesce(max(seq), 0) from public.kalmex_live_notes where user_id = %s', world['ws'])[0][0]
    ran = subprocess.run([shutil.which('node'), str(Path(__file__).with_name('screen_requests.mjs'))], text=True, encoding='utf-8',
                         capture_output=True, timeout=900, input=json.dumps({
                             'dist': str(dist), 'backend': str(world['api'].base_url).rstrip('/'), 'session': session, 'steps': steps, **more}))
    assert ran.returncode == 0, ran.stderr[-3000:]
    got = json.loads(ran.stdout.strip().splitlines()[-1])
    if keep := os.getenv('KALMEX_SCREEN_SHOTS'):
        got['notes'] = sql(world, 'select created_at::text, kind from public.kalmex_live_notes where user_id = %s and seq > %s order by seq', world['ws'], first)
        Path(keep, f'requests-{name}.json').write_text(json.dumps(got, indent=1), encoding='utf-8')
    assert not got['problems'], got['problems']
    return got['steps']


def holds(window, most=MOST, **changed):
    """One window in one step: few requests, no address twice at once, and only the lists that changed were read."""
    assert window['all'] < most, window
    assert not window['twice'], window
    assert {a: n for a, n in window['by'].items() if a in LISTS and n > changed.get(a, 0)} == {}, window


def test_a_message_reads_only_what_it_changed(world, dist, monkeypatch):
    got = browse(world, dist, monkeypatch, [
        {'open': True, 'name': 'start'},
        {'say': 'What is a purchase order?', 'sees': 'It is a promise to buy.', 'name': 'first'},
        {'say': 'Which tasks do I have?', 'sees': 'Nothing is open.', 'name': 'tool'},
        {'say': 'Add a task to call the paint shop', 'sees': 'The task is ready.', 'name': 'card'},
        {'say': 'And what is an invoice?', 'sees': 'It asks for the money.', 'name': 'while_a_card_waits'},
        {'press': 'Approve', 'name': 'approved'},
        {'away': 1, 'rest': 25000, 'name': 'another_program_and_back'},
        {'open': True, 'name': 'second_window'},
        {'say': 'What is a receipt?', 'sees': 'It says that it was paid.', 'name': 'two_windows'},
    ], {'purchase order': ['It is a promise to buy.'], 'tasks do I have': [[('get_tasks', {})], 'Nothing is open.'],
        'paint shop': [[('save_task', {'title': 'Call the paint shop'})], 'The task is ready.'],
        'an invoice': ['It asks for the money.'], 'a receipt': ['It says that it was paid.']})
    for opened in (got['start'][0], got['second_window'][1]):
        assert not opened['twice'] and all(n == 1 for n in opened['by'].values()), opened
    holds(got['first'][0], **{AI: 1, 'GET /models': 1, 'GET /models?chat': 1})       # the key worked for the first time
    holds(got['tool'][0])
    holds(got['card'][0], **{WAITING: 1, ACTIONS: 1})
    holds(got['while_a_card_waits'][0], **{HEAD: 1})
    holds(got['approved'][0], **{WAITING: 2, ACTIONS: 2, HEAD: 2})                    # the yes, and then what came of it
    holds(got['another_program_and_back'][0], most=4)
    for window in got['two_windows']:
        holds(window, **{'GET /brain/v2/chats/{id}/pictures': 1})


def test_a_report_of_a_minute_is_read_when_it_starts_and_when_it_ends(world, dist, monkeypatch):
    start = {'action': 'start', 'title': 'Two ovens', 'goal': 'Compare two ovens', 'steps': ['Read', 'Write']}
    looks = [[('calculate', {'expression': f'{n} * 12'})] for n in range(8)]
    got = browse(world, dist, monkeypatch, [
        {'open': True, 'name': 'start'},
        {'say': 'What is a purchase order?', 'sees': 'It is a promise to buy.', 'name': 'first'},        # the key works for the first time: three reads
        {'say': 'Write a report that compares two ovens', 'sees': 'The first oven is enough.', 'name': 'report'},
    ], {'purchase order': ['It is a promise to buy.'], 'two ovens': [[('job', start)], 'I am working on it.']}, pace=5.0,
        job=[*looks, [('create_document', {'title': 'Two ovens', 'text': 'The full report.'})], 'The first oven is enough.'])
    window = got['report'][0]
    # 19 on a quiet computer, six of them the steps of the report. The two notes of one start and of one end may come apart on a busy one:
    # one read more for each
    assert window['all'] <= 21 and not window['twice'], window
    assert window['by'].get(JOBS, 0) <= 3 and window['by'].get(WAITING, 0) <= 3 and window['by'].get(AI, 0) == 0, window


def test_five_minutes_away_read_nothing_that_did_not_change(world, dist, monkeypatch):
    got = browse(world, dist, monkeypatch, [{'open': True, 'name': 'start'}, {'away': 301000, 'name': 'five_minutes_away'}], {}, clock=True)
    window = got['five_minutes_away'][0]
    assert not window['twice'] and window['all'] < 8, window
    assert not [a for a in (WAITING, JOBS, ACTIONS, HEAD, AI) if a in window['by']], window
