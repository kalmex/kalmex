-- Work that an earlier version of Kalmex left waiting: paused, at its money limit, or for a yes to one action. Nothing can
-- take it up again, and while it stays open its chat can not be deleted. The worker (services/background/chat_upkeep.py)
-- ends it here with one plain line and what it cost; what was done is kept, and its open card closes with it. Work with a
-- plan that waits for a yes ends on that plan's own date, in kalmex_work_sweep_v2.
-- One item that can not be ended leaves the others alone. Returns how many ended; the caller comes again until it is none.
create function public.kalmex_old_work_end(p_batch integer default 100) returns integer
language plpgsql security definer set search_path = '' as $$
declare
  w record;
  v_ended integer := 0;
begin
  if kalmex_private.requested_workspace() is not null then
    raise exception 'workspace access denied: the end of old work serves no single business' using errcode = '42501';
  end if;
  if not pg_try_advisory_xact_lock(hashtextextended('kalmex_work_sweep', 0)) then
    return 0;
  end if;
  for w in select x.id, x.user_id, x.request_id, x.conversation_id from public.kalmex_work_items x
      where x.state = 'paused' or (x.state in ('waiting_approval', 'waiting_info')
        and not exists (select 1 from public.kalmex_work_plans p where p.work_item_id = x.id and p.state = 'proposed' and p.kind = 'plan'))
      order by x.created_at limit least(greatest(coalesce(p_batch, 100), 1), 1000)
      for no key update of x skip locked loop
    -- the order of every writer of a chat: the item, its request, the chat's lock; what is held elsewhere waits for the next round
    perform 1 from public.kalmex_requests q where q.id = w.request_id for no key update skip locked;
    continue when not found;
    continue when not pg_try_advisory_xact_lock(hashtextextended(w.conversation_id::text, 0));
    begin
      perform set_config('kalmex.stop_reason', 'stopped_unattended', true);
      perform kalmex_private.work_stop_now_v2(w.user_id, w.id);
      v_ended := v_ended + 1;
    exception when others then
      raise warning 'old work % could not be ended: %', w.id, sqlstate;
    end;
  end loop;
  perform set_config('kalmex.stop_reason', '', true);
  return v_ended;
end $$;
revoke all on function public.kalmex_old_work_end(integer) from public, anon, authenticated;
grant execute on function public.kalmex_old_work_end(integer) to service_role;
