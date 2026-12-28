-- What a background job holds and how much it may cost.

-- A job that is taken up again first closes the holds of the worker before it, whose server is gone: each at what its text
-- cost to send, for the call may have been billed (as expire_kalmex_usage does with every hold nobody ended). Only the
-- worker that has the job now, with its author's own sign-in. The ledger's own trigger brings the job's figures along.
create function public.kalmex_mind_job_holds(p_user uuid, p_job uuid, p_worker uuid) returns integer
language plpgsql security definer set search_path = '' as $$
declare
  n integer;
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_mind_jobs', 'id', array[p_job::text]);
  if not exists (select 1 from public.kalmex_mind_jobs j where j.id = p_job and j.user_id = p_user
                   and j.author_id = kalmex_private.signed_in_person() and j.state = 'running' and j.worker = p_worker) then
    return null;
  end if;
  update public.kalmex_usage_ledger l
     set status = 'expired', cost_usd = l.input_estimate_usd, basis = 'estimated', settled_at = now(),
         reason = 'the server stopped during this call; charged from the input size'
   where l.user_id = p_user and l.build = 'mind:' || p_job::text and l.status = 'reserved';
  get diagnostics n = row_count;
  return n;
end $$;
revoke all on function public.kalmex_mind_job_holds(uuid, uuid, uuid) from public, anon, authenticated;
grant execute on function public.kalmex_mind_job_holds(uuid, uuid, uuid) to authenticated, service_role;

-- A higher limit for a job, only as its author approved it on a card. False: there is no such yes.
create function public.kalmex_mind_job_limit(p_user uuid, p_action uuid) returns boolean
language plpgsql security definer set search_path = '' as $$
declare
  a public.kalmex_chat_approvals;
begin
  perform kalmex_private.require_workspace_access(p_user);
  select * into a from public.kalmex_chat_approvals x where x.id = p_action and x.user_id = p_user;
  if not found or a.author_id is distinct from kalmex_private.signed_in_person() then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  if a.kind <> 'mind.act' or a.status not in ('approved', 'done') or a.payload ->> 'tool' is distinct from 'job_limit' then
    return false;
  end if;
  update public.kalmex_mind_jobs j
     set limit_usd = greatest(j.limit_usd, (a.payload #>> '{content,limit_usd}')::numeric)
   where j.id = (a.payload #>> '{content,job}')::uuid and j.user_id = p_user and j.author_id = a.author_id
     and j.conversation_id = a.conversation_id;
  return found;
end $$;
revoke all on function public.kalmex_mind_job_limit(uuid, uuid) from public, anon, authenticated;
grant execute on function public.kalmex_mind_job_limit(uuid, uuid) to authenticated, service_role;
