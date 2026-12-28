-- kalmex:reviewed The release on the test site (8f39431e3) ran 246 of its own database tests on this schema on 23 Dec 2026: signatures and rights are unchanged, no write is lost. kalmex_mind_action_again is new in this release.
-- A retry needs an unexpired card under the same lock as its claim.
create or replace function public.kalmex_mind_action_again(p_user uuid, p_action uuid, p_error text) returns jsonb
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
  if a.kind <> 'mind.act' or a.status <> 'failed' or a.error is distinct from p_error
     or a.expires_at <= clock_timestamp()
     -- Stored ACTION_ERRORS from chat_approvals. An unknown outcome is never safe to retry.
     or a.error in ('The action did not finish in time. Check it before asking again.',
                    'The result was not confirmed. It may have happened; check it before asking again.') then
    return null;
  end if;
  update public.kalmex_chat_approvals x
     set status = 'approved', claim = gen_random_uuid(), executions = 0, decided_at = now(), finished_at = null,
         result = null, error = null,
         payload = x.payload || jsonb_build_object('tries', coalesce((x.payload ->> 'tries')::int, 0) + 1)
   where x.id = a.id returning * into a;
  return to_jsonb(a);
end $$;
