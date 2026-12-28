"""Seed every business table with rows that belong to one workspace (database tests only).

The schema is read from the database itself, so a table added by a later migration is seeded too
(or the seeding test fails and names it). Each row carries the workspace in its tenant column, a
marker string in every text column (so a leak shows up in any response body) and real references
to the same workspace's parent rows. Inserted as the database owner, so row rules do not apply.

    plan = Plan.read(conn)
    rows = plan.seed(conn, workspace_id, marker='A-7f3c...', per_table=1)   # {table: [row, ...]}
    plan.checksum(conn, workspace_id)                                    # {table: md5 of the rows}
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

# tables that hold no business rows (job worker system tables) and the workspace tables themselves
SYSTEM = {'fire_claims', 'loop_heartbeats', 'workspace_access_events',
          # feature flags: service configuration, written only by service admins
          'kalmex_feature_flags', 'kalmex_flag_workspaces', 'kalmex_flag_groups', 'kalmex_flag_group_members',
          'kalmex_flag_changes',
          # the backend's log lines kept in the EU, service role only
          'kalmex_service_logs',
          # the chat trash: service role only, reached through its server functions
          'kalmex_chat_trash', 'kalmex_chat_erase_log',
          # the stored files that wait for removal: their names are read by the server's clean-up only
          'kalmex_chat_blob_cleanup'}
WORKSPACE_TABLES = {'workspaces', 'workspace_members', 'workspace_invites'}
TENANT_COLUMN = {'meta_deletion_requests': 'owner_id'}
# columns that name a person of the workspace (feature 3.1: the author of a chat, a message, a result):
# seeded with the workspace's first owner, so the seeded rows are that person's own
PERSON_COLUMNS = {'author_id'}
# a person's own row in one business (S118: a model on that person's own computer, owner rule 4)
PERSON_TABLE_COLUMNS = {('kalmex_profile_pictures', 'person_id'),
                        ('kalmex_local_models', 'person_id'), ('kalmex_local_model_keys', 'person_id'),
                        # S10 - MODEL-SELECTOR-M2: a chat pick is its author's (the seeded chat's owner)
                        ('kalmex_model_settings', 'person_id'),
                        # S10 - MODEL-SELECTOR-M5: a notice of the mover is its person's (a chat pick's notice)
                        ('kalmex_model_moves', 'person_id'),
                        # the entry of a task in a person's own calendar
                        ('kalmex_task_entries', 'person_id'),
                        # a mail a person put off on the Command deck
                        ('kalmex_deck_later', 'person_id')}

# values a generic generator cannot guess (ranges, formats checked by constraints or triggers)
OVERRIDES = {
    ('kalmex_profile_pictures', 'pixels'): r'\x' + 'ab' * 49152,
    ('kalmex_chat_erase_log', 'counts'): json.dumps({'kalmex_chat_turns': 0}),
    ('product_analytics_events', 'dimension'): 'none',
    ('product_analytics_events', 'amount'): 0,
    ('kalmex_request_reads', 'part'): 'work',
    ('kalmex_calls', 'max_seconds'): 60,
    ('kalmex_spend_sessions', 'seconds'): 60,
    ('kalmex_spend_sessions', 'limit_usd'): 1,
    ('kalmex_work_spend', 'estimate'): 1,
    ('kalmex_work_spend', 'measured'): 0,
    ('kalmex_session_receipts', 'estimate'): 1,
    ('kalmex_session_receipts', 'measured'): 0,
    ('kalmex_work_allowances', 'limit_usd'): 1,
    ('kalmex_session_spend_scopes', 'scope'): 'agent:seed',
    ('kalmex_work_context', 'sequence'): 1,
    ('kalmex_browser_presence', 'client_id'): 'seed-client',
    ('kalmex_session_receipts', 'response_id'): 'seed-response',
    ('meta_deletion_requests', 'status'): 'pending_review',
    ('follower_snapshots', 'captured_on'): date.today(),   # its default needs the time zone database
    ('kalmex_usage_ledger', 'specialist'): 'seed',          # a charge names a specialist or a build
    ('workspace_settings', 'timezone'): 'UTC',
    ('workspace_settings', 'currency'): 'USD',
    ('workspace_settings', 'report_currency'): 'USD',
    ('workspace_settings', 'country'): 'US',
    ('workspace_secrets', 'name'): 'SEED_KEY',
    ('workspace_secrets', 'lookup_hash'): None,
    ('workspace_secrets', 'hint'): 'seed',
    # the model router: job types and model ids have a fixed shape; a job type is unique per
    # business, so each generated row gets its own (a complete row aimed at A must not collide with A's)
    ('ai_model_choices', 'job_type'): lambda n: 'seed_' + 'abcdefghijklmnopqrstuvwxyz'[n % 26],
    # the fact store: a subject is a lowercase dotted key, one value in force per subject
    ('kalmex_stated_facts', 'subject'): lambda n: f'seed.fact_{n}',
    ('ai_model_choices', 'model'): 'claude-haiku-5-5',
    # the one model setting: a seeded row is a chat pick (it names its chat and its person, the
    # shape check of the table), one per kind of work so two rows of one chat never share the unique key
    ('kalmex_model_settings', 'level'): 'chat',
    ('kalmex_model_settings', 'kind'): lambda n: ('conversation', 'jobs', 'search', 'pictures', 'speech', 'listening',
                                                  'voice', 'images', 'video')[n % 9],
    ('kalmex_model_settings', 'model'): 'claude-haiku-5-5',
    ('kalmex_model_allowance', 'kind'): lambda n: ('conversation', 'jobs', 'search', 'pictures', 'speech', 'listening',
                                                   'voice', 'images', 'video')[n % 9],
    ('kalmex_model_allowance', 'mode'): 'any',
    # the mover's notices: a seeded row is a chat pick's notice (it names its chat and its
    # person, the shape check of the table) on a retired model of a provider
    ('kalmex_model_moves', 'level'): 'chat',
    ('kalmex_model_moves', 'kind'): 'conversation',
    ('kalmex_model_moves', 'model'): 'claude-opus-4-6',
    ('kalmex_model_moves', 'provider'): 'anthropic',
    ('ai_model_choices', 'effort'): 'low',
    ('ai_model_choices', 'moved_from'): 'claude-sonnet-5-5',
    ('ai_request_log', 'error_kind'): 'timeout',
    ('ai_provider_models', 'model'): 'claude-haiku-5-5',
    ('ai_request_log', 'job_type'): 'writing',
    ('ai_request_log', 'model'): 'claude-haiku-5-5',
    # feature 5.1: a provider key is a short lowercase word
    ('kalmex_connections', 'provider'): 'google',
    ('kalmex_connection_attempts', 'provider'): 'google',
    # an entry id is of Google's own alphabet, and a person has one entry for each task
    ('kalmex_task_entries', 'event_id'): lambda n: f'seed{n}',
    ('kalmex_task_entries', 'asked'): 'add',
    # feature 4.1: an action kind is lower-case words joined by dots
    ('kalmex_chat_approvals', 'kind'): 'seed.action',
    ('kalmex_chat_approvals', 'status'): 'approved',          # a waiting one needs open work of its own chat
    # the smart router (feature 2.6, S10b): ids, models and options have a fixed shape; a card id is unique per
    # business, so each generated row gets its own
    ('ai_router_cards', 'card_id'): lambda n: 'seed-card-' + 'abcdefghijklmnopqrstuvwxyz'[n % 26],
    ('ai_router_cards', 'provider'): 'local',
    ('ai_router_cards', 'model'): 'seed-model',
    ('ai_router_cards', 'base_url'): 'http://127.0.0.1:9/v1',
    ('ai_router_cards', 'key_name'): '',
    ('ai_router_decisions', 'job_type'): 'writing',
    ('ai_router_decisions', 'kind'): 'writing',
    ('ai_router_decisions', 'option_id'): 'claude-haiku-5-5@low',
    ('ai_router_decisions', 'provider'): 'anthropic',
    ('ai_router_decisions', 'model'): 'claude-haiku-5-5',
    ('ai_router_decisions', 'effort'): 'low',
    ('ai_router_outcomes', 'kind'): 'writing',
    ('ai_router_outcomes', 'option_id'): 'claude-haiku-5-5@low',
    # the request record: a request starts without an ack; a chat's requests, events, a work item's steps and
    # plan versions are numbered 1, 2, 3 without a gap; reason codes are lower-case words; the seeded answer is the
    # work's (it names the seeded work item)
    ('kalmex_requests', 'ack'): None,
    ('kalmex_requests', 'seq'): lambda n: n + 1,
    ('kalmex_request_events', 'seq'): lambda n: n + 1,
    ('kalmex_work_items', 'reason_code'): None,
    ('kalmex_work_steps', 'reason_code'): None,
    ('kalmex_work_steps', 'n'): lambda n: n + 1,
    ('kalmex_request_answers', 'written_by'): 'work',
    ('kalmex_request_answers', 'kind'): 'result',
    ('kalmex_work_plans', 'version'): lambda n: n + 1,
    # B4: a work item starts queued with nothing spent or reserved; the seeded items are quick work (a long item's
    # steps exist only with its approved plan, DESIGN 3)
    ('kalmex_work_items', 'kind'): 'quick',
    ('kalmex_work_items', 'spent_usd'): 0,
    ('kalmex_work_items', 'reserved_usd'): 0,
    ('kalmex_work_items', 'waiting_for'): None,
    ('kalmex_work_items', 'pause_requested_at'): None,
    ('kalmex_work_plans', 'rule'): None,
    ('kalmex_work_plans', 'decided_by'): None,
    ('kalmex_work_plans', 'decided_at'): None,
    ('kalmex_work_plans', 'approved_usd'): None,
    ('kalmex_work_plans', 'expires_at'): None,
    # S18 - FIGURES-F1-OPTB-FIX3C: a correction names an event of a corrected type, for the one reason there is
    ('kalmex_request_event_corrections', 'event_type'): 'work.created',
    ('kalmex_request_event_corrections', 'event_seq'): lambda n: n + 1,
    ('kalmex_request_event_corrections', 'reason'): 'historical_figure_text',
}


# Tables whose rows live in states, and the state column: the seed writes one more row in every other state its
# CHECK allows (read from the database, so a state added later gets its row too). A row rule loosened only for
# rows in one state ("... or status <> 'connected'") is then caught like any other (S23 follow-up, VERIFY.md
# V4: every suite read other businesses' connections only while they were connected).
STATES = {'kalmex_connections': 'status'}
# columns numbered without a gap within a parent column (the bulk seed numbers them per parent)
GAPLESS = {('kalmex_request_events', 'seq'): 'conversation_id'}


def override(key, n: int):
    """The value of OVERRIDES for a column; a callable value is given the row's number."""
    value = OVERRIDES[key]
    return value(n) if callable(value) else value


@dataclass
class Column:
    name: str
    type: str
    notnull: bool
    has_default: bool
    generated: bool
    dims: int | None = None


@dataclass
class Table:
    name: str
    tenant: str
    columns: list[Column]
    pk: list[str]
    fks: list[tuple[list[str], str, list[str]]] = field(default_factory=list)   # (cols, ref table, ref cols)
    choices: dict = field(default_factory=dict)      # column -> allowed values from CHECK (... = ANY (...))


class Plan:
    def __init__(self, tables: dict[str, Table]):
        self.tables = tables

    # ------------------------------------------------------------------ reading the schema
    @classmethod
    def read(cls, conn) -> 'Plan':
        names = [r[0] for r in conn.execute(
            "select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace "
            "where n.nspname = 'public' and c.relkind = 'r' order by 1").fetchall()]
        tables = {}
        for t in names:
            if t in SYSTEM or t in WORKSPACE_TABLES:
                continue
            cols = []
            for name, typ, notnull, has_default, generated, typmod in conn.execute(
                    "select a.attname, format_type(a.atttypid, null), a.attnotnull, a.atthasdef, "
                    "a.attgenerated <> '' or a.attidentity <> '', a.atttypmod "
                    "from pg_attribute a where a.attrelid = %s::regclass and a.attnum > 0 "
                    "and not a.attisdropped order by a.attnum", (f'public.{t}',)).fetchall():
                cols.append(Column(name, typ, notnull, has_default, generated,
                                   typmod if typ == 'vector' and typmod > 0 else None))
            tenant = TENANT_COLUMN.get(t, 'user_id')
            pk = [r[0] for r in conn.execute(
                "select a.attname from pg_index i join pg_attribute a on a.attrelid = i.indrelid "
                "and a.attnum = any(i.indkey) where i.indrelid = %s::regclass and i.indisprimary",
                (f'public.{t}',)).fetchall()]
            fks = []
            for cols_, ref, refcols in conn.execute(
                    "select (select array_agg(a.attname order by k.n) from unnest(c.conkey) with ordinality k(attnum, n) "
                    "        join pg_attribute a on a.attrelid = c.conrelid and a.attnum = k.attnum), "
                    "  c.confrelid::regclass::text, "
                    "  (select array_agg(a.attname order by k.n) from unnest(c.confkey) with ordinality k(attnum, n) "
                    "        join pg_attribute a on a.attrelid = c.confrelid and a.attnum = k.attnum) "
                    "from pg_constraint c where c.conrelid = %s::regclass and c.contype = 'f'",
                    (f'public.{t}',)).fetchall():
                fks.append((list(cols_), ref.replace('public.', ''), list(refcols)))
            if not any(c.name == tenant for c in cols):
                # Account rows are seeded by the personal isolation fixtures. They have no workspace key.
                if pk == ['person_id'] and (['person_id'], 'auth.users', ['id']) in fks:
                    continue
                raise AssertionError(f'table {t} has no tenant column {tenant}')
            choices = {}
            for (definition,) in conn.execute(
                    "select pg_get_constraintdef(oid) from pg_constraint where conrelid = %s::regclass "
                    "and contype = 'c'", (f'public.{t}',)).fetchall():
                m = re.match(r"CHECK \(\((\w+) = ANY \(ARRAY\[(.+)\]\)\)\)", definition)
                if m:
                    choices[m.group(1)] = re.findall(r"'([^']*)'::", m.group(2))
            tables[t] = Table(t, tenant, cols, pk, fks, choices)
        return cls(tables)

    def order(self) -> list[str]:
        """Parents before children (by foreign keys between business tables)."""
        done, out = set(), []

        def visit(t, path=()):
            if t in done or t not in self.tables:
                return
            for _, ref, _ in self.tables[t].fks:
                if ref != t and ref not in path:
                    visit(ref, path + (t,))
            done.add(t)
            out.append(t)
        for t in sorted(self.tables):
            visit(t)
        return out

    # ------------------------------------------------------------------ generating rows
    def _value(self, table: Table, col: Column, workspace: str, marker: str, n: int):
        key = (table.name, col.name)
        if key in OVERRIDES:
            return override(key, n)
        if col.name in table.choices:
            return table.choices[col.name][0]
        typ = col.type
        if typ == 'uuid':
            return str(uuid.uuid4())
        if typ in ('text', 'character varying', 'character', 'citext'):
            return f'{marker} {table.name}.{col.name} {n}'
        if typ in ('integer', 'bigint', 'smallint', 'numeric', 'real', 'double precision'):
            return 1
        if typ == 'boolean':
            return False
        if typ in ('jsonb', 'json'):
            return json.dumps({'seed': marker})
        if typ.startswith('timestamp'):
            return datetime.now(timezone.utc)
        if typ == 'date':
            return date.today()
        if typ.endswith('[]'):
            return []
        if typ == 'inet':
            return '127.0.0.1'
        if typ == 'vector':
            return '[' + ','.join(['0.01'] * (col.dims or 3)) + ']'
        if typ == 'interval':
            return '1 hour'
        return None

    def row(self, table: Table, workspace: str, marker: str, n: int, parents: dict, person: str | None = None) -> dict:
        row: dict = {}
        fk_cols = {}
        for cols, ref, refcols in table.fks:
            if ref == 'workspaces':
                continue
            parent = (parents.get(ref) or [None])[0]
            if parent is None:
                continue
            for c, rc in zip(cols, refcols):
                fk_cols[c] = parent.get(rc)
        for col in table.columns:
            if col.generated:
                continue
            if col.name == table.tenant:
                row[col.name] = workspace
            elif (col.name in PERSON_COLUMNS or (table.name.startswith('product_analytics_') and col.name == 'person_id')
                  or (table.name, col.name) in PERSON_TABLE_COLUMNS):
                row[col.name] = person
            elif col.name in fk_cols:
                row[col.name] = fk_cols[col.name]
            elif any(col.name in cols for cols, ref, _ in table.fks if ref != 'workspaces'):
                if col.notnull:
                    raise AssertionError(f'{table.name}.{col.name}: required reference without a parent row')
            elif (table.name, col.name) in OVERRIDES and not col.has_default:
                if OVERRIDES[(table.name, col.name)] is not None:
                    row[col.name] = override((table.name, col.name), n)      # a value a constraint checks
            elif col.notnull and not col.has_default:
                row[col.name] = self._value(table, col, workspace, marker, n)
            elif not col.notnull and col.type in ('text', 'character varying') and col.name not in table.choices:
                row[col.name] = f'{marker} {table.name}.{col.name} {n}'      # every text column carries the marker
            elif col.name in ('id',) and col.type == 'uuid' and not col.has_default:
                row[col.name] = str(uuid.uuid4())
            elif (table.name, col.name) in OVERRIDES:
                row[col.name] = override((table.name, col.name), n)
        return row

    @staticmethod
    def owner(conn, workspace: str) -> str | None:
        got = conn.execute("select user_id from public.workspace_members where workspace_id = %s and role = 'owner' "
                           "order by created_at, user_id limit 1", (workspace,)).fetchone()
        return str(got[0]) if got else None

    def seed(self, conn, workspace: str, marker: str, per_table: int = 1) -> dict[str, list[dict]]:
        from psycopg.types.json import Jsonb  # noqa: F401  (json strings are cast by the column type)
        out: dict[str, list[dict]] = {}
        person = self.owner(conn, workspace)
        for t in self.order():
            table = self.tables[t]
            out[t] = []
            states = []
            if t in STATES and STATES[t] in table.choices:
                states = table.choices[STATES[t]][1:]           # the first is the generated rows' own
            for n in range(per_table + len(states)):
                row = self.row(table, workspace, marker, n, out, person)
                if n >= per_table:
                    row[STATES[t]] = states[n - per_table]
                cols = list(row)
                sql = (f'insert into public.{t} ({", ".join(cols)}) values ({", ".join(["%s"] * len(cols))}) '
                       f'returning to_jsonb({t}.*)')
                try:
                    with conn.transaction():
                        got = conn.execute(sql, [row[c] for c in cols]).fetchone()[0]
                except Exception as exc:
                    raise AssertionError(f'seeding {t} failed: {exc}') from exc
                out[t].append(got)
        return out

    def unique_columns(self, conn, t: str) -> list[set[str]]:
        """The column sets of the table's primary key and unique indexes (without the tenant column)."""
        tenant = self.tables[t].tenant
        out = []
        for (cols,) in conn.execute(
                "select array(select a.attname from unnest(i.indkey) k join pg_attribute a "
                "on a.attrelid = i.indrelid and a.attnum = k) from pg_index i "
                "where i.indrelid = %s::regclass and i.indisunique", (f'public.{t}',)).fetchall():
            out.append({c for c in cols if c != tenant})
        return out

    def seed_bulk(self, conn, workspace: str, marker: str, tables: list[str], count: int) -> dict[str, int]:
        """Many rows per table (speed test, list audit): one generate_series statement per table.

        Every row gets its own value in each column of a primary key or unique index: a fresh uuid, the
        row number, a date or time further back, or (for a reference) the next parent row of the same
        workspace. A table whose unique key allows fewer rows (one row per workspace, or per parent)
        gets that many. Returns the rows written per table."""
        written = {}
        for t in [x for x in self.order() if x in tables]:
            table = self.tables[t]
            uniques = self.unique_columns(conn, t)
            unique_cols = set().union(*uniques) if uniques else set()
            limit = count
            if t == 'product_analytics_consent' or any(t == pt for pt, _ in PERSON_TABLE_COLUMNS):
                limit = 1  # one real person in this workspace fixture (a person's own row: one per person)
            # what every row of this seed holds the same: a fixed choice and the workspace's one real person
            same = set(table.choices) | PERSON_COLUMNS
            if t == 'kalmex_request_reads':
                # The request varies. Its part is a fixed enum even though
                # the check now also accepts a per-step correction id.
                same.add('part')
            if any(u <= same for u in uniques):
                limit = 1                        # one row per workspace (the key is the workspace and nothing that varies)
            parents, joins, fk_cols = {}, [], {}
            for i, (cols_, ref, refcols) in enumerate(table.fks):
                if ref not in self.tables or ref == t:
                    continue
                pairs = [(c, rc) for c, rc in zip(cols_, refcols) if c != table.tenant]
                if not pairs:
                    continue
                n = conn.execute(f'select count(*) from public.{ref} p where p.{self.tables[ref].tenant} = %s',
                                 (workspace,)).fetchone()[0]
                if not n:
                    continue
                if any(c in unique_cols for c, _ in pairs):
                    limit = min(limit, n)        # one parent per row
                alias = f'p{i}'
                select = ', '.join(f'p.{rc}' for _, rc in pairs)
                shared = [(c, rc) for c, rc in pairs if c in fk_cols]
                # two references that share a column (a step's work item and its request): the later parent is the
                # one the earlier already names, so the row is consistent under both
                on = (' and '.join(f'{alias}.{rc} = {fk_cols[c]}' for c, rc in shared) if shared
                      else f'{alias}.rn = mod(g - 1, {int(n)}) + 1')
                joins.append(f'join (select {select}, row_number() over (order by p.ctid) rn from public.{ref} p '
                             f'where p.{self.tables[ref].tenant} = %s) {alias} on {on}')
                parents[ref] = workspace
                for c, rc in pairs:
                    fk_cols[c] = f'{alias}.{rc}'
            first_parents = {}
            for ref in parents:
                got = conn.execute(f'select to_jsonb(p.*) from public.{ref} p where p.{self.tables[ref].tenant} = %s '
                                   f'limit 1', (workspace,)).fetchone()
                if got:
                    first_parents[ref] = [got[0]]
            row = self.row(table, workspace, marker, 0, first_parents, self.owner(conn, workspace))
            types = {c.name: c.type for c in table.columns}
            id_col = next((c for c in table.columns if c.name == 'id'), None)
            cols = [c for c in row if not (c == 'id' and id_col and id_col.has_default)]
            exprs, params = [], []
            gapless_order = ''
            for c in cols:
                v = row[c]
                typ = types.get(c, '')
                if (t == 'product_analytics_consent' and c == 'person_id') or (t, c) in PERSON_TABLE_COLUMNS:
                    exprs.append('%s')
                    params.append(v)
                    continue
                if c in fk_cols:
                    exprs.append(fk_cols[c])
                    continue
                if c == 'id' and typ == 'uuid':
                    exprs.append('gen_random_uuid()')
                    continue
                if (t, c) in GAPLESS and GAPLESS[(t, c)] in fk_cols:
                    # numbered 1, 2, 3 within its parent with no gap (the event log of B3: a trigger refuses a gap)
                    part = fk_cols[GAPLESS[(t, c)]]
                    exprs.append(f'(select coalesce(max(x.{c}), 0) from public.{t} x where x.{GAPLESS[(t, c)]} = {part})'
                                 f' + row_number() over (partition by {part} order by g)')
                    gapless_order = f' order by {part}, g'
                    continue
                if c in unique_cols and c not in same:
                    if typ == 'uuid':
                        exprs.append('gen_random_uuid()')
                        continue
                    if typ in ('integer', 'bigint', 'smallint', 'numeric'):
                        exprs.append('g')
                        continue
                    if typ == 'date':
                        exprs.append('(current_date - g)')
                        continue
                    if typ.startswith('timestamp'):
                        exprs.append("(now() - make_interval(secs => g))")
                        continue
                    if typ in ('text', 'character varying', 'citext'):
                        # an overridden value is shaped for a constraint: keep it one word
                        exprs.append("(%s || '_' || g)" if (t, c) in OVERRIDES else "(%s || ' ' || g)")
                        params.append(str(v if v is not None else marker))
                        continue
                if isinstance(v, str) and v.startswith(marker):
                    exprs.append("%s || ' ' || g")
                else:
                    exprs.append('%s')
                params.append(v)
            join_params = [workspace] * len(joins)
            # in parts of at most 1,000 rows, each its own transaction: a work item takes its chat's advisory lock as
            # it is numbered, and 10,000 chats' locks in one transaction overflow the lock table
            done_all = 0
            for start in range(1, int(limit) + 1, 1000):
                end = min(int(limit), start + 999)
                sql = (f'insert into public.{t} ({", ".join(cols)}) select {", ".join(exprs)} '
                       f'from generate_series({start}, {end}) g ' + ' '.join(joins) + gapless_order)
                with conn.transaction():
                    done = conn.execute(sql, params + join_params).rowcount
                done_all += int(done if done is not None and done >= 0 else end - start + 1)
            written[t] = done_all
        return written

    # ------------------------------------------------------------------ fingerprints
    def checksum(self, conn, workspace: str) -> dict[str, str]:
        out = {}
        for t, table in self.tables.items():
            out[t] = conn.execute(
                f"select coalesce(md5(string_agg(x::text, '|' order by x::text)), 'empty') "
                f"from public.{t} x where x.{table.tenant} = %s", (workspace,)).fetchone()[0]
        return out

    def counts(self, conn, workspace: str) -> dict[str, int]:
        return {t: conn.execute(f'select count(*) from public.{t} where {tb.tenant} = %s',
                                (workspace,)).fetchone()[0] for t, tb in self.tables.items()}
