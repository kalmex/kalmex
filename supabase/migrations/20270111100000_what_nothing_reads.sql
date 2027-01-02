-- What nothing in Kalmex reads leaves the database:
--   * the switches of a service with many customers: a switch for named businesses, groups or a share of them, "coming soon", and the log of who
--     changed one. A switch is now on or off for the whole installation;
--   * the list of every column that holds words of a chat (chat_erase_sources): only the tests read it, and they have it now;
--   * columns no version of Kalmex filled or read: two groups of the business profile, labels of a task, parts of a job;
--   * the first form of a chat's summary, with what kept it, and the note of a chat: today's summary stands with what the AI read;
--   * settings of sounds and reports that do not exist, who invited a member, who made a kind of action automatic, and the numbers of an earlier
--     planner on a saved document;
--   * figures of the page Speed and cost that nothing measures; the time to the first word and the failed messages are read where they stand;
--   * sound and film as kinds of a stored file: Kalmex stores neither.
-- And a second lock closes: what only owners and admins may change asks for their second sign-in step too, and not for a deleted business.
--
-- kalmex:contract v0.1.0 and v0.1.1 do not run on this database since the files before this one: the program and the database are upgraded together.
-- kalmex:reviewed The functions below are the ones in use, without the step for what leaves.
--
-- Nothing a person made is thrown away. A switch that was set for some businesses only would change its meaning, and a job or a chat could hold
-- words in a column that is no longer emptied with its chat: then the file stops before it changes anything. Any other column that holds something
-- stays where it is, and nothing reads it.

do $$
declare
    place text[];
    held boolean;
begin
    foreach place slice 1 in array array[
        ['kalmex_flag_workspaces', 'flag_key', 'true'], ['kalmex_flag_group_members', 'group_key', 'true'],
        ['kalmex_feature_flags', 'percent', 'percent > 0 and not everyone']] loop
        continue when not exists (select from information_schema.columns where table_schema = 'public' and table_name = place[1] and column_name = place[2]);
        execute format('select exists (select from public.%I where %s)', place[1], place[3]) into held;
        if held then
            raise exception 'a switch is set for some businesses only, and from this version on a switch counts for the whole installation: nothing was changed'
                using hint = 'The guide has the three commands that take these away. Run them, then kalmex up in the new folder.';
        end if;
    end loop;
    foreach place slice 1 in array array[
        ['kalmex_jobs', 'progress', '{}'], ['kalmex_jobs', 'questions', '[]'],
        ['kalmex_jobs', 'action_receipts', '[]'], ['kalmex_jobs', 'external_receipt', '{}'],
        ['kalmex_chat_sessions', 'context_summary', '{}'], ['kalmex_chat_sessions', 'note', ''],
        ['kalmex_chat_directory', 'summary', ''], ['kalmex_chat_directory', 'summary_figures', '[]']] loop
        continue when not exists (select from information_schema.columns where table_schema = 'public' and table_name = place[1] and column_name = place[2]);
        execute format('select exists (select from public.%I where %I::text is distinct from %L and %I is not null)', place[1], place[2], place[3], place[2]) into held;
        if held then
            raise exception 'the column % of the table public.% still holds values: nothing was changed', place[2], place[1]
                using hint = 'Save these values and empty the column with the three commands of the guide, then run kalmex up in the new folder.';
        end if;
    end loop;
    if exists (select from public.kalmex_jobs where status in ('waiting_for_information', 'waiting_for_approval')) then
        raise exception 'a job still waits for an answer or a yes, which no job of Kalmex does any more: nothing was changed'
            using hint = 'The guide has the command that ends such a job. Run it, then kalmex up in the new folder.';
    end if;
end $$;

-- ------------------------------------------------------------------ the businesses whose settings I may change

create or replace function kalmex_private.my_admin_workspaces()
 returns setof uuid
 language sql
 stable security definer rows 4
 set search_path to ''
as $$
  select m.workspace_id
  from public.workspace_members m join public.workspaces w on w.id = m.workspace_id
  where m.user_id = kalmex_private.signed_in_person()
    and w.deleted_at is null
    and kalmex_private.role_rank(m.role) >= 2
    and (kalmex_private.requested_workspace() is null
         or m.workspace_id = kalmex_private.requested_workspace())
    and kalmex_private.second_step_ok(m.workspace_id, m.role)
$$;

-- ------------------------------------------------------------------ the functions in use, without those steps

create or replace function kalmex_private.flag_on(p_key text, p_workspace uuid)
 RETURNS boolean
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $$
  select p_workspace is not null and exists (
    select from public.kalmex_feature_flags f where f.key = p_key and f.enabled and f.everyone)
$$;

create or replace function public.kalmex_flags_snapshot()
 RETURNS jsonb
 LANGUAGE sql
 STABLE
 SET search_path TO 'public'
AS $$
  select jsonb_build_object(
    'flags', coalesce((select jsonb_agg(jsonb_build_object('key', f.key, 'enabled', f.enabled, 'everyone', f.everyone) order by f.key)
                       from kalmex_feature_flags f), '[]'::jsonb),
    'read_at', now())
$$;

create or replace function kalmex_private.kalmex_chat_erase(p_user uuid, p_chat uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  entry public.kalmex_chat_trash;
  actor uuid := kalmex_private.signed_in_person();
  worker boolean := kalmex_private.trusted_caller();
  counts jsonb := '{}';
  affected integer;
  queued integer;
  turn_ids uuid[];
  request_ids uuid[];
  job_ids uuid[];
  paths text[];
begin
  if to_regprocedure('kalmex_private.chat_trash_access_ready()') is null then
    return jsonb_build_object('outcome', 'unavailable');
  end if;
  select * into entry from public.kalmex_chat_trash t where (t.user_id, t.chat_id) = (p_user, p_chat);
  if not found or (not worker and entry.author_id is distinct from actor)
     or (worker and entry.erase_after > now())
     or not exists (select 1 from public.workspaces where id = p_user and deleted_at is null) then
    return jsonb_build_object('outcome', 'not_found');
  end if;
  if entry.erased_at is not null then
    return jsonb_build_object('outcome', 'erased', 'id', p_chat);
  end if;
  begin
    perform 1 from public.kalmex_requests
      where user_id = p_user and conversation_id = p_chat order by id for no key update nowait;
    -- the chat's stated facts, which a fact forget deletes before it waits for the chat's requests: taken here
    -- (nowait), never waited for while the requests are held
    perform 1 from public.kalmex_stated_facts f
      where f.user_id = p_user and (f.source_thread_id = p_chat or f.source_turn_id in (
        select t.id from public.kalmex_chat_turns t where t.user_id = p_user and t.conversation_id = p_chat))
      order by f.id for no key update nowait;
    perform pg_advisory_xact_lock(hashtextextended(p_chat::text, 0));
    perform 1 from public.kalmex_requests
      where user_id = p_user and conversation_id = p_chat order by id for no key update nowait;
    perform 1 from public.kalmex_chat_turns
      where user_id = p_user and conversation_id = p_chat order by id for no key update nowait;
  exception when lock_not_available then
    return jsonb_build_object('outcome', 'busy');
  end;
  select * into entry from public.kalmex_chat_trash t where (t.user_id, t.chat_id) = (p_user, p_chat);
  if not found or (not worker and entry.author_id is distinct from actor) then
    return jsonb_build_object('outcome', 'not_found');
  end if;
  if entry.erased_at is not null then
    return jsonb_build_object('outcome', 'erased', 'id', p_chat);
  end if;
  if kalmex_private.chat_trash_blocker(p_user, p_chat) is not null then
    return jsonb_build_object('outcome', 'busy');
  end if;

  update public.kalmex_chat_trash set erase_started_at = clock_timestamp()
   where (user_id, chat_id) = (p_user, p_chat);
  perform set_config('kalmex.chat_erase', p_chat::text, true);
  select array_agg(id) into turn_ids from public.kalmex_chat_turns where user_id = p_user and conversation_id = p_chat;
  select array_agg(id) into request_ids from public.kalmex_requests where user_id = p_user and conversation_id = p_chat;
  select array_agg(id) into job_ids from public.kalmex_jobs where user_id = p_user and context->>'conversation_id' = p_chat::text;
  select array_agg('sources/' || p_user::text || '/' || sha256) into paths
    from public.kalmex_conversation_sources where user_id = p_user and conversation_id = p_chat;

  update public.kalmex_agent_receipts r
    set turn_id = null, request_id = null, summary = '', action = kind, part = '',
        detail = coalesce((
          select jsonb_object_agg(e.key, e.value) from jsonb_each(r.detail) e
           where e.key in ('cost_usd', 'count', 'input_tokens', 'output_tokens')
             and jsonb_typeof(e.value) = 'number'
        ), '{}'::jsonb)
    where user_id = p_user and (conversation_id = p_chat);
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_agent_receipts', affected);

  update public.kalmex_stated_facts set source_thread_id = null, source_turn_id = null, source_quote = '[forgotten]'
    where user_id = p_user and (source_thread_id = p_chat or source_turn_id = any(turn_ids));
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_stated_facts', affected);

  -- the conversation role's released holders name a request of this chat (no foreign key): they go with it
  delete from kalmex_private.front_released
    where user_id = p_user and request_id = any(request_ids);
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('front_released', affected);

  counts := counts || jsonb_build_object(
    'kalmex_request_answers', (select count(*) from public.kalmex_request_answers where request_id = any(request_ids)),
    'kalmex_request_outputs', (select count(*) from public.kalmex_request_outputs where request_id = any(request_ids)),
    'front_leases', (select count(*) from kalmex_private.front_leases where request_id = any(request_ids)),
    'kalmex_result_requests', (select count(*) from public.kalmex_result_requests where request_id = any(request_ids)),
    'kalmex_request_events', (select count(*) from public.kalmex_request_events where conversation_id = p_chat)
  );

  delete from public.kalmex_requests
    where user_id = p_user and (conversation_id = p_chat);
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_requests', affected);

  delete from public.kalmex_request_events
    where user_id = p_user and (conversation_id = p_chat);

  delete from public.kalmex_chat_approvals
    where user_id = p_user and (conversation_id = p_chat);
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_chat_approvals', affected);

  delete from public.kalmex_conversation_sources
    where user_id = p_user and (conversation_id = p_chat);
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_conversation_sources', affected);

  -- forget's records of the chat's readers: which of its requests and turns the model may not see, and
  -- which facts they read. They name only ids and a reader kind; their readers go with the chat, so they go too.
  delete from kalmex_private.model_hidden
    where user_id = p_user and conversation_id = p_chat;
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('model_hidden', affected);

  delete from kalmex_private.fact_trail
    where user_id = p_user and ((reader = 'request' and reader_id = any(request_ids))
      or (reader = 'turn' and reader_id in (
        select t.id from public.kalmex_chat_turns t where t.user_id = p_user and t.conversation_id = p_chat)));
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('fact_trail', affected);

  delete from public.kalmex_chat_turns
    where user_id = p_user and (conversation_id = p_chat);
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_chat_turns', affected);

  delete from public.kalmex_chat_directory
    where user_id = p_user and (id = p_chat);
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_chat_directory', affected);

  update public.kalmex_jobs set request = '', context = jsonb_build_object('conversation_id', p_chat),
        result = '{}', failure_reason = '', last_error = '', paused_reason = '',
        schedule_key = null, period = null, worker_id = null
    where user_id = p_user and (id = any(job_ids));
  get diagnostics affected = row_count;
  counts := counts || jsonb_build_object('kalmex_jobs', affected);

  insert into public.kalmex_chat_blob_cleanup (user_id, path)
    select p_user, path from unnest(paths) path on conflict (path) do nothing;
  get diagnostics queued = row_count;
  counts := counts || jsonb_build_object('kalmex_chat_blob_cleanup', queued);
  insert into kalmex_private.chat_erase_files (user_id, chat_id, path)
    select user_id, p_chat, path from public.kalmex_chat_blob_cleanup
     where user_id = p_user and path = any(paths);
  get diagnostics queued = row_count;
  update public.kalmex_chat_trash set erased_at = clock_timestamp(), files_pending = queued
   where (user_id, chat_id) = (p_user, p_chat);
  insert into public.kalmex_chat_erase_log (user_id, chat_id, erased_by, counts)
    values (p_user, p_chat, actor, counts);
  perform set_config('kalmex.chat_erase', '', true);
  return jsonb_build_object('outcome', 'erased', 'id', p_chat);
end $$;

create or replace function public.kalmex_mind_document(p_user uuid, p_request uuid, p_id uuid, p_title text, p_body text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  r public.kalmex_requests;
  v_result uuid;
begin
  perform kalmex_private.require_workspace_access(p_user);
  select * into r from public.kalmex_requests q where q.id = p_request and q.user_id = p_user;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  if coalesce(btrim(p_title), '') = '' or coalesce(btrim(p_body), '') = '' or char_length(p_body) > 200000 then
    raise exception 'A document needs a title and its text' using errcode = '22023';
  end if;
  if exists (select 1 from public.kalmex_jobs j where j.id = p_id and j.user_id <> p_user) then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  insert into public.kalmex_jobs (id, user_id, kind, request, context, status, result, failure_reason, essential, created_at, updated_at, finished_at)
  values (p_id, p_user, 'agent_turn_result', left(btrim(p_title), 200),
    jsonb_build_object('notify_on_finish', false, 'conversation_id', r.conversation_id, 'author_id', r.author_id,
                       'turn_id', r.id, 'brief', jsonb_build_object('_owner_original_request', left(r.message, 4000)),
                       'medium', 'report'),
    'completed', jsonb_build_object('answer', p_body, 'format', 'report'), '',
    false, now(), now(), now())
  on conflict (id) do nothing;
  select x.id into v_result from public.kalmex_chat_results x where x.user_id = p_user and x.job_id = p_id;
  if v_result is null then
    raise exception 'The document was not saved' using errcode = '55000';
  end if;
  perform kalmex_private.kalmex_request_output_put(p_user, r.id, jsonb_build_object(
    'id', p_id, 'kind', 'document', 'title', left(btrim(p_title), 200), 'result_id', v_result));
  return jsonb_build_object('result_id', v_result);
end $$;

create or replace function kalmex_private.kalmex_save_spend_cap(p_user uuid, p_cap numeric)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  resumed integer := 0;
  changed boolean;
begin
  if not kalmex_private.trusted_caller() then
    perform kalmex_private.require_role(p_user, 'admin');
  end if;
  if p_cap is null or p_cap <= 0 or p_cap > 100000 then
    raise exception 'the cap is a positive amount in US dollars' using errcode = '22023';
  end if;
  insert into public.kalmex_spend_caps as caps (user_id, monthly_cap_usd, updated_at, updated_by)
  values (p_user, round(p_cap, 2), now(), auth.uid())
  on conflict (user_id) do update set monthly_cap_usd = excluded.monthly_cap_usd, updated_at = now(),
    updated_by = excluded.updated_by
  where caps.monthly_cap_usd is distinct from excluded.monthly_cap_usd;
  changed := found;
  if changed then
    update public.kalmex_jobs set run_after = null, paused_at = null, paused_reason = '', updated_at = now()
    where user_id = p_user and status = 'waiting' and paused_at is not null;
    get diagnostics resumed = row_count;
  end if;
  return jsonb_build_object('monthly_cap_usd', round(p_cap, 2), 'resumed_jobs', resumed, 'changed', changed);
end $$;

create or replace function kalmex_private.business_profile_schema(p_group text)
 RETURNS jsonb
 LANGUAGE sql
 IMMUTABLE
 SET search_path TO ''
AS $$
  select $schema$
{
  "services": {
    "type": "array",
    "max": 50,
    "item": {
      "type": "object",
      "fields": {
        "price_unit": {
          "type": "choice",
          "options": [
            "per session",
            "per job",
            "per item",
            "per hour",
            "per month",
            "per year",
            "from"
          ],
          "nullable": true
        },
        "name": {
          "type": "string",
          "min": 1,
          "max": 120
        },
        "description": {
          "type": "string",
          "min": 0,
          "max": 500
        },
        "price": {
          "type": "number",
          "min": 0,
          "max": 10000000,
          "nullable": true
        },
        "currency": {
          "type": "choice",
          "options": [
            "AED",
            "AFN",
            "ALL",
            "AMD",
            "ANG",
            "AOA",
            "ARS",
            "AUD",
            "AWG",
            "AZN",
            "BAM",
            "BBD",
            "BDT",
            "BGN",
            "BHD",
            "BIF",
            "BMD",
            "BND",
            "BOB",
            "BRL",
            "BSD",
            "BTN",
            "BWP",
            "BYN",
            "BZD",
            "CAD",
            "CDF",
            "CHF",
            "CLP",
            "CNY",
            "COP",
            "CRC",
            "CUC",
            "CUP",
            "CVE",
            "CZK",
            "DJF",
            "DKK",
            "DOP",
            "DZD",
            "EGP",
            "ERN",
            "ETB",
            "EUR",
            "FJD",
            "FKP",
            "GBP",
            "GEL",
            "GHS",
            "GIP",
            "GMD",
            "GNF",
            "GTQ",
            "GYD",
            "HKD",
            "HNL",
            "HRK",
            "HTG",
            "HUF",
            "IDR",
            "ILS",
            "INR",
            "IQD",
            "IRR",
            "ISK",
            "JMD",
            "JOD",
            "JPY",
            "KES",
            "KGS",
            "KHR",
            "KMF",
            "KPW",
            "KRW",
            "KWD",
            "KYD",
            "KZT",
            "LAK",
            "LBP",
            "LKR",
            "LRD",
            "LSL",
            "LYD",
            "MAD",
            "MDL",
            "MGA",
            "MKD",
            "MMK",
            "MNT",
            "MOP",
            "MRU",
            "MUR",
            "MVR",
            "MWK",
            "MXN",
            "MYR",
            "MZN",
            "NAD",
            "NGN",
            "NIO",
            "NOK",
            "NPR",
            "NZD",
            "OMR",
            "PAB",
            "PEN",
            "PGK",
            "PHP",
            "PKR",
            "PLN",
            "PYG",
            "QAR",
            "RON",
            "RSD",
            "RUB",
            "RWF",
            "SAR",
            "SBD",
            "SCR",
            "SDG",
            "SEK",
            "SGD",
            "SHP",
            "SLE",
            "SLL",
            "SOS",
            "SRD",
            "SSP",
            "STN",
            "SVC",
            "SYP",
            "SZL",
            "THB",
            "TJS",
            "TMT",
            "TND",
            "TOP",
            "TRY",
            "TTD",
            "TWD",
            "TZS",
            "UAH",
            "UGX",
            "USD",
            "UYU",
            "UZS",
            "VES",
            "VND",
            "VUV",
            "WST",
            "XAF",
            "XCD",
            "XCG",
            "XDR",
            "XOF",
            "XPF",
            "XSU",
            "YER",
            "ZAR",
            "ZMW",
            "ZWG",
            "ZWL"
          ],
          "nullable": true
        },
        "starting_price": {
          "type": "choice",
          "options": [
            "yes",
            "no"
          ],
          "nullable": true
        },
        "duration_minutes": {
          "type": "integer",
          "min": 15,
          "max": 480,
          "step": 15,
          "nullable": true
        },
        "job_time": {
          "type": "number",
          "min": 0.01,
          "max": 10000000,
          "nullable": true
        },
        "job_unit": {
          "type": "choice",
          "options": [
            "hours",
            "days",
            "weeks"
          ],
          "nullable": true
        }
      },
      "required": [
        "name"
      ]
    }
  },
  "customers": {
    "type": "object",
    "fields": {
      "area": {
        "type": "choice",
        "options": [
          "neighbourhood",
          "city",
          "region",
          "country",
          "several countries",
          "online worldwide"
        ],
        "nullable": true
      },
      "typical_customer": {
        "type": "string",
        "min": 0,
        "max": 300
      }
    }
  },
  "tone": {
    "type": "object",
    "fields": {
      "style": {
        "type": "choice",
        "options": [
          "warm",
          "formal",
          "direct",
          "playful",
          "calm"
        ],
        "nullable": true
      },
      "address": {
        "type": "choice",
        "options": [
          "first names",
          "formal"
        ],
        "nullable": true
      },
      "sign_off": {
        "type": "string",
        "min": 0,
        "max": 120
      },
      "words_to_avoid": {
        "type": "array",
        "max": 20,
        "item": {
          "type": "string",
          "min": 1,
          "max": 40
        }
      }
    }
  }
}
$schema$::jsonb -> p_group
$$;

create or replace function kalmex_private.business_profile_field(p_field text)
 RETURNS jsonb
 LANGUAGE sql
 IMMUTABLE
 SET search_path TO ''
AS $$
  select case
    when p_field = 'services' then kalmex_private.business_profile_schema(p_field)
    when p_field ~ '^(customers|tone)\.[a-z_]+$' then
      kalmex_private.business_profile_schema(split_part(p_field, '.', 1)) -> 'fields' -> split_part(p_field, '.', 2)
  end
$$;

create or replace function kalmex_private.kalmex_brain_stats(p_user uuid, p_from date, p_to date)
 returns jsonb
 language plpgsql
 stable security definer
 set search_path to ''
 set plan_cache_mode to 'force_custom_plan'
as $$
declare
  v_zone text;
  v_caller uuid := auth.uid();
  v_small constant int := 3;
  v_start timestamptz;
  v_end timestamptz;
begin
  if not kalmex_private.sees_business_totals(p_user) then
    raise exception 'workspace access denied' using errcode = '42501';
  end if;
  -- infinite dates fall outside the bounds; nothing is subtracted before they are refused (22023, never 22008)
  if p_from is null or p_to is null or p_from < date '0001-01-01' or p_to > date '9999-12-31' or p_to < p_from then
    raise exception 'bad range' using errcode = '22023';
  end if;
  if p_to - p_from > 91 then
    raise exception 'bad range' using errcode = '22023';
  end if;
  v_zone := kalmex_private.workspace_zone(p_user);
  -- a UTC window one day wider than the range on each side (every zone lies within it), for the time index
  v_start := (p_from - 1)::timestamp at time zone interval '0 hours';
  v_end := (p_to + 2)::timestamp at time zone interval '0 hours';
  return (with source as (
    -- every message of a person that came to its end; the report of a background job is no message
    select day.d, case when r.state = 'answered' then r.outcome end o, v_caller is not null and r.author_id = v_caller own,
      case when jsonb_typeof(r.routing -> 'first_word_ms') = 'number' then (r.routing -> 'first_word_ms')::float8 end first_words,
      case when jsonb_typeof(r.timing -> 'committed') = 'number' then (r.timing -> 'committed')::float8 end complete,
      (coalesce(r.routing ->> 'reason', '') = 'fallback')::int fallback, (r.state = 'failed')::int failed,
      case when a.request_id is not null then (a.notes is not null and a.notes <> '[]'::jsonb)::int end note, money.cost
    from public.kalmex_requests r
    -- the business's day (the database's one rule, kalmex_private.local_day), once per request (offset 0 keeps it a
    -- column instead of a copy in every filter)
    cross join lateral (select kalmex_private.local_day(r.created_at, v_zone) d offset 0) day
    left join public.kalmex_request_answers a on a.request_id = r.id and a.user_id = p_user
    left join lateral (select sum(l.cost_usd) cost from public.kalmex_usage_ledger l
      where l.user_id = p_user and l.build <> '' and l.build = 'turn:' || r.id::text and l.status in ('settled', 'expired')) money on true
    where r.user_id = p_user and r.state in ('answered', 'failed') and r.origin <> 'schedule'
      and r.created_at >= v_start and r.created_at < v_end and day.d between p_from and p_to
  ), totals as (
    -- one pass for the range and every day, for all outcomes and each; a percentile is percentile_disc (a measured value)
    select case when grouping(d) = 0 then d end bucket, case when grouping(o) = 0 then o else 'all' end label,
      count(*) n, sum(cost) total, avg(cost) mean, avg(fallback) fallback, avg(failed) failed, avg(note) note,
      percentile_disc(array[.5, .9]) within group (order by first_words) first_words,
      percentile_disc(array[.5, .9]) within group (order by complete) complete,
      -- how many messages of other people hold the value a figure is computed from
      count(*) filter (where not own) others, count(first_words) filter (where not own) others_first_words,
      count(complete) filter (where not own) others_complete, count(note) filter (where not own) others_note,
      count(cost) filter (where not own) others_cost
    from source group by grouping sets ((), (d), (o), (o, d))
    having grouping(o) = 1 or o is not null
  ), shown as (
    -- a cell of one or two messages, and a figure that would tell one or two messages of other people, stays empty
    select t.*, n < v_small small, n >= v_small and others not between 1 and v_small - 1 all_open,
      n >= v_small and others_first_words not between 1 and v_small - 1 first_words_open,
      n >= v_small and others_complete not between 1 and v_small - 1 complete_open,
      n >= v_small and others_note not between 1 and v_small - 1 note_open,
      n >= v_small and others_cost not between 1 and v_small - 1 cost_open
    from totals t
  ) select jsonb_build_object('from', p_from, 'to', p_to, 'rows', jsonb_agg(jsonb_build_object(
      'day', bucket, 'outcome', label, 'small', small and n > 0, 'count', n,
      'first_words_ms_p50', case when first_words_open then round(first_words[1]::numeric) end,
      'first_words_ms_p90', case when first_words_open then round(first_words[2]::numeric) end,
      'complete_ms_p50', case when complete_open then round(complete[1]::numeric) end,
      'complete_ms_p90', case when complete_open then round(complete[2]::numeric) end,
      'fallback_share', case when all_open then round(fallback, 4) end, 'failed_share', case when all_open then round(failed, 4) end,
      'note_share', case when note_open then round(note, 4) end,
      'usd_total', round(total, 6), 'usd_mean', case when cost_open then round(mean, 6) end)
    order by bucket nulls first, array_position(array['all', 'answer', 'ask'], label))) from shown);
end $$;

create or replace function public.kalmex_chat_context(p_user uuid, p_chat uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $$
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_chat_sessions', 'id', array[p_chat::text]);
  perform kalmex_private.require_chat_access(p_user, 'read', p_chat);
  return (
    select coalesce(last_call.context, '{}'::jsonb)
    from public.kalmex_chat_directory d
    left join lateral (
      select q.routing -> 'context' as context from public.kalmex_requests q
      where q.user_id = p_user and q.conversation_id = p_chat
        and q.routing -> 'context' ? 'used_tokens'
        and not kalmex_private.model_request_hidden(p_user, q.id)
      order by q.seq desc limit 1
    ) last_call on true
    where d.user_id = p_user and d.id = p_chat and not kalmex_private.chat_hidden(p_user, p_chat)
  );
end $$;

create or replace function public.kalmex_chat_directory_from_turn()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public'
AS $$
begin
 update kalmex_chat_directory set
  last_message_at=greatest(last_message_at,new.created_at),updated_at=now(),
  title_source_turn_id=case when title='New chat' and not title_custom then new.id else title_source_turn_id end,
  title=case when title='New chat' and not title_custom then left(regexp_replace(new.message,'[[:space:]]+',' ','g'),90) else title end
 where id=new.conversation_id and user_id=new.user_id;
 return new;
end $$;

create or replace function kalmex_private.kalmex_forget_scan_page_v2(p_user uuid, p_forget uuid, p_after uuid, p_limit integer)
 RETURNS jsonb
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  f kalmex_private.forgets;
  v_limit integer := least(greatest(coalesce(p_limit, 200), 1), 1000);
begin
  if not kalmex_private.trusted_caller() then
    raise exception 'fact_forget: the scan is the server''s' using errcode = '42501';
  end if;
  select * into f from kalmex_private.forgets x where x.id = p_forget and x.user_id = p_user;
  if not found or f.state <> 'begun' then
    raise exception 'fact_forget: forget unavailable' using errcode = '42501';
  end if;
  return coalesce((
    select jsonb_agg(jsonb_build_object(
      'id', p.id,
      'message', p.message,
      'kalmex', to_jsonb(array_remove(p.texts, null)),
      'person', to_jsonb(array_remove(array[p.chat_title], null)),
      'answer', p.answer,
      'own', p.own) order by p.id)
    from (
      select q.id, q.message, a.text as answer,
             -- a chat's title is derived from the person's first message: it is the person's words, not Kalmex's
             (select d.title from public.kalmex_chat_directory d where d.user_id = q.user_id and d.id = q.conversation_id
                and q.id = (select z.id from public.kalmex_requests z where z.conversation_id = q.conversation_id
                            and z.user_id = q.user_id order by z.created_at, z.id limit 1)) as chat_title,
             (select n -> 'own_lines' from jsonb_array_elements(a.notes) n
              where jsonb_typeof(n -> 'own_lines') = 'array' limit 1) as own,
             array[q.live_text]
               || kalmex_private.jsonb_strings(a.form) || kalmex_private.jsonb_strings(a.cannot)
               || kalmex_private.jsonb_strings(a.links)
               || kalmex_private.jsonb_strings(a.notes)
               || kalmex_private.jsonb_strings((select r.content from public.kalmex_request_reads r
                                                where r.request_id = q.id and r.user_id = q.user_id and r.part = 'answer'))
               || coalesce((select array_agg(t) from (
                    select o.title as t from public.kalmex_request_outputs o where o.request_id = q.id and o.user_id = q.user_id
                    union all select c.title from public.kalmex_chat_results c where c.user_id = q.user_id
                              and c.details ->> 'request_id' = q.id::text
                    union all select c.answer from public.kalmex_chat_results c where c.user_id = q.user_id
                              and c.details ->> 'request_id' = q.id::text
                    union all select g.summary from public.kalmex_agent_receipts g where g.request_id = q.id and g.user_id = q.user_id
                    union all select g.action from public.kalmex_agent_receipts g where g.request_id = q.id and g.user_id = q.user_id
                    union all select unnest(kalmex_private.jsonb_strings(g.detail)) from public.kalmex_agent_receipts g
                              where g.request_id = q.id and g.user_id = q.user_id
                  ) u where t is not null), '{}'::text[]) as texts
      from public.kalmex_requests q
      left join public.kalmex_request_answers a on a.request_id = q.id and a.user_id = q.user_id
      where q.user_id = p_user and not (q.routing @> '{"fact_links":1}'::jsonb) and (p_after is null or q.id > p_after)
      order by q.id limit v_limit) p), '[]'::jsonb);
end  $$;

create or replace function kalmex_private.agent_settings_stamp()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  v_me uuid := kalmex_private.signed_in_person();
begin
  new.updated_at := now();
  new.updated_by := v_me;
  if tg_op = 'INSERT' or new.paused is distinct from old.paused then
    new.paused_at := case when new.paused then now() end;
    new.paused_by := case when new.paused then v_me end;
  end if;
  return new;
end $$;

create or replace function kalmex_private.save_chat_result()
 RETURNS trigger
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $$
declare
  v_conv uuid;
  v_author uuid;
  v_result jsonb := coalesce(new.result, '{}'::jsonb);
  v_body jsonb;
  v_brief jsonb;
  v_kind text;
  v_cost record;
  v_reported numeric;
  v_answer text;
begin
  if new.status <> 'completed' or (tg_op = 'UPDATE' and old.status = 'completed') then
    return new;
  end if;
  if coalesce(new.context ->> 'conversation_id', '') !~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' then
    return new;
  end if;
  v_conv := (new.context ->> 'conversation_id')::uuid;
  select s.author_id into v_author from public.kalmex_chat_sessions s where s.id = v_conv and s.user_id = new.user_id;
  if not found then
    return new;
  end if;
  -- No error is swallowed here: when the result cannot be saved, the job's completion
  -- fails with it and the work runner retries; a finished job never stands without its saved result.
  begin
    v_body := case when jsonb_typeof(v_result -> 'candidate') = 'object' then v_result -> 'candidate' else v_result end;
    v_kind := case when coalesce(v_body ->> 'artifact_id', v_result ->> 'artifact_id') is not null then 'image'
                   else coalesce(nullif(v_body ->> 'format', ''), nullif(new.kind, ''), 'result') end;
    v_brief := coalesce(new.context -> 'brief', '{}'::jsonb) - 'lookup_context' - 'preparation_evidence';
    v_answer := coalesce(v_body ->> 'answer', '');
    begin
      v_reported := nullif(v_body -> 'usage' ->> 'estimated_cost_usd', '')::numeric;
    exception when others then
      v_reported := null;
    end;
    select * into v_cost from kalmex_private.chat_result_cost(new.user_id, new.id, v_reported);
    insert into public.kalmex_chat_results (
      user_id, conversation_id, job_id, author_id, kind, title, answer, details,
      inputs, model, provider, usage, cost_usd, cost_basis, ledger_table, ledger_ref, completed_at)
    values (
      new.user_id, v_conv, new.id,
      v_author, v_kind, left(coalesce(nullif(new.request, ''), 'Result'), 300), v_answer,
      jsonb_strip_nulls(jsonb_build_object(
        'format', v_body ->> 'format',
        'specialist', coalesce(v_body ->> 'specialist', new.context ->> 'specialist'),
        'checked', v_body -> 'evidence' -> 'checked',
        'issues', v_body -> 'evidence' -> 'issues',
        'checks', v_body -> 'checks',
        'sources_read', case when jsonb_typeof(v_body -> 'evidence' -> 'sources') = 'array'
                             then jsonb_array_length(v_body -> 'evidence' -> 'sources') end,
        'artifact_id', coalesce(v_body ->> 'artifact_id', v_result ->> 'artifact_id'),
        'lead_id', v_body ->> 'lead_id',
        'held', v_body -> 'held',
        'questions', v_body -> 'questions',
        'answer_chars', length(v_answer))),
      jsonb_strip_nulls(jsonb_build_object(
        'request', new.request,
        'objective', new.context ->> 'objective',
        'specialist', new.context ->> 'specialist',
        'medium', new.context ->> 'medium',
        'owner_request', v_brief ->> '_owner_original_request',
        'requested_at', v_brief ->> '_owner_requested_at',
        'brief', v_brief)),
      coalesce(v_body -> 'evidence' ->> 'model', v_body ->> 'model', v_result ->> 'model'),
      coalesce(v_body -> 'evidence' ->> 'provider', v_body ->> 'provider'),
      coalesce(case when jsonb_typeof(v_body -> 'usage') = 'object' then v_body -> 'usage' end, '{}'::jsonb),
      v_cost.cost_usd, v_cost.cost_basis,
      v_cost.ledger_table, v_cost.ledger_ref,
      coalesce(new.finished_at, now()))
    on conflict (user_id, job_id) do nothing;
  end;
  return new;
end $$;

-- ------------------------------------------------------------------ the switches

drop function if exists
    public.kalmex_flag_delete(text,text),
    public.kalmex_flag_group_delete(text,text),
    public.kalmex_flag_group_json(text),
    public.kalmex_flag_group_save(text,jsonb,text),
    public.kalmex_flag_json(text),
    public.kalmex_flag_save(text,jsonb,text,boolean);

drop table if exists public.kalmex_flag_workspaces, public.kalmex_flag_group_members, public.kalmex_flag_groups;

alter table public.kalmex_feature_flags
    drop column if exists percent,
    drop column if exists groups,
    drop column if exists coming_soon,
    drop column if exists salt,
    drop column if exists updated_by;

update public.kalmex_feature_flags f set description = x.now_says
    from (values ('agent_page_reading', 'Reading a web page: on for everyone; off only in an incident', 'Kalmex opens and reads web pages. It needs the web search.'),
                 ('agent_web_search', 'Web search: on for everyone; off only in an incident', 'Kalmex searches the web.'),
                 ('connections', 'Connected accounts: on for everyone; off only in an incident', 'Gmail and Google Calendar can be connected and used.'),
                 ('soft_delete', 'Recovery of deleted items: on for everyone; off only in an incident', 'A deleted item can be brought back for 30 days.')) x(key, said, now_says)
    where f.key = x.key and f.description = x.said;

comment on table public.kalmex_feature_flags is 'The switches of the installation: one is on when enabled and everyone are both true. Service role only.';

do $$
declare
    held boolean;
begin
    if to_regclass('public.kalmex_flag_changes') is null then
        return;
    end if;
    execute 'select exists (select from public.kalmex_flag_changes)' into held;
    if held then
        revoke all on table public.kalmex_flag_changes from public, anon, authenticated;
    else
        drop table public.kalmex_flag_changes;
    end if;
end $$;

-- ------------------------------------------------------------------ the list only the tests read

drop table if exists kalmex_private.chat_erase_sources;

-- ------------------------------------------------------------------ the columns

update kalmex_private.word_places set columns = array(
        select c from unnest(columns) with ordinality x(c, n)
        where c not in ('progress', 'questions', 'action_receipts', 'external_receipt', 'summary', 'summary_figures') order by n)
    where schema_name = 'public' and table_name in ('kalmex_jobs', 'kalmex_chat_directory');
delete from kalmex_private.word_places where schema_name = 'public' and table_name = 'kalmex_chat_sessions';

alter table public.kalmex_business_profile
    drop constraint if exists kalmex_business_profile_goals_check,
    drop constraint if exists kalmex_business_profile_tools_check,
    drop constraint if exists kalmex_business_profile_check,
    add constraint kalmex_business_profile_check check (
        octet_length(services::text) <= 200000 and octet_length(customers::text) <= 4096 and octet_length(tone::text) <= 6144);

alter table public.kalmex_jobs
    drop column if exists progress,
    drop column if exists questions,
    drop column if exists action_receipts,
    drop column if exists external_receipt,
    drop constraint if exists kalmex_jobs_status_check,
    add constraint kalmex_jobs_status_check check (status in ('waiting', 'working', 'completed', 'failed', 'cancelled'));

alter table public.kalmex_chat_sessions
    drop column if exists context_summary,
    drop column if exists note;

drop trigger if exists forget_invalidates_chat_summary on kalmex_private.forgets;
drop trigger if exists correction_invalidates_chat_summary on public.kalmex_stated_facts;
drop trigger if exists kalmex_chat_summary_guard_direct on public.kalmex_chat_directory;
drop function if exists
    kalmex_private.forget_invalidates_chat_summary(),
    kalmex_private.correction_invalidates_chat_summary(),
    kalmex_private.chat_summary_guard_direct(),
    kalmex_private.invalidate_chat_summaries(uuid,uuid);

drop index if exists public.kalmex_chat_directory_words;
drop index if exists public.kalmex_chat_turns_by_time;

alter table public.kalmex_chat_directory
    drop column if exists summary,
    drop column if exists summary_status,
    drop column if exists summary_upto_seq,
    drop column if exists summary_figures,
    drop column if exists summary_request_ids,
    drop column if exists summarized_at,
    drop column if exists summary_model,
    drop column if exists summary_ticket,
    drop column if exists summary_expires_at,
    drop column if exists summary_pending_upto,
    drop column if exists summary_write_attempts,
    drop column if exists summary_retry_at,
    drop column if exists closed_at;

-- The list of the saved documents, without the two numbers of an earlier planner. Title and request are looked up for the rows that are shown:
-- joined, a plan made for the average business compared every document of a large one with every chat.
drop view if exists public.kalmex_result_list;
create view public.kalmex_result_list with (security_invoker = true) as
    select r.id, r.user_id, r.conversation_id, r.job_id, r.author_id, r.shared_at, r.shared_by, r.kind, r.title, r.answer,
           r.details - 'request_id' - 'request_seq' as details, r.inputs, r.model, r.provider, r.usage, r.cost_usd, r.cost_basis, r.ledger_table,
           r.ledger_ref, r.completed_at, r.created_at,
           (select d.title from public.kalmex_chat_directory d where d.id = r.conversation_id and d.user_id = r.user_id) as conversation_title,
           (select q.request_id from public.kalmex_result_requests q where q.result_id = r.id and q.user_id = r.user_id) as request_id,
           (select q.request_seq from public.kalmex_result_requests q where q.result_id = r.id and q.user_id = r.user_id) as request_seq
    from public.kalmex_chat_results r;
revoke all on table public.kalmex_result_list from public, anon, authenticated, service_role;
grant select, references, trigger on table public.kalmex_result_list to authenticated;
grant all on table public.kalmex_result_list to service_role;

do $$
declare
    place text[];
    held boolean;
begin
    foreach place slice 1 in array array[
        ['kalmex_business_profile', 'goals', '[]'], ['kalmex_business_profile', 'tools', '{}'],
        ['tasks', 'priority', '0'], ['tasks', 'owner', 'kalmex'], ['tasks', 'kind', 'generic'],
        ['person_preferences', 'language', ''], ['person_preferences', 'sounds', '{}'],
        ['workspace_settings', 'report_currency', ''], ['workspace_settings', 'report_recipients', '{}'],
        ['workspace_members', 'invited_by', ''], ['kalmex_agent_settings', 'standing_by', '{}'],
        ['kalmex_chat_results', 'work_id', ''], ['kalmex_chat_results', 'work_revision', ''], ['kalmex_spend_caps', 'notified_period', '']] loop
        continue when not exists (select from information_schema.columns where table_schema = 'public' and table_name = place[1] and column_name = place[2]);
        execute format('select exists (select from public.%I where coalesce(%I::text, %L) <> %L)', place[1], place[2], place[3], place[3]) into held;
        if not held then
            execute format('alter table public.%I drop column %I', place[1], place[2]);
        end if;
    end loop;
end $$;

comment on table public.person_preferences is 'What Kalmex keeps for one person, the same in every business, and when they last saw the Action log. Only that person reads or changes it.';

drop type if exists kalmex_private.analytics_activity_source;

-- ------------------------------------------------------------------ the kinds of a stored file

update storage.buckets set allowed_mime_types = array(
        select m from unnest(allowed_mime_types) with ordinality x(m, n) where m not like 'audio/%' and m not like 'video/%' order by n)
    where id = 'kalmex-work-private';
