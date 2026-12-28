"""S28 - CHAT-EXCHANGE-WINDOW: the share link of a document opens only for people signed in to the same business
(owner, 6 Dec: "Only my business"; no public link), on a database built with every migration, through the real
backend and PostgREST.

The link (frontend/src/hud/chat2/shareFiles.js resultLink) is an address of the app, `/history?tab=results&result=<rid>`,
with no token in it. The History result view reads the document through GET /history/results/{rid}, and that read is
the one place the access is checked, on the server, by business membership (DECISIONS.md "Where the link is checked"):
the sign-in (401), the business header against the person's memberships (403), the result's own business (404 for
another business's), then the row's rules (its author, or shared with the business).

    L1  before it is shared, only its author opens it: a member of the same business gets 404
    L2  shared by its author (Copy link shares first: POST /history/results/{rid}/share), a member of the same
        business opens it (200) and reads its text
    L3  with no sign-in the link opens nothing (401), and the answer does not carry the document's text
    L4  the owner of another business, signed in to their own business, gets 404 (not found there)
    L5  the owner of another business who names the result's business gets 403 (not a member); a made-up business
        id is refused the same way
    L6  only the author shares it or takes it back: a member's share is refused, before and after it is shared
Fakes only: no model, no outside service.
"""
from __future__ import annotations

import uuid

import pytest

from db.tests.test_request_record import call, db, team  # noqa: F401
from db.tests.test_work_answer_results_db import REPORT, engine_payload, running

MARK = 'MARK-share'


@pytest.fixture(scope='module')
def report(team):
    """One report of the owner, saved by the engine's path as a result of the owner's private chat: (t, rid)."""
    t = dict(team)
    with db(t['s']) as c:
        wid, _, lease = running(c, t, 'owner')
        m = engine_payload(wid, 'share')
        with c.transaction():
            call(c, 'kalmex_work_made_save', t['ws'], wid, lease, m)
        (rid,), = c.execute('select id from public.kalmex_chat_results where user_id = %s and job_id = %s',
                            (t['ws'], m['job_id'])).fetchall()
    assert MARK in REPORT.format(who='share')
    return t, str(rid)


def opens(t, rid, who, ws=None):
    """GET of the link's read as `who` (None: no sign-in) for business `ws` (default: the result's business)."""
    token = t[who].token if who else None
    return t['s'].call('GET', f'/history/results/{rid}', token, ws or t['ws'])


def share(t, rid, who, on):
    return t['s'].call('POST', f'/history/results/{rid}/share', t[who].token, t['ws'], json={'shared': on})


def test_l1_before_it_is_shared_only_its_author_opens_it(report):
    t, rid = report
    mine = opens(t, rid, 'owner')
    assert mine.status_code == 200 and MARK in mine.text, mine.text
    for who in ('admin', 'member'):
        r = opens(t, rid, who)
        assert r.status_code == 404 and MARK not in r.text, (who, r.status_code)


def test_l2_to_l5_shared_the_business_opens_it_and_nobody_outside(report):
    t, rid = report
    r = share(t, rid, 'owner', True)
    assert r.status_code == 200 and r.json().get('shared') is True, r.text
    try:
        # L2: every member of the same business
        for who in ('owner', 'admin', 'member'):
            r = opens(t, rid, who)
            assert r.status_code == 200 and MARK in r.text, (who, r.status_code)
        # L3: no sign-in
        r = opens(t, rid, None)
        assert r.status_code == 401 and MARK not in r.text, r.status_code
        # L4: another business's owner, in their own business
        r = opens(t, rid, 'other', t['other_ws'])
        assert r.status_code == 404 and MARK not in r.text, r.status_code
        # L5: another business's owner naming the result's business, or a made-up one
        r = opens(t, rid, 'other', t['ws'])
        assert r.status_code == 403 and MARK not in r.text, r.status_code
        r = opens(t, rid, 'other', str(uuid.uuid4()))
        assert r.status_code == 403 and MARK not in r.text, r.status_code
        # L6: a member who can read it now still may not change its sharing
        r = share(t, rid, 'member', False)
        assert r.status_code != 200, r.text
        assert opens(t, rid, 'member').status_code == 200, 'still shared'
    finally:
        r = share(t, rid, 'owner', False)
        assert r.status_code == 200, r.text
    r = opens(t, rid, 'member')
    assert r.status_code == 404, 'unshared again: the member is refused again'


def test_l6_only_the_author_shares_it(report):
    t, rid = report
    r = share(t, rid, 'member', True)
    assert r.status_code != 200, r.text
    assert opens(t, rid, 'member').status_code == 404, 'still unshared'
