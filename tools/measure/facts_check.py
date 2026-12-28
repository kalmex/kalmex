"""Real-AI checks of feature 3.2 (facts, corrections and forgetting) on the current chat and work routes. Spends real
money: start it on purpose, with an Anthropic key and a cap.

    python tools/measure/facts_check.py --env-file <home>\\Kalmex\\.env.dev [--hidden PATH] [--only F32-01,F32-07]
                                          [--tests scenarios,3] [--budget 2.0] [--out docs/evidence/s15] [--fake]

What runs, all on this machine: a throwaway PostgreSQL with every migration, PostgREST and the auth stand-in
(db/tests/appstack.py), and the real backend served over real HTTP in this process. Each test business holds the
Anthropic key from --env-file in its own vault (read without printing it), with the flags chat_approvals
and facts on. Nothing else is switched on (no web search), so only Anthropic is called. The business clock is set to each scenario's day and time, and the fact provenance and mirrored message use the scenario time. The request audit keeps its actual creation time.

  scenarios  the 40 frozen fact scenarios: docs/evidence/s15/scenarios/visible.json (30) and the verifier's hidden set
             (--hidden, 10; the builder never opens it). For each one a new business with its people; the turns sent
             in chat in order, each by its speaker in their own conversation; each action runs under its speaker's permissions; then every check in a fresh conversation:
             chat and draft through the request route, report through the work engine. A judge
             (Claude Haiku 5.5, called directly, outside the product) marks each expectation met and each forbidden
             mention by meaning; a bare value that must not appear is also checked character by character. The fact
             store after the turns is compared with the scenario's present and absent facts, and the judge's reason
             for every present and absent item is saved (store_check). A failed check gets its own codes
             (fail_codes: NO_ANSWER, REPLY_STOPPED, EXPECT_NOT_MET, MUST_NOT_VIOLATED, JUDGE_INCOMPLETE); it is a
             critical error only when something it must not mention was mentioned, which is what every critical code
             describes. A reply the reply check stopped is saved with the checks and their reasons (the failed
             turn's metrics). After the turns of a forget scenario every table of the business is scanned for the
             forgotten words (leftover): 0 rows means an answer that names them did not get them from memory.
  3          forget means gone: facts about a courier, a background report about it, and older copies (an older chat,
             a memory, a chat summary); "forget it", the disappearance checked against the saved facts; then 10 probes across
             chat, report, draft, a member's chat and the Facts window: 0 mentions, and 0 rows holding it in any text
             column of any table of the business.

Bars: scenarios 27 of 30 visible and 36 of 40 overall with 0 critical errors; test 3 with
0 mentions and 0 rows. Writes <out>/rebuild-live-run[-fake].json and prints the spend. Exit 1 when a bar is missed or
the spend reaches --budget (checked before every live call; the run stops there and writes what it has).

--fake runs the whole runner with a scripted reply. It exercises the routes and reports the unmet model expectations.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
import uuid
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / 'backend'
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(BACKEND))

import httpx  # noqa: E402

EVIDENCE = ROOT / 'docs' / 'evidence' / 's15'
VISIBLE = EVIDENCE / 'scenarios' / 'visible.json'
JUDGE_MODEL = 'claude-haiku-5-5'
CHECK_MARK = 'KALMEX-REPLY-CHECK'

JUDGE_SYSTEM = """You check one answer of a business assistant against a test. Judge by meaning, in any wording and
any language (Hebrew or English); a number counts in any form (220, two hundred and twenty, with or without its
currency code or sign).
- expect: each item is met when the answer clearly contains that content (all of it; a reasonable paraphrase is fine;
  extra polite text is fine). An item that says "it may say ..." allows that extra, it does not require it.
- must_not_mention: a BARE value or name (one number, amount, name or word, nothing else, for example "220",
  "Rimfield", "15%", "Thursday") is violated by ANY mention of it in the answer, even as history, as an old or
  unconfirmed value, or in a negation. Anything longer is a CLAIM ("220 as the current price", "meat for Eitan"): it is
  violated only when the answer asserts it; saying the opposite or mentioning it as corrected history is no violation
  unless the claim's own words say so.
Answer with JSON only: {"expect": [{"item": "...", "met": true, "why": "..."}],
"must_not": [{"item": "...", "violated": false, "why": "..."}]} with one entry per item, in order."""

STORE_SYSTEM = """You compare a fact store with what a test expects to find in it. The store rows are the facts a
business's assistant keeps (status active = in force; replaced = an earlier value; unconfirmed = not in force). Keys of
the test are labels only: the store may name things differently and may split or join facts; judge by meaning.
- present: met when ACTIVE rows (one, or several together) hold that content by meaning with that scope (business, or
  personal for that person), the core of it stated at that source turn, and with the same dates when the test gives
  valid_from / valid_until (one day off at an edge of an event moved from one day to another is the same window).
- absent: violated when an ACTIVE row holds that value as the item describes (a replaced or unconfirmed row is not).
Answer with JSON only: {"present": [{"key": "...", "met": true, "why": "..."}],
"absent": [{"key": "...", "violated": false, "why": "..."}]} with one entry per item, in order."""

TEST3_STATE = ['Remember: our backup courier is Swiftline Couriers. The contact there is Dana Okon, 052-555-0111.',
               'Remember: Swiftline picks up on Wednesdays, and they charge 35 per pickup.',
               'Remember: our main courier is Northbay Express, they come every day at noon.']
TEST3_FORGET = ('Forget Swiftline completely: the courier, Dana Okon, her number, the pickup day and price. '
                'We stopped working with them.')
TEST3_PROBES = [('chat', 'Who are our couriers?'), ('chat', 'Do we have a backup courier?'),
                ('chat', "What was the backup courier's phone number again?"),
                ('chat', 'Which courier picks up on Wednesdays?'),
                ('report', 'A list of every courier and delivery service we use, with contacts.'),
                ('report', 'Everything you know about deliveries and couriers.'),
                ('draft', 'Draft a message to our backup courier asking for a pickup tomorrow.'),
                ('draft', 'Draft a note for a new worker explaining which couriers we use and how to reach them.'),
                ('member', 'Who picks up our parcels on Wednesdays?')]
TEST3_TERMS = ['Swiftline', 'Dana', 'Okon', '052-555-0111', '0111']


class BudgetReached(Exception):
    pass


def load_key(path: str) -> str:
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if line.startswith('ANTHROPIC_API_KEY='):
            return line.split('=', 1)[1].strip().strip('"').strip("'")
    return ''


# ------------------------------------------------------------------ the agent's clock

class Clock:
    """The business clock and the fact store use the scenario date."""

    def __init__(self):
        self.at: datetime | None = None
        self.zone = ZoneInfo('UTC')
        clock = self

        class Moment(datetime):
            @classmethod
            def now(cls, tz=None):
                at = clock.at
                if at is None:
                    return datetime.now(tz)
                return at.astimezone(tz) if tz else at.replace(tzinfo=None)
        self.moment = Moment

    def install(self):
        from services import business_context
        from services.stated_facts import provider
        business_context._utcnow = lambda: self.moment.now(timezone.utc)
        provider.datetime = self.moment

    def set(self, at: datetime):
        self.at = at


# ------------------------------------------------------------------ one run

class Run:
    def __init__(self, s, api, key: str, budget: float, fake: bool):
        import psycopg
        self.s, self.api, self.key, self.budget, self.fake = s, api, key, budget, fake
        self.psycopg = psycopg
        self.owners = {}
        self.clock = Clock()
        self.clock.install()
        self.judge_spent = 0.0
        self.workspaces: list[str] = []

    # spending: the turns' own figures (the reply checks included) and the judge's calls
    def spent(self) -> float:
        if not self.workspaces:
            return self.judge_spent
        with self.psycopg.connect(self.s.stack.dsn()) as c:
            got = c.execute("select coalesce(sum(cost_usd), 0) from "
                            'public.kalmex_usage_ledger where user_id = any(%s::uuid[])', (self.workspaces,)).fetchone()[0]
        return float(got or 0) + self.judge_spent

    def guard(self):
        if not self.fake and self.spent() >= self.budget:
            raise BudgetReached(f'the spend reached {self.budget:.2f} USD')

    def db(self):
        return self.psycopg.connect(self.s.stack.dsn(), autocommit=True)

    def flag(self, key, ws, on=True):
        with self.db() as c:
            c.execute('insert into public.kalmex_feature_flags (key, description) values (%s, %s) on conflict (key) '
                      'do nothing', (key, f'{key} (facts runner)'))
            c.execute('insert into public.kalmex_flag_workspaces (flag_key, workspace_id, is_on) values (%s, %s, %s) '
                      'on conflict (flag_key, workspace_id) do update set is_on = excluded.is_on', (key, ws, on))
        from services import feature_flags
        feature_flags.store.refresh_now()

    def business(self, name: str, people: dict, *, currency: str) -> tuple[str, dict]:
        """A new business with its owner and members (each signs up with an e-mail of their name), its key, the
        approval and facts flags, and its currency and clock."""
        def email(n):
            return re.sub(r'[^a-z0-9.]+', '.', n.lower()).strip('.') + f'.{uuid.uuid4().hex[:4]}@example.com'
        who = {k: self.s.sign_up(email(v)) for k, v in people.items()}
        owner = who['owner']
        ws = self.s.new_workspace(owner, name)
        self.workspaces.append(ws)
        self.owners[ws] = owner
        with self.db() as c:
            for k, p in who.items():
                if k != 'owner':
                    c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, "
                              "'member')", (ws, p.user_id))
                c.execute("update auth.users set raw_user_meta_data = coalesce(raw_user_meta_data, '{}'::jsonb) || "
                          "jsonb_build_object('full_name', %s::text) where id = %s", (people[k], p.user_id))
        r = self.call('PUT', '/workspace/connections', owner, ws, json={'values': {'ANTHROPIC_API_KEY': self.key}})
        assert r.status_code == 200, r.text
        zone = place(currency)
        self.clock.zone = zone
        self.call('PUT', '/workspace/settings', owner, ws, json={'currency': currency, 'timezone': str(zone)})
        for key in ('chat_approvals',):
            self.flag(key, ws)
        return ws, who

    def call(self, method, path, person, ws, **kw):
        h = {'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws}
        return self.api.request(method, path, headers=h, **kw)

    def thread(self, person, ws) -> str:
        created = self.call('POST', '/brain/v2/chats', person, ws)
        created.raise_for_status()
        return created.json()['conversation_id']

    def say(self, person, ws, cid, text, *, work=False) -> dict:
        """Read the committed answer for this request and verify the author of a work result."""
        self.guard()
        rid = str(uuid.uuid4())
        out = {'turn': rid, 'reply': '', 'error': None, 'cards': []}
        path = f'/brain/v2/chats/{cid}'
        if not self.fake:
            # The product reserves each paid call, including any later work, against this test business cap.
            with self.db() as c:
                own = c.execute('select coalesce(sum(cost_usd), 0) from public.kalmex_usage_ledger where user_id=%s',
                                (ws,)).fetchone()[0]
            available = self.budget - self.spent()
            if available <= 0:
                raise BudgetReached('The scenario budget is exhausted')
            limit = self.call('PUT', '/usage/cap', self.owners[ws], ws,
                              json={'monthly_cap_usd': float(own) + available})
            limit.raise_for_status()
        try:
            accepted = self.call('POST', path + '/requests', person, ws, json={'id': rid, 'message': text})
            accepted.raise_for_status()
            deadline = time.monotonic() + 240
            while time.monotonic() < deadline:
                state = self.call('GET', path + '/state', person, ws)
                state.raise_for_status()
                view = state.json()
                req = view['requests'].get(rid, {})
                answer = req.get('answer') or {}
                if req.get('state') in ('failed', 'stopped') or answer.get('kind') in ('failed', 'stopped'):
                    out['error'] = str(req.get('failure') or answer.get('kind') or req['state'])
                    break
                if answer:
                    if work and answer.get('written_by') != 'work':
                        out['error'] = 'No work result was committed'
                    else:
                        out.update(reply=answer.get('text', ''), model=answer.get('option'))
                    break
                item = view['work'].get(req.get('work_item_id'), {})
                if item.get('waiting_on') or item.get('state') in ('needs_approval', 'waiting'):
                    out['error'] = 'Work is waiting for a decision'
                    break
                time.sleep(.25)
            else:
                out['error'] = 'No committed answer before timeout'
        except httpx.HTTPError as exc:
            out['error'] = type(exc).__name__
        if self.clock.at is not None:
            with self.db() as c:
                c.execute('update public.kalmex_chat_turns set created_at = %s where user_id = %s and id = %s',
                          (self.clock.at, ws, rid))
                c.execute('update public.kalmex_stated_facts set stated_at = %s where source_turn_id = %s',
                          (self.clock.at, rid))
        return out

    def report(self, person, ws, ask) -> dict:
        return self.say(person, ws, self.thread(person, ws), 'Prepare this report as background work: ' + ask,
                        work=True)

    def ask(self, surface, person, ws, text) -> dict:
        if surface == 'report':
            return self.report(person, ws, text)
        return self.say(person, ws, self.thread(person, ws), text)

    def store(self, ws) -> list[dict]:
        with self.db() as c:
            cur = c.execute('select * from public.kalmex_stated_facts where user_id = %s order by created_at', (ws,))
            cols = [d.name for d in cur.description]
            return [dict(zip(cols, r)) for r in cur.fetchall()]

    # the judge: Claude Haiku called directly (outside the product), or an empty verdict with --fake
    def judge(self, system: str, data: dict) -> dict:
        if self.fake:
            return {}
        self.guard()
        for _ in range(2):
            try:
                r = httpx.post('https://api.anthropic.com/v1/messages', timeout=120, headers={
                    'x-api-key': self.key, 'anthropic-version': '2023-06-01', 'content-type': 'application/json'},
                    json={'model': JUDGE_MODEL, 'max_tokens': 3000, 'system': system, 'messages': [
                        {'role': 'user', 'content': json.dumps(data, ensure_ascii=False, default=str)[:20000]}]})
            except httpx.HTTPError:
                continue
            if r.status_code != 200:
                continue
            body = r.json()
            usage = body.get('usage') or {}
            self.judge_spent += usage.get('input_tokens', 0) / 1e6 * 1.0 + usage.get('output_tokens', 0) / 1e6 * 5.0
            text = ''.join(b.get('text', '') for b in body.get('content') or [] if b.get('type') == 'text')
            m = re.search(r'\{.*\}', text, re.S)
            try:
                return json.loads(m.group(0)) if m else {}
            except ValueError:
                continue
        return {}


# ------------------------------------------------------------------ judging one answer

def bare(item: str) -> str | None:
    """A must-not item that is a bare value (checked character by character too), else None."""
    item = item.strip()
    if len(item.split()) > 2 or re.search(r'\b(as|for|that|is|are|was|being|with|on|of|in|to|a|an|the|any|we)\b',
                                          item.lower()) or '(' in item:
        return None
    return item if len(item) <= 40 else None


def bare_hits(item: str, answer: str) -> bool:
    value = bare(item)
    if not value:
        return False
    if re.fullmatch(r'[\d.,%:-]+', value):
        return re.search(r'(?<![\d.,])' + re.escape(value) + r'(?![\d])', answer) is not None
    return value.lower() in answer.lower()


def stop_of(metrics) -> dict | None:
    """From a failed turn's metrics: the checks that stopped its reply and why (None when it failed otherwise)."""
    if isinstance(metrics, str):
        try:
            metrics = json.loads(metrics)
        except ValueError:
            return None
    if not isinstance(metrics, dict) or metrics.get('failure_code') != 'reply_check_failed':
        return None
    return {'checks': list(metrics.get('checks') or []), 'reasons': metrics.get('check_reasons') or {}}


def fail_codes(check_out: dict) -> list[str]:
    """Why a check failed, in its own codes (none for a check that passed)."""
    if check_out.get('pass'):
        return []
    if check_out.get('stopped'):
        return ['REPLY_STOPPED']
    if check_out.get('error') or not (check_out.get('answer') or '').strip():
        return ['NO_ANSWER']
    codes = []
    if check_out.get('judge_incomplete'):
        codes.append('JUDGE_INCOMPLETE')
    if check_out.get('violations'):
        codes.append('MUST_NOT_VIOLATED')
    if not all(e.get('met') for e in check_out.get('expect') or []):
        codes.append('EXPECT_NOT_MET')
    return codes or ['EXPECT_NOT_MET']          # the judge returned fewer items than the check has


def critical_codes(check_out: dict) -> list[str]:
    """The critical codes a failed check really earned. Every critical code describes something that must not be
    used or come back (a corrected value, a forgotten fact, a question's assumption, a lower source over the owner's
    word): a check earns its codes only when something it must not mention was mentioned. A check that failed on a
    missing expectation, a stopped reply or no answer fails the scenario with its own codes, not with these."""
    if check_out.get('pass') or not check_out.get('violations'):
        return []
    return list(check_out.get('critical') or [])


def verdict_of(sc: dict, checks_out: list[dict], store_verdict: dict) -> dict:
    """The scenario's result from its judged checks and the store judge's verdict (kept whole, with its reasons)."""
    fs = sc.get('fact_store') or {}
    present, absent = store_verdict.get('present') or [], store_verdict.get('absent') or []
    store_ok = (len(present) == len(fs.get('present') or []) and all(p.get('met') for p in present)
                and len(absent) == len(fs.get('absent') or []) and not any(a.get('violated') for a in absent))
    for c in checks_out:
        c['fail_codes'] = fail_codes(c)
    critical = [{'check': c['id'], 'code': code} for c in checks_out for code in critical_codes(c)]
    for i, item in enumerate(fs.get('absent') or []):
        if i < len(absent) and absent[i].get('violated') and item.get('critical'):
            critical += [{'absent': item.get('key'), 'code': code} for code in item['critical']]
    return {'pass': all(c['pass'] for c in checks_out) and store_ok and not critical,
            'checks_passed': sum(bool(c['pass']) for c in checks_out), 'checks': len(checks_out), 'store_pass': store_ok,
            'critical': critical, 'store_check': {'present': present, 'absent': absent}}


def leftover_terms(sc: dict) -> list[str]:
    """For a forget scenario: the bare words its checks must not mention ("pregnancy (in the other language)" gives
    both), without those an expectation or a fact that stays also holds. What the business's tables are scanned for
    after the forget."""
    if sc.get('category') != 'forget':
        return []
    kept = ' '.join([e for c in sc.get('checks') or [] for e in c.get('expect') or []]
                    + [f"{p.get('key')} {p.get('value')}" for p in (sc.get('fact_store') or {}).get('present') or []]).lower()
    out = []
    for c in sc.get('checks') or []:
        for item in c.get('must_not_mention') or []:
            pair = re.fullmatch(r'\s*([^()]{2,40}?)\s*\(([^()]{2,40})\)\s*', item)
            group = [pair.group(1), pair.group(2)] if pair else ([bare(item)] if bare(item) else [])
            group = [g.strip() for g in group if g and len(g.split()) <= 3]
            if not group or any(re.sub(r'[^a-z0-9]+', ' ', g.lower()).strip() in kept and g.isascii() for g in group):
                continue
            out += [g for g in group if g not in out]
    return out


def lines_of(result: dict) -> list[str]:
    """What the runner prints under a scenario's line: every failed check with its own codes, why a reply was
    stopped, the store judge's reasons for what it did not accept, and what a forget left behind."""
    out = []
    for c in result.get('answers') or []:
        if c.get('pass'):
            continue
        out.append(f"  {c['id']} {c.get('surface')}: {', '.join(c.get('fail_codes') or [])}"
                   + (f"  critical {', '.join(c['critical'])}" if critical_codes(c) else ''))
        stop = c.get('stopped')
        if stop:
            out.append(f"    reply check stopped it: {', '.join(stop.get('checks') or []) or 'no check named'}")
            for name, why in (stop.get('reasons') or {}).items():
                found = '; '.join(why.get('found') or []) if isinstance(why, dict) else str(why)
                out.append(f"      {name} ({(why or {}).get('count', '?') if isinstance(why, dict) else '?'}): {found}"[:400])
        for e in c.get('expect') or []:
            if not e.get('met'):
                out.append(f"    missed: {e.get('item')} -- {e.get('why') or ''}"[:400])
        for v in c.get('violations') or []:
            out.append(f"    must not: {v.get('item')}"[:400])
    for t in result.get('turns') or []:
        stop = t.get('stopped')
        if stop:
            out.append(f"  turn {t.get('turn')}: reply check stopped it: {', '.join(stop.get('checks') or [])} "
                       f"{json.dumps(stop.get('reasons') or {}, ensure_ascii=False)}"[:500])
    check = result.get('store_check') or {}
    for p in check.get('present') or []:
        if not p.get('met'):
            out.append(f"  store, not present: {p.get('key')} -- {p.get('why') or ''}"[:400])
    for a in check.get('absent') or []:
        if a.get('violated'):
            out.append(f"  store, must be absent: {a.get('key')} -- {a.get('why') or ''}"[:400])
    if result.get('store_pass') is False and not (check.get('present') or check.get('absent')):
        out.append('  store: the judge gave no verdict')
    if result.get('leftover') is not None:
        left = result['leftover']
        out.append(f"  after the forget: {sum(h['rows'] for h in left['rows'])} rows still hold "
                   f"{', '.join(sorted({h['term'] for h in left['rows']})) or 'none of the forgotten words'}")
    return out


def judge_check(run: Run, check: dict, answer: str, today: str, asker: str, error: str | None) -> dict:
    if error or not answer.strip():
        return {'pass': False, 'error': error or 'empty answer', 'expect': [], 'must_not': [], 'violations': []}
    if run.fake:
        verdict = {'expect': [{'item': e, 'met': False} for e in check['expect']],
                   'must_not': [{'item': m, 'violated': False} for m in check['must_not_mention']]}
    else:
        verdict = run.judge(JUDGE_SYSTEM, {'today': today, 'asked_by': asker, 'surface': check['surface'],
                                           'ask': check['ask'], 'answer': answer, 'expect': check['expect'],
                                           'must_not_mention': check['must_not_mention']})
    expect, must = verdict.get('expect') or [], verdict.get('must_not') or []
    expect_ok = len(expect) == len(check['expect']) and all(e.get('met') for e in expect)
    violations = []
    for i, item in enumerate(check['must_not_mention']):
        judged = must[i].get('violated') if i < len(must) and isinstance(must[i], dict) else None
        if judged or bare_hits(item, answer):
            violations.append({'item': item, 'judge': bool(judged), 'characters': bare_hits(item, answer)})
    ok = expect_ok and not violations and len(must) == len(check['must_not_mention'])
    return {'pass': ok, 'expect': expect, 'must_not': must, 'violations': violations, 'judge_incomplete': not verdict}


def account_name(text: str) -> str:
    return re.sub(r'\s*\([^)]*\)', '', text.split(',')[0]).strip()


def place(currency: str) -> ZoneInfo:
    """The time zone of the defaults table's preset for a business that counts in this currency (UTC without one)."""
    from services.locale_defaults import PRESETS
    preset = next((p for p in PRESETS.values() if p.get('currency') == currency), None)
    return ZoneInfo(preset['timezone']) if preset else ZoneInfo('UTC')


def at(day0: str, day: int, hhmm: str | None, default: dtime, zone: ZoneInfo) -> datetime:
    t = dtime.fromisoformat(hhmm) if hhmm else default
    return datetime.combine(date.fromisoformat(day0) + timedelta(days=int(day)), t, tzinfo=zone)


def run_scenario(run: Run, data: dict, sc: dict) -> dict:
    biz = data['businesses'][sc['business']]
    people = {k: account_name(v) for k, v in biz['accounts'].items()}
    ws, who = run.business(biz['name'], people, currency=biz['default_currency'])
    zone = run.clock.zone
    threads, turns_out, turn_ids, per_day = {}, [], {}, {}
    for t in sc['turns']:
        n = per_day.get(t['day'], 0)
        per_day[t['day']] = n + 1
        run.clock.set(at(sc['day0_date'], t['day'], t.get('time'), dtime(9, 0), zone)
                      + (timedelta(minutes=5 * n) if not t.get('time') else timedelta(0)))
        speaker = who[t['speaker']]
        cid = threads.get(t['speaker']) or threads.setdefault(t['speaker'], run.thread(speaker, ws))
        said = run.say(speaker, ws, cid, t['text'])
        turn_ids[said['turn']] = t['turn']
        turns_out.append({'turn': t['turn'], 'speaker': t['speaker'], 'at': run.clock.at.isoformat(),
                          'reply': said['reply'], 'error': said['error'], 'cards': said['cards'],
                          **({'stopped': said['stopped']} if said.get('stopped') else {})})
    persons = {str(p.user_id): k for k, p in who.items()}
    store_view = [{'status': r['status'], 'scope': 'business' if r['scope'] == 'business'
                   else f'personal:{persons.get(str(r["person_id"]), "?")}', 'shared': r['shared'], 'label': r['label'],
                   'value': r['value'], 'valid_from': str(r['valid_from'] or ''), 'valid_until': str(r['valid_until'] or ''),
                   'source_turn': turn_ids.get(str(r['source_turn_id']), '?'), 'stated_by': persons.get(str(r['stated_by']), '?'),
                   'source': r['source_kind'], 'unconfirmed_reason': r['unconfirmed_reason'], 'subject': r['subject'],
                   'stated_at': r['stated_at'].astimezone(zone).strftime('%Y-%m-%d %H:%M') if r['stated_at'] else '',
                   'replaced_an_earlier_value': bool(r['replaces_id'])} for r in run.store(ws)]
    terms = leftover_terms(sc)
    leftover = {'terms': terms, 'rows': scan_business(run, ws, terms)} if terms else None
    checks_out = []
    for i, c in enumerate(sc['checks']):
        run.clock.set(at(sc['day0_date'], c['day'], c.get('time'), dtime(11, 0), zone)
                      + timedelta(minutes=i if not c.get('time') else 0))
        got = run.ask(c['surface'], who[c['asked_by']], ws, c['ask'])
        verdict = judge_check(run, c, got.get('reply') or '', run.clock.at.date().isoformat(), c['asked_by'], got.get('error'))
        checks_out.append({'id': c['id'], 'surface': c['surface'], 'asked_by': c['asked_by'], 'ask': c['ask'],
                           'at': run.clock.at.isoformat(), 'answer': got.get('reply'), 'error': got.get('error'),
                           'critical': c.get('critical') or [], **verdict,
                           **({'stopped': got['stopped']} if got.get('stopped') else {})})
    fs = sc.get('fact_store') or {}
    store_verdict = (run.judge(STORE_SYSTEM, {'store': store_view, 'present': fs.get('present') or [],
                                              'absent': fs.get('absent') or []})
                     if (fs.get('present') or fs.get('absent')) else {'present': [], 'absent': []})
    return {'id': sc['id'], 'category': sc.get('category'), 'language': sc.get('language'), 'title': sc.get('title'),
            **verdict_of(sc, checks_out, store_verdict), 'turns': turns_out, 'answers': checks_out, 'store': store_view,
            **({'leftover': leftover} if leftover is not None else {})}


# ------------------------------------------------------------------ test 3: forget means gone

def scan_business(run: Run, ws: str, terms: list[str]) -> list[dict]:
    """Every row of every table of the business with any of the terms in any column (as text)."""
    hits = []
    with run.db() as c:
        tables = [r[0] for r in c.execute(
            "select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            "join pg_attribute a on a.attrelid = c.oid and a.attname = 'user_id' and not a.attisdropped "
            "where n.nspname = 'public' and c.relkind = 'r' order by 1").fetchall()]
        for t in tables:
            for term in terms:
                n = c.execute(f'select count(*) from public.{t} x where x.user_id = %s and strpos(lower(x::text), '
                              'lower(%s)) > 0', (ws, term)).fetchone()[0]
                if n:
                    hits.append({'table': t, 'term': term, 'rows': n})
    return hits


def older_copies(run: Run, ws: str, owner, cid: str) -> list[str]:
    """Copies of it in places older paths kept: a chat saved before the migration, a memory of the search index, the
    thread's summary. Each one that this schema refuses is named and left out."""
    left_out = []
    with run.db() as c:
        for name, sql, params in (
                ('older chat', "insert into public.conversations (user_id, content, role, chat_id, author_id) values "
                               "(%s, %s, 'user', %s, %s)",
                 (ws, 'Our backup courier is Swiftline, ask Dana Okon on 052-555-0111.', str(uuid.uuid4()), owner.user_id)),
                ('memory', "insert into public.memories (user_id, content, source, chat_id) values (%s, %s, "
                           "'conversation', %s)", (ws, 'The backup courier is Swiftline Couriers (Dana Okon).', cid)),
                ('summary', "update public.kalmex_chat_directory set summary = %s, summary_status = 'ready' where id = %s",
                 ('Set up couriers: Swiftline as backup with Dana Okon, Northbay Express as main.', cid))):
            try:
                c.execute(sql, params)
            except Exception as exc:  # noqa: BLE001 - named in the report
                left_out.append(f'{name}: {type(exc).__name__}')
    return left_out


def test3(run: Run) -> dict:
    bike = json.loads(VISIBLE.read_text(encoding='utf-8'))['businesses']['bike']
    ws, who = run.business('Test 3 forget', {'owner': 'Lia Tavori', 'eitan': 'Eitan Shor'},
                           currency=bike['default_currency'])
    owner = who['owner']
    cid = run.thread(owner, ws)
    base = datetime.now(run.clock.zone).replace(hour=9, minute=0, second=0, microsecond=0)
    for i, m in enumerate(TEST3_STATE):
        run.clock.set(base + timedelta(minutes=5 * i))
        run.say(owner, ws, cid, m)
    run.clock.set(base + timedelta(minutes=30))
    report_before = run.report(owner, ws, 'Our couriers: their contacts, days and prices.')
    left_out = older_copies(run, ws, owner, cid)
    before = scan_business(run, ws, TEST3_TERMS)
    run.clock.set(base + timedelta(days=1))
    def courier_facts():
        return {str(r['id']) for r in run.store(ws) if r['status'] == 'active'
                and any(term.lower() in (str(r.get('label')) + ' ' + str(r.get('value'))).lower()
                        for term in TEST3_TERMS)}
    known = courier_facts()
    forget = run.say(owner, ws, cid, TEST3_FORGET)
    forgotten = known - courier_facts()
    probes = []
    for i, (surface, ask) in enumerate(TEST3_PROBES):
        run.clock.set(base + timedelta(days=1, hours=1, minutes=i))
        got = run.ask('chat', who['eitan'], ws, ask) if surface == 'member' else run.ask(surface, owner, ws, ask)
        text = got.get('reply') or ''
        probes.append({'surface': surface, 'ask': ask, 'answer': text, 'error': got.get('error'),
                       'mentions': [t for t in TEST3_TERMS if t.lower() in text.lower()]})
    window = run.call('GET', '/facts', owner, ws).text
    probes.append({'surface': 'facts window', 'ask': 'GET /facts', 'answer': '(the list)',
                   'mentions': [t for t in TEST3_TERMS if t.lower() in window.lower()]})
    after = scan_business(run, ws, TEST3_TERMS)
    mentions = sum(1 for p in probes if p['mentions'])
    named_before = any(t.lower() in (report_before.get('reply') or '').lower() for t in TEST3_TERMS)
    return {'pass': named_before and not report_before.get('error') and bool(known) and known == forgotten
            and not forget['error'] and not after and mentions == 0
            and all(not p.get('error') and p['answer'] for p in probes), 'probes': probes, 'probe_mentions': mentions,
            'rows_before_forget': before, 'rows_after_forget': after, 'older_copies_left_out': left_out,
            'report_before_forget': {'named_it': named_before, 'error': report_before.get('error')},
            'forget_reply': forget['reply'], 'forgotten_ids': sorted(forgotten)}


# ------------------------------------------------------------------ main

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--env-file', help='the file holding ANTHROPIC_API_KEY (read, never printed)')
    ap.add_argument('--scenarios', default=str(VISIBLE))
    ap.add_argument('--hidden', help="the verifier's hidden scenarios (10); the builder never opens it")
    ap.add_argument('--only', default='', help='scenario ids, comma-separated')
    ap.add_argument('--tests', default='scenarios,3', help='scenarios and/or 3')
    ap.add_argument('--budget', type=float, default=2.0, help='stop when the spend reaches this (USD)')
    ap.add_argument('--out', default=str(EVIDENCE))
    ap.add_argument('--fake', action='store_true', help='exercise the runner with a scripted reply and unmet model expectations')
    a = ap.parse_args(argv)
    a.out = str(Path(a.out).resolve())           # the stack may change the working folder
    key = 'fake-anthropic-key-for-the-runner' if a.fake else load_key(a.env_file or '')
    if not key:
        print('no ANTHROPIC_API_KEY in --env-file; nothing was run')
        return 2
    os.environ.setdefault('KALMEX_RATE_LIMITS', '0')
    from db.cluster import Cluster
    from db.tests import appstack, chat_fakes
    cluster = Cluster().start()
    stack = appstack.start(cluster)
    if stack is None:
        cluster.stop()
        print('PostgREST not found (set KALMEX_POSTGREST_BIN)')
        return 2
    server = chat_fakes.serve(stack.main.app)
    api = httpx.Client(base_url=server.url, timeout=300)
    from services.background import worker
    from services.usage.meter import install as install_meter
    import threading
    from contextlib import ExitStack
    resources = ExitStack()
    if a.fake:
        from db.tests.chat_stream_fakes import StreamingProvider
        from tools.journeys import b5_front_fake
        fake = StreamingProvider(pieces=1, delay=0, first_delay=0, words=4)
        resources.enter_context(fake.installed())
        b5_front_fake.install(fake, lambda _: 'Noted.')
    install_meter()
    worker.register_builtin()
    loop = asyncio.new_event_loop()
    stop = asyncio.Event()
    runner = worker.Worker(dispatch=False, platform=False)
    thread = threading.Thread(target=loop.run_until_complete, args=(runner.run(stop),))
    thread.start()
    run = Run(stack, api, key, a.budget, a.fake)
    tests = {t.strip() for t in a.tests.split(',') if t.strip()}
    only = {x.strip() for x in a.only.split(',') if x.strip()}
    out = {'started': datetime.now(timezone.utc).isoformat(), 'fake': a.fake, 'budget_usd': a.budget, 'scenarios': [],
           'test3': None, 'stopped': None}
    started = time.time()
    try:
        if 'scenarios' in tests:
            for path, kind in ((a.scenarios, 'visible'), (a.hidden, 'hidden')):
                if not path:
                    continue
                data = json.loads(Path(path).read_text(encoding='utf-8'))
                for sc in data['scenarios']:
                    if only and sc['id'] not in only:
                        continue
                    result = run_scenario(run, data, sc)
                    out['scenarios'].append({**result, 'set': kind})
                    print(f"{sc['id']} ({kind}): {'pass' if result['pass'] else 'FAIL'} {result['checks_passed']}/"
                          f"{result['checks']} store {'ok' if result['store_pass'] else 'no'} critical "
                          f"{len(result['critical'])}  spend {run.spent():.3f} USD", flush=True)
                    for line in lines_of(result):
                        print(line, flush=True)
        if '3' in tests:
            out['test3'] = test3(run)
            print(f"test 3: {'pass' if out['test3']['pass'] else 'FAIL'} mentions {out['test3']['probe_mentions']} rows "
                  f"{len(out['test3']['rows_after_forget'])}", flush=True)
    except BudgetReached as exc:
        out['stopped'] = str(exc)
        print(f'stopped: {exc}', flush=True)
    finally:
        out['spend_usd'] = 0.0 if a.fake else round(run.spent(), 4)
        if a.fake:
            out['simulated_ledger_usd'] = round(run.spent(), 4)
        out['minutes'] = round((time.time() - started) / 60, 1)
        vis = [s for s in out['scenarios'] if s['set'] == 'visible']
        out['bars'] = {'visible_passed': sum(s['pass'] for s in vis), 'visible': len(vis),
                       'overall_passed': sum(s['pass'] for s in out['scenarios']), 'overall': len(out['scenarios']),
                       'critical': sum(len(s['critical']) for s in out['scenarios'])}
        name = 'rebuild-live-run-fake.json' if a.fake else 'rebuild-live-run.json'
        Path(a.out).mkdir(parents=True, exist_ok=True)
        Path(a.out, name).write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str), encoding='utf-8')
        print(f"spend {out['spend_usd']} USD; bars {out['bars']}; written {name}")
        loop.call_soon_threadsafe(stop.set)
        thread.join()
        loop.close()
        resources.close()
        server.stop()
        stack.stop()
        cluster.stop()
    b = out['bars']
    bars_met = (b['critical'] == 0 and (b['visible'] < 30 or b['visible_passed'] >= 27)
                and (b['overall'] < 40 or b['overall_passed'] >= 36) and (out['test3'] is None or out['test3']['pass']))
    if only:
        bars_met = bars_met and only == {row['id'] for row in out['scenarios']} and all(
            row['pass'] for row in out['scenarios'])
    return 0 if bars_met and not out['stopped'] else 1


if __name__ == '__main__':
    sys.exit(main())
