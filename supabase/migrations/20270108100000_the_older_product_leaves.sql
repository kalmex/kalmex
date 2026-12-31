-- Kalmex grew out of an older, private product. Its tables, functions and columns that nothing in Kalmex reads or writes leave the database here.
--
-- kalmex:contract v0.1.0 is the first public release, and it still uses a few things that leave here: its worker calls kalmex_work_forget_sweep,
-- kalmex_old_work_end and kalmex_chat_reveal_take, its route GET /recovery/items reads the table loops, and every new task writes the word 'kalmex' into
-- tasks.agent. So it does not run on this database: the program and the database are upgraded together, as `kalmex upgrade` does, and the way back to
-- v0.1.0 is the backup taken before.
-- kalmex:reviewed The ten functions below are the ones of v0.1.0 without the steps that emptied tables which leave; everything else in them is unchanged.
--
-- Nothing a person wrote is thrown away: when one of these tables holds a row, the file stops before it changes anything and names the table.

do $$
declare
    place text;
    held boolean;
begin
    foreach place in array array[
        'kalmex_private.birthday_shares', 'kalmex_private.chat_reveals', 'kalmex_private.forget_card_runs', 'kalmex_private.password_sessions',
        'public.advice', 'public.agent_guides', 'public.agent_questions', 'public.agent_reports', 'public.agent_state', 'public.agents',
        'public.ai_model_choices', 'public.ai_router_cards', 'public.ai_router_decision_figures', 'public.ai_router_decisions',
        'public.ai_router_outcomes', 'public.ai_router_policy', 'public.analytics_daily', 'public.analytics_events', 'public.campaigns',
        'public.competitors', 'public.content_calendar', 'public.conversations', 'public.deleted_loop_keys', 'public.dev_log',
        'public.email_reply_controls', 'public.email_reply_jobs', 'public.engagements', 'public.expenses', 'public.follower_snapshots',
        'public.inbox_mail', 'public.kalmex_brain_comparisons', 'public.kalmex_browser_presence', 'public.kalmex_call_events',
        'public.kalmex_call_permissions', 'public.kalmex_calls', 'public.kalmex_chat_requests', 'public.kalmex_chat_reviews',
        'public.kalmex_chat_summary_parts', 'public.kalmex_conversation_fact_events', 'public.kalmex_conversation_facts',
        'public.kalmex_email_reviews', 'public.kalmex_memory_sources', 'public.kalmex_memory_vectors', 'public.kalmex_mira_rooms',
        'public.kalmex_owner_loop_receipts', 'public.kalmex_owner_record_receipts', 'public.kalmex_owner_task_receipts',
        'public.kalmex_person_birthdays', 'public.kalmex_proof_records', 'public.kalmex_request_event_corrections', 'public.kalmex_session_receipts',
        'public.kalmex_session_spend_scopes', 'public.kalmex_spend_sessions', 'public.kalmex_spending_decisions', 'public.kalmex_work_allowances',
        'public.kalmex_work_context', 'public.kalmex_work_events', 'public.kalmex_work_spend', 'public.knowledge', 'public.lead_messages',
        'public.leads', 'public.learning_events', 'public.loop_runs', 'public.loops', 'public.meetings', 'public.memories',
        'public.meta_deletion_requests', 'public.mission_progress_receipts', 'public.missions', 'public.on_this_day', 'public.people',
        'public.platform_strategy', 'public.platform_strategy_log', 'public.post_metric_snapshots', 'public.post_metrics',
        'public.product_analytics_consent', 'public.product_analytics_events', 'public.projects', 'public.replied_comments', 'public.social_posts',
        'public.stock', 'public.working_memory', 'public.world_model'
    ] loop
        execute 'select exists (select from ' || place || ')' into held;
        if held then
            raise exception 'the table % still holds rows: nothing was changed', place
                using hint = 'Save these rows elsewhere and empty the table, then start the upgrade again.';
        end if;
    end loop;
end $$;

-- ------------------------------------------------------------------ the functions that emptied tables which leave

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
  work_ids uuid[];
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
    perform 1 from public.kalmex_work_items
      where user_id = p_user and conversation_id = p_chat order by id for no key update nowait;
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
    perform 1 from public.kalmex_work_items
      where user_id = p_user and conversation_id = p_chat order by id for no key update nowait;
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
  select array_agg(id) into work_ids from public.kalmex_work_items where user_id = p_user and conversation_id = p_chat;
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

  delete from kalmex_private.leases
    where user_id = p_user and ((subject = 'work' and subject_id = any(work_ids)) or (subject = 'request' and subject_id = any(request_ids)));
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('leases', affected);

  -- the conversation role's released holders name a request of this chat (no foreign key): they go with it
  delete from kalmex_private.front_released
    where user_id = p_user and request_id = any(request_ids);
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('front_released', affected);

  counts := counts || jsonb_build_object(
    'kalmex_work_items', (select count(*) from public.kalmex_work_items where id = any(work_ids)),
    'kalmex_work_steps', (select count(*) from public.kalmex_work_steps where work_item_id = any(work_ids)),
    'kalmex_work_plans', (select count(*) from public.kalmex_work_plans where request_id = any(request_ids)),
    'kalmex_request_answers', (select count(*) from public.kalmex_request_answers where request_id = any(request_ids)),
    'kalmex_request_outputs', (select count(*) from public.kalmex_request_outputs where request_id = any(request_ids)),
    'front_leases', (select count(*) from kalmex_private.front_leases where request_id = any(request_ids)),
    'kalmex_result_requests', (select count(*) from public.kalmex_result_requests where request_id = any(request_ids)),
    'kalmex_request_events', (select count(*) from public.kalmex_request_events where conversation_id = p_chat),
    'work_secrets', (select count(*) from kalmex_private.work_secrets where work_item_id = any(work_ids)),
    'work_reservations', (select count(*) from kalmex_private.work_reservations where work_item_id = any(work_ids)),
    'work_actions', (select count(*) from kalmex_private.work_actions where work_item_id = any(work_ids))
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

  update public.kalmex_job_actions set receipt = '{}', error = ''
    where user_id = p_user and (job_id = any(job_ids));
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_job_actions', affected);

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

CREATE OR REPLACE FUNCTION kalmex_private.chat_result_cost(p_workspace uuid, p_job uuid, p_reported numeric, OUT cost_usd numeric, OUT cost_basis text, OUT ledger_table text, OUT ledger_ref uuid)
 RETURNS record
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  v_rows int;
  v_estimated int;
begin
  select count(*), count(*) filter (where l.cost_basis = 'estimated'), coalesce(sum(l.cost_usd), 0),
         (array_agg(l.id order by l.created_at desc, l.id desc))[1]
    into v_rows, v_estimated, cost_usd, ledger_ref
  from public.ai_request_log l
  where l.user_id = p_workspace and l.job_id = p_job;
  if v_rows > 0 then
    cost_basis := case when v_estimated > 0 then 'estimated' else 'measured' end;
    ledger_table := 'ai_request_log';
  elsif coalesce(p_reported, 0) > 0 then
    cost_usd := p_reported;
    cost_basis := 'reported';
    ledger_ref := null;
  else
    cost_usd := 0;
    cost_basis := 'none';
    ledger_ref := null;
  end if;
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.kalmex_recovery_expire(p_user uuid)
 RETURNS integer
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare n integer;
begin
 insert into public.kalmex_chat_blob_cleanup(user_id,path)
 select distinct s.user_id,'sources/'||s.user_id||'/'||s.sha256
 from public.kalmex_conversation_sources s where s.user_id=p_user and s.deleted_at<=now()-interval '30 days'
 and not exists(select 1 from public.kalmex_conversation_sources keep where keep.user_id=s.user_id and keep.sha256=s.sha256
 and (keep.deleted_at is null or keep.deleted_at>now()-interval '30 days')) on conflict do nothing;
 delete from public.kalmex_conversation_sources where user_id=p_user and deleted_at<=now()-interval '30 days';
 get diagnostics n=row_count;
 return n;
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.protect_deleted_item()
 RETURNS trigger
 LANGUAGE plpgsql
 SET search_path TO ''
AS $$
begin
 if current_user in ('authenticated','anon') and
 (old.deleted_at is not null or new.deleted_at is distinct from old.deleted_at) then
  raise exception 'use the recovery action' using errcode='42501';
 end if;
 return new;
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.reject_erased_chat_insert()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare chat uuid := new.conversation_id;
begin
  if chat is null then return new; end if;
  perform pg_advisory_xact_lock(hashtextextended(chat::text, 0));
  if exists (
    select 1 from public.kalmex_chat_trash t where (t.user_id, t.chat_id) = (new.user_id, chat)
      and t.erased_at is not null
  ) then
    raise exception 'Conversation unavailable' using errcode = '42501';
  end if;
  return new;
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.retain_deleted_item()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
begin
 if tg_table_name = 'kalmex_conversation_sources' then
  if tg_op = 'DELETE' and current_setting('kalmex.chat_erase', true) = old.conversation_id::text
     and exists (
       select 1 from public.kalmex_chat_trash t where (t.user_id, t.chat_id) = (old.user_id, old.conversation_id)
         and t.erase_started_at is not null and t.erased_at is null
     ) then
    return old;
  end if;
 end if;
 -- A trusted business eraser has already removed the parent. Do not block its FK cascade.
 if kalmex_private.trusted_caller() and not exists(select 1 from public.workspaces where id=old.user_id) then
  return old;
 end if;
 if old.deleted_at is not null and old.deleted_at<=now()-interval '30 days'
 and kalmex_private.trusted_caller() then
  return old;
 end if;
 update public.kalmex_conversation_sources set deleted_at=coalesce(deleted_at,now()) where id=old.id;
 return null;
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.trash_hidden_links(link_kind text)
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
  union all
  select o.user_id, o.id
    from public.kalmex_outbox o
    left join public.kalmex_jobs j on (j.user_id, j.id) = (o.user_id, o.job_id)
    join hidden h on o.user_id = h.workspace_id
      and coalesce(
        case when j.context->>'conversation_id' ~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
             then (j.context->>'conversation_id')::uuid end,
        case when o.payload#>>'{data,conversation}' ~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
             then (o.payload#>>'{data,conversation}')::uuid end
      ) = h.chat_id
    where link_kind = 'outbox'
$$;

CREATE OR REPLACE FUNCTION kalmex_private.require_chat_access(p_workspace uuid, p_kind text, p_id uuid)
 RETURNS void
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  v_me uuid;
  v_ok boolean;
  v_exists boolean;
begin
  if p_kind in ('read', 'write') and kalmex_private.chat_hidden(p_workspace, p_id) then
    raise exception 'not found in this business' using errcode = '42501', hint = 'person check';
  end if;
  if p_id is null or kalmex_private.trusted_caller() then
    return;
  end if;
  v_me := kalmex_private.signed_in_person();
  if p_kind in ('read', 'write') then
    select bool_or(d.author_id = v_me or (p_kind = 'read' and d.shared_at is not null)), count(*) > 0
      into v_ok, v_exists
    from public.kalmex_chat_directory d where d.id = p_id and d.user_id = p_workspace;
    if not coalesce(v_exists, false) then
      v_exists := exists (select 1 from public.kalmex_chat_sessions s where s.id = p_id);
      v_ok := false;
    end if;
  elsif p_kind = 'result' then
    select bool_or(r.author_id = v_me), count(*) > 0 into v_ok, v_exists
    from public.kalmex_chat_results r where r.id = p_id and r.user_id = p_workspace;
  else
    raise exception 'unknown chat access kind %', p_kind;
  end if;
  if coalesce(v_ok, false) or (v_me is not null and not coalesce(v_exists, false)) then
    return;
  end if;
  raise exception 'not found in this business' using errcode = '42501', hint = 'person check';
end $$;

CREATE OR REPLACE FUNCTION public.kalmex_worker_tick(p_worker text, p_kinds text[], p_workspace_limit integer, p_claim boolean, p_stale_seconds integer, p_release text, p_version text, p_started_at timestamp with time zone, p_jobs_done bigint, p_names text[])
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
    -- leave this read. Periods, quiet hours and deduplication stay in the dispatcher.
    if p_names is not null then
        with demand as materialized (
            select 'recovery_expiry' as kind, user_id from public.kalmex_conversation_sources
                where deleted_at <= now() - interval '30 days'
            union select 'chat_memory', user_id from public.kalmex_chat_blob_cleanup
            union select 'chat_erase', user_id from public.kalmex_chat_trash
                where erased_at is null and erase_after <= now()
            union select 'outbox_release', user_id from public.kalmex_outbox
                where status in ('held', 'sending') and release_at <= now()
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
                'outbox_release', array(select user_id from demand where kind = 'outbox_release'),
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

CREATE OR REPLACE FUNCTION kalmex_private.user_settings_part(p_row jsonb)
 RETURNS jsonb
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  v_levels jsonb := p_row -> 'autonomy_levels';
  v_cfg jsonb;
  v_out jsonb;
begin
  v_out := p_row - 'user_id' - 'updated_at' - 'autonomy_levels';
  if v_out -> 'autonomy_paused' = 'false'::jsonb then
    v_out := v_out - 'autonomy_paused';
  end if;
  if v_levels is not null and jsonb_typeof(v_levels) = 'object' then
    v_cfg := v_levels -> '_cfg';
    if v_cfg is not null and jsonb_typeof(v_cfg) = 'object' then
      v_cfg := v_cfg - array(select k.key from kalmex_private.member_state_keys k);
      v_levels := v_levels - '_cfg';
      if v_cfg <> '{}'::jsonb then
        v_levels := v_levels || jsonb_build_object('_cfg', v_cfg);
      end if;
    end if;
    if v_levels <> '{}'::jsonb then
      v_out := v_out || jsonb_build_object('autonomy_levels', v_levels);
    end if;
  elsif v_levels is not null and v_levels <> 'null'::jsonb then
    v_out := v_out || jsonb_build_object('autonomy_levels', v_levels);
  end if;
  return jsonb_strip_nulls(v_out);
end $$;

-- ------------------------------------------------------------------ the lists of places where a chat leaves words

delete from kalmex_private.chat_erase_sources s where to_regclass(format('%I.%I', s.schema_name, s.table_name)) is not null
    and format('%I.%I', s.schema_name, s.table_name) = any(array[
        'kalmex_private.birthday_shares', 'kalmex_private.chat_reveals', 'kalmex_private.checkpoint_order', 'kalmex_private.forget_card_runs',
        'kalmex_private.password_sessions', 'public.advice', 'public.agent_guides', 'public.agent_questions', 'public.agent_reports',
        'public.agent_state', 'public.agents', 'public.ai_model_choices', 'public.ai_router_cards', 'public.ai_router_decision_figures',
        'public.ai_router_decisions', 'public.ai_router_outcomes', 'public.ai_router_policy', 'public.analytics_daily', 'public.analytics_events',
        'public.campaigns', 'public.competitors', 'public.content_calendar', 'public.conversations', 'public.deleted_loop_keys', 'public.dev_log',
        'public.email_reply_controls', 'public.email_reply_jobs', 'public.engagements', 'public.expenses', 'public.fire_claims',
        'public.follower_snapshots', 'public.guide_heads', 'public.guide_revisions', 'public.inbox_mail', 'public.kalmex_brain_comparisons',
        'public.kalmex_browser_presence', 'public.kalmex_call_events', 'public.kalmex_call_permissions', 'public.kalmex_calls',
        'public.kalmex_chat_requests', 'public.kalmex_chat_reviews', 'public.kalmex_chat_summary_parts', 'public.kalmex_conversation_fact_events',
        'public.kalmex_conversation_facts', 'public.kalmex_email_reviews', 'public.kalmex_memory_sources', 'public.kalmex_memory_vectors',
        'public.kalmex_mira_rooms', 'public.kalmex_owner_loop_receipts', 'public.kalmex_owner_record_receipts', 'public.kalmex_owner_task_receipts',
        'public.kalmex_person_birthdays', 'public.kalmex_proof_records', 'public.kalmex_request_event_corrections', 'public.kalmex_session_receipts',
        'public.kalmex_session_spend_scopes', 'public.kalmex_spend_sessions', 'public.kalmex_spending_decisions', 'public.kalmex_work_allowances',
        'public.kalmex_work_context', 'public.kalmex_work_events', 'public.kalmex_work_spend', 'public.knowledge', 'public.lead_messages',
        'public.leads', 'public.learning_events', 'public.loop_heartbeats', 'public.loop_runs', 'public.loops', 'public.meetings', 'public.memories',
        'public.meta_deletion_requests', 'public.mission_progress_receipts', 'public.missions', 'public.on_this_day', 'public.people',
        'public.platform_strategy', 'public.platform_strategy_log', 'public.post_metric_snapshots', 'public.post_metrics',
        'public.product_analytics_consent', 'public.product_analytics_events', 'public.projects', 'public.replied_comments', 'public.social_posts',
        'public.stock', 'public.working_memory', 'public.world_model'
    ]);
delete from kalmex_private.word_places s where format('%I.%I', s.schema_name, s.table_name) = any(array[
        'kalmex_private.birthday_shares', 'kalmex_private.chat_reveals', 'kalmex_private.checkpoint_order', 'kalmex_private.forget_card_runs',
        'kalmex_private.password_sessions', 'public.advice', 'public.agent_guides', 'public.agent_questions', 'public.agent_reports',
        'public.agent_state', 'public.agents', 'public.ai_model_choices', 'public.ai_router_cards', 'public.ai_router_decision_figures',
        'public.ai_router_decisions', 'public.ai_router_outcomes', 'public.ai_router_policy', 'public.analytics_daily', 'public.analytics_events',
        'public.campaigns', 'public.competitors', 'public.content_calendar', 'public.conversations', 'public.deleted_loop_keys', 'public.dev_log',
        'public.email_reply_controls', 'public.email_reply_jobs', 'public.engagements', 'public.expenses', 'public.fire_claims',
        'public.follower_snapshots', 'public.guide_heads', 'public.guide_revisions', 'public.inbox_mail', 'public.kalmex_brain_comparisons',
        'public.kalmex_browser_presence', 'public.kalmex_call_events', 'public.kalmex_call_permissions', 'public.kalmex_calls',
        'public.kalmex_chat_requests', 'public.kalmex_chat_reviews', 'public.kalmex_chat_summary_parts', 'public.kalmex_conversation_fact_events',
        'public.kalmex_conversation_facts', 'public.kalmex_email_reviews', 'public.kalmex_memory_sources', 'public.kalmex_memory_vectors',
        'public.kalmex_mira_rooms', 'public.kalmex_owner_loop_receipts', 'public.kalmex_owner_record_receipts', 'public.kalmex_owner_task_receipts',
        'public.kalmex_person_birthdays', 'public.kalmex_proof_records', 'public.kalmex_request_event_corrections', 'public.kalmex_session_receipts',
        'public.kalmex_session_spend_scopes', 'public.kalmex_spend_sessions', 'public.kalmex_spending_decisions', 'public.kalmex_work_allowances',
        'public.kalmex_work_context', 'public.kalmex_work_events', 'public.kalmex_work_spend', 'public.knowledge', 'public.lead_messages',
        'public.leads', 'public.learning_events', 'public.loop_heartbeats', 'public.loop_runs', 'public.loops', 'public.meetings', 'public.memories',
        'public.meta_deletion_requests', 'public.mission_progress_receipts', 'public.missions', 'public.on_this_day', 'public.people',
        'public.platform_strategy', 'public.platform_strategy_log', 'public.post_metric_snapshots', 'public.post_metrics',
        'public.product_analytics_consent', 'public.product_analytics_events', 'public.projects', 'public.replied_comments', 'public.social_posts',
        'public.stock', 'public.working_memory', 'public.world_model'
    ]);

-- ------------------------------------------------------------------ what leaves

drop view public.ai_draft_restrictions;
drop trigger record_core_guide_insert on public.user_settings;
drop trigger record_core_guide_update on public.user_settings;
alter table public.tasks
    drop column agent,
    drop column cadence,
    drop column objective_id,
    drop column output,
    drop column remarks,
    drop column stage,
    drop column capabilities,
    drop column standing,
    drop column autonomous,
    drop column last_auto_run_at,
    drop column project_id,
    drop column source_loop,
    drop column source_run_id,
    drop column success_criteria,
    drop column snoozed_until,
    drop column remind_at;
alter table public.user_settings
    drop column guidelines,
    drop column guide_revision,
    drop column telegram_chat_id,
    drop column personality_levels,
    drop column dev_log_sync_shas;
alter table public.kalmex_chat_directory drop column summary_error, drop column summary_attempts;
alter table public.kalmex_jobs drop column external_started;
alter table public.kalmex_agent_schedules drop column last_run_at;
alter table public.kalmex_work_settings drop column work_notify_outside_chat;

drop function
    kalmex_private.kalmex_chat_legacy_rows(uuid),
    public.kalmex_chat_legacy_rows(uuid),
    public.kalmex_release_eligible(kalmex_work_spend);

drop table
    kalmex_private.birthday_shares, kalmex_private.chat_reveals, kalmex_private.checkpoint_order, kalmex_private.forget_card_runs,
    kalmex_private.password_sessions, public.advice, public.agent_guides, public.agent_questions, public.agent_reports, public.agent_state,
    public.agents, public.ai_model_choices, public.ai_router_cards, public.ai_router_decision_figures, public.ai_router_decisions,
    public.ai_router_outcomes, public.ai_router_policy, public.analytics_daily, public.analytics_events, public.campaigns, public.competitors,
    public.content_calendar, public.conversations, public.deleted_loop_keys, public.dev_log, public.email_reply_controls, public.email_reply_jobs,
    public.engagements, public.expenses, public.fire_claims, public.follower_snapshots, public.guide_heads, public.guide_revisions,
    public.inbox_mail, public.kalmex_brain_comparisons, public.kalmex_browser_presence, public.kalmex_call_events, public.kalmex_call_permissions,
    public.kalmex_calls, public.kalmex_chat_requests, public.kalmex_chat_reviews, public.kalmex_chat_summary_parts,
    public.kalmex_conversation_fact_events, public.kalmex_conversation_facts, public.kalmex_email_reviews, public.kalmex_memory_sources,
    public.kalmex_memory_vectors, public.kalmex_mira_rooms, public.kalmex_owner_loop_receipts, public.kalmex_owner_record_receipts,
    public.kalmex_owner_task_receipts, public.kalmex_person_birthdays, public.kalmex_proof_records, public.kalmex_request_event_corrections,
    public.kalmex_session_receipts, public.kalmex_session_spend_scopes, public.kalmex_spend_sessions, public.kalmex_spending_decisions,
    public.kalmex_work_allowances, public.kalmex_work_context, public.kalmex_work_events, public.kalmex_work_spend, public.knowledge,
    public.lead_messages, public.leads, public.learning_events, public.loop_heartbeats, public.loop_runs, public.loops, public.meetings,
    public.memories, public.meta_deletion_requests, public.mission_progress_receipts, public.missions, public.on_this_day, public.people,
    public.platform_strategy, public.platform_strategy_log, public.post_metric_snapshots, public.post_metrics, public.product_analytics_consent,
    public.product_analytics_events, public.projects, public.replied_comments, public.social_posts, public.stock, public.working_memory,
    public.world_model;

drop function
    kalmex_private.actions_registry(uuid,timestamp with time zone,timestamp with time zone,integer,jsonb,boolean),
    kalmex_private.adopt_unassigned_rows(uuid,boolean),
    kalmex_private.ai_model_choices_stamp(),
    kalmex_private.ai_router_decision_keeps_figures_apart(),
    kalmex_private.ai_router_outcome_fill(),
    kalmex_private.ai_router_stamp(),
    kalmex_private.analytics_consent_locked(uuid,uuid),
    kalmex_private.analytics_live_pairs(),
    kalmex_private.append_kalmex_owner_guide(uuid,text),
    kalmex_private.birthday_greet_at(uuid,text,timestamp with time zone),
    kalmex_private.birthday_local_date(text,timestamp with time zone),
    kalmex_private.business_paused(uuid),
    kalmex_private.change_mission_progress(uuid,uuid,uuid,text,numeric,text,text),
    kalmex_private.chat_writable(uuid,uuid),
    kalmex_private.close_kalmex_spend_session(uuid,uuid),
    kalmex_private.commit_kalmex_work_context(uuid,uuid,uuid,uuid,bigint,text,text,jsonb),
    kalmex_private.delete_client_conversation(uuid,uuid),
    kalmex_private.email_reply_claim(uuid),
    kalmex_private.email_reply_dispatch(uuid,uuid,uuid,timestamp with time zone,timestamp with time zone),
    kalmex_private.email_reply_manual(uuid,uuid),
    kalmex_private.email_reply_resolve(uuid,uuid,text,text),
    kalmex_private.email_reply_set_mode(uuid,text,uuid),
    kalmex_private.enqueue_kalmex_cycle(uuid,text,text,integer),
    kalmex_private.fact_forget_core(uuid,uuid,uuid[],text[],uuid[]),
    kalmex_private.fact_forget_places(uuid,uuid,boolean,uuid[],text[]),
    kalmex_private.fact_mentions(text,text[]),
    kalmex_private.fact_redact_json(jsonb,text[]),
    kalmex_private.fill_engagement_currency(),
    kalmex_private.fill_mission_goal_metric(),
    kalmex_private.fill_snapshot_day(),
    kalmex_private.finish_kalmex_session_receipts(uuid,uuid,uuid,uuid[]),
    kalmex_private.freeze_kalmex_usage_admission(),
    kalmex_private.job_cost(uuid,uuid,numeric),
    kalmex_private.kalmex_actions_registry(uuid,timestamp with time zone,timestamp with time zone,integer,jsonb,boolean),
    kalmex_private.kalmex_actions_registry_v3(uuid,timestamp with time zone,timestamp with time zone,integer,jsonb,boolean,uuid[]),
    kalmex_private.kalmex_agent_schedule_create(uuid,uuid,uuid,text,text,jsonb),
    kalmex_private.kalmex_agent_schedule_ran(uuid,uuid,text),
    kalmex_private.kalmex_agent_schedule_stop(uuid,uuid),
    kalmex_private.kalmex_ai_choice_move(uuid,text,text,text,text),
    kalmex_private.kalmex_ai_router_card_store(uuid,uuid,jsonb),
    kalmex_private.kalmex_ai_router_decision_record(uuid,jsonb),
    kalmex_private.kalmex_birthday_sharing(uuid),
    kalmex_private.kalmex_category_usage_cost(uuid,text),
    kalmex_private.kalmex_chat_approval_propose(uuid,uuid,uuid,text,text,text,jsonb,integer),
    kalmex_private.kalmex_chat_delete(uuid,uuid),
    kalmex_private.kalmex_chat_history_search(uuid,uuid,text),
    kalmex_private.kalmex_chat_list(uuid),
    kalmex_private.kalmex_chat_pending_requests(uuid,uuid,text,integer,uuid),
    kalmex_private.kalmex_chat_research_list(uuid),
    kalmex_private.kalmex_chat_review_commit(uuid,uuid,text,jsonb),
    kalmex_private.kalmex_chat_summaries_search(uuid,text,date,integer,integer),
    kalmex_private.kalmex_chat_summary_commit(uuid,uuid,text,text,jsonb),
    kalmex_private.kalmex_fact_forget(uuid,uuid),
    kalmex_private.kalmex_fact_forget_card(uuid,uuid),
    kalmex_private.kalmex_fact_forget_card(uuid,uuid,uuid[],text[]),
    kalmex_private.kalmex_fact_forget_v2(uuid,uuid),
    kalmex_private.kalmex_front_tap_v2(uuid,uuid,uuid,integer,jsonb),
    kalmex_private.kalmex_job_allowance(uuid,uuid,numeric,numeric),
    kalmex_private.kalmex_lease_beat(uuid,text,uuid,uuid),
    kalmex_private.kalmex_lease_release(uuid,text,uuid,uuid),
    kalmex_private.kalmex_lease_take(uuid,text,uuid,text,text),
    kalmex_private.kalmex_model_retired_move(uuid),
    kalmex_private.kalmex_owner_work_cost(uuid),
    kalmex_private.kalmex_product_consent(uuid,boolean),
    kalmex_private.kalmex_product_event(uuid,text,text,integer,timestamp with time zone),
    kalmex_private.kalmex_product_report(uuid),
    kalmex_private.kalmex_profile_suggest(uuid,text,jsonb,text),
    kalmex_private.kalmex_record_call_permission(uuid,text,text,boolean),
    kalmex_private.kalmex_recover_loop(uuid,uuid,boolean),
    kalmex_private.kalmex_request_event(uuid,uuid,uuid,text,jsonb),
    kalmex_private.kalmex_request_note(uuid,uuid,uuid,text,jsonb),
    kalmex_private.kalmex_request_outcome_v2(uuid,uuid,jsonb,uuid),
    kalmex_private.kalmex_request_outcome_v3(uuid,uuid,jsonb,uuid,jsonb),
    kalmex_private.kalmex_request_output_add(uuid,uuid,jsonb),
    kalmex_private.kalmex_request_timing_add(uuid,uuid,jsonb),
    kalmex_private.kalmex_reserve_call(uuid,uuid),
    kalmex_private.kalmex_reserve_call_permission(uuid,text),
    kalmex_private.kalmex_save_birthday(uuid,integer,integer,integer,boolean),
    kalmex_private.kalmex_scoped_session_cost_recovery_page(uuid,uuid,integer),
    kalmex_private.kalmex_scoped_work_cost_recovery_page(uuid,uuid,integer),
    kalmex_private.kalmex_set_spend_cap(uuid,numeric),
    kalmex_private.kalmex_shared_birthdays(uuid),
    kalmex_private.kalmex_spending_view(uuid,numeric,numeric,integer,integer),
    kalmex_private.kalmex_usage_period_open(uuid,text,date,date),
    kalmex_private.kalmex_work_action_claim(uuid,uuid,uuid,text,text),
    kalmex_private.kalmex_work_action_claim_v2(uuid,uuid,uuid,text,text),
    kalmex_private.kalmex_work_action_close(uuid,uuid,uuid,text,text,jsonb),
    kalmex_private.kalmex_work_answer(uuid,uuid,uuid,jsonb),
    kalmex_private.kalmex_work_answer_v2(uuid,uuid,uuid,jsonb),
    kalmex_private.kalmex_work_checkpoint_save(uuid,uuid,uuid,jsonb),
    kalmex_private.kalmex_work_checkpoint_save_v2(uuid,uuid,uuid,jsonb,bigint),
    kalmex_private.kalmex_work_hold(uuid,uuid,uuid),
    kalmex_private.kalmex_work_info_answer(uuid,uuid,jsonb),
    kalmex_private.kalmex_work_info_answer_v2(uuid,uuid,jsonb,uuid),
    kalmex_private.kalmex_work_made_save(uuid,uuid,uuid,jsonb),
    kalmex_private.kalmex_work_overview(uuid),
    kalmex_private.kalmex_work_pause(uuid,uuid),
    kalmex_private.kalmex_work_plan_decide(uuid,uuid,text,text),
    kalmex_private.kalmex_work_plan_decide_v2(uuid,uuid,text,text),
    kalmex_private.kalmex_work_plan_edit(uuid,uuid,jsonb),
    kalmex_private.kalmex_work_plan_keep(uuid,uuid,uuid,text),
    kalmex_private.kalmex_work_registry(uuid,text[],integer),
    kalmex_private.kalmex_work_reserve(uuid,uuid,uuid,jsonb),
    kalmex_private.kalmex_work_reserve(uuid,uuid,uuid,uuid,jsonb),
    kalmex_private.kalmex_work_resume(uuid,uuid),
    kalmex_private.kalmex_work_resume_held(uuid),
    kalmex_private.kalmex_work_resume_v2(uuid,uuid),
    kalmex_private.kalmex_work_settings_save(uuid,jsonb),
    kalmex_private.kalmex_work_steer(uuid,uuid,text),
    kalmex_private.kalmex_work_steer(uuid,uuid,text,uuid),
    kalmex_private.kalmex_work_step_reads(uuid,uuid,uuid,integer,text[]),
    kalmex_private.kalmex_work_stop(uuid,uuid),
    kalmex_private.kalmex_work_stop_ref(uuid,text),
    kalmex_private.kalmex_work_stop_v2(uuid,uuid),
    kalmex_private.kalmex_work_wake(uuid,uuid,uuid),
    kalmex_private.match_kalmex_memories(uuid,text,vector,integer),
    kalmex_private.match_kalmex_memories_with_origin(uuid,text,vector,integer),
    kalmex_private.match_memories(vector,uuid,integer),
    kalmex_private.may_stop(uuid,uuid,uuid),
    kalmex_private.measure_kalmex_session_spend(uuid,uuid,uuid,numeric),
    kalmex_private.open_kalmex_session_receipts(uuid,uuid,uuid),
    kalmex_private.open_kalmex_spend_session(uuid,uuid,uuid,integer,numeric),
    kalmex_private.read_kalmex_owner_record(uuid,text,uuid),
    kalmex_private.read_kalmex_session_receipts(uuid,uuid,uuid),
    kalmex_private.read_kalmex_work_dependencies(uuid,uuid,uuid,jsonb,uuid[]),
    kalmex_private.record_kalmex_session_expense(uuid,uuid,uuid),
    kalmex_private.record_kalmex_work_receipt_expense(uuid,uuid),
    kalmex_private.refresh_result_cost(),
    kalmex_private.release_kalmex_stale_reservation(uuid,uuid,text),
    kalmex_private.request_event_correct(uuid,uuid,jsonb),
    kalmex_private.reserve_kalmex_scoped_session_spend(uuid,uuid,uuid,text,numeric,numeric,text,numeric,text[],text[]),
    kalmex_private.reserve_kalmex_session_spend(uuid,uuid,uuid,text,numeric,numeric),
    kalmex_private.router_explanation_shown(jsonb),
    kalmex_private.save_guide_revision(uuid,text,text,bigint,text,text),
    kalmex_private.save_kalmex_question_answer(uuid,uuid,jsonb,text,text,jsonb,jsonb),
    kalmex_private.save_kalmex_session_receipt(uuid,uuid,uuid,uuid,numeric,numeric,jsonb),
    kalmex_private.search_memories(uuid,text,integer),
    kalmex_private.set_kalmex_job_allowance(uuid,uuid,numeric,integer,numeric),
    kalmex_private.sign_in_attempt_hook(jsonb),
    kalmex_private.sync_deleted_loop_key(),
    kalmex_private.unreserved_kalmex_work_cost(uuid),
    kalmex_private.usage_zone(uuid),
    kalmex_private.work_model_allowed(uuid,uuid,uuid,text,text,text),
    kalmex_private.work_model_allowed_v2(uuid,uuid,uuid,text,text,text,jsonb),
    kalmex_private.work_of_author(uuid,uuid,uuid),
    kalmex_private.work_registry(uuid,text[],integer,boolean),
    kalmex_private.work_stop_ref(uuid),
    kalmex_private.workspace_currency(uuid),
    kalmex_private.workspace_day(uuid,timestamp with time zone),
    kalmex_private.workspace_day_start(uuid,timestamp with time zone),
    public.append_kalmex_owner_guide(uuid,text),
    public.change_mission_progress(uuid,uuid,uuid,text,numeric,text,text),
    public.claim_kalmex_job(text,text[]),
    public.claim_shared_work(text,text[],integer,integer),
    public.claim_shared_work_scoped(text,text[],integer,integer,uuid,uuid,uuid),
    public.close_kalmex_spend_session(uuid,uuid),
    public.commit_kalmex_work_context(uuid,uuid,uuid,uuid,bigint,text,text,jsonb),
    public.commit_shared_work(uuid,uuid,uuid,uuid,bigint,text,text,jsonb,text,uuid),
    public.delete_client_conversation(uuid,uuid),
    public.email_reply_claim(uuid),
    public.email_reply_dispatch(uuid,uuid,uuid,timestamp with time zone,timestamp with time zone),
    public.email_reply_manual(uuid,uuid),
    public.email_reply_message_changed(),
    public.email_reply_resolve(uuid,uuid,text,text),
    public.email_reply_set_mode(uuid,text,uuid),
    public.enqueue_kalmex_cycle(uuid,text,text,integer),
    public.finish_kalmex_session_receipts(uuid,uuid,uuid,uuid[]),
    public.freeze_kalmex_work_admission(),
    public.kalmex_accept_invite(text),
    public.kalmex_accept_invite_coded(text),
    public.kalmex_actions_registry(uuid,timestamp with time zone,timestamp with time zone,integer,jsonb,boolean),
    public.kalmex_actions_registry_v3(uuid,timestamp with time zone,timestamp with time zone,integer,jsonb,boolean,uuid[]),
    public.kalmex_agent_schedule_create(uuid,uuid,uuid,text,text,jsonb),
    public.kalmex_agent_schedule_ran(uuid,uuid,text),
    public.kalmex_agent_schedule_stop(uuid,uuid),
    public.kalmex_ai_choice_move(uuid,text,text,text,text),
    public.kalmex_ai_router_card_store(uuid,uuid,jsonb),
    public.kalmex_ai_router_decision_record(uuid,jsonb),
    public.kalmex_birthday_greet(text),
    public.kalmex_birthday_sharing(uuid),
    public.kalmex_category_usage_cost(uuid,text),
    public.kalmex_chat_approval_propose(uuid,uuid,uuid,text,text,text,jsonb,integer),
    public.kalmex_chat_delete(uuid,uuid),
    public.kalmex_chat_directory_from_message(),
    public.kalmex_chat_history_search(uuid,uuid,text),
    public.kalmex_chat_list(uuid),
    public.kalmex_chat_pending_requests(uuid,uuid,text,integer,uuid),
    public.kalmex_chat_research_list(uuid),
    public.kalmex_chat_reveal_put(uuid,uuid,uuid,uuid,text[]),
    public.kalmex_chat_reveal_take(uuid,uuid,uuid,uuid,uuid),
    public.kalmex_chat_review_commit(uuid,uuid,text,jsonb),
    public.kalmex_chat_summaries_search(uuid,text,date,integer,integer),
    public.kalmex_chat_summary_commit(uuid,uuid,text,text,jsonb),
    public.kalmex_chat_summary_write(uuid,uuid,text,uuid,jsonb),
    public.kalmex_counted_spend(numeric,numeric,timestamp with time zone,numeric),
    public.kalmex_fact_forget(uuid,uuid),
    public.kalmex_fact_forget_card(uuid,uuid),
    public.kalmex_fact_forget_card(uuid,uuid,uuid[],text[]),
    public.kalmex_fact_forget_v2(uuid,uuid),
    public.kalmex_fact_read(uuid,text[]),
    public.kalmex_fact_read_v2(uuid,text[]),
    public.kalmex_front_tap_v2(uuid,uuid,uuid,integer,jsonb),
    public.kalmex_invite_delivery_list(uuid),
    public.kalmex_job_allowance(uuid,uuid,numeric,numeric),
    public.kalmex_lead_group_keys(uuid),
    public.kalmex_lease_beat(uuid,text,uuid,uuid),
    public.kalmex_lease_release(uuid,text,uuid,uuid),
    public.kalmex_lease_take(uuid,text,uuid,text,text),
    public.kalmex_loop_heartbeats(),
    public.kalmex_memory_source_from_insert(),
    public.kalmex_model_retired_move(uuid),
    public.kalmex_old_work_end(integer),
    public.kalmex_open_sign_in_alert(text,text),
    public.kalmex_owner_work_cost(uuid),
    public.kalmex_password_admit(uuid),
    public.kalmex_password_attempt(text,uuid),
    public.kalmex_prepare_call(uuid,uuid,text,text,text,text,text,integer),
    public.kalmex_product_consent(uuid,boolean),
    public.kalmex_product_event(uuid,text,text,integer,timestamp with time zone),
    public.kalmex_product_event_v2(uuid,text,text,integer,timestamp with time zone),
    public.kalmex_product_event_v3(uuid,text,text,integer,timestamp with time zone),
    public.kalmex_product_first_win(uuid,uuid),
    public.kalmex_product_repeat_ran(uuid,uuid,uuid,text,boolean),
    public.kalmex_product_report(uuid),
    public.kalmex_product_report_v2(uuid),
    public.kalmex_profile_suggest(uuid,text,jsonb,text),
    public.kalmex_readonly_continuation_ready(),
    public.kalmex_record_call_event(uuid,uuid,text,jsonb,text),
    public.kalmex_record_call_permission(uuid,text,text,boolean),
    public.kalmex_record_unclaimed_sign_in(uuid,text,text),
    public.kalmex_recover_loop(uuid,uuid,boolean),
    public.kalmex_released_receipt_cost(),
    public.kalmex_request_event(uuid,uuid,uuid,text,jsonb),
    public.kalmex_request_note(uuid,uuid,uuid,text,jsonb),
    public.kalmex_request_outcome_v2(uuid,uuid,jsonb,uuid),
    public.kalmex_request_outcome_v3(uuid,uuid,jsonb,uuid,jsonb),
    public.kalmex_request_output_add(uuid,uuid,jsonb),
    public.kalmex_request_timing_add(uuid,uuid,jsonb),
    public.kalmex_reserve_call(uuid,uuid),
    public.kalmex_reserve_call_permission(uuid,text),
    public.kalmex_save_birthday(uuid,integer,integer,integer,boolean),
    public.kalmex_scoped_session_cost_recovery_page(uuid,uuid,integer),
    public.kalmex_scoped_work_cost_recovery_page(uuid,uuid,integer),
    public.kalmex_session_cost_recovery_page(uuid,integer),
    public.kalmex_set_spend_cap(uuid,numeric),
    public.kalmex_shared_birthdays(uuid),
    public.kalmex_sign_ins_to_check(integer,integer),
    public.kalmex_spending_view(uuid,numeric,numeric,integer,integer),
    public.kalmex_try_jsonb(text),
    public.kalmex_update_call(uuid,uuid,jsonb,text[]),
    public.kalmex_usage_all(text,date,date),
    public.kalmex_usage_business_figures(uuid,text,date,date),
    public.kalmex_usage_figures(uuid,text,date,date),
    public.kalmex_usage_period(uuid,text,date,date),
    public.kalmex_usage_period_bounds(uuid,text,date,date),
    public.kalmex_usage_period_open(uuid,text,date,date),
    public.kalmex_usage_readable_period(uuid,text,date,date),
    public.kalmex_work_action_claim(uuid,uuid,uuid,text,text),
    public.kalmex_work_action_claim_v2(uuid,uuid,uuid,text,text),
    public.kalmex_work_action_close(uuid,uuid,uuid,text,text,jsonb),
    public.kalmex_work_answer(uuid,uuid,uuid,jsonb),
    public.kalmex_work_answer_v2(uuid,uuid,uuid,jsonb),
    public.kalmex_work_checkpoint_save(uuid,uuid,uuid,jsonb),
    public.kalmex_work_checkpoint_save_v2(uuid,uuid,uuid,jsonb,bigint),
    public.kalmex_work_cost_recovery_page(uuid,integer),
    public.kalmex_work_forget_sweep(),
    public.kalmex_work_hold(uuid,uuid,uuid),
    public.kalmex_work_info_answer(uuid,uuid,jsonb),
    public.kalmex_work_info_answer_v2(uuid,uuid,jsonb,uuid),
    public.kalmex_work_made_save(uuid,uuid,uuid,jsonb),
    public.kalmex_work_model_access(uuid,uuid,uuid[],uuid[],uuid[],uuid,boolean,timestamp with time zone),
    public.kalmex_work_overview(uuid),
    public.kalmex_work_pause(uuid,uuid),
    public.kalmex_work_plan_decide(uuid,uuid,text,text),
    public.kalmex_work_plan_decide_v2(uuid,uuid,text,text),
    public.kalmex_work_plan_edit(uuid,uuid,jsonb),
    public.kalmex_work_plan_keep(uuid,uuid,uuid,text),
    public.kalmex_work_registry(uuid,text[],integer),
    public.kalmex_work_registry_for_model(uuid,text[],integer),
    public.kalmex_work_reserve(uuid,uuid,uuid,jsonb),
    public.kalmex_work_reserve(uuid,uuid,uuid,uuid,jsonb),
    public.kalmex_work_resume(uuid,uuid),
    public.kalmex_work_resume_held(uuid),
    public.kalmex_work_resume_v2(uuid,uuid),
    public.kalmex_work_settings_save(uuid,jsonb),
    public.kalmex_work_steer(uuid,uuid,text),
    public.kalmex_work_steer(uuid,uuid,text,uuid),
    public.kalmex_work_step_reads(uuid,uuid,uuid,integer,text[]),
    public.kalmex_work_stop(uuid,uuid),
    public.kalmex_work_stop_if_forgotten(uuid,uuid),
    public.kalmex_work_stop_ref(uuid,text),
    public.kalmex_work_stop_v2(uuid,uuid),
    public.kalmex_work_wake(uuid,uuid,uuid),
    public.match_kalmex_memories(uuid,text,vector,integer),
    public.match_kalmex_memories_with_origin(uuid,text,vector,integer),
    public.match_memories(vector,uuid,integer),
    public.measure_kalmex_session_spend(uuid,uuid,uuid,numeric),
    public.measure_kalmex_work_spend(uuid,text,uuid,uuid,numeric),
    public.open_kalmex_session_receipts(uuid,uuid,uuid),
    public.open_kalmex_spend_session(uuid,uuid,uuid,integer,numeric),
    public.protect_guide_revision(),
    public.read_kalmex_owner_record(uuid,text,uuid),
    public.read_kalmex_session_receipts(uuid,uuid,uuid),
    public.read_kalmex_work_dependencies(uuid,uuid,uuid,jsonb,uuid[]),
    public.record_guide_revision(),
    public.record_kalmex_session_expense(uuid,uuid,uuid),
    public.record_kalmex_work_receipt_expense(uuid,uuid),
    public.recover_shared_work(),
    public.release_kalmex_stale_reservation(uuid,uuid,text),
    public.reserve_kalmex_scoped_session_spend(uuid,uuid,uuid,text,numeric,numeric,text,numeric,text[],text[]),
    public.reserve_kalmex_session_spend(uuid,uuid,uuid,text,numeric,numeric),
    public.reserve_kalmex_work_spend(uuid,text,uuid,uuid,text,numeric,numeric,numeric,numeric),
    public.save_guide_revision(uuid,text,text,bigint,text,text),
    public.save_kalmex_owner_loop(uuid,uuid,uuid,integer,uuid,text,uuid,jsonb,jsonb),
    public.save_kalmex_owner_record(uuid,uuid,uuid,integer,uuid,text,uuid,jsonb),
    public.save_kalmex_owner_task(uuid,uuid,uuid,integer,uuid,text,uuid,jsonb),
    public.save_kalmex_question_answer(uuid,uuid,jsonb,text,text,jsonb,jsonb),
    public.save_kalmex_session_receipt(uuid,uuid,uuid,uuid,numeric,numeric,jsonb),
    public.search_memories(uuid,text,integer),
    public.set_kalmex_job_allowance(uuid,uuid,numeric,integer,numeric),
    public.settle_kalmex_work_receipt(uuid,text,uuid,uuid,numeric,jsonb),
    public.touch_shared_work(uuid,text,uuid,text,jsonb),
    public.unreserved_kalmex_work_cost(uuid),
    public.yield_kalmex_readonly_work(uuid,text,uuid);
