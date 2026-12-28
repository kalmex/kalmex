-- kalmex:contract The server reads an attached file and its text only for the author of its chat, writes the row before the file, and removes stored files with its own key; what is taken away here was never used by it.
-- A file attached to a chat belongs to the people whose own chats hold it, not to the whole business.
--   The stored file (sources/<business>/<sha256>): a person reaches it when a chat of their own holds it; they change or
--   delete it only while no other person's chat holds the same file. The other folders keep their rules.
--   Its row, with the text read from it: the author of the chat only, also when the chat is shared, as the server's own
--   routes say. The list of deleted files, which owners and admins see for shared chats, gives names and dates only.

create function kalmex_private.own_source_file(p_name text, p_alone boolean) returns boolean
  language sql stable security definer set search_path = '' as $$
  select exists (
      select 1 from public.kalmex_conversation_sources s
      where s.user_id in (select w from kalmex_private.my_workspaces() w)
        and p_name = 'sources/' || s.user_id || '/' || s.sha256
        and s.deleted_at is null and s.conversation_id in (select kalmex_private.own_chats()))
    and not (p_alone and exists (
      select 1 from public.kalmex_conversation_sources s
      left join public.kalmex_chat_directory d on d.user_id = s.user_id and d.id = s.conversation_id
      where s.user_id in (select w from kalmex_private.my_workspaces() w)
        and p_name = 'sources/' || s.user_id || '/' || s.sha256
        and d.author_id is distinct from kalmex_private.signed_in_person()))
$$;
revoke all on function kalmex_private.own_source_file(text, boolean) from public, anon, authenticated;
grant execute on function kalmex_private.own_source_file(text, boolean) to authenticated;

do $$
declare
  not_a_source constant text := $r$(bucket_id <> 'kalmex-work-private' or (storage.foldername(name))[1] is distinct from 'sources')$r$;
begin
  if to_regclass('storage.objects') is null then
    raise notice 'no storage.objects: storage row rules skipped';
    return;
  end if;
  execute format('create policy source_files_read on storage.objects as restrictive for select to authenticated
    using (%s or kalmex_private.own_source_file(name, false))', not_a_source);
  execute format('create policy source_files_add on storage.objects as restrictive for insert to authenticated
    with check (%s or kalmex_private.own_source_file(name, false))', not_a_source);
  execute format('create policy source_files_change on storage.objects as restrictive for update to authenticated
    using (%1$s or kalmex_private.own_source_file(name, true))
    with check (%1$s or kalmex_private.own_source_file(name, true))', not_a_source);
  execute format('create policy source_files_remove on storage.objects as restrictive for delete to authenticated
    using (%s or kalmex_private.own_source_file(name, true))', not_a_source);
end $$;

alter policy chat_read on public.kalmex_conversation_sources
  using (user_id in (select kalmex_private.my_workspaces()) and conversation_id in (select kalmex_private.own_chats()));

-- The list of files that wait for removal holds their names, and who knows a file's name can claim it with a row of their
-- own chat. Only the server's clean-up reads the list.
revoke select on public.kalmex_chat_blob_cleanup from authenticated;
drop policy workspace_rows_read on public.kalmex_chat_blob_cleanup;

create function public.kalmex_deleted_documents(p_user uuid) returns table (id uuid, name text, deleted_at timestamptz)
  language plpgsql stable security definer set search_path = '' as $$
begin
  perform kalmex_private.require_workspace_access(p_user);
  return query
    select s.id, s.name, s.deleted_at from public.kalmex_conversation_sources s
    join public.kalmex_chat_directory d on d.user_id = s.user_id and d.id = s.conversation_id
    where s.user_id = p_user and s.deleted_at is not null
      and s.conversation_id in (select kalmex_private.readable_chats())
      and case when d.shared_at is null then d.author_id = kalmex_private.signed_in_person()
               else kalmex_private.my_role(p_user) in ('owner', 'admin') end
    order by s.deleted_at desc;
end $$;
revoke all on function public.kalmex_deleted_documents(uuid) from public, anon, authenticated;
grant execute on function public.kalmex_deleted_documents(uuid) to authenticated;
