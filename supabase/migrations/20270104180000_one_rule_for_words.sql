-- kalmex:contract Only narrows tables this same release creates (kalmex_mail_drafts, kalmex_mind_jobs, kalmex_request_reads); no earlier release has ever written them.
-- kalmex:reviewed The release on the test site (8f39431e3) ran 246 of its own database tests on this schema on 23 Dec 2026: signatures and rights are unchanged, no write is lost. The triggers keep refusing what they refused; only Delete for good may take words out.
-- One rule for the words of what a person asked to forget, and of what lies in the trash or in somebody's private chat:
-- every place that shows or reads words outside their own chat asks it, and what is deleted for good leaves every place
-- that keeps it a second time.
--
--   fact_quiet(fact)      the value of this fact is not told: it was forgotten, or it is an earlier value of one that was
--   words_shown(items)    a text of a message as it may stand elsewhere: null when the caller may not read the message's
--                         chat now, else without the values and quotes of its quiet facts
--   word_places           THE list of columns that keep words of a message or a chat
--   remove_words(...)     "delete for good": the words leave every one of them
--
-- Forget is reversible (Restore), so it takes nothing away from the chat itself, its documents and What Kalmex knows; it
-- closes the other places.

create function kalmex_private.fact_quiet(x public.kalmex_stated_facts) returns boolean
language sql stable security definer set search_path = '' as $$
  select x.id is not null and (x.status = 'forgotten' or kalmex_private.fact_forget_open(x.user_id, x.id)
    or (x.status in ('replaced', 'undone') and exists (
      select 1 from public.kalmex_stated_facts g
      where g.user_id = x.user_id and g.status = 'forgotten' and g.scope = x.scope and g.subject = x.subject
        and g.person_id is not distinct from x.person_id and g.stated_at >= x.stated_at)))
$$;

-- The phrases a text is searched for: what was said, and the numbers in it; the longest first.
create function kalmex_private.words_to_remove(p_words text[]) returns text[]
language sql immutable set search_path = '' as $$
  select coalesce(array_agg(x.t order by char_length(x.t) desc, x.t), '{}'::text[]) from (
    select distinct btrim(w) as t from unnest(coalesce(p_words, '{}'::text[]) || kalmex_private.fact_numbers(p_words)) w
    where char_length(btrim(w)) >= 2) x
$$;

create function kalmex_private.words_out(p_text text, p_words text[]) returns text
language sql immutable set search_path = '' as $$
  -- a title or a line stays inside the length its column allows
  select case when char_length(r.words) > 100 then left(r.words, greatest(100, char_length(p_text))) else r.words end
  from (select kalmex_private.fact_redact(p_text, p_words) as words) r
$$;

-- The same in a json value: every string but ids, and a number that is one of the words.
create function kalmex_private.words_out(p_value jsonb, p_words text[]) returns jsonb
language plpgsql immutable set search_path = '' as $$
begin
  if p_value is null then
    return null;
  end if;
  case jsonb_typeof(p_value)
    when 'string' then
      return case when p_value #>> '{}' ~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' then p_value
                  else to_jsonb(kalmex_private.words_out(p_value #>> '{}', p_words)) end;
    when 'number' then
      return case when char_length(p_value #>> '{}') >= 3 and p_value #>> '{}' = any(p_words) then '"[forgotten]"'::jsonb
                  else p_value end;
    when 'object' then
      return coalesce((select jsonb_object_agg(e.key, kalmex_private.words_out(e.value, p_words)) from jsonb_each(p_value) e),
                      '{}'::jsonb);
    when 'array' then
      return coalesce((select jsonb_agg(kalmex_private.words_out(a.value, p_words) order by a.n)
                       from jsonb_array_elements(p_value) with ordinality a(value, n)), '[]'::jsonb);
    else
      return p_value;
  end case;
end $$;

create function public.kalmex_words_shown(p_user uuid, p_items jsonb) returns jsonb
language plpgsql stable security definer set search_path = '' as $$
declare
  v_out jsonb;
begin
  perform kalmex_private.require_workspace_access(p_user);
  if jsonb_typeof(p_items) is distinct from 'array' or jsonb_array_length(p_items) > 5000 then
    raise exception 'words_shown: a list of at most 5000 texts' using errcode = '22023';
  end if;
  with items as materialized (
    select i.n, i.item ->> 'text' as words, nullif(i.item ->> 'request', '')::uuid as request
    from jsonb_array_elements(p_items) with ordinality i(item, n)
  ), readable(id) as materialized (
    select kalmex_private.readable_chats()
  ), asked as materialized (
    select q.id from public.kalmex_requests q
    where q.user_id = p_user and q.id in (select request from items) and q.conversation_id in (select id from readable)
  ), linked as (
    select x.source_turn_id as request, x.id from public.kalmex_stated_facts x
    where x.user_id = p_user and x.source_turn_id in (select id from asked)
    union
    select t.reader_id, t.fact_id from kalmex_private.fact_trail t
    where t.user_id = p_user and t.reader_id in (select id from asked)
  ), quiet as materialized (
    select l.request, kalmex_private.words_to_remove(array_agg(w.words)) as words
    from linked l join public.kalmex_stated_facts x on x.id = l.id and x.user_id = p_user and kalmex_private.fact_quiet(x)
    cross join lateral unnest(array[x.value, nullif(x.source_quote, '[forgotten]')]) w(words)
    where w.words is not null
    group by l.request
  )
  select coalesce(jsonb_agg(case when i.request is null or (a.id is not null and s.words is null) then i.words
                                 when a.id is not null then kalmex_private.words_out(i.words, s.words) end order by i.n),
                  '[]'::jsonb) into v_out
  from items i left join asked a on a.id = i.request left join quiet s on s.request = i.request;
  return v_out;
end $$;
revoke all on function public.kalmex_words_shown(uuid, jsonb) from public, anon, authenticated;
grant execute on function public.kalmex_words_shown(uuid, jsonb) to authenticated, service_role;

-- The facts whose value shows in an exchange that has no answer (a failed message, a background job, a draft typed by hand):
-- a later forget finds it like any other.
create function public.kalmex_mind_used(p_user uuid, p_request uuid, p_facts uuid[]) returns boolean
language plpgsql security definer set search_path = '' as $$
declare
  r public.kalmex_requests;
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_requests', 'id', array[p_request::text]);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_stated_facts', 'id', p_facts::text[]);
  select * into r from public.kalmex_requests q where q.id = p_request and q.user_id = p_user;
  if not found or r.author_id is distinct from kalmex_private.signed_in_person() or coalesce(cardinality(p_facts), 0) > 5000 then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  perform kalmex_private.link_fact_sources(p_user, r.id, r.author_id, jsonb_build_object('fact', to_jsonb(p_facts)));
  return true;
end $$;
revoke all on function public.kalmex_mind_used(uuid, uuid, uuid[]) from public, anon, authenticated;
grant execute on function public.kalmex_mind_used(uuid, uuid, uuid[]) to authenticated, service_role;

-- What the fact of each named log line is now: as before, with the one rule for its values. The value of another chat's
-- fact stands on a line only while that chat is not in the trash.
create or replace function kalmex_private.kalmex_action_facts(p_user uuid, p_events uuid[], p_for_model boolean)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
declare
  v_person uuid := kalmex_private.signed_in_person();
  v_role text;
  v_result jsonb;
begin
  perform kalmex_private.require_workspace_access(p_user);
  v_role := kalmex_private.require_role(p_user, 'member');
  if coalesce(cardinality(p_events), 0) > 200 then
    raise exception 'action_facts: at most 200 lines at a time' using errcode = '22023';
  end if;
  with readable(id) as materialized (
    select kalmex_private.readable_chats()
  ), lines as (
    select e.id as event, e.kind as event_kind, k as f
    from kalmex_private.action_events e
    left join public.kalmex_stated_facts k on k.id = e.fact_id and k.user_id = p_user
      and kalmex_private.fact_seen_by(p_user, v_person, k)
      and (k.source_thread_id is null or k.source_thread_id in (select id from readable))
      and not kalmex_private.fact_forget_open(p_user, k.id)
      and not (coalesce(p_for_model, false) and k.source_turn_id is not null
               and kalmex_private.model_request_hidden(p_user, k.source_turn_id))
    where e.user_id = p_user and e.id = any(p_events)
      and case when e.personal then e.author_id = v_person
               when e.conversation_id is null then v_role in ('owner', 'admin') or e.author_id = v_person
               else e.conversation_id in (select id from readable) end
  ), known as (
    select l.*, (l.f).status as status, before.value as old_value,
           kalmex_private.fact_quiet(l.f) as quiet, kalmex_private.fact_quiet(before) as old_quiet,
           after.value as new_value, after.replaces_id as after_of,
           kalmex_private.fact_may_change(p_user, v_person, (l.f).id) as may,
           q.id as request, q.author_id as asked_by,
           (select m.turn_id from public.kalmex_turn_marks m
             where m.user_id = p_user and m.fact_id = (l.f).id and m.role = 'request' and m.kind = 'forgotten'
               and m.conversation_id in (select id from readable) order by m.at desc limit 1) as forget_request
    from lines l
    left join public.kalmex_stated_facts before on before.id = (l.f).replaces_id and before.user_id = p_user
      and kalmex_private.fact_seen_by(p_user, v_person, before)
      and not kalmex_private.fact_trash_hidden(p_user, before.source_thread_id, before.source_turn_id)
    left join public.kalmex_stated_facts after on after.id = (l.f).replaced_by_id and after.user_id = p_user
      and kalmex_private.fact_seen_by(p_user, v_person, after)
      and not kalmex_private.fact_trash_hidden(p_user, after.source_thread_id, after.source_turn_id)
    left join public.kalmex_requests q on q.id = (l.f).source_turn_id and q.user_id = p_user and q.removed_at is null
      and q.conversation_id in (select id from readable)
  ), read as (
    select n.*, case when (n.f).id is null then 'gone'
                     when n.status = 'active' then 'saved'
                     when n.status = 'unconfirmed' then 'waits'
                     when n.status = 'replaced' and n.after_of = (n.f).id and kalmex_private.same_words(n.new_value, n.old_value)
                       then 'undone'
                     when n.status = 'replaced' then 'changed'
                     else n.status end as state
    from known n
  )
  select coalesce(jsonb_object_agg(r.event, jsonb_strip_nulls(jsonb_build_object(
      'state', r.state, 'fact_id', (r.f).id,
      'request_id', case when r.event_kind = 'forgotten' and r.status = 'forgotten' then coalesce(r.forget_request, r.request)
                         else r.request end,
      -- a forgotten fact is shown by its review alone; the model is given which fact, never a value from here
      'label', case when r.state not in ('gone', 'forgotten') then (r.f).label end,
      'value', case when r.state <> 'gone' and not r.quiet and not coalesce(p_for_model, false) then (r.f).value end,
      'old', case when r.state in ('saved', 'waits') and not coalesce(p_for_model, false) and not r.old_quiet
                    and not kalmex_private.same_words(r.old_value, (r.f).value) then r.old_value end,
      'now', case when r.state = 'changed' and not coalesce(p_for_model, false) then
               (select a.value from public.kalmex_stated_facts a
                 where a.user_id = p_user and a.status = 'active' and a.scope = (r.f).scope and a.subject = (r.f).subject
                   and a.person_id is not distinct from (r.f).person_id and kalmex_private.fact_seen_by(p_user, v_person, a)
                   and not kalmex_private.fact_quiet(a)
                   and not kalmex_private.fact_trash_hidden(p_user, a.source_thread_id, a.source_turn_id)
                 order by a.stated_at desc limit 1) end,
      'can', to_jsonb(array_remove(array[
        case when r.may and r.state in ('saved', 'waits') and r.event_kind in ('kept', 'rule', 'confirmed')
                  and r.request is not null and r.asked_by = v_person then 'undo' end,
        case when r.may and r.state = 'saved' and r.event_kind <> 'forgotten' then 'change' end,
        case when r.may and r.state in ('saved', 'waits') and r.event_kind <> 'forgotten' then 'forget' end,
        case when r.may and r.state = 'forgotten' and ((r.f).forgotten_reason is null or v_role in ('owner', 'admin'))
             then 'restore' end], null))
    ))), '{}'::jsonb) into v_result
  from read r;
  return v_result;
end $$;
revoke all on function kalmex_private.fact_quiet(public.kalmex_stated_facts), kalmex_private.words_to_remove(text[]),
  kalmex_private.words_out(text, text[]), kalmex_private.words_out(jsonb, text[]) from public, anon, authenticated, service_role;

-- ---------------------------------------------------------------- the places

create table kalmex_private.word_places (
  schema_name name not null default 'public',
  table_name name not null,
  columns text[] not null,
  chat text not null,          -- the chat of a row `t`, as text
  request text,                -- the message of a row, as text; empty: the row belongs to the whole chat
  primary key (schema_name, table_name)
);
comment on table kalmex_private.word_places is
  'Every column that keeps words of a message or a chat. Delete for good takes the words of a fact out of all of them.';
alter table kalmex_private.word_places enable row level security;
revoke all on kalmex_private.word_places from public, anon, authenticated, service_role;

insert into kalmex_private.word_places (table_name, columns, chat, request) values
  ('kalmex_requests', '{message,ack,live_text}', 't.conversation_id::text', 't.id::text'),
  ('kalmex_chat_turns', '{message,reply,partial_reply,metrics}', 't.conversation_id::text', 't.id::text'),
  ('kalmex_request_answers', '{text,form,control,cannot,notes,links,option}', 't.conversation_id::text', 't.request_id::text'),
  ('kalmex_request_events', '{data}', 't.conversation_id::text', 't.request_id::text'),
  ('kalmex_request_event_corrections', '{data}', 't.conversation_id::text', null),
  ('kalmex_request_outputs', '{title}', 't.conversation_id::text', 't.request_id::text'),
  ('kalmex_request_reads', '{content}', 't.conversation_id::text', 't.request_id::text'),
  ('kalmex_work_items', '{title,brief,plan,steering,info}', 't.conversation_id::text', 't.request_id::text'),
  ('kalmex_work_plans', '{plan,counts,reasons,charged,not_charged,changed,edit,estimate_inputs}', 't.conversation_id::text',
   't.request_id::text'),
  ('kalmex_work_steps', '{title,summary}', 't.conversation_id::text', 't.request_id::text'),
  ('kalmex_mind_jobs', '{title,goal,known,steps,changes,found,result}', 't.conversation_id::text', 't.request_id::text'),
  ('kalmex_chat_approvals', '{title,summary,payload,result,error}', 't.conversation_id::text',
   'coalesce(t.request_id, t.turn_id)::text'),
  ('kalmex_agent_receipts', '{action,summary,part,detail}', 't.conversation_id::text',
   'coalesce(t.request_id, t.turn_id)::text'),
  ('kalmex_jobs', '{request,context,progress,result,questions,action_receipts,external_receipt,failure_reason,last_error,paused_reason}',
   $$t.context ->> 'conversation_id'$$, $$t.context ->> 'turn_id'$$),
  ('kalmex_chat_results', '{title,answer,inputs,details}', 't.conversation_id::text',
   $$(select j.context ->> 'turn_id' from public.kalmex_jobs j where j.id = t.job_id)$$),
  ('kalmex_research_records', '{query,result,answer}', 't.conversation_id::text', 't.request_id::text'),
  ('kalmex_agent_schedules', '{title,request}', 't.conversation_id::text', null),
  ('kalmex_chat_directory', '{title,summary,summary_figures}', 't.id::text', 't.title_source_turn_id::text'),
  ('kalmex_chat_sessions', '{note,context_summary}', 't.id::text', null),
  ('kalmex_chat_summary_parts', '{summary}', 't.chat_id::text', null),
  ('kalmex_chat_requests', '{request,clarification,blocked_reason}', 't.conversation_id::text', 't.turn_id::text'),
  ('kalmex_chat_maps', '{card}', 't.conversation_id::text', 't.request_id::text'),
  ('kalmex_conversation_facts', '{value,evidence}', 't.conversation_id::text', 't.turn_id::text'),
  ('kalmex_conversation_fact_events', '{value,evidence}',
   '(select c.conversation_id::text from public.kalmex_chat_turns c where c.id = t.turn_id)', 't.turn_id::text'),
  ('conversations', '{content,meta}', 't.chat_id::text', null),
  ('memories', '{content}', 't.chat_id::text', null),
  ('agent_questions', '{question,context,answer}', 't.conversation_id::text', null),
  ('kalmex_work_context', '{record}', 't.conversation_id::text', null),
  ('kalmex_work_events', '{record}', 't.conversation_id::text', null),
  ('kalmex_email_reviews', '{review}', 't.conversation_id::text', null),
  ('kalmex_mira_rooms', '{document}', 't.conversation_id::text', null),
  ('kalmex_owner_task_receipts', '{plan,receipt}', 't.conversation_id::text', null),
  ('kalmex_owner_loop_receipts', '{plan,receipt}', 't.conversation_id::text', null),
  ('kalmex_owner_record_receipts', '{plan,receipt}', 't.conversation_id::text', null);

insert into kalmex_private.chat_erase_sources (schema_name, table_name, column_name, treatment, reason)
select 'public', 'kalmex_mind_jobs', c, 'D', 'Chat-owned row: removed with its request'
from unnest('{title,goal,known,steps,state,found,result,changes,waiting}'::text[]) c;

-- The trash hides a job as it hides every other row of the chat.
create policy chat_trash_select on public.kalmex_mind_jobs as restrictive for select to authenticated
  using ((user_id, conversation_id) not in (select * from kalmex_private.trash_hidden_chats(false)));
create policy chat_trash_insert on public.kalmex_mind_jobs as restrictive for insert to authenticated
  with check ((user_id, conversation_id) not in (select * from kalmex_private.trash_hidden_chats(false)));
create policy chat_trash_update on public.kalmex_mind_jobs as restrictive for update to authenticated
  using ((user_id, conversation_id) not in (select * from kalmex_private.trash_hidden_chats(false)))
  with check ((user_id, conversation_id) not in (select * from kalmex_private.trash_hidden_chats(false)));
create policy chat_trash_delete on public.kalmex_mind_jobs as restrictive for delete to authenticated
  using ((user_id, conversation_id) not in (select * from kalmex_private.trash_hidden_chats(false)));

-- ---------------------------------------------------------------- deleting them

-- Rows that are never changed are changed by this one transaction, which names itself here. Nobody can write here.
create table kalmex_private.word_removals (transaction_id xid8 primary key default pg_current_xact_id());
alter table kalmex_private.word_removals enable row level security;
revoke all on kalmex_private.word_removals from public, anon, authenticated, service_role;

create function kalmex_private.removing_words() returns boolean
language sql stable security definer set search_path = '' as $$
  select exists (select 1 from kalmex_private.word_removals r where r.transaction_id = pg_current_xact_id_if_assigned())
$$;
revoke all on function kalmex_private.removing_words() from public;
grant execute on function kalmex_private.removing_words() to anon, authenticated, service_role;

create or replace trigger kalmex_request_answers_insert_only BEFORE DELETE OR UPDATE ON public.kalmex_request_answers FOR EACH ROW when (not kalmex_private.removing_words()) execute function kalmex_private.record_insert_only();
create or replace trigger kalmex_request_events_insert_only BEFORE DELETE OR UPDATE ON public.kalmex_request_events FOR EACH ROW when (not kalmex_private.removing_words()) execute function kalmex_private.record_insert_only();
create or replace trigger kalmex_request_event_corrections_insert_only BEFORE DELETE OR UPDATE ON public.kalmex_request_event_corrections FOR EACH ROW when (not kalmex_private.removing_words()) execute function kalmex_private.event_correction_insert_only();
create or replace trigger kalmex_request_outputs_insert_only BEFORE DELETE OR UPDATE ON public.kalmex_request_outputs FOR EACH ROW when (not kalmex_private.removing_words()) execute function kalmex_private.record_insert_only();
create or replace trigger kalmex_requests_keep_rules BEFORE INSERT OR UPDATE ON public.kalmex_requests FOR EACH ROW when (not kalmex_private.removing_words()) execute function kalmex_private.request_keep_rules();
create or replace trigger kalmex_requests_holder_writes BEFORE UPDATE ON public.kalmex_requests FOR EACH ROW when (((old.state = 'received'::text) AND ((new.outcome IS DISTINCT FROM old.outcome) OR ((new.state = 'received'::text) AND ((new.live_text IS DISTINCT FROM old.live_text) OR (new.live_part IS DISTINCT FROM old.live_part))))) and (not kalmex_private.removing_words())) execute function kalmex_private.request_holder_writes();
create or replace trigger kalmex_chat_results_keep BEFORE UPDATE ON public.kalmex_chat_results FOR EACH ROW when (not kalmex_private.removing_words()) execute function kalmex_private.keep_result_author();
create or replace trigger kalmex_work_items_keep_rules BEFORE INSERT OR UPDATE ON public.kalmex_work_items FOR EACH ROW when (not kalmex_private.removing_words()) execute function kalmex_private.work_item_keep_rules();
create or replace trigger kalmex_work_items_needs_approval BEFORE UPDATE ON public.kalmex_work_items FOR EACH ROW when (not kalmex_private.removing_words()) execute function kalmex_private.work_item_needs_approval();
create or replace trigger kalmex_work_plans_keep_rules BEFORE INSERT OR DELETE OR UPDATE ON public.kalmex_work_plans FOR EACH ROW when (not kalmex_private.removing_words()) execute function kalmex_private.work_plan_keep_rules();
create or replace trigger kalmex_work_steps_keep_rules BEFORE UPDATE ON public.kalmex_work_steps FOR EACH ROW when (not kalmex_private.removing_words()) execute function kalmex_private.work_step_keep_rules();
create or replace trigger kalmex_work_steps_in_plan BEFORE INSERT OR UPDATE ON public.kalmex_work_steps FOR EACH ROW when (not kalmex_private.removing_words()) execute function kalmex_private.work_step_in_plan();
create or replace trigger keep_draft_attempt BEFORE UPDATE ON public.kalmex_agent_receipts FOR EACH ROW when (((old.kind = 'draft'::text) AND (old.detail ? 'attempt'::text) AND (new.detail ? 'attempt'::text)) and (not kalmex_private.removing_words())) execute function kalmex_private.keep_draft_attempt();
create or replace trigger work_refuse_forgotten_approval BEFORE UPDATE OF status ON public.kalmex_chat_approvals FOR EACH ROW when (not kalmex_private.removing_words()) execute function kalmex_private.refuse_forgotten_work_approval();
create or replace trigger kalmex_request_reads_never_change before update on public.kalmex_request_reads
  for each row when (not kalmex_private.removing_words()) execute function kalmex_private.request_reads_never_change();

-- A phrase that means this very thing wherever it stands: a code, a phone number, an address, a sentence. "Monday" or
-- "15:00" is none: it goes only where the fact itself was said or used.
create function kalmex_private.words_stand_alone(p_word text) returns boolean
language sql immutable set search_path = '' as $$
  select char_length(btrim(p_word)) >= 12
    or (char_length(btrim(p_word)) >= 5 and p_word ~ '[0-9]' and p_word ~ '[[:alpha:]]')
    or char_length(regexp_replace(p_word, '[^0-9]', '', 'g')) >= 5
$$;

-- p_near: the messages these facts were said or used in: there every phrase and number goes. In the rest of the chats a
-- phrase goes when it stands for this very thing.
create function kalmex_private.remove_words(p_user uuid, p_near text[], p_chats text[], p_said text[]) returns void
language plpgsql security definer set search_path = '' as $$
declare
  v_all text[] := kalmex_private.words_to_remove(p_said);
  v_long text[] := array(select t from unnest(v_all) t where kalmex_private.words_stand_alone(t));
  v_heads text[] := array(select distinct lower(left((regexp_match(t, '[[:alnum:]]+'))[1], 2)) from unnest(v_all) t
                          where t ~ '[[:alnum:]]');
  p record;
begin
  if cardinality(v_all) = 0 or coalesce(cardinality(p_chats), 0) = 0 then
    return;
  end if;
  insert into kalmex_private.word_removals default values on conflict do nothing;
  -- the requests first and in the order of their ids, then their turns: the order every writer takes
  perform 1 from public.kalmex_requests q where q.user_id = p_user and q.conversation_id = any(p_chats::uuid[])
    order by q.id for no key update;
  perform 1 from public.kalmex_chat_turns t where t.user_id = p_user and t.conversation_id = any(p_chats::uuid[])
    order by t.id for no key update;

  -- a draft that was not sent goes whole: half a mail must never be sent. One that was sent stays, as the mail does
  delete from public.kalmex_mail_drafts d where d.user_id = p_user and d.conversation_id = any(p_chats::uuid[])
    and d.sent is null and kalmex_private.words_out(d.body, v_all) is distinct from d.body;

  for p in select w.schema_name, w.table_name, w.request, w.chat,
      (select string_agg(format('%1$I = n.%1$I', c), ', ') from unnest(w.columns) c) as sets,
      (select string_agg(format('kalmex_private.words_out(t.%1$I, x.words) as %1$I', c), ', ') from unnest(w.columns) c) as news,
      (select string_agg(format('t.%1$I is distinct from n.%1$I', c), ' or ') from unnest(w.columns) c) as differs,
      (select string_agg(format('t.%I::text', c), ', ') from unnest(w.columns) c) as texts
    from kalmex_private.word_places w order by w.schema_name, w.table_name
  loop
    execute format(
      'with x as (select t.ctid as row, case when %1$s = any($2) then $4 else $5 end as words from %2$I.%3$I t
                  where t.user_id = $1 and (%4$s = any($3) or %1$s = any($2))
                    and lower(concat_ws('' '', %5$s)) like any ($6)),
            n as (select t.ctid as row, %6$s from x join %2$I.%3$I t on t.ctid = x.row)
       update %2$I.%3$I t set %7$s from n where t.ctid = n.row and (%8$s)',
      coalesce(p.request, 'null::text'), p.schema_name, p.table_name, p.chat, p.texts, p.news, p.sets, p.differs)
    using p_user, p_near, p_chats, v_all, v_long, array(select '%' || h || '%' from unnest(v_heads) h);
  end loop;

  -- what still waits or runs with a hole in it does not go on
  update public.kalmex_chat_approvals a set status = 'expired', expires_at = least(a.expires_at, now()), decided_at = now()
    where a.user_id = p_user and a.conversation_id = any(p_chats::uuid[]) and a.status = 'pending'
      and a.payload::text like '%[forgotten]%';
  update public.kalmex_mind_jobs j set state = 'stopped', updated_at = now()
    where j.user_id = p_user and j.conversation_id = any(p_chats::uuid[]) and j.state = 'running'
      and to_jsonb(j)::text like '%[forgotten]%';
  delete from kalmex_private.word_removals where transaction_id = pg_current_xact_id();
end $$;

-- Facts deleted for good (the finish of a forget deletes them): their words go with them, in the same transaction. The rows
-- of the messages stay as they are otherwise.
create function kalmex_private.facts_leave_with_their_words() returns trigger
language plpgsql security definer set search_path = '' as $$
declare
  g record;
  v_near text[];
  v_chats text[];
begin
  for g in select x.user_id, array_agg(x.id) as ids, case when bool_or(x.scope = 'business') then null else min(x.person_id::text) end as person,
      array_agg(x.value) || array_remove(array_agg(nullif(x.source_quote, '[forgotten]')), null) as said
    from gone x
    where exists (select 1 from kalmex_private.forgets f where f.user_id = x.user_id and f.kind = 'erase'
                    and f.state in ('begun', 'scanned') and x.id = any(f.facts))
    group by x.user_id
  loop
    select coalesce(array_agg(distinct h.reader_id::text), '{}'), coalesce(array_agg(distinct h.conversation_id::text), '{}')
      into v_near, v_chats
      from kalmex_private.model_hidden h join kalmex_private.forgets f on f.id = h.forget_id and f.user_id = h.user_id
      where h.user_id = g.user_id and f.facts && g.ids and h.rule <> 'R5';
    -- and the chats that say it without having used the fact: a personal fact's own person's, a business fact's all
    v_chats := v_chats || array(
      select distinct t.conversation_id::text from public.kalmex_chat_turns t
      where t.user_id = g.user_id and (g.person is null or t.author_id::text = g.person) and not t.conversation_id::text = any(v_chats)
        and exists (select 1 from unnest(g.said) w where kalmex_private.words_stand_alone(w)
                      and strpos(lower(t.message || ' ' || t.reply), lower(btrim(w))) > 0));
    perform kalmex_private.remove_words(g.user_id, v_near, v_chats, g.said);
  end loop;
  return null;
end $$;
create trigger facts_leave_with_their_words after delete on public.kalmex_stated_facts
  referencing old table as gone for each statement execute function kalmex_private.facts_leave_with_their_words();
revoke all on function kalmex_private.remove_words(uuid, text[], text[], text[]), kalmex_private.words_stand_alone(text),
  kalmex_private.facts_leave_with_their_words()
  from public, anon, authenticated, service_role;

-- ---------------------------------------------------------------- a draft belongs to its chat by one link
-- (two links to the same chat were one too many for the release check, which fills every table)
alter table public.kalmex_mail_drafts drop constraint kalmex_mail_drafts_conversation_id_user_id_fkey;
