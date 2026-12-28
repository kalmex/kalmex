-- kalmex:reviewed The release on the test site (8f39431e3) ran 246 of its own database tests on this schema on 23 Dec 2026: signatures and rights are unchanged, no write is lost. Links of an answer stand in kalmex_request_reads; the live release shows an answer of those minutes without them.
-- A record says what happened and points to what was read. It never carries the content.
--
-- What a chat read for a background work (mails, pages, files, sealed) was stored inside the plan of the work, and the
-- plan was copied into the plan version and into two events. What an answer was made from (the lines and where each came
-- from, every link of every page read) was stored inside the answer's notes and links, and copied into its event. All of
-- these have a size limit, so a few long mails were enough for the database to refuse the work or the answer itself.
--
--   kalmex_request_reads              the one home of what a request read: `work` (what the chat handed to its work) and
--                                     `answer` (what its answer was made from). It has the row rules of the answers, goes
--                                     with its request, and has no size limit: it grows with what was read.
--   the work's plan                   names it: {"chat_reads": {"ref": "work", "count", "sha256", "tools"}}
--   the answer's notes                keep a short stub in the place of each note that lives in the home
--   plan.proposed, plan.decided       carry the ids, the state and the price; the reader takes the plan itself from
--                                     kalmex_work_plans, which is written once, with the reader's own rights
--   answer.committed                  leaves a part to its row when the whole would not fit, and names it (`in_row`)
--
-- Rows written before this file keep their content inline and are read as they are.

create table public.kalmex_request_reads (
  request_id uuid not null,
  user_id uuid not null references public.workspaces(id) on delete cascade,
  conversation_id uuid not null,
  part text not null check (part in ('work', 'answer')),
  content jsonb not null check (jsonb_typeof(content) = 'object'),
  created_at timestamptz not null default now(),
  primary key (request_id, part),
  constraint kalmex_request_reads_request_same_workspace foreign key (request_id, user_id, conversation_id)
    references public.kalmex_requests (id, user_id, conversation_id) on delete cascade
);
comment on table public.kalmex_request_reads is
  'What a request read, in one place: handed to its work (sealed) or behind its answer. Records point here and never copy it. Written only by the outcome and answer functions.';
comment on column public.kalmex_request_reads.user_id is 'Tenant key: the workspace id.';
create index kalmex_request_reads_by_chat on public.kalmex_request_reads (user_id, conversation_id);

create trigger kalmex_keep_tenant_key before update on public.kalmex_request_reads
for each row when (old.user_id is not null and new.user_id is distinct from old.user_id)
execute function kalmex_private.keep_tenant_key();

create function kalmex_private.request_reads_never_change() returns trigger
language plpgsql set search_path = '' as $$
begin
  raise exception 'what a request read is never changed' using errcode = '42501';
end $$;
create trigger kalmex_request_reads_never_change before update on public.kalmex_request_reads
for each row execute function kalmex_private.request_reads_never_change();

alter table public.kalmex_request_reads enable row level security;
revoke all on public.kalmex_request_reads from public, anon, authenticated, service_role;
grant select on public.kalmex_request_reads to authenticated, service_role;
-- the answer's part is read like the answer; what the chat handed to a work is the author's own reading, so a colleague who
-- can open a shared chat never gets it
create policy chat_read on public.kalmex_request_reads for select to authenticated using (
  user_id in (select kalmex_private.my_workspaces())
  and conversation_id in (select kalmex_private.readable_chats())
  and (part = 'answer' or conversation_id in (select kalmex_private.own_chats())));
create policy chat_trash_select on public.kalmex_request_reads as restrictive for select to authenticated
  using ((user_id, conversation_id) not in (select * from kalmex_private.trash_hidden_chats(false)));
create policy fact_links on public.kalmex_request_reads as restrictive for select to authenticated
  using (request_id not in (select kalmex_private.hidden_derivatives()));

insert into kalmex_private.chat_erase_sources (schema_name, table_name, column_name, treatment, reason) values
  ('public', 'kalmex_request_reads', 'content', 'D', 'Chat-owned row: removed with its request'),
  ('public', 'kalmex_request_reads', 'part', 'D', 'Chat-owned row: removed with its request');

-- An answer that asked to forget something is emptied when the fact is forgotten: what it was made from goes with it.
create function kalmex_private.forgotten_answer_reads() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  delete from public.kalmex_request_reads r where r.request_id = new.request_id and r.user_id = new.user_id
    and r.part = 'answer';
  return null;
end $$;
create trigger forgotten_answer_reads after update of notes on public.kalmex_request_answers
for each row when (new.notes = '[{"forgotten": true}]'::jsonb)
execute function kalmex_private.forgotten_answer_reads();

-- The notes of an answer in two parts: {"kept": what the row holds, "apart": [{"at", "note"}]}. What was read or
-- written out goes to the home always. Any other note goes too when the notes are still long, the longest first, so no
-- note can make an answer impossible to save. In its place stays a stub, with the fact ids a forget looks for.
create function kalmex_private.answer_notes_apart(p_notes jsonb) returns jsonb
language plpgsql immutable set search_path = '' as $$
declare
  v_kept jsonb := case when jsonb_typeof(p_notes) = 'array' then p_notes else '[]'::jsonb end;
  v_apart jsonb := '[]'::jsonb;
  n record;
  v_long boolean := false;
begin
  loop
    select x.note, (x.ord - 1)::int as at into n
    from jsonb_array_elements(v_kept) with ordinality x(note, ord)
    where jsonb_typeof(x.note) = 'object' and not x.note ? 'apart'
      and case when v_long then not x.note ?| array['own_lines', 'refusals', 'new_request']
               else x.note ?| array['origins', 'plain_lines', 'search_proof', 'draft'] end
    order by pg_column_size(x.note) desc, x.ord limit 1;
    if not found then
      exit when v_long;
      v_long := true;
    end if;
    exit when v_long and pg_column_size(v_kept) <= 4096;
    continue when n.note is null;
    v_apart := v_apart || jsonb_build_array(jsonb_build_object('at', n.at, 'note', n.note));
    v_kept := jsonb_set(v_kept, array[n.at::text], jsonb_build_object('apart',
        coalesce(n.note ->> 'key', (select k from jsonb_object_keys(n.note) k order by k limit 1), 'note'))
      || case when jsonb_typeof(n.note -> 'forget_confirm') = 'array' then jsonb_build_object('forget_confirm',
           (select coalesce(jsonb_agg(jsonb_build_object('ids', coalesce(f -> 'ids', '[]'::jsonb))), '[]'::jsonb)
            from jsonb_array_elements(n.note -> 'forget_confirm') f where jsonb_typeof(f) = 'object'))
         else '{}'::jsonb end);
  end loop;
  return jsonb_build_object('kept', v_kept, 'apart', v_apart);
end $$;

-- The notes as they were written: each stub replaced by its note, a stub whose note is gone left out.
create function kalmex_private.answer_notes_whole(p_kept jsonb, p_apart jsonb) returns jsonb
language sql immutable set search_path = '' as $$
  select coalesce(jsonb_agg(coalesce(x.note, k.note) order by k.ord), '[]'::jsonb)
  from jsonb_array_elements(case when jsonb_typeof(p_kept) = 'array' then p_kept else '[]'::jsonb end)
       with ordinality k(note, ord)
  left join lateral (
    select e -> 'note' as note from jsonb_array_elements(case when jsonb_typeof(p_apart) = 'array' then p_apart
                                                              else '[]'::jsonb end) e
    where (e ->> 'at')::bigint = k.ord - 1 limit 1) x on true
  where x.note is not null or jsonb_typeof(k.note) <> 'object' or not k.note ? 'apart'
$$;
revoke all on function kalmex_private.answer_notes_apart(jsonb), kalmex_private.answer_notes_whole(jsonb, jsonb),
  kalmex_private.request_reads_never_change(), kalmex_private.forgotten_answer_reads()
  from public, anon, authenticated, service_role;

-- The plan's events: the ids, the state and the price of a version. Its words, its counts and what was spent before it are
-- the version's own row.
create or replace function kalmex_private.work_plan_data(p_plan uuid) returns jsonb
language sql stable security definer set search_path = '' as $$
  select jsonb_build_object('work_item_id', p.work_item_id, 'plan_id', p.id, 'version', p.version, 'kind', p.kind,
    'cost', jsonb_build_object('low_usd', p.cost_low_usd, 'high_usd', p.cost_high_usd),
    'started_under_ask_amount', p.started_under_ask_amount, 'state', p.state, 'rule', p.rule,
    'decided_by', p.decided_by, 'decided_at', p.decided_at, 'approved_usd', p.approved_usd,
    'expires_at', p.expires_at, 'provisional', coalesce((p.estimate_inputs ->> 'provisional')::boolean, true),
    'author_id', w.author_id)
  from public.kalmex_work_plans p join public.kalmex_work_items w on w.id = p.work_item_id
  where p.id = p_plan
$$;

create or replace function kalmex_private.kalmex_request_outcome(p_user uuid, p_request uuid, p_outcome jsonb, p_lease uuid)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  r public.kalmex_requests;
  w public.kalmex_work_items;
  v_outcome text := p_outcome ->> 'outcome';
  v_work jsonb := coalesce(p_outcome -> 'work', '{}'::jsonb);
  v_answer jsonb;
  v_kind text;
  v_executor text;
  v_id uuid;
  v_job uuid;
begin
  if p_outcome is null or jsonb_typeof(p_outcome) <> 'object'
     or v_outcome is null or v_outcome not in ('answer', 'ask', 'cannot', 'control', 'delegate') then
    raise exception 'An outcome is answer, ask, cannot, control or delegate' using errcode = '22023';
  end if;
  r := kalmex_private.request_for_front(p_user, p_request, p_lease);
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  if v_outcome <> 'delegate' then
    v_answer := (case when jsonb_typeof(p_outcome -> 'answer') = 'object' then p_outcome -> 'answer' else '{}'::jsonb end)
      || jsonb_build_object('kind', v_outcome, 'written_by', 'conversation')
      -- the outcome's own fields, as given (a null inside routing, "front null", is kept: CONTRACT 10.4)
      || (select coalesce(jsonb_object_agg(x.key, x.value), '{}'::jsonb) from jsonb_each(p_outcome) x
          where x.key in ('basis', 'routing', 'timing', 'turn_metrics') and jsonb_typeof(x.value) <> 'null');
    if coalesce(btrim(v_answer ->> 'text'), '') = '' then
      raise exception 'An answer needs its kind and its words' using errcode = '22023';
    end if;
    return kalmex_private.request_answer_core(p_user, p_request, v_answer);
  end if;
  if coalesce(v_work ->> 'id', '') !~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' then
    v_work := v_work || jsonb_build_object('id', gen_random_uuid());
  end if;
  v_id := (v_work ->> 'id')::uuid;
  if r.outcome is not null then
    if r.outcome = 'delegate' and exists (select 1 from public.kalmex_work_items x where x.id = v_id and x.request_id = r.id) then
      return jsonb_build_object('replay', true, 'request_id', r.id, 'state', r.state, 'work_item_id', v_id);
    end if;
    raise exception 'This request already has its outcome' using errcode = '23505', hint = 'one answer';
  end if;
  if r.state <> 'received' then
    raise exception 'This outcome does not fit the request (%)', r.state using errcode = '55000';
  end if;
  if coalesce(btrim(p_outcome ->> 'ack'), '') = '' then
    raise exception 'A delegate outcome needs its ack' using errcode = '22023';
  end if;
  if exists (select 1 from public.kalmex_work_items x where x.id = v_id) then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  -- O4: at most three unfinished work items in one chat; the fourth is refused here, under the chat's lock
  if (select count(*) from public.kalmex_work_items x where x.user_id = p_user and x.conversation_id = r.conversation_id
        and x.state not in ('done', 'stopped', 'failed')) >= (select l.unfinished_work from kalmex_private.chat_limits l) then
    raise exception 'Three pieces of work are unfinished in this chat' using errcode = '55000', hint = 'work_limit';
  end if;
  v_kind := coalesce(v_work ->> 'kind', 'long');
  v_executor := coalesce(v_work ->> 'executor', case when v_kind = 'long' then 'worker' else 'inline' end);
  if v_executor = 'worker' then
    v_job := kalmex_private.work_handle(p_user, v_id,
      case when coalesce(v_work ->> 'job_id', '') ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
           then (v_work ->> 'job_id')::uuid end);
  end if;
  -- what the chat read for this work goes to its home first: the item's plan only names it
  if jsonb_typeof(v_work -> 'given') = 'object' then
    insert into public.kalmex_request_reads (request_id, user_id, conversation_id, part, content)
    values (r.id, p_user, r.conversation_id, 'work', v_work -> 'given');
  end if;
  insert into public.kalmex_work_items (id, user_id, request_id, conversation_id, author_id, kind, executor, title,
    brief, plan, budget_usd, job_id)
  values (v_id, p_user, r.id, r.conversation_id, r.author_id, v_kind, v_executor, v_work ->> 'title',
    coalesce(v_work ->> 'brief', ''),
    case when jsonb_typeof(v_work -> 'plan') = 'object' then v_work -> 'plan' else '{}'::jsonb end,
    coalesce(case when jsonb_typeof(v_work -> 'budget_usd') = 'number' then (v_work ->> 'budget_usd')::numeric end,
             case v_kind when 'think' then 0.30 when 'quick' then 0.50 else 3.00 end), v_job);
  select * into w from public.kalmex_work_items x where x.id = v_id;
  update public.kalmex_requests set state = 'working', outcome = 'delegate', basis = p_outcome ->> 'basis',
    routing = case when jsonb_typeof(p_outcome -> 'routing') = 'object' then p_outcome -> 'routing' || routing else routing end,
    timing = timing || case when jsonb_typeof(p_outcome -> 'timing') = 'object' then p_outcome -> 'timing' else '{}'::jsonb end,
    ack = btrim(p_outcome ->> 'ack'), ack_at = now(), live_part = null, live_text = null, live_at = now()
  where id = r.id
  returning * into r;
  perform kalmex_private.request_mirror(p_user, r.id, null,
    case when jsonb_typeof(p_outcome -> 'turn_metrics') = 'object' then p_outcome -> 'turn_metrics' end);
  perform kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'request.outcome',
    jsonb_build_object('outcome', r.outcome, 'basis', r.basis, 'routing', r.routing));
  perform kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'ack.committed',
    jsonb_build_object('text', r.ack, 'reply_to_seq', r.seq));
  perform kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'work.created',
    jsonb_build_object('work_item_id', w.id, 'kind', w.kind, 'title', w.title, 'executor', w.executor,
                       'budget_usd', w.budget_usd));
  perform kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'request.state',
    jsonb_build_object('state', r.state, 'failure', null));
  return jsonb_build_object('request_id', r.id, 'state', r.state, 'work_item_id', w.id, 'job_id', w.job_id);
end  $$;

create or replace function kalmex_private.request_answer_core(p_user uuid, p_request uuid, p_answer jsonb, p_checked_by text)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  r public.kalmex_requests;
  a public.kalmex_request_answers;
  w public.kalmex_work_items;
  v_kind text := p_answer ->> 'kind';
  v_by text := coalesce(p_answer ->> 'written_by', 'conversation');
  v_checked text := p_checked_by;
  v_state text;
  v_outputs jsonb;
  v_seq bigint;
  v_notes jsonb := kalmex_private.answer_notes_apart(p_answer -> 'notes');
  v_links jsonb := case when jsonb_typeof(p_answer -> 'links') = 'array' then p_answer -> 'links' else '[]'::jsonb end;
  v_data jsonb;
  v_field text;
begin
  if v_checked is not null and (v_checked <> 'ladder' or v_by <> 'work') then
    raise exception 'Only a work answer is stamped, and only by the ladder' using errcode = '22023';
  end if;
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
  if v_by = 'conversation' then
    if v_kind not in ('answer', 'ask', 'cannot', 'control') or r.state <> 'received' then
      raise exception 'This answer does not fit the request (%)', r.state using errcode = '55000';
    end if;
    v_state := 'answered';
  elsif v_by = 'work' then
    if coalesce(p_answer ->> 'work_item_id', '') !~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' then
      raise exception 'not found in this business' using errcode = '42501';
    end if;
    select * into w from public.kalmex_work_items x
    where x.id = (p_answer ->> 'work_item_id')::uuid and x.request_id = r.id and x.user_id = p_user for no key update;
    if not found then
      raise exception 'not found in this business' using errcode = '42501';
    end if;
    -- S18 - WORK-HANDOFF-S1 (design point 5): a result of work whose stop flag is set is never published
    if v_kind = 'result' and w.stop_requested_at is not null then
      raise exception 'This work was asked to stop; its result is not published' using errcode = '55000',
        hint = 'stopped';
    end if;
    v_state := case
      when v_kind = 'result' and r.state = 'working' and w.state in ('running', 'done') then 'done'
      when v_kind = 'stopped' and r.state in ('working', 'stopped') then 'stopped'
      when v_kind = 'failed' and r.state in ('working', 'failed') then 'failed' end;
    if v_state is null then
      raise exception 'This answer does not fit the request (%, work %)', r.state, w.state using errcode = '55000';
    end if;
  else
    raise exception 'An answer is written by the conversation or by the work' using errcode = '22023';
  end if;
  insert into public.kalmex_request_answers (request_id, user_id, conversation_id, kind, text, written_by,
    work_item_id, form, control, cannot, notes, links, option, cost_usd, checked_by)
  values (r.id, p_user, r.conversation_id, v_kind, p_answer ->> 'text', v_by, w.id,
    case when jsonb_typeof(p_answer -> 'form') = 'object' then p_answer -> 'form' end,
    case when jsonb_typeof(p_answer -> 'control') = 'object' then p_answer -> 'control' end,
    case when jsonb_typeof(p_answer -> 'cannot') = 'object' then p_answer -> 'cannot' end,
    v_notes -> 'kept', '[]'::jsonb,
    left(coalesce(p_answer ->> 'option', ''), 200),
    case when jsonb_typeof(p_answer -> 'cost_usd') = 'number' then (p_answer ->> 'cost_usd')::numeric end,
    v_checked)
  returning * into a;
  -- what the answer was made from, in its one home; the row and the event keep the stubs
  if v_notes -> 'apart' <> '[]'::jsonb or v_links <> '[]'::jsonb then
    insert into public.kalmex_request_reads (request_id, user_id, conversation_id, part, content)
    values (r.id, p_user, r.conversation_id, 'answer', jsonb_build_object('notes', v_notes -> 'apart', 'links', v_links));
  end if;
  if w.id is not null and w.state not in ('done', 'stopped', 'failed') then
    update public.kalmex_work_items set state = case v_state when 'done' then 'done' when 'stopped' then 'stopped'
                                                             else 'failed' end,
      waiting_for = null, pause_requested_at = null,
      finished_at = coalesce(finished_at, now()),
      reason_code = case when v_state = 'done' then reason_code else coalesce(reason_code, v_kind) end
    where id = w.id;
  end if;
  update public.kalmex_requests set state = v_state,
    outcome = coalesce(outcome, case when v_by = 'conversation' then v_kind end),
    basis = coalesce(basis, case when v_by = 'conversation' then p_answer ->> 'basis' end),
    routing = case when v_by = 'conversation' and jsonb_typeof(p_answer -> 'routing') = 'object'
                   then p_answer -> 'routing' || routing else routing end,
    timing = timing || case when jsonb_typeof(p_answer -> 'timing') = 'object' then p_answer -> 'timing' else '{}'::jsonb end,
    live_part = null, live_text = null, live_at = now(), answered_at = coalesce(answered_at, now()),
    finished_at = case when v_state in ('done', 'stopped', 'failed') then coalesce(finished_at, now()) else finished_at end,
    failure = case when v_state = 'failed' then coalesce(failure, jsonb_build_object('code', 'work_failed',
                                                                                     'plain_key', 'work_failed')) else failure end
  where id = r.id
  returning * into r;
  perform kalmex_private.request_mirror(p_user, r.id, null,
    case when jsonb_typeof(p_answer -> 'turn_metrics') = 'object' then p_answer -> 'turn_metrics' end);
  if v_by = 'conversation' then
    perform kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'request.outcome',
      jsonb_build_object('outcome', r.outcome, 'basis', r.basis, 'routing', r.routing));
  end if;
  select coalesce(jsonb_agg(jsonb_build_object('id', o.id, 'kind', o.kind, 'title', o.title, 'result_id', o.result_id)
                            order by o.created_at, o.id), '[]'::jsonb)
    into v_outputs from public.kalmex_request_outputs o
  where o.request_id = r.id and not exists (select 1 from public.kalmex_request_outputs n where n.revision_of = o.id);
  v_data := jsonb_build_object(
    'kind', a.kind, 'text', kalmex_private.event_text(a.text), 'text_chars', char_length(a.text),
    'written_by', a.written_by, 'work_item_id', a.work_item_id, 'form', a.form, 'control', a.control,
    'cannot', a.cannot, 'notes', a.notes, 'links', a.links, 'outputs', v_outputs, 'option', a.option,
    'cost_usd', a.cost_usd, 'reply_to_seq', r.seq);
  -- a part that would make the event too long stays in the answer's row, named, and its reader takes it from there
  foreach v_field in array array['text', 'form', 'cannot', 'control'] loop
    exit when pg_column_size(v_data) <= 24576;
    continue when jsonb_typeof(v_data -> v_field) = 'null';
    v_data := v_data || jsonb_build_object(v_field, null,
      'in_row', coalesce(v_data -> 'in_row', '[]'::jsonb) || to_jsonb(v_field));
  end loop;
  v_seq := kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'answer.committed', v_data);
  if w.id is not null then
    perform kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'work.state',
      kalmex_private.work_state_data(w.id, null));
  end if;
  perform kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'request.state',
    jsonb_build_object('state', r.state, 'failure', r.failure));
  return jsonb_build_object('request_id', r.id, 'kind', a.kind, 'state', r.state, 'seq', v_seq);
end  $$;

-- What a work was given is judged from its home too, so a forget stops the work as before.
create or replace function kalmex_private.work_model_hidden(w public.kalmex_work_items, p_requests uuid[] default '{}'::uuid[],
  p_turns uuid[] default '{}'::uuid[], p_facts uuid[] default '{}'::uuid[], p_legacy boolean default false,
  p_untraced timestamptz default null) returns boolean
language sql stable security definer set search_path = '' as $$
  with sources(source) as (
    values (w.checkpoint -> 'model_sources'), (w.plan -> 'model_sources')
    union all
    select coalesce(p.plan -> 'model_sources', 'null'::jsonb) from public.kalmex_work_plans p
    where p.user_id = w.user_id and p.work_item_id = w.id and p.state = 'proposed'
    union all
    select r.content -> 'model_sources' from public.kalmex_request_reads r
    where r.user_id = w.user_id and r.request_id = w.request_id and r.part = 'work' and r.content ? 'model_sources'
  ), ids(kind, id) as (
    select k.key, v.id::uuid from sources s
    cross join lateral jsonb_each(case when jsonb_typeof(s.source) = 'object' then s.source else '{}'::jsonb end) k
    cross join lateral jsonb_array_elements_text(
      case when jsonb_typeof(k.value) = 'array' then k.value else '[]'::jsonb end) v(id)
    where v.id ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
    union all select 'request', unnest(p_requests)
    union all select 'turn', unnest(p_turns)
    union all select 'fact', unnest(p_facts)
  ), untraced(at) as (
    -- text that came into the work's messages with no origin (a plan card's edit or answer, a tool that names none):
    -- it may hold anything the person said, so it is judged by the time it entered
    select least(p_untraced, min(case when s.source ->> 'untraced_since' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}'
                                      then (s.source ->> 'untraced_since')::timestamptz end))
    from sources s where jsonb_typeof(s.source) = 'object'
  ), notes(request_id, at) as (
    select case when n ->> 'request_id' ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
                then (n ->> 'request_id')::uuid end,
           case when n ->> 'at' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}' then (n ->> 'at')::timestamptz end
    from jsonb_array_elements(case when jsonb_typeof(w.steering) = 'array' then w.steering else '[]'::jsonb end) n
  )
  select case
    -- A finished work is judged by its own request only (design 3.2): the ids it was given and the facts it
    -- listed count only while it is still open, never after it has an answer.
    when w.state in ('done', 'stopped', 'failed') then
      kalmex_private.model_request_hidden(w.user_id, w.request_id)
    else
      -- the work's own request: hidden by a rule that read its words (R1 to R4). Rule R5 alone (a request that was
      -- only in flight when a forget began) does not stop a work: the work stops when it was given the fact.
      kalmex_private.model_request_hidden(w.user_id, w.request_id)
      -- what it copied: the requests and turns of its recent messages, hidden for any rule
      or exists (
        select 1 from ids i where i.kind in ('request', 'turn')
          and (case when i.kind = 'request' then kalmex_private.model_request_hidden(w.user_id, i.id)
                    else kalmex_private.model_is_hidden(w.user_id, i.kind, i.id) end
            or (i.kind = 'turn' and kalmex_private.model_request_hidden(w.user_id, i.id)))
      )
      -- the facts it was given: a forget that is done, or one that is still alive (F2's own 10 minute rule)
      or exists (
        select 1 from ids i where i.kind = 'fact'
          and (kalmex_private.fact_forget_open(w.user_id, i.id)
            or exists (select 1 from kalmex_private.forgets f
                       where f.user_id = w.user_id and f.state = 'done' and i.id = any(f.facts)))
      )
      -- untraced text: any forget that began after the first of it stops the work
      or exists (
        select 1 from untraced u, kalmex_private.forgets f
        where u.at is not null and f.user_id = w.user_id and f.begun_at >= u.at
          and (f.state = 'done' or exists (
            select 1 from unnest(f.facts) x(fact) where kalmex_private.fact_forget_open(w.user_id, x.fact)))
      )
      -- a steering note is judged by its own request; a note saved without one (an old note, a note typed on the
      -- Work page) by any forget that began after it
      or exists (
        select 1 from notes n
        where case when n.request_id is not null
                   then kalmex_private.model_request_hidden(w.user_id, n.request_id)
                   else exists (
                     select 1 from kalmex_private.forgets f
                     where f.user_id = w.user_id and f.begun_at >= coalesce(n.at, w.created_at)
                       and (f.state = 'done' or exists (
                         select 1 from unnest(f.facts) u(fact) where kalmex_private.fact_forget_open(w.user_id, u.fact))))
              end
      )
      -- work saved before this release has no list: a forget that began after it opened stops it
      or exists (
        select 1 from kalmex_private.forgets f
        where f.user_id = w.user_id and f.begun_at >= w.created_at
          and (f.state = 'done' or exists (
            select 1 from unnest(f.facts) u(fact) where kalmex_private.fact_forget_open(w.user_id, u.fact)))
          and (p_legacy
            or (w.checkpoint <> '{}'::jsonb and not w.checkpoint ? 'model_sources')
            or (w.plan <> '{}'::jsonb and not w.plan ? 'model_sources')
            or exists (select 1 from sources s where s.source = 'null'::jsonb))
      )
  end
$$;

create or replace function kalmex_private.link_work_sources() returns trigger
language plpgsql security definer set search_path = '' as $$
declare
  w public.kalmex_work_items;
begin
  if tg_table_name = 'kalmex_work_plans' then
    select * into w from public.kalmex_work_items where user_id=new.user_id and id=new.work_item_id;
    perform kalmex_private.link_fact_sources(w.user_id,w.request_id,w.author_id,new.plan->'model_sources');
  else
    if tg_op='INSERT' then
      perform kalmex_private.link_fact_sources(new.user_id,new.request_id,new.author_id,
        (select r.content->'model_sources' from public.kalmex_request_reads r
          where r.user_id=new.user_id and r.request_id=new.request_id and r.part='work'));
    end if;
    if tg_op='INSERT' or new.plan->'model_sources' is distinct from old.plan->'model_sources' then
      perform kalmex_private.link_fact_sources(new.user_id,new.request_id,new.author_id,new.plan->'model_sources');
    end if;
    -- While running, the checkpoint already carries these links and the
    -- work gate checks them directly. Inputs learned by the worker are
    -- not inputs of the person's opening message. Promote them to the
    -- durable result when the work succeeds, before checkpoint cleanup.
    if tg_op='UPDATE' and new.state='done' and old.state is distinct from new.state then
      perform kalmex_private.link_fact_sources(new.user_id,new.request_id,new.author_id,old.checkpoint->'model_sources');
      perform kalmex_private.link_fact_sources(new.user_id,new.request_id,new.author_id,new.checkpoint->'model_sources');
    end if;
  end if;
  return new;
end  $$;

create or replace function kalmex_private.kalmex_forget_scan_page_v2(p_user uuid, p_forget uuid, p_after uuid, p_limit integer)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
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
             -- a chat's title is derived from the person's first message: it is the person's words (rule R4), not Kalmex's
             (select d.title from public.kalmex_chat_directory d where d.user_id = q.user_id and d.id = q.conversation_id
                and q.id = (select z.id from public.kalmex_requests z where z.conversation_id = q.conversation_id
                            and z.user_id = q.user_id order by z.created_at, z.id limit 1)) as chat_title,
             (select n -> 'own_lines' from jsonb_array_elements(a.notes) n
              where jsonb_typeof(n -> 'own_lines') = 'array' limit 1) as own,
             array[q.ack, q.live_text, w.title, w.brief]
               || kalmex_private.jsonb_strings(a.form) || kalmex_private.jsonb_strings(a.cannot)
               || kalmex_private.jsonb_strings(a.control) || kalmex_private.jsonb_strings(a.links)
               || kalmex_private.jsonb_strings(a.notes)
               || kalmex_private.jsonb_strings((select r.content from public.kalmex_request_reads r
                                                where r.request_id = q.id and r.user_id = q.user_id and r.part = 'answer'))
               || kalmex_private.jsonb_strings(w.plan) || kalmex_private.jsonb_strings(w.steering)
               || kalmex_private.jsonb_strings(w.info)
               || coalesce((select array_agg(t) from (
                    select s.title as t from public.kalmex_work_steps s where s.work_item_id = w.id and s.user_id = q.user_id
                    union all select s.summary from public.kalmex_work_steps s where s.work_item_id = w.id and s.user_id = q.user_id
                    union all select o.title from public.kalmex_request_outputs o where o.request_id = q.id and o.user_id = q.user_id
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
      left join public.kalmex_work_items w on w.request_id = q.id and w.user_id = q.user_id
      where q.user_id = p_user and not (q.routing @> '{"fact_links":1}'::jsonb) and (p_after is null or q.id > p_after)
      order by q.id limit v_limit) p), '[]'::jsonb);
end  $$;

create or replace function public.kalmex_chat_rows_for_model(p_user uuid, p_chat uuid, p_limit integer, p_after_seq bigint,
  p_before_seq bigint) returns jsonb
language plpgsql stable security definer set search_path = '' as $$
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
      select q.id, q.seq, q.message, q.state, q.outcome,
             case when flags.work_forgotten then null else q.ack end as ack,
             q.routing, q.author_id, q.origin, flags.work_forgotten
      from selected q
      left join public.kalmex_work_items w on w.user_id = q.user_id and w.request_id = q.id
      cross join lateral (
        select w.id is not null and (coalesce(w.reason_code = 'forgotten', false)
                                     or kalmex_private.work_model_hidden(w)) as work_forgotten
      ) flags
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
      (to_jsonb(v) - 'position' - 'work_forgotten') || jsonb_build_object('answer',
        case when a.request_id is not null and not v.work_forgotten then jsonb_build_object(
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
