-- kalmex:reviewed The release on the test site (8f39431e3) ran 246 of its own database tests on this schema on 23 Dec 2026: signatures and rights are unchanged, no write is lost. The worker tick gives the same answer; it only leaves out businesses with nothing to do.
-- Only businesses with pending work or model keys need a dispatcher clock.
create index kalmex_expired_loops on public.loops(deleted_at, user_id) where deleted_at is not null;
create index kalmex_expired_sources on public.kalmex_conversation_sources(deleted_at, user_id) where deleted_at is not null;

create or replace function public.kalmex_worker_tick(
    p_worker text, p_kinds text[], p_workspace_limit integer, p_claim boolean,
    p_stale_seconds integer, p_release text, p_version text, p_started_at timestamptz,
    p_jobs_done bigint, p_names text[])
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
    inputs jsonb;
    claimed jsonb;
begin
    perform kalmex_private.refuse_named_workspace();
    if p_started_at is not null then
        perform public.kalmex_worker_heartbeat(p_worker, p_release, p_version, p_started_at, p_jobs_done);
    end if;
    if p_stale_seconds is not null then
        perform public.requeue_stale_kalmex_jobs(p_stale_seconds, 20);
    end if;
    -- Only when the dispatcher is due. No key material, messages or settings
    -- leave this read. Periods, quiet hours and deduplication stay in the dispatcher.
    if p_names is not null then
        with demand as materialized (
            select 'recovery_expiry' as kind, user_id from public.loops
                where deleted_at <= now() - interval '30 days'
            union select 'recovery_expiry', user_id from public.kalmex_conversation_sources
                where deleted_at <= now() - interval '30 days'
            union select 'chat_memory', user_id from public.kalmex_chat_blob_cleanup
            union select 'chat_erase', user_id from public.kalmex_chat_trash
                where erased_at is null and erase_after <= now()
            union select 'outbox_release', user_id from public.kalmex_outbox
                where status in ('held', 'sending') and release_at <= now()
            union select 'connection_health', user_id from public.kalmex_connections
        ), holders as materialized (
            select name, user_id from public.workspace_secrets where status = 'ok' and name = any(p_names)
        )
        select jsonb_build_object(
            'members', array(select user_id from (select user_id from demand union select user_id from holders) c
                             where exists (select from public.workspace_members m where m.workspace_id = c.user_id)
                             order by 1),
            'holders', array(select jsonb_build_array(name, user_id) from holders),
            'demand', jsonb_build_object(
                'recovery_expiry', array(select user_id from demand where kind = 'recovery_expiry'),
                'chat_memory', array(select user_id from demand where kind = 'chat_memory'),
                'chat_erase', array(select user_id from demand where kind = 'chat_erase'),
                'outbox_release', array(select user_id from demand where kind = 'outbox_release'),
                'connection_health', array(select user_id from demand where kind = 'connection_health')
            )
        ) into inputs;
    end if;
    if p_claim then
        select to_jsonb(j) into claimed from public.claim_kalmex_job_fair(p_worker, p_kinds, p_workspace_limit) j;
    end if;
    return jsonb_build_object('job', claimed, 'dispatch', inputs,
        'active', exists(select 1 from kalmex_private.session_activity
                         -- One live window plus a reconnect margin keeps the first job responsive.
                         where last_seen >= now() - interval '315 seconds'));
end $$;

revoke all on function public.kalmex_worker_tick(text,text[],integer,boolean,integer,text,text,timestamptz,bigint,text[])
    from public, anon, authenticated;
grant execute on function public.kalmex_worker_tick(text,text[],integer,boolean,integer,text,text,timestamptz,bigint,text[])
    to service_role;
