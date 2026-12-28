-- kalmex:reviewed Two new triggers: on workspace_members for a deleted row, and on kalmex_connections when the person who connected it is deleted. No write or call of the previous release changes its answer: a member goes as before, and the accounts they connected here go with them. The rows and keys taken are the ones kalmex_connection_remove takes.
--
-- Whoever leaves a business takes the accounts they connected there along (owner's decision, 26 Dec 2026). Their mailbox
-- and calendar stayed connected and an owner could go on reading them through Kalmex, while the person themselves had no
-- way left to end it. The database does it, in the same step as the removal, so no road can skip it: removed by somebody,
-- left by oneself, or gone with the person's own account. What the business read before stays, as every answer does.
-- Google's own record of the permission stays with the person (their Google account); Kalmex holds no key to use it.
create function kalmex_private.accounts_end_with_their_person() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  -- the business itself is being deleted: everything of it goes with it
  if not exists (select 1 from public.workspaces w where w.id = old.workspace_id) then return null; end if;
  delete from public.workspace_secrets s using public.kalmex_connections c
  where c.user_id = old.workspace_id and c.created_by = old.user_id
    and s.user_id = c.user_id and s.name like 'conn:' || c.id::text || ':%';
  delete from public.kalmex_connections c where c.user_id = old.workspace_id and c.created_by = old.user_id;
  return null;
end $$;
revoke all on function kalmex_private.accounts_end_with_their_person() from public, anon, authenticated, service_role;
create trigger workspace_member_accounts_end after delete on public.workspace_members
  for each row execute function kalmex_private.accounts_end_with_their_person();

-- With the person's own account deleted, the database empties created_by before the membership goes: nobody could tell
-- any more whose account it was. So that is seen at the account itself.
create function kalmex_private.account_ends_with_a_deleted_person() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  if exists (select 1 from auth.users u where u.id = old.created_by) then return null; end if;
  delete from public.workspace_secrets s where s.user_id = old.user_id and s.name like 'conn:' || old.id::text || ':%';
  delete from public.kalmex_connections c where c.id = old.id and c.user_id = old.user_id;
  return null;
end $$;
revoke all on function kalmex_private.account_ends_with_a_deleted_person() from public, anon, authenticated, service_role;
create trigger connection_ends_with_a_deleted_person after update of created_by on public.kalmex_connections
  for each row when (old.created_by is not null and new.created_by is null)
  execute function kalmex_private.account_ends_with_a_deleted_person();
