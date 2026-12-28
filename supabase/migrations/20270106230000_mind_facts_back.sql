-- A forget taken back: every fact of it in one step, or none. One that is in force again already is left as it is; one that
-- was deleted for good, or whose place another value took since, refuses the whole of it (kalmex_fact_restore's own rules).
create function public.kalmex_mind_facts_back(p_user uuid, p_person uuid, p_facts uuid[]) returns integer
language plpgsql security definer set search_path = '' as $$
declare
  item uuid;
  n integer := 0;
begin
  perform kalmex_private.require_workspace_access(p_user);
  if p_person is null or p_person is distinct from kalmex_private.signed_in_person() then
    raise exception 'fact_forget_role' using errcode = '42501';
  end if;
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_stated_facts', 'id', p_facts::text[]);
  perform kalmex_private.require_ids_present(p_user, array['kalmex_stated_facts'], array['id'], p_facts::text[]);
  perform pg_advisory_xact_lock(hashtextextended('stated_facts:' || p_user::text, 0));
  foreach item in array p_facts loop
    if exists (select 1 from public.kalmex_stated_facts x where x.id = item and x.user_id = p_user and x.status = 'forgotten') then
      perform public.kalmex_fact_restore(p_user, p_person, item, null);
      n := n + 1;
    end if;
  end loop;
  return n;
end $$;
revoke all on function public.kalmex_mind_facts_back(uuid, uuid, uuid[]) from public, anon, authenticated;
grant execute on function public.kalmex_mind_facts_back(uuid, uuid, uuid[]) to authenticated;
