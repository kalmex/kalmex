-- kalmex:contract Only narrows tables this same release creates (kalmex_mail_drafts, kalmex_mind_jobs, kalmex_request_reads); no earlier release has ever written them.
-- A mail draft goes when its chat is deleted for good. The erase of a chat keeps the row of kalmex_chat_sessions as an empty
-- shell and removes the chat's directory row, so the draft's link to the session alone left the mail's words, its people
-- and its files behind. A draft whose chat was erased already goes now.
delete from public.kalmex_mail_drafts d
where not exists (select from public.kalmex_chat_directory c where c.id = d.conversation_id and c.user_id = d.user_id);

alter table public.kalmex_mail_drafts add constraint kalmex_mail_drafts_chat_same_workspace
  foreign key (conversation_id, user_id) references public.kalmex_chat_directory (id, user_id) on delete cascade;

insert into kalmex_private.chat_erase_sources (schema_name, table_name, column_name, treatment, reason) values
  ('public', 'kalmex_mail_drafts', 'body', 'D', 'Chat-owned row: removed with the chat'),
  ('public', 'kalmex_mail_drafts', 'saving', 'D', 'Chat-owned row: removed with the chat'),
  ('public', 'kalmex_mail_drafts', 'sending', 'D', 'Chat-owned row: removed with the chat'),
  ('public', 'kalmex_mail_drafts', 'saved', 'D', 'Chat-owned row: removed with the chat'),
  ('public', 'kalmex_mail_drafts', 'sent', 'D', 'Chat-owned row: removed with the chat'),
  ('public', 'kalmex_mail_drafts', 'last_sender', 'D', 'Chat-owned row: removed with the chat');

-- The trash hides a draft as it hides every other row of the chat.
create policy chat_trash_select on public.kalmex_mail_drafts as restrictive for select to authenticated
  using ((user_id, conversation_id) not in (select * from kalmex_private.trash_hidden_chats(false)));
create policy chat_trash_insert on public.kalmex_mail_drafts as restrictive for insert to authenticated
  with check ((user_id, conversation_id) not in (select * from kalmex_private.trash_hidden_chats(false)));
create policy chat_trash_update on public.kalmex_mail_drafts as restrictive for update to authenticated
  using ((user_id, conversation_id) not in (select * from kalmex_private.trash_hidden_chats(false)))
  with check ((user_id, conversation_id) not in (select * from kalmex_private.trash_hidden_chats(false)));
create policy chat_trash_delete on public.kalmex_mail_drafts as restrictive for delete to authenticated
  using ((user_id, conversation_id) not in (select * from kalmex_private.trash_hidden_chats(false)));
