-- kalmex:contract The dropped trigger and its function did work for "delete for good" only, and forget_finish does that work itself now: no caller of any release names them.
-- kalmex:reviewed Same signatures, rights and results: erase, soft forget, restore and correct were run with the old and the new functions on the same rows and every table compared, identical. Only the order of the locks changed.
-- One order for every lock of a chat: its works, its messages, their turns, and the chat's own lock last (db/tools/lock_order.py).
--
-- finish_fact_links hung on every end of a forget, but only "delete for good" has anything for it to do: a correction, a
-- confirmation, a restore and a forget that can be taken back have no roots. The erase does it itself now, on rows it holds
-- before it changes the first one, and writes the events of each chat under that chat's lock. What it does is unchanged.
drop trigger finish_fact_links on kalmex_private.forgets;
drop function kalmex_private.finish_fact_links();

create or replace function kalmex_private.forget_finish(p_user uuid, p_person uuid, p_forget uuid)
returns jsonb
language plpgsql volatile security definer set search_path = '' as $$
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

  -- The rule's order: the works of those chats, then their messages, then the turns. The chats' own locks come last.
  perform 1 from public.kalmex_work_items w
    where w.user_id = p_user and w.conversation_id = any(v_chats) order by w.id for no key update of w;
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
      links = '[]', form = null, control = null, cannot = null, option = ''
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

-- The words of a deleted fact: the messages of the chats first, then the turns of those messages, then the turns without one.
create or replace function kalmex_private.remove_words(p_user uuid, p_near text[], p_chats text[], p_said text[]) returns void
language plpgsql security definer set search_path = '' as $$
declare
  v_all text[] := kalmex_private.words_to_remove(p_said);
  v_long text[] := array(select t from unnest(v_all) t where kalmex_private.words_stand_alone(t));
  v_heads text[] := array(select distinct lower(left((regexp_match(t, '[[:alnum:]]+'))[1], 2)) from unnest(v_all) t
                          where t ~ '[[:alnum:]]');
  v_related uuid[];
  p record;
begin
  if cardinality(v_all) = 0 or coalesce(cardinality(p_chats), 0) = 0 then
    return;
  end if;
  insert into kalmex_private.word_removals default values on conflict do nothing;
  -- the requests first and in the order of their ids, then their turns: the order every writer takes
  select array_agg(x.id) into v_related from (
    select q.id from public.kalmex_requests q where q.user_id = p_user and (q.conversation_id = any(p_chats::uuid[])
      or q.id in (select t.id from public.kalmex_chat_turns t where t.user_id = p_user and t.conversation_id = any(p_chats::uuid[])))
    order by q.id for no key update of q) x;
  perform 1 from public.kalmex_chat_turns t where t.user_id = p_user and t.id = any(v_related)
    order by t.id for no key update of t;
  perform 1 from public.kalmex_chat_turns t where t.user_id = p_user and t.conversation_id = any(p_chats::uuid[])
      and not exists (select 1 from public.kalmex_requests q where q.id = t.id)
    order by t.id for no key update of t;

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

-- The end of a background job: its message is locked before the chat, as every other writer does it.
create or replace function public.kalmex_mind_job_end(p_user uuid, p_job uuid, p_request uuid, p_message text, p_answer jsonb)
returns jsonb language plpgsql security definer set search_path = '' as $$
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
  -- the rule's order: the work of this message (it has none), the message (there when this is asked again), then the chat
  perform 1 from public.kalmex_work_items w where w.request_id = p_request for no key update;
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
