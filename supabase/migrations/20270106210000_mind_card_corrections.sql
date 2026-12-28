-- A waiting card can be corrected: a value of the person's own where the card allows one, and a new card that takes the
-- kalmex:reviewed kalmex_mind_action_change keeps its signature and rights and takes every listed value as before; the person's own text is taken only where a card names the field in `free`, which no card of the live release does. The trigger runs only for a new row of kind mind.act whose payload has the key `replaces`; the live release writes no such key (its payload: tool, content, choices, shown, outside, by_itself, job_id), so none of its writes reaches it. It closes only a waiting card of the same person in the same chat. Checked by an independent reader and by db/tests/test_mind_card_corrections_db.py.
-- place of an old one.

-- A field with choices, changed before the yes: only by the author, only while the card waits, only to a listed value or,
-- where the card says so (`free`), to the person's own short text.
create or replace function public.kalmex_mind_action_change(p_user uuid, p_action uuid, p_key text, p_value text) returns jsonb
language plpgsql security definer set search_path = '' as $$
declare
  a public.kalmex_chat_approvals;
begin
  perform kalmex_private.require_workspace_access(p_user);
  select * into a from public.kalmex_chat_approvals x
  where x.id = p_action and x.user_id = p_user for update;
  if not found or a.author_id is distinct from kalmex_private.signed_in_person() then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', a.conversation_id);
  if a.kind <> 'mind.act' then
    raise exception 'Not an action of the loop' using errcode = '22023', hint = 'not_a_choice';
  end if;
  if a.status <> 'pending' or a.expires_at <= now() then
    raise exception 'This action was already decided' using errcode = '55000', hint = 'decided';
  end if;
  if not coalesce((jsonb_typeof(a.payload -> 'choices' -> p_key) = 'array' and (a.payload -> 'choices' -> p_key) ? p_value)
     or (jsonb_typeof(a.payload -> 'free') = 'array' and (a.payload -> 'free') ? p_key
         and btrim(p_value) <> '' and char_length(p_value) <= 200 and p_value !~ '[[:cntrl:]]'), false) then
    raise exception 'Not one of the choices' using errcode = '22023', hint = 'not_a_choice';
  end if;
  update public.kalmex_chat_approvals x
     set payload = jsonb_set(x.payload, array['content', p_key], to_jsonb(btrim(p_value)))
   where x.id = a.id returning * into a;
  return to_jsonb(a) - 'claim';
end $$;

-- A new card that names the waiting one it stands for (payload `replaces`) closes it in the same step: from then on only
-- the new one can get a yes. One the person decided meanwhile keeps its decision.
create function kalmex_private.mind_card_replaced() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  update public.kalmex_chat_approvals x
     set status = 'rejected', decided_at = now(), result = jsonb_build_object('replaced_by', new.id)
   where x.id = (new.payload ->> 'replaces')::uuid and x.id <> new.id and x.user_id = new.user_id
     and x.conversation_id = new.conversation_id and x.author_id = new.author_id
     and x.kind = 'mind.act' and x.status = 'pending';
  return null;
end $$;
revoke all on function kalmex_private.mind_card_replaced() from public, anon, authenticated;
create trigger mind_card_replaced after insert on public.kalmex_chat_approvals
  for each row when (new.kind = 'mind.act' and new.payload ? 'replaces')
  execute function kalmex_private.mind_card_replaced();
