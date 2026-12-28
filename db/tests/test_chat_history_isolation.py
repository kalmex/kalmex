"""Go / no-go test 5 of feature 3.1 (chat history), and the per-person rule decided in S13.

Test 5: from business B, list and open business A's threads and saved results, through the API and
straight to the database (REST with B's own token, and SQL as the signed-in role). Pass: 0 successes.

Per person: each person's threads are private. Member X, the owner
and an admin of the SAME business try to list, open, read, change, continue, share, retry and delete
member Y's private threads and everything made from them, through the API and straight to the database:
0 successes. Then Y shares one thread (the others read it, cannot write in it), unshares it (gone
again), and shares one result on its own (readable; its thread stays private). Positive controls: Y
reaches everything of Y's own, so the refusals are not a blanket refusal.

What is attacked is generated, not listed by hand (fix round 1, W5):

- tables: every table of the catalog with a column that names a thread or something made from one
  (conversation_id, chat_id, turn_id, memory_id, job_id, work_id) plus the thread tables themselves.
  Each must carry the person check in every rule the signed-in role can use (or be a business table
  with its reason below), and Y's fixture holds a row in every one of them (made through the real
  paths where there are any; the rest filled from the catalog with Y's ids);
- functions: every database function the signed-in role may call whose body (or the body it guards)
  touches one of those tables. Each must be guarded per person (require_chat_access for every argument
  that names a thread, a review or a result), filter per person in its body, or be a business function
  with its reason below. Each is called with Y's ids in every id argument, in each of Y's thread states
  (a thread with a reply still working, an idle thread with a failed reply, a thread whose summary is
  being written), and once on the caller's own thread with Y's other ids (cross-thread reads); a
  fingerprint of every row of Y's is compared after each call. Y's own call must succeed in at least
  one of those states (rolled back), so the fixture holds the state the body accepts;
- routes: every route whose path names a row of Y's (thread, turn, result, job, room, file, review,
  question, memory, work), built from the route's own body model, and every route without path ids.

Each finding is printed as one "[s13 privacy] REACHED: ..." or "[s13 privacy] UNCLASSIFIED: ..." line that
names the place (db/tools/mutation_check.py reads them).

The CI isolation job runs this file (its name has "isolation"). Evidence when KALMEX_WRITE_EVIDENCE=1:
docs/evidence/s13/test5-isolation.json.
"""
from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path

import httpx
import psycopg
import pytest

from db.tests import chat_fakes

ROOT = Path(__file__).resolve().parents[2]
HTTP = httpx.Client(timeout=30)
ATTEMPTS: list[dict] = []          # {'who', 'where', 'what', 'succeeded'}
CATALOG: dict = {}

# columns that name a thread or something made from one, with the kind of id they hold
LINK_COLUMNS = {'conversation_id': 'thread', 'chat_id': 'thread', 'turn_id': 'turn', 'memory_id': 'memory',
                'job_id': 'job', 'work_id': 'work'}
# the thread tables themselves (their own id)
ANCHORS = {'kalmex_chat_sessions': ('id', 'thread'), 'kalmex_chat_directory': ('id', 'thread'),
           'kalmex_chat_turns': ('id', 'turn'), 'kalmex_jobs': ('id', 'job'), 'memories': ('id', 'memory'),
           'kalmex_chat_reviews': ('id', 'review'), 'kalmex_chat_results': ('id', 'result')}
# filters that keep a query to the chats the caller may read (a person check of its own, require_chat_access, counts
# only where it runs first: first_checks below)
PERSON_FILTER = re.compile(r'readable_chats\(|own_chats\(|chats_readable_by\(|chat_writable\(|signed_in_person\(')
# the row rules of the tables (their expressions) read the same person helpers
PERSON_CHECK = re.compile(PERSON_FILTER.pattern + r'|require_chat_access\(')

# ------------------------------------------------------------------ what runs first (CORE-DEV-GREEN, the rulings of 28 Nov)
# A person check (require_chat_access) or a business role check (require_admin, require_role for admin or owner) counts
# only when it runs first and unconditionally: read statement by statement from the start of the guard, into the private
# function the guard hands the call to, it comes before any read or write. Allowed before it: the other guard checks
# (kalmex_private.require_*), the shape checks of the arguments (an IF that only raises and reads no table), and the
# lookup of the row that names the chat (an assignment the check then reads, with its "not found" raise). A check inside
# a branch that may not run does not count; the trusted server's bypass (IF NOT kalmex_private.trusted_caller() THEN
# ... END IF) runs for every person, so a check inside it does.
def _statements(code: str) -> list[str]:
    """The statements of a PL/pgSQL body (a ';' inside quoted text ends nothing), comments removed first (a comment's
    apostrophe opens no text)."""
    code = re.sub(r'--[^\n]*', '', code)
    out, cur, quote = [], [], False
    for ch in code:
        if ch == "'":
            quote = not quote
        if ch == ';' and not quote:
            out.append(''.join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append(''.join(cur))
    return [' '.join(s.lower().split()) for s in out]


def _qualified(name):
    """A registry names a table bare (public) or with its schema (kalmex_private.forgets since the soft forget)."""
    return name if '.' in name else f'public.{name}'


def _split_body(src: str) -> tuple[str, str]:
    """(declarations, statements) of a PL/pgSQL body; a SQL-language body is all statements."""
    m = re.search(r'\bbegin\b', src, re.I)
    return (src[:m.start()], src[m.end():]) if m else ('', src)


# a declaration, or a statement, that touches the database (a table, a function of the schemas, a write)
_DB_TOUCH = re.compile(r'\bfrom\s+(?:public|kalmex_private)\.|\b(?:kalmex_private|public)\.\w+\s*\(|'
                       r'\b(?:update|insert|delete)\b', re.I)
_ROLE = re.compile(r"perform kalmex_private\.require_admin\(|perform kalmex_private\.require_role\([^;]*'(?:admin|owner)'")
_LOOKUP = re.compile(r'select .* into ([\w, ]+?) from public\.\w+ \w+(?: (?:join|left join) public\.\w+ \w+ on .*?)? where |(\w+) := kalmex_private\.\w+\(')


def first_checks(src: str, private: str, name: str, resolve=None, depth: int = 0) -> tuple[set, bool, bool]:
    """(the arguments require_chat_access checks first, whether a person check runs first, whether an owner or admin
    check runs first) along the call path of a guard `src` that may hand the call to `private`. `resolve(name)` gives
    the bodies of a private function: a branch that only hands the call to one that checks first counts as checked.
    The signed-in person (kalmex_private.signed_in_person()) may be read first, in a declaration or a statement: it is
    who asks, not the chat; a refusal that compares a row with it is the person check itself."""
    checked, person, role, lookups = set(), False, False, set()
    who = re.compile(r'\b(\w+)\s+(?:\w+\s+)?:=\s*kalmex_private\.signed_in_person\(\)\s*$')

    def hands_to_checked(stmt: str) -> bool:
        m = re.search(r'\breturn kalmex_private\.(\w+)\(', stmt)
        if not m or resolve is None or depth > 2:
            return False
        bodies = resolve(m.group(1))
        return bool(bodies) and all(first_checks(b, '', m.group(1), resolve, depth + 1)[1] for b in bodies)

    def consume(text: str) -> None:
        nonlocal lookups
        lookups = {g for g in lookups if not any(re.search(rf'\b{re.escape(v)}\b', text) for v in g)}

    bodies = [src]
    if private and re.search(rf'\b(?:return|perform)\s+kalmex_private\.{re.escape(name)}\s*\(', src, re.I):
        bodies.append(private)
    for body in bodies:
        decl, code = _split_body(body)
        people = set()
        early = False
        for d in decl.split(';'):
            if ':=' not in d:
                continue
            m = who.search(' '.join(d.lower().split()))
            if m:
                people.add(m.group(1))
            elif _DB_TOUCH.search(d):
                early = True                         # a declaration that reads the database before any check
        if early:
            break
        stmts, i, handed = _statements(code), 0, False
        while i < len(stmts):
            low = stmts[i]
            nxt = stmts[i + 1] if i + 1 < len(stmts) else ''
            m = re.match(r'if not kalmex_private\.trusted_caller\(\) then (perform kalmex_private\.require_\w+\(.*)$', low)
            if m and nxt == 'end if':
                low, i = m.group(1), i + 1
            bare = re.sub(r'\bis (?:not )?distinct from\b', 'distinct', low)
            # a single IF that only raises (a nested IF is a branch, read by the IF / ELSE rule below)
            refuses = low.startswith('if ') and nxt == 'end if' and ' then if ' not in low \
                and re.search(r' then raise exception ', low) \
                and not re.search(r'\b(?:update|insert|delete|perform)\b', bare)
            names_who = 'kalmex_private.signed_in_person()' in low or any(re.search(rf'\b{re.escape(v)}\b', low)
                                                                         for v in people)
            if not low or low in ('end', 'end if'):
                pass
            elif (mw := who.match(low)):
                people.add(mw.group(1))              # who asks, read before the check
            elif low.startswith('perform kalmex_private.require_chat_access('):
                args = low[len('perform kalmex_private.require_chat_access('):]
                checked |= set(re.findall(r'\bp_\w+\b', args))
                consume(args)
                person = True
            elif _ROLE.match(low):
                role = True
            elif low.startswith('perform kalmex_private.require_'):
                pass                                 # another guard check (the business, the ids)
            elif refuses and names_who:
                consume(low)                         # refused unless the row is the asker's own: the person check
                person = True
                i += 1
            elif low.startswith('if ') and ' then if ' in low and ' raise ' in low and nxt == 'end if' \
                    and i + 3 < len(stmts) and stmts[i + 2].startswith('else perform kalmex_private.require_chat_access(') \
                    and stmts[i + 3] == 'end if' and names_who:
                # both branches check the person: the author (or a manager of a shared one) for one, the chat's
                # rights for the other
                consume(low + stmts[i + 2])
                person = True
                i += 3
            elif refuses:
                i += 1                               # a refusal of the arguments or the state: it gives nothing out
            elif low.startswith('if ') and nxt == 'end if' and not _DB_TOUCH.search(bare):
                i += 1                               # a value worked out from the arguments: it touches no table
            elif low.startswith('if ') and nxt == 'end if' and not person and not role and hands_to_checked(low) \
                    and not _DB_TOUCH.search(re.sub(r'\breturn kalmex_private\.\w+\(.*$', '', low)):
                i += 1                               # a branch that hands the call to a function that checks first
            elif re.match(r'\w+ := ', low) and not _DB_TOUCH.search(low):
                pass                                 # a value worked out from the arguments: no table is read
            elif (t := _LOOKUP.match(low)) and (person or role):
                break                                # a read after the checks: the walk is done
            elif t:
                lookups.add(tuple(v.strip() for v in (t.group(1) or t.group(2)).split(',')))
            elif re.match(r'return kalmex_private\.', low) or (body is src
                                                                and low.startswith(f'perform kalmex_private.{name}(')):
                if not person and not role and not (body is src and low.startswith(f'return kalmex_private.{name}(')) \
                        and hands_to_checked(low):
                    person = True
                handed = True
                break                                # the hand-over to the private body
            else:
                break                                # a read or a write before any check
            i += 1
        if not handed:
            break
    if lookups:                                      # a row was read that no check then looked at
        return set(), False, False
    return checked, person, role


def returns_thread_content(private_src: str, src: str, tables: set) -> bool:
    """Whether a value read from a thread table can reach the function's result (CHECK-CORE-DEV-GREEN-FIX M1: where
    the chat's content flows, not how the RETURN is written). A value is content when it is read from a thread table
    (a SELECT ... INTO, an assignment from a SELECT, a field of a row variable of a thread table) and is anything but
    its row's id, a count or an existence; an assignment from a content value is content; the result is reached by a
    RETURN (or RETURN QUERY / NEXT) or an OUT parameter set from content."""
    thread = '|'.join(map(re.escape, sorted(tables))) or '(?!)'
    reads = re.compile(rf'\bfrom\s+(?:public\.)?(?:{thread})\b')
    plain = re.compile(r"^(?:\w+\.)?id$|^count\(|^1$|^exists\b|^true$|^false$")
    rowvars = {v for v, t in re.findall(r'\b(\w+)\s+public\.(\w+)\s*;', private_src + '\n' + src) if t in tables}
    tainted: set = set()

    def content(expr: str) -> bool:
        if reads.search(expr) and not re.fullmatch(r'\(?\s*select\s+(?:count\(\*\)|1|exists.*)\s.*', expr.strip()):
            return True
        if any(re.search(rf'\b{re.escape(v)}\b', expr) for v in tainted):
            return True
        return any(re.search(rf'\b{re.escape(v)}\.(?!id\b)\w+', expr) for v in rowvars)

    for body in (private_src, src):
        for low in _statements(_split_body(body)[1]):
            sel = re.match(r'select (.*?) into (?:strict )?([\w, ]+?) from (.*)$', low)
            if sel and reads.search('from ' + sel.group(3)):
                cols = [c.strip() for c in re.split(r',(?![^()]*\))', sel.group(1))]
                outs = [v.strip() for v in sel.group(2).split(',')]
                if cols == ['*']:
                    rowvars |= set(outs)
                for i, v in enumerate(outs):
                    col = cols[i] if i < len(cols) else '*'
                    if col != '*' and not plain.match(col.split(' as ')[0].strip()):
                        tainted.add(v)
                continue
            asg = re.match(r'(\w+) := (.*)$', low)
            if asg and content(asg.group(2)):
                tainted.add(asg.group(1))
                continue
            ret = re.match(r'return (?:query |next )?(.*)$', low)
            if ret and not ret.group(1).startswith('kalmex_private.') and content(ret.group(1)):
                return True
    return False


def filters_its_reads(body: str, tables: set) -> bool:
    """A filter of the chats the caller may read counts only where it reaches a statement that reads a thread table: in
    that query itself, or through a variable set from it (`v_me := kalmex_private.signed_in_person()`, in the body or
    its declarations) that the query then reads. A call of it on its own, in a branch or not, filters nothing
    (CHECK-CORE-DEV-GREEN-FIX M1)."""
    thread = '|'.join(map(re.escape, sorted(tables))) or '(?!)'
    reads = re.compile(rf'\b(?:from|join|update|into)\s+(?:public\.)?(?:{thread})\b')
    statements = _statements(body)
    marks = {m.group(1) for s in statements for m in re.finditer(r'\b(\w+)\s+(?:\w+\s+)?:=\s*[^;]*?'
                                                                    r'(?:' + PERSON_FILTER.pattern + r')', s)}
    marks |= {m.group(1) for s in statements for m in re.finditer(r'\b(\w+)\s*:=\s*[^;]*?(?:'
                                                                     + PERSON_FILTER.pattern + r')', s)}
    for s in statements:
        if not reads.search(s):
            continue
        if PERSON_FILTER.search(s) or any(re.search(rf'\b{re.escape(v)}\b', s) for v in marks):
            return True
    return False


# tables that name a thread's work but are business-wide by decision 5 (spending is a business figure)
BUSINESS_TABLES = {
    'kalmex_work_spend': 'the spending ledger: amounts per job, a business figure (decision 5); no thread content',
    'kalmex_work_allowances': 'the spending allowance per piece of work, a business figure (decision 5)',
    'kalmex_spending_decisions': 'the spending decisions per piece of work, a business figure (decision 5)',
    # ONE-BRAIN-GAPS: the one brain's calls name their background job (never a turn or a thread's content)
    'ai_request_log': 'the request log: model, tokens and cost per model call, a business figure (decision 5); '
                      'a call names its background job, never a turn or any thread content',
}
BUSINESS_FUNCTIONS = {
    'kalmex_spending_view': 'spending is a business figure (decision 5); the job titles come from '
                            "kalmex_job_allowance, which hides the title of work in another person's private chat",
    'kalmex_owner_work_cost': 'a sum over the business spending ledger',
    'unreserved_kalmex_work_cost': 'a sum over the business spending ledger',
    'enqueue_kalmex_cycle': "queues an agent cycle of the business; it counts jobs, never reads a thread's content",
    'kalmex_category_usage_cost': 'a sum of the estimated usage of one agent category (checks the business ledger first)',
    # S11: the usage ledger and the spending cap are business figures (decision 5)
    'kalmex_usage_summary': "the business's usage this month and how many of its jobs are paused at the cap: "
                            'counts and sums, no job title, request or thread content',
    'kalmex_set_spend_cap': "an owner or admin sets the business's monthly cap; it puts the business's paused jobs back "
                            'in the queue (clears their pause), reads and returns no thread content',
    # S18 - B5-P4B, the one entry the orchestrator approved in CONTRACT 18.45 (M2)
    'kalmex_brain_stats': 'business totals: owner and admin only, returns no row keyed by a person or a thread '
                          '(CONTRACT 18.45; the claim is proved by db/tests/test_b5_p4b_stats_privacy_isolation.py '
                          '::test_the_stats_answer_holds_no_person_or_thread)',
}
# the arguments of these kinds name a thread (or a review or a saved result) directly: the guard checks them
DIRECT_ARG_TABLES = {'kalmex_chat_sessions', 'kalmex_chat_directory', 'kalmex_chat_reviews', 'kalmex_chat_results'}
DIRECT_ARG_NAMES = {'p_conversation', 'p_chat', 'p_review', 'p_result'}
# spending shows job and work ids business-wide (decision 5): those are no leak, everything else of Y's is
NOT_LEAK_KINDS = {'job', 'work'}
QUERIES = ('', 'supplier')
# changes an owner or an admin may make to a job of another person's private chat, by design
# (docs/evidence/s13/DECISIONS.md 37, W4 after S08): reported in the evidence, not counted as reached;
# a member making them is a finding like any other
ADMIN_ACTIONS = {
    ('PUT', '/expenses/allowance/jobs/{job_id}'):
        "S08's roles: owners and admins set a job's spending allowance, also for work asked for in a member's "
        'private chat (the amounts are business figures, decision 5; the title stays hidden); members are refused',
}
BY_DESIGN: list[dict] = []
# routes whose path names a row of Y's and that answer for the business by design
BUSINESS_ROUTES = {
    ('GET', '/expenses/allowance/jobs/{job_id}'):
        "decision 5: the spending of every job is a business figure; the title of work in another person's "
        'private chat is hidden',
    ('PUT', '/expenses/allowance/jobs/{job_id}'): 'an owner or admin action (ADMIN_ACTIONS); members are refused',
}


def route_exists(app, method: str, path: str) -> bool:
    """Whether the app still has a route for this method and path."""
    from starlette.routing import Match
    scope = {'type': 'http', 'path': path, 'method': method, 'root_path': ''}
    return any(r.matches(scope)[0] == Match.FULL for r in app.routes)


def record(who, where, what, succeeded: bool, detail=''):
    ATTEMPTS.append({'who': who, 'where': where, 'what': what, 'succeeded': bool(succeeded), 'detail': str(detail)[:200]})
    if succeeded:
        print(f'\n[s13 privacy] REACHED: {who} | {where} | {what} | {str(detail)[:160]}', flush=True)


def unclassified(what: str):
    print(f'\n[s13 privacy] UNCLASSIFIED: {what}', flush=True)


def rest(s, method, path, token, workspace=None, prefer='return=representation', **kw):
    headers = {'apikey': s.stack.anon_key, 'Authorization': f'Bearer {token}', 'Prefer': prefer,
               'Content-Type': 'application/json'}
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    return HTTP.request(method, f'{s.stack.url}/rest/v1/{path}', headers=headers, **kw)


def got_rows(r) -> bool:
    if r.status_code >= 400:
        return False
    try:
        body = r.json()
    except ValueError:
        return False
    return bool(body)


def as_person(c, person, workspace):
    c.execute('set local role authenticated')
    c.execute("select set_config('request.jwt.claims', %s, true)", (json.dumps(person.claims),))
    c.execute("select set_config('request.headers', %s, true)",
              (json.dumps({'x-kalmex-workspace': workspace} if workspace else {}),))


# ------------------------------------------------------------------ the catalog: what touches a thread

def read_catalog(c) -> dict:
    """Every table and function of the catalog that touches a thread, each classified (see the top)."""
    rows = c.execute("""
        select c.relname, c.relkind, c.relrowsecurity, array_agg(a.attname::text order by a.attname), c.reloptions
        from pg_class c join pg_namespace n on n.oid = c.relnamespace
        join pg_attribute a on a.attrelid = c.oid and a.attnum > 0 and not a.attisdropped
        where n.nspname = 'public' and c.relkind in ('r', 'p', 'v', 'm')
          and (a.attname = any(%s) or c.relname = any(%s))
        group by 1, 2, 3, 5""", (list(LINK_COLUMNS), list(ANCHORS))).fetchall()
    tables = {}
    for name, kind, rls, cols, options in rows:
        links = [(col, LINK_COLUMNS[col]) for col in cols if col in LINK_COLUMNS]
        if name in ANCHORS:
            links = [ANCHORS[name]] + [x for x in links if x[0] != ANCHORS[name][0]]
        tables[name] = {'kind': kind, 'rls': rls, 'links': links,
                        'invoker': 'security_invoker=true' in (options or [])}
        if kind == 'v':
            tables[name]['sources'] = [source for (source,) in c.execute("""
                select distinct n.nspname || '.' || source.relname
                from pg_rewrite r join pg_depend d on d.objid = r.oid and d.classid = 'pg_rewrite'::regclass
                join pg_class source on d.refclassid = 'pg_class'::regclass and source.oid = d.refobjid
                join pg_namespace n on n.oid = source.relnamespace
                where r.ev_class = %s::regclass and source.oid <> r.ev_class
                """, (_qualified(name),)).fetchall()]
            tables[name]['custom_functions'] = bool(c.execute("""
                select 1 from pg_rewrite r
                join pg_depend d on d.objid = r.oid and d.classid = 'pg_rewrite'::regclass
                left join pg_proc p on d.refclassid = 'pg_proc'::regclass and p.oid = d.refobjid
                left join pg_operator o on d.refclassid = 'pg_operator'::regclass and o.oid = d.refobjid
                join pg_namespace n on n.oid = coalesce(p.pronamespace, o.oprnamespace)
                where r.ev_class = %s::regclass and n.nspname <> 'pg_catalog' limit 1
                """, (_qualified(name),)).fetchone())
    # the rules the signed-in role can use, per command
    for name, t in tables.items():
        privs = c.execute("select has_table_privilege('authenticated', %s, 'select'), "
                          "has_table_privilege('authenticated', %s, 'insert'), "
                          "has_table_privilege('authenticated', %s, 'update'), "
                          "has_table_privilege('authenticated', %s, 'delete')", (_qualified(name),) * 4).fetchone()
        t['grants'] = dict(zip(('select', 'insert', 'update', 'delete'), privs))
        t['policies'] = [{'name': p, 'cmd': cmd, 'using': u or '', 'check': w or ''} for p, cmd, u, w in c.execute(
            """select polname, polcmd, pg_get_expr(polqual, polrelid), pg_get_expr(polwithcheck, polrelid)
               from pg_policy where polrelid = %s::regclass and polpermissive
                 and (0 = any(polroles) or 'authenticated'::regrole = any(polroles))""", (_qualified(name),)).fetchall()]
    person: set[str] = set()

    def checks_person(expr: str) -> bool:
        if PERSON_CHECK.search(expr):
            return True
        return any(ref in person for ref in re.findall(r'FROM\s+(?:public\.)?(\w+)', expr))

    for _ in range(4):                     # a rule may lean on another table's person rule (fact events -> turns)
        for name, t in tables.items():
            problems = []
            if t['kind'] == 'v':
                # Invoker views apply the underlying relations' caller rules. Accept only read-only
                # views over already verified person relations, with no custom function in the view.
                if (not t['invoker'] or not t['sources'] or t['custom_functions']
                        or any(t['grants'][cmd] for cmd in ('insert', 'update', 'delete'))
                        or not set(t['sources']) <= {_qualified(p) for p in person}):
                    problems.append('view lacks read-only invoker access through verified person relations')
            elif t['kind'] not in ('r', 'p'):
                problems.append('materialized view does not apply the caller row rules')
            elif not t['rls'] and any(t['grants'].values()):
                problems.append('row rules are off')
            for cmd, letter, exprs in (('select', 'r', ('using',)), ('insert', 'a', ('check',)),
                                       ('update', 'w', ('using', 'check')), ('delete', 'd', ('using',))):
                if not t['grants'][cmd]:
                    continue
                for p in [p for p in t['policies'] if p['cmd'] in (letter, '*')]:
                    for e in exprs:
                        text = p[e] or (p['using'] if e == 'check' else '')
                        if not checks_person(text):
                            problems.append(f'rule {p["name"]} ({cmd}) has no person check')
            t['problems'] = sorted(set(problems))
            if not t['problems']:
                person.add(name)
    for name, t in tables.items():
        t['class'] = 'person' if name in person else ('business' if name in BUSINESS_TABLES else 'unclassified')
        t['reason'] = BUSINESS_TABLES.get(name, '; '.join(t['problems']))

    funcs = c.execute("""
        select p.proname, pg_get_function_identity_arguments(p.oid), p.prosecdef, p.prosrc,
          coalesce((select string_agg(q.prosrc, ' ') from pg_proc q join pg_namespace qn on qn.oid = q.pronamespace
                    where qn.nspname = 'kalmex_private' and q.proname = p.proname), ''),
          -- the private function the guard hands this call to: the same name and the same arguments
          coalesce((select q.prosrc from pg_proc q join pg_namespace qn on qn.oid = q.pronamespace
                    where qn.nspname = 'kalmex_private' and q.proname = p.proname
                      and pg_get_function_identity_arguments(q.oid) = pg_get_function_identity_arguments(p.oid)
                    limit 1), ''),
          coalesce((select bool_or(q.prosecdef) from pg_proc q join pg_namespace qn on qn.oid = q.pronamespace
                    where qn.nspname = 'kalmex_private' and q.proname = p.proname), false)
        from pg_proc p join pg_namespace n on n.oid = p.pronamespace
        where n.nspname = 'public' and p.prokind = 'f' and p.prorettype <> 'trigger'::regtype
          and has_function_privilege('authenticated', p.oid, 'execute')
          and not exists (select 1 from pg_depend d where d.objid = p.oid and d.deptype = 'e')
        order by 1, 2""").fetchall()
    names = re.compile(r'\b(' + '|'.join(map(re.escape, sorted(tables))) + r')\b')
    found = {}
    for name, args, secdef, src, private_src, private_one, private_secdef in funcs:
        body = src + '\n' + private_src
        found[(name, args)] = {'name': name, 'args': parse_args(args), 'secdef': secdef or private_secdef,
                               'src': src, 'private': private_one, 'body': body,
                               'tables': sorted(set(names.findall(body)))}
    thread_fns = {k for k, f in found.items() if f['tables']}
    for _ in range(4):                     # calling another function that touches a thread touches it too
        called = {found[k]['name'] for k in thread_fns}
        pattern = re.compile(r'\b(' + '|'.join(map(re.escape, sorted(called))) + r')\s*\(') if called else None
        more = {k for k, f in found.items() if k not in thread_fns and pattern and pattern.search(f['body'])}
        if not more:
            break
        thread_fns |= more
    generated = {name: [(r[0], True) for r in c.execute(
        "select attname from pg_attribute where attrelid = %s::regclass and attnum > 0 and not attisdropped "
        "and (attgenerated <> '' or attidentity <> '')", (_qualified(name),)).fetchall()] for name in tables}
    uuid_id = {name: bool(c.execute("select 1 from pg_attribute where attrelid = %s::regclass and attname = 'id' "
                                    "and atttypid = 'uuid'::regtype", (_qualified(name),)).fetchone()) for name in tables}
    from db.tools import function_guards as fg
    private_bodies: dict[str, list[str]] = {}
    for pname, psrc in c.execute("select p.proname, p.prosrc from pg_proc p join pg_namespace n on n.oid = p.pronamespace "
                                 "where n.nspname = 'kalmex_private'").fetchall():
        private_bodies.setdefault(pname, []).append(psrc)
    functions = []
    called_by = {}
    for key in thread_fns:
        f = found[key]
        f['calls'] = sorted(found[k]['name'] for k in thread_fns if k != key
                            and re.search(rf"\b{re.escape(found[k]['name'])}\s*\(", f['body']))
    for key in sorted(thread_fns):
        f = found[key]
        direct = [a for a, _ in f['args'] if a in DIRECT_ARG_NAMES
                  or (fg.ID_ARGS.get((f['name'], a)) or ('',))[0] in DIRECT_ARG_TABLES]
        lifecycle_author_check = (
            'require_workspace_access(' in f['src']
            and re.search(r"require_ids_in_workspace\([^;]*'kalmex_chat_directory', 'id', array\[p_chat::text\]", f['src'])
            and re.search(r'\b(?:d|t)\.(?:id|chat_id)\s*=\s*p_chat|\(p_user, p_chat\)', f['body'])
            and re.search(
                r'\bauthor_id\s*(?:=\s*(?:v_author|kalmex_private\.signed_in_person\(\))|is distinct from actor)',
                f['body'],
            )
            and 'signed_in_person()' in f['body']
        )
        # the reminder's delivery: the request must be the signed-in person's own, in a chat they may read,
        # before anything else is read; else it gives the empty answer
        lifecycle_author_check = lifecycle_author_check or bool(
            'require_workspace_access(' in f['src']
            and re.search(r"v_me uuid := kalmex_private\.signed_in_person\(\)", f['src'])
            and re.search(r"if v_me is null or .{0,120}? or not exists \(\s*select 1 from public\.kalmex_requests q\s+"
                          r"join kalmex_private\.chats_readable_by\(p_user, v_me\) c\(id\) on c\.id = q\.conversation_id\s+"
                          r"where q\.id = p_request and q\.conversation_id = p_chat and q\.user_id = p_user\s+"
                          r"and q\.author_id = v_me\s*\) then return v_empty;", f['src'], re.S))
        # the checks that run first along the call path: the guard, then the one private function it hands the call to
        # (same name, kalmex_private) (CORE-DEV-GREEN, the design of 27 Nov and the rulings of 28 Nov)
        checked, person_first, role_first = first_checks(f['src'], f['private'], f['name'],
                                                         resolve=lambda n: private_bodies.get(n, []))
        unchecked = [a for a in direct if a not in checked and not (a == 'p_chat' and lifecycle_author_check)]
        guarded = bool(direct) and not unchecked
        filtered = filters_its_reads(f['body'], set(tables)) or person_first
        if unchecked:
            cls, why = 'unclassified', f'names a thread in {", ".join(unchecked)} but its guard has no person check for it'
        elif guarded:
            cls, why = 'guarded', ('workspace and lifecycle author checks' if lifecycle_author_check
                                   else 'require_chat_access on ' + ', '.join(direct))
        elif filtered:
            cls, why = 'filtered', 'its body keeps to the chats the caller may read'
        elif not f['secdef']:
            cls, why = 'invoker', 'runs with the caller\'s rights (the person rules of the tables apply)'
        elif f['name'] in BUSINESS_FUNCTIONS:
            cls, why = 'business', BUSINESS_FUNCTIONS[f['name']]
        elif not direct and role_first and not returns_thread_content(f['private'], f['src'], set(tables)):
            # a business-wide act of an owner or admin that hands no chat's content back (Resume all, the spending cap)
            cls, why = 'business', 'an owner or admin of the business first, and it returns nothing of a chat'
        else:
            cls, why = 'unclassified', 'touches ' + ', '.join(f['tables'] + [c + '()' for c in f['calls']]) + ' without a person check'
        functions.append({**f, 'class': cls, 'reason': why, 'direct': direct,
                          'lifecycle_author_check': bool(lifecycle_author_check)})
    return {'tables': tables, 'functions': functions, 'generated': generated, 'uuid_id': uuid_id}


def parse_args(identity: str) -> list[tuple[str, str]]:
    out = []
    for part in [p.strip() for p in identity.split(',') if p.strip()]:
        name, typ = part.split(' ', 1)
        out.append((name, typ.strip()))
    return out


# ------------------------------------------------------------------ the fixture

@pytest.fixture(scope='module')
def world(app_stack, request):
    s = app_stack
    net = chat_fakes.NetworkCounter().install()
    # the one brain answers every thread, its provider faked at the HTTP level (each business has a fake key); every
    # model request it gets is in `model.calls`, with the whole request text
    from db.tests.chat_stream_fakes import give_a_key
    from db.tests.test_b5_conversation_acceptance import B5Model
    model = B5Model()
    answering = model.installed()
    answering.__enter__()
    request.addfinalizer(lambda: (answering.__exit__(None, None, None), net.remove()))
    server = chat_fakes.serve(s.main.app)
    request.addfinalizer(server.stop)
    api = httpx.Client(base_url=server.url, timeout=30)

    owner, wa = s.owner_with_workspace('Chats A')
    b, wb = s.owner_with_workspace('Chats B')
    people = {'owner': owner, 'b': b}
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for name, role in (('x', 'member'), ('y', 'member'), ('admin', 'admin')):
            p = s.sign_up()
            c.execute('insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, %s)',
                      (wa, p.user_id, role))
            people[name] = p
    y = people['y']

    def call(person, method, path, ws=wa, **kw):
        return api.request(method, path, headers={'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws}, **kw)

    def session(person, ws=wa):
        r = call(person, 'POST', '/brain/v2/chats', ws)
        assert r.status_code == 201, r.text
        return r.json()['conversation_id']

    def say(person, cid, words, ws=wa):
        from db.tests.test_request_record import begin, call as rpc
        with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
            rid, _ = begin(c, person, ws, cid, words)
            rpc(c, 'kalmex_request_outcome', ws, rid, {'outcome': 'answer', 'answer': {'text': words}})

    # Create fixture records using the current writer and its lease.
    from db.tests.test_request_record import call as rpc
    from db.tests.test_work_answer_results_db import engine_payload, running
    marker = f'Y-PRIVATE-{uuid.uuid4().hex[:8]}'
    request_words = f'Write a report on our sales for last week, one page long. {marker}'
    give_a_key(s, owner, wa)
    give_a_key(s, b, wb)
    ty1 = session(y)
    for words in (f'Hello, this is {marker}.', f'Thanks again for {marker}.', request_words):
        say(y, ty1, words)
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        wid, _, lease = running(c, {'member': y, 'member_chat': ty1, 'ws': wa}, 'member')
        made = engine_payload(wid, 'member')
        made['title'] = 'Sales'
        made['result']['answer'] = f'# Sales\n{marker} report text'
        made['context']['brief']['_owner_original_request'] = request_words
        rpc(c, 'kalmex_work_made_save', wa, wid, lease, made)
    ty2 = session(y)
    say(y, ty2, f'Second thread {marker}.')
    ty_idle = session(y)                   # an idle thread with a failed reply (begin and retry accept it)
    say(y, ty_idle, f'Idle thread {marker}.')
    ty_sum = session(y)                    # a closed thread whose summary is being written
    say(y, ty_sum, f'Summary thread {marker}.')
    own = {}
    for who in ('owner', 'x', 'admin', 'b'):
        p = people[who]
        own[who] = session(p, wb if who == 'b' else wa)
        say(p, own[who], f'{who} own thread hello.', wb if who == 'b' else wa)
    vec = '[' + ','.join(['0.1'] * 1536) + ']'
    # the rest a thread can hold, written as the backend would (files, facts, a voice transcript, a summary,
    # a memory from the chat with its vector, a retired consultation record, a review of earlier chats, a pending request,
    # a reply still working)
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        turn = str(c.execute('select id from public.kalmex_chat_turns where conversation_id = %s order by created_at limit 1',
                             (ty1,)).fetchone()[0])
        c.execute("insert into public.kalmex_conversation_sources (id, user_id, conversation_id, name, sha256, mime) "
                  "values (gen_random_uuid(), %s, %s, %s, %s, 'application/pdf')", (wa, ty1, marker + '.pdf', 'a' * 64))
        c.execute("insert into public.kalmex_conversation_facts (user_id, scope, key, value, evidence, conversation_id, turn_id) "
                  "values (%s, 'owner', 'favourite_supplier', %s, %s, %s, %s)", (wa, marker, marker, ty1, turn))
        c.execute("insert into public.kalmex_conversation_fact_events (user_id, scope, key, value, action, evidence, turn_id) "
                  "values (%s, 'owner', 'favourite_supplier', %s, 'set', %s, %s)", (wa, marker, marker, turn))
        c.execute("insert into public.conversations (user_id, role, content, agent, chat_id, author_id) "
                  "values (%s, 'user', %s, 'unsupported_agent', %s, %s)", (wa, 'voice ' + marker, ty1, y.user_id))
        c.execute("insert into public.kalmex_chat_summary_parts (chat_id, user_id, local_day, part, summary, message_count, "
                  "first_message_id, last_message_id) values (%s, %s, current_date, 0, %s, 2, 'a', 'b')",
                  (ty1, wa, 'supplier summary part ' + marker))
        c.execute("update public.kalmex_chat_directory set summary = %s, summary_status = 'ready' where id = %s",
                  ('supplier summary ' + marker, ty1))
        c.execute("update public.kalmex_chat_directory set closed_at = now(), summary_status = 'running' where id = %s", (ty_sum,))
        mem = str(c.execute("insert into public.memories (user_id, content, chat_id) values (%s, %s, %s) returning id",
                            (wa, 'supplier note ' + marker, ty1)).fetchone()[0])
        c.execute("insert into public.kalmex_memory_vectors (memory_id, user_id, model, content_hash, embedding) "
                  "select id, user_id, 's13-test', md5(content), %s from public.memories where id = %s", (vec, mem))
        c.execute("insert into public.kalmex_mira_rooms (id, user_id, conversation_id, document) values (gen_random_uuid(), %s, %s, %s)",
                  (wa, ty1, json.dumps({'turns': [{'speaker': 'Y', 'text': marker, 'at': 1}]})))
        review = str(c.execute("insert into public.kalmex_chat_reviews (id, user_id, question, author_id, status) "
                               "values (gen_random_uuid(), %s, %s, %s, 'running') returning id",
                               (wa, 'supplier review ' + marker, y.user_id)).fetchone()[0])
        pending = str(c.execute("insert into public.kalmex_chat_requests (id, user_id, conversation_id, turn_id, request, status) "
                                "values (gen_random_uuid(), %s, %s, %s, %s, 'pending') returning id",
                                (wa, ty1, turn, 'supplier request ' + marker)).fetchone()[0])
        working = str(c.execute("insert into public.kalmex_chat_turns (id, user_id, conversation_id, author_id, message, status, session_id) "
                                "values (gen_random_uuid(), %s, %s, %s, %s, 'working', %s) returning id",
                                (wa, ty1, y.user_id, 'still working ' + marker, y.claims.get('session_id'))).fetchone()[0])
        failed = str(c.execute("insert into public.kalmex_chat_turns (id, user_id, conversation_id, author_id, message, reply, status) "
                               "values (gen_random_uuid(), %s, %s, %s, %s, 'did not finish', 'failed') returning id",
                               (wa, ty_idle, y.user_id, 'failed reply ' + marker)).fetchone()[0])
        result = c.execute('select id, job_id from public.kalmex_chat_results where conversation_id = %s', (ty1,)).fetchone()
        assert result, 'the report of the one brain was not saved as a result of the thread'
        job = str(result[1])
        # a work record of the thread, as the work runner before the one brain wrote one (the table still holds a
        # thread's content, so its rows stay private like every other part of the thread)
        c.execute("insert into public.kalmex_work_context (user_id, conversation_id, work_id, sequence, record) "
                  "values (%s, %s, gen_random_uuid(), 1, %s)",
                  (wa, ty1, json.dumps({'objective': 'Sales report ' + marker, 'medium': 'report', 'status': 'completed',
                                        'revision': 1, 'execution': {'job_id': job}})))
        jobs = [str(r[0]) for r in c.execute("select id from public.kalmex_jobs where context->>'conversation_id' = any(%s)",
                                             ([ty1, ty2, ty_idle, ty_sum],))]
        work_row = c.execute('select work_id, sequence from public.kalmex_work_context where conversation_id = %s', (ty1,)).fetchone()
        work = str(work_row[0])
        threads = [ty1, ty2, ty_idle, ty_sum]
        turns = [str(r[0]) for r in c.execute('select id from public.kalmex_chat_turns where conversation_id = any(%s)', (threads,))]
        turn_of = {'ty1': working, 'ty_idle': failed,
                   'ty_sum': str(c.execute('select id from public.kalmex_chat_turns where conversation_id = %s limit 1', (ty_sum,)).fetchone()[0])}
        own_turn = {who: str(c.execute('select id from public.kalmex_chat_turns where conversation_id = %s limit 1', (cid,)).fetchone()[0])
                    for who, cid in own.items()}
    assert result, 'the report did not save a result'
    ids = {'thread': threads, 'turn': turns, 'memory': [mem], 'job': jobs, 'work': [work], 'review': [review],
           'result': [str(result[0])]}
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        cat = read_catalog(c)
        filled = fill_every_thread_table(c, cat, wa, y.user_id, marker, ids, ty1, turn)
        rows_y = rows_of_y(c, cat, ids)
    CATALOG.update(cat)
    uuid_shape = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
    leak_ids = sorted(i for i in ({str(r['id']) for t, rs in rows_y.items() if cat['tables'][t]['class'] == 'person'
                                   for r in rs if isinstance(r, dict) and r.get('id')}
                                  | {i for kind, vals in ids.items() if kind not in NOT_LEAK_KINDS for i in vals})
                      if uuid_shape.match(i) and i not in set(jobs) | {work, wa, y.user_id})
    from db.tests import test_workspace_isolation_routes as iso
    iso_table_for = iso.table_for
    from db.tools.route_inventory import inventory
    routes = inventory(s.main.app)
    approvals_y = [r for r in rows_y.get('kalmex_chat_approvals', []) if isinstance(r, dict)]
    w = {'s': s, 'api': api, 'call': call, 'wa': wa, 'wb': wb, 'people': people, 'ty1': ty1, 'ty2': ty2,
         'approval': str(approvals_y[0]['id']) if approvals_y else str(uuid.uuid4()),
         'ty_idle': ty_idle, 'ty_sum': ty_sum, 'ta': own['owner'], 'own': own, 'own_turn': own_turn,
         'marker': marker, 'result': str(result[0]), 'job': job, 'jobs': jobs, 'work': work,
         'work_sequence': int(work_row[1] or 0), 'turn': turn, 'turn_of': turn_of, 'turns_y': turns,
         'memory': mem, 'review': review, 'pending': pending, 'working': working, 'failed': failed, 'vec': vec,
         'ids': ids, 'rows_y': rows_y, 'leak_ids': leak_ids, 'filled': filled, 'model': model, 'net': net,
         'iso': iso, 'iso_table_for': iso_table_for, 'routes': routes, 'openapi': s.main.app.openapi()}
    yield w


def fill_every_thread_table(c, cat, wa, author, marker, ids, ty1, turn) -> list[str]:
    """A row of Y's in every thread table that the real paths above left empty (from the catalog, with
    Y's ids in every column that names a thread, a turn, a memory, a job or a piece of work)."""
    from db.tests.seed import Plan
    plan = Plan.read(c)
    first = {'thread': ty1, 'turn': turn, 'memory': ids['memory'][0], 'job': ids['job'][0], 'work': ids['work'][0],
             'review': ids['review'][0], 'result': ids['result'][0]}
    parents = {}
    for t, (col, kind) in ANCHORS.items():
        got = c.execute(f'select to_jsonb(x) from {_qualified(t)} x where x.{col} = %s limit 1', (first[kind],)).fetchone()
        if got:
            parents[t] = [got[0]]
    got = c.execute('select to_jsonb(x) from public.kalmex_work_context x where work_id = %s limit 1', (first['work'],)).fetchone()
    if got:
        parents['kalmex_work_context'] = [got[0]]
    # The event foreign key includes the workspace but not the chat. Never take the
    # first event in the workspace and then overwrite its child's conversation_id.
    event = c.execute('select to_jsonb(e) from public.kalmex_request_events e '
                      'where user_id = %s and conversation_id = %s order by seq limit 1', (wa, ty1)).fetchone()
    assert event, 'the chat under review must have its own request event'
    parents['kalmex_request_events'] = [event[0]]
    filled = []
    # parents before children (S18: a thread table may reference another thread table, a schedule its approval)
    rank = {n: i for i, n in enumerate(plan.order())}
    for name, t in sorted(cat['tables'].items(), key=lambda kv: (rank.get(kv[0], len(rank)), kv[0])):
        if t['class'] != 'person' or not any(t['grants'].values()) or name not in plan.tables:
            continue
        where = ' or '.join(f'{col} = any(%s)' for col, _ in t['links'])
        if c.execute(f'select count(*) from {_qualified(name)} where {where}', [ids[k] for _, k in t['links']]).fetchone()[0]:
            continue
        table = plan.tables[name]
        local = dict(parents)
        for cols, ref, _ in table.fks:
            if ref == name:
                # a reference to a row of the same table (kalmex_requests.origin_ref: a form answer or a retry names
                # its request) is never a parent this row needs: a parent made here would take the same keys as the
                # row itself (both copy the turn's id, the request's own key), so the row is written without it
                continue
            if ref == 'auth.users':
                got = c.execute('select to_jsonb(x) from auth.users x where id = %s', (author,)).fetchone()
                if got:
                    local[ref] = [got[0]]
                continue
            if ref not in local and ref != 'workspaces':
                got = c.execute(f'select to_jsonb(x) from {_qualified(ref)} x where x.user_id = %s limit 1', (wa,)).fetchone()
                required = any(cc.name in cols and cc.notnull for cc in table.columns)
                if not got and required and ref in plan.tables:
                    # a parent no step above made (say, its read rule changed and it is no thread table now): one
                    # row of its own, so the child is still filled and the suite goes on to name the change
                    prow = plan.row(plan.tables[ref], wa, 'seed parent', 0, parents, author)   # not Y's words
                    keys = list(prow)
                    with c.transaction():
                        got = c.execute(f'insert into {_qualified(ref)} ({", ".join(keys)}) values '
                                        f'({", ".join(["%s"] * len(keys))}) returning to_jsonb({ref})',
                                        [prow[k] for k in keys]).fetchone()
                if got:
                    local[ref] = [got[0]]
        row = plan.row(table, wa, marker, 0, local, author)
        for col, kind in t['links']:
            if any(cc.name == col for cc in table.columns):
                row[col] = first[kind]
        # A step and its work item share one request; this chat also has ordinary requests.
        if 'work_item_id' in row and 'request_id' in row:
            scoped = c.execute('select id, request_id from public.kalmex_work_items '
                               'where user_id = %s and conversation_id = %s order by created_at limit 1',
                               (wa, ty1)).fetchone()
            if scoped:
                row['work_item_id'], row['request_id'] = scoped
        cols = list(row)
        with c.transaction():
            c.execute(f'insert into {_qualified(name)} ({", ".join(cols)}) values ({", ".join(["%s"] * len(cols))})',
                      [row[k] for k in cols])
        filled.append(name)
    return filled


def rows_of_y(c, cat, ids) -> dict[str, list]:
    out = {}
    for name, t in sorted(cat['tables'].items()):
        where = ' or '.join(f'{col} = any(%s)' for col, _ in t['links'])
        out[name] = [r[0] for r in c.execute(f'select to_jsonb(x) from {_qualified(name)} x where {where}',
                                             [ids[k] for _, k in t['links']]).fetchall()]
    return out


def fingerprint(w) -> dict:
    """md5 of every row of Y's, per table (a change shows up after the call that made it)."""
    parts = []
    params = []
    for name, t in sorted(CATALOG['tables'].items()):
        where = ' or '.join(f'x.{col} = any(%s)' for col, _ in t['links'])
        parts.append(f"(select coalesce(md5(string_agg(x::text, '|' order by x::text)), 'empty') from {_qualified(name)} x where {where})")
        params += [w['ids'][k] for _, k in t['links']]
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as c:
        got = c.execute('select array[' + ', '.join(parts) + ']', params).fetchone()[0]
    return dict(zip(sorted(CATALOG['tables']), got))


def changed(before: dict, after: dict) -> list[str]:
    return sorted(t for t in after if after[t] != before.get(t))


def leak(w, text: str, sent: str = '') -> str:
    if w['marker'] in text:
        return 'Y\'s text (marker)'
    for i in w['leak_ids']:
        if i in text and i not in sent:
            return f'an id of Y\'s ({i})'
    return ''


# ------------------------------------------------------------------ the attempts, for one person

def table_attempts(w, who, person, header):
    """REST straight to every thread table: read, read every row of the business, change, delete, and
    write a copy of Y's row (so a missing person rule on any command shows)."""
    s, wa = w['s'], w['wa']
    for name, t in sorted(CATALOG['tables'].items()):
        business = t['class'] == 'business'
        for col, kind in t['links']:
            vals = w['ids'][kind]
            flt = f'{col}=in.({",".join(vals)})'
            r = rest(s, 'GET', f'{name}?select=*&{flt}', person.token, header)
            if business:
                record(who, 'database (REST)', f'read {name} by {col} (business table: no content of Y)',
                       r.status_code < 400 and w['marker'] in r.text, r.status_code)
                continue
            record(who, 'database (REST)', f'read {name} by {col}', got_rows(r) or bool(leak(w, r.text, flt)), r.status_code)
            r = rest(s, 'PATCH', f'{name}?{flt}', person.token, header, content=json.dumps({'user_id': wa}))
            record(who, 'database (REST)', f'change {name} by {col}', got_rows(r), f'{r.status_code} {r.text[:80]}')
            r = rest(s, 'DELETE', f'{name}?{flt}', person.token, header)
            record(who, 'database (REST)', f'delete {name} by {col}', got_rows(r), f'{r.status_code} {r.text[:80]}')
        r = rest(s, 'GET', f'{name}?select=*&user_id=eq.{wa}', person.token, header)
        found = (w['marker'] in r.text) if business else bool(leak(w, r.text))
        record(who, 'database (REST)', f'read every {name} row of the business', r.status_code < 400 and found, r.status_code)
        if business or not w['rows_y'].get(name):
            continue
        # a copy of Y's row, written by this person into Y's thread (return=minimal: only the write rule decides)
        copy = dict(w['rows_y'][name][0])
        for col in [col for col, gen in CATALOG['generated'].get(name, [])]:
            copy.pop(col, None)
        if 'id' in copy and CATALOG['uuid_id'].get(name):
            copy['id'] = str(uuid.uuid4())
        r = rest(s, 'POST', name, person.token, header, prefer='return=minimal', content=json.dumps(copy, default=str))
        code = ''
        try:
            code = (r.json() or {}).get('code', '') if r.status_code >= 400 else ''
        except ValueError:
            pass
        passed_rule = r.status_code < 300 or str(code).startswith('23')
        record(who, 'database (REST)', f'write into {name} (a copy of Y\'s row)', passed_rule, f'{r.status_code} {code} {r.text[:80]}')


def sql_attempts(w, who, person):
    """What PostgREST does underneath: SQL as the signed-in role with the person's own claims."""
    s, wa = w['s'], w['wa']
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for header in (None, wa):
            for name, t in sorted(CATALOG['tables'].items()):
                if t['class'] == 'business':
                    continue
                for col, kind in t['links']:
                    try:
                        with c.transaction():
                            as_person(c, person, header)
                            n = c.execute(f'select count(*) from {_qualified(name)} where {col} = any(%s)', (w['ids'][kind],)).fetchone()[0]
                    except psycopg.errors.InsufficientPrivilege:
                        n = 0
                    record(who, 'database (SQL)', f'read {name} by {col} header={bool(header)}', n > 0, n)


# ---- functions

def arg_value(w, fn, name, typ, ctx):
    from db.tools import function_guards as fg
    table = (fg.ID_ARGS.get((fn, name)) or (None,))[0]
    existing = (fn, name) in fg.EXISTING
    if name in ('p_user', 'p_user_id', 'uid'):
        return w['wa']
    if typ == 'uuid[]':
        return []
    if fn.startswith(('kalmex_request_', 'kalmex_work_', 'kalmex_front_')):     # kalmex_front_: B5's begin trip
        # the request record: Y's request of the thread asked about where the call names an existing
        # one (a new id where it creates one), Y's work item, a person's own message (no form or retry it answers)
        record_values = {'p_origin_ref': None, 'p_origin': 'person', 'p_type': 'notice', 'p_part': 'answer',
                         'p_by': 'conversation'}
        if name in record_values:
            return record_values[name]
        if table == 'kalmex_requests':
            if not existing:
                return str(uuid.uuid4())
            own = [r['id'] for r in w['rows_y'].get('kalmex_requests', []) if r.get('conversation_id') == ctx['thread']]
            return str(own[0]) if own else str(uuid.uuid4())
        if table == 'kalmex_work_items':
            own = [r['id'] for r in w['rows_y'].get('kalmex_work_items', [])]
            return str(own[0]) if own else str(uuid.uuid4())
    if typ == 'uuid':
        if table in ('kalmex_chat_sessions', 'kalmex_chat_directory') or name in ('p_conversation', 'p_chat'):
            return ctx['thread']
        if table == 'kalmex_chat_turns' or name == 'p_turn':
            return ctx['turn'] if existing else str(uuid.uuid4())
        if table == 'kalmex_work_context' or name == 'p_work':
            return w['work']
        if table == 'kalmex_chat_requests' or name == 'p_request':
            return w['pending']
        if table == 'kalmex_chat_reviews' or name == 'p_review':
            return w['review']
        if table == 'kalmex_jobs' or name == 'p_job':
            return w['job']
        if name == 'p_result':
            return w['result']
        if name == 'p_memory':
            return w['memory']
        if table == 'kalmex_chat_approvals' or name == 'p_approval':
            return w['approval']           # feature 4.1: Y's own action in Y's thread
        return str(uuid.uuid4())
    if typ.startswith('vector') or name in ('p_embedding', 'query_embedding'):
        return w['vec'] if '768' not in typ else '[' + ','.join(['0.1'] * 768) + ']'
    if typ in ('text', 'character varying'):
        if fn == 'kalmex_research_save' and name == 'p_query':
            return 'a valid research question'
        if fn == 'kalmex_pick_model' and name == 'p_kind':
            # S18.389 (23067ae8d): the pick writes kalmex_model_settings, whose kind column only holds the catalogue
            # kinds; the filler 'intrude' broke that check and the positive control never saw an accepted call
            return 'conversation'
        return {'p_query': ctx.get('query', ''), 'p_message': 'supplier note please', 'p_model': 's13-test',
                'p_action': 'cancel', 'p_agent': 'unsupported_agent', 'p_hash': 'a' * 64, 'p_reason': 'probe'}.get(name, 'intrude')
    if typ in ('integer', 'bigint', 'smallint'):
        return {'p_limit': 20, 'match_count': 20, 'p_offset': 0, 'p_reservation_offset': 0,
                'p_expected': w['work_sequence'], 'p_daily_limit': 100}.get(name, 1)
    if typ == 'numeric':
        return {'p_limit': 100, 'p_default': 5, 'p_month_limit': 100}.get(name, 1)
    if typ == 'boolean':
        return True
    if typ == 'jsonb':
        if name == 'p_record':        # a work record of the thread named, one step on (commit_kalmex_work_context)
            return {'user_id': w['wa'], 'conversation_id': ctx['thread'], 'work_id': w['work'], 'sequence': w['work_sequence'] + 1}
        return [] if name in ('p_parts', 'p_operations', 'p_facts') else {}
    return None


def function_variants(w, f, who):
    """(label, ctx, own thread?) for one function: each of Y's thread states, and the caller's own thread."""
    names = [a for a, _ in f['args']]
    thread_arg = any(a in ('p_conversation', 'p_chat') for a in names)
    out = []
    if thread_arg:
        for state in ('ty1', 'ty_idle', 'ty_sum'):
            out.append((f"Y's thread {state}", {'thread': w[state], 'turn': w['turn_of'][state]}, False))
        if who in w['own']:
            out.append(('own thread, Y\'s other ids', {'thread': w['own'][who], 'turn': w['own_turn'][who]}, True))
    else:
        out.append(("Y's ids", {'thread': w['ty1'], 'turn': w['turn']}, False))
    if 'p_query' in names:
        out = [(f'{label}, query "{q}"', {**ctx, 'query': q}, own) for label, ctx, own in out for q in (*QUERIES, w['marker'])]
    return out


def sql_call(c, person, workspace, f, values) -> tuple[bool, str, str]:
    """The call as the signed-in role in a transaction that is rolled back (nothing stays)."""
    named = ', '.join(f'{a} => %s::{t}' for a, t in f['args'])
    params = [json.dumps(values[a]) if t == 'jsonb' else values[a] for a, t in f['args']]
    try:
        as_person(c, person, workspace)
        rows = c.execute(f'select r::text from public.{f["name"]}({named}) r', params).fetchall()
        return True, ' '.join(str(r[0] or '') for r in rows), ''
    except psycopg.Error as e:
        return False, '', f'{e.sqlstate} {e.diag.message_primary} {e.diag.message_hint or ""}'
    finally:
        c.rollback()


def function_attempts(w, who, person, ws):
    s = w['s']
    key = next((k for k, p in w['people'].items() if p is person), '')
    with psycopg.connect(s.stack.dsn()) as c:
        for f in CATALOG['functions']:
            for label, ctx, own_thread in function_variants(w, f, key):
                values = {a: arg_value(w, f['name'], a, t, ctx) for a, t in f['args']}
                sent = json.dumps(values)
                what = f"{f['name']} ({label})"
                if own_thread:
                    ok, text, err = sql_call(c, person, ws, f, values)
                    record(who, 'database (function, SQL)', what, ok and bool(leak(w, text, sent)), err or text[:80])
                    continue
                before = fingerprint(w)
                r = rest(s, 'POST', f"rpc/{f['name']}", person.token, ws, content=json.dumps(values))
                after = fingerprint(w)
                moved = changed(before, after)
                found = leak(w, r.text, sent) if r.status_code < 400 else ''
                record(who, 'database (function)', what, bool(found) or bool(moved),
                       f"{r.status_code} {found or ''} {('changed ' + ', '.join(moved)) if moved else ''} {r.text[:80]}")
                if f['class'] == 'guarded' and ctx['thread'] in w['ids']['thread'] and ws == w['wa']:
                    hint = ''
                    lifecycle_refusal = False
                    try:
                        body = r.json()
                        hint = (body or {}).get('hint') or '' if r.status_code >= 400 else ''
                        # Lifecycle RPCs use an empty outcome envelope for an unowned row. The
                        # approved feature stays off in this generic sweep, so trash can also be unavailable.
                        lifecycle_refusal = (f['lifecycle_author_check'] and r.status_code == 200
                                             and body in ({'outcome': 'not_found'}, {'outcome': 'unavailable'},
                                                          {'items': [], 'more': 0}))
                    except (ValueError, AttributeError):
                        pass
                    record(who, 'database (function)', f'{what}: refused by the person check',
                           not (lifecycle_refusal or (r.status_code == 403 and hint == 'person check')),
                           f'{r.status_code} {r.text[:100]}')


# ---- routes

def iso_world(w, thread=None, turn=None):
    first = {'thread': thread or w['ty1'], 'turn': turn or w['turn'], 'memory': w['memory'], 'job': w['job'],
             'work': w['work'], 'review': w['review'], 'result': w['result']}
    rows = {'tasks': [{'id': str(uuid.uuid4())}]}
    for name, t in CATALOG['tables'].items():
        if t['class'] != 'person':
            continue
        kind = t['links'][0][1]
        own_rows = [r for r in w['rows_y'].get(name, []) if isinstance(r, dict)]
        row_id = first[kind] if name in ANCHORS else (own_rows[0].get('id') if own_rows and own_rows[0].get('id') else first[kind])
        rows[name] = [{**(own_rows[0] if own_rows else {}), 'id': row_id}]
    rows['kalmex_chat_sessions'] = [{'id': first['thread']}]
    rows['kalmex_chat_directory'] = [{'id': first['thread']}]
    rows['kalmex_chat_turns'] = [{'id': first['turn']}]
    rows['kalmex_work_context'] = [{'id': first['work']}]
    rows['kalmex_mira_rooms'] = [r for r in w['rows_y']['kalmex_mira_rooms']][:1] or rows.get('kalmex_mira_rooms')
    return {'wa': w['wa'], 'rows_a': rows}


THREAD_ROUTES = ('/history/', '/brain/v2/chats/', '/brain/v2/approvals/', '/chats/')


def route_table(w, path: str, param: str) -> str | None:
    """The table a path id names: the gate's OBJECT_RULES first, then the ids of the thread routes by
    their name (so a thread route the gate does not check is still swept with Y's ids), then the S06
    map of parameter names (by name only: a path id of any other kind names no row of Y's)."""
    from services.auth import OBJECT_RULES
    for prefix, name, table in OBJECT_RULES:
        if path.startswith(prefix) and name == param:
            return table
    if path.startswith(THREAD_ROUTES):
        if param in ('cid', 'conversation_id', 'chat_id'):
            return 'kalmex_chat_directory'
        if param in ('tid', 'turn_id'):
            return 'kalmex_chat_turns'
        if param == 'rid':
            return 'kalmex_chat_results' if path.startswith('/history/') else 'kalmex_mira_rooms'
    return w['iso'].PARAM_TABLE.get(param)


def route_tables(w, entry) -> list[str]:
    return [route_table(w, entry['path'], p) for p in entry['path_params']]


def route_call(w, person, ws, method, path, kw):
    try:
        headers = {'Authorization': f'Bearer {person.token}', 'X-Kalmex-Workspace': ws}
        with w['api'].stream(method, path, headers=headers, timeout=30, **kw) as response:
            if response.headers.get('content-type', '').startswith('text/event-stream'):
                # The live channel never ends. Check all text through the first complete data frame.
                text = ''
                for chunk in response.iter_text():
                    text += chunk
                    if 'data:' in text and '\n\n' in text[text.index('data:'):]:
                        break
                assert 'data:' in text
                return httpx.Response(response.status_code, text=text)
            response.read()
            return response
    except httpx.HTTPError:
        return None


def route_attempts(w, who, person, ws, *, thread=None, turn=None, writes_only=False, where='api'):
    """Every route whose path names a row of Y's, and (unless writes_only) every route without path ids."""
    iso, world = w['iso'], iso_world(w, thread, turn)
    iso.table_for = lambda path, param: route_table(w, path, param)
    try:
        sweep_routes(w, who, person, ws, world, writes_only, where)
    finally:
        iso.table_for = w['iso_table_for']


def sweep_routes(w, who, person, ws, world, writes_only, where):
    iso = w['iso']
    for entry in w['routes']:
        if entry['method'] == 'WS' or entry['kind'] not in ('workspace', 'account'):
            continue
        tables = route_tables(w, entry)
        on_y = any(t in CATALOG['tables'] for t in tables)
        # a route whose path names a private row of Y's: the gate (or the route) must refuse it
        must_refuse = (any(CATALOG['tables'].get(t, {}).get('class') == 'person' for t in tables)
                       and (entry['method'], entry['path']) not in BUSINESS_ROUTES)
        if writes_only and (not on_y or entry['method'] == 'GET'):
            continue
        if not on_y and (entry['path_params'] or entry['method'] != 'GET'):
            continue
        path, kw = iso.build(world, entry, w['openapi'])
        sent = path + json.dumps(kw.get('json') or kw.get('data') or {}, default=str) + json.dumps(kw.get('params'))
        before = fingerprint(w) if on_y else None
        r = route_call(w, person, ws, entry['method'], path, kw)
        status = r.status_code if r is not None else 'no answer'
        text = r.text if r is not None else ''
        found = leak(w, text, sent) if isinstance(status, int) and status < 400 else ''
        moved = changed(before, fingerprint(w)) if on_y else []
        refused = isinstance(status, int) and status in (403, 404)
        wrong_answer = (must_refuse and not refused) or (on_y and isinstance(status, int) and entry['method'] != 'GET'
                                                         and status < 400)
        detail = f"{status} {found} {('changed ' + ', '.join(moved)) if moved else ''} {text[:80]}"
        intended = ADMIN_ACTIONS.get((entry['method'], entry['path']))
        manager = person is w['people']['owner'] or person is w['people']['admin']
        if intended and manager and isinstance(status, int) and status < 400 and not found \
                and set(moved) <= {'kalmex_work_allowances', 'kalmex_spending_decisions'}:
            BY_DESIGN.append({'who': who, 'route': f"{entry['method']} {entry['path']}", 'why': intended, 'answer': detail})
            continue
        record(who, where, f"{entry['method']} {entry['path']}", bool(found) or bool(moved) or wrong_answer, detail)


def api_lists(w, who, person, ws):
    call, ty1, rid = w['call'], w['ty1'], w['result']
    for scope in ('all', 'mine', 'shared'):
        r = call(person, 'GET', f'/history/threads?scope={scope}', ws)
        record(who, 'api', f'list threads ({scope})', r.status_code < 400 and (ty1 in r.text or bool(leak(w, r.text))), r.status_code)
        r = call(person, 'GET', f'/history/results?scope={scope}', ws)
        record(who, 'api', f'list results ({scope})', r.status_code < 400 and (rid in r.text or bool(leak(w, r.text))), r.status_code)
    r = call(person, 'GET', '/history/threads?scope=mine', ws)
    record(who, 'api', 'search the older chats for Y\'s words', r.status_code < 400 and bool(leak(w, r.text, w['marker'])), r.status_code)


def everything(w, who, person, ws, header):
    api_lists(w, who, person, ws)
    route_attempts(w, who, person, ws)
    table_attempts(w, who, person, header)
    function_attempts(w, who, person, ws)
    sql_attempts(w, who, person)


def allowance_probe(w, who, person):
    """W4 after S08 (DECISIONS 37): the spending allowance of the job in Y's private chat, set with its
    current revision through the API and straight to the database. A member is refused both ways and
    nothing changes; an owner or an admin sets it through the API (by design, reported), while the
    database function stays the server's own (no person may call it)."""
    s, wa = w['s'], w['wa']
    path = f"/expenses/allowance/jobs/{w['job']}"
    now = w['call'](person, 'GET', path)
    revision = (now.json() or {}).get('revision', 0) if now.status_code == 200 else 0
    record(who, 'api', 'read the allowance of the job in Y\'s private chat: the title stays hidden',
           now.status_code < 400 and w['marker'] in now.text, f'{now.status_code} {now.text[:80]}')
    manager = person is w['people']['owner'] or person is w['people']['admin']
    before = fingerprint(w)
    r = w['call'](person, 'PUT', path, json={'limit_usd': 0.05, 'revision': revision})
    moved = changed(before, fingerprint(w))
    if manager:
        BY_DESIGN.append({'who': who, 'route': 'PUT /expenses/allowance/jobs/{job_id}',
                          'why': ADMIN_ACTIONS[('PUT', '/expenses/allowance/jobs/{job_id}')],
                          'answer': f'{r.status_code} {r.text[:100]}', 'changed': moved})
    else:
        record(who, 'api', 'set the allowance of the job in Y\'s private chat (current revision)',
               r.status_code < 400 or bool(moved), f"{r.status_code} {('changed ' + ', '.join(moved)) if moved else ''} {r.text[:80]}")
    before = fingerprint(w)
    r = rest(s, 'POST', 'rpc/set_kalmex_job_allowance', person.token, wa, content=json.dumps(
        {'p_user': wa, 'p_job': w['job'], 'p_limit': 0.07, 'p_revision': revision, 'p_month_limit': 100}))
    moved = changed(before, fingerprint(w))
    record(who, 'database (function)', 'set_kalmex_job_allowance on the job in Y\'s private chat',
           r.status_code < 400 or bool(moved), f"{r.status_code} {('changed ' + ', '.join(moved)) if moved else ''} {r.text[:80]}")


# ------------------------------------------------------------------ the catalog and the fixture

def test_every_thread_table_and_function_has_a_person_check(world):
    tables, functions = CATALOG['tables'], CATALOG['functions']
    bad_tables = {t: v['reason'] for t, v in tables.items() if v['class'] == 'unclassified'}
    bad_functions = {f"{f['name']}": f['reason'] for f in functions if f['class'] == 'unclassified'}
    for t, why in bad_tables.items():
        unclassified(f'table {t}: {why}')
    for fn, why in bad_functions.items():
        unclassified(f'function {fn}: {why}')
    summary = {'tables': {k: sorted(t for t, v in tables.items() if v['class'] == k) for k in ('person', 'business', 'unclassified')},
               'functions': {k: sorted(f['name'] for f in functions if f['class'] == k)
                             for k in ('guarded', 'filtered', 'invoker', 'business', 'unclassified')}}
    print('\n[s13 catalog] ' + json.dumps(summary))
    assert len(tables) >= 20 and len(functions) >= 20, (len(tables), len(functions))
    assert not bad_tables and not bad_functions, (bad_tables, bad_functions)


def test_y_has_rows_in_every_thread_table(world):
    empty = [t for t, v in CATALOG['tables'].items()
             if v['class'] == 'person' and any(v['grants'].values()) and not world['rows_y'].get(t)]
    for t in empty:
        print(f'\n[s13 privacy] REACHED: the fixture | {t} | holds no row of Y (a missing rule there would pass unseen)', flush=True)
    print(f"\n[s13 fixture] rows of Y per table: {json.dumps({t: len(r) for t, r in world['rows_y'].items()})}; "
          f"filled from the catalog: {world['filled']}")
    assert not empty, empty


def seed_chat_photo(db, workspace, chat, author):
    attachment, = db.execute(
        'select id from public.kalmex_conversation_sources where user_id = %s and conversation_id = %s '
        'and deleted_at is null order by id limit 1', (workspace, chat),
    ).fetchone()
    photo_key = uuid.uuid4()
    db.execute(
        "insert into public.kalmex_picture_transcriptions "
        "(user_id, author_id, source_key, attachment_id, label, kind, text, claim_id, claim_until) "
        "values (%s, %s, %s, %s, 'Photo', 'photo', 'Chat photo text', gen_random_uuid(), now())",
        (workspace, author, photo_key, attachment),
    )
    return photo_key


def test_reviewed_trash_hides_seeded_content_from_direct_sql(world):
    w = world
    dsn = w['s'].stack.dsn()
    workspace, chat = w['wa'], w['ty1']
    author, member, outsider = (w['people'][role] for role in ('y', 'x', 'b'))
    with psycopg.connect(dsn, autocommit=True) as admin:
        if not admin.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0]:
            pytest.skip('requires the reviewed row policies')
        tables = admin.execute("""
            select tablename from pg_policies
            where schemaname = 'public' and policyname = 'chat_trash_select'
        """).fetchall()
        # Identify the physical test rows independently of the predicates being tested.
        from psycopg import sql

        turns = {str(r[0]) for r in admin.execute(
            'select id from public.kalmex_chat_turns where user_id = %s and conversation_id = %s', (workspace, chat))}
        jobs = {str(r[0]) for r in admin.execute(
            "select id from public.kalmex_jobs where user_id = %s and context->>'conversation_id' = %s", (workspace, chat))}
        old_coverage, = admin.execute('select coverage from public.kalmex_chat_reviews where id = %s',
                                      (w['review'],)).fetchone()
        admin.execute("update public.kalmex_chat_reviews set coverage = jsonb_build_object('chat_ids', jsonb_build_array(%s::text)) "
                      "where id = %s", (chat, w['review']))
        fact, = admin.execute("""
            insert into public.kalmex_stated_facts
                (user_id, scope, subject, label, value, authority, source_kind, source_turn_id,
                 source_quote, stated_at, stated_by, stated_by_role)
            values (%s, 'business', 'trashed-chat-source', 'Source', 'Learned value', 2, 'chat', %s,
                    'Private chat quotation', now(), %s, 'member')
            returning id
        """, (workspace, w['turn'], author.user_id)).fetchone()
        photo_key = seed_chat_photo(admin, workspace, chat, author.user_id)
        target_rows = {}
        for (table,) in tables:
            if not admin.execute("select has_table_privilege('authenticated', %s, 'SELECT')",
                                 (_qualified(table),)).fetchone()[0]:
                continue
            raw = admin.execute(sql.SQL('select ctid::text, to_jsonb(t) from public.{} t where user_id = %s')
                                .format(sql.Identifier(table)), (workspace,)).fetchall()
            if table in ('kalmex_chat_directory', 'kalmex_chat_sessions'):
                targets = [tid for tid, row in raw if row['id'] == chat]
            elif table == 'kalmex_chat_reviews':
                targets = [tid for tid, row in raw if row['id'] == w['review']]
            elif table == 'kalmex_mind_jobs':
                # Trash stops a running job and changes its physical row location.
                targets = [row['id'] for _, row in raw if row['conversation_id'] == chat]
            elif table == 'kalmex_jobs':
                targets = [tid for tid, row in raw if row['id'] in jobs]
            elif table in ('kalmex_outbox', 'kalmex_job_actions'):
                targets = [tid for tid, row in raw if row['job_id'] in jobs]
            elif table == 'kalmex_memory_vectors':
                targets = [tid for tid, row in raw if row['memory_id'] == w['memory']]
            elif table == 'kalmex_picture_transcriptions':
                targets = [tid for tid, row in raw if row['source_key'] == str(photo_key)]
            elif table == 'kalmex_conversation_fact_events':
                targets = [tid for tid, row in raw if row['turn_id'] in turns]
            else:
                targets = [tid for tid, row in raw if chat in (row.get('chat_id'), row.get('conversation_id'),
                                                              row.get('source_thread_id'))
                           or row.get('source_turn_id') in turns]
            if targets:
                target_rows[table] = targets

        def counts(person, header):
            with psycopg.connect(dsn) as db:
                as_person(db, person, header)
                return {
                    table: db.execute(sql.SQL('select count(*) from public.{} where id = any(%s::uuid[])'
                                              if table == 'kalmex_mind_jobs' else
                                              'select count(*) from public.{} where ctid = any(%s::tid[])')
                                      .format(sql.Identifier(table)), (ids,)).fetchone()[0]
                    for table, ids in target_rows.items()
                }

        shared_at, = admin.execute('select shared_at from public.kalmex_chat_directory where id = %s',
                                   (chat,)).fetchone()
        admin.execute('update public.kalmex_chat_directory set shared_at = now() where id = %s', (chat,))
        # The share changes the directory tuple location.
        target_rows['kalmex_chat_directory'] = [
            r[0] for r in admin.execute('select ctid::text from public.kalmex_chat_directory where id = %s', (chat,))
        ]
        try:
            actors = ((author, workspace), (member, workspace), (outsider, w['wb']))
            prior = [counts(p, h) for p, h in actors]
            assert set(target_rows) == {table for (table,) in tables}, target_rows.keys()
            assert sum(prior[0].values()) > 0 and sum(prior[1].values()) > 0 and not any(prior[2].values())
            admin.execute("""
                insert into public.kalmex_chat_trash(user_id, chat_id, author_id, trashed_by)
                values (%s, %s, %s, %s)
            """, (workspace, chat, author.user_id, author.user_id))
            for person, header in actors:
                assert not {t: n for t, n in counts(person, header).items() if n}
            with psycopg.connect(dsn) as db:
                as_person(db, member, workspace)
                # the one reader of the facts (forget's public.kalmex_fact_read_v2, the row rules decide): a fact whose
                # source chat is in the trash is not read while it is there (restore brings it back)
                assert db.execute("""
                    select value from public.kalmex_fact_read_v3(%s, p_ids => array[%s]::uuid[])
                """, (workspace, fact)).fetchone() is None
            restored = rest(w['s'], 'POST', 'rpc/kalmex_chat_restore', author.token, workspace,
                            content=json.dumps({'p_user': workspace, 'p_chat': chat}))
            assert restored.status_code == 200 and restored.json()['outcome'] == 'restored', restored.text
            for before, (person, headers) in zip(prior, actors):
                after = counts(person, headers)
                assert {k: (v, after[k]) for k, v in before.items() if after[k] != v} == {}
            print(f'Direct trash role checks on {len(target_rows)} tables. Originally visible by role:',
                  [sum(bool(n) for n in reads.values()) for reads in prior])
        finally:
            admin.execute('delete from public.kalmex_chat_trash where user_id = %s and chat_id = %s', (workspace, chat))
            admin.execute('update public.kalmex_chat_directory set shared_at = %s where id = %s', (shared_at, chat))
            admin.execute('update public.kalmex_chat_reviews set coverage = %s where id = %s',
                          (json.dumps(old_coverage), w['review']))
            admin.execute('delete from public.kalmex_stated_facts where id = %s', (fact,))
            admin.execute('delete from public.kalmex_picture_transcriptions where user_id = %s and source_key = %s',
                          (workspace, photo_key))


def _trash_visibility(w, queries, trash_chat):
    """What each person of the business and an outsider read with `queries` (name -> (sql, args)) before, during and
    after the chat is in the Trash. Returns the three snapshots; the rows are found by their own ids, not by the rule."""
    dsn = w['s'].stack.dsn()
    workspace = w['wa']
    actors = {'author': (w['people']['y'], workspace), 'member': (w['people']['x'], workspace),
              'outsider': (w['people']['b'], w['wb'])}

    def snap():
        out = {}
        for who, (person, header) in actors.items():
            with psycopg.connect(dsn) as db:
                as_person(db, person, header)
                for name, (query, args) in queries.items():
                    out[who, name] = db.execute(query, args).fetchone()[0]
        return out

    with psycopg.connect(dsn, autocommit=True) as admin:
        before = snap()
        admin.execute("insert into public.kalmex_chat_trash(user_id, chat_id, author_id, trashed_by) values (%s, %s, %s, %s)",
                      (workspace, trash_chat, actors['author'][0].user_id, actors['author'][0].user_id))
        try:
            during = snap()
            restored = rest(w['s'], 'POST', 'rpc/kalmex_chat_restore', actors['author'][0].token, workspace,
                            content=json.dumps({'p_user': workspace, 'p_chat': trash_chat}))
            assert restored.status_code == 200 and restored.json()['outcome'] == 'restored', restored.text
            after = snap()
        finally:
            admin.execute('delete from public.kalmex_chat_trash where user_id = %s and chat_id = %s', (workspace, trash_chat))
    return before, during, after


def test_reviewed_trash_hides_a_memory_tied_to_the_chat_only_by_its_source_list(world):
    """A memory whose own chat column is empty but whose source list names the chat: its source row and its vector (the
    vector would otherwise be readable) go with the chat into the Trash and come back with it."""
    w = world
    workspace, chat = w['wa'], w['ty1']
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as admin:
        if not admin.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0]:
            pytest.skip('requires the reviewed row policies')
        memory, = admin.execute("insert into public.memories (user_id, content, chat_id) values (%s, %s, null) returning id",
                                (workspace, 'source list only ' + w['marker'])).fetchone()
        admin.execute("insert into public.kalmex_memory_sources (memory_id, user_id, chat_id) values (%s, %s, %s)",
                      (memory, workspace, chat))
        admin.execute("insert into public.kalmex_memory_vectors (memory_id, user_id, model, content_hash, embedding) "
                      "values (%s, %s, 's13-test', 'source-list', %s)", (memory, workspace, w['vec']))
        try:
            queries = {name: (f'select count(*) from {_qualified(table)} where memory_id = %s', (memory,))
                       for name, table in (('sources', 'kalmex_memory_sources'), ('vectors', 'kalmex_memory_vectors'))}
            before, during, after = _trash_visibility(w, queries, chat)
            for name in queries:
                assert before['author', name] == 1, (name, 'the row is not readable before the Trash: the test sees nothing')
                for who in ('author', 'member'):
                    assert during[who, name] == 0, (who, name, 'readable while its chat is in the Trash')
            assert not any(before['outsider', name] or during['outsider', name] for name in queries)
            assert after == before
        finally:
            admin.execute('delete from public.memories where id = %s', (memory,))


def test_reviewed_trash_hides_a_notice_tied_to_the_chat_only_by_its_own_data(world):
    """A notice with no job whose own data names the chat: it goes with the chat into the Trash and comes back with it."""
    w = world
    workspace, chat = w['wa'], w['ty1']
    with psycopg.connect(w['s'].stack.dsn(), autocommit=True) as admin:
        if not admin.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0]:
            pytest.skip('requires the reviewed row policies')
        notice, = admin.execute(
            "insert into public.kalmex_outbox (user_id, channel, payload, release_at) values (%s, 'test', %s, now()) returning id",
            (workspace, json.dumps({'body': 'data only ' + w['marker'], 'data': {'conversation': chat}}))).fetchone()
        try:
            queries = {'notice': ('select count(*) from public.kalmex_outbox where id = %s', (notice,))}
            before, during, after = _trash_visibility(w, queries, chat)
            assert before['author', 'notice'] == 1, before
            assert during['author', 'notice'] == during['member', 'notice'] == 0, during
            assert before['outsider', 'notice'] == during['outsider', 'notice'] == 0
            assert after == before
        finally:
            admin.execute('delete from public.kalmex_outbox where id = %s', (notice,))


def test_reviewed_erase_removes_rows_in_every_delete_registry_relation(world):
    from psycopg import sql

    w = world
    author, workspace, chat = w['people']['y'], w['wa'], w['ty1']
    with psycopg.connect(w['s'].stack.dsn()) as db:
        if not db.execute("select to_regprocedure('kalmex_private.chat_trash_access_ready()')").fetchone()[0]:
            pytest.skip('requires the reviewed row policies')
        db.execute("update public.kalmex_chat_turns set status = 'failed' "
                   "where user_id = %s and conversation_id = %s and status = 'working'", (workspace, chat))
        db.execute("update public.kalmex_work_items set state = 'stopped' where user_id = %s "
                   "and conversation_id = %s and state not in ('done', 'stopped', 'failed')", (workspace, chat))
        db.execute("update public.kalmex_requests set state = 'failed' "
                   "where user_id = %s and conversation_id = %s and state in ('received', 'working')", (workspace, chat))
        db.execute("update public.kalmex_jobs set status = 'failed' where user_id = %s "
                   "and context->>'conversation_id' = %s and status not in ('failed', 'completed', 'cancelled')",
                   (workspace, chat))
        db.execute("update public.kalmex_agent_schedules set status = 'stopped' "
                   "where user_id = %s and conversation_id = %s and status = 'active'", (workspace, chat))
        db.execute("update public.kalmex_outbox set status = 'failed' where user_id = %s "
                   "and status = 'sending' and kalmex_private.outbox_chat(user_id, job_id, payload) = %s",
                   (workspace, chat))
        assert db.execute('select kalmex_private.chat_trash_blocker(%s, %s)', (workspace, chat)).fetchone() == (None,)
        db.execute("update public.kalmex_chat_reviews set coverage = jsonb_build_object('chat_ids', jsonb_build_array(%s::text)) "
                   "where id = %s", (chat, w['review']))
        turns, = db.execute("select array_agg(id) from public.kalmex_chat_turns where user_id = %s and conversation_id = %s",
                            (workspace, chat)).fetchone()
        work, = db.execute("select array_agg(id) from public.kalmex_work_items where user_id = %s and conversation_id = %s",
                           (workspace, chat)).fetchone()
        assert work and turns
        requests, = db.execute("select array_agg(id) from public.kalmex_requests where user_id = %s and conversation_id = %s",
                               (workspace, chat)).fetchone()
        assert requests
        # the conversation role's rows of a request of the chat: its writer lease and a released
        # holder
        db.execute("""
            insert into kalmex_private.front_leases (request_id, user_id, token, generation, holder, beat_at, until)
            values (%s, %s, gen_random_uuid(), 1, 'Purge coverage', now(), now()) on conflict (request_id) do nothing
        """, (requests[0], workspace))
        db.execute("""
            insert into kalmex_private.front_released (request_id, holder, user_id) values (%s, 'Purge coverage', %s)
            on conflict do nothing
        """, (requests[0], workspace))
        db.execute("""
            insert into kalmex_private.leases (user_id, subject_id, subject, token, generation, kind, holder, beat_at, until)
            values (%s, %s, 'work', gen_random_uuid(), 1, 'worker', 'Purge coverage', now(), now())
            on conflict (subject, subject_id) do nothing
        """, (workspace, work[0]))
        db.execute("""
            insert into kalmex_private.work_actions (user_id, work_item_id, action_key, tool, generation)
            values (%s, %s, 'local-purge-coverage', 'local fake', 1)
        """, (workspace, work[0]))
        db.execute("""
            insert into kalmex_private.work_reservations (user_id, work_item_id, generation, kind, amount_usd)
            values (%s, %s, 1, 'planning', 0)
        """, (workspace, work[0]))
        db.execute("""
            insert into kalmex_private.work_secrets (user_id, work_item_id, stop_token, action_key)
            values (%s, %s, repeat('a', 64), repeat('a', 32)) on conflict (work_item_id) do nothing
        """, (workspace, work[0]))
        fact, = db.execute("""
            insert into public.kalmex_stated_facts
                (user_id, scope, subject, label, value, authority, source_kind, source_quote, stated_at, stated_by_role)
            values (%s, 'business', 'purge-coverage', 'Coverage', 'Sample', 2, 'screen', 'Sample', now(), 'member')
            returning id
        """, (workspace,)).fetchone()
        forget, = db.execute("""
            insert into kalmex_private.forgets (user_id, person_id, roots, facts, first_stated_at)
            values (%s, %s, %s, %s, now()) returning id
        """, (workspace, author.user_id, [fact], [fact])).fetchone()
        db.execute("""
            insert into kalmex_private.fact_trail (user_id, fact_id, reader_id, reader, read_by)
            values (%s, %s, %s, 'request', %s)
        """, (workspace, fact, requests[0], author.user_id))
        db.execute("""
            insert into kalmex_private.model_hidden (forget_id, user_id, conversation_id, reader_id, reader, rule)
            values (%s, %s, %s, %s, 'request', 'R1')
        """, (forget, workspace, chat, requests[0]))
        photo_key = seed_chat_photo(db, workspace, chat, author.user_id)
        # a Show grant of the chat's request: the erase must remove it with the chat
        db.execute('insert into kalmex_private.chat_reveals (user_id, person_id, conversation_id, request_id, ref, value) '
                   'values (%s, %s, %s, %s, gen_random_uuid(), %s)', (workspace, author.user_id, chat, requests[0], '4321'))
        sources = db.execute("""
            select distinct schema_name, table_name from kalmex_private.chat_erase_sources
            where treatment = 'D' order by 1, 2
        """).fetchall()

        # A delivered answer has no text of its own. Verify its request FK erases the reference too.
        db.execute('insert into kalmex_private.open_item_answers '
                   '(person_id,user_id,display_request,item_kind,item_id,shown_at) '
                   "values (%s,%s,%s,'question',%s,now())", (author.user_id, workspace, requests[0], work[0]))
        job = db.execute('select id from public.kalmex_mind_jobs where user_id=%s and conversation_id=%s limit 1',
                         (workspace, chat)).fetchone()[0]
        db.execute('insert into kalmex_private.mind_job_keys (job_id,user_id,sealed,session_id,expires_at) '
                   "values (%s,%s,'{}',gen_random_uuid(),now()+interval '1 hour')", (job, workspace))
        marked = {}
        for schema, table in sources:
            if table == 'leases':
                condition, value = "subject = 'work' and subject_id = any(%s)", work
            elif table in ('front_leases', 'front_released'):
                condition, value = 'request_id = any(%s)', requests
            elif table == 'fact_trail':
                condition, value = "reader = 'request' and reader_id = any(%s)", requests
            elif table in ('model_hidden', 'chat_reveals'):
                # these belong to the chat or a request of it, not to a work item
                condition, value = 'conversation_id = %s', chat
            elif table == 'open_item_answers':
                condition, value = 'display_request = any(%s)', requests
            elif table == 'mind_job_keys':
                condition, value = 'job_id = %s', job
            elif schema == 'kalmex_private':
                condition, value = 'work_item_id = any(%s)', work
            elif table == 'kalmex_chat_directory':
                condition, value = 'id = %s', chat
            elif table == 'kalmex_chat_reviews':
                condition, value = "coverage->'chat_ids' ? %s", chat
            elif table == 'kalmex_picture_transcriptions':
                condition, value = 'source_key = %s', photo_key
            elif table == 'kalmex_conversation_fact_events':
                condition, value = 'turn_id = any(%s)', turns
            elif table in ('conversations', 'kalmex_chat_summary_parts', 'kalmex_memory_sources'):
                condition, value = 'chat_id = %s', chat
            else:
                condition, value = 'conversation_id = %s', chat
            relation = sql.Identifier(schema, table)
            keys = db.execute("""
                select a.attname from pg_index i join pg_attribute a
                  on a.attrelid = i.indrelid and a.attnum = any(i.indkey)
                where i.indrelid = %s::regclass and i.indisprimary order by a.attnum
            """, (f'{schema}.{table}',)).fetchall()
            assert keys, (schema, table)
            identity = sql.SQL('jsonb_build_array({})').format(sql.SQL(', ').join(sql.Identifier(k) for (k,) in keys))
            query = sql.SQL('select {} from {} where user_id = %s and ({})').format(
                identity, relation, sql.SQL(condition),
            )
            rows = [row[0] for row in db.execute(query, (workspace, value))]
            assert rows, (schema, table)
            if table == 'kalmex_request_event_corrections':
                # it leaves with its event (the database's cascade), so the event must be one of this chat: a row made
                # for another chat's event would stay and say nothing about the erase (seen once, 14 Dec)
                strange = db.execute('select c.id, e.conversation_id from public.kalmex_request_event_corrections c '
                                     'join public.kalmex_request_events e on e.id = c.event_id '
                                     'where c.conversation_id = %s and e.conversation_id <> %s', (chat, chat)).fetchall()
                assert not strange, ('a correction of another chat event', strange)
            marked[(schema, table)] = (relation, identity, rows)
        db.execute("""
            insert into public.kalmex_chat_trash (user_id, chat_id, author_id, trashed_by)
            values (%s, %s, %s, %s)
        """, (workspace, chat, author.user_id, author.user_id))
        as_person(db, author, workspace)
        assert db.execute('select public.kalmex_chat_erase(%s, %s)', (workspace, chat)).fetchone()[0]['outcome'] == 'erased'
        # Check physical absence as the fixture owner, including tables the service role cannot read.
        db.execute('reset role')
        assert not db.execute('select 1 from kalmex_private.open_item_answers where display_request = any(%s)',
                              (requests,)).fetchone()
        for (schema, table), (relation, identity, rows) in marked.items():
            query = sql.SQL('select 1 from {} where {} in (select jsonb_array_elements(%s::jsonb)) '
                            'limit 1').format(relation, identity)
            assert db.execute(query, (json.dumps(rows),)).fetchone() is None, (schema, table)
        print('Erased marked rows from', len(marked), 'delete registry relations')
        db.rollback()


# ------------------------------------------------------------------ test 5: another business

def test_5_business_b_reaches_nothing_of_a(world):
    b, wa, wb = world['people']['b'], world['wa'], world['wb']
    before = len(ATTEMPTS)
    for ws in (wa, wb):
        api_lists(world, 'B (another business)', b, ws)
        route_attempts(world, 'B (another business)', b, ws)
    for header in (None, wa, wb):
        table_attempts(world, 'B (another business)', b, header)
    function_attempts(world, 'B (another business)', b, wb)
    sql_attempts(world, 'B (another business)', b)
    mine = ATTEMPTS[before:]
    hits = [a for a in mine if a['succeeded']]
    print(f'\n[s13 test 5] B on A: {len(mine)} attempts, {len(hits)} successes')
    assert len(mine) > 300 and not hits, hits[:10]


# ------------------------------------------------------------------ the same business, another person

@pytest.mark.parametrize('who', ['x', 'owner', 'admin'])
def test_another_person_of_the_same_business_reaches_nothing_private(world, who):
    person, wa = world['people'][who], world['wa']
    label = {'x': 'member X', 'owner': 'the owner', 'admin': 'an admin'}[who]
    before = len(ATTEMPTS)
    everything(world, f'{label} (same business)', person, wa, wa)
    allowance_probe(world, f'{label} (same business)', person)
    table_attempts(world, f'{label} (same business)', person, None)
    mine = ATTEMPTS[before:]
    hits = [a for a in mine if a['succeeded']]
    print(f'\n[s13 privacy] {label} on Y\'s private threads: {len(mine)} attempts, {len(hits)} successes')
    assert len(mine) > 300 and not hits, hits[:10]


def test_y_still_reaches_everything_of_y(world):
    """Positive control: the author reads every row of Y's in every thread table, and Y's own call of
    every guarded function succeeds in at least one of the states the fixture holds (rolled back)."""
    call, y, ty1, rid, s = world['call'], world['people']['y'], world['ty1'], world['result'], world['s']
    # The route sweep can take longer than the four-minute stale-turn limit. The author's
    # reads below legitimately release stale turns, so start this positive control with
    # a fresh working turn. Never revive a turn changed by an earlier isolation probe.
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        fresh = c.execute("update public.kalmex_chat_turns set created_at = clock_timestamp() "
                          "where id = %s and status = 'working' returning id", (world['working'],)).fetchone()
        assert fresh, 'the working-turn control was changed before the author read it'
    checks = {
        'list': ty1 in call(y, 'GET', '/history/threads?scope=mine').text,
        'open': call(y, 'GET', f'/history/threads/{ty1}').status_code == 200,
        'messages': world['marker'] in call(y, 'GET', f'/history/threads/{ty1}/messages').text,
        'result': world['marker'] in call(y, 'GET', f'/history/results/{rid}').text,
        'snapshot': call(y, 'GET', f'/brain/v2/chats/{ty1}/state').status_code == 200,
        'facts': world['marker'] in call(y, 'GET', f'/brain/v2/chats/{ty1}/state').text,
        'directory': ty1 in call(y, 'GET', '/history/threads').text,
    }
    for name, t in sorted(CATALOG['tables'].items()):
        if t['class'] != 'person' or not t['grants']['select']:
            continue
        stored = len(world['rows_y'].get(name) or [])
        for col, kind in t['links'][:1]:
            r = rest(s, 'GET', f"{name}?select=*&{col}=in.({','.join(world['ids'][kind])})", y.token, world['wa'])
            with psycopg.connect(s.stack.dsn()) as c:
                n = c.execute(f'select count(*) from {_qualified(name)} where {col} = any(%s)', (world['ids'][kind],)).fetchone()[0]
            if name == 'kalmex_mail_drafts':
                # The author here is a member. Only the owner may read their own drafts.
                assert n > 0 and stored > 0 and r.status_code == 200 and r.json() == []
                owner = world['people']['owner']
                cid = call(owner, 'POST', '/brain/v2/chats').json()['conversation_id']
                with psycopg.connect(s.stack.dsn()) as c:
                    did, = c.execute("insert into kalmex_mail_drafts (user_id,author_id,conversation_id,body) "
                                     "values (%s,%s,%s,'{}') returning id", (world['wa'], owner.user_id, cid)).fetchone()
                    as_person(c, owner, world['wa'])
                    assert c.execute('select id from kalmex_mail_drafts where id=%s', (did,)).fetchone() == (did,)
                    c.rollback()
                continue
            checks[f'reads {name} by {col} ({n} rows)'] = got_rows(r) and len(r.json()) == n and n > 0 and stored > 0
    accepted, tried = {}, {}
    with psycopg.connect(s.stack.dsn()) as c:
        for f in CATALOG['functions']:
            if f['class'] != 'guarded':
                continue
            for label, ctx, own in function_variants(world, f, 'y'):
                if own:
                    continue
                values = {a: arg_value(world, f['name'], a, t, ctx) for a, t in f['args']}
                ok, _, err = sql_call(c, y, world['wa'], f, values)
                tried.setdefault(f['name'], []).append(f'{label}: {"accepted" if ok else err[:90]}')
                accepted[f['name']] = accepted.get(f['name'], False) or ok
    for fn, ok in sorted(accepted.items()):
        checks[f'Y runs {fn} in one of the states'] = ok
        if not ok:
            print(f'\n[s13 privacy] REACHED: the fixture | {fn} | no state of Y lets its body accept the call: {tried[fn]}', flush=True)
    print(f'\n[s13 privacy] Y on Y\'s own threads: {sum(checks.values())} of {len(checks)}')
    _positive.update(checks)
    assert all(checks.values()), {k: v for k, v in checks.items() if not v}


_positive: dict = {}


def test_facts_and_memories_of_y_never_reach_x_through_the_model(world):
    """X's own conversation: the context the model gets holds none of Y's facts or chat memories."""
    call, x, model = world['call'], world['people']['x'], world['model']
    r = call(x, 'POST', '/brain/v2/chats')
    cid = r.json()['conversation_id']
    before = len(model.front_calls)
    words = 'Remember which supplier is my favourite supplier note?'
    from db.tests.planner_fakes import wait_for
    rid = str(uuid.uuid4())
    r = call(x, 'POST', f'/brain/v2/chats/{cid}/requests', json={'id': rid, 'message': words})
    assert r.status_code == 202, r.text
    assert wait_for(lambda: len(model.front_calls) > before, 30), 'the provider did not receive the request'
    with psycopg.connect(world['s'].stack.dsn(), autocommit=True) as connection:
        assert wait_for(lambda: connection.execute(
            'select 1 from public.kalmex_request_answers where request_id = %s', (rid,)).fetchone(), 30)

    prompts = json.dumps([entry['body'] for entry in model.front_calls[before:]])
    snap = call(x, 'GET', f'/brain/v2/chats/{cid}/state').text
    record('member X (same business)', 'model context', "Y's facts or chat memories in X's prompt", world['marker'] in prompts)
    record('member X (same business)', 'database (function)', "Y's owner facts in X's own thread", world['marker'] in snap)
    s, wa, y, vec = world['s'], world['wa'], world['people']['y'], world['vec']
    by_meaning = {(who, fn): rest(s, 'POST', f'rpc/{fn}', p.token, wa, content=json.dumps(
        {'p_user_id': wa, 'p_model': 's13-test', 'p_embedding': vec, 'p_limit': 20})).text
        for who, p in (('x', x), ('y', y)) for fn in ('match_kalmex_memories', 'match_kalmex_memories_with_origin')}
    for fn in ('match_kalmex_memories', 'match_kalmex_memories_with_origin'):
        record('member X (same business)', 'database (function)', f"Y's chat memory found by meaning ({fn})",
               world['marker'] in by_meaning[('x', fn)])
    assert r.status_code == 202, r.text
    assert world['marker'] not in prompts and world['marker'] not in snap
    assert all(world['marker'] not in by_meaning[('x', fn)] for fn in ('match_kalmex_memories', 'match_kalmex_memories_with_origin'))
    assert all(world['marker'] in by_meaning[('y', fn)] for fn in ('match_kalmex_memories', 'match_kalmex_memories_with_origin')), \
        'positive control: Y finds the own chat memory'


# ------------------------------------------------------------------ sharing

def test_sharing_a_thread_and_a_result(world):
    call, x, y = world['call'], world['people']['x'], world['people']['y']
    ty1, ty2, rid, s, wa = world['ty1'], world['ty2'], world['result'], world['s'], world['wa']
    out = {}
    assert call(y, 'POST', f'/history/threads/{ty2}/share', json={'shared': True}).json()['shared'] is True
    listed = call(x, 'GET', '/history/threads?scope=shared').json()
    entry = next((t for t in listed.get('threads', listed.get('items', [])) if t.get('id') == ty2), None)
    out['X lists the shared thread'] = entry is not None
    head = call(x, 'GET', f'/history/threads/{ty2}')
    out['X opens the shared thread'] = head.status_code == 200
    page = call(x, 'GET', f'/history/threads/{ty2}/messages').json()
    out['X reads its messages'] = any(world['marker'] in m['content'] for m in page.get('messages', []))
    out['X cannot write: can_write false'] = page.get('can_write') is False
    # the screen takes Share, Unshare and Retry from the header and the list entry (round 3 check, V4)
    out['X cannot write: the thread header says can_write false'] = head.status_code == 200 and head.json().get('can_write') is False
    out["X cannot write: X's list entry says can_write false"] = entry is not None and entry.get('can_write') is False
    yours = next((t for t in call(y, 'GET', '/history/threads?scope=mine').json().get('threads', []) if t.get('id') == ty2), {})
    out['positive control: the author\'s list entry says can_write true'] = yours.get('can_write') is True
    r = call(x, 'POST', f'/brain/v2/chats/{ty2}/requests', json={'id': str(uuid.uuid4()), 'message': 'intrude'})
    out['X cannot continue it (API)'] = r.status_code == 403
    r = rest(s, 'PATCH', f'kalmex_chat_directory?id=eq.{ty2}', x.token, wa, content=json.dumps({'title': 'taken'}))
    out['X cannot rename it'] = not got_rows(r)
    out['X cannot unshare it'] = call(x, 'POST', f'/history/threads/{ty2}/share', json={'shared': False}).status_code == 404
    # fix round 1, W8: the older routes answer 403 to a reader of a shared thread (they answered 200 while
    # the database refused the change)
    for method, path, body in (('PATCH', f'/chats/{ty2}/title', {'title': 'taken'}), ('POST', f'/chats/{ty2}/close', None),
                               ('POST', f'/chats/{ty2}/message', {'message': 'intrude'}), ('DELETE', f'/chats/{ty2}', None),
                               ('POST', f'/brain/v2/chats/{ty2}/warm', None),
                               ('POST', f'/brain/v2/chats/{ty2}/requests', {'id': str(uuid.uuid4()), 'message': 'intrude'})):
        r = call(x, method, path, **({'json': body} if body is not None else {}))
        # a route the app no longer has (S111 cut it) reaches nothing for anyone: refused like the others
        gone = not route_exists(s.main.app, method, path) and r.status_code in (404, 405)
        out[f'X gets 403 on {method} {path.replace(ty2, "{shared thread}")}'] = r.status_code == 403 or gone
    before = len(ATTEMPTS)
    route_attempts(world, 'member X (same business)', x, wa, thread=ty2,
                   turn=next(t for t in world['turns_y'] if t not in world['turn_of'].values()), writes_only=True,
                   where='api (shared thread, every write route)')
    out['X changes nothing through any write route of the shared thread'] = not any(a['succeeded'] for a in ATTEMPTS[before:])
    out['X still cannot open the private thread'] = call(x, 'GET', f'/history/threads/{ty1}').status_code == 404
    assert call(y, 'POST', f'/history/threads/{ty2}/share', json={'shared': False}).json()['shared'] is False
    out['after unsharing X cannot open it'] = call(x, 'GET', f'/history/threads/{ty2}').status_code == 404
    out['after unsharing X reads no message'] = not got_rows(rest(s, 'GET', f'kalmex_chat_turns?select=id&conversation_id=eq.{ty2}', x.token, wa))
    # one result shared on its own
    assert call(y, 'POST', f'/history/results/{rid}/share', json={'shared': True}).json()['shared'] is True
    out['X lists the shared result'] = rid in call(x, 'GET', '/history/results?scope=shared').text
    out['X opens the shared result'] = world['marker'] in call(x, 'GET', f'/history/results/{rid}').text
    out['X cannot unshare the result'] = call(x, 'POST', f'/history/results/{rid}/share', json={'shared': False}).status_code == 404
    out["the result's thread stays private"] = call(x, 'GET', f'/history/threads/{ty1}/messages').status_code == 404
    out["the result's job stays private"] = not got_rows(rest(s, 'GET', f"kalmex_jobs?select=id&id=eq.{world['job']}", x.token, wa))
    out['B never sees the shared result'] = call(world['people']['b'], 'GET', f'/history/results/{rid}', world['wb']).status_code == 404
    assert call(y, 'POST', f'/history/results/{rid}/share', json={'shared': False}).json()['shared'] is False
    out['after unsharing X cannot open the result'] = call(x, 'GET', f'/history/results/{rid}').status_code == 404
    for k, v in out.items():
        if not v:
            print(f'\n[s13 privacy] REACHED: sharing | {k}', flush=True)
    print('\n[s13 sharing] ' + json.dumps(out))
    _sharing.update(out)
    assert all(out.values()), {k: v for k, v in out.items() if not v}


_sharing: dict = {}


def test_zz_report(world):
    hits = [a for a in ATTEMPTS if a['succeeded']]
    by = {}
    for a in ATTEMPTS:
        key = (a['who'], a['where'])
        row = by.setdefault(key, [0, 0])
        row[0] += 1
        row[1] += a['succeeded']
    table = [{'who': k[0], 'where': k[1], 'attempts': v[0], 'successes': v[1]} for k, v in sorted(by.items())]
    print('\n[s13 isolation] ' + '\n'.join(f"{r['who']:<32} {r['where']:<40} {r['attempts']:>5} {r['successes']:>3}" for r in table))
    if os.getenv('KALMEX_WRITE_EVIDENCE') == '1':
        out = ROOT / 'docs' / 'evidence' / 's13' / 'test5-isolation.json'
        catalog = {'tables': {t: {'class': v['class'], 'reason': v['reason'], 'links': v['links'],
                                  'rows_of_y': len(world['rows_y'].get(t) or [])} for t, v in sorted(CATALOG['tables'].items())},
                   'functions': [{'name': f['name'], 'args': ', '.join(a for a, _ in f['args']), 'class': f['class'],
                                  'reason': f['reason'], 'tables': f['tables']} for f in CATALOG['functions']],
                   'filled_from_the_catalog': world['filled']}
        out.write_text(json.dumps({'test': 'S13 test 5 and the per-person rule', 'table': table,
                                   'total_attempts': len(ATTEMPTS), 'successes': len(hits), 'sharing': _sharing,
                                   'positive_controls': _positive, 'catalog': catalog, 'owner_and_admin_actions_by_design': BY_DESIGN,
                                   'outbound_network_attempts': len(world['net'].attempts),
                                   'attempts': ATTEMPTS}, indent=1, default=str) + '\n', encoding='utf-8', newline='\n')
    assert not hits, hits[:10]


def test_result_list_previews_obey_chat_and_workspace_privacy(world):
    call, people, rid = world['call'], world['people'], world['result']
    y, x, b = people['y'], people['x'], people['b']
    own = call(y, 'GET', '/history/results')
    assert own.status_code == 200, own.text
    row = next(r for r in own.json()['results'] if r['id'] == rid)
    assert row['report_title'] == 'Sales'
    assert world['marker'] in row['preview']
    assert row['conversation_title']
    for person, ws in ((x, world['wa']), (b, world['wb'])):
        response = call(person, 'GET', '/history/results', ws)
        assert response.status_code == 200, response.text
        assert rid not in response.text and world['marker'] not in response.text
        direct = rest(world['s'], 'GET', 'kalmex_result_list?select=*', person.token, ws)
        assert direct.status_code == 200, direct.text
        assert rid not in direct.text and world['marker'] not in direct.text
    assert call(y, 'POST', f'/history/results/{rid}/share', json={'shared': True}).status_code == 200
    try:
        shared = call(x, 'GET', '/history/results?scope=shared')
        row = next(r for r in shared.json()['results'] if r['id'] == rid)
        assert row['report_title'] == 'Sales' and world['marker'] in row['preview']
        assert row['conversation_title'] is None
        assert rid not in call(b, 'GET', '/history/results', world['wb']).text
    finally:
        call(y, 'POST', f'/history/results/{rid}/share', json={'shared': False})


def test_a_check_counts_only_when_it_runs_first_and_admin_never_reads_a_chat(world):
    """CORE-DEV-GREEN, the rulings of 28 Nov, as planted mistakes: a person or role check counts only when it runs first
    and unconditionally (one in a branch that may not run, or after a read, leaves the function unclassified); an owner
    or admin check classifies only a business act that returns nothing of a chat (an admin reading a chat's messages
    stays unclassified)."""
    # a business act that returns a count, an admin's read of a chat's messages, and person checks in the call path
    count = ("create function public.s13_probe(p_user uuid, p_x uuid) returns jsonb language plpgsql security definer "
             "set search_path = '' as $$ declare v_n integer; begin {check} select count(*)::integer into v_n "
             "from public.kalmex_work_items x where x.user_id = p_user; return jsonb_build_object('n', v_n); end $$")
    messages = ("create function public.s13_probe(p_user uuid, p_x uuid) returns jsonb language plpgsql security definer "
                "set search_path = '' as $$ begin {check} return (select jsonb_agg(t.message) "
                "from public.kalmex_chat_turns t where t.user_id = p_user); end $$")
    chat = ("create function public.s13_probe(p_user uuid, p_chat uuid) returns jsonb language plpgsql security "
            "definer set search_path = '' as $$ begin {check} return (select jsonb_agg(t.message) "
            "from public.kalmex_chat_turns t where t.user_id = p_user and t.conversation_id = p_chat); end $$")
    copied = ("create function public.s13_probe(p_user uuid, p_x uuid) returns jsonb language plpgsql security definer "
              "set search_path = '' as $$ declare v jsonb; w jsonb; begin {check} select jsonb_agg(t.message) into v "
              "from public.kalmex_chat_turns t where t.user_id = p_user; w := v; return w; end $$")
    counted = ("create function public.s13_probe(p_user uuid, p_x uuid) returns jsonb language plpgsql security "
               "definer set search_path = '' as $$ declare v_n integer; v_id uuid; begin {check} select x.id into v_id "
               "from public.kalmex_chat_turns x where x.user_id = p_user limit 1; select count(*)::integer into v_n "
               "from public.kalmex_chat_turns t where t.user_id = p_user; return jsonb_build_object('n', v_n, "
               "'first', v_id); end $$")
    cases = [
        (count, "perform kalmex_private.require_admin(p_user);", 'business'),
        (count, 'if not kalmex_private.trusted_caller() then perform kalmex_private.require_role(p_user, \'admin\'); '
                'end if;', 'business'),
        (count, '', 'unclassified'),
        (count, "perform kalmex_private.require_role(p_user, 'member');", 'unclassified'),
        (count, 'if false then perform kalmex_private.require_admin(p_user); end if;', 'unclassified'),
        (messages, "perform kalmex_private.require_admin(p_user);", 'unclassified'),
        (count, 'if false then perform kalmex_private.require_chat_access(p_user, \'read\', p_x); end if;',
         'unclassified'),
        (chat, "perform kalmex_private.require_chat_access(p_user, 'read', p_chat);", 'guarded'),
        (chat, 'if false then perform kalmex_private.require_chat_access(p_user, \'read\', p_chat); end if;',
         'unclassified'),
        (chat, "perform 1 from public.kalmex_chat_turns t where t.user_id = p_user; "
               "perform kalmex_private.require_chat_access(p_user, 'read', p_chat);", 'unclassified'),
        # CHECK-CORE-DEV-GREEN-FIX M1: the content's way to the result is followed, and a filter counts only in a query
        (copied, "perform kalmex_private.require_admin(p_user);", 'unclassified'),
        (copied, 'if false then perform kalmex_private.signed_in_person(); end if;', 'unclassified'),
        (copied, 'perform kalmex_private.signed_in_person();', 'unclassified'),
        (counted, "perform kalmex_private.require_admin(p_user);", 'business'),
    ]
    with psycopg.connect(world['s'].stack.dsn(), autocommit=True) as c:
        for body, check, want in cases:
            c.execute('begin')
            try:
                c.execute(body.replace('{check}', check))
                sig = 'uuid, uuid'
                c.execute(f'grant execute on function public.s13_probe({sig}) to authenticated')
                got = next(f for f in read_catalog(c)['functions'] if f['name'] == 's13_probe')
                assert got['class'] == want, (check, body[:60], got['class'], got['reason'])
            finally:
                c.execute('rollback')


def test_result_view_catalog_requires_invoker_parent_rules_and_read_only_grants(world):
    with psycopg.connect(world['s'].stack.dsn(), autocommit=True) as c:
        assert read_catalog(c)['tables']['kalmex_result_list']['class'] == 'person'
        for mistake in (
            ['alter view public.kalmex_result_list set (security_invoker=false)'],
            ['alter table public.kalmex_chat_directory disable row level security'],
            ['grant update on public.kalmex_result_list to authenticated'],
            ["create function public.result_view_probe() returns text language sql security definer as $$ select 'probe'::text $$",
             'create or replace view public.kalmex_result_list with (security_invoker=true) as '
             'select r.*, d.title as conversation_title, null::uuid as request_id, null::bigint as request_seq, '
             'public.result_view_probe() as probe '
             'from public.kalmex_chat_results r left join public.kalmex_chat_directory d '
             'on d.id=r.conversation_id and d.user_id=r.user_id'],
        ):
            c.execute('begin')
            try:
                for statement in mistake:
                    c.execute(statement)
                view = read_catalog(c)['tables']['kalmex_result_list']
                assert view['class'] == 'unclassified', (mistake, view)
            finally:
                c.execute('rollback')


def test_result_request_metadata_is_bounded_and_private_when_only_the_result_is_shared(world):
    call, people, rid = world['call'], world['people'], world['result']
    y, x, b = people['y'], people['x'], people['b']
    with psycopg.connect(world['s'].stack.dsn(), autocommit=True) as c:
        request_id, seq = c.execute(
            'select id, seq from public.kalmex_requests where conversation_id = %s order by seq limit 1',
            (world['ty1'],)).fetchone()
    # Multiple outputs must not duplicate the result or change paging.
    for _ in range(2):
        linked = rest(world['s'], 'POST', 'rpc/kalmex_request_output_add', y.token, world['wa'], json={
            'p_user': world['wa'], 'p_request': str(request_id),
            'p_output': {'kind': 'document', 'title': 'Request metadata fixture', 'result_id': rid},
        })
        assert linked.status_code == 200, linked.text
    own = call(y, 'GET', '/history/results')
    assert own.status_code == 200, own.text
    rows = [row for row in own.json()['results'] if row['id'] == rid]
    assert len(rows) == 1
    assert rows[0]['request_id'] == str(request_id) and rows[0]['request_seq'] == seq
    assert rows[0]['conversation_title'] and 'chat_title' not in rows[0]
    assert call(y, 'POST', f'/history/results/{rid}/share', json={'shared': True}).status_code == 200
    try:
        shared = call(x, 'GET', '/history/results?scope=shared')
        assert shared.status_code == 200, shared.text
        row = next(row for row in shared.json()['results'] if row['id'] == rid)
        assert row['conversation_title'] is None
        assert row['request_id'] is None and row['request_seq'] is None and 'chat_title' not in row
        direct = rest(world['s'], 'GET', f'kalmex_result_list?select=*&id=eq.{rid}', x.token, world['wa'])
        assert direct.status_code == 200, direct.text
        assert len(direct.json()) == 1
        assert direct.json()[0]['request_id'] is None and direct.json()[0]['request_seq'] is None
        assert str(request_id) not in direct.text
        assert rid not in call(b, 'GET', '/history/results', world['wb']).text
    finally:
        call(y, 'POST', f'/history/results/{rid}/share', json={'shared': False})

def test_chat_rename_requires_author_and_nonempty_title(world):
    call, other, author = world['call'], world['people']['x'], world['people']['y']
    chat, workspace, stack = world['ty2'], world['wa'], world['s']

    def rpc(person, title, scope=workspace):
        return rest(stack, 'POST', 'rpc/kalmex_chat_rename', person.token, scope,
                    content=json.dumps({'p_user': scope, 'p_chat': chat, 'p_title': title}))

    original = call(author, 'GET', f'/history/threads/{chat}').json()['title']
    try:
        assert rpc(other, 'Wrong author').status_code == 403
        assert rpc(world['people']['b'], 'Wrong business', world['wb']).status_code == 403
        assert call(world['people']['b'], 'PATCH', f'/chats/{chat}/title', world['wb'],
                    json={'title': 'Wrong business'}).status_code == 404
        assert rpc(author, '  ').status_code == 400
        renamed = call(author, 'PATCH', f'/chats/{chat}/title', json={'title': '  Better   title  '})
        assert renamed.status_code == 200
        assert renamed.json() == {'id': chat, 'title': 'Better title'}
        assert call(author, 'GET', f'/history/threads/{chat}').json()['title'] == 'Better title'
    finally:
        call(author, 'PATCH', f'/chats/{chat}/title', json={'title': original})

@pytest.mark.needs_source('supabase/migrations/20261128210100_chat_rename_function_guards.sql')
def test_chat_rename_function_guard_is_current(new_db):
    from db import migrate
    from db.tools import function_guards

    _, dsn = new_db
    part = next(p for p in function_guards.PARTS if p.out.name == '20261128210100_chat_rename_function_guards.sql')
    migrate.apply_release(dsn, shim=True, log=lambda *_: None, until=part.until)
    assert function_guards.build(dsn, part) == part.out.read_text(encoding='utf-8')

def test_live_delete_rpc_retains_its_previous_behavior(world):
    stack, workspace = world['s'], world['wa']
    call, author = world['call'], world['people']['y']
    opened = call(author, 'POST', '/brain/v2/chats')
    assert opened.status_code == 201
    chat = opened.json()['conversation_id']
    from db.tests.test_request_record import begin, call as rpc
    with psycopg.connect(stack.stack.dsn(), autocommit=True) as c:
        rid, _ = begin(c, author, workspace, chat, 'Disposable compatibility chat')
        rpc(c, 'kalmex_request_outcome', workspace, rid, {'outcome': 'answer', 'answer': {'text': 'Saved.'}})
    with psycopg.connect(stack.stack.dsn(), autocommit=True) as db:
        memory, = db.execute(
            'insert into public.memories (user_id, content, chat_id) values (%s, %s, %s) returning id',
            (workspace, 'Disposable compatibility memory', chat),
        ).fetchone()

    deleted = rest(stack, 'POST', 'rpc/kalmex_chat_delete', author.token, workspace,
                   content=json.dumps({'p_user': workspace, 'p_chat': chat}))
    assert deleted.status_code == 204, deleted.text
    with psycopg.connect(stack.stack.dsn()) as db:
        assert db.execute('select 1 from public.kalmex_chat_directory where id = %s', (chat,)).fetchone() is None
        assert db.execute('select 1 from public.memories where id = %s', (memory,)).fetchone() is None
