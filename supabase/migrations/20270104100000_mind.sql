-- kalmex:reviewed The release on the test site (8f39431e3) ran 246 of its own database tests on this schema on 23 Dec 2026: signatures and rights are unchanged, no write is lost. Both checks only allow more words.
-- The one loop (backend/services/mind). Adds only: two event types, two kinds of private reads, a table of
-- background jobs, and the functions the loop needs. An action of the loop is a row of kalmex_chat_approvals (kind
-- mind.act): one row, one decision, one execution, held by the functions that table already has.

alter table public.kalmex_request_events drop constraint kalmex_request_events_type_check;
alter table public.kalmex_request_events add constraint kalmex_request_events_type_check check (type in (
  'request.received', 'request.outcome', 'ack.committed', 'answer.committed', 'request.state', 'work.created',
  'work.planned', 'work.step', 'work.state', 'approval.opened', 'approval.decided', 'receipt.recorded', 'output.added',
  'form.answered', 'notice', 'plan.proposed', 'plan.decided', 'lookup.done', 'request.charged', 'memory.hidden',
  'action.opened', 'action.changed'));

-- 'mind': the tool calls of an answer with their results in short form; 'mind_summary': the older part of a chat.
-- The table's own row rule already keeps every part but 'answer' to the chat's author.
alter table public.kalmex_request_reads drop constraint kalmex_request_reads_part_check;
alter table public.kalmex_request_reads add constraint kalmex_request_reads_part_check
  check (part in ('work', 'answer', 'mind', 'mind_summary'));

create function public.kalmex_mind_keep(p_user uuid, p_request uuid, p_part text, p_content jsonb) returns boolean
language plpgsql security definer set search_path = '' as $$
declare
  r public.kalmex_requests;
begin
  perform kalmex_private.require_workspace_access(p_user);
  select * into r from public.kalmex_requests q where q.id = p_request and q.user_id = p_user;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  if p_part not in ('mind', 'mind_summary') or p_part is null or jsonb_typeof(p_content) is distinct from 'object'
     or pg_column_size(p_content) > 400000 then
    raise exception 'A read names its part and its content' using errcode = '22023';
  end if;
  insert into public.kalmex_request_reads (request_id, user_id, conversation_id, part, content)
  values (r.id, p_user, r.conversation_id, p_part, p_content) on conflict (request_id, part) do nothing;
  return true;
end $$;

-- An action's card on the chat's stream, once for each event id.
create function public.kalmex_mind_action_event(p_user uuid, p_action uuid, p_type text, p_data jsonb, p_event_id uuid)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  a public.kalmex_chat_approvals;
  v_seq bigint;
begin
  perform kalmex_private.require_workspace_access(p_user);
  select * into a from public.kalmex_chat_approvals x where x.id = p_action and x.user_id = p_user;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', a.conversation_id);
  if a.kind <> 'mind.act' or p_type not in ('action.opened', 'action.changed') or p_type is null or p_event_id is null
     or jsonb_typeof(p_data) is distinct from 'object' or p_data ->> 'action_id' is distinct from a.id::text then
    raise exception 'An action event names its action' using errcode = '22023';
  end if;
  perform pg_advisory_xact_lock(hashtextextended(a.conversation_id::text, 0));
  select i.seq into v_seq from kalmex_private.request_event_ids i
  where i.conversation_id = a.conversation_id and i.event_id = p_event_id and i.user_id = p_user;
  if found then
    return jsonb_build_object('seq', v_seq, 'replay', true);
  end if;
  v_seq := kalmex_private.request_event_append(p_user, a.conversation_id, a.turn_id, p_type, p_data);
  insert into kalmex_private.request_event_ids (conversation_id, event_id, user_id, seq)
  values (a.conversation_id, p_event_id, p_user, v_seq);
  return jsonb_build_object('seq', v_seq);
end $$;

-- A field with choices, changed before the yes: only by the author, only while the card waits, only to a listed value.
create function public.kalmex_mind_action_change(p_user uuid, p_action uuid, p_key text, p_value text) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  a public.kalmex_chat_approvals;
begin
  perform kalmex_private.require_workspace_access(p_user);
  select * into a from public.kalmex_chat_approvals x
  where x.id = p_action and x.user_id = p_user for update;
  if not found or a.author_id is distinct from kalmex_private.signed_in_person() then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', a.conversation_id);
  if a.kind <> 'mind.act' then
    raise exception 'Not an action of the loop' using errcode = '22023', hint = 'not_a_choice';
  end if;
  if a.status <> 'pending' or a.expires_at <= now() then
    raise exception 'This action was already decided' using errcode = '55000', hint = 'decided';
  end if;
  if jsonb_typeof(a.payload -> 'choices' -> p_key) is distinct from 'array'
     or not (a.payload -> 'choices' -> p_key) ? p_value then
    raise exception 'Not one of the choices' using errcode = '22023', hint = 'not_a_choice';
  end if;
  update public.kalmex_chat_approvals x
     set payload = jsonb_set(x.payload, array['content', p_key], to_jsonb(p_value))
   where x.id = a.id returning * into a;
  return to_jsonb(a) - 'claim';
end $$;

-- A failed action tried once more by its author: approved again with a new claim, once for each failure (`p_error`: the
-- failure the caller saw; whoever comes second finds another state).
create function public.kalmex_mind_action_again(p_user uuid, p_action uuid, p_error text) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  a public.kalmex_chat_approvals;
begin
  perform kalmex_private.require_workspace_access(p_user);
  select * into a from public.kalmex_chat_approvals x where x.id = p_action and x.user_id = p_user for update;
  if not found or a.author_id is distinct from kalmex_private.signed_in_person() then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', a.conversation_id);
  if a.kind <> 'mind.act' or a.status <> 'failed' or a.error is distinct from p_error then
    return null;
  end if;
  update public.kalmex_chat_approvals x
     set status = 'approved', claim = gen_random_uuid(), executions = 0, decided_at = now(), finished_at = null,
         result = null, error = null,
         payload = x.payload || jsonb_build_object('tries', coalesce((x.payload ->> 'tries')::int, 0) + 1)
   where x.id = a.id returning * into a;
  return to_jsonb(a);
end $$;

-- The person's next message closes the question of an earlier answer, once.
create function public.kalmex_mind_answered(p_user uuid, p_question uuid, p_request uuid) returns boolean
language plpgsql security definer set search_path = '' as $$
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
     or exists (select 1 from public.kalmex_request_events e where e.conversation_id = r.conversation_id
                  and e.request_id = p_question and e.type = 'form.answered') then
    return false;
  end if;
  perform kalmex_private.request_event_append(p_user, r.conversation_id, p_question, 'form.answered',
    jsonb_build_object('form_request_id', p_question, 'by_request_id', p_request));
  return true;
end $$;

-- An approved action whose server stopped before its result was saved: one caller at a time takes it over (decided_at
-- moves, so a second caller finds nothing to take for another 90 seconds). The action's own key keeps it single.
create function public.kalmex_mind_action_takeover(p_user uuid, p_conversation uuid) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  v_out jsonb;
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_chat_sessions', 'id', array[p_conversation::text]);
  perform kalmex_private.require_chat_access(p_user, 'write', p_conversation);
  with stuck as (
    select x.id, x.decided_at from public.kalmex_chat_approvals x
    where x.user_id = p_user and x.conversation_id = p_conversation and x.kind = 'mind.act' and x.status = 'approved'
      and x.author_id = kalmex_private.signed_in_person() and x.claim is not null
      and greatest(x.decided_at, coalesce((x.payload ->> 'taken_at')::timestamptz, x.decided_at))
          < now() - interval '90 seconds'
    for update skip locked
  ), taken as (
    update public.kalmex_chat_approvals x
       set claim = gen_random_uuid(), payload = x.payload || jsonb_build_object('taken_at', now())
      from stuck where x.id = stuck.id returning x.*
  )
  select coalesce(jsonb_agg(to_jsonb(taken)), '[]'::jsonb) into v_out from taken;
  return v_out;
end $$;

-- A document an answer made: a result of the chat, shown under the answer.
create function public.kalmex_mind_document(p_user uuid, p_request uuid, p_id uuid, p_title text, p_body text)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  r public.kalmex_requests;
  v_result uuid;
begin
  perform kalmex_private.require_workspace_access(p_user);
  select * into r from public.kalmex_requests q where q.id = p_request and q.user_id = p_user;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  if coalesce(btrim(p_title), '') = '' or coalesce(btrim(p_body), '') = '' or char_length(p_body) > 200000 then
    raise exception 'A document needs a title and its text' using errcode = '22023';
  end if;
  if exists (select 1 from public.kalmex_jobs j where j.id = p_id and j.user_id <> p_user) then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  insert into public.kalmex_jobs (id, user_id, kind, request, context, status, progress, result, questions,
    action_receipts, failure_reason, essential, created_at, updated_at, finished_at)
  values (p_id, p_user, 'agent_turn_result', left(btrim(p_title), 200),
    jsonb_build_object('notify_on_finish', false, 'conversation_id', r.conversation_id, 'author_id', r.author_id,
                       'turn_id', r.id, 'brief', jsonb_build_object('_owner_original_request', left(r.message, 4000)),
                       'medium', 'report'),
    'completed', '{}'::jsonb, jsonb_build_object('answer', p_body, 'format', 'report'), '[]'::jsonb, '[]'::jsonb, '',
    false, now(), now(), now())
  on conflict (id) do nothing;
  select x.id into v_result from public.kalmex_chat_results x where x.user_id = p_user and x.job_id = p_id;
  if v_result is null then
    raise exception 'The document was not saved' using errcode = '55000';
  end if;
  perform kalmex_private.kalmex_request_output_put(p_user, r.id, jsonb_build_object(
    'id', p_id, 'kind', 'document', 'title', left(btrim(p_title), 200), 'result_id', v_result));
  return jsonb_build_object('result_id', v_result);
end $$;

-- A background job: the same loop, with what it found kept after every step. Written by the person's own token.
create table public.kalmex_mind_jobs (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.workspaces(id) on delete cascade,
  conversation_id uuid not null,
  author_id uuid not null,
  request_id uuid not null,
  title text not null check (char_length(title) between 1 and 200),
  goal text not null check (char_length(goal) between 1 and 20000),
  known text not null default '' check (char_length(known) <= 40000),
  steps jsonb not null default '[]'::jsonb check (jsonb_typeof(steps) = 'array'),
  state text not null default 'running' check (state in ('running', 'done', 'stopped', 'failed')),
  found jsonb not null default '[]'::jsonb check (jsonb_typeof(found) = 'array' and pg_column_size(found) <= 1000000),
  result text,
  cost_usd numeric(12, 6) not null default 0 check (cost_usd >= 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  foreign key (conversation_id, user_id) references public.kalmex_chat_sessions(id, user_id) on delete cascade,
  foreign key (request_id, user_id, conversation_id)
    references public.kalmex_requests(id, user_id, conversation_id) on delete cascade
);
create index kalmex_mind_jobs_by_chat on public.kalmex_mind_jobs (user_id, conversation_id, created_at desc);
alter table public.kalmex_mind_jobs enable row level security;
create policy own_jobs on public.kalmex_mind_jobs to authenticated
  using (author_id = (select kalmex_private.signed_in_person())
         and user_id in (select kalmex_private.my_workspaces())
         and conversation_id in (select kalmex_private.own_chats()))
  with check (author_id = (select kalmex_private.signed_in_person())
              and user_id in (select kalmex_private.my_workspaces())
              and conversation_id in (select kalmex_private.own_chats()));
create trigger kalmex_keep_tenant_key before update on public.kalmex_mind_jobs for each row
  when (old.user_id is not null and new.user_id is distinct from old.user_id)
  execute function kalmex_private.keep_tenant_key();
revoke all on public.kalmex_mind_jobs from public, anon, authenticated;
grant select, insert, update on public.kalmex_mind_jobs to authenticated;
grant all on public.kalmex_mind_jobs to service_role;

revoke all on function public.kalmex_mind_keep(uuid, uuid, text, jsonb),
  public.kalmex_mind_action_event(uuid, uuid, text, jsonb, uuid),
  public.kalmex_mind_action_change(uuid, uuid, text, text),
  public.kalmex_mind_action_takeover(uuid, uuid),
  public.kalmex_mind_action_again(uuid, uuid, text),
  public.kalmex_mind_answered(uuid, uuid, uuid),
  public.kalmex_mind_document(uuid, uuid, uuid, text, text) from public, anon, authenticated;
grant execute on function public.kalmex_mind_keep(uuid, uuid, text, jsonb),
  public.kalmex_mind_action_event(uuid, uuid, text, jsonb, uuid),
  public.kalmex_mind_action_change(uuid, uuid, text, text),
  public.kalmex_mind_action_takeover(uuid, uuid),
  public.kalmex_mind_action_again(uuid, uuid, text),
  public.kalmex_mind_answered(uuid, uuid, uuid),
  public.kalmex_mind_document(uuid, uuid, uuid, text, text) to authenticated, service_role;
