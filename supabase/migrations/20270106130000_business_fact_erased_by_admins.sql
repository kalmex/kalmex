-- A fact of the business is deleted for good by an owner or an admin only: its words then leave every chat of the business,
-- kalmex:reviewed Same signatures and rights; the three bodies differ from the ones before only by the call of require_fact_erase. The live release calls begin and finish through kalmex_fact_forget_begin and _finish and already answers the error fact_forget_role with its own refusal (role_required), so a member who deletes a business fact for good is refused instead of served; owners, admins, a member's personal facts and the forget that can be restored run as before. Checked by an independent reader and by db/tests/test_fact_erase_role_db.py.
-- also the private ones of other people. A member still forgets what they stated in the way that can be restored, and still
-- deletes their own personal facts. The check stands in the two functions every deletion starts from and in the one that
-- ends it (a person can lose the role in between), so it holds for the web app and for every direct call; the rest of all
-- three is unchanged.
create function kalmex_private.require_fact_erase(p_user uuid, p_person uuid, p_facts uuid[]) returns void
  language plpgsql stable security definer set search_path = '' as $$
begin
  if coalesce(kalmex_private.fact_member_role(p_user, p_person), '') not in ('owner', 'admin')
     and exists (select 1 from public.kalmex_stated_facts f
                 where f.user_id = p_user and f.id = any(p_facts) and f.scope = 'business') then
    raise exception 'fact_forget_role: only an owner or admin deletes a business fact for good' using errcode = '42501';
  end if;
end $$;
revoke all on function kalmex_private.require_fact_erase(uuid, uuid, uuid[]) from public, anon, authenticated;

CREATE OR REPLACE FUNCTION kalmex_private.forget_begin(p_user uuid, p_person uuid, p_roots uuid[]) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER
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
      where q.user_id = p_user and q.state in ('received', 'working')
        and q.conversation_id in (select kalmex_private.chats_readable_by(p_user, p_person))
        and exists (select 1 from public.kalmex_stated_facts x
                    where x.user_id = p_user and x.id = any(v_facts)
                      and kalmex_private.fact_seen_by(p_user, q.author_id, x))
    )
  returning * into f;
  perform kalmex_private.forget_provenance(f, true);
  return f.id;
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.fact_forget_core(p_user uuid, p_person uuid, p_ids uuid[], p_terms text[], p_turns uuid[]) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_allowed uuid[];
  v_refused int;
  v_turns uuid[];
  v_words text[];
  v_business boolean;
  v_deleted int;
  v_places jsonb;
begin
  perform pg_advisory_xact_lock(hashtextextended('stated_facts:' || p_user::text, 0));
  perform kalmex_private.require_fact_erase(p_user, p_person, p_ids);
  v_allowed := array(select distinct i from unnest(coalesce(p_ids, '{}'::uuid[])) i
                     where kalmex_private.fact_may_change(p_user, p_person, i));
  v_refused := (select count(distinct i) from unnest(coalesce(p_ids, '{}'::uuid[])) i) - coalesce(array_length(v_allowed, 1), 0);
  with recursive linked(id, rep, repby) as (
    select f.id, f.replaces_id, f.replaced_by_id from public.kalmex_stated_facts f
    where f.user_id = p_user and f.id = any(v_allowed)
    union
    select x.id, x.replaces_id, x.replaced_by_id from public.kalmex_stated_facts x
    join linked l on x.id = l.rep or x.id = l.repby or x.replaces_id = l.id or x.replaced_by_id = l.id
    where x.user_id = p_user),
  target as (
    select distinct f.scope, f.person_id, f.subject from public.kalmex_stated_facts f
    where f.user_id = p_user and f.id = any(v_allowed)),
  gone as (
    delete from public.kalmex_stated_facts f
    where f.user_id = p_user
      -- an earlier value linked to one of them, of the same scope and person (never another person's fact)
      and ((f.id in (select l.id from linked l)
            and exists (select 1 from target t where t.scope = f.scope and t.person_id is not distinct from f.person_id))
           or exists (select 1 from target t where t.scope = f.scope and t.subject = f.subject
                                                and t.person_id is not distinct from f.person_id))
    returning f.source_turn_id, f.source_quote, f.value, f.scope)
  select coalesce(array_agg(distinct g.source_turn_id) filter (where g.source_turn_id is not null), '{}'::uuid[]),
         coalesce(array_agg(distinct g.source_quote) filter (where g.source_quote <> '[forgotten]'), '{}'::text[])
           || coalesce(array_agg(distinct g.value) filter (where char_length(g.value) >= 4), '{}'::text[]),
         coalesce(bool_or(g.scope = 'business'), false), count(*)::int
    into v_turns, v_words, v_business, v_deleted
  from gone g;
  v_places := kalmex_private.fact_forget_places(p_user, p_person, v_business,
                                                v_turns || coalesce(p_turns, '{}'::uuid[]),
                                                coalesce(p_terms, '{}'::text[]) || v_words);
  return jsonb_build_object('forgotten', v_deleted, 'refused', v_refused, 'places', v_places);
end $$;

CREATE OR REPLACE FUNCTION kalmex_private.forget_finish(p_user uuid, p_person uuid, p_forget uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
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
end $_$;
