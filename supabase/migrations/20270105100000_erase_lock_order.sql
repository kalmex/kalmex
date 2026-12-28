-- kalmex:reviewed Same signature, rights and result as 20270104180000; only the order in which the messages are locked changed. The live release calls it the same way.
-- "Delete for good" takes the words out of every chat that says them (20270104180000). It locked the message the fact was
-- said in first and the other messages after it, while an action card locks from the lowest id up: the two waited for each
-- other for ever, and the database ended one of them. The whole set is locked first now, in the one order every writer takes.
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
  select array_agg(x.id) into v_related from (
    select q.id from public.kalmex_requests q
    where q.user_id = p_user and (q.conversation_id = any(v_chats) or q.id = any(v_sources))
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

  v_deadline := clock_timestamp() + interval '5 seconds';
  for v_chat in
    select distinct h.conversation_id from kalmex_private.model_hidden h
    where h.forget_id = f.id and not exists (
      select 1 from kalmex_private.model_hidden prior
      join kalmex_private.forgets done on done.id = prior.forget_id and done.user_id = prior.user_id
      where prior.user_id = h.user_id and prior.reader_id = h.reader_id and prior.reader = h.reader
        and prior.forget_id <> f.id and done.state = 'done' and done.kind <> 'forget')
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
    perform kalmex_private.memory_hidden_note(p_user, v_chat);
  end loop;
  return jsonb_build_object('forgotten', v_deleted, 'refused', 0, 'places', '{}'::jsonb);
end $$;
