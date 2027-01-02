-- What nothing in Kalmex reads or writes leaves the database: invitations and roles of a team (no screen and no address ever made one), quiet hours and
-- messages held for them (no message is sent by itself, so there was nothing to hold), limits for voice, the counter of a password in front of a test
-- site, the log of releases, the older settings of a business beside the ones in use, three stores for files nothing was ever put into, and older forms of
-- functions beside the one in use.
--
-- kalmex:contract v0.1.0 and v0.1.1 do not run on this database since the two files before this one: the program and the database are upgraded together.
-- kalmex:reviewed The functions below are the ones in use, without the step for what leaves. The pause of a business stood in two tables and was always
-- written to both; it is carried over before the older one goes.
--
-- Nothing a person made is thrown away. Where a row could hold somebody's words or wishes that a screen once took, the file stops before it changes
-- anything. A store that holds a file, or a table of settings, logs or releases that holds a row, stays as it is: nothing reads it any more.

do $$
declare
    place text;
    held boolean;
begin
    foreach place in array array['public.kalmex_outbox', 'public.kalmex_agent_schedules', 'public.workspace_invites', 'kalmex_private.invite_delivery',
                                 'public.kalmex_model_allowance'] loop
        continue when to_regclass(place) is null;
        execute 'select exists (select from ' || place || ')' into held;
        if held then
            raise exception 'the table % still holds rows: nothing was changed', place
                using hint = 'Save these rows elsewhere and empty the table, then start the upgrade again.';
        end if;
    end loop;
    if exists (select from public.kalmex_model_settings where kind in ('speech', 'listening', 'voice', 'video'))
            or exists (select from public.kalmex_model_moves where kind in ('speech', 'listening', 'voice', 'video')) then
        raise exception 'a model is still chosen for speech or video, which Kalmex does not do: nothing was changed'
            using hint = 'Delete these rows from kalmex_model_settings and kalmex_model_moves, then start the upgrade again.';
    end if;
end $$;

-- ------------------------------------------------------------------ the functions in use, without those steps

create or replace function kalmex_private.kalmex_chat_erase(p_user uuid, p_chat uuid)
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
  if kalmex_private.chat_trash_blocker(p_user, p_chat) is not null then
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

create or replace function kalmex_private.chat_trash_blocker(p_workspace uuid, p_chat uuid)
 RETURNS text
 LANGUAGE sql
 STABLE
 SET search_path TO ''
AS $$
  select case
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

create or replace function kalmex_private.trash_hidden_links(link_kind text)
 RETURNS TABLE(workspace_id uuid, linked_id uuid)
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $$
  with hidden as materialized (
    select * from kalmex_private.trash_hidden_chats(false)
  )
  select t.user_id, t.id
    from hidden h join public.kalmex_chat_turns t
      on (t.user_id, t.conversation_id) = (h.workspace_id, h.chat_id)
    where link_kind = 'turn'
  union all
  select j.user_id, j.id
    from public.kalmex_jobs j join hidden h on j.user_id = h.workspace_id
      and case when j.context->>'conversation_id' ~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
               then (j.context->>'conversation_id')::uuid end = h.chat_id
    where link_kind = 'job'
$$;

create or replace function public.kalmex_worker_tick(p_worker text, p_kinds text[], p_workspace_limit integer, p_claim boolean, p_stale_seconds integer, p_release text, p_version text, p_started_at timestamp with time zone, p_jobs_done bigint, p_names text[])
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
    inputs jsonb;
    claimed jsonb;
begin
    perform kalmex_private.refuse_named_workspace();
    if p_started_at is not null then
        perform public.kalmex_worker_heartbeat(p_worker, p_release, p_version, p_started_at, p_jobs_done);
    end if;
    if p_stale_seconds is not null then
        perform public.requeue_stale_kalmex_jobs(p_stale_seconds, 20);
    end if;
    -- Only when the dispatcher is due. No key material, messages or settings
    -- leave this read. Periods and deduplication stay in the dispatcher.
    if p_names is not null then
        with demand as materialized (
            select 'recovery_expiry' as kind, user_id from public.kalmex_conversation_sources
                where deleted_at <= now() - interval '30 days'
            union select 'chat_memory', user_id from public.kalmex_chat_blob_cleanup
            union select 'chat_erase', user_id from public.kalmex_chat_trash
                where erased_at is null and erase_after <= now()
            union select 'connection_health', user_id from public.kalmex_connections
        ), holders as materialized (
            select name, user_id from public.workspace_secrets where status = 'ok' and name = any(p_names)
        )
        select jsonb_build_object(
            'members', array(select user_id from (select user_id from demand union select user_id from holders) c
                             where exists (select from public.workspace_members m where m.workspace_id = c.user_id)
                             order by 1),
            'holders', array(select jsonb_build_array(name, user_id) from holders),
            'demand', jsonb_build_object(
                'recovery_expiry', array(select user_id from demand where kind = 'recovery_expiry'),
                'chat_memory', array(select user_id from demand where kind = 'chat_memory'),
                'chat_erase', array(select user_id from demand where kind = 'chat_erase'),
                'connection_health', array(select user_id from demand where kind = 'connection_health')
            )
        ) into inputs;
    end if;
    if p_claim then
        select to_jsonb(j) into claimed from public.claim_kalmex_job_fair(p_worker, p_kinds, p_workspace_limit) j;
    end if;
    return jsonb_build_object('job', claimed, 'dispatch', inputs,
        'active', exists(select 1 from kalmex_private.session_activity
                         -- One live window plus a reconnect margin keeps the first job responsive.
                         where last_seen >= now() - interval '315 seconds'));
end $$;

create or replace function public.kalmex_password_state(p_account text, p_wrong boolean, p_prune boolean)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  used integer;
  started timestamptz;
  removed integer;
  cutoff timestamptz := now() - interval '15 minutes';
begin
  if kalmex_private.requested_workspace() is not null then
    raise exception 'workspace access denied: the sign-in count serves no single business' using errcode='42501';
  end if;
  if p_prune is true then
    if p_account is not null or p_wrong then
      raise exception 'clean-up takes no account' using errcode='22023';
    end if;
    with batch as materialized (
      select a.account_hash from kalmex_private.password_attempts a
      where a.window_start <= cutoff
      order by a.window_start limit 100 for update of a skip locked)
    delete from kalmex_private.password_attempts a using batch where a.account_hash = batch.account_hash;
    get diagnostics removed = row_count;
    return to_jsonb(removed);
  end if;
  if p_account is null or p_account !~ '^[a-f0-9]{64}$' or p_wrong is null or p_prune is null then
    raise exception 'invalid sign-in state request' using errcode='22023';
  end if;
  -- the sign-in service's hook counts every address that has an account
  if p_wrong and not exists (
      select 1 from auth.users u where encode(sha256(convert_to(lower(trim(u.email)), 'UTF8')), 'hex') = p_account) then
    perform kalmex_private.password_try(p_account, false);
  end if;
  select a.attempts, a.window_start into used, started
  from kalmex_private.password_attempts a where a.account_hash = p_account;
  if not found or started <= cutoff then
    return jsonb_build_object('tries_left', 10, 'retry_after_seconds', 0);
  end if;
  return jsonb_build_object(
    'tries_left', greatest(0, 10 - used),
    'retry_after_seconds', case when used >= 10
      then greatest(1, ceil(extract(epoch from started + interval '15 minutes' - now()))::integer) else 0 end);
end $$;

create or replace function kalmex_private.kalmex_model_choice_inputs(p_user uuid, p_kind text, p_chat uuid, p_models text[])
 RETURNS jsonb
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  v_me uuid;
  v_author boolean;
begin
  -- the per-person check, first: a chat the call names is one the person may read (no chat named: nothing to
  -- check); nothing is read before it
  perform kalmex_private.require_chat_access(p_user, 'read', p_chat);
  v_me := kalmex_private.signed_in_person();
  v_author := kalmex_private.model_chat_author(p_user, p_chat);
  return jsonb_build_object(
    'role', kalmex_private.my_role(p_user),
    'chat_author', v_author,
    -- this chat's pick: only its author's own row (the row rule of the table, read here as the person)
    'chat', case when v_author then (
      select s.model from public.kalmex_model_settings s
      where s.user_id = p_user and s.level = 'chat' and s.chat_id = p_chat and s.person_id = v_me
        and s.kind = p_kind) end,
    'person', (select s.model from public.kalmex_model_settings s
               where s.user_id = p_user and s.level = 'person' and s.person_id = v_me and s.kind = p_kind),
    'business', (select s.model from public.kalmex_model_settings s
                 where s.user_id = p_user and s.level = 'business' and s.kind = p_kind),
    -- the names of the business's provider keys that open (never a value, never a hint)
    'keys', coalesce((
      with held as (
        select w.name, exists (
          select 1 from public.ai_provider_health h
          where h.user_id = p_user and w.name = upper(h.provider) || '_API_KEY'
            and (h.state = 'rejected' or (h.state = 'no_credit' and h.at > now() - interval '15 minutes'))) as refused
        from public.workspace_secrets w
        where w.user_id = p_user and w.status = 'ok' and w.name like '%\_API\_KEY')
      select jsonb_agg(held.name order by held.name) from held
      where not held.refused or not exists (select 1 from held o where not o.refused)), '[]'::jsonb),
    -- the providers whose model list was read at least once, and the listed status of the candidate models
    'listed', coalesce((select jsonb_agg(distinct m.provider) from public.ai_provider_models m
                        where m.user_id = p_user), '[]'::jsonb),
    'lists', coalesce((select jsonb_agg(jsonb_build_array(m.provider, m.model, m.status) order by m.provider, m.model)
                       from public.ai_provider_models m
                       where m.user_id = p_user and m.model = any (coalesce(p_models, '{}'::text[]))), '[]'::jsonb),
    -- the models the conversation's begin trip accepts while the list is kept
    'answer_models', case when p_kind = 'conversation' then
      (select to_jsonb(f.models) from kalmex_private.front_settings f where f.id) end);
end $$;

create or replace function kalmex_private.kalmex_business_pause(p_user uuid, p_paused boolean)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
begin
  if p_paused is null then
    raise exception 'Pause or resume names which' using errcode = '22023';
  end if;
  perform kalmex_private.require_admin(p_user);
  -- the stamp trigger keeps paused_at and who changed it
  insert into public.kalmex_agent_settings as s (user_id, paused) values (p_user, p_paused)
  on conflict (user_id) do update set paused = excluded.paused;
  return jsonb_build_object('paused', p_paused);
end $$;

create or replace function kalmex_private.request_answer_core(p_user uuid, p_request uuid, p_answer jsonb)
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
    'cost_usd', a.cost_usd, 'reply_to_seq', r.seq,
    -- always null: a page of v0.1.x that stayed open over the update shows an answer only when both are there
    'work_item_id', null, 'control', null);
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

create or replace function public.claim_kalmex_job_fair(p_worker text, p_kinds text[] DEFAULT '{}'::text[], p_workspace_limit integer DEFAULT 2)
 RETURNS SETOF kalmex_jobs
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public'
AS $$
declare
  lane record;
  chosen uuid;
begin
  perform kalmex_private.refuse_named_workspace();
  if p_worker is null or length(p_worker) not between 1 and 200 then
    raise exception 'a worker id is required';
  end if;
  -- One claim at a time across every worker process: the counts below stay true while we choose.
  perform pg_advisory_xact_lock(hashtextextended('kalmex-fair-claim', 0));
  for lane in
    select w.user_id
    from (select distinct j.user_id from public.kalmex_jobs j
          where j.status = 'waiting'
            and (j.run_after is null or j.run_after <= now())
            and (j.paused_at is null or j.paused_at < date_trunc('month', now() at time zone 'UTC') at time zone 'UTC')
            and (coalesce(array_length(p_kinds, 1), 0) = 0 or j.kind = any(p_kinds))) w
    cross join lateral (select count(*) as busy from public.kalmex_jobs b
                        where b.user_id = w.user_id and b.status = 'working') b
    cross join lateral (select max(c.claimed_at) as last_claim from public.kalmex_jobs c
                        where c.user_id = w.user_id and c.claimed_at is not null) c
    where b.busy < greatest(1, coalesce(p_workspace_limit, 2))
    order by b.busy, c.last_claim nulls first, w.user_id
  loop
    select j.id into chosen from public.kalmex_jobs j
    where j.user_id = lane.user_id and j.status = 'waiting'
      and (j.run_after is null or j.run_after <= now())
      and (j.paused_at is null or j.paused_at < date_trunc('month', now() at time zone 'UTC') at time zone 'UTC')
      and (coalesce(array_length(p_kinds, 1), 0) = 0 or j.kind = any(p_kinds))
    order by j.essential desc, j.created_at, j.id
    for update skip locked
    limit 1;
    if chosen is not null then
      return query
      update public.kalmex_jobs
      set status = 'working', worker_id = p_worker, claimed_at = now(), heartbeat_at = now(),
          updated_at = now(), attempt_count = attempt_count + 1, paused_at = null, paused_reason = ''
      where id = chosen
      returning *;
      return;
    end if;
  end loop;
end $$;

create or replace function public.release_kalmex_job(p_job uuid, p_worker text)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public'
AS $$
declare
  n integer;
begin
  perform kalmex_private.refuse_named_workspace();
  update public.kalmex_jobs set status = 'waiting', worker_id = null, heartbeat_at = null,
    attempt_count = greatest(0, attempt_count - 1), updated_at = now()
  where id = p_job and worker_id = p_worker and status = 'working';
  get diagnostics n = row_count;
  return n = 1;
end $$;

create or replace function public.requeue_stale_kalmex_jobs(p_stale_seconds integer DEFAULT 600, p_max_attempts integer DEFAULT 3)
 RETURNS integer
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public'
AS $$
declare
  changed integer;
begin
  perform kalmex_private.refuse_named_workspace();
  update public.kalmex_jobs
  set status = case when attempt_count >= least(greatest(1, p_max_attempts), max_attempts)
                    then 'failed' else 'waiting' end,
      failure_reason = case when attempt_count >= least(greatest(1, p_max_attempts), max_attempts)
                            then 'Worker stopped repeatedly' else failure_reason end,
      last_error = 'the worker stopped while running this job',
      finished_at = case when attempt_count >= least(greatest(1, p_max_attempts), max_attempts)
                         then now() else null end,
      worker_id = null,
      heartbeat_at = null,
      updated_at = now()
  where status = 'working'
    and coalesce(heartbeat_at, claimed_at, updated_at)
        < now() - make_interval(secs => greatest(5, p_stale_seconds));
  get diagnostics changed = row_count;
  return changed;
end $$;

create or replace function public.retry_kalmex_job(p_job uuid, p_worker text, p_reason text, p_delay_seconds integer, p_keep_attempt boolean, p_ledger_ceiling integer, p_permanent boolean)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  job public.kalmex_jobs;
  waits integer;
  delay integer;
  reason text := left(coalesce(nullif(trim(p_reason), ''), 'unknown failure'), 600);
  no_ledger constant text := 'This job stopped waiting for usage accounting. Try it again when service is restored.';
begin
  perform kalmex_private.refuse_named_workspace();
  select * into job from public.kalmex_jobs
    where id = p_job and worker_id = p_worker and status = 'working' for update;
  if not found then
    return jsonb_build_object('outcome', 'not_owned');
  end if;
  perform kalmex_private.require_workspace_access(job.user_id);

  -- the usage ledger did not answer: each wait is twice the one before, and the attempt does not count
  if p_ledger_ceiling is not null and not p_permanent then
    insert into kalmex_private.job_ledger_deferrals as d (id, user_id, count)
      values (p_job, job.user_id, 1) on conflict (id) do update set count = d.count + 1
      returning count into waits;
    delay := case when waits <= 6 then greatest(60, least(1920, p_delay_seconds)) * (1 << (waits - 1)) end;
    if delay <= least(1920, p_ledger_ceiling) then
      if not p_keep_attempt then
        update public.kalmex_jobs set status = 'waiting', worker_id = null, heartbeat_at = null,
          attempt_count = greatest(0, attempt_count - 1), run_after = now() + make_interval(secs => delay),
          last_error = left(p_reason, 600), updated_at = now()
        where id = p_job;
        return jsonb_build_object('outcome', 'retry');
      end if;
      p_delay_seconds := delay;
    else
      delete from kalmex_private.job_ledger_deferrals where id = p_job;
      update public.kalmex_jobs set status = 'failed', worker_id = null, heartbeat_at = null,
        failure_reason = no_ledger, last_error = no_ledger,
        attempt_count = greatest(0, attempt_count - 1), updated_at = now()
      where id = p_job;
      return jsonb_build_object('outcome', 'failed', 'reason', no_ledger);
    end if;
  else
    delete from kalmex_private.job_ledger_deferrals where id = p_job;
  end if;

  if p_permanent then
    update public.kalmex_jobs set status = 'failed', failure_reason = coalesce(nullif(p_reason, ''), 'unknown failure'),
      finished_at = now(), updated_at = now()
    where id = p_job;
    return jsonb_build_object('outcome', 'failed');
  end if;
  if job.attempt_count >= job.max_attempts then
    update public.kalmex_jobs set status = 'failed', failure_reason = reason, last_error = reason,
      finished_at = now(), worker_id = null, heartbeat_at = null, run_after = null, updated_at = now()
    where id = p_job;
    return jsonb_build_object('outcome', 'failed', 'attempts', job.attempt_count);
  end if;
  update public.kalmex_jobs set status = 'waiting', last_error = reason, worker_id = null, heartbeat_at = null,
    run_after = now() + make_interval(secs => greatest(0, least(coalesce(p_delay_seconds, 30), 3600))),
    updated_at = now()
  where id = p_job;
  return jsonb_build_object('outcome', 'retry', 'attempts', job.attempt_count);
end $$;

revoke all on function public.kalmex_password_state(text, boolean, boolean) from public, anon, authenticated;
grant execute on function public.kalmex_password_state(text, boolean, boolean) to service_role;

-- ------------------------------------------------------------------ what is carried over, and the lists

do $$
begin
    if to_regclass('public.user_settings') is not null then
        insert into public.kalmex_agent_settings as s (user_id, paused)
            select u.user_id, true from public.user_settings u join public.workspaces w on w.id = u.user_id where u.autonomy_paused
            on conflict (user_id) do update set paused = true where not s.paused;
        delete from public.user_settings where coalesce(autonomy_levels, '{}'::jsonb) = '{}'::jsonb;
    end if;
    -- "joined" says only what the list of members says; a role that changed, or somebody who left, stays
    if to_regclass('public.workspace_team_events') is not null then
        delete from public.workspace_team_events e where e.action = 'joined' and exists (
            select from public.workspace_members m where m.workspace_id = e.user_id and m.user_id = e.subject_id and m.role = e.new_role);
    end if;
end $$;

delete from public.kalmex_feature_flags where key in ('birthday', 'business_profile');
delete from kalmex_private.chat_erase_sources where schema_name = 'public' and (table_name in ('kalmex_agent_schedules', 'kalmex_outbox', 'kalmex_service_logs')
    or (table_name = 'kalmex_chat_directory' and column_name in ('legacy_key', 'summary_error')));
delete from kalmex_private.word_places where schema_name = 'public' and table_name in ('kalmex_agent_schedules', 'kalmex_outbox');

alter table public.kalmex_model_settings
    drop constraint if exists kalmex_model_settings_kind_check,
    add constraint kalmex_model_settings_kind_check check (kind in ('conversation', 'jobs', 'search', 'pictures', 'images'));
alter table public.kalmex_model_moves
    drop constraint if exists kalmex_model_moves_kind_check,
    add constraint kalmex_model_moves_kind_check check (kind in ('conversation', 'jobs', 'search', 'pictures', 'images'));

-- ------------------------------------------------------------------ the stores for files

drop policy if exists security_public_upload_insert on storage.objects;
drop policy if exists security_public_upload_update on storage.objects;
drop policy if exists security_public_upload_delete on storage.objects;
drop policy if exists workspace_files on storage.objects;
create policy workspace_files on storage.objects for all to authenticated
    using (bucket_id = 'kalmex-work-private' and (storage.foldername(name))[1] in ('email-images', 'sources')
        and (storage.foldername(name))[2] in (select w::text from kalmex_private.my_workspaces() w))
    with check (bucket_id = 'kalmex-work-private' and (storage.foldername(name))[1] in ('email-images', 'sources')
        and (storage.foldername(name))[2] in (select w::text from kalmex_private.my_workspaces() w));

do $$
begin
    -- a newer storage service refuses every deletion that does not say it is meant
    perform set_config('storage.allow_delete_query', 'true', true);
    delete from storage.buckets b where b.id in ('instagram-uploads', 'kalmex-voice-recordings', 'kalmex-learning-private')
        and not exists (select from storage.objects o where o.bucket_id = b.id);
end $$;

-- ------------------------------------------------------------------ what leaves

drop trigger if exists workspace_members_team_events on public.workspace_members;

do $$
declare
    step text;
begin
    -- the triggers and the index of tables that stay when they hold a row
    for step in
        select format('drop trigger %I on %s', t.tgname, t.tgrelid::regclass) from pg_trigger t
        where not t.tgisinternal and t.tgrelid = any (array[to_regclass('public.workspace_invites'), to_regclass('public.user_settings')])
            and t.tgfoid::regproc::text in ('kalmex_private.record_team_change', 'kalmex_private.guard_member_settings')
    loop
        execute step;
    end loop;
end $$;

drop index if exists public.activity_deleted_identity_idx;
drop index if exists public.kalmex_shared_work_waiting;
drop index if exists public.kalmex_chat_directory_legacy;
alter table public.kalmex_chat_directory drop column if exists legacy_key;
alter table public.kalmex_jobs drop column if exists execution_token;
alter table public.tasks drop column if exists calendar_opt_in;

do $$
declare
    place text;
    held boolean;
begin
    foreach place in array array['public.kalmex_job_settings', 'public.user_settings', 'public.activity', 'public.kalmex_service_logs',
                                 'public.workspace_team_events', 'kalmex_release.releases'] loop
        continue when to_regclass(place) is null;
        execute 'select exists (select from ' || place || ')' into held;
        if held then
            execute 'revoke all on table ' || place || ' from public, anon, authenticated';
        else
            execute 'drop table ' || place;
        end if;
    end loop;
    if to_regclass('kalmex_release.releases') is null then
        drop schema if exists kalmex_release;
    end if;
end $$;

drop table if exists
    kalmex_private.invite_delivery, public.workspace_invites, public.kalmex_outbox, public.kalmex_agent_schedules, public.kalmex_model_allowance,
    kalmex_private.member_state_keys, kalmex_private.gate_attempts, kalmex_private.password_proofs, kalmex_private.voice_usage_people;

drop function if exists
    public.kalmex_create_invite(uuid,text,text,text,integer),
    public.kalmex_invite_delivery_save(uuid,uuid,text,boolean,text),
    public.kalmex_remove_member(uuid,uuid),
    public.kalmex_revoke_invite(uuid,uuid),
    public.kalmex_set_member_role(uuid,uuid,text),
    public.kalmex_take_invite_allowance(uuid),
    public.kalmex_fact_trail(uuid,uuid,uuid[]),
    public.kalmex_gate_try(text,boolean),
    public.kalmex_outbox_claim(uuid,uuid,timestamp with time zone),
    public.kalmex_outbox_due(uuid,timestamp with time zone),
    public.kalmex_outbox_repair(uuid,integer),
    public.kalmex_chat_rows_for_model(uuid,uuid,integer),
    public.kalmex_password_state(text,text,boolean),
    public.kalmex_set_quiet_hours(uuid,boolean,text,text),
    public.record_kalmex_system_usage(uuid,text,text,text,numeric,text,jsonb,text),
    public.reserve_kalmex_usage(uuid,uuid,text,text,numeric,numeric,uuid),
    public.reserve_kalmex_usage(uuid,uuid,text,text,text,text,text,boolean,numeric,numeric,numeric,integer,integer,uuid),
    public.reserve_kalmex_usage(uuid,uuid,text,text,text,text,text,boolean,numeric,numeric,numeric,integer,integer,uuid,boolean),
    public.retry_kalmex_job(uuid,text,text,integer),
    public.retry_kalmex_job(uuid,text,text,integer,boolean),
    public.retry_kalmex_job(uuid,text,text,integer,boolean,integer),
    public.settle_kalmex_usage(uuid,uuid,numeric,text,jsonb,jsonb,text,text),
    kalmex_private.event_correction_insert_only(),
    kalmex_private.guard_member_settings(),
    kalmex_private.kalmex_fact_trail(uuid,uuid,uuid[]),
    kalmex_private.kalmex_outbox_claim(uuid,uuid,timestamp with time zone),
    kalmex_private.kalmex_outbox_due(uuid,timestamp with time zone),
    kalmex_private.kalmex_outbox_repair(uuid,integer),
    kalmex_private.kalmex_set_quiet_hours(uuid,boolean,text,text),
    kalmex_private.live_note_trigger(),
    kalmex_private.outbox_chat(uuid,uuid,jsonb),
    kalmex_private.password_paused(text),
    kalmex_private.rate_seen(text,integer),
    kalmex_private.record_team_change(),
    kalmex_private.settle_kalmex_usage(uuid,uuid,numeric,text,jsonb,jsonb,text,text),
    kalmex_private.sign_in_token_hook(jsonb),
    kalmex_private.user_settings_part(jsonb);
