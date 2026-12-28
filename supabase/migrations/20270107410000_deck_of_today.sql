-- kalmex:reviewed Two lists of allowed words only grow (the live kind deck.reads, the audience owners). live_audience is the body of 20261124130000 with one more group, owners; for chat and business it answers as before. The new trigger on kalmex_connections writes only into the new table kalmex_deck_reads and changes no answer of the previous release.
--
-- The board of the Command deck (26 Dec 2026): what a connected mailbox and calendar held when they were read last, so the
-- deck opens at once with it, and the mails a person put off until tomorrow.
--
-- kalmex_deck_reads   one row per connected account and service. The rows of a mailbox are the newest mail of each
--                     conversation Kalmex looked at (who, what about, its first words), those of a calendar the entries of
--                     today and tomorrow. Only owners read or write it, as only they read the account itself; it goes with
--                     the account. `reading_until` is held by the one read that runs now.
-- kalmex_deck_later   a conversation this person does not want to see until a time. Theirs alone.
create table public.kalmex_deck_reads (
  user_id uuid not null references public.workspaces(id) on delete cascade,
  connection_id uuid not null,
  service text not null check (service in ('mail', 'calendar')),
  state text not null default 'reading' check (state in ('reading', 'ok', 'unknown', 'connect')),
  rows jsonb not null default '[]' check (jsonb_typeof(rows) = 'array'),
  unread integer check (unread >= 0),
  more boolean not null default false,
  read_at timestamptz,
  tried_at timestamptz not null default 'epoch',
  reading_until timestamptz not null default 'epoch',
  primary key (connection_id, service),
  foreign key (user_id, connection_id) references public.kalmex_connections(user_id, id) on delete cascade
);
comment on column public.kalmex_deck_reads.user_id is 'Tenant key: the workspace id.';
create index deck_reads_by_business on public.kalmex_deck_reads(user_id, connection_id);

create table public.kalmex_deck_later (
  user_id uuid not null references public.workspaces(id) on delete cascade,
  person_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  connection_id uuid not null,
  thread text not null check (char_length(thread) between 1 and 200),
  mail text not null check (char_length(mail) between 1 and 200),
  until timestamptz not null,
  primary key (person_id, connection_id, thread),
  foreign key (user_id, connection_id) references public.kalmex_connections(user_id, id) on delete cascade
);
comment on column public.kalmex_deck_later.user_id is 'Tenant key: the workspace id.';
create index deck_later_by_account on public.kalmex_deck_later(user_id, connection_id);

alter table public.kalmex_deck_reads enable row level security;
alter table public.kalmex_deck_later enable row level security;
revoke all on public.kalmex_deck_reads, public.kalmex_deck_later from public, anon, authenticated, service_role;
grant select, insert, update on public.kalmex_deck_reads to authenticated, service_role;
grant select, insert, update, delete on public.kalmex_deck_later to authenticated, service_role;
create policy owners_read_and_write on public.kalmex_deck_reads for all to authenticated using (
  user_id in (select kalmex_private.my_workspaces()) and kalmex_private.my_role(user_id) = 'owner'
);
create policy own_rows on public.kalmex_deck_later for all to authenticated using (
  person_id = (select auth.uid()) and user_id in (select kalmex_private.my_workspaces())
  and kalmex_private.my_role(user_id) = 'owner'
);
create trigger kalmex_keep_tenant_key before update on public.kalmex_deck_reads
for each row when (old.user_id is not null and new.user_id is distinct from old.user_id)
execute function kalmex_private.keep_tenant_key();
create trigger kalmex_keep_tenant_key before update on public.kalmex_deck_later
for each row when (old.user_id is not null and new.user_id is distinct from old.user_id)
execute function kalmex_private.keep_tenant_key();

-- An open deck hears that a read behind it brought something new, never what. A read that found the same writes no note. Only
-- the owners hear it: when a mail came is not for anybody else either, so there is an audience for them. The function does
-- what it did for the two audiences it knew.
alter table kalmex_private.live_kinds
  drop constraint live_kinds_audience_check,
  add constraint live_kinds_audience_check check (audience in ('chat', 'business', 'owners'));
create or replace function kalmex_private.live_audience(p_business uuid, p_audience text, p_blind text, p_chat uuid,
                                                        p_row jsonb, p_gone boolean)
returns table (person_id uuid, sees boolean)
language sql stable security definer set search_path = '' as $$
  with chat as (
    select d.author_id, d.shared_at is not null as shared
    from public.kalmex_chat_directory d
    where p_audience = 'chat' and not p_gone and d.id = p_chat and d.user_id = p_business
    union all
    select kalmex_private.live_uuid(p_row ->> 'author_id'), coalesce(p_row ->> 'shared_at', '') <> ''
    where p_audience = 'chat' and p_gone
  ), members as (
    select m.user_id, m.role from public.workspace_members m where m.workspace_id = p_business
  ), readers as (
    select distinct m.user_id from members m join chat c on m.user_id = c.author_id or c.shared
  )
  select m.user_id, true from members m where p_audience = 'business' or (p_audience = 'owners' and m.role = 'owner')
  union all
  select r.user_id, not p_gone from readers r
  union all
  select m.user_id, false from members m
  where p_audience = 'chat' and p_blind = 'admins' and not p_gone and m.role in ('owner', 'admin')
    and exists (select 1 from chat) and m.user_id not in (select r.user_id from readers r)
$$;
insert into kalmex_private.live_kinds (kind, audience, blind) values
  ('deck.reads', 'owners', null);
insert into kalmex_private.live_sources (source, kind, ref, chat) values
  ('kalmex_deck_reads', 'deck.reads', null, null);
alter table public.kalmex_live_notes
  drop constraint kalmex_live_notes_kind_check,
  add constraint kalmex_live_notes_kind_check check (kind in (
    'actions.done', 'actions.waiting', 'chats.chats', 'chats.requests', 'connections.keys', 'costs.cap', 'costs.charges',
    'deck.reads', 'results.results', 'settings.permissions', 'team.members', 'work.items'));
create trigger kalmex_live_touch after update on public.kalmex_deck_reads
  for each row when ((old.state, old.rows, old.unread, old.more) is distinct from (new.state, new.rows, new.unread, new.more))
  execute function kalmex_private.live_touch();
create constraint trigger kalmex_live_note after update on public.kalmex_deck_reads
  deferrable initially deferred for each row
  when ((old.state, old.rows, old.unread, old.more) is distinct from (new.state, new.rows, new.unread, new.more))
  execute function kalmex_private.live_registry_note_trigger();

-- The words of an account end with the access to it: ended at Google, a service taken off, a permission lost. Whoever writes
-- that down, the rows go in the same step, and a read that runs then finds the row no longer its own and keeps nothing.
create function kalmex_private.deck_words_end_with_access() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  update public.kalmex_deck_reads r
     set state = 'connect', rows = '[]', unread = null, more = false, tried_at = now(), reading_until = 'epoch'
   where r.connection_id = new.id and r.user_id = new.user_id;
  return null;
end $$;
revoke all on function kalmex_private.deck_words_end_with_access() from public, anon, authenticated, service_role;
create trigger deck_words_end_with_access after update of status, services, scopes on public.kalmex_connections
  for each row when ((new.status = 'needs_reconnect' and old.status is distinct from new.status)
    or not new.services @> old.services or not new.scopes @> old.scopes)
  execute function kalmex_private.deck_words_end_with_access();

-- Every day, whether or not anybody opens the deck: mails older than the 14 days it looks at, entries of days gone by, and
-- what was put off until a time that has passed.
create function public.kalmex_deck_reads_purge() returns integer
language plpgsql volatile security definer set search_path = '' as $$
declare
  v_old bigint := extract(epoch from now() - interval '14 days');
  n integer;
begin
  perform kalmex_private.refuse_named_workspace();
  update public.kalmex_deck_reads r
     set rows = coalesce((select jsonb_agg(x.item order by x.place) from jsonb_array_elements(r.rows) with ordinality x(item, place)
                          where coalesce((x.item ->> 'at')::bigint, v_old) >= v_old), '[]')
   where r.service = 'mail' and exists (select 1 from jsonb_array_elements(r.rows) x(item) where (x.item ->> 'at')::bigint < v_old);
  get diagnostics n = row_count;
  update public.kalmex_deck_reads r set rows = '[]', state = 'reading'
   where r.service = 'calendar' and r.rows <> '[]' and r.read_at < now() - interval '3 days';
  delete from public.kalmex_deck_later l where l.until < now();
  return n;
end $$;
revoke all on function public.kalmex_deck_reads_purge() from public, anon, authenticated;
grant execute on function public.kalmex_deck_reads_purge() to service_role;
