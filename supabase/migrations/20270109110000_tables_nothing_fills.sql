-- Six tables nothing fills and the functions only they, or routes no page called, needed: the cards of Google Maps (kalmex_chat_maps), the record of
-- a search (kalmex_research_records), the movable cards of the first deck and their versions (kalmex_decks, kalmex_deck_versions), what Kalmex once
-- suggested for the business profile (kalmex_profile_suggestions) and the phones of an app that does not exist (push_tokens). With them go four kinds
-- of events of a chat that only the older engine wrote (a look-up, a notice, the older card of an approval), the older engine's list of addresses
-- behind a saved result, and the switch of that older card.
--
-- kalmex:contract v0.1.0 and v0.1.1 do not run on this database since the file before this one: the program and the database are upgraded together.
-- kalmex:reviewed The functions below are the ones in use, without the step for a table that leaves or an event nobody writes.
--
-- Nothing a person wrote is thrown away: when a table that could hold somebody's words holds a row, the file stops before it changes anything.

do $$
declare
    place text;
    held boolean;
begin
    foreach place in array array['public.kalmex_chat_maps', 'public.kalmex_research_records', 'public.kalmex_decks', 'public.kalmex_deck_versions',
                                 'public.kalmex_profile_suggestions', 'public.push_tokens'] loop
        execute 'select exists (select from ' || place || ')' into held;
        if held then
            raise exception 'the table % still holds rows: nothing was changed', place
                using hint = 'Save these rows elsewhere and empty the table, then start the upgrade again.';
        end if;
    end loop;
end $$;

-- ------------------------------------------------------------------ the functions in use, without those steps

create or replace function kalmex_private.announce_access_change() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  if tg_op = 'DELETE' then
    insert into public.workspace_access_events (workspace_id, person_id, kind)
    values (old.workspace_id, old.user_id, 'removed');
  elsif new.role is distinct from old.role then
    insert into public.workspace_access_events (workspace_id, person_id, kind)
    values (new.workspace_id, new.user_id, 'role_changed');
  end if;
  delete from public.workspace_access_events where created_at < now() - interval '1 day';
  return null;
end $$;

create or replace function kalmex_private.kalmex_agent_receipt_record(p_user uuid, p_conversation uuid, p_turn uuid, p_job uuid, p_approval uuid, p_key text, p_entry jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public'
    AS $$
declare
  v_author uuid;
  r kalmex_agent_receipts;
  v_status text := p_entry ->> 'status';
begin
  select d.author_id into v_author from kalmex_chat_directory d where d.id = p_conversation and d.user_id = p_user;
  if v_author is null then
    raise exception 'Conversation unavailable';
  end if;
  if p_entry is null or jsonb_typeof(p_entry) <> 'object' then
    raise exception 'A receipt needs its entry';
  end if;
  insert into kalmex_agent_receipts as k (user_id, conversation_id, turn_id, job_id, approval_id, author_id,
                                          outcome_key, part, action, kind, status, summary, detail)
  values (p_user, p_conversation, p_turn, p_job, p_approval, v_author, p_key,
          left(coalesce(p_entry ->> 'part', ''), 300), left(coalesce(p_entry ->> 'action', ''), 200),
          p_entry ->> 'kind', v_status, left(coalesce(p_entry ->> 'summary', ''), 2000),
          coalesce(p_entry -> 'detail', '{}'::jsonb))
  on conflict (user_id, outcome_key) do update
     set status = excluded.status, summary = excluded.summary, detail = excluded.detail,
         approval_id = coalesce(excluded.approval_id, k.approval_id), job_id = coalesce(excluded.job_id, k.job_id),
         updated_at = now()
   where k.conversation_id = excluded.conversation_id
     and (k.status in ('waiting_approval', 'running', 'paused', 'asked') or k.status = excluded.status)
  returning * into r;
  if r.id is null then
    select * into r from kalmex_agent_receipts where user_id = p_user and outcome_key = p_key;
  end if;
  return to_jsonb(r);
end $$;

create or replace function kalmex_private.kalmex_chat_erase(p_user uuid, p_chat uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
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

create or replace function kalmex_private.kalmex_forget_scan_page_v2(p_user uuid, p_forget uuid, p_after uuid, p_limit integer) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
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

create or replace function kalmex_private.kalmex_request_note_v2(p_user uuid, p_request uuid, p_lease uuid, p_type text, p_data jsonb, p_event_id uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_chat uuid;
  v_seq bigint;
begin
  if p_event_id is null then
    raise exception 'A note names its id' using errcode = '22023';
  end if;
  if p_type is distinct from 'request.charged' then
    raise exception 'This event is written only by its own function' using errcode = '22023';
  end if;
  if p_lease is null then
    raise exception 'A note names its lease' using errcode = '22023';
  end if;
  if p_data is null or jsonb_typeof(p_data) <> 'object' or pg_column_size(p_data) > 8192 then
    raise exception 'A note is an object under 8 KB' using errcode = '22023';
  end if;
  select q.conversation_id into v_chat from public.kalmex_requests q
  where q.id = p_request and q.user_id = p_user;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', v_chat);
  perform pg_advisory_xact_lock(hashtextextended(v_chat::text, 0));
  select i.seq into v_seq from kalmex_private.request_event_ids i
  where i.conversation_id = v_chat and i.event_id = p_event_id and i.user_id = p_user;
  if found then
    return jsonb_build_object('seq', v_seq, 'replay', true);       -- the first ask landed: nothing more is written
  end if;
  if not exists (select 1 from kalmex_private.front_leases x
                 where x.request_id = p_request and x.user_id = p_user and x.token = p_lease
                   and x.until > clock_timestamp()) then
    raise exception 'Another writer holds this request' using errcode = '55000', hint = 'lease';
  end if;
  v_seq := kalmex_private.request_event_append(p_user, v_chat, p_request, p_type, p_data);
  insert into kalmex_private.request_event_ids (conversation_id, event_id, user_id, seq)
  values (v_chat, p_event_id, p_user, v_seq);
  return jsonb_build_object('seq', v_seq);
end $$;

create or replace function public.kalmex_open_item_rows(p_user uuid, p_chat uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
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
      and not d.listed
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

-- ------------------------------------------------------------------ the lists, and what the older engine left in rows that stay

delete from kalmex_private.chat_erase_sources where schema_name = 'public' and table_name in ('kalmex_chat_maps', 'kalmex_research_records');
delete from kalmex_private.word_places where schema_name = 'public' and table_name in ('kalmex_chat_maps', 'kalmex_research_records');
delete from kalmex_private.live_sources where (source, kind) in (('approval.opened', 'actions.waiting'), ('approval.decided', 'actions.waiting'));
delete from public.kalmex_feature_flags where key = 'chat_approvals';
delete from public.kalmex_request_events where type in ('approval.opened', 'approval.decided', 'notice', 'lookup.done');
update public.kalmex_chat_results set inputs = inputs #- '{brief,search_proof}' where inputs -> 'brief' ? 'search_proof';

alter table public.kalmex_request_events
    drop constraint kalmex_request_events_type_check,
    add constraint kalmex_request_events_type_check check (type in ('request.received', 'request.outcome', 'answer.committed', 'request.state',
        'receipt.recorded', 'output.added', 'form.answered', 'request.charged', 'memory.hidden', 'action.opened', 'action.changed'));

-- ------------------------------------------------------------------ what leaves

drop function
    public.kalmex_chat_research_for_model(uuid);

drop trigger push_tokens_stamp_person on public.push_tokens;

drop function
    public.compare_kalmex_owner_settings(uuid,jsonb,jsonb),
    public.kalmex_deck_change(uuid,uuid,integer,text,jsonb,integer),
    public.kalmex_deck_open(uuid),
    public.kalmex_metric_count(uuid,text),
    public.kalmex_open_item_lookup(uuid,uuid),
    public.kalmex_profile_decide(uuid,boolean),
    public.kalmex_push_targets(uuid),
    public.kalmex_request_event_v2(uuid,uuid,uuid,text,jsonb,uuid),
    public.kalmex_research_keep(uuid,uuid,uuid,text,jsonb,text),
    public.kalmex_research_save(uuid,uuid,text,jsonb,text),
    public.kalmex_usage_totals(uuid,timestamp with time zone,timestamp with time zone),
    public.kalmex_week_metric_count(uuid,text),
    public.kalmex_workspace_invites(uuid),
    public.kalmex_workspace_owner_emails(uuid),
    kalmex_private.compare_kalmex_owner_settings(uuid,jsonb,jsonb),
    kalmex_private.kalmex_deck_change(uuid,uuid,integer,text,jsonb,integer),
    kalmex_private.kalmex_deck_open(uuid),
    kalmex_private.kalmex_metric_count(uuid,text),
    kalmex_private.kalmex_profile_decide(uuid,boolean),
    kalmex_private.kalmex_request_event_v2(uuid,uuid,uuid,text,jsonb,uuid),
    kalmex_private.kalmex_research_save(uuid,uuid,text,jsonb,text),
    kalmex_private.kalmex_usage_totals(uuid,timestamp with time zone,timestamp with time zone),
    kalmex_private.kalmex_week_metric_count(uuid,text),
    kalmex_private.deck_size_offered(text,integer,integer),
    kalmex_private.deck_size_table(),
    kalmex_private.stamp_push_token();

drop table
    public.kalmex_chat_maps, public.kalmex_research_records, public.kalmex_deck_versions, public.kalmex_decks, public.kalmex_profile_suggestions, public.push_tokens;
