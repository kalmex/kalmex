-- kalmex:contract Only narrows tables this same release creates (kalmex_mail_drafts, kalmex_mind_jobs, kalmex_request_reads); no earlier release has ever written them.
-- kalmex:reviewed The release on the test site (8f39431e3) ran 246 of its own database tests on this schema on 23 Dec 2026: signatures and rights are unchanged, no write is lost. The triggers only act on the new jobs.
-- The sealed sign-in a background job goes on with after a restart. It lay in a column of the job, which its author's own
-- requests can read, a backup holds beside the key that opens it, and which only the app emptied. Now it lies where no
-- request reads it: the author hands it in, the server's recovery takes it out, and the database lets it go when the job
-- no longer runs. It never outlives what it is: the sign-in's own end, the person's leaving and the token's hour all still
-- decide, each time it is used (services/auth.py authenticate_passive, the row rules).

create table kalmex_private.mind_job_keys (
  job_id uuid primary key references public.kalmex_mind_jobs (id) on delete cascade,
  user_id uuid not null,
  sealed jsonb not null check (jsonb_typeof(sealed) = 'object'),
  session_id uuid not null,
  expires_at timestamptz not null
);
comment on table kalmex_private.mind_job_keys is
  'A running job''s sealed sign-in, for the server''s recovery alone. Left out of every backup (tools/recovery/backup.py).';
comment on column kalmex_private.mind_job_keys.user_id is 'Tenant key: the workspace id.';
alter table kalmex_private.mind_job_keys enable row level security;
revoke all on kalmex_private.mind_job_keys from public, anon, authenticated, service_role;

insert into kalmex_private.chat_erase_sources (schema_name, table_name, column_name, treatment, reason) values
  ('kalmex_private', 'mind_job_keys', 'sealed', 'D', 'Goes with its job, and when the job no longer runs');

-- The author hands in the sign-in this very call was made with; nobody ever gets it back from here.
create function public.kalmex_mind_job_key(p_user uuid, p_job uuid, p_sealed jsonb) returns boolean
language plpgsql security definer set search_path = '' as $$
declare
  v_session uuid := kalmex_private.current_session_id();
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_mind_jobs', 'id', array[p_job::text]);
  perform 1 from public.kalmex_mind_jobs j where j.id = p_job and j.user_id = p_user
    and j.author_id = kalmex_private.signed_in_person() and j.state = 'running' for update;
  if not found or v_session is null then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  insert into kalmex_private.mind_job_keys (job_id, user_id, sealed, session_id, expires_at)
  values (p_job, p_user, p_sealed, v_session, to_timestamp((auth.jwt() ->> 'exp')::bigint))
  on conflict (job_id) do update set sealed = excluded.sealed, session_id = excluded.session_id, expires_at = excluded.expires_at;
  return true;
end $$;
revoke all on function public.kalmex_mind_job_key(uuid, uuid, jsonb) from public, anon, authenticated;
grant execute on function public.kalmex_mind_job_key(uuid, uuid, jsonb) to authenticated;

-- The jobs whose server stopped, with what they go on with. A key that opens nothing any more goes first: its sign-in ended,
-- its hour passed or its person left the business.
create function public.kalmex_mind_jobs_left() returns jsonb
language plpgsql security definer set search_path = '' as $$
begin
  perform kalmex_private.refuse_named_workspace();
  if not kalmex_private.trusted_caller() then
    raise exception 'jobs are recovered by the server only' using errcode = '42501';
  end if;
  delete from kalmex_private.mind_job_keys k using public.kalmex_mind_jobs j
    where j.id = k.job_id and (k.expires_at <= now() or not kalmex_private.session_active(j.author_id, k.session_id::text)
      or not exists (select 1 from public.workspace_members m where m.workspace_id = k.user_id and m.user_id = j.author_id));
  return (select coalesce(jsonb_agg(jsonb_build_object('id', j.id, 'user_id', j.user_id, 'author_id', j.author_id,
                                                       'sealed', k.sealed)), '[]'::jsonb)
          from public.kalmex_mind_jobs j join kalmex_private.mind_job_keys k on k.job_id = j.id
          where j.state = 'running' and j.lease_until <= now());
end $$;
revoke all on function public.kalmex_mind_jobs_left() from public, anon, authenticated;
grant execute on function public.kalmex_mind_jobs_left() to service_role;

create function kalmex_private.mind_job_key_goes() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  delete from kalmex_private.mind_job_keys where job_id = new.id;
  return null;
end $$;
revoke all on function kalmex_private.mind_job_key_goes() from public, anon, authenticated, service_role;
create trigger mind_job_key_goes after update of state on public.kalmex_mind_jobs
  for each row when (new.state <> 'running') execute function kalmex_private.mind_job_key_goes();

-- A job of a chat that goes to the trash stops, and its key goes with it. Restored, the person lets it go on.
create function kalmex_private.trash_stops_mind_jobs() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  update public.kalmex_mind_jobs set state = 'stopped', worker = null, revision = revision + 1, updated_at = now()
    where user_id = new.user_id and conversation_id = new.chat_id and state = 'running';
  return null;
end $$;
revoke all on function kalmex_private.trash_stops_mind_jobs() from public, anon, authenticated, service_role;
create trigger trash_stops_mind_jobs after insert on public.kalmex_chat_trash
  for each row execute function kalmex_private.trash_stops_mind_jobs();

alter table public.kalmex_mind_jobs drop column resume_key;
