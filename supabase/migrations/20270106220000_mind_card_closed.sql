-- A waiting card whose correction needed no card of its own (a fact the person said anew is saved at once) is closed by its
-- author's own next word. True: it was waiting, and nobody can approve it any more.
create function public.kalmex_mind_card_closed(p_user uuid, p_action uuid) returns boolean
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
  if a.kind <> 'mind.act' or a.status <> 'pending' then
    return false;
  end if;
  update public.kalmex_chat_approvals x
     set status = 'rejected', decided_at = now(), result = jsonb_build_object('replaced_by', 'said')
   where x.id = a.id;
  return true;
end $$;
revoke all on function public.kalmex_mind_card_closed(uuid, uuid) from public, anon, authenticated;
grant execute on function public.kalmex_mind_card_closed(uuid, uuid) to authenticated, service_role;
