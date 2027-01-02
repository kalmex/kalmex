-- The first Kalmex planned a larger piece of work in steps, had the plan approved and let an engine run them. The answer loop took its place before the
-- first public release: nothing starts such work any more. Its tables, its functions, its words in a chat's messages and what the chat's own functions
-- still did for it leave here. With it goes the record of a background job's single outside action (kalmex_job_actions), which nothing writes either.
--
-- kalmex:contract v0.1.0 and v0.1.1 still name a few things that leave here: their worker hands older work on, and their reads of the action log and its
-- receipts name the piece of work a row belonged to. So they do not run on this database: the program and the database are upgraded together, as
-- `kalmex upgrade` does, and the way back is the backup taken before.
-- kalmex:reviewed The functions below are the ones in use, without the steps for planned work. With no row in the tables that leave, each of those steps
-- did nothing, so every answer stays the same. Three lose arguments that only named a piece of work.
--
-- Nothing a person wrote is thrown away: when one of these tables holds a row, or older work is still open, the file stops before it changes anything and
-- says where.

do $$
declare
    place text;
    held boolean;
begin
    foreach place in array array[
        'public.kalmex_job_actions', 'public.kalmex_work_items', 'public.kalmex_work_plans', 'public.kalmex_work_settings',
        'public.kalmex_work_steps', 'kalmex_private.leases', 'kalmex_private.work_actions', 'kalmex_private.work_calls',
        'kalmex_private.work_item_numbers', 'kalmex_private.work_reservations', 'kalmex_private.work_secrets'
    ] loop
        execute 'select exists (select from ' || place || ')' into held;
        if held then
            raise exception 'the table % still holds rows: nothing was changed', place
                using hint = 'Save these rows elsewhere and empty the table, then start the upgrade again.';
        end if;
    end loop;
    if exists (select from public.kalmex_jobs where kind = 'work_item') then
        raise exception 'older work is still in the list of jobs: nothing was changed'
            using hint = 'End it (kalmex_jobs of the kind work_item), then start the upgrade again.';
    end if;
    select x.name into place from (
        select 'public.kalmex_requests' name where exists (select from public.kalmex_requests
            where state in ('working', 'done', 'stopped') or outcome in ('control', 'delegate') or ack is not null or origin = 'form' or live_part = 'ack')
        union all select 'public.kalmex_request_answers' where exists (select from public.kalmex_request_answers
            where written_by <> 'conversation' or kind not in ('answer', 'ask', 'cannot') or control is not null)
        union all select 'public.kalmex_request_events' where exists (select from public.kalmex_request_events
            where type in ('ack.committed', 'work.created', 'work.planned', 'work.step', 'work.state', 'plan.proposed', 'plan.decided'))) x limit 1;
    if place is not null then
        raise exception 'a chat with planned work is still in the table %: nothing was changed', place
            using hint = 'Save that chat elsewhere and delete it, then start the upgrade again.';
    end if;
end $$;

-- ------------------------------------------------------------------ how long a writer holds its message: with the other numbers of the conversation

alter table kalmex_private.front_settings add column lease_seconds integer not null default 30
    constraint front_settings_lease_seconds_check check (lease_seconds >= 5 and lease_seconds <= 600);
update kalmex_private.front_settings s set lease_seconds = f.lease_seconds from kalmex_private.work_estimate_floor f;
alter table kalmex_private.front_settings alter column lease_seconds drop default;

-- ------------------------------------------------------------------ the functions in use, without their steps for planned work

CREATE OR REPLACE FUNCTION kalmex_private.kalmex_front_beat(p_user uuid, p_request uuid, p_lease uuid, p_end boolean DEFAULT false)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  s kalmex_private.front_settings;
  v_chat uuid;
  v_state text;
  v_until timestamptz;
begin
  if p_lease is null then
    raise exception 'A beat names its lease' using errcode = '22023';
  end if;
  select q.conversation_id, q.state into v_chat, v_state from public.kalmex_requests q
  where q.id = p_request and q.user_id = p_user;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', v_chat);
  if coalesce(p_end, false) then
    update kalmex_private.front_leases set until = clock_timestamp() - interval '1 second'
    where request_id = p_request and user_id = p_user and token = p_lease;
    return jsonb_build_object('released', found);
  end if;
  select * into s from kalmex_private.front_settings;
  update public.kalmex_requests q set writer_at = now()
  where q.id = p_request and q.user_id = p_user and q.state = 'received'
    and exists (select 1 from kalmex_private.front_leases x where x.request_id = p_request and x.token = p_lease);
  update kalmex_private.front_leases set beat_at = clock_timestamp(),
    until = clock_timestamp() + make_interval(secs => s.lease_seconds)
  where request_id = p_request and user_id = p_user and token = p_lease
  returning until into v_until;
  if not found then
    raise exception 'Another writer holds this request' using errcode = '55000', hint = 'lease';
  end if;
  return jsonb_build_object('until', v_until, 'state', v_state);
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.kalmex_front_begin(p_user uuid, p_conversation uuid, p_request uuid, p_message text, p_origin text, p_origin_ref uuid, p_call jsonb, p_holder text DEFAULT NULL::text, p_person uuid DEFAULT NULL::uuid, p_default_cap numeric DEFAULT NULL::numeric)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  r public.kalmex_requests;
  l kalmex_private.front_leases;
  s kalmex_private.front_settings;
  v_origin text := coalesce(nullif(p_origin, ''), 'person');
  v_holder text := left(coalesce(p_holder, ''), 200);
  v_call jsonb := case when p_call = '{}'::jsonb then null else p_call end;   -- an empty call is no call
  v_call_id uuid;
  v_begun jsonb;
  v_got jsonb;
  v_writer text;
  v_token uuid;
  v_gen integer;
  v_reserved boolean;
  v_reserved_usd numeric;
  v_refusal text;
  v_amount numeric;
begin
  if not kalmex_private.trusted_caller() then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  if p_request is null or p_conversation is null then
    raise exception 'A request needs its id and its chat' using errcode = '22023';
  end if;
  if p_default_cap is null or p_default_cap = 'NaN'::numeric or p_default_cap = 'Infinity'::numeric
     or not (p_default_cap > 0) or p_default_cap > 100000 then
    raise exception 'The server names its default month cap: a positive, finite amount' using errcode = '22023';
  end if;
  select * into s from kalmex_private.front_settings;
  if v_call is not null then
    if jsonb_typeof(v_call) <> 'object'
       or exists (select 1 from jsonb_object_keys(v_call) k where k not in ('call_id', 'usd', 'model'))
       or coalesce(v_call ->> 'call_id', '') !~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
       or coalesce(jsonb_typeof(v_call -> 'usd'), '') <> 'number' or not ((v_call ->> 'usd')::numeric > 0)
       or not (coalesce(v_call ->> 'model', '') = any (s.models)) then
      raise exception 'A call names its id, its amount and a model of the routing data, nothing else'
        using errcode = '22023';
    end if;
    v_call_id := (v_call ->> 'call_id')::uuid;
  end if;
  -- a request that exists already (a replay) is locked with its front lease before the chat's lock, and the origin
  -- request is key-shared there; holding the chat's lock this trip waits for no request row again (a row that appeared
  -- since is locked without waiting: 55P03, the role tries again)
  perform 1 from public.kalmex_requests q where q.id = p_request for no key update;
  perform 1 from kalmex_private.front_leases x where x.request_id = p_request for update;
  perform 1 from public.kalmex_requests q where q.id = p_origin_ref and q.user_id = p_user for key share;
  perform pg_advisory_xact_lock(hashtextextended(p_conversation::text, 0));
  -- the person the server names writes this chat and belongs to the business
  if p_person is null
     or not exists (select 1 from public.kalmex_chat_sessions x where x.id = p_conversation and x.user_id = p_user
                      and x.author_id = p_person)
     or not exists (select 1 from public.workspace_members m where m.workspace_id = p_user and m.user_id = p_person) then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  -- a call id that names a ledger row already is only this trip's own replay
  if v_call_id is not null and exists (select 1 from public.kalmex_usage_ledger u where u.id = v_call_id
       and (u.user_id <> p_user or u.build <> 'turn:' || p_request::text or u.status <> 'reserved')) then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  select * into r from public.kalmex_requests q where q.id = p_request for no key update nowait;
  if found then
    if r.user_id <> p_user or r.conversation_id <> p_conversation or r.message <> p_message or r.origin <> v_origin then
      raise exception 'Message identity conflict' using errcode = '23505';
    end if;
    v_begun := jsonb_build_object('replay', true);
  else
    if p_origin_ref is not null and not exists (select 1 from public.kalmex_requests q
        where q.id = p_origin_ref and q.user_id = p_user and q.conversation_id = p_conversation) then
      raise exception 'not found in this business' using errcode = '42501';
    end if;
    v_begun := kalmex_private.kalmex_request_begin(p_user, p_conversation, p_request, p_message, v_origin,
                                                   p_origin_ref) || jsonb_build_object('replay', false);
    select * into r from public.kalmex_requests q where q.id = p_request for no key update nowait;
  end if;
  if r.state = 'received' then
    if v_holder <> '' and exists (select 1 from kalmex_private.front_released x
                                  where x.request_id = r.id and x.holder = v_holder) then
      v_writer := 'released';
    else
      select * into l from kalmex_private.front_leases x where x.request_id = r.id for update nowait;
      if found and l.until > clock_timestamp() then
        if v_holder <> '' and l.holder = v_holder then
          v_writer := 'yours';                     -- the same trip again (its answer was lost): the same lease
          v_token := l.token;
          v_gen := l.generation;
        else
          v_writer := 'alive';
        end if;
      else
        insert into kalmex_private.front_leases (request_id, user_id, token, generation, holder, beat_at, until)
        values (r.id, p_user, gen_random_uuid(), coalesce(l.generation, 0) + 1, v_holder, clock_timestamp(),
                clock_timestamp() + make_interval(secs => s.lease_seconds))
        on conflict (request_id) do update set token = excluded.token, generation = excluded.generation,
          holder = excluded.holder, beat_at = excluded.beat_at, until = excluded.until
        returning token, generation into v_token, v_gen;
        update public.kalmex_requests set writer_at = now() where id = r.id;
        v_writer := 'yours';
      end if;
    end if;
  end if;
  if v_writer = 'yours' and v_call is not null then
    v_amount := least((v_call ->> 'usd')::numeric, s.trip_ceiling_usd);
    v_got := kalmex_private.usage_reserve_own(p_user, v_call_id, 'anthropic', v_call ->> 'model', 'conversation',
      'conversation', 'turn:' || r.id::text, true, v_amount, v_amount, p_default_cap, 600, 1);
    v_reserved := coalesce(v_got ->> 'outcome', '') in ('reserved', 'replay');
    v_refusal := case when v_got ->> 'outcome' = 'paused' then 'month_budget' end;
    if not v_reserved and v_refusal is null then
      raise exception 'The reservation was not confirmed' using errcode = '55000', hint = 'reservation';
    end if;
    if v_reserved then                             -- what the ledger row holds: the role tops up from this
      select u.estimate_usd into v_reserved_usd from public.kalmex_usage_ledger u where u.id = v_call_id;
    end if;
  end if;
  return jsonb_build_object('request_id', r.id, 'seq', r.seq, 'event_seq', v_begun -> 'event_seq', 'state', r.state,
    'replay', coalesce((v_begun ->> 'replay')::boolean, false), 'writer', v_writer, 'lease', v_token,
    'generation', v_gen, 'reserved', v_reserved, 'reserved_usd', v_reserved_usd, 'refusal', v_refusal,
    'received', (select count(*) from public.kalmex_requests q where q.user_id = p_user
                   and q.conversation_id = p_conversation and q.state = 'received' and q.id <> r.id));
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.request_for_front(p_user uuid, p_request uuid, p_lease uuid)
 RETURNS kalmex_requests
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  r public.kalmex_requests;
  l kalmex_private.front_leases;
  s kalmex_private.front_settings;
begin
  if p_lease is null then
    raise exception 'A leased call names its lease' using errcode = '22023';
  end if;
  -- the request, its front lease, then the chat's lock; holding the chat's lock, a leased writer waits for no request
  -- row again
  select * into r from public.kalmex_requests q where q.id = p_request and q.user_id = p_user for no key update;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  -- the lease is checked in every state: a lapsed or foreign token writes nothing, a
  -- request that is no longer received included
  select * into l from kalmex_private.front_leases x where x.request_id = r.id for update;
  if not found then
    raise exception 'This writer holds no lease of this request' using errcode = '55000', hint = 'lease';
  end if;
  if l.token <> p_lease then
    raise exception 'Another writer holds this request' using errcode = '55000', hint = 'lease';
  end if;
  perform pg_advisory_xact_lock(hashtextextended(r.conversation_id::text, 0));
  if r.state <> 'received' then
    return r;
  end if;
  select * into s from kalmex_private.front_settings;
  update kalmex_private.front_leases set beat_at = clock_timestamp(),
    until = clock_timestamp() + make_interval(secs => s.lease_seconds)
  where request_id = r.id;
  perform set_config('kalmex.front_writer', r.id::text, true);
  return r;
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.request_for_write(p_user uuid, p_request uuid)
 RETURNS kalmex_requests
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  r public.kalmex_requests;
begin
  select * into r from public.kalmex_requests q where q.id = p_request and q.user_id = p_user for no key update;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  return r;
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.request_keep_rules()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
begin
  if tg_op = 'INSERT' then
    if new.removed_at is not null then
      raise exception 'a new request has no removal' using errcode = '42501';
    end if;
    if new.state <> 'received' or new.outcome is not null then
      raise exception 'a request starts received, without outcome' using errcode = '23514';
    end if;
    return new;
  end if;
  if new.id <> old.id or new.conversation_id <> old.conversation_id or new.author_id <> old.author_id
     or new.seq <> old.seq or new.origin <> old.origin or new.origin_ref is distinct from old.origin_ref
     or new.created_at <> old.created_at then
    raise exception 'a request''s identity cannot change' using errcode = '42501';
  end if;
  if new.message is distinct from old.message or new.removed_at is distinct from old.removed_at then
    if old.removed_at is not null or new.removed_at is null or new.message <> '-'
       or not exists (select 1 from kalmex_private.forget_removals m
         where m.request_id = old.id and m.user_id = old.user_id and m.transaction_id = pg_current_xact_id())
       or (to_jsonb(new) - 'message' - 'removed_at') is distinct from
          (to_jsonb(old) - 'message' - 'removed_at') then
      raise exception 'a request''s identity cannot change' using errcode = '42501';
    end if;
  end if;
  if new.state <> old.state and not (
       old.state = 'received' and new.state in ('answered', 'failed')) then
    raise exception 'a request cannot move from % to %', old.state, new.state using errcode = '23514';
  end if;
  if new.state = 'answered' and new.state <> old.state
     and not exists (select 1 from public.kalmex_request_answers a where a.request_id = new.id) then
    raise exception 'a request is % only with its answer', new.state using errcode = '23514';
  end if;
  if old.outcome is not null and new.outcome is distinct from old.outcome then
    raise exception 'a request''s outcome is written once' using errcode = '23514';
  end if;
  if old.basis is not null and new.basis is distinct from old.basis then
    raise exception 'a request''s basis is written once' using errcode = '23514';
  end if;
  if not (new.routing @> old.routing) then
    raise exception 'a request''s routing is written once; it may only gain a part' using errcode = '23514';
  end if;
  return new;
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.request_writer_gone(p_request uuid)
 RETURNS boolean
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $$
  select x.state = 'received' and greatest(x.live_at, x.writer_at) < now() - interval '45 seconds'
  from public.kalmex_requests x where x.id = p_request
$$;

CREATE OR REPLACE FUNCTION kalmex_private.kalmex_request_outcome_v4(p_user uuid, p_request uuid, p_outcome jsonb, p_lease uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  r public.kalmex_requests;
  v_outcome text := p_outcome ->> 'outcome';
  v_answer jsonb;
  v_owned text[] := array['work', 'conversation', 'chosen', 'dropped'];
begin
  if p_outcome is null or jsonb_typeof(p_outcome) <> 'object' then
    raise exception 'An outcome is an object' using errcode = '22023';
  end if;
  select * into r from public.kalmex_requests q where q.id = p_request and q.user_id = p_user;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  -- the per-person check, first: before anything else of the chat is read or locked
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  if r.outcome is null and r.routing ?| v_owned then
    raise exception 'This request''s routing was written by someone other than its writer' using errcode = '55000',
      hint = 'routing';
  end if;
  if v_outcome is null or v_outcome not in ('answer', 'ask', 'cannot') then
    raise exception 'An outcome is answer, ask or cannot' using errcode = '22023';
  end if;
  r := kalmex_private.request_for_front(p_user, p_request, p_lease);
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  v_answer := (case when jsonb_typeof(p_outcome -> 'answer') = 'object' then p_outcome -> 'answer' else '{}'::jsonb end)
    || jsonb_build_object('kind', v_outcome, 'written_by', 'conversation')
    -- the outcome's own fields, as given (a null inside routing, "front null", is kept)
    || (select coalesce(jsonb_object_agg(x.key, x.value), '{}'::jsonb) from jsonb_each(p_outcome) x
        where x.key in ('basis', 'routing', 'timing', 'turn_metrics') and jsonb_typeof(x.value) <> 'null');
  if coalesce(btrim(v_answer ->> 'text'), '') = '' then
    raise exception 'An answer needs its kind and its words' using errcode = '22023';
  end if;
  return kalmex_private.request_answer_core(p_user, p_request, v_answer);
end $$;

CREATE OR REPLACE FUNCTION public.kalmex_request_outcome_v4(p_user uuid, p_request uuid, p_outcome jsonb, p_lease uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public', 'extensions', 'pg_temp'
AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_requests', 'id', array[p_request::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_requests'], array['id'], array[p_request::text]);
  return kalmex_private.kalmex_request_outcome_v4(p_user, p_request, p_outcome, p_lease);
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.kalmex_request_answer(p_user uuid, p_request uuid, p_answer jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  r public.kalmex_requests;
begin
  if p_answer is null or jsonb_typeof(p_answer) <> 'object' or coalesce(btrim(p_answer ->> 'text'), '') = '' then
    raise exception 'An answer needs its kind and its words' using errcode = '22023';
  end if;
  -- the writer class is never taken from a caller
  if coalesce(p_answer ->> 'written_by', 'conversation') <> 'conversation' then
    raise exception 'An answer here is the conversation''s' using errcode = '22023';
  end if;
  r := kalmex_private.request_for_write(p_user, p_request);
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  return kalmex_private.request_answer_core(p_user, p_request, p_answer);
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.request_answer_core(p_user uuid, p_request uuid, p_answer jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  r public.kalmex_requests;
  a public.kalmex_request_answers;
  v_kind text := p_answer ->> 'kind';
  v_by text := coalesce(p_answer ->> 'written_by', 'conversation');
  v_outputs jsonb;
  v_seq bigint;
  v_notes jsonb := kalmex_private.answer_notes_apart(p_answer -> 'notes');
  v_links jsonb := case when jsonb_typeof(p_answer -> 'links') = 'array' then p_answer -> 'links' else '[]'::jsonb end;
  v_data jsonb;
  v_field text;
begin
  select * into r from public.kalmex_requests q where q.id = p_request and q.user_id = p_user for no key update;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  select * into a from public.kalmex_request_answers x where x.request_id = r.id;
  if found then
    if a.kind = v_kind and a.text = p_answer ->> 'text' and a.written_by = v_by then
      return jsonb_build_object('replay', true, 'request_id', r.id, 'kind', a.kind, 'state', r.state);
    end if;
    raise exception 'This request already has its answer' using errcode = '23505', hint = 'one answer';
  end if;
  if v_by <> 'conversation' then
    raise exception 'An answer is written by the conversation' using errcode = '22023';
  end if;
  if v_kind not in ('answer', 'ask', 'cannot') or r.state <> 'received' then
    raise exception 'This answer does not fit the request (%)', r.state using errcode = '55000';
  end if;
  insert into public.kalmex_request_answers (request_id, user_id, conversation_id, kind, text, written_by,
    form, cannot, notes, links, option, cost_usd)
  values (r.id, p_user, r.conversation_id, v_kind, p_answer ->> 'text', v_by,
    case when jsonb_typeof(p_answer -> 'form') = 'object' then p_answer -> 'form' end,
    case when jsonb_typeof(p_answer -> 'cannot') = 'object' then p_answer -> 'cannot' end,
    v_notes -> 'kept', '[]'::jsonb,
    left(coalesce(p_answer ->> 'option', ''), 200),
    case when jsonb_typeof(p_answer -> 'cost_usd') = 'number' then (p_answer ->> 'cost_usd')::numeric end)
  returning * into a;
  -- what the answer was made from, in its one home; the row and the event keep the stubs
  if v_notes -> 'apart' <> '[]'::jsonb or v_links <> '[]'::jsonb then
    insert into public.kalmex_request_reads (request_id, user_id, conversation_id, part, content)
    values (r.id, p_user, r.conversation_id, 'answer', jsonb_build_object('notes', v_notes -> 'apart', 'links', v_links));
  end if;
  update public.kalmex_requests set state = 'answered', outcome = coalesce(outcome, v_kind),
    basis = coalesce(basis, p_answer ->> 'basis'),
    routing = case when jsonb_typeof(p_answer -> 'routing') = 'object' then p_answer -> 'routing' || routing else routing end,
    timing = timing || case when jsonb_typeof(p_answer -> 'timing') = 'object' then p_answer -> 'timing' else '{}'::jsonb end,
    live_part = null, live_text = null, live_at = now(), answered_at = coalesce(answered_at, now())
  where id = r.id
  returning * into r;
  perform kalmex_private.request_mirror(p_user, r.id, null,
    case when jsonb_typeof(p_answer -> 'turn_metrics') = 'object' then p_answer -> 'turn_metrics' end);
  perform kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'request.outcome',
    jsonb_build_object('outcome', r.outcome, 'basis', r.basis, 'routing', r.routing));
  select coalesce(jsonb_agg(jsonb_build_object('id', o.id, 'kind', o.kind, 'title', o.title, 'result_id', o.result_id)
                            order by o.created_at, o.id), '[]'::jsonb)
    into v_outputs from public.kalmex_request_outputs o
  where o.request_id = r.id and not exists (select 1 from public.kalmex_request_outputs n where n.revision_of = o.id);
  v_data := jsonb_build_object(
    'kind', a.kind, 'text', kalmex_private.event_text(a.text), 'text_chars', char_length(a.text),
    'written_by', a.written_by, 'form', a.form,
    'cannot', a.cannot, 'notes', a.notes, 'links', a.links, 'outputs', v_outputs, 'option', a.option,
    'cost_usd', a.cost_usd, 'reply_to_seq', r.seq);
  -- a part that would make the event too long stays in the answer's row, named, and its reader takes it from there
  foreach v_field in array array['text', 'form', 'cannot'] loop
    exit when pg_column_size(v_data) <= 24576;
    continue when jsonb_typeof(v_data -> v_field) = 'null';
    v_data := v_data || jsonb_build_object(v_field, null,
      'in_row', coalesce(v_data -> 'in_row', '[]'::jsonb) || to_jsonb(v_field));
  end loop;
  v_seq := kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'answer.committed', v_data);
  perform kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'request.state',
    jsonb_build_object('state', r.state, 'failure', r.failure));
  return jsonb_build_object('request_id', r.id, 'kind', a.kind, 'state', r.state, 'seq', v_seq);
end  $$;

CREATE OR REPLACE FUNCTION kalmex_private.kalmex_request_fail(p_user uuid, p_request uuid, p_failure jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  r public.kalmex_requests;
  v_code text := coalesce(nullif(p_failure ->> 'code', ''), 'failed');
begin
  if v_code !~ '^[a-z][a-z0-9_]{0,63}$' then
    v_code := 'failed';
  end if;
  r := kalmex_private.request_for_write(p_user, p_request);
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  if r.state = 'failed' then
    return jsonb_build_object('replay', true, 'request_id', r.id, 'state', r.state);
  end if;
  if r.state <> 'received' then
    raise exception 'This request already ended (%)', r.state using errcode = '55000';
  end if;
  update public.kalmex_requests set state = 'failed', finished_at = now(), live_part = null, live_text = null,
    failure = jsonb_build_object('code', v_code, 'plain_key',
      case when coalesce(p_failure ->> 'plain_key', '') ~ '^[a-z][a-z0-9_.]{0,63}$' then p_failure ->> 'plain_key' else 'failed' end),
    timing = timing || case when jsonb_typeof(p_failure -> 'timing') = 'object' then p_failure -> 'timing' else '{}'::jsonb end
  where id = r.id
  returning * into r;
  perform kalmex_private.request_mirror(p_user, r.id, left(p_failure ->> 'text', 2000),
    case when jsonb_typeof(p_failure -> 'turn_metrics') = 'object' then p_failure -> 'turn_metrics' end);
  perform kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'request.state',
    jsonb_build_object('state', r.state, 'failure', r.failure));
  return jsonb_build_object('request_id', r.id, 'state', r.state);
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.kalmex_request_fail(p_user uuid, p_request uuid, p_failure jsonb, p_lease uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  r public.kalmex_requests;
  v_code text := coalesce(nullif(p_failure ->> 'code', ''), 'failed');
begin
  if v_code !~ '^[a-z][a-z0-9_]{0,63}$' then
    v_code := 'failed';
  end if;
  r := kalmex_private.request_for_front(p_user, p_request, p_lease);
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  if r.state = 'failed' then
    return jsonb_build_object('replay', true, 'request_id', r.id, 'state', r.state);
  end if;
  if r.state <> 'received' then
    raise exception 'This request already ended (%)', r.state using errcode = '55000';
  end if;
  update public.kalmex_requests set state = 'failed', finished_at = now(), live_part = null, live_text = null,
    failure = jsonb_build_object('code', v_code, 'plain_key',
      case when coalesce(p_failure ->> 'plain_key', '') ~ '^[a-z][a-z0-9_.]{0,63}$' then p_failure ->> 'plain_key' else 'failed' end),
    timing = timing || case when jsonb_typeof(p_failure -> 'timing') = 'object' then p_failure -> 'timing' else '{}'::jsonb end
  where id = r.id
  returning * into r;
  perform kalmex_private.request_mirror(p_user, r.id, left(p_failure ->> 'text', 2000),
    case when jsonb_typeof(p_failure -> 'turn_metrics') = 'object' then p_failure -> 'turn_metrics' end);
  perform kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'request.state',
    jsonb_build_object('state', r.state, 'failure', r.failure));
  return jsonb_build_object('request_id', r.id, 'state', r.state);
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.kalmex_request_live(p_user uuid, p_request uuid, p_part text, p_text text, p_by text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  v_chat uuid;
  v_state text;
begin
  if p_part is distinct from 'answer' then
    raise exception 'The live part is the answer' using errcode = '22023';
  end if;
  if p_by is null or p_by <> 'conversation' then
    raise exception 'Live words are the conversation''s' using errcode = '22023';
  end if;
  select q.conversation_id into v_chat from public.kalmex_requests q where q.id = p_request and q.user_id = p_user;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', v_chat);
  update public.kalmex_requests q set live_part = p_part, live_text = left(coalesce(p_text, ''), 200000), live_at = now()
  where q.id = p_request and q.user_id = p_user
    and q.state = 'received' and q.outcome is null
  returning q.state into v_state;
  return jsonb_build_object('saved', v_state is not null, 'state', v_state);
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.kalmex_request_output_put(p_user uuid, p_request uuid, p_output jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  r public.kalmex_requests;
  o public.kalmex_request_outputs;
  v_id uuid;
  v_result uuid;
  v_revision uuid;
  v_uuid constant text := '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$';
begin
  if p_output is null or jsonb_typeof(p_output) <> 'object' then
    raise exception 'An output states its kind and title' using errcode = '22023';
  end if;
  r := kalmex_private.request_for_write(p_user, p_request);
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  v_id := case when coalesce(p_output ->> 'id', '') ~* v_uuid then (p_output ->> 'id')::uuid else gen_random_uuid() end;
  select * into o from public.kalmex_request_outputs x where x.id = v_id;
  if found then
    if o.user_id <> p_user or o.request_id <> r.id then
      raise exception 'not found in this business' using errcode = '42501';
    end if;
    return to_jsonb(o) || jsonb_build_object('replay', true);
  end if;
  if p_output ? 'result_id' and p_output ->> 'result_id' is not null then
    select x.id into v_result from public.kalmex_chat_results x
    where coalesce(p_output ->> 'result_id', '') ~* v_uuid and x.id = (p_output ->> 'result_id')::uuid
      and x.user_id = p_user and x.conversation_id = r.conversation_id;
    if v_result is null then
      raise exception 'not found in this business' using errcode = '42501';
    end if;
  end if;
  if p_output ? 'revision_of' and p_output ->> 'revision_of' is not null then
    select x.id into v_revision from public.kalmex_request_outputs x
    where coalesce(p_output ->> 'revision_of', '') ~* v_uuid and x.id = (p_output ->> 'revision_of')::uuid
      and x.user_id = p_user and x.conversation_id = r.conversation_id;
    if v_revision is null then
      raise exception 'not found in this business' using errcode = '42501';
    end if;
  end if;
  insert into public.kalmex_request_outputs (id, user_id, request_id, conversation_id, author_id, kind,
    title, result_id, revision_of)
  values (v_id, p_user, r.id, r.conversation_id, r.author_id, coalesce(p_output ->> 'kind', 'document'),
    left(btrim(p_output ->> 'title'), 200), v_result, v_revision)
  returning * into o;
  if v_result is not null then
    update public.kalmex_chat_results set details = details || jsonb_build_object('request_id', r.id, 'request_seq', r.seq)
    where id = v_result and user_id = p_user;

    insert into public.kalmex_result_requests (result_id, user_id, conversation_id, request_id, request_seq)
    values (v_result, p_user, r.conversation_id, r.id, r.seq)
    on conflict (result_id) do update
      set request_id = excluded.request_id, request_seq = excluded.request_seq,
          conversation_id = excluded.conversation_id
      where excluded.request_seq < kalmex_result_requests.request_seq
        and excluded.user_id = kalmex_result_requests.user_id;
  end if;
  perform kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'output.added', jsonb_build_object(
    'output_id', o.id, 'kind', o.kind, 'title', o.title, 'result_id', o.result_id,
    'revision_of', o.revision_of));
  return to_jsonb(o);
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.kalmex_request_receipt_record(p_user uuid, p_conversation uuid, p_request uuid, p_job uuid, p_approval uuid, p_key text, p_entry jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  v_author uuid;
  q public.kalmex_requests;
  k public.kalmex_agent_receipts;
  v_status text := p_entry ->> 'status';
  v_detail jsonb := coalesce(p_entry -> 'detail', '{}'::jsonb);
begin
  if p_entry is null or jsonb_typeof(p_entry) <> 'object' or jsonb_typeof(v_detail) <> 'object' then
    raise exception 'A receipt needs its entry' using errcode = '22023';
  end if;
  if v_detail ? 'answer' then
    raise exception 'A receipt never holds answer text' using errcode = '22023';
  end if;
  select d.author_id into v_author from public.kalmex_chat_directory d where d.id = p_conversation and d.user_id = p_user;
  if v_author is null then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  select * into q from public.kalmex_requests x where x.id = p_request and x.user_id = p_user and x.conversation_id = p_conversation;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  insert into public.kalmex_agent_receipts as r (user_id, conversation_id, turn_id, job_id, approval_id, author_id,
    outcome_key, part, action, kind, status, summary, detail, request_id)
  values (p_user, p_conversation, q.id, p_job, p_approval, v_author, p_key,
    left(coalesce(p_entry ->> 'part', ''), 300), left(coalesce(p_entry ->> 'action', ''), 200),
    p_entry ->> 'kind', v_status, left(coalesce(p_entry ->> 'summary', ''), 2000), v_detail, q.id)
  on conflict (user_id, outcome_key) do update
     set status = excluded.status, summary = excluded.summary, detail = excluded.detail,
         approval_id = coalesce(excluded.approval_id, r.approval_id), job_id = coalesce(excluded.job_id, r.job_id),
         updated_at = now()
   where r.conversation_id = excluded.conversation_id and r.request_id = excluded.request_id
     and (r.status in ('waiting_approval', 'running', 'paused', 'asked') or r.status = excluded.status)
  returning * into k;
  if k.id is null then
    select * into k from public.kalmex_agent_receipts x where x.user_id = p_user and x.outcome_key = p_key;
    if k.request_id is distinct from q.id then
      raise exception 'not found in this business' using errcode = '42501';
    end if;
    return to_jsonb(k);
  end if;
  if k.kind <> 'read' then
    perform kalmex_private.request_event_append(p_user, p_conversation, q.id, 'receipt.recorded', jsonb_build_object(
      'receipt_id', k.id, 'kind', k.kind, 'action', k.action,
      'summary', left(k.summary, 500),
      'told', case when jsonb_typeof(p_entry -> 'told') = 'object' then p_entry -> 'told'
                   else jsonb_build_object('outcome', k.detail ->> 'outcome', 'state', k.status) end,
      'allowed_by', k.detail -> 'allowed_by',
      'cost_usd', case when jsonb_typeof(p_entry -> 'cost_usd') = 'number' then p_entry -> 'cost_usd' end));
  end if;
  return to_jsonb(k);
end $$;

CREATE OR REPLACE FUNCTION public.kalmex_request_receipt_record(p_user uuid, p_conversation uuid, p_request uuid, p_job uuid, p_approval uuid, p_key text, p_entry jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public', 'extensions', 'pg_temp'
AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_sessions', 'id', array[p_conversation::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_sessions'], array['id'], array[p_conversation::text]);
  perform kalmex_private.require_chat_access(v_workspace, 'write', p_conversation);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_requests', 'id', array[p_request::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_requests'], array['id'], array[p_request::text]);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_jobs', 'id', array[p_job::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_jobs'], array['id'], array[p_job::text]);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_approvals', 'id', array[p_approval::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_approvals'], array['id'], array[p_approval::text]);
  return kalmex_private.kalmex_request_receipt_record(p_user, p_conversation, p_request, p_job, p_approval, p_key, p_entry);
end $$;

CREATE OR REPLACE FUNCTION public.kalmex_mind_job_end(p_user uuid, p_job uuid, p_request uuid, p_message text, p_answer jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  j public.kalmex_mind_jobs;
  r public.kalmex_requests;
  v_seq bigint;
begin
  perform kalmex_private.require_workspace_access(p_user);
  select * into j from public.kalmex_mind_jobs x where x.id = p_job and x.user_id = p_user;
  if not found or j.author_id is distinct from kalmex_private.signed_in_person() then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', j.conversation_id);
  if p_request is null or coalesce(btrim(p_message), '') = '' or jsonb_typeof(p_answer) is distinct from 'object' then
    raise exception 'The end of a job needs its words' using errcode = '22023';
  end if;
  -- the rule's order: the message (there when this is asked again), then the chat
  perform 1 from public.kalmex_requests q where q.id = p_request for no key update;
  perform 1 from public.kalmex_requests q where q.id = j.request_id for key share;
  perform pg_advisory_xact_lock(hashtextextended(j.conversation_id::text, 0));
  select * into r from public.kalmex_requests q where q.id = p_request;
  if found then
    if r.user_id <> p_user then
      raise exception 'not found in this business' using errcode = '42501';
    end if;
    if r.conversation_id <> j.conversation_id or r.origin <> 'schedule' then
      raise exception 'Message identity conflict' using errcode = '23505';
    end if;
    return jsonb_build_object('replay', true, 'request_id', r.id);
  end if;
  select coalesce(max(q.seq), 0) + 1 into v_seq from public.kalmex_requests q where q.conversation_id = j.conversation_id;
  insert into public.kalmex_chat_turns (id, user_id, conversation_id, message, status, author_id)
  values (p_request, p_user, j.conversation_id, p_message, 'working', j.author_id);
  insert into public.kalmex_requests (id, user_id, conversation_id, author_id, seq, origin, origin_ref, message)
  values (p_request, p_user, j.conversation_id, j.author_id, v_seq, 'schedule', j.request_id, p_message);
  perform kalmex_private.request_event_append(p_user, j.conversation_id, p_request, 'request.received',
    jsonb_build_object('author_id', j.author_id, 'message', kalmex_private.event_text(p_message), 'origin', 'schedule',
                       'origin_ref', j.request_id, 'request_seq', v_seq));
  return kalmex_private.request_answer_core(p_user, p_request,
    p_answer || jsonb_build_object('kind', 'answer', 'written_by', 'conversation'));
end $$;

CREATE OR REPLACE FUNCTION public.kalmex_work_sweep_v2(p_repairs boolean, p_by_holder boolean)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  q public.kalmex_requests;
  v_req public.kalmex_requests;
  v_failure jsonb;
  v_answer jsonb;
  v_cap integer;
  v_done integer;
  v_more boolean := false;
begin
  if kalmex_private.requested_workspace() is not null then
    raise exception 'workspace access denied: the work sweep serves no single business' using errcode = '42501';
  end if;
  if p_by_holder is distinct from true then
    raise exception 'This sweep judges each request by its holder''s lease (p_by_holder true)' using errcode = '22023';
  end if;
  if not pg_try_advisory_xact_lock(hashtextextended('kalmex_work_sweep', 0)) then
    v_answer := jsonb_build_object('swept', false, 'items', '[]'::jsonb);
    if coalesce(p_repairs, true) then
      v_answer := v_answer || jsonb_build_object('repairs', '[]'::jsonb);
    end if;
    return v_answer;
  end if;
  -- one run takes at most v_cap messages, so the locks it holds (one chat lock per message, until commit) and
  -- its time are bounded whatever the backlog; the answer says `more` and the caller runs again at once
  v_cap := least(greatest(coalesce(nullif(current_setting('kalmex.sweep_batch', true), '')::integer, 100), 1), 1000);

  -- a request whose writer is gone, judged by its holder's lease. The chat's lock first, then the row, each
  -- skipped when busy (the leased writers' order: the chat, the request, the front lease). After it takes a
  -- chat's lock this sweep waits for nothing more: it never deadlocks with a writer of any order.
  v_done := 0;
  for q in select x.* from public.kalmex_requests x
      where x.state = 'received' and kalmex_private.request_writer_gone(x.id) loop
    if v_done >= v_cap then
      v_more := true;
      exit;
    end if;
    continue when not pg_try_advisory_xact_lock(hashtextextended(q.conversation_id::text, 0));
    select x.* into v_req from public.kalmex_requests x where x.id = q.id and x.state = 'received'
      for no key update skip locked;
    continue when not found;
    continue when not kalmex_private.request_writer_gone(q.id);
    v_done := v_done + 1;
    v_failure := jsonb_build_object('code', 'writer_gone', 'plain_key', 'failed');
    update public.kalmex_requests set state = 'failed', finished_at = now(), live_part = null, live_text = null,
      failure = v_failure
    where id = q.id;
    perform kalmex_private.request_mirror(q.user_id, q.id, 'This reply did not finish. Your message is saved.', null);
    perform kalmex_private.request_event_append(q.user_id, q.conversation_id, q.id, 'request.state',
      jsonb_build_object('state', 'failed', 'failure', v_failure));
  end loop;
  v_answer := jsonb_build_object('swept', true, 'items', '[]'::jsonb, 'more', v_more);
  if coalesce(p_repairs, true) then
    v_answer := v_answer || jsonb_build_object('repairs', '[]'::jsonb);
  end if;
  return v_answer;
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.kalmex_actions_registry_v4(p_user uuid, p_from timestamp with time zone, p_to timestamp with time zone, p_limit integer, p_error_codes jsonb, p_for_model boolean, p_keys uuid[])
 RETURNS jsonb
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  v_admin boolean;
  v_limit integer := least(5000, greatest(0, coalesce(p_limit, 0)));
  v_codes jsonb := case when jsonb_typeof(p_error_codes) = 'object' then p_error_codes else '{}'::jsonb end;
  v_from timestamptz := coalesce(p_from, '-infinity'::timestamptz);
  v_to timestamptz := coalesce(p_to, 'infinity'::timestamptz);
  v_for_model boolean := coalesce(p_for_model, false);
  v_result jsonb;
  v_waits jsonb;
begin
  perform kalmex_private.require_workspace_access(p_user);
  v_admin := kalmex_private.require_role(p_user, 'member') in ('owner', 'admin');

  -- Use the reminder's author, expiry, stop and forget rules. The first
  -- link opens the request, where every decision remains available.
  if p_from is null and p_to is null then
    select coalesce(jsonb_agg(to_jsonb(i) order by i.expires_at nulls last,
             (i.kind = 'not_confirmed') desc, i.since_at, i.id), '[]'::jsonb)
      into v_waits
      from (select distinct on (coalesce(x.request_id, x.id)) x.*
            from kalmex_private.open_items(p_user) x
            order by coalesce(x.request_id, x.id), x.expires_at nulls last,
                     (x.kind = 'not_confirmed') desc, x.since_at, x.id) i;
    if v_limit = 0 then
      return jsonb_build_object('attention', v_waits);
    end if;
  end if;

  with readable(id) as materialized (
    select kalmex_private.readable_chats()
  ), attention as materialized (
    select coalesce(v ->> 'request_id', v ->> 'id')::uuid as request_key
    from jsonb_array_elements(v_waits) v
  ), receipts as (
    select r.*, coalesce(r.updated_at, r.created_at) as happened,
           r.conversation_id in (select id from readable) as can_read,
           r.status not in ('waiting_approval', 'running', 'paused', 'asked') as closed
    from public.kalmex_agent_receipts r
    where r.user_id = p_user
      and (v_admin or r.conversation_id in (select id from readable))
      and (r.kind in ('send', 'post', 'pay', 'money', 'record', 'schedule', 'delete', 'notify', 'background')
           or (r.kind = 'draft' and r.detail ? 'saved_to'))
  ), approvals as (
    select a.*,
           coalesce(a.decided_at, a.created_at) as happened,
           a.conversation_id in (select id from readable) as can_read
    from public.kalmex_chat_approvals a
    where a.user_id = p_user
      and (v_admin or a.conversation_id in (select id from readable))
      and a.status in ('pending', 'rejected', 'expired')
      and not exists (select 1 from public.kalmex_agent_receipts r where r.user_id = p_user and r.approval_id = a.id)
  ), rows_all as (
    -- a receipt
    select case when r.approval_id is not null then 'a:' || r.approval_id::text
                when r.request_id is not null and r.detail ? 'content_hash'
                  then 'h:' || r.request_id::text || ':' || (r.detail ->> 'content_hash')
                else 'r:' || r.id::text end as dkey,
           1 as src_rank, r.closed, r.happened, r.id,
           r.can_read and not coalesce(v_for_model and (
             kalmex_private.model_request_hidden(p_user, coalesce(r.request_id, r.turn_id))
             or (r.turn_id is not null and kalmex_private.model_is_hidden(p_user, 'turn', r.turn_id))), false) as words,
           case when r.job_id is not null then 'job:' || r.job_id::text
                else 'receipt:' || r.id::text end as tag,
           coalesce(r.request_id, r.turn_id, r.id) as request_key,
           jsonb_build_object('src', 'receipt', 'at', r.happened, 'kind', r.kind, 'status', r.status,
             'detail', jsonb_strip_nulls(jsonb_build_object('outcome', r.detail -> 'outcome',
               'reason_code', r.detail -> 'reason_code', 'tool', r.detail -> 'tool', 'receipt', case when r.detail ? 'receipt' then true end)),
             'has_job', r.job_id is not null, 'has_approval', r.approval_id is not null,
             'approval', (select jsonb_strip_nulls(jsonb_build_object('status', a.status, 'kind', a.kind,
                 'expires_at', a.expires_at, 'decided_at', a.decided_at, 'said', a.result ->> 'outcome',
                 'code', case when a.status = 'failed' then coalesce(
                   (select e.key from jsonb_each_text(v_codes) e where e.value = a.error limit 1),
                   case when a.error is not null then 'action_failed' end) end))
               from public.kalmex_chat_approvals a where a.id = r.approval_id and a.user_id = p_user),
             'turn', (select jsonb_build_object('status', t.status, 'created_at', t.created_at,
                 'started_at', t.started_at, 'partial_at', t.partial_at)
               from public.kalmex_chat_turns t
               where t.id = r.turn_id and t.user_id = p_user and r.status = 'running'
                 and r.job_id is null and r.approval_id is null)) as core,
           jsonb_strip_nulls(jsonb_build_object('id', r.id, 'conversation_id', r.conversation_id,
             'request_id', coalesce(r.request_id, r.turn_id),
             'author_id', r.author_id, 'action', r.action, 'summary', r.summary,
             'allowed_by', r.detail -> 'allowed_by')) as extra
    from receipts r
    union all
    -- an approval that was refused, expired or waits, with no receipt
    select 'a:' || a.id::text, 2, a.status <> 'pending', a.happened, a.id,
           a.can_read and not coalesce(v_for_model and (a.turn_id is not null and (
             kalmex_private.model_request_hidden(p_user, a.turn_id) or kalmex_private.model_is_hidden(p_user, 'turn', a.turn_id))), false),
           null, coalesce(a.turn_id, a.id),
           jsonb_build_object('src', 'approval', 'at', a.happened, 'kind', a.kind, 'status', a.status,
             'expires_at', a.expires_at, 'decided_at', a.decided_at),
           jsonb_strip_nulls(jsonb_build_object('id', a.id, 'conversation_id', a.conversation_id,
             'request_id', a.turn_id,
             'author_id', a.author_id, 'title', a.title, 'what', left((select v.what from (values
                 (1, a.payload -> 'content' ->> 'title'), (2, a.payload -> 'content' ->> 'name'),
                 (3, a.payload -> 'content' ->> 'subject'), (4, a.payload -> 'content' ->> 'summary')) v(n, what)
               where btrim(v.what) <> '' order by v.n limit 1), 200)))
    from approvals a
    union all
    select 'e:' || e.id::text, 1, true, e.happened, e.id,
           e.personal or e.conversation_id is null or e.conversation_id in (select id from readable),
           null, e.id,
           -- a save the person took back is told as that, not as something forgotten
           jsonb_build_object('src','event','at',e.happened,'kind',
             case when e.kind='forgotten' and exists (select from public.kalmex_stated_facts k
                    where k.id=e.fact_id and k.user_id=p_user and k.status='undone') then 'undone' else e.kind end,'status',
             case when e.kind='refused' then 'rejected' else 'done' end),
           jsonb_strip_nulls(jsonb_build_object('id',e.id,'author_id',e.author_id,'conversation_id',e.conversation_id,
             'request_id',e.request_id))
    from kalmex_private.action_events e
    where e.user_id=p_user and e.kind <> 'output'
      and case when e.personal then e.author_id=kalmex_private.signed_in_person()
               else v_admin or e.conversation_id in (select id from readable)
                    or (e.conversation_id is null and e.author_id=kalmex_private.signed_in_person()) end
    union all
    select 'o:' || o.id::text, 1, true, e.happened, o.id,
           o.conversation_id in (select id from readable)
              and not (v_for_model and kalmex_private.model_request_hidden(p_user,o.request_id)),
           null, o.request_id,
           jsonb_build_object('src','output','at',e.happened,'kind',o.kind,'status','done'),
           jsonb_build_object('id',o.id,'author_id',o.author_id,'conversation_id',o.conversation_id,'request_id',o.request_id,
             'summary',o.title)
    from public.kalmex_request_outputs o join kalmex_private.action_events e
      on e.user_id=o.user_id and e.id=o.id and e.kind='output'
    where o.user_id=p_user and (v_admin or o.conversation_id in (select id from readable))
  ), ranked as (
    -- one row per action: a receipt before the card it came from, a closed one before an open one, the newest
    select distinct on (x.dkey) x.* from rows_all x
    order by x.dkey, (x.src_rank = 1) desc, x.closed desc, x.happened desc, x.id desc
  ), requests as (
    select request_key, row_number() over (order by max(happened) desc, request_key) as ordinal
    from ranked where p_keys is null or request_key = any(p_keys) group by request_key
    having max(happened) >= v_from and max(happened) < v_to
  ), counted as (
    select count(*) as n from requests
  ), shown as (
    select ranked.*, requests.ordinal from ranked join requests using (request_key)
    where requests.ordinal <= v_limit
  ), costs as (
    select l.build, sum(l.cost_usd) as cost, count(*) filter (where l.cost_usd is null) as open_n
    from public.kalmex_usage_ledger l
    where l.user_id = p_user and l.build in (select tag from shown where tag is not null)
    group by l.build
  ), projected as (
    select s.happened, s.id,
           s.core
           -- the key names the row again later; a row whose words are not the caller's has none
           || case when s.words then s.extra || jsonb_build_object('key', s.request_key) else '{}'::jsonb end
           || case when s.words and v_waits is not null
                   then jsonb_build_object('attention', s.request_key in (select request_key from attention))
                   else '{}'::jsonb end
           || jsonb_build_object('words', s.words, 'ordinal', s.ordinal)
           || coalesce((select jsonb_build_object('cost', jsonb_strip_nulls(jsonb_build_object(
                          'cost_usd', c.cost, 'open', nullif(c.open_n, 0))))
                        from costs c where c.build = s.tag), '{}'::jsonb) as item
    from shown s
  )
  select jsonb_build_object(
    'attention', v_waits,
    'scope', case when v_admin then 'business' else 'readable' end,
    'count', (select n from counted),
    'cut', (select n from counted) > v_limit,
    'items', coalesce((select jsonb_agg(p.item order by p.happened desc, p.id desc) from projected p), '[]'::jsonb)
  ) into v_result;
  return v_result;
end $$;

CREATE OR REPLACE FUNCTION public.kalmex_actions_registry_v4(p_user uuid, p_from timestamp with time zone, p_to timestamp with time zone, p_limit integer, p_error_codes jsonb, p_for_model boolean, p_keys uuid[])
 RETURNS jsonb
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO 'public', 'extensions', 'pg_temp'
AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_actions_registry_v4(p_user, p_from, p_to, p_limit, p_error_codes, p_for_model, p_keys);
end $$;

CREATE OR REPLACE FUNCTION public.kalmex_open_item_lookup(p_user uuid, p_request uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  me uuid := kalmex_private.signed_in_person();
  items jsonb;
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_requests', 'id', array[p_request::text]);
  if not exists (select 1 from public.kalmex_requests q
    join kalmex_private.chats_readable_by(p_user, me) c(id) on c.id=q.conversation_id
    where q.user_id=p_user and q.id=p_request and q.author_id=me and q.state='received'
      and not kalmex_private.model_request_hidden(p_user,q.id)) then return '[]'::jsonb; end if;
  items := kalmex_private.kalmex_actions_registry_v4(p_user,null,null,0,'{}',true,null)->'attention';
  insert into kalmex_private.open_item_answers
    (person_id,user_id,display_request,item_kind,item_id,shown_at,listed,position)
  select me,p_user,p_request,x->>'kind',(x->>'id')::uuid,now(),true,n
  from jsonb_array_elements(items) with ordinality as v(x,n) where n<=200
  on conflict do nothing;
  return items;
end $$;

CREATE OR REPLACE FUNCTION public.kalmex_open_item_rows(p_user uuid, p_chat uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
 SET jit TO 'off'
AS $$
declare
  me uuid := kalmex_private.signed_in_person();
  result jsonb;
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_chat_directory', 'id', array[p_chat::text]);
  perform kalmex_private.require_chat_access(p_user, 'read', p_chat);
  if not exists (
    select 1 from public.kalmex_requests q join kalmex_private.open_item_answers d
      on d.user_id=q.user_id and d.display_request=q.id and d.person_id=me
    where q.user_id=p_user and q.conversation_id=p_chat
  ) then return '{}'::jsonb; end if;

  with readable as materialized (select id from kalmex_private.chats_readable_by(p_user,me) c(id)),
  delivered as materialized (
    select d.* from kalmex_private.open_item_answers d
    join public.kalmex_requests q on q.id=d.display_request and q.user_id=d.user_id
    join readable c on c.id=q.conversation_id
    where d.user_id=p_user and d.person_id=me and q.conversation_id=p_chat
      and not kalmex_private.model_request_hidden(p_user,q.id)
      and (not d.listed or (q.answered_at is not null and exists (
        select 1 from public.kalmex_request_events e where e.user_id=p_user and e.request_id=q.id
          and e.type='lookup.done' and e.data->>'item'='work.open_items' and e.data->>'recorded'='true')))
  ), sources as (
    select d.*,coalesce(a.conversation_id,r.conversation_id) as chat_id,
      coalesce(a.turn_id,r.request_id,r.turn_id) as request_id,
      a.title as label, a.kind='email.send' as email,
      coalesce(a.created_at,r.updated_at,r.created_at) as since_at, a.expires_at,
      case when a.status='rejected' then 'refused'
           when a.status='approved' then 'approved'
           when a.status='expired' or (a.status='pending' and a.expires_at<=now()) then 'expired'
           when a.status='failed' then 'failed'
           else 'done' end as resolved
    from delivered d
    left join public.kalmex_chat_approvals a on d.item_kind='approval' and a.id=d.item_id
      and a.user_id=p_user and a.author_id=d.person_id
    left join public.kalmex_agent_receipts r on d.item_kind='not_confirmed' and r.id=d.item_id
      and r.user_id=p_user and r.author_id=d.person_id
    where not kalmex_private.model_is_hidden(p_user,'turn',coalesce(a.turn_id,r.turn_id))
  ), lines as (
    select s.display_request, jsonb_build_object('listed',bool_or(s.listed),'more',max(s.more),
      'items',jsonb_agg(jsonb_build_object('id',s.item_id,'kind',s.item_kind,'shown_at',s.shown_at,
        'dismissed_at',s.dismissed_at,'chat_id',s.chat_id,'request_id',s.request_id,
        'since_at',s.since_at,'email',s.email,'expires_at',s.expires_at,
        'title',case when s.item_kind<>'not_confirmed' and q.routing->'tainted'='false'::jsonb
          and q.routing->'outside' is distinct from 'true'::jsonb then s.label end,
        'status',case when live.id is not null then 'waiting' else s.resolved end)
        order by s.position,s.expires_at nulls last,(s.item_kind='not_confirmed') desc,s.since_at,s.item_id)) as line
    from sources s join readable c on c.id=s.chat_id
    left join public.kalmex_requests q on q.id=s.request_id and q.user_id=p_user and q.conversation_id=s.chat_id
    left join kalmex_private.open_items(p_user) live on live.id=s.item_id and live.kind=s.item_kind
    where not kalmex_private.model_request_hidden(p_user,s.request_id)
    group by s.display_request
  )
  select coalesce(jsonb_object_agg(display_request,line),'{}'::jsonb) into result from lines;
  return result;
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.open_items(p_user uuid)
 RETURNS TABLE(id uuid, kind text, chat_id uuid, request_id uuid, title text, email boolean, since_at timestamp with time zone, expires_at timestamp with time zone)
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO ''
 SET jit TO 'off'
AS $$
  with me as materialized (select kalmex_private.signed_in_person() as id),
  chats as materialized (select c.id from me cross join lateral
    kalmex_private.chats_readable_by(p_user, me.id) c(id)),
  waiting as (
    select a.id, 'approval'::text as kind, a.conversation_id, a.turn_id,
           case when q.routing -> 'tainted' = 'false'::jsonb
                  and q.routing -> 'outside' is distinct from 'true'::jsonb then a.title end,
           a.kind = 'email.send', a.created_at, a.expires_at
    from public.kalmex_chat_approvals a
    join chats c on c.id = a.conversation_id
    left join public.kalmex_requests q on q.id = a.turn_id and q.user_id = a.user_id
    where a.user_id = p_user and a.author_id = (select id from me)
      and a.status = 'pending' and a.expires_at > now()
      and not kalmex_private.model_request_hidden(p_user, q.id)
      and not kalmex_private.model_is_hidden(p_user, 'turn', a.turn_id)
    union all
    select r.id, 'not_confirmed', r.conversation_id, coalesce(r.request_id, r.turn_id),
           null, false, coalesce(r.updated_at, r.created_at), null
    from public.kalmex_agent_receipts r
    join chats c on c.id = r.conversation_id
    left join public.kalmex_chat_approvals a on a.id = r.approval_id and a.user_id = r.user_id
    where r.user_id = p_user and r.author_id = (select id from me)
      and r.kind in ('send', 'post', 'pay', 'money', 'record', 'schedule', 'delete', 'notify')
      and r.status in ('done', 'failed')
      and (r.detail ->> 'outcome' = 'unknown' or r.detail ->> 'reason_code' = 'uncertain')
      and (a.id is null or a.status in ('approved', 'failed'))
      and not exists (
        select 1 from public.kalmex_agent_receipts newer
        where newer.user_id = r.user_id and newer.approval_id = r.approval_id
          and (coalesce(newer.updated_at, newer.created_at), newer.id) >
              (coalesce(r.updated_at, r.created_at), r.id)
      )
      and not kalmex_private.model_request_hidden(p_user, coalesce(r.request_id, r.turn_id))
      and not kalmex_private.model_is_hidden(p_user, 'turn', r.turn_id)
  )
  select * from waiting
  order by 8 nulls last, (kind = 'not_confirmed') desc, 7, 1
$$;

CREATE OR REPLACE FUNCTION kalmex_private.hidden_derivatives()
 RETURNS SETOF uuid
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $$
  select distinct h.reader_id from kalmex_private.model_hidden h
  join kalmex_private.forgets f on f.user_id=h.user_id and f.id=h.forget_id
  join public.kalmex_requests q on q.user_id=h.user_id and q.id=h.reader_id
  left join public.kalmex_request_answers a on a.user_id=q.user_id and a.request_id=q.id
  -- a correction (no roots) is hidden from the model only: the person keeps their messages and results
  where f.state='done' and cardinality(f.roots)>0 and h.rule in ('R1','R2') and h.reader='request'
    and h.user_id in (select kalmex_private.my_workspaces())
    and h.conversation_id in (select kalmex_private.readable_chats())
    and (q.routing->'fact_receipt') is distinct from 'true'::jsonb
    and q.routing @> '{"fact_links":1}'
    and not exists (select 1 from kalmex_private.forget_removals r where r.request_id=q.id and r.user_id=q.user_id
                    and a.notes='[{"forgotten":true}]' and a.form is null and a.links='[]')
$$;

CREATE OR REPLACE FUNCTION kalmex_private.model_request_hidden(p_user uuid, p_id uuid)
 RETURNS boolean
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $$
  select exists (select 1 from kalmex_private.model_hidden h
    join kalmex_private.forgets f on f.id = h.forget_id and f.user_id = h.user_id
    where h.user_id = p_user and h.reader = 'request' and h.reader_id = p_id and f.state = 'done')
$$;

CREATE OR REPLACE FUNCTION kalmex_private.forget_finish(p_user uuid, p_person uuid, p_forget uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  f kalmex_private.forgets;
  v_sources uuid[];
  v_chats uuid[];
  v_related uuid[];
  v_reqs uuid[];
  v_locked uuid[];
  v_old_turns uuid[];
  v_questions uuid[];
  v_asked uuid[];
  v_asked_turns uuid[];
  v_chat uuid;
  v_got boolean;
  v_deadline timestamptz;
  v_deleted integer;
begin
  perform pg_advisory_xact_lock(hashtextextended('stated_facts:' || p_user::text, 0));
  select * into f from kalmex_private.forgets x
    where x.id = p_forget and x.user_id = p_user and x.person_id = p_person;
  if not found or f.kind <> 'erase' or f.state = 'done' then
    raise exception 'fact_forget: forget unavailable' using errcode = '42501';
  end if;
  -- Return a refusal so the expired state commits. A raised exception would roll it back.
  if f.state = 'expired' or f.r5_request_ids is null
     or clock_timestamp() > f.begun_at + interval '10 minutes' then
    update kalmex_private.forgets set state = 'expired' where id = f.id and state <> 'expired';
    return jsonb_build_object('forgotten', 0, 'refused', 1, 'places', '{}'::jsonb,
      'code', 'forget_expired', 'detail', 'This forget expired. Start the forget again.');
  end if;
  if kalmex_private.forget_fact_ids(p_user, p_person, f.roots) is distinct from f.facts then
    raise exception 'fact_forget: facts changed, begin again' using errcode = '40001';
  end if;
  perform kalmex_private.require_fact_erase(p_user, p_person, f.facts);
  perform kalmex_private.forget_provenance(f, false);
  v_sources := array(select distinct x.source_turn_id from public.kalmex_stated_facts x
    where x.user_id = p_user and x.id = any(f.facts) and x.stated_by = p_person and x.source_turn_id is not null);

  -- Erase also removes words in related messages. Lock that whole set in the
  -- same order as remove_words before taking any individual source lock.
  -- Otherwise a receipt holding an earlier request can wait on this source
  -- while the erase waits for that earlier request.
  with facts as (
    select case when bool_or(x.scope = 'business') then null else min(x.person_id::text) end as person,
           array_agg(x.value) || array_remove(array_agg(nullif(x.source_quote, '[forgotten]')), null) as said
    from public.kalmex_stated_facts x where x.user_id = p_user and x.id = any(f.facts)
  )
  select array(
    select h.conversation_id from kalmex_private.model_hidden h
    join kalmex_private.forgets g on g.id = h.forget_id and g.user_id = h.user_id
    where h.user_id = p_user and g.facts && f.facts and h.rule <> 'R5'
    union
    select t.conversation_id from public.kalmex_chat_turns t cross join facts x
    where t.user_id = p_user and (x.person is null or t.author_id::text = x.person)
      and exists (select 1 from unnest(x.said) w where kalmex_private.words_stand_alone(w)
                  and strpos(lower(t.message || ' ' || t.reply), lower(btrim(w))) > 0)
  ) into v_chats;
  -- the messages whose answer asked to forget one of these facts: they may spell it out themselves
  select array_agg(a.request_id) into v_questions
    from kalmex_private.model_hidden h join public.kalmex_request_answers a
      on a.user_id = h.user_id and a.request_id = h.reader_id
    where cardinality(f.roots) > 0 and h.forget_id = f.id and h.user_id = p_user
      and jsonb_path_query_array(a.notes, '$[*].forget_confirm[*].ids[*]') ?| f.facts::text[];

  -- The rule's order: the messages of those chats, then the turns. The chats' own locks come last.
  select array_agg(x.id) into v_related from (
    select q.id from public.kalmex_requests q
    where q.user_id = p_user and (q.conversation_id = any(v_chats) or q.id = any(v_sources) or q.id = any(v_questions))
    order by q.id for no key update of q) x;
  perform 1 from public.kalmex_chat_turns t
    where t.user_id = p_user and t.id = any(v_related)
    order by t.id for no key update of t;
  perform 1 from public.kalmex_chat_turns t
    where t.user_id = p_user and t.conversation_id = any(v_chats)
      and not exists (select 1 from public.kalmex_requests q where q.id = t.id)
    order by t.id for no key update of t;

  -- Only the person's own source messages may be marked as removed.
  select array_agg(x.id) into v_reqs from (
    select q.id from public.kalmex_requests q
    where q.user_id = p_user and q.author_id = p_person and q.id = any(v_sources)
    order by q.id for no key update of q) x;
  select array_agg(x.id) into v_locked from (
    select t.id from public.kalmex_chat_turns t
    where t.user_id = p_user and t.author_id = p_person and t.id = any(v_reqs)
    order by t.id for no key update of t) x;
  select array_agg(x.id) into v_old_turns from (
    select t.id from public.kalmex_chat_turns t
    where t.user_id = p_user and t.author_id = p_person and t.id = any(v_sources)
      and not exists (select 1 from public.kalmex_requests q where q.id = t.id)
    order by t.id for no key update of t) x;

  insert into kalmex_private.forget_removals(request_id, user_id, forget_id)
  select q.id, p_user, f.id from public.kalmex_requests q
  where q.user_id = p_user and q.author_id = p_person and q.id = any(v_reqs) and q.removed_at is null;

  update public.kalmex_requests q set message = '-', removed_at = clock_timestamp()
  where q.user_id = p_user and exists (select 1 from kalmex_private.forget_removals m
                                      where m.request_id = q.id and m.forget_id = f.id);

  -- An existing automatic title has no source id. Its first message is the only safe fallback.
  update public.kalmex_chat_directory d set title = 'New chat', title_source_turn_id = null
  from public.kalmex_chat_turns t
  where (t.id = any(v_locked) or t.id = any(v_old_turns)) and t.user_id = p_user and d.user_id = p_user and d.id = t.conversation_id
    and not d.title_custom and d.title = left(regexp_replace(t.message, '[[:space:]]+', ' ', 'g'), 90)
    and (d.title_source_turn_id = t.id or (d.title_source_turn_id is null and t.id = (
      select first_turn.id from public.kalmex_chat_turns first_turn
      where first_turn.user_id = p_user and first_turn.conversation_id = d.id
      order by first_turn.created_at, first_turn.id limit 1)));

  update public.kalmex_chat_turns t set message = '-'
  where t.id = any(v_locked) and t.user_id = p_user and t.message <> '-';
  update public.kalmex_chat_turns t set message = '-'
  where t.id = any(v_old_turns) and t.user_id = p_user and t.message <> '-'
    and not exists (select 1 from public.kalmex_requests q where q.id = t.id);

  perform kalmex_private.mark_fact_turns(f,clock_timestamp(),null);
  delete from public.kalmex_stated_facts x where x.user_id = p_user and x.id = any(f.facts);
  get diagnostics v_deleted = row_count;
  update kalmex_private.forgets set state = 'done' where id = f.id;

  if v_questions is not null then
    select array_agg(x.id) into v_asked from (
      select q.id from public.kalmex_requests q where q.user_id = p_user and q.id = any(v_questions)
      order by q.id for no key update of q) x;
    select array_agg(x.id) into v_asked_turns from (
      select t.id from public.kalmex_chat_turns t where t.user_id = p_user and t.id = any(v_asked)
      order by t.id for no key update of t) x;
    insert into kalmex_private.forget_removals(request_id, user_id, forget_id)
      select q.id, q.user_id, f.id from public.kalmex_requests q
      where q.user_id = p_user and q.id = any(v_asked) and q.author_id = p_person and q.removed_at is null
      on conflict do nothing;
    update public.kalmex_requests q set message = '-', removed_at = clock_timestamp()
      where q.user_id = p_user and q.id = any(v_asked) and q.author_id = p_person and q.removed_at is null;
    update public.kalmex_chat_turns t set message = '-'
      where t.id = any(v_asked_turns) and t.user_id = p_user and t.author_id = p_person;
    update public.kalmex_request_answers a set text = 'A saved fact was forgotten', notes = '[{"forgotten":true}]',
      links = '[]', form = null, cannot = null, option = ''
      where a.user_id = p_user and a.request_id = any(v_asked);
    update public.kalmex_chat_turns t set reply = 'A saved fact was forgotten'
      where t.id = any(v_asked_turns) and t.user_id = p_user;
  end if;
  -- A single source quote can contain two different facts. Keep the
  -- surviving structured value without redisplaying the shared sentence.
  if cardinality(f.roots) > 0 then
    update public.kalmex_stated_facts s set source_quote = '[forgotten]'
      from kalmex_private.model_hidden h where h.forget_id = f.id and h.rule = 'R1'
        and s.user_id = h.user_id and s.source_turn_id = h.reader_id;
    update public.kalmex_chat_directory d set title = 'New chat', title_source_turn_id = null
      from kalmex_private.model_hidden h where h.forget_id = f.id and d.user_id = h.user_id
        and d.id = h.conversation_id and d.title_source_turn_id = h.reader_id and not d.title_custom
        and h.rule in ('R1', 'R2');
  end if;

  -- The events of a chat are written under its own lock, and no row is waited for any more.
  v_deadline := clock_timestamp() + interval '5 seconds';
  for v_chat in select distinct h.conversation_id from kalmex_private.model_hidden h where h.forget_id = f.id
    order by h.conversation_id
  loop
    v_got := pg_try_advisory_xact_lock(hashtextextended(v_chat::text, 0));
    while not v_got loop
      if clock_timestamp() >= v_deadline then
        raise exception 'fact_forget: a chat is busy, try again' using errcode = '40001';
      end if;
      perform pg_sleep(0.005);
      v_got := pg_try_advisory_xact_lock(hashtextextended(v_chat::text, 0));
    end loop;
    update public.kalmex_request_events e set data = jsonb_set(e.data, '{message}', 'null')
      from kalmex_private.forget_removals r where r.forget_id = f.id and r.request_id = any(v_questions)
        and e.user_id = p_user and e.conversation_id = v_chat and e.request_id = r.request_id and e.type = 'request.received';
    update public.kalmex_request_events e set data = kalmex_private.question_receipt(e.data)
      where e.user_id = p_user and e.conversation_id = v_chat and e.request_id = any(v_questions)
        and e.type = 'answer.committed' and e.data -> 'notes' @? '$[*].forget_confirm';
    if exists (
      select 1 from kalmex_private.model_hidden h
      where h.forget_id = f.id and h.conversation_id = v_chat and not exists (
        select 1 from kalmex_private.model_hidden prior
        join kalmex_private.forgets done on done.id = prior.forget_id and done.user_id = prior.user_id
        where prior.user_id = h.user_id and prior.reader_id = h.reader_id and prior.reader = h.reader
          and prior.forget_id <> f.id and done.state = 'done' and done.kind <> 'forget')) then
      perform kalmex_private.memory_hidden_note(p_user, v_chat);
    end if;
  end loop;
  return jsonb_build_object('forgotten', v_deleted, 'refused', 0, 'places', '{}'::jsonb);
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.kalmex_forget_scan_page_v2(p_user uuid, p_forget uuid, p_after uuid, p_limit integer)
 RETURNS jsonb
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  f kalmex_private.forgets;
  v_limit integer := least(greatest(coalesce(p_limit, 200), 1), 1000);
begin
  if not kalmex_private.trusted_caller() then
    raise exception 'fact_forget: the scan is the server''s' using errcode = '42501';
  end if;
  select * into f from kalmex_private.forgets x where x.id = p_forget and x.user_id = p_user;
  if not found or f.state <> 'begun' then
    raise exception 'fact_forget: forget unavailable' using errcode = '42501';
  end if;
  return coalesce((
    select jsonb_agg(jsonb_build_object(
      'id', p.id,
      'message', p.message,
      'kalmex', to_jsonb(array_remove(p.texts, null)),
      'person', to_jsonb(array_remove(array[p.chat_title], null)),
      'answer', p.answer,
      'own', p.own) order by p.id)
    from (
      select q.id, q.message, a.text as answer,
             -- a chat's title is derived from the person's first message: it is the person's words, not Kalmex's
             (select d.title from public.kalmex_chat_directory d where d.user_id = q.user_id and d.id = q.conversation_id
                and q.id = (select z.id from public.kalmex_requests z where z.conversation_id = q.conversation_id
                            and z.user_id = q.user_id order by z.created_at, z.id limit 1)) as chat_title,
             (select n -> 'own_lines' from jsonb_array_elements(a.notes) n
              where jsonb_typeof(n -> 'own_lines') = 'array' limit 1) as own,
             array[q.live_text]
               || kalmex_private.jsonb_strings(a.form) || kalmex_private.jsonb_strings(a.cannot)
               || kalmex_private.jsonb_strings(a.links)
               || kalmex_private.jsonb_strings(a.notes)
               || kalmex_private.jsonb_strings((select r.content from public.kalmex_request_reads r
                                                where r.request_id = q.id and r.user_id = q.user_id and r.part = 'answer'))
               || coalesce((select array_agg(t) from (
                    select o.title as t from public.kalmex_request_outputs o where o.request_id = q.id and o.user_id = q.user_id
                    union all select r.query from public.kalmex_research_records r where r.request_id = q.id and r.user_id = q.user_id
                    union all select r.answer from public.kalmex_research_records r where r.request_id = q.id and r.user_id = q.user_id
                    union all select unnest(kalmex_private.jsonb_strings(r.result)) from public.kalmex_research_records r
                              where r.request_id = q.id and r.user_id = q.user_id
                    union all select c.title from public.kalmex_chat_results c where c.user_id = q.user_id
                              and c.details ->> 'request_id' = q.id::text
                    union all select c.answer from public.kalmex_chat_results c where c.user_id = q.user_id
                              and c.details ->> 'request_id' = q.id::text
                    union all select g.summary from public.kalmex_agent_receipts g where g.request_id = q.id and g.user_id = q.user_id
                    union all select g.action from public.kalmex_agent_receipts g where g.request_id = q.id and g.user_id = q.user_id
                    union all select unnest(kalmex_private.jsonb_strings(g.detail)) from public.kalmex_agent_receipts g
                              where g.request_id = q.id and g.user_id = q.user_id
                    union all select d.summary from public.kalmex_chat_directory d where d.user_id = q.user_id
                              and d.id = q.conversation_id and q.id = (select z.id from public.kalmex_requests z
                                                                       where z.conversation_id = q.conversation_id and z.user_id = q.user_id
                                                                       order by z.created_at, z.id limit 1)
                  ) u where t is not null), '{}'::text[]) as texts
      from public.kalmex_requests q
      left join public.kalmex_request_answers a on a.request_id = q.id and a.user_id = q.user_id
      where q.user_id = p_user and not (q.routing @> '{"fact_links":1}'::jsonb) and (p_after is null or q.id > p_after)
      order by q.id limit v_limit) p), '[]'::jsonb);
end  $$;

CREATE OR REPLACE FUNCTION public.kalmex_chat_rows_for_model(p_user uuid, p_chat uuid, p_limit integer, p_after_seq bigint, p_before_seq bigint)
 RETURNS jsonb
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  v_limit integer := greatest(1, least(coalesce(p_limit, 200), 1000));
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_chat_sessions', 'id', array[p_chat::text]);
  perform kalmex_private.require_chat_access(p_user, 'read', p_chat);
  return (
    with selected as materialized (
      (select q.* from public.kalmex_requests q
       where p_after_seq is not null and q.user_id = p_user and q.conversation_id = p_chat
         and q.seq > p_after_seq and (p_before_seq is null or q.seq < p_before_seq)
       order by q.seq limit v_limit)
      union all
      (select q.* from public.kalmex_requests q
       where p_after_seq is null and q.user_id = p_user and q.conversation_id = p_chat
         and (p_before_seq is null or q.seq < p_before_seq)
       order by q.seq desc limit v_limit)
    ), history as materialized (
      select q.id, q.seq, q.message, q.state, q.outcome, q.routing, q.author_id, q.origin
      from selected q
    ), numbered as (
      select h.*, row_number() over (order by h.seq) as position
      from history h
    ), visible as (
      select n.*, n.position - lag(n.position, 1, 0::bigint) over (order by n.seq) - 1 as hidden_before
      from numbered n
      where not kalmex_private.model_request_hidden(p_user, n.id)
    )
    select jsonb_build_object(
      'forgotten_marks', (select jsonb_agg(jsonb_build_object('seq',q.seq,'label',m.label,'ref',left(m.fact_id::text,8)) order by q.seq)
        from selected q join public.kalmex_turn_marks m on m.turn_id=q.id and m.user_id=p_user
        where m.conversation_id=p_chat and m.kind='forgotten' and m.role='source'
          and not exists (select from public.kalmex_turn_marks e where e.turn_id=q.id and e.kind='erased')),
      'next_after', (select case when p_after_seq is not null and count(*) = v_limit then max(seq) end from numbered),
      'hidden_after', (select count(*) from numbered) - coalesce(max(v.position), 0),
      'rows', coalesce(jsonb_agg(
      (to_jsonb(v) - 'position') || jsonb_build_object('answer',
        case when a.request_id is not null then jsonb_build_object(
          'request_id', a.request_id, 'text', a.text, 'kind', a.kind,
          'written_by', a.written_by, 'form', a.form, 'notes', kalmex_private.answer_notes_whole(a.notes, d.content -> 'notes'),
          'links', coalesce(d.content -> 'links', a.links))
        end) order by v.seq) filter (where v.id is not null), '[]'::jsonb))
    from visible v
    left join public.kalmex_request_answers a
      on a.request_id = v.id and a.user_id = p_user and a.conversation_id = p_chat
    left join public.kalmex_request_reads d
      on d.request_id = v.id and d.user_id = p_user and d.part = 'answer'
  );
end  $$;

CREATE OR REPLACE FUNCTION public.kalmex_model_visible_ids(p_user uuid, p_kind text, p_ids uuid[])
 RETURNS uuid[]
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $$
begin
  perform kalmex_private.require_workspace_access(p_user);
  if p_kind not in ('request', 'turn', 'chat', 'result') or p_kind is null then
    raise exception 'Invalid model source kind' using errcode = '22023';
  end if;
  perform kalmex_private.require_ids_in_workspace(p_user,
    case p_kind when 'request' then 'kalmex_requests' when 'turn' then 'kalmex_chat_turns'
                when 'result' then 'kalmex_chat_results' else 'kalmex_chat_sessions' end,
    'id', p_ids::text[]);
  return array(
    with chats as materialized (
      select d.id from public.kalmex_chat_directory d
      where d.user_id = p_user
        and not kalmex_private.chat_hidden(p_user, d.id)
        and (kalmex_private.trusted_caller() or d.shared_at is not null
             or d.author_id = (select kalmex_private.signed_in_person()))
    )
    select q.id from public.kalmex_requests q join chats c on c.id = q.conversation_id
    where p_kind = 'request' and q.user_id = p_user and q.id = any(p_ids)
      and not kalmex_private.model_request_hidden(p_user, q.id)
    union all
    select t.id from public.kalmex_chat_turns t join chats c on c.id = t.conversation_id
    where p_kind = 'turn' and t.user_id = p_user and t.id = any(p_ids)
      and not kalmex_private.model_is_hidden(p_user, 'turn', t.id)
      and not kalmex_private.model_request_hidden(p_user, t.id)
    union all
    select c.id from chats c
    where p_kind = 'chat' and c.id = any(p_ids)
      and not kalmex_private.model_chat_affected(p_user, c.id)
    union all
    select r.id from public.kalmex_chat_results r
    left join public.kalmex_result_requests q on q.result_id = r.id and q.user_id = p_user
    where p_kind = 'result' and r.user_id = p_user and r.id = any(p_ids)
      and (kalmex_private.trusted_caller() or r.shared_at is not null
           or r.author_id = (select kalmex_private.signed_in_person())
           or r.conversation_id in (select c.id from chats c))
      and not kalmex_private.chat_hidden(p_user, r.conversation_id)
      and case when q.request_id is not null then not kalmex_private.model_request_hidden(p_user, q.request_id)
               else r.conversation_id is not null and not kalmex_private.model_chat_affected(p_user, r.conversation_id)
          end
  );
end $$;

CREATE OR REPLACE FUNCTION public.kalmex_chat_research_for_model(p_user uuid)
 RETURNS SETOF kalmex_research_records
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $$
begin
  perform kalmex_private.require_workspace_access(p_user);
  return query
  select r.* from public.kalmex_research_records r
   where r.user_id = p_user and not kalmex_private.chat_hidden(p_user, r.conversation_id)
     and (kalmex_private.trusted_caller() or r.author_id = kalmex_private.signed_in_person())
     and case when r.request_id is not null
              then not kalmex_private.model_request_hidden(p_user, r.request_id)
              else not kalmex_private.model_chat_affected(p_user, r.conversation_id)
         end;
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.chat_trash_blocker(p_workspace uuid, p_chat uuid)
 RETURNS text
 LANGUAGE sql
 STABLE
 SET search_path TO ''
AS $$
  select case
    when exists (
      select 1 from public.kalmex_agent_schedules s
       where s.user_id = p_workspace and s.conversation_id = p_chat and s.status = 'active'
    ) then 'active_schedule'
    when exists (
      select 1 from public.kalmex_chat_turns t
       where t.user_id = p_workspace and t.conversation_id = p_chat and t.status = 'working'
    ) or exists (
      select 1 from public.kalmex_requests r
       where r.user_id = p_workspace and r.conversation_id = p_chat and r.state = 'received'
    ) or exists (
      select 1 from public.kalmex_jobs j
       where j.user_id = p_workspace and j.context->>'conversation_id' = p_chat::text
         and j.status not in ('completed', 'failed', 'cancelled')
    ) then 'busy'
  end
$$;

CREATE OR REPLACE FUNCTION kalmex_private.kalmex_chat_erase(p_user uuid, p_chat uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  entry public.kalmex_chat_trash;
  actor uuid := kalmex_private.signed_in_person();
  worker boolean := kalmex_private.trusted_caller();
  counts jsonb := '{}';
  affected integer;
  queued integer;
  turn_ids uuid[];
  request_ids uuid[];
  job_ids uuid[];
  outbox_ids uuid[];
  paths text[];
begin
  if to_regprocedure('kalmex_private.chat_trash_access_ready()') is null then
    return jsonb_build_object('outcome', 'unavailable');
  end if;
  select * into entry from public.kalmex_chat_trash t where (t.user_id, t.chat_id) = (p_user, p_chat);
  if not found or (not worker and entry.author_id is distinct from actor)
     or (worker and entry.erase_after > now())
     or not exists (select 1 from public.workspaces where id = p_user and deleted_at is null) then
    return jsonb_build_object('outcome', 'not_found');
  end if;
  if entry.erased_at is not null then
    return jsonb_build_object('outcome', 'erased', 'id', p_chat);
  end if;
  begin
    perform 1 from public.kalmex_requests
      where user_id = p_user and conversation_id = p_chat order by id for no key update nowait;
    select array_agg(locked.id) into outbox_ids from (
      select o.id from public.kalmex_outbox o
      where o.user_id = p_user and kalmex_private.outbox_chat(p_user, o.job_id, o.payload) = p_chat
      order by o.id for no key update nowait
    ) locked;
    -- the chat's stated facts, which a fact forget deletes before it waits for the chat's requests: taken here
    -- (nowait), never waited for while the requests are held
    perform 1 from public.kalmex_stated_facts f
      where f.user_id = p_user and (f.source_thread_id = p_chat or f.source_turn_id in (
        select t.id from public.kalmex_chat_turns t where t.user_id = p_user and t.conversation_id = p_chat))
      order by f.id for no key update nowait;
    perform pg_advisory_xact_lock(hashtextextended(p_chat::text, 0));
    perform 1 from public.kalmex_requests
      where user_id = p_user and conversation_id = p_chat order by id for no key update nowait;
    perform 1 from public.kalmex_chat_turns
      where user_id = p_user and conversation_id = p_chat order by id for no key update nowait;
  exception when lock_not_available then
    return jsonb_build_object('outcome', 'busy');
  end;
  select * into entry from public.kalmex_chat_trash t where (t.user_id, t.chat_id) = (p_user, p_chat);
  if not found or (not worker and entry.author_id is distinct from actor) then
    return jsonb_build_object('outcome', 'not_found');
  end if;
  if entry.erased_at is not null then
    return jsonb_build_object('outcome', 'erased', 'id', p_chat);
  end if;
  if kalmex_private.chat_trash_blocker(p_user, p_chat) is not null or exists (
    select 1 from public.kalmex_outbox o where o.user_id = p_user and o.id = any(outbox_ids) and o.status = 'sending'
  ) then
    return jsonb_build_object('outcome', 'busy');
  end if;

  update public.kalmex_chat_trash set erase_started_at = clock_timestamp()
   where (user_id, chat_id) = (p_user, p_chat);
  perform set_config('kalmex.chat_erase', p_chat::text, true);
  select array_agg(id) into turn_ids from public.kalmex_chat_turns where user_id = p_user and conversation_id = p_chat;
  select array_agg(id) into request_ids from public.kalmex_requests where user_id = p_user and conversation_id = p_chat;
  select array_agg(id) into job_ids from public.kalmex_jobs where user_id = p_user and context->>'conversation_id' = p_chat::text;
  select array_agg('sources/' || p_user::text || '/' || sha256) into paths
    from public.kalmex_conversation_sources where user_id = p_user and conversation_id = p_chat;

  delete from public.kalmex_outbox where user_id = p_user and id = any(outbox_ids) and status = 'held';
  get diagnostics affected = row_count;
  update public.kalmex_outbox set payload = '{}', reason = '', error = '', dedupe_key = null
    where user_id = p_user and id = any(outbox_ids);
  get diagnostics queued = row_count;
  counts := counts || jsonb_build_object('kalmex_outbox', affected + queued);

  delete from public.kalmex_agent_schedules
    where user_id = p_user and (conversation_id = p_chat);
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_agent_schedules', affected);

  update public.kalmex_agent_receipts r
    set turn_id = null, request_id = null, summary = '', action = kind, part = '',
        detail = coalesce((
          select jsonb_object_agg(e.key, e.value) from jsonb_each(r.detail) e
           where e.key in ('cost_usd', 'count', 'input_tokens', 'output_tokens')
             and jsonb_typeof(e.value) = 'number'
        ), '{}'::jsonb)
    where user_id = p_user and (conversation_id = p_chat);
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_agent_receipts', affected);

  update public.kalmex_stated_facts set source_thread_id = null, source_turn_id = null, source_quote = '[forgotten]'
    where user_id = p_user and (source_thread_id = p_chat or source_turn_id = any(turn_ids));
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_stated_facts', affected);

  -- the conversation role's released holders name a request of this chat (no foreign key): they go with it
  delete from kalmex_private.front_released
    where user_id = p_user and request_id = any(request_ids);
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('front_released', affected);

  counts := counts || jsonb_build_object(
    'kalmex_request_answers', (select count(*) from public.kalmex_request_answers where request_id = any(request_ids)),
    'kalmex_request_outputs', (select count(*) from public.kalmex_request_outputs where request_id = any(request_ids)),
    'front_leases', (select count(*) from kalmex_private.front_leases where request_id = any(request_ids)),
    'kalmex_result_requests', (select count(*) from public.kalmex_result_requests where request_id = any(request_ids)),
    'kalmex_request_events', (select count(*) from public.kalmex_request_events where conversation_id = p_chat)
  );

  delete from public.kalmex_requests
    where user_id = p_user and (conversation_id = p_chat);
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_requests', affected);

  delete from public.kalmex_request_events
    where user_id = p_user and (conversation_id = p_chat);

  delete from public.kalmex_chat_approvals
    where user_id = p_user and (conversation_id = p_chat);
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_chat_approvals', affected);

  delete from public.kalmex_research_records
    where user_id = p_user and (conversation_id = p_chat);
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_research_records', affected);

  delete from public.kalmex_conversation_sources
    where user_id = p_user and (conversation_id = p_chat);
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_conversation_sources', affected);

  -- forget's records of the chat's readers: which of its requests and turns the model may not see, and
  -- which facts they read. They name only ids and a reader kind; their readers go with the chat, so they go too.
  delete from kalmex_private.model_hidden
    where user_id = p_user and conversation_id = p_chat;
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('model_hidden', affected);

  delete from kalmex_private.fact_trail
    where user_id = p_user and ((reader = 'request' and reader_id = any(request_ids))
      or (reader = 'turn' and reader_id in (
        select t.id from public.kalmex_chat_turns t where t.user_id = p_user and t.conversation_id = p_chat)));
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('fact_trail', affected);

  delete from public.kalmex_chat_turns
    where user_id = p_user and (conversation_id = p_chat);
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_chat_turns', affected);

  delete from public.kalmex_chat_directory
    where user_id = p_user and (id = p_chat);
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_chat_directory', affected);

  update public.kalmex_chat_sessions set note = '', context_summary = null
    where user_id = p_user and (id = p_chat);
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_chat_sessions', affected);

  update public.kalmex_jobs set request = '', context = jsonb_build_object('conversation_id', p_chat),
        progress = '{}', result = '{}', questions = '[]', action_receipts = '[]',
        external_receipt = '{}', failure_reason = '', last_error = '', paused_reason = '',
        schedule_key = null, period = null, worker_id = null
    where user_id = p_user and (id = any(job_ids));
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_jobs', affected);

  insert into public.kalmex_chat_blob_cleanup (user_id, path)
    select p_user, path from unnest(paths) path on conflict (path) do nothing;
  get diagnostics queued = row_count;
  counts := counts || jsonb_build_object('kalmex_chat_blob_cleanup', queued);
  insert into kalmex_private.chat_erase_files (user_id, chat_id, path)
    select user_id, p_chat, path from public.kalmex_chat_blob_cleanup
     where user_id = p_user and path = any(paths);
  get diagnostics queued = row_count;
  update public.kalmex_chat_trash set erased_at = clock_timestamp(), files_pending = queued
   where (user_id, chat_id) = (p_user, p_chat);
  insert into public.kalmex_chat_erase_log (user_id, chat_id, erased_by, counts)
    values (p_user, p_chat, actor, counts);
  perform set_config('kalmex.chat_erase', '', true);
  return jsonb_build_object('outcome', 'erased', 'id', p_chat);
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.settle_kalmex_usage(p_user uuid, p_id uuid, p_cost numeric, p_basis text, p_units jsonb, p_receipt jsonb, p_request_ref text, p_reason text, p_person uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  g public.kalmex_usage_ledger;
  details jsonb := coalesce(p_receipt, '{}'::jsonb);
begin
  if p_cost is null or p_cost < 0 or p_cost > 100000 or p_basis is null
     or p_basis not in ('measured', 'estimated') then
    raise exception 'invalid usage settlement' using errcode = '22023';
  end if;
  select * into g from public.kalmex_usage_ledger where id = p_id and user_id = p_user for update;
  if not found then return jsonb_build_object('outcome', 'unknown'); end if;
  perform kalmex_private.check_usage_actor(g, p_person);
  if g.status <> 'reserved' then
    if g.basis <> 'estimated' or p_basis <> 'measured'
       or (g.request_ref <> '' and g.request_ref is distinct from p_request_ref) then
      return jsonb_build_object('outcome', 'already', 'cost_usd', g.cost_usd, 'basis', g.basis);
    end if;
    details := details || jsonb_build_object('previous_estimate',
      jsonb_build_object('cost_usd', g.cost_usd, 'settled_at', g.settled_at));
  end if;
  if g.provider = 'local' and g.estimate_usd = 0 and p_cost <> 0 then
    raise exception 'invalid local cost' using errcode = '22023';
  end if;
  update public.kalmex_usage_ledger set status = 'settled', cost_usd = round(p_cost, 8), basis = p_basis,
    units = coalesce(p_units, '{}'::jsonb), receipt = details,
    request_ref = left(coalesce(p_request_ref, ''), 200), reason = left(coalesce(p_reason, ''), 300),
    settled_at = clock_timestamp()
  where id = p_id and user_id = p_user;
  return jsonb_build_object('outcome', 'settled', 'cost_usd', round(p_cost, 8), 'basis', p_basis);
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.usage_reserve_own(p_user uuid, p_id uuid, p_provider text, p_model text, p_feature text, p_specialist text, p_build text, p_optional boolean, p_estimate numeric, p_input_estimate numeric, p_default_cap numeric, p_ttl_seconds integer DEFAULT 600, p_attempt integer DEFAULT 1)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  v_out jsonb;
  v_provider text;
  g public.kalmex_usage_ledger;
begin
  -- the provider is the model's own (its prefix row), not the caller's free text
  select x.provider into v_provider from kalmex_private.provider_prefixes x
   where left(coalesce(p_model, ''), length(x.prefix)) = x.prefix order by length(x.prefix) desc limit 1;
  v_out := kalmex_private.reserve_kalmex_usage(p_user, p_id, coalesce(v_provider, p_provider), p_model, p_feature,
    p_specialist, p_build, p_optional, p_estimate, p_input_estimate, p_default_cap, p_ttl_seconds, p_attempt);
  if v_out ->> 'outcome' = 'replay' then
    select * into g from public.kalmex_usage_ledger x where x.id = p_id;
    if g.user_id is distinct from p_user then
      raise exception 'not found in this business' using errcode = '42501';
    end if;
    if g.status <> 'reserved' or g.build <> left(coalesce(p_build, ''), 200) then
      raise exception 'This call was already ended' using errcode = '55000', hint = 'closed';
    end if;
  end if;
  return v_out;
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.kalmex_brain_stats(p_user uuid, p_from date, p_to date)
 RETURNS jsonb
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
 SET plan_cache_mode TO 'force_custom_plan'
AS $$
declare
  v_zone text;
  v_caller uuid := auth.uid();
  v_small constant int := 3;
  v_start timestamptz;
  v_end timestamptz;
  result jsonb;
begin
  if not kalmex_private.sees_business_totals(p_user) then
    raise exception 'workspace access denied' using errcode = '42501';
  end if;
  -- infinite dates fall outside the bounds; nothing is subtracted before they are refused (22023, never 22008)
  if p_from is null or p_to is null or p_from < date '0001-01-01' or p_to > date '9999-12-31' or p_to < p_from then
    raise exception 'bad range' using errcode = '22023';
  end if;
  if p_to - p_from > 91 then
    raise exception 'bad range' using errcode = '22023';
  end if;
  v_zone := kalmex_private.workspace_zone(p_user);
  -- a UTC window one day wider than the range on each side (every zone lies within it), for the time indexes
  v_start := (p_from - 1)::timestamp at time zone interval '0 hours';
  v_end := (p_to + 2)::timestamp at time zone interval '0 hours';
  with source as (
    select 'new'::text flow, day.d, r.outcome,
      v_caller is not null and r.author_id = v_caller own,
      case when jsonb_typeof(r.timing->'first_words') = 'number' then (r.timing->'first_words')::float8 end fw,
      case when jsonb_typeof(r.timing->'committed') = 'number' then (r.timing->'committed')::float8 end cm,
      case when jsonb_typeof(r.timing->'client_free') = 'number' then (r.timing->'client_free')::float8 end cf,
      case when jsonb_typeof(r.timing->'auth') = 'number' then (r.timing->'auth')::float8 end au,
      case when jsonb_typeof(r.timing->'begin') = 'number' then (r.timing->'begin')::float8 end bg,
      case when jsonb_typeof(r.timing->'snapshot') = 'number' then (r.timing->'snapshot')::float8 end sn,
      case when jsonb_typeof(r.timing->'prompt') = 'number' then (r.timing->'prompt')::float8 end pr,
      case when jsonb_typeof(r.timing->'pool_wait') = 'number' then (r.timing->'pool_wait')::float8 end pw,
      case when jsonb_typeof(r.timing->'model_start') = 'number' then (r.timing->'model_start')::float8 end ms,
      case when jsonb_typeof(r.timing->'first_token') = 'number' then (r.timing->'first_token')::float8 end ft,
      case when jsonb_typeof(r.timing->'outcome') = 'number' then (r.timing->'outcome')::float8 end oc,
      (coalesce(r.routing->>'reason', '') = 'stepped_up_rule')::int rule,
      (coalesce(r.routing->>'reason', '') = 'stepped_up_unsure')::int unsure,
      (coalesce(r.routing->>'reason', '') = 'fallback')::int fallback,
      (r.timing ? 'lookup_round')::int lookup,
      case when r.timing ? 'cold' then (r.timing->'cold' = 'true'::jsonb)::int end cold,
      coalesce(r.timing->'recall_skipped' = 'true'::jsonb, false)::int recall,
      (r.state = 'failed')::int failed,
      case when a.request_id is not null then (a.notes is not null and a.notes <> '[]'::jsonb)::int end note,
      money.cost
    from public.kalmex_requests r
    -- the business's day (the database's one rule, kalmex_private.local_day), once per request (offset 0 keeps it a
    -- column instead of a copy in every filter)
    cross join lateral (select kalmex_private.local_day(r.created_at, v_zone) d offset 0) day
    left join public.kalmex_request_answers a on a.request_id = r.id and a.user_id = p_user and a.written_by = 'conversation'
    left join lateral (select sum(l.cost_usd) cost from public.kalmex_usage_ledger l
      where l.user_id = p_user and l.build <> '' and l.build = 'turn:' || r.id::text and l.status in ('settled','expired')) money on true
    where r.user_id = p_user and r.routing ? 'conversation'
      and r.created_at >= v_start and r.created_at < v_end and day.d between p_from and p_to
    union all
    select 'old', day.d, null,
      v_caller is not null and t.author_id = v_caller,
      coalesce(case when jsonb_typeof(t.metrics#>'{stages,first_text_ms}') = 'number' then (t.metrics#>'{stages,first_text_ms}')::float8 end,
               case when jsonb_typeof(t.metrics->'first_text_server_ms') = 'number' then (t.metrics->'first_text_server_ms')::float8 end),
      coalesce(case when jsonb_typeof(t.metrics#>'{stages,done_shown_ms}') = 'number' then (t.metrics#>'{stages,done_shown_ms}')::float8 end,
               case when jsonb_typeof(t.metrics#>'{stages,total_ms}') = 'number' then (t.metrics#>'{stages,total_ms}')::float8 end,
               case when jsonb_typeof(t.metrics->'total_ms') = 'number' then (t.metrics->'total_ms')::float8 end),
      null, null, null, null, null, null, null, null, null,
      null, null, null, null, null, null, (t.status = 'failed')::int, null,
      case when jsonb_typeof(t.metrics->'estimated_cost_usd') = 'number' then (t.metrics->'estimated_cost_usd')::numeric end
    from public.kalmex_chat_turns t
    cross join lateral (select kalmex_private.local_day(t.created_at, v_zone) d offset 0) day
    where t.user_id = p_user and t.status in ('done','failed')
      and t.created_at >= v_start and t.created_at < v_end and day.d between p_from and p_to
      and not exists (select 1 from public.kalmex_requests r where r.user_id = p_user and r.id = t.id and r.routing ? 'conversation')
  ), cells as (
    -- the outcome labels a request's cells; no request is copied per label
    select s.*, case when s.flow = 'new' and s.outcome in ('answer','ask','cannot') then s.outcome end o
    from source s
  ), totals as (
    -- one pass for the range and day rows of every label; a percentile is percentile_disc (a measured value)
    select flow, case when grouping(d) = 0 then d end bucket,
      case when grouping(o) = 0 then o else 'all' end label, count(*) n,
      jsonb_build_object(
        'count', count(*), 'usd_total', round(sum(cost), 6), 'usd_mean', round(avg(cost), 6),
        'first_words', percentile_disc(array[.5, .9]) within group (order by fw),
        'complete', percentile_disc(array[.5, .9]) within group (order by cm),
        'composer_free', percentile_disc(array[.5, .9]) within group (order by cf),
        'auth', percentile_disc(array[.5, .9]) within group (order by au),
        'begin', percentile_disc(array[.5, .9]) within group (order by bg),
        'snapshot', percentile_disc(array[.5, .9]) within group (order by sn),
        'prompt', percentile_disc(array[.5, .9]) within group (order by pr),
        'pool_wait', percentile_disc(array[.5, .9]) within group (order by pw),
        'model_start', percentile_disc(array[.5, .9]) within group (order by ms),
        'first_token', percentile_disc(array[.5, .9]) within group (order by ft),
        'outcome', percentile_disc(array[.5, .9]) within group (order by oc),
        'stepped_rule_share', round(avg(rule), 4), 'stepped_unsure_share', round(avg(unsure), 4),
        'fallback_share', round(avg(fallback), 4), 'lookup_share', round(avg(lookup), 4),
        'cold_share', round(avg(cold), 4), 'recall_skipped_share', round(avg(recall), 4),
        'failed_share', round(avg(failed), 4), 'note_share', round(avg(note), 4)) figures,
      -- per figure: how many requests of other people hold the value it is computed from (its own denominator)
      jsonb_build_object(
        'requests', count(*) filter (where not own), 'cold', count(cold) filter (where not own),
        'answers', count(note) filter (where not own),
        'costed', count(cost) filter (where not own),
        'first_words', count(fw) filter (where not own), 'complete', count(cm) filter (where not own),
        'composer_free', count(cf) filter (where not own), 'auth', count(au) filter (where not own),
        'begin', count(bg) filter (where not own), 'snapshot', count(sn) filter (where not own),
        'prompt', count(pr) filter (where not own), 'pool_wait', count(pw) filter (where not own),
        'model_start', count(ms) filter (where not own), 'first_token', count(ft) filter (where not own),
        'outcome', count(oc) filter (where not own)) others
    from cells group by grouping sets ((flow), (flow, d), (flow, o), (flow, o, d))
    having grouping(o) = 1 or o is not null
  ), filled as (
    select flow, bucket, label, n, figures, others from totals union all
    select f.flow, null::date, 'all', 0, jsonb_build_object('count', 0), '{}'::jsonb
    from (values ('new'), ('old')) f(flow)
    where not exists (select 1 from totals t where t.flow = f.flow and t.bucket is null and t.label = 'all')
  ), keys (key, den, pos) as (
    -- every figure of stats_keys.json in its order, the requests it is computed over, and which percentile it is;
    -- count and usd_total follow the cell (owners and admins see the count and cost of every piece of work)
    values ('count', null, null), ('first_words_ms_p50', 'first_words', 0), ('first_words_ms_p90', 'first_words', 1),
      ('complete_ms_p50', 'complete', 0), ('complete_ms_p90', 'complete', 1),
      ('composer_free_ms_p50', 'composer_free', 0), ('composer_free_ms_p90', 'composer_free', 1),
      ('auth_ms_p50', 'auth', 0), ('auth_ms_p90', 'auth', 1), ('begin_ms_p50', 'begin', 0), ('begin_ms_p90', 'begin', 1),
      ('snapshot_ms_p50', 'snapshot', 0), ('snapshot_ms_p90', 'snapshot', 1), ('prompt_ms_p50', 'prompt', 0),
      ('prompt_ms_p90', 'prompt', 1), ('pool_wait_ms_p50', 'pool_wait', 0), ('pool_wait_ms_p90', 'pool_wait', 1),
      ('model_start_ms_p50', 'model_start', 0), ('model_start_ms_p90', 'model_start', 1),
      ('first_token_ms_p50', 'first_token', 0), ('first_token_ms_p90', 'first_token', 1),
      ('outcome_ms_p50', 'outcome', 0), ('outcome_ms_p90', 'outcome', 1),
      ('stepped_rule_share', 'requests', null), ('stepped_unsure_share', 'requests', null),
      ('fallback_share', 'requests', null), ('lookup_share', 'requests', null), ('cold_share', 'cold', null),
      ('recall_skipped_share', 'requests', null), ('failed_share', 'requests', null), ('note_share', 'answers', null),
      ('work_done_ms_p50', 'work_done', 0), ('work_done_ms_p90', 'work_done', 1),
      ('work_stopped_share', 'work', null), ('work_failed_share', 'work', null),
      ('usd_total', null, null), ('usd_mean', 'costed', null)
  ), shaped as (
    select flow, bucket, label, jsonb_build_object('flow', flow, 'day', bucket, 'outcome', label, 'small', n between 1 and 2) ||
      (select jsonb_object_agg(k.key, case
          when k.den is null then coalesce(figures->k.key, 'null'::jsonb)
          when n between 1 and 2 then 'null'::jsonb
          when coalesce((others->>k.den)::int, 0) between 1 and v_small - 1 then 'null'::jsonb
          when k.pos is not null then coalesce(to_jsonb(round((figures->k.den->>k.pos)::numeric)), 'null'::jsonb)
          else coalesce(figures->k.key, 'null'::jsonb) end) from keys k) body
    from filled
  ) select jsonb_build_object('from', p_from, 'to', p_to, 'rows', jsonb_agg(body order by
    case flow when 'new' then 0 else 1 end, bucket nulls first,
    array_position(array['all','answer','ask','cannot'], label))) into result from shaped;
  return result;
end;
$$;

CREATE OR REPLACE FUNCTION kalmex_private.kalmex_chat_approval_propose_v2(p_user uuid, p_conversation uuid, p_turn uuid, p_kind text, p_title text, p_summary text, p_payload jsonb, p_expires_seconds integer)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public'
AS $$
declare
  v_author uuid;
  a kalmex_chat_approvals;
begin
  select d.author_id into v_author from kalmex_chat_directory d where d.id = p_conversation and d.user_id = p_user;
  if v_author is null then
    raise exception 'Conversation unavailable';
  end if;
  if p_turn is not null and not exists (select 1 from kalmex_chat_turns t
                                        where t.id = p_turn and t.user_id = p_user and t.conversation_id = p_conversation) then
    raise exception 'Message unavailable';
  end if;
  if p_expires_seconds is null or p_expires_seconds < 60 or p_expires_seconds > 604800 then
    raise exception 'An approval expires between one minute and seven days';
  end if;
  insert into kalmex_chat_approvals (user_id, conversation_id, turn_id, author_id, kind, title, summary, payload, expires_at)
  values (p_user, p_conversation, p_turn, v_author, p_kind, p_title, coalesce(p_summary, ''),
          coalesce(p_payload, '{}'::jsonb), now() + make_interval(secs => p_expires_seconds))
  returning * into a;
  return to_jsonb(a) - 'claim';
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.forget_begin(p_user uuid, p_person uuid, p_roots uuid[])
 RETURNS uuid
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  v_facts uuid[];
  f kalmex_private.forgets;
begin
  perform pg_advisory_xact_lock(hashtextextended('stated_facts:' || p_user::text, 0));
  v_facts := kalmex_private.forget_fact_ids(p_user, p_person, p_roots);
  perform kalmex_private.require_fact_erase(p_user, p_person, v_facts);
  insert into kalmex_private.forgets(user_id, person_id, roots, facts, first_stated_at, r5_request_ids)
  select p_user, p_person, p_roots, v_facts,
    (select min(x.stated_at) from public.kalmex_stated_facts x
     where x.id = any(v_facts) and x.user_id = p_user),
    array(
      select q.id from public.kalmex_requests q
      where q.user_id = p_user and q.state = 'received'
        and q.conversation_id in (select kalmex_private.chats_readable_by(p_user, p_person))
        and exists (select 1 from public.kalmex_stated_facts x
                    where x.user_id = p_user and x.id = any(v_facts)
                      and kalmex_private.fact_seen_by(p_user, q.author_id, x))
    )
  returning * into f;
  perform kalmex_private.forget_provenance(f, true);
  return f.id;
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.kalmex_request_begin(p_user uuid, p_conversation uuid, p_request uuid, p_message text, p_origin text, p_origin_ref uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  r public.kalmex_requests;
  v_origin text := coalesce(nullif(p_origin, ''), 'person');
  v_author uuid;
  v_person uuid;
  v_seq bigint;
  v_event bigint;
  v_stale uuid;
  v_writer text;
begin
  if p_request is null or p_conversation is null then
    raise exception 'A request needs its id and its chat' using errcode = '22023';
  end if;
  -- the request itself (a replay updates it) and the origin request (key share: the new
  -- request and its event name it) before the chat's lock
  perform 1 from public.kalmex_requests q where q.id = p_request for no key update;
  perform 1 from public.kalmex_requests q where q.id = p_origin_ref and q.user_id = p_user for key share;
  perform pg_advisory_xact_lock(hashtextextended(p_conversation::text, 0));
  select * into r from public.kalmex_requests q where q.id = p_request;
  if found then
    if r.user_id <> p_user or r.conversation_id <> p_conversation or r.message <> p_message or r.origin <> v_origin then
      raise exception 'Message identity conflict' using errcode = '23505';
    end if;
    -- The same message again (the screen's outbox sends it again when it got no answer). Its first begin may have been
    -- stored while its reply was lost, so no writer was ever started: a request still waiting for its words is taken
    -- over here when no writer saved to it since it was taken (live_at, the 0.3 s saves and 5 s heartbeat) within 3 s
    -- of being taken, or none saved for 12 s ('yours': the caller starts the one writer). A writer that saves is
    -- 'alive'; one taken less than 3 s ago that has not saved yet is 'pending' (the caller asks to be sent again).
    -- Under the chat's lock, so two replays never both take it; the one answer of the request is the record's anyway.
    if r.state = 'received' then
      v_writer := case
        when r.live_at is not null and r.live_at >= r.writer_at and r.live_at > now() - interval '12 seconds' then 'alive'
        when r.writer_at > now() - interval '3 seconds' then 'pending'
        else 'yours' end;
      if v_writer = 'yours' then
        update public.kalmex_requests set writer_at = now() where id = r.id;
      end if;
    end if;
    return jsonb_build_object('replay', true, 'request_id', r.id, 'seq', r.seq, 'state', r.state, 'writer', v_writer);
  end if;
  if exists (select 1 from public.kalmex_chat_turns t where t.id = p_request) then
    raise exception 'Message identity conflict' using errcode = '23505';
  end if;
  select s.author_id into v_author from public.kalmex_chat_sessions s where s.id = p_conversation and s.user_id = p_user;
  if not found then
    raise exception 'Conversation unavailable' using errcode = '42501';
  end if;
  v_person := coalesce(kalmex_private.signed_in_person(), v_author);
  if v_person is null then
    raise exception 'A request needs its author' using errcode = '42501';
  end if;
  if v_origin not in ('person', 'retry') then
    raise exception 'A request comes from a person or a retry' using errcode = '22023';
  end if;
  if (v_origin = 'person') <> (p_origin_ref is null) then
    raise exception 'A retry names the request it belongs to' using errcode = '22023';
  end if;
  if p_origin_ref is not null and not exists (select 1 from public.kalmex_requests q
      where q.id = p_origin_ref and q.user_id = p_user and q.conversation_id = p_conversation) then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  -- a request whose writer is gone (nothing saved for 45 s: the words or the 5 s heartbeat) no longer holds the chat:
  -- it failed, its turn says so and the screen offers Retry. A row locked right now has a writer after all (it is
  -- answering it): it is skipped, never waited for, since that writer takes the chat's lock after its row (the other
  -- order would deadlock)
  for v_stale in select q.id from public.kalmex_requests q
      where q.conversation_id = p_conversation and q.user_id = p_user and q.state = 'received'
        and greatest(q.live_at, q.writer_at) < now() - interval '45 seconds'
      for no key update skip locked loop
    update public.kalmex_requests set state = 'failed', finished_at = now(), live_part = null, live_text = null,
      failure = jsonb_build_object('code', 'writer_gone', 'plain_key', 'failed')
    where id = v_stale;
    perform kalmex_private.request_mirror(p_user, v_stale, null, null);
    perform kalmex_private.request_event_append(p_user, p_conversation, v_stale, 'request.state',
      jsonb_build_object('state', 'failed', 'failure', jsonb_build_object('code', 'writer_gone', 'plain_key', 'failed')));
  end loop;
  if (select count(*) from public.kalmex_requests q where q.conversation_id = p_conversation and q.state = 'received') >= 4 then
    raise exception 'busy' using errcode = '53400', hint = 'busy';
  end if;
  select coalesce(max(q.seq), 0) + 1 into v_seq from public.kalmex_requests q where q.conversation_id = p_conversation;
  insert into public.kalmex_chat_turns (id, user_id, conversation_id, message, status, author_id)
  values (p_request, p_user, p_conversation, p_message, 'working', v_person);
  insert into public.kalmex_requests (id, user_id, conversation_id, author_id, seq, origin, origin_ref, message)
  values (p_request, p_user, p_conversation, v_person, v_seq, v_origin, p_origin_ref, p_message);
  v_event := kalmex_private.request_event_append(p_user, p_conversation, p_request, 'request.received',
    jsonb_build_object('author_id', v_person, 'message', kalmex_private.event_text(p_message), 'origin', v_origin,
                       'origin_ref', p_origin_ref, 'request_seq', v_seq));
  -- the state and whether an earlier request of the chat still waits for its words and is alive (saved to in the last
  -- 45 s), so the writer needs no second read before it starts
  return jsonb_build_object('request_id', p_request, 'seq', v_seq, 'event_seq', v_event, 'state', 'received',
    'writer', 'yours',
    'earlier_waiting', exists (select 1 from public.kalmex_requests q
      where q.conversation_id = p_conversation and q.user_id = p_user and q.state = 'received' and q.seq < v_seq
        and greatest(q.live_at, q.writer_at) > now() - interval '45 seconds'));
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.question_receipt(data jsonb)
 RETURNS jsonb
 LANGUAGE sql
 IMMUTABLE
 SET search_path TO ''
AS $$
  select data || jsonb_build_object('form',null,'cannot',null,'option','','outputs','[]'::jsonb,'links','[]'::jsonb) ||
    jsonb_build_object('text','A saved fact was forgotten','text_chars',length('A saved fact was forgotten'),
                       'notes','[]'::jsonb)
$$;

CREATE OR REPLACE FUNCTION kalmex_private.record_insert_only()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
begin
  if tg_op = 'DELETE' and current_setting('kalmex.chat_erase', true) = old.conversation_id::text
     and exists (
       select 1 from public.kalmex_chat_trash t where (t.user_id, t.chat_id) = (old.user_id, old.conversation_id)
         and t.erase_started_at is not null and t.erased_at is null
     ) then
    return old;
  end if;
  if tg_op = 'UPDATE' then
    if tg_table_name='kalmex_request_answers' then
      if kalmex_private.question_forgotten(old.user_id,old.notes)
         and new.text='A saved fact was forgotten' and new.notes='[{"forgotten":true}]' and new.links='[]'
         and new.form is null and new.cannot is null and new.option=''
         and (to_jsonb(new) - array['text','notes','links','form','cannot','option']) =
             (to_jsonb(old) - array['text','notes','links','form','cannot','option']) then
        return new;
      end if;
    elsif tg_table_name='kalmex_request_events' then
      if old.type='request.received' and new.data=jsonb_set(old.data,'{message}','null')
         and (to_jsonb(new)-'data')=(to_jsonb(old)-'data')
         and exists (select 1 from kalmex_private.forget_removals r
                     where r.request_id=old.request_id and r.user_id=old.user_id
                       and r.transaction_id=pg_current_xact_id()) then
        return new;
      end if;
      if old.type='answer.committed' and kalmex_private.question_forgotten(old.user_id,old.data->'notes')
         and new.data=kalmex_private.question_receipt(old.data)
         and (to_jsonb(new)-'data')=(to_jsonb(old)-'data') then
        return new;
      end if;
    end if;
    raise exception '% rows are never changed', tg_table_name using errcode = '42501';
  end if;
  if tg_table_name = 'kalmex_request_events' then
    if exists (select 1 from public.kalmex_chat_sessions s where s.id = old.conversation_id)
       and (old.request_id is null or exists (select 1 from public.kalmex_requests q where q.id = old.request_id)) then
      raise exception 'events are removed only with their chat' using errcode = '42501';
    end if;
  elsif exists (select 1 from public.kalmex_requests q where q.id = old.request_id) then
    raise exception '% rows are removed only with their request', tg_table_name using errcode = '42501';
  end if;
  return old;
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.request_mirror(p_user uuid, p_request uuid, p_failed_words text, p_metrics jsonb)
 RETURNS void
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  r public.kalmex_requests;
  v_answer text;
  v_reply text;
begin
  select * into r from public.kalmex_requests q where q.id = p_request and q.user_id = p_user;
  select a.text into v_answer from public.kalmex_request_answers a where a.request_id = p_request;
  v_reply := case
    when v_answer is not null then v_answer
    else coalesce(nullif(btrim(p_failed_words), ''), 'This reply did not finish. Your message is saved.') end;
  update public.kalmex_chat_turns t set
    status = case when r.state = 'received' then 'working' when r.state = 'failed' then 'failed' else 'done' end,
    reply = case when r.state = 'received' then t.reply else v_reply end,
    metrics = case when p_metrics is not null and jsonb_typeof(p_metrics) = 'object' then p_metrics else t.metrics end
  where t.id = p_request and t.user_id = p_user;
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.request_one_question_round()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  r public.kalmex_requests;
  v_kind text;
  v_form jsonb;
  v_by text;
begin
  if new.kind <> 'ask' or new.written_by <> 'conversation' or new.form is null then
    return new;
  end if;
  select * into r from public.kalmex_requests q where q.id = new.request_id and q.user_id = new.user_id;
  if not found then
    return new;                                   -- the answer's own rules refuse it
  end if;
  -- the newest earlier request of this person in this chat, with its answer if it has one yet (none: nothing asked)
  select a.kind, a.form, a.written_by into v_kind, v_form, v_by
  from public.kalmex_requests p
  left join public.kalmex_request_answers a on a.request_id = p.id and a.user_id = p.user_id
  where p.user_id = r.user_id and p.conversation_id = r.conversation_id and p.author_id = r.author_id
    and p.seq < r.seq
  order by p.seq desc
  limit 1;
  if v_kind = 'ask' and v_by = 'conversation' and v_form is not null then
    raise exception 'One round of questions: this request answers a question already'
      using errcode = '55000', hint = 'one_round';
  end if;
  return new;
end $$;

CREATE OR REPLACE FUNCTION public.kalmex_open_items_delivery(p_user uuid, p_chat uuid, p_request uuid, p_mode text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  v_me uuid := kalmex_private.signed_in_person();
  v_now timestamptz := clock_timestamp();
  v_empty constant jsonb := '{"items":[],"more":0}'::jsonb;
  v_items jsonb;
  v_count integer;
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_chat_directory', 'id', array[p_chat::text]);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_requests', 'id', array[p_request::text]);
  if v_me is null or p_mode is null or p_mode not in ('claim', 'check', 'dismiss') or not exists (
    select 1 from public.kalmex_requests q
    join kalmex_private.chats_readable_by(p_user, v_me) c(id) on c.id = q.conversation_id
    where q.id = p_request and q.conversation_id = p_chat and q.user_id = p_user
      and q.author_id = v_me
  ) then return v_empty;
  end if;

  if p_mode = 'dismiss' then
    update kalmex_private.open_item_delivery
    set dismissed_at = v_now
    where person_id = v_me and user_id = p_user and display_request = p_request;
    return v_empty;
  end if;

  if p_mode = 'claim' then
    -- Decide the trigger from persisted message time and sequence, never from the client's clock.
    if not exists (
      select 1 from public.kalmex_requests q
      where q.id = p_request and q.origin = 'person'
        and q.answered_at >= v_now - interval '90 seconds'
        and not kalmex_private.model_request_hidden(p_user, q.id)
        and not exists (
          select 1 from public.kalmex_requests prior
          where prior.conversation_id = p_chat and prior.user_id = p_user and prior.seq < q.seq
            and prior.created_at > q.created_at - interval '4 hours'
        )
    ) then return v_empty;
    end if;

    if not pg_try_advisory_xact_lock(hashtextextended('open-items:' || v_me::text, 0)) then return v_empty; end if;
    if exists (
      select 1 from kalmex_private.open_item_delivery d
      where d.person_id = v_me and (d.display_request = p_request or d.shown_at > v_now - interval '10 seconds')
    ) then return v_empty;
    end if;
  end if;

  with ranked as (
    select i.*, d.display_request = p_request and (d.dismissed_at is null or d.dismissed_at < d.shown_at) as in_line
    from kalmex_private.open_items(p_user) i
    left join kalmex_private.open_item_delivery d
      on d.person_id = v_me and d.user_id = p_user and d.item_id = i.id and d.item_kind = i.kind
    where i.chat_id <> p_chat and (
      (d.display_request = p_request and (d.dismissed_at is null or d.dismissed_at < d.shown_at) and p_mode = 'check')
      or ((d.shown_at is null or d.shown_at <= v_now - interval '24 hours')
           and (d.dismissed_at is null or i.expires_at < v_now + interval '24 hours'))
    )
  ), chosen as (
    select * from ranked where p_mode = 'claim' or in_line
    order by expires_at nulls last, (kind = 'not_confirmed') desc, since_at, id limit 2
  )
  select coalesce((select jsonb_agg(to_jsonb(c) - 'in_line' order by c.expires_at nulls last,
                     (c.kind = 'not_confirmed') desc, c.since_at, c.id) from chosen c), '[]'::jsonb),
         (select count(*) from ranked)
  into v_items, v_count;

  -- a read slower than the backend waits (open_items.DELIVERY_SECONDS, 2 s) is not recorded as shown
  if jsonb_array_length(v_items) = 0 or clock_timestamp() >= v_now + interval '1500 milliseconds'
    then return v_empty;
  end if;

  if p_mode = 'claim' then
    insert into kalmex_private.open_item_delivery (user_id, person_id, item_kind, item_id, display_request, shown_at)
    select p_user, v_me, i.kind, i.id, p_request, v_now
    from jsonb_to_recordset(v_items) i(id uuid, kind text)
    on conflict (person_id, user_id, item_kind, item_id)
    do update set display_request = excluded.display_request, shown_at = excluded.shown_at;
  end if;
  return jsonb_build_object('items', v_items, 'more', greatest(0, v_count - jsonb_array_length(v_items)));
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.kalmex_request_live(p_user uuid, p_request uuid, p_part text, p_text text, p_by text, p_lease uuid, p_attempt integer DEFAULT NULL::integer)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  r public.kalmex_requests;
  v_gen integer;
  v_state text;
begin
  if p_part is distinct from 'answer' then
    raise exception 'The live part is the answer' using errcode = '22023';
  end if;
  if p_by is null or p_by <> 'conversation' then
    raise exception 'Leased live words are the conversation''s' using errcode = '22023';
  end if;
  if p_attempt is not null and p_attempt not between 1 and 3 then
    raise exception 'An attempt is 1 to 3' using errcode = '22023';
  end if;
  r := kalmex_private.request_for_front(p_user, p_request, p_lease);
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  select l.generation into v_gen from kalmex_private.front_leases l where l.request_id = r.id;
  update public.kalmex_requests q set live_part = p_part, live_text = left(coalesce(p_text, ''), 200000), live_at = now(),
    live_attempt = p_attempt, live_generation = v_gen
  where q.id = p_request and q.user_id = p_user and q.state = 'received' and q.outcome is null
    and not (q.live_generation is not distinct from v_gen and coalesce(q.live_attempt, 0) > coalesce(p_attempt, 0))
  returning q.state into v_state;
  return jsonb_build_object('saved', v_state is not null, 'state', v_state);
end $$;

CREATE OR REPLACE FUNCTION public.kalmex_mind_answered(p_user uuid, p_question uuid, p_request uuid) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  r public.kalmex_requests;
begin
  perform kalmex_private.require_workspace_access(p_user);
  select * into r from public.kalmex_requests q where q.id = p_request and q.user_id = p_user;
  if not found or not exists (select 1 from public.kalmex_requests q where q.id = p_question and q.user_id = p_user) then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  perform pg_advisory_xact_lock(hashtextextended(r.conversation_id::text, 0));
  if not exists (select 1 from public.kalmex_requests q join public.kalmex_request_answers a on a.request_id = q.id
                 where q.id = p_question and q.conversation_id = r.conversation_id and q.author_id = r.author_id
                   and q.seq < r.seq and a.form is not null)
     -- one answer stands; one that failed before any outcome did nothing, so the next message answers the question
     or exists (select 1 from public.kalmex_request_events e
                left join public.kalmex_requests b on b.id::text = e.data ->> 'by_request_id' and b.user_id = e.user_id
                where e.conversation_id = r.conversation_id and e.request_id = p_question and e.type = 'form.answered'
                  and (b.id = r.id or (b.state = 'failed' and b.outcome is null) is not true)) then
    return false;
  end if;
  perform kalmex_private.request_event_append(p_user, r.conversation_id, p_question, 'form.answered',
    jsonb_build_object('form_request_id', p_question, 'by_request_id', p_request));
  return true;
end $$;

revoke all on function kalmex_private.kalmex_actions_registry_v4(uuid, timestamp with time zone, timestamp with time zone, integer, jsonb, boolean, uuid[]) from public, anon, authenticated, service_role;
revoke all on function kalmex_private.kalmex_request_outcome_v4(uuid, uuid, jsonb, uuid) from public, anon, authenticated, service_role;
revoke all on function kalmex_private.kalmex_request_receipt_record(uuid, uuid, uuid, uuid, uuid, text, jsonb) from public, anon, authenticated, service_role;
revoke all on function public.kalmex_actions_registry_v4(uuid, timestamp with time zone, timestamp with time zone, integer, jsonb, boolean, uuid[]) from public, anon, authenticated;
grant execute on function public.kalmex_actions_registry_v4(uuid, timestamp with time zone, timestamp with time zone, integer, jsonb, boolean, uuid[]) to authenticated, service_role;
revoke all on function public.kalmex_request_outcome_v4(uuid, uuid, jsonb, uuid) from public, anon, authenticated;
grant execute on function public.kalmex_request_outcome_v4(uuid, uuid, jsonb, uuid) to authenticated, service_role;
revoke all on function public.kalmex_request_receipt_record(uuid, uuid, uuid, uuid, uuid, text, jsonb) from public, anon, authenticated;
grant execute on function public.kalmex_request_receipt_record(uuid, uuid, uuid, uuid, uuid, text, jsonb) to service_role;

-- ------------------------------------------------------------------ the lists of places where a chat leaves words, and of what an open page hears

delete from kalmex_private.chat_erase_sources s where format('%I.%I', s.schema_name, s.table_name) = any(array[
        'kalmex_private.chat_limits', 'public.kalmex_job_actions', 'public.kalmex_work_items', 'public.kalmex_work_plans',
        'public.kalmex_work_settings', 'public.kalmex_work_steps', 'kalmex_private.leases', 'kalmex_private.work_actions',
        'kalmex_private.work_calls', 'kalmex_private.work_estimate_floor', 'kalmex_private.work_item_numbers', 'kalmex_private.work_reservations',
        'kalmex_private.work_secrets'
    ]) or (s.table_name = 'kalmex_request_answers' and s.column_name in ('checked_by', 'control'))
    or (s.table_name = 'kalmex_requests' and s.column_name = 'ack');
delete from kalmex_private.word_places s where format('%I.%I', s.schema_name, s.table_name) = any(array[
        'kalmex_private.chat_limits', 'public.kalmex_job_actions', 'public.kalmex_work_items', 'public.kalmex_work_plans',
        'public.kalmex_work_settings', 'public.kalmex_work_steps', 'kalmex_private.leases', 'kalmex_private.work_actions',
        'kalmex_private.work_calls', 'kalmex_private.work_estimate_floor', 'kalmex_private.work_item_numbers', 'kalmex_private.work_reservations',
        'kalmex_private.work_secrets'
    ]);
update kalmex_private.word_places s set columns = array_remove(array_remove(s.columns, 'ack'), 'control')
    where s.schema_name = 'public' and s.table_name in ('kalmex_requests', 'kalmex_request_answers');
delete from kalmex_private.live_sources where (source, kind) in (
    ('work.created', 'work.items'), ('work.planned', 'work.items'), ('work.step', 'work.items'), ('work.state', 'work.items'), ('work.state', 'costs.charges'),
    ('plan.proposed', 'work.items'), ('plan.proposed', 'actions.waiting'), ('plan.decided', 'work.items'), ('plan.decided', 'actions.waiting'),
    ('approval.opened', 'work.items'), ('approval.decided', 'work.items'));

-- ------------------------------------------------------------------ what leaves

drop trigger work_refuse_forgotten_approval on public.kalmex_chat_approvals;
drop trigger work_card_link on public.kalmex_chat_approvals;
drop trigger kalmex_request_events_cost_basis on public.kalmex_request_events;
drop trigger kalmex_request_events_item_number on public.kalmex_request_events;
drop trigger work_state_cards on public.kalmex_request_events;
drop trigger customer_action on public.kalmex_customers;
drop trigger task_action on public.tasks;
drop policy work_item_handles_hidden on public.kalmex_jobs;

alter table public.kalmex_agent_receipts drop column work_item_id, drop column step_id;
alter table public.kalmex_chat_approvals drop column work_item_id;
alter table public.kalmex_request_answers
    drop constraint kalmex_request_answers_kind_of_writer, drop constraint kalmex_request_answers_kind_check,
    drop constraint kalmex_request_answers_written_by_check,
    drop column work_item_id, drop column checked_by, drop column control,
    add constraint kalmex_request_answers_kind_check check (kind in ('answer', 'ask', 'cannot')),
    add constraint kalmex_request_answers_written_by_check check (written_by = 'conversation');
alter table public.kalmex_requests
    drop constraint kalmex_requests_state_check, drop constraint kalmex_requests_outcome_check, drop constraint kalmex_requests_origin_check,
    drop constraint kalmex_requests_live_part_check, drop constraint kalmex_requests_ack_with_delegate,
    drop column ack, drop column ack_at,
    add constraint kalmex_requests_state_check check (state in ('received', 'answered', 'failed')),
    add constraint kalmex_requests_outcome_check check (outcome in ('answer', 'ask', 'cannot')),
    add constraint kalmex_requests_origin_check check (origin in ('person', 'retry', 'schedule')),
    add constraint kalmex_requests_live_part_check check (live_part = 'answer');
drop index public.kalmex_requests_open;
create index kalmex_requests_open on public.kalmex_requests (user_id, state) where state = 'received';
drop index public.kalmex_request_events_one_ack;
alter table public.kalmex_request_events
    drop constraint kalmex_request_events_type_check,
    add constraint kalmex_request_events_type_check check (type in ('request.received', 'request.outcome', 'answer.committed', 'request.state',
        'approval.opened', 'approval.decided', 'receipt.recorded', 'output.added', 'form.answered', 'notice', 'lookup.done', 'request.charged',
        'memory.hidden', 'action.opened', 'action.changed'));
alter table public.kalmex_request_outputs drop column work_item_id;
alter table public.tasks drop column write_claim;
alter table public.kalmex_customers drop column write_claim;


drop function
    kalmex_private.lease_serves(kalmex_private.leases),
    kalmex_private.require_lease(uuid,text,uuid,uuid),
    kalmex_private.work_approval_pending(kalmex_work_items,text),
    kalmex_private.work_close_cards(kalmex_work_items),
    kalmex_private.work_model_hidden(kalmex_work_items,uuid[],uuid[],uuid[],boolean,timestamp with time zone),
    kalmex_private.work_sweep_fail(kalmex_work_items,text,text),
    kalmex_private.work_sweep_fail_v2(kalmex_work_items,text,text);

drop table
    kalmex_private.chat_limits, public.kalmex_job_actions, public.kalmex_work_items, public.kalmex_work_plans, public.kalmex_work_settings,
    public.kalmex_work_steps, kalmex_private.leases, kalmex_private.work_actions, kalmex_private.work_calls, kalmex_private.work_estimate_floor,
    kalmex_private.work_item_numbers, kalmex_private.work_reservations, kalmex_private.work_secrets;

drop function
    kalmex_private.front_form_open(uuid,uuid),
    kalmex_private.forget_card_fact_ids(uuid,uuid,jsonb),
    kalmex_private.kalmex_actions_registry_v2(uuid,timestamp with time zone,timestamp with time zone,integer,jsonb,boolean,uuid[]),
    kalmex_private.kalmex_actions_registry_v4(uuid,timestamp with time zone,timestamp with time zone,integer,jsonb,boolean,uuid[],uuid[]),
    kalmex_private.kalmex_forget_scan_page(uuid,uuid,uuid,integer),
    kalmex_private.kalmex_request_outcome(uuid,uuid,jsonb),
    kalmex_private.kalmex_request_outcome(uuid,uuid,jsonb,uuid),
    kalmex_private.kalmex_request_outcome_v4(uuid,uuid,jsonb,uuid,jsonb),
    kalmex_private.kalmex_request_receipt_record(uuid,uuid,uuid,uuid,uuid,uuid,uuid,text,jsonb),
    kalmex_private.kalmex_result_visit(uuid,uuid),
    kalmex_private.kalmex_work_plan_propose(uuid,uuid,uuid,jsonb),
    kalmex_private.kalmex_work_plan_propose(uuid,uuid,uuid,jsonb,uuid),
    kalmex_private.kalmex_work_plan_propose_v2(uuid,uuid,uuid,jsonb,uuid),
    kalmex_private.kalmex_work_reserve_v2(uuid,uuid,uuid,jsonb),
    kalmex_private.kalmex_work_reserve_v2(uuid,uuid,uuid,uuid,jsonb),
    kalmex_private.kalmex_work_settle(uuid,uuid,uuid,uuid,boolean,text),
    kalmex_private.kalmex_work_settle(uuid,uuid,uuid,uuid,uuid),
    kalmex_private.kalmex_work_settled_charges(uuid,uuid[]),
    kalmex_private.kalmex_work_update(uuid,uuid,jsonb),
    kalmex_private.kalmex_work_update(uuid,uuid,uuid,jsonb),
    kalmex_private.link_work_sources(),
    kalmex_private.local_write_receipt(),
    kalmex_private.refuse_forgotten_work_action(),
    kalmex_private.refuse_forgotten_work_approval(),
    kalmex_private.refuse_forgotten_work_start(),
    kalmex_private.request_answer_core(uuid,uuid,jsonb,text),
    kalmex_private.request_auto_ok(uuid),
    kalmex_private.request_follows_work(uuid,uuid),
    kalmex_private.request_lease_holder(),
    kalmex_private.settled_work_charges(uuid,uuid),
    kalmex_private.work_answer_cost_basis(),
    kalmex_private.work_answer_once(),
    kalmex_private.work_call_amount(jsonb,jsonb),
    kalmex_private.work_call_amount_exact_v2(jsonb,jsonb),
    kalmex_private.work_call_amount_v2(jsonb,jsonb),
    kalmex_private.work_card_link(),
    kalmex_private.work_ceil05(numeric),
    kalmex_private.work_changed(jsonb),
    kalmex_private.work_charged(jsonb,boolean),
    kalmex_private.work_check_inputs(jsonb),
    kalmex_private.work_closing(jsonb,numeric),
    kalmex_private.work_closing_v2(jsonb,jsonb,numeric),
    kalmex_private.work_created_number(),
    kalmex_private.work_ended_cards(),
    kalmex_private.work_estimate(jsonb,jsonb,numeric,numeric,text),
    kalmex_private.work_estimate_v2(jsonb,jsonb,numeric,jsonb,text),
    kalmex_private.work_handle(uuid,uuid,uuid),
    kalmex_private.work_handle_new(uuid,uuid),
    kalmex_private.work_handout_holder(),
    kalmex_private.work_item_keep_rules(),
    kalmex_private.work_item_needs_approval(),
    kalmex_private.work_item_number_assign(),
    kalmex_private.work_item_number_keep(),
    kalmex_private.work_item_secrets(),
    kalmex_private.work_ledger_repair(uuid),
    kalmex_private.work_ledger_state(uuid),
    kalmex_private.work_measurements(uuid,text,text,boolean,jsonb),
    kalmex_private.work_model_allowed_v3(uuid,uuid,uuid,text,text,text,jsonb),
    kalmex_private.work_money_keys(jsonb),
    kalmex_private.work_own_rows(uuid),
    kalmex_private.work_plan_data(uuid),
    kalmex_private.work_plan_keep_rules(),
    kalmex_private.work_plan_quote(),
    kalmex_private.work_plan_steps(jsonb),
    kalmex_private.work_plan_usage(),
    kalmex_private.work_publish_closed_cards(uuid,uuid,uuid,text),
    kalmex_private.work_routing_once(uuid,jsonb),
    kalmex_private.work_settle_leaked(uuid),
    kalmex_private.work_spent_basis(uuid),
    kalmex_private.work_start_approved(uuid,uuid,uuid),
    kalmex_private.work_starts_alone(uuid,uuid,numeric),
    kalmex_private.work_state_cards(),
    kalmex_private.work_state_data(uuid,text),
    kalmex_private.work_step_in_plan(),
    kalmex_private.work_step_keep_rules(),
    kalmex_private.work_stop_forgotten(uuid,uuid),
    kalmex_private.work_stop_now(uuid,uuid),
    kalmex_private.work_stop_now_v2(uuid,uuid),
    kalmex_private.work_stopped_answer(uuid,uuid,text),
    kalmex_private.work_stopped_answer_v2(uuid,uuid,text),
    public.begin_kalmex_job_action(uuid,text,text,text),
    public.finish_kalmex_job_action(uuid,text,text,text,jsonb,text),
    public.kalmex_actions_registry_v2(uuid,timestamp with time zone,timestamp with time zone,integer,jsonb,boolean,uuid[]),
    public.kalmex_actions_registry_v4(uuid,timestamp with time zone,timestamp with time zone,integer,jsonb,boolean,uuid[],uuid[]),
    public.kalmex_forget_scan_page(uuid,uuid,uuid,integer),
    public.kalmex_request_outcome(uuid,uuid,jsonb),
    public.kalmex_request_outcome(uuid,uuid,jsonb,uuid),
    public.kalmex_request_outcome_v4(uuid,uuid,jsonb,uuid,jsonb),
    public.kalmex_request_receipt_record(uuid,uuid,uuid,uuid,uuid,uuid,uuid,text,jsonb),
    public.kalmex_result_visit(uuid,uuid),
    public.kalmex_work_plan_propose(uuid,uuid,uuid,jsonb),
    public.kalmex_work_plan_propose(uuid,uuid,uuid,jsonb,uuid),
    public.kalmex_work_plan_propose_v2(uuid,uuid,uuid,jsonb,uuid),
    public.kalmex_work_registry_for_model_v2(uuid,text[],integer),
    public.kalmex_work_registry_v2(uuid,text[],integer),
    public.kalmex_work_reserve_v2(uuid,uuid,uuid,uuid,jsonb),
    public.kalmex_work_settle(uuid,uuid,uuid,uuid,boolean,text),
    public.kalmex_work_settle(uuid,uuid,uuid,uuid,uuid),
    public.kalmex_work_settled_charges(uuid,uuid[]),
    public.kalmex_work_sweep(),
    public.kalmex_work_sweep(boolean),
    public.kalmex_work_sweep(boolean,boolean),
    public.kalmex_work_update(uuid,uuid,jsonb),
    public.kalmex_work_update(uuid,uuid,uuid,jsonb);
