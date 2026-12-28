-- kalmex:contract Only the rule that reads a stored file of a chat and the rule that reads its row change, and both let in one kind more: a picture an answer made. Everything the previous release reads, writes or refuses stays as it was, and it never writes the new column.
-- A picture an answer made is a file of its chat like the ones a person attaches: the same table, the same place, the same
-- limits, and gone with the chat. `made_in` names the request whose answer shows it.
-- An attached file is its author's alone, also in a shared chat. A made picture is a part of the answer, so whoever may read
-- the chat may read it, and nobody else: a chat that is no longer shared shows it to its author only.
alter table public.kalmex_conversation_sources add column if not exists made_in uuid;
comment on column public.kalmex_conversation_sources.made_in is 'The request whose answer made this picture; empty for a file a person attached.';

create function kalmex_private.may_read_source_file(p_name text) returns boolean
  language sql stable security definer set search_path = '' as $$
  select kalmex_private.own_source_file(p_name, false) or exists (
      select 1 from public.kalmex_conversation_sources s
      where s.user_id in (select w from kalmex_private.my_workspaces() w)
        and p_name = 'sources/' || s.user_id || '/' || s.sha256
        and s.made_in is not null and s.deleted_at is null
        and s.conversation_id in (select kalmex_private.readable_chats()))
$$;
revoke all on function kalmex_private.may_read_source_file(text) from public, anon, authenticated;
grant execute on function kalmex_private.may_read_source_file(text) to authenticated;

do $$
begin
  if to_regclass('storage.objects') is null then
    raise notice 'no storage.objects: storage row rules skipped';
    return;
  end if;
  alter policy source_files_read on storage.objects
    using (bucket_id <> 'kalmex-work-private' or (storage.foldername(name))[1] is distinct from 'sources'
           or kalmex_private.may_read_source_file(name));
end $$;

alter policy chat_read on public.kalmex_conversation_sources
  using (user_id in (select kalmex_private.my_workspaces()) and (conversation_id in (select kalmex_private.own_chats())
         or (made_in is not null and conversation_id in (select kalmex_private.readable_chats()))));
