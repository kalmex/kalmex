-- A picture that was read slowly is kept: past its time a reader loses its turn only when another one took it, which changes
-- kalmex:reviewed Same signature, rights and results. One condition less when a text is stored: the claim's time is no longer asked, the claim itself still is, and a second reader changes the claim, so a late first reader still cannot write over it. The live release calls it with the same arguments and gets the same answers; a read that took longer than 45 seconds is now kept.
-- the claim. Before, a read that was paid for was thrown away though nobody else had asked. Same signature, same rights.
create or replace function public.kalmex_picture_transcription_put(
  p_user uuid, p_person uuid, p_key uuid, p_label text, p_kind text, p_attachment uuid,
  p_claim uuid, p_text text
) returns jsonb
language plpgsql security definer set search_path = ''
as $$
declare
  source public.kalmex_picture_transcriptions%rowtype;
begin
  perform kalmex_private.require_workspace_access(p_user);
  if not kalmex_private.trusted_caller() or not exists (
    select 1 from public.workspace_members m where m.workspace_id = p_user and m.user_id = p_person
  ) then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  -- The server-owned writer checks workspace as well as the attachment foreign key.
  if p_attachment is not null and not exists (
    select 1 from public.kalmex_conversation_sources s
    join public.kalmex_chat_directory d on d.user_id = s.user_id and d.id = s.conversation_id
    where s.id = p_attachment and s.user_id = p_user and d.author_id = p_person
      and s.deleted_at is null and not kalmex_private.chat_hidden(s.user_id, s.conversation_id)
  ) then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  if p_text is null then
    insert into public.kalmex_picture_transcriptions
      (user_id, author_id, source_key, attachment_id, label, kind, claim_id, claim_until)
    values (p_user, p_person, p_key, p_attachment, p_label, p_kind, p_claim, now() + interval '45 seconds')
    on conflict (user_id, author_id, source_key) do update
      set claim_id = excluded.claim_id, claim_until = excluded.claim_until
      where kalmex_picture_transcriptions.text is null and kalmex_picture_transcriptions.claim_until <= now();
  else
    update public.kalmex_picture_transcriptions t set text = p_text
    where t.user_id = p_user and t.author_id = p_person and t.source_key = p_key
      and t.claim_id = p_claim and t.text is null;
  end if;
  select t.* into strict source from public.kalmex_picture_transcriptions t
    where t.user_id = p_user and t.author_id = p_person and t.source_key = p_key;
  if source.text is not null then
    return jsonb_build_object('text', source.text);
  end if;
  return jsonb_build_object('claimed', source.claim_id = p_claim and source.claim_until > now());
end;
$$;
