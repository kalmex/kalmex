-- The end of a background job comes to the person by itself: an exchange of its chat that Kalmex began (origin
-- 'schedule', never the person's words) with the job's result as its answer; and a note for every open screen when a card
-- or a job changes.

-- Written by the job's author's own token, once for each end (`p_request` is made from the job): asked again it is a replay.
create function public.kalmex_mind_job_end(p_user uuid, p_job uuid, p_request uuid, p_message text, p_answer jsonb)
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
revoke all on function public.kalmex_mind_job_end(uuid, uuid, uuid, text, jsonb) from public, anon, authenticated;
grant execute on function public.kalmex_mind_job_end(uuid, uuid, uuid, text, jsonb) to authenticated, service_role;

-- a card opened, decided or carried out, and a job that goes on, waits or ends (its card says so): what waits for the
-- person, what was done and the work of the business are read again by every screen that shows them
insert into kalmex_private.live_sources (source, kind, ref, chat) values
  ('action.opened', 'actions.waiting', 'data.action_id', 'conversation_id'),
  ('action.opened', 'work.items', 'data.action_id', 'conversation_id'),
  ('action.changed', 'actions.waiting', 'data.action_id', 'conversation_id'),
  ('action.changed', 'actions.done', 'data.action_id', 'conversation_id'),
  ('action.changed', 'work.items', 'data.action_id', 'conversation_id');

-- when the person saw the end of a job: the line "finished since you looked" counts only what they did not
alter table public.kalmex_mind_jobs add column seen_at timestamptz;
grant update (seen_at) on public.kalmex_mind_jobs to authenticated;
