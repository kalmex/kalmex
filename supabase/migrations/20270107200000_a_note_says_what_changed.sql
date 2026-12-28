-- kalmex:contract The notes taken away told an open screen "this chat changed" for every step of a message, though no list had changed. The previous release still hears every change its lists show but one: its open list of chats moves a chat to the top only when that list is opened again. Its waiting list, its list of work, its cards and its model button hear theirs as before.
-- kalmex:reviewed The triggers write notes only, deferred to the commit and under the note lock like every other one, so no write of the previous release can fail or wait on them in a new order. kalmex_private.live_registry_note_trigger does what it did for every table it served, and now also what kalmex_private.chat_trash_live_note did for the trash; no program calls either.
--
-- One message wrote ten notes: each of its events said that the chat, the request and often the work had changed, and every
-- list that shows any of them was read again, several times a message, in front of the answer itself. A note is now
-- written only where a list a person sees has really changed:
--   chats.chats       the chat itself: its title, summary, sharing, trash, or words of it that are hidden since a forget
--   chats.requests    a new message (what the chat's stream says about it after that is the stream's own)
--   work.items        a background job: it began, waits, goes on, ended (its own row, no longer every card's change)
--   actions.waiting   also a chat that went to the trash or came back with its waiting cards, and hidden words
--   connections.keys  also what a real call or a check said of a key, and a person's own local model
-- The sources are those of backend/services/registry/stores.json (guard G13 holds the two equal).

delete from kalmex_private.live_sources where (source, kind) in (
  ('request.received', 'chats.chats'),
  ('request.outcome', 'chats.chats'), ('request.outcome', 'chats.requests'),
  ('ack.committed', 'chats.chats'), ('ack.committed', 'chats.requests'),
  ('answer.committed', 'chats.chats'), ('answer.committed', 'chats.requests'),
  ('request.state', 'chats.chats'), ('request.state', 'chats.requests'),
  ('form.answered', 'chats.chats'), ('form.answered', 'chats.requests'),
  ('action.opened', 'work.items'), ('action.changed', 'work.items'));

insert into kalmex_private.live_sources (source, kind, ref, chat) values
  ('memory.hidden', 'chats.chats', 'conversation_id', 'conversation_id'),
  ('memory.hidden', 'actions.waiting', 'conversation_id', 'conversation_id'),
  ('memory.hidden', 'work.items', 'conversation_id', 'conversation_id'),
  ('kalmex_chat_trash', 'chats.chats', 'chat_id', 'chat_id'),
  ('kalmex_chat_trash', 'actions.waiting', 'chat_id', 'chat_id'),
  ('kalmex_chat_trash', 'work.items', 'chat_id', 'chat_id'),
  ('kalmex_mind_jobs', 'work.items', 'id', 'conversation_id'),
  ('ai_provider_health', 'connections.keys', null, null),
  ('kalmex_local_models', 'connections.keys', null, null);

-- A new message moves the chat's last time, and the first one also gives it its title; the message's own note says both.
-- Anything else of the row is a change of the chat.
drop trigger kalmex_live_touch on public.kalmex_chat_directory;
drop trigger kalmex_live_note on public.kalmex_chat_directory;
create trigger kalmex_live_touch after insert or delete on public.kalmex_chat_directory
  for each row execute function kalmex_private.live_touch();
create constraint trigger kalmex_live_note after insert or delete on public.kalmex_chat_directory
  deferrable initially deferred for each row execute function kalmex_private.live_registry_note_trigger();
create trigger kalmex_live_touch_change after update on public.kalmex_chat_directory
  for each row
  when ((to_jsonb(old) - array['last_message_at', 'updated_at', 'title', 'title_source_turn_id'])
      is distinct from (to_jsonb(new) - array['last_message_at', 'updated_at', 'title', 'title_source_turn_id'])
    or (old.title is distinct from new.title
      and (new.title_source_turn_id is null or new.title_source_turn_id is not distinct from old.title_source_turn_id)))
  execute function kalmex_private.live_touch();
create constraint trigger kalmex_live_note_change after update on public.kalmex_chat_directory
  deferrable initially deferred for each row
  when ((to_jsonb(old) - array['last_message_at', 'updated_at', 'title', 'title_source_turn_id'])
      is distinct from (to_jsonb(new) - array['last_message_at', 'updated_at', 'title', 'title_source_turn_id'])
    or (old.title is distinct from new.title
      and (new.title_source_turn_id is null or new.title_source_turn_id is not distinct from old.title_source_turn_id)))
  execute function kalmex_private.live_registry_note_trigger();

-- The trash hides a chat's waiting cards and its jobs with it, and brings them back. A trashed chat has no readers left, so
-- the readers its directory row names are told without the chat's id, as for a chat that is gone. A row left by a
-- permanent erase has no directory row any more: the erase's own delete there wrote the note. One function writes every
-- note of a transaction (the trash also stops the chat's jobs), so its locks are taken once, last.
create or replace function kalmex_private.live_registry_note_trigger() returns trigger
language plpgsql security definer set search_path = '' as $$
declare
  v_row jsonb;
begin
  if tg_table_name = 'kalmex_request_events' then
    perform kalmex_private.live_note_write(new.user_id, new.type, jsonb_build_object(
      'request_id', new.request_id, 'conversation_id', new.conversation_id, 'data', new.data), false);
  elsif tg_table_name = 'kalmex_chat_trash' then
    v_row := to_jsonb(case when tg_op = 'INSERT' then new else old end);
    select v_row || jsonb_build_object('author_id', d.author_id, 'shared_at', d.shared_at) into v_row
      from public.kalmex_chat_directory d
      where d.id = (v_row ->> 'chat_id')::uuid and d.user_id = (v_row ->> 'user_id')::uuid;
    if v_row is not null then
      perform kalmex_private.live_note_write((v_row ->> 'user_id')::uuid, tg_table_name, v_row, tg_op = 'INSERT');
    end if;
  elsif tg_table_name = 'workspace_members' then
    if tg_op = 'DELETE' then
      perform kalmex_private.live_note_write(old.workspace_id, tg_table_name, to_jsonb(old), false);
    else
      perform kalmex_private.live_note_write(new.workspace_id, tg_table_name, to_jsonb(new), false);
    end if;
  elsif tg_op = 'DELETE' then
    perform kalmex_private.live_note_write(old.user_id, tg_table_name, to_jsonb(old), true);
  elsif tg_table_name = 'kalmex_chat_directory' and tg_op = 'UPDATE'
        and to_jsonb(old) ->> 'shared_at' is not null and to_jsonb(new) ->> 'shared_at' is null then
    perform kalmex_private.live_note_write(old.user_id, tg_table_name, to_jsonb(old), true);
  else
    perform kalmex_private.live_note_write(new.user_id, tg_table_name, to_jsonb(new), false);
  end if;
  return null;
end $$;
drop trigger kalmex_chat_trash_live_note on public.kalmex_chat_trash;
drop function kalmex_private.chat_trash_live_note();
create trigger kalmex_live_touch after insert or delete on public.kalmex_chat_trash
  for each row execute function kalmex_private.live_touch();
create constraint trigger kalmex_live_note after insert or delete on public.kalmex_chat_trash
  deferrable initially deferred for each row execute function kalmex_private.live_registry_note_trigger();

-- A job writes its row at every step; only what its list shows is news. What it costs is the ledger's (costs.charges).
create trigger kalmex_live_touch after insert on public.kalmex_mind_jobs
  for each row execute function kalmex_private.live_touch();
create constraint trigger kalmex_live_note after insert on public.kalmex_mind_jobs
  deferrable initially deferred for each row execute function kalmex_private.live_registry_note_trigger();
create trigger kalmex_live_touch_change after update on public.kalmex_mind_jobs
  for each row when ((old.state, old.title, old.waiting, old.result, old.limit_usd, old.revision)
    is distinct from (new.state, new.title, new.waiting, new.result, new.limit_usd, new.revision))
  execute function kalmex_private.live_touch();
create constraint trigger kalmex_live_note_change after update on public.kalmex_mind_jobs
  deferrable initially deferred for each row
  when ((old.state, old.title, old.waiting, old.result, old.limit_usd, old.revision)
    is distinct from (new.state, new.title, new.waiting, new.result, new.limit_usd, new.revision))
  execute function kalmex_private.live_registry_note_trigger();

-- Every open window asked for the state of the AI every 20 seconds, only to hear of these two.
create trigger kalmex_live_touch after insert or delete on public.ai_provider_health
  for each row execute function kalmex_private.live_touch();
create constraint trigger kalmex_live_note after insert or delete on public.ai_provider_health
  deferrable initially deferred for each row execute function kalmex_private.live_registry_note_trigger();
create trigger kalmex_live_touch_change after update on public.ai_provider_health
  for each row when (old.state is distinct from new.state) execute function kalmex_private.live_touch();
create constraint trigger kalmex_live_note_change after update on public.ai_provider_health
  deferrable initially deferred for each row when (old.state is distinct from new.state)
  execute function kalmex_private.live_registry_note_trigger();
create trigger kalmex_live_touch after insert or update or delete on public.kalmex_local_models
  for each row execute function kalmex_private.live_touch();
create constraint trigger kalmex_live_note after insert or update or delete on public.kalmex_local_models
  deferrable initially deferred for each row execute function kalmex_private.live_registry_note_trigger();
