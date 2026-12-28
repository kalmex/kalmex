"""Feature 1.2: every row id a database function takes belongs to the caller's workspace.

The guard of each callable function (db/tools/function_guards.py) checks the workspace argument and
then every row id argument (ID_ARGS). Here, for EVERY function and EVERY id argument, B calls the
function for B's own workspace (p_user = B, or B's own spending session) with an id of A's row in
that one argument: the call must be refused with "row of another workspace" before the body runs.
The same call with B's own row passes the check (so the check is not simply refusing everything).

Functions members may call are called with B's own token; the server-only ledger functions with the
service key acting for B (X-Kalmex-Workspace: B), the way the backend calls them.

Also (W3): members cannot call the ledger functions at all (spending, receipts, guide history,
mission progress, cost recovery), the service role is bound to the workspace its request names, and
the backend still reaches the ledger for the request's own workspace.
"""
import json
import uuid

import httpx
import psycopg
import pytest

from db.tests.seed import Plan
from db.tools.function_guards import DIRECT as ANCHORS

HTTP = httpx.Client(timeout=30)
REFUSED = 'not found in this business'


@pytest.fixture(scope='module')
def world(app_stack):
    s = app_stack
    a, b = s.sign_up(), s.sign_up()
    wa, wb = s.new_workspace(a, 'Ids A'), s.new_workspace(b, 'Ids B')
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        plan = Plan.read(c)
        rows_a = plan.seed(c, wa, f'A-{uuid.uuid4().hex[:10]}')
        rows_b = plan.seed(c, wb, f'B-{uuid.uuid4().hex[:10]}')
        # Recovery checks the document's real chat author. The generic seed has no
        # foreign key to infer this link; use separate chats so the delete-function
        # controls cannot erase the later recovery control's parent.
        for workspace, rows in ((wa, rows_a), (wb, rows_b)):
            for document in rows['kalmex_conversation_sources']:
                c.execute("insert into public.kalmex_chat_directory (id, user_id, author_id, kind) "
                          "values (%s, %s, %s, 'main') on conflict (id) do nothing",
                          (document['conversation_id'], workspace, plan.owner(c, workspace)))
        before = plan.checksum(c, wa)
        # S123 - LIVE-L1: a member change writes notes (kalmex_live_notes, at commit, server only); the notes and
        # members of A now, so test_a_is_unchanged can expect exactly the notes of a member added later
        notes_before = set(c.execute('select person_id, seq from public.kalmex_live_notes where user_id = %s',
                                     (wa,)).fetchall())
        members_before = {r[0] for r in c.execute('select user_id from public.workspace_members where workspace_id = %s',
                                                  (wa,)).fetchall()}
        every = [(name, (list(names[:n]), list(types), can_member)) for name, names, n, types, can_member in c.execute("""
            select p.proname, coalesce(p.proargnames, '{}'), p.pronargs,
                   array(select format_type(t, null) from unnest(p.proargtypes) t),
                   has_function_privilege('authenticated', p.oid, 'execute')
            from pg_proc p join pg_namespace n on n.oid = p.pronamespace
            where n.nspname = 'public' and p.prokind = 'f' and p.prorettype <> 'trigger'::regtype
              and not exists (select 1 from pg_depend d where d.objid = p.oid and d.deptype = 'e')
            order by p.proname, p.pronargs""").fetchall()]
    # a name with overloads (B5 P5's open and close; CONTRACT 18.35: overloads differ in arity): the ID_ARGS cases
    # run on the overload that has the listed id argument; every overload's uuid arguments are classified below
    from db.tools.function_guards import ID_ARGS
    funcs = {}
    for name, sig in every:
        listed = {a for (f, a) in ID_ARGS if f == name}
        if name not in funcs or (listed and listed <= set(sig[0]) and not listed <= set(funcs[name][0])):
            funcs[name] = sig
    return {'s': s, 'a': a, 'b': b, 'wa': wa, 'wb': wb, 'plan': plan, 'rows_a': rows_a, 'rows_b': rows_b,
            'before': before, 'funcs': funcs, 'every': every, 'notes_before': notes_before,
            'members_before': members_before}


def rpc(s, fn, args, *, token=None, workspace=None):
    """POST /rest/v1/rpc/<fn> with a person's token, or (token None) with the service key."""
    key = token or s.stack.service_key
    headers = {'apikey': s.stack.anon_key if token else s.stack.service_key, 'Authorization': f'Bearer {key}',
               'Content-Type': 'application/json'}
    if workspace:
        headers['X-Kalmex-Workspace'] = workspace
    return HTTP.post(f'{s.stack.url}/rest/v1/rpc/{fn}', content=json.dumps(args, default=str), headers=headers)


def dummy(t: str, name: str):
    t = t.lower()
    if t == 'uuid':
        return str(uuid.uuid4())
    if t.endswith('[]'):
        return []
    if t in ('integer', 'bigint', 'smallint', 'numeric'):
        return 1
    if t == 'boolean':
        return False
    if t in ('jsonb', 'json'):
        return {}
    if t.startswith('timestamp'):
        return '2026-01-01T00:00:00Z'
    if t == 'date':
        return '2026-01-01'
    if t == 'vector':
        return '[' + ','.join(['0.1'] * 1536) + ']'
    return 'add' if name == 'p_operation' else 'x'


def args_for(world, fn, workspace_rows, workspace):
    names, types, _ = world['funcs'][fn]
    session = (workspace_rows.get('kalmex_spend_sessions') or [{}])[0]
    out = {}
    for n, t in zip(names, types):
        if n in ANCHORS:
            out[n] = workspace
        elif n == 'p_period' and fn.startswith('kalmex_usage_') and t == 'text':
            out[n] = 'this_month'
        elif n == 'p_session':
            out[n] = session.get('id')
        elif n == 'p_token' and 'p_session' in names:
            out[n] = session.get('token')
        elif fn == 'kalmex_model_visible_ids' and n == 'p_kind':
            out[n] = 'request'
        elif fn == 'kalmex_picture_transcription_put' and n in ('p_person', 'p_kind', 'p_text'):
            owner = world['a'] if workspace == world['wa'] else world['b']
            out[n] = {'p_person': owner.user_id, 'p_kind': 'photo', 'p_text': None}[n]
        elif n == 'p_facts' and fn == 'kalmex_fact_forget_soft' and (workspace_rows.get('kalmex_stated_facts') or [None])[0]:
            out[n] = [str(workspace_rows['kalmex_stated_facts'][0]['id'])]   # the workspace's own fact: the other ids are tried alone
        elif n == 'p_person' and fn in ('kalmex_fact_forget_soft', 'kalmex_fact_restore', 'kalmex_mind_facts_back'):
            # S18.404: the caller names the signed-in person (the function checks it before it looks at any id)
            out[n] = (world['a'] if workspace == world['wa'] else world['b']).user_id
        elif n == 'p_person' and fn == 'kalmex_front_begin':
            # the server names the signed-in person: the author of the business's chat
            out[n] = str((workspace_rows.get('kalmex_chat_sessions') or [{}])[0].get('author_id'))
        elif n == 'p_default_cap' and fn == 'kalmex_front_begin':
            out[n] = 150                 # the server's default month cap (services.usage.ledger.default_cap)
        else:
            out[n] = dummy(t, n)
    return out


def with_own_rows(world, fn, args):
    """Every id argument of fn set to B's own seeded row of its table."""
    from db.tools.function_guards import ID_ARGS
    names, types, _ = world['funcs'][fn]
    for n, t in zip(names, types):
        target = ID_ARGS.get((fn, n))
        if target and world['rows_b'].get(target[0]):
            v = str(world['rows_b'][target[0]][0][target[1]])
            args[n] = [v] if t.endswith('[]') else v
    return args


def still_there(world, args, fn) -> bool:
    """Do B's rows named by fn's id arguments still exist? (The controls run real calls: a delete
    function removes B's row, and a later function then answers "not found in this business".)"""
    from db.tools.function_guards import EXISTING, EXISTING_IN, ID_ARGS
    with psycopg.connect(world['s'].stack.dsn()) as c:
        for (f, n) in ID_ARGS:
            if f != fn or (f, n) not in EXISTING or args.get(n) is None:
                continue
            homes = EXISTING_IN.get((f, n), [ID_ARGS[(f, n)]])
            for v in (args[n] if isinstance(args[n], list) else [args[n]]):
                if not any(c.execute(f'select 1 from public.{table} where {column}::text = %s and user_id = %s',
                                     (str(v), world['wb'])).fetchone() for table, column in homes):
                    return False
    return True


def id_cases():
    from db import migrate
    from db.tools.function_guards import ID_ARGS, ID_ARGS_ALSO, RETIRED_FUNCTIONS, REVIEW_FUNCTIONS
    cases = [(fn, arg, table, column) for (fn, arg), (table, column) in sorted(ID_ARGS.items())]
    cases += [(fn, arg, table, column) for (fn, arg), (table, column) in sorted(ID_ARGS_ALSO.items())]
    # functions waiting for the owner's review exist only where supabase/review/ is applied (the check's review step)
    # a function a contract migration dropped keeps its entries for the part that made it, but this database lacks it
    return [c for c in cases if (migrate.with_review() or c[0] not in REVIEW_FUNCTIONS) and c[0] not in RETIRED_FUNCTIONS]


def test_a_retired_function_is_gone_from_the_database(world):
    from db.tools.function_guards import RETIRED_FUNCTIONS
    assert RETIRED_FUNCTIONS, 'the contract migrations dropped functions: the set reads them from supabase/migrations'
    assert sorted(RETIRED_FUNCTIONS & set(world['funcs'])) == []


def test_every_id_argument_refuses_a_row_of_another_workspace(world):
    s, wb = world['s'], world['wb']
    refused, controls, problems = 0, 0, []
    for fn, arg, table, column in id_cases():
        assert fn in world['funcs'], f'{fn}: in ID_ARGS but not in the database'
        names, types, can_member = world['funcs'][fn]
        assert arg in names, f'{fn}.{arg}: not an argument any more'
        a_row = (world['rows_a'].get(table) or [None])[0]
        b_row = (world['rows_b'].get(table) or [None])[0]
        assert a_row and a_row.get(column) is not None, f'{table}.{column}: A has no seeded row'
        is_array = types[names.index(arg)].endswith('[]')
        caller = {'token': world['b'].token, 'workspace': wb} if can_member else {'workspace': wb}
        attack = args_for(world, fn, world['rows_b'], wb)
        attack[arg] = [str(a_row[column])] if is_array else str(a_row[column])
        r = rpc(s, fn, attack, **caller)
        if r.status_code >= 400 and REFUSED in r.text:
            refused += 1
        else:
            problems.append(f'{fn}.{arg} with A\'s {table}.{column}: {r.status_code} {r.text[:160]}')
        own = with_own_rows(world, fn, dict(attack))     # an id that must name an existing row: B's real one
        own[arg] = [str(b_row[column])] if is_array else str(b_row[column])
        if not still_there(world, own, fn):
            continue        # an earlier control deleted B's row (a delete function): nothing to compare
        r = rpc(s, fn, own, **caller)
        if REFUSED in r.text:
            problems.append(f'{fn}.{arg} with B\'s own row refused too: {r.text[:160]}')
        else:
            controls += 1
    print(f'\n[row ids] function id arguments checked: {len(id_cases())}; refused with A\'s row: {refused}; '
          f'passed with B\'s own row: {controls}')
    assert not problems, problems


def test_every_guarded_id_argument_is_tested(world):
    """No function takes an unchecked id: every uuid argument of every guarded function is either in
    ID_ARGS / ID_ARGS_ALSO (tested above) or declared not to be a row id, and the generator refuses to
    write the guards otherwise."""
    from db.tools.function_guards import ID_ARGS, NOT_ROW_IDS, PURE, WORKSPACE_API, WORKSPACE_HEADER_ACCOUNT_API
    unchecked = []
    for fn, (names, types, _) in world['every']:
        if fn in PURE or fn in WORKSPACE_API or (fn not in WORKSPACE_HEADER_ACCOUNT_API and not any(n in names for n in ANCHORS + ('p_session',))):
            continue
        if 'p_worker' in names:
            continue        # the job worker's own functions: service role only, never a person's call
        for n, t in zip(names, types):
            anchor = n in ANCHORS or (n == 'p_session' and not any(x in names for x in ANCHORS))
            if t in ('uuid', 'uuid[]') and not anchor \
                    and (fn, n) not in ID_ARGS and (fn, n) not in NOT_ROW_IDS:
                unchecked.append(f'{fn}.{n}')
    assert not unchecked, unchecked


def test_members_cannot_call_the_ledger_functions(world):
    from db.tools.function_guards import server_only_functions
    s, wa = world['s'], world['wa']
    ledger = sorted(server_only_functions())
    problems = []
    for fn in ledger:
        names, types, can_member = world['funcs'][fn]
        if can_member:
            problems.append(f'{fn}: callable by members')
            continue
        r = rpc(s, fn, args_for(world, fn, world['rows_a'], wa), token=world['a'].token, workspace=wa)
        if r.status_code not in (401, 403) or 'permission denied' not in r.text:
            problems.append(f'{fn}: {r.status_code} {r.text[:120]}')
    print(f'\n[ledger] server-only functions: {len(ledger)}; refused to the owner\'s own token: '
          f'{len(ledger) - len(problems)}')
    assert len(ledger) >= 15 and not problems, problems


def test_the_server_is_bound_to_the_workspace_its_request_names(world):
    s, wa, wb = world['s'], world['wa'], world['wb']
    # the backend acting for B cannot name A's workspace in the call
    r = rpc(s, 'change_mission_progress', args_for(world, 'change_mission_progress', world['rows_a'], wa), workspace=wb)
    assert r.status_code >= 400 and 'workspace access denied' in r.text, r.text[:200]
    r = rpc(s, 'reserve_kalmex_session_spend', args_for(world, 'reserve_kalmex_session_spend', world['rows_a'], wa),
            workspace=wb)
    assert r.status_code >= 400 and 'workspace access denied' in r.text, r.text[:200]


def test_the_removed_model_card_route_reaches_nothing(world):
    """S10.29: the old model chooser's cards were the last thing the backend wrote through this ledger for a business.
    The route is gone for an owner and for a member, and no call uses the server's key."""
    from services import supabase_client as db
    s, a, wa = world['s'], world['a'], world['wa']
    card = world['rows_a']['ai_router_cards'][0]['id']
    member = s.sign_up()
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        c.execute("insert into public.workspace_members (workspace_id, user_id, role) values (%s, %s, 'member')",
                  (wa, member.user_id))
    db.reset_service_key_uses()
    for person in (a, member):
        r = s.call('PATCH', f'/ai/router/cards/{card}', person.token, wa, json={'status': 'off'})
        assert r.status_code == 404, r.text
    assert 'ledger:kalmex_ai_router_card_store' not in db.service_key_uses()


def test_a_is_unchanged(world):
    with psycopg.connect(world['s'].stack.dsn()) as c:
        after = world['plan'].checksum(c, world['wa'])
    # every A table is untouched, its old model cards included. The test above
    # adds a member to A itself: with supabase/review/ applied, A's change log records that
    # join, written by the server; nothing in it may come from B
    changed = [t for t in after if after[t] != world['before'][t]
               and t not in ('workspace_team_events', 'kalmex_live_notes')]
    assert not changed, changed
    # A's notes: the only new ones are the team.members notes of the members added to A above, one
    # per member of A at that join's commit (business-wide: no chat), written by the server; nothing else, nothing of B
    with psycopg.connect(world['s'].stack.dsn()) as c:
        members = {r[0] for r in c.execute('select user_id from public.workspace_members where workspace_id = %s',
                                           (world['wa'],)).fetchall()}
        notes = c.execute('select person_id, seq, kind, ref, chat from public.kalmex_live_notes where user_id = %s',
                          (world['wa'],)).fetchall()
    joined = members - world['members_before']
    assert world['notes_before'] <= {(n[0], n[1]) for n in notes}    # no note of A removed
    new = [n for n in notes if (n[0], n[1]) not in world['notes_before']]
    assert all(n[2] == 'team.members' and n[3] in joined and n[4] is None for n in new), new
    got = [(n[0], n[3]) for n in new]
    assert len(got) == len(set(got)), got                            # one note per person per join
    for j in joined:
        to = {person for person, ref in got if ref == j}
        assert world['members_before'] | {j} <= to <= members, (j, to)
    assert world['b'].user_id not in {str(n[0]) for n in notes}, "a note of A names B"
    with psycopg.connect(world['s'].stack.dsn()) as c:
        by_b = c.execute("select count(*) from public.workspace_team_events where user_id = %s and "
                         "(actor_id = %s or subject_id = %s)", (world['wa'], world['b'].user_id, world['b'].user_id)).fetchone()[0]
    assert by_b == 0, f"{by_b} rows of A's change log name B"
