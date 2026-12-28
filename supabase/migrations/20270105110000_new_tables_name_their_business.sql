-- kalmex:contract Only narrows tables this same release creates (kalmex_mail_drafts, kalmex_mind_jobs); no earlier release has ever written them.
-- kalmex:reviewed Both tables are new in this release: the live release does not know them, and the rules only name the business the row was held to already.
-- The trash rule of a mail draft and of a background job names the business like the rule of every other table. Each row was
-- held to its business by the table's own rule already (own_drafts, own_jobs); now no single rule is without it.
alter policy chat_trash_insert on public.kalmex_mail_drafts
  with check (user_id in (select kalmex_private.my_workspaces())
              and (user_id, conversation_id) not in (select * from kalmex_private.trash_hidden_chats(false)));
alter policy chat_trash_update on public.kalmex_mail_drafts
  using (user_id in (select kalmex_private.my_workspaces())
         and (user_id, conversation_id) not in (select * from kalmex_private.trash_hidden_chats(false)))
  with check (user_id in (select kalmex_private.my_workspaces())
              and (user_id, conversation_id) not in (select * from kalmex_private.trash_hidden_chats(false)));
alter policy chat_trash_delete on public.kalmex_mail_drafts
  using (user_id in (select kalmex_private.my_workspaces())
         and (user_id, conversation_id) not in (select * from kalmex_private.trash_hidden_chats(false)));
alter policy chat_trash_insert on public.kalmex_mind_jobs
  with check (user_id in (select kalmex_private.my_workspaces())
              and (user_id, conversation_id) not in (select * from kalmex_private.trash_hidden_chats(false)));
alter policy chat_trash_update on public.kalmex_mind_jobs
  using (user_id in (select kalmex_private.my_workspaces())
         and (user_id, conversation_id) not in (select * from kalmex_private.trash_hidden_chats(false)))
  with check (user_id in (select kalmex_private.my_workspaces())
              and (user_id, conversation_id) not in (select * from kalmex_private.trash_hidden_chats(false)));
alter policy chat_trash_delete on public.kalmex_mind_jobs
  using (user_id in (select kalmex_private.my_workspaces())
         and (user_id, conversation_id) not in (select * from kalmex_private.trash_hidden_chats(false)));
