-- Mail drafts: the text, the people and the files of a mail a person prepares in a chat, theirs alone.
create table public.kalmex_mail_drafts (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.workspaces(id) on delete cascade,
  author_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  conversation_id uuid not null,
  revision integer not null default 1 check (revision > 0),
  body jsonb not null check (jsonb_typeof(body) = 'object'),
  saving text,
  sending text,
  saved jsonb,
  sent jsonb,
  last_sender text,
  used_at timestamptz,
  foreign key (conversation_id, user_id) references public.kalmex_chat_sessions(id, user_id) on delete cascade
);
comment on column public.kalmex_mail_drafts.user_id is 'Tenant key: the workspace id.';
create index mail_drafts_by_person on public.kalmex_mail_drafts(user_id, author_id, used_at desc);
create index mail_drafts_by_chat on public.kalmex_mail_drafts(conversation_id, user_id);
alter table public.kalmex_mail_drafts enable row level security;
revoke all on public.kalmex_mail_drafts from public, anon, authenticated, service_role;
grant select, insert, update on public.kalmex_mail_drafts to authenticated, service_role;
create policy own_drafts on public.kalmex_mail_drafts for all to authenticated using (
  author_id = (select auth.uid()) and user_id in (select kalmex_private.my_workspaces())
  and kalmex_private.my_role(user_id) = 'owner'
  and conversation_id in (select kalmex_private.own_chats())
);
create trigger kalmex_keep_tenant_key before update on public.kalmex_mail_drafts
for each row when (old.user_id is not null and new.user_id is distinct from old.user_id)
execute function kalmex_private.keep_tenant_key();
