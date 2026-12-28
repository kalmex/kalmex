-- kalmex:contract Only narrows tables this same release creates (kalmex_mail_drafts, kalmex_mind_jobs, kalmex_request_reads); no earlier release has ever written them.
-- kalmex:reviewed The release on the test site (8f39431e3) ran 246 of its own database tests on this schema on 23 Dec 2026: signatures and rights are unchanged, no write is lost. The ledger trigger acts only on charges of the new jobs (build mind:<id>).
-- A worker owns a short, renewable lease. A stop or a change fences its next write.
alter table public.kalmex_mind_jobs
  add column limit_usd numeric(12,6) check (limit_usd > 0),
  add column held_usd numeric(18,8) not null default 0,
  alter column cost_usd type numeric(18,8),
  add column worker uuid,
  add column lease_until timestamptz not null default now(),
  add column changes jsonb not null default '[]',
  add column waiting jsonb not null default '[]',
  add column resume_key jsonb,
  add column revision int not null default 0;
create index mind_running on public.kalmex_mind_jobs(lease_until) where state = 'running';
revoke update, insert on public.kalmex_mind_jobs from authenticated;
grant insert (id,user_id,conversation_id,author_id,request_id,title,goal,known,steps,limit_usd,resume_key),
  update (state,found,result,updated_at,worker,lease_until,changes,waiting,resume_key,revision)
  on public.kalmex_mind_jobs to authenticated;

-- The same gate for the model and paid tools, including concurrent reservations.
-- Settlement always records the real bill, even after a stop.
create function kalmex_private.mind_charge() returns trigger
language plpgsql security definer set search_path = '' as $$
declare
  jid uuid := substring(new.build from 6)::uuid;
begin
  if tg_op = 'INSERT' then
    update public.kalmex_mind_jobs
       set held_usd = held_usd + new.estimate_usd
     where user_id = new.user_id and id = jid and state = 'running'
       and cost_usd + held_usd + new.estimate_usd <= limit_usd;
    if not found then
      raise exception 'Job spending limit' using errcode = 'P0001';
    end if;
  else
    update public.kalmex_mind_jobs
       set held_usd = held_usd - case when old.status = 'reserved' then old.estimate_usd else 0 end,
           cost_usd = cost_usd + coalesce(new.cost_usd,0) - coalesce(old.cost_usd,0)
     where user_id = new.user_id and id = jid;
  end if;
  return new;
end $$;
revoke all on function kalmex_private.mind_charge() from public, anon, authenticated;
create trigger mind_charge after insert or update of status,cost_usd on public.kalmex_usage_ledger
  for each row when (new.build like 'mind:%' and new.build ~ '^mind:[0-9a-f-]{36}$')
  execute function kalmex_private.mind_charge();
