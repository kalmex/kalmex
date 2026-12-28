-- Undo of an action of the one loop (backend/services/mind/actions.py undo): the thing itself is put back by the server
-- with the person's own rights; here the action keeps when its author took it back, once.
create function public.kalmex_mind_action_undone(p_user uuid, p_action uuid) returns jsonb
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
  if a.kind <> 'mind.act' or a.status <> 'done' then
    raise exception 'not done' using errcode = '55000';
  end if;
  update public.kalmex_chat_approvals x
     set result = x.result || jsonb_build_object('undone_at', coalesce(x.result -> 'undone_at', to_jsonb(now())))
   where x.id = a.id returning * into a;
  return to_jsonb(a);
end $$;
revoke all on function public.kalmex_mind_action_undone(uuid, uuid) from public, anon, authenticated;
grant execute on function public.kalmex_mind_action_undone(uuid, uuid) to authenticated, service_role;
