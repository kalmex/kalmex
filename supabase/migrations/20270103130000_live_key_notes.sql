-- A note when a key of the business is saved or removed (connections.keys), so every open window on every device reads
-- its AI and its keys again within seconds instead of at its next poll (the live channel; stores.json
-- `connections.keys.live`). The note says only that something changed: no name, no value, nothing of the row.
--
-- The tokens of connected accounts (`conn:...`) live in the same table and are renewed all day; no screen shows them as
-- keys, so they write no note. The triggers write only notes; what the live release writes and reads here is unchanged.

insert into kalmex_private.live_kinds (kind, audience, blind) values
  ('connections.keys', 'business', null);

insert into kalmex_private.live_sources (source, kind, ref, chat) values
  ('workspace_secrets', 'connections.keys', null, null);

alter table public.kalmex_live_notes
  drop constraint kalmex_live_notes_kind_check,
  add constraint kalmex_live_notes_kind_check check (kind in (
    'actions.done', 'actions.waiting', 'chats.chats', 'chats.requests', 'connections.keys', 'costs.cap', 'costs.charges',
    'results.results', 'settings.permissions', 'team.members', 'work.items'));

create trigger kalmex_live_touch after insert or update on public.workspace_secrets
  for each row when (new.name not like 'conn:%') execute function kalmex_private.live_touch();
create trigger kalmex_live_touch_gone after delete on public.workspace_secrets
  for each row when (old.name not like 'conn:%') execute function kalmex_private.live_touch();
create constraint trigger kalmex_live_note after insert or update on public.workspace_secrets
  deferrable initially deferred for each row when (new.name not like 'conn:%')
  execute function kalmex_private.live_registry_note_trigger();
create constraint trigger kalmex_live_note_gone after delete on public.workspace_secrets
  deferrable initially deferred for each row when (old.name not like 'conn:%')
  execute function kalmex_private.live_registry_note_trigger();
