"""Verifier negative tests for CI-FAIR (not part of the branch): the denial cache never lets business B
exceed its own limit, never counts A's refusals against B, and never answers for another token or business."""
import time

import psycopg
import pytest

pytestmark = pytest.mark.isolation
LIMIT = 6


def member_of(s, ws, person=None, role='member'):
    p = person or s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                  (ws, p.user_id, role))
    return p


def hits(s, bucket):
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        row = c.execute("select coalesce(sum(hits), 0) from kalmex_private.rate_counts where bucket = %s "
                        "and window_start = to_timestamp(floor(extract(epoch from now()) / 60) * 60)", (bucket,)).fetchone()
        return int(row[0])


def fresh_window():
    # stay inside one counter minute for the whole test
    left = 60 - (time.time() % 60)
    if left < 40:
        time.sleep(left + 0.5)


@pytest.fixture
def world(app_stack, monkeypatch):
    from services import rate_denials
    cache = rate_denials.Denials()
    monkeypatch.setattr(rate_denials, 'denials', cache)
    monkeypatch.setenv('KALMEX_RATE_LIMITS', '1')
    monkeypatch.setenv('KALMEX_RATE_BUSINESS_RPM', str(LIMIT))
    monkeypatch.setenv('KALMEX_RATE_PERSON_RPM', str(LIMIT))
    s = app_stack
    a, wa = s.owner_with_workspace('Verify flood A')
    b, wb = s.owner_with_workspace('Verify flood B')
    return s, cache, a, wa, b, wb


def test_b_never_exceeds_its_own_limit_and_a_flood_is_not_counted_against_b(world):
    s, cache, a, wa, b, wb = world
    fresh_window()
    a_codes = [s.call('GET', '/background/settings', a.token, wa).status_code for _ in range(5 * LIMIT)]
    assert a_codes.count(200) == LIMIT, a_codes
    assert set(a_codes[LIMIT:]) == {429}, a_codes
    assert cache.get(a.token, wa), 'A denial was not cached'
    # Only A's admitted requests and its first refusal reached the counter (refused retries stopped early)
    assert hits(s, 'w:' + wa) == LIMIT + 1, hits(s, 'w:' + wa)
    assert hits(s, 'w:' + wb) == 0, "A's flood was counted against B"
    assert cache.get(b.token, wb) is None, "A's denial created an entry for B"
    b_codes = [s.call('GET', '/background/settings', b.token, wb).status_code for _ in range(3 * LIMIT)]
    assert b_codes[:LIMIT] == [200] * LIMIT, f'B refused before its own limit: {b_codes}'
    assert b_codes.count(200) == LIMIT, f'B exceeded its own limit: {b_codes}'
    assert set(b_codes[LIMIT:]) == {429}
    assert hits(s, 'w:' + wb) == LIMIT + 1
    # B's token pointed at A is refused by membership, not served A's cached 429
    assert s.call('GET', '/background/settings', b.token, wa).status_code == 403


def test_one_person_in_two_businesses_keeps_each_business_separate(world):
    s, cache, a, wa, b, wb = world
    fresh_window()
    both = member_of(s, wb, person=s.sign_up(), role='member')
    member_of(s, wa, person=both, role='member')
    codes_a = [s.call('GET', '/background/settings', both.token, wa).status_code for _ in range(2 * LIMIT)]
    assert codes_a.count(200) == LIMIT and codes_a[-1] == 429, codes_a
    assert cache.get(both.token, wa) and cache.get(both.token, wb) is None
    codes_b = [s.call('GET', '/background/settings', both.token, wb).status_code for _ in range(LIMIT)]
    assert codes_b == [200] * LIMIT, f'a denial in A followed the person into B: {codes_b}'


def test_a_person_limit_in_a_does_not_refuse_a_colleague_through_the_cache(world, monkeypatch):
    s, cache, a, wa, b, wb = world
    monkeypatch.setenv('KALMEX_RATE_BUSINESS_RPM', str(100 * LIMIT))
    fresh_window()
    colleague = member_of(s, wa)
    codes = [s.call('GET', '/background/settings', a.token, wa).status_code for _ in range(2 * LIMIT)]
    assert codes.count(200) == LIMIT and codes[-1] == 429
    assert cache.get(a.token, wa)[0] == 'person'
    assert all(s.call('GET', '/background/settings', colleague.token, wa).status_code == 200 for _ in range(LIMIT))


def test_cached_denial_never_admits_after_the_kill_switch_is_removed_or_returns_data(world, monkeypatch):
    s, cache, a, wa, b, wb = world
    from services import rate_limits
    fresh_window()
    for _ in range(LIMIT + 2):
        r = s.call('GET', '/background/settings', a.token, wa)
    assert r.status_code == 429 and cache.get(a.token, wa)
    assert 'settings' not in r.text.lower() or 'too many' in r.text.lower()
    # a forged copy of A's token (other signature) is not served from the cache: it fails live authentication
    head, body, sig = a.token.split('.')
    forged = '.'.join([head, body, sig[::-1]])
    assert s.call('GET', '/background/settings', forged, wa).status_code == 401
    # the kill switch for B only does not lift A's cached refusal
    monkeypatch.setattr(rate_limits, '_switched_off', lambda ws: ws == wb)
    assert s.call('GET', '/background/settings', a.token, wa).status_code == 429
