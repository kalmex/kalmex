-- The read of a picture that failed gives its turn back at once, so the next one need not wait until it runs out after 45
-- seconds. Only the person whose read it was, and only the very turn they name. False: it was not theirs, or already over.
create function public.kalmex_picture_transcription_release(p_user uuid, p_key uuid, p_claim uuid) returns boolean
language plpgsql security definer set search_path = '' as $$
begin
  perform kalmex_private.require_workspace_access(p_user);
  update public.kalmex_picture_transcriptions t set claim_until = now()
   where t.user_id = p_user and t.author_id = kalmex_private.signed_in_person() and t.source_key = p_key
     and t.claim_id = p_claim and t.claim_until > now() and t.text is null;
  return found;
end $$;
revoke all on function public.kalmex_picture_transcription_release(uuid, uuid, uuid) from public, anon, authenticated;
grant execute on function public.kalmex_picture_transcription_release(uuid, uuid, uuid) to authenticated, service_role;
