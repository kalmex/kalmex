-- The Kalmex database as every change up to 20270111100000 leaves it, for an empty database only. Never edit it by hand: a
-- change is a file of its own in supabase/migrations. db/migrate.py loads this file in one transaction and records the
-- versions it stands for (the list beside it).

set local check_function_bodies = false;
set local client_min_messages = warning;
create extension if not exists vector with schema public;
select pg_catalog.set_config('search_path', '', true);

CREATE SCHEMA kalmex_private;

CREATE TYPE kalmex_private.answer_kind AS ENUM (
    'length',
    'no_lists',
    'no_tables',
    'other'
);

CREATE DOMAIN kalmex_private.region_city_value AS jsonb
	CONSTRAINT region_city_value_check CHECK ((jsonb_typeof(VALUE) = 'object'::text));

CREATE TYPE public.customer_kind AS ENUM (
    '',
    'individuals',
    'families',
    'small businesses',
    'companies',
    'public bodies',
    'other'
);

CREATE FUNCTION kalmex_private.account_ends_with_a_deleted_person() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  if exists (select 1 from auth.users u where u.id = old.created_by) then return null; end if;
  delete from public.workspace_secrets s where s.user_id = old.user_id and s.name like 'conn:' || old.id::text || ':%';
  delete from public.kalmex_connections c where c.id = old.id and c.user_id = old.user_id;
  return null;
end $$;

CREATE FUNCTION kalmex_private.account_of(p_user uuid) RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select encode(sha256(convert_to(lower(trim(u.email)), 'UTF8')), 'hex') from auth.users u where u.id = p_user
$$;

CREATE FUNCTION kalmex_private.accounts_end_with_their_person() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  -- the business itself is being deleted: everything of it goes with it
  if not exists (select 1 from public.workspaces w where w.id = old.workspace_id) then return null; end if;
  delete from public.workspace_secrets s using public.kalmex_connections c
  where c.user_id = old.workspace_id and c.created_by = old.user_id
    and s.user_id = c.user_id and s.name like 'conn:' || c.id::text || ':%';
  delete from public.kalmex_connections c where c.user_id = old.workspace_id and c.created_by = old.user_id;
  return null;
end $$;

CREATE FUNCTION kalmex_private.address_at(p_person uuid, p_at timestamp with time zone) RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select coalesce(
    (select c.old_address from kalmex_private.account_address_changes c
     where c.person_id = p_person and c.changed_at > p_at order by c.changed_at, c.id limit 1),
    (select u.email::text from auth.users u where u.id = p_person))
$$;

CREATE FUNCTION kalmex_private.address_may_return(p_person uuid, p_address text, p_current text) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  with recent as (
    select c.id, c.old_address, c.new_address, c.changed_at from kalmex_private.account_address_changes c
    where c.person_id = p_person and c.changed_at > now() - interval '7 days'
  ), held as (
    (select lower(c.old_address) as address, '-infinity'::timestamptz as since from recent c order by c.changed_at, c.id limit 1)
    union all
    select lower(c.new_address), c.changed_at from recent c
  )
  select coalesce((select min(h.since) from held h where h.address = lower(p_address))
                  < coalesce((select min(h.since) from held h where h.address = lower(p_current)), 'infinity'::timestamptz), false)
$$;

CREATE FUNCTION kalmex_private.agent_action_left_running() RETURNS jsonb
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $$
  select jsonb_build_object('outcome', 'unknown', 'reason_code', 'uncertain',
    'reason', 'may have happened; the result was not confirmed, so it is not repeated (the reply that started this '
              'stopped before its result was saved)')
$$;

COMMENT ON FUNCTION kalmex_private.agent_action_left_running() IS 'The detail a claim closed as unknown carries: outcome unknown, reason uncertain (the words of receipts.left_running).';

CREATE FUNCTION kalmex_private.agent_action_opening(p_status text, p_turn uuid, p_job uuid, p_approval uuid, p_detail jsonb) RETURNS boolean
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $$
  select coalesce(p_status = 'running' and p_turn is not null and p_job is null and p_approval is null
                  and p_detail ? 'content_hash' and not (p_detail ? 'receipt') and p_detail ? 'claim', false)
$$;

COMMENT ON FUNCTION kalmex_private.agent_action_opening(p_status text, p_turn uuid, p_job uuid, p_approval uuid, p_detail jsonb) IS 'Whether a receipt row is the opening (claim) of an automatic chat action: running, of a turn, no job, no card, a content hash, no provider answer, marked claim by the gate.';

CREATE FUNCTION kalmex_private.agent_action_starts_in_its_turn() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_reqs uuid[];
  v_locked uuid[];
begin
  if not kalmex_private.agent_action_opening(new.status, new.turn_id, new.job_id, new.approval_id, new.detail) then
    return new;          -- not the opening of an automatic chat action (a provider's answer is on it, other work)
  end if;
  if tg_op = 'UPDATE'
     and kalmex_private.agent_action_opening(old.status, old.turn_id, old.job_id, old.approval_id, old.detail) then
    return new;          -- an edit of a claim already taken: never a new opening
  end if;
  -- a turn of a request only with its request held. Its turn's request
  -- and the requests of the stale claimed turns (below) in one statement, in id order (two statements would leave id
  -- order, and a forget taking the same requests in id order meets them, measured); the ids it locked are kept
  select coalesce(array_agg(x.id), '{}'::uuid[]) into v_reqs from (
    select q.id from public.kalmex_requests q
     where q.id = new.turn_id or q.id in (select t.id from public.kalmex_chat_turns t
     where t.user_id = new.user_id and t.id <> new.turn_id
     and kalmex_private.chat_turn_left(t.status, t.started_at, t.created_at, t.author_id, t.session_id)
     and t.id in (select r.turn_id from public.kalmex_agent_receipts r      -- the claim index's own terms
                   where r.user_id = new.user_id and r.detail ->> 'content_hash' = new.detail ->> 'content_hash'
                     and r.status = 'running' and r.job_id is null and r.approval_id is null
                     and r.turn_id is not null and r.detail ? 'content_hash' and not (r.detail ? 'receipt')
                     and r.detail ? 'claim'))
     order by q.id for no key update of q) x;
  perform 1 from public.kalmex_chat_turns t
   where t.id = new.turn_id and t.user_id = new.user_id and t.status = 'working'
     for share;
  if not found then
    raise exception 'this reply is no longer the working one, so the action was not started'
      using errcode = '55000', hint = 'turn not working';
  end if;
  -- the stale claimed turns whose requests this locked (above), in id order, then the stale claimed turns without a
  -- request, in id order; only the turns locked are written (as the forget does).
  -- A turn that turned stale after the requests were locked is neither locked nor written in this pass: its claim
  -- stays open and the one-claim index decides this opening (the tests show which way)
  select coalesce(array_agg(x.id), '{}'::uuid[]) into v_locked from (
    select t.id from public.kalmex_chat_turns t
     where t.id = any(v_reqs) and t.user_id = new.user_id and t.id <> new.turn_id
     and kalmex_private.chat_turn_left(t.status, t.started_at, t.created_at, t.author_id, t.session_id)
     and t.id in (select r.turn_id from public.kalmex_agent_receipts r      -- the claim index's own terms
                   where r.user_id = new.user_id and r.detail ->> 'content_hash' = new.detail ->> 'content_hash'
                     and r.status = 'running' and r.job_id is null and r.approval_id is null
                     and r.turn_id is not null and r.detail ? 'content_hash' and not (r.detail ? 'receipt')
                     and r.detail ? 'claim')
     order by t.id for no key update of t) x;
  select v_locked || coalesce(array_agg(x.id), '{}'::uuid[]) into v_locked from (
    select t.id from public.kalmex_chat_turns t
     where t.user_id = new.user_id and t.id <> new.turn_id
     and kalmex_private.chat_turn_left(t.status, t.started_at, t.created_at, t.author_id, t.session_id)
     and t.id in (select r.turn_id from public.kalmex_agent_receipts r      -- the claim index's own terms
                   where r.user_id = new.user_id and r.detail ->> 'content_hash' = new.detail ->> 'content_hash'
                     and r.status = 'running' and r.job_id is null and r.approval_id is null
                     and r.turn_id is not null and r.detail ? 'content_hash' and not (r.detail ? 'receipt')
                     and r.detail ? 'claim')
       and not exists (select 1 from public.kalmex_requests q where q.id = t.id)
     order by t.id for no key update of t) x;
  -- a claim of exactly this action whose reply is gone does not block this one: that reply is released by the
  -- stale rule (its claims close with it, trigger below), and a claim left by a reply that already stopped closes
  update public.kalmex_chat_turns t
     set status = 'failed', reply = 'That turn stopped before it finished. Please repeat your request.'
   where t.id = any(v_locked) and t.user_id = new.user_id and t.id <> new.turn_id
     and kalmex_private.chat_turn_left(t.status, t.started_at, t.created_at, t.author_id, t.session_id)
     and t.id in (select r.turn_id from public.kalmex_agent_receipts r      -- the claim index's own terms
                   where r.user_id = new.user_id and r.detail ->> 'content_hash' = new.detail ->> 'content_hash'
                     and r.status = 'running' and r.job_id is null and r.approval_id is null
                     and r.turn_id is not null and r.detail ? 'content_hash' and not (r.detail ? 'receipt')
                     and r.detail ? 'claim');
  update public.kalmex_agent_receipts r
     set status = 'failed', detail = r.detail || kalmex_private.agent_action_left_running(), updated_at = now()
   where r.user_id = new.user_id and r.detail ->> 'content_hash' = new.detail ->> 'content_hash'
     and r.status = 'running' and r.job_id is null and r.approval_id is null
     and r.turn_id is not null and r.detail ? 'content_hash' and not (r.detail ? 'receipt') and r.detail ? 'claim'
     and r.turn_id is distinct from new.turn_id
     and not exists (select 1 from public.kalmex_chat_turns t
                      where t.id = r.turn_id and t.user_id = r.user_id and t.status = 'working');
  return new;
end $$;

COMMENT ON FUNCTION kalmex_private.agent_action_starts_in_its_turn() IS 'Trigger: the receipt of an automatic chat action is opened (status running, no provider answer) only while its turn is the working one; a claim of the same action whose reply is gone is closed first.';

CREATE FUNCTION kalmex_private.agent_actions_close_with_their_turn() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  update public.kalmex_agent_receipts r
     set status = 'failed', detail = r.detail || kalmex_private.agent_action_left_running(), updated_at = now()
   where r.user_id = new.user_id and r.turn_id = new.id       -- the claim index's own terms (the open claims only)
     and r.status = 'running' and r.job_id is null and r.approval_id is null
     and r.turn_id is not null and r.detail ? 'content_hash' and not (r.detail ? 'receipt') and r.detail ? 'claim';
  return null;
end $$;

COMMENT ON FUNCTION kalmex_private.agent_actions_close_with_their_turn() IS 'Trigger: when a turn stops being the working one, its open action claims are closed as unknown.';

CREATE FUNCTION kalmex_private.agent_settings_stamp() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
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

CREATE FUNCTION kalmex_private.ai_request_log_job_of_its_business() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  if new.job_id is not null and not exists (
      select 1 from public.kalmex_jobs j where j.id = new.job_id and j.user_id = new.user_id) then
    raise exception 'no such job in this business' using errcode = '23503';
  end if;
  return new;
end $$;

CREATE FUNCTION kalmex_private.all_my_workspaces() RETURNS SETOF uuid
    LANGUAGE sql STABLE SECURITY DEFINER ROWS 4
    SET search_path TO ''
    AS $$
  select m.workspace_id from public.workspace_members m join public.workspaces w on w.id = m.workspace_id
  where m.user_id = kalmex_private.signed_in_person() and w.deleted_at is null
$$;

CREATE FUNCTION kalmex_private.announce_access_change() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  if tg_op = 'DELETE' then
    insert into public.workspace_access_events (workspace_id, person_id, kind)
    values (old.workspace_id, old.user_id, 'removed');
  elsif new.role is distinct from old.role then
    insert into public.workspace_access_events (workspace_id, person_id, kind)
    values (new.workspace_id, new.user_id, 'role_changed');
  end if;
  delete from public.workspace_access_events where created_at < now() - interval '1 day';
  return null;
end $$;

CREATE FUNCTION kalmex_private.answer_notes_apart(p_notes jsonb) RETURNS jsonb
    LANGUAGE plpgsql IMMUTABLE
    SET search_path TO ''
    AS $$
declare
  v_kept jsonb := case when jsonb_typeof(p_notes) = 'array' then p_notes else '[]'::jsonb end;
  v_apart jsonb := '[]'::jsonb;
  n record;
  v_long boolean := false;
begin
  loop
    select x.note, (x.ord - 1)::int as at into n
    from jsonb_array_elements(v_kept) with ordinality x(note, ord)
    where jsonb_typeof(x.note) = 'object' and not x.note ? 'apart'
      and case when v_long then not x.note ?| array['own_lines', 'refusals', 'new_request']
               else x.note ?| array['origins', 'plain_lines', 'search_proof', 'draft'] end
    order by pg_column_size(x.note) desc, x.ord limit 1;
    if not found then
      exit when v_long;
      v_long := true;
    end if;
    exit when v_long and pg_column_size(v_kept) <= 4096;
    continue when n.note is null;
    v_apart := v_apart || jsonb_build_array(jsonb_build_object('at', n.at, 'note', n.note));
    v_kept := jsonb_set(v_kept, array[n.at::text], jsonb_build_object('apart',
        coalesce(n.note ->> 'key', (select k from jsonb_object_keys(n.note) k order by k limit 1), 'note'))
      || case when jsonb_typeof(n.note -> 'forget_confirm') = 'array' then jsonb_build_object('forget_confirm',
           (select coalesce(jsonb_agg(jsonb_build_object('ids', coalesce(f -> 'ids', '[]'::jsonb))), '[]'::jsonb)
            from jsonb_array_elements(n.note -> 'forget_confirm') f where jsonb_typeof(f) = 'object'))
         else '{}'::jsonb end);
  end loop;
  return jsonb_build_object('kept', v_kept, 'apart', v_apart);
end $$;

CREATE FUNCTION kalmex_private.answer_notes_whole(p_kept jsonb, p_apart jsonb) RETURNS jsonb
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $$
  select coalesce(jsonb_agg(coalesce(x.note, k.note) order by k.ord), '[]'::jsonb)
  from jsonb_array_elements(case when jsonb_typeof(p_kept) = 'array' then p_kept else '[]'::jsonb end)
       with ordinality k(note, ord)
  left join lateral (
    select e -> 'note' as note from jsonb_array_elements(case when jsonb_typeof(p_apart) = 'array' then p_apart
                                                              else '[]'::jsonb end) e
    where (e ->> 'at')::bigint = k.ord - 1 limit 1) x on true
  where x.note is not null or jsonb_typeof(k.note) <> 'object' or not k.note ? 'apart'
$$;

CREATE FUNCTION kalmex_private.answer_rule_window() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_prior uuid;
begin
  if tg_op = 'INSERT' then
    if new.source_kind = 'screen' and new.rule_kind is null then
      select x.rule_kind into new.rule_kind from public.kalmex_stated_facts x
        where x.user_id = new.user_id and x.scope = new.scope and x.person_id is not distinct from new.person_id
          and (x.id = new.replaces_id or (new.replaces_id is null and x.subject = new.subject and x.status = 'active'))
        order by x.stated_at desc limit 1;
    end if;
  elsif old.status = 'unconfirmed' and new.status = 'active' and new.rule_kind <> 'other' then
    update public.kalmex_stated_facts x set status = 'replaced', replaced_at = now(), replaced_by_id = new.id
      where x.user_id = new.user_id and x.scope = new.scope and x.person_id is not distinct from new.person_id
        and x.rule_kind = new.rule_kind and x.status = 'active'
      returning x.id into v_prior;
    new.replaces_id := coalesce(v_prior, new.replaces_id);
  end if;
  return new;
end $$;

CREATE FUNCTION kalmex_private.business_profile_field(p_field text) RETURNS jsonb
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $_$
  select case
    when p_field = 'services' then kalmex_private.business_profile_schema(p_field)
    when p_field ~ '^(customers|tone)\.[a-z_]+$' then
      kalmex_private.business_profile_schema(split_part(p_field, '.', 1)) -> 'fields' -> split_part(p_field, '.', 2)
  end
$_$;

CREATE FUNCTION kalmex_private.business_profile_schema(p_group text) RETURNS jsonb
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $_$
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
$_$;

CREATE FUNCTION kalmex_private.business_profile_valid(p_value jsonb, p_spec jsonb) RETURNS boolean
    LANGUAGE plpgsql IMMUTABLE
    SET search_path TO ''
    AS $_$
declare
  v_type text := jsonb_typeof(p_value);
  v_kind text := p_spec ->> 'type';
  v_text text := p_value #>> '{}';
  v_num numeric;
begin
  if p_value is null or p_spec is null then return false; end if;
  if v_type = 'null' then return coalesce((p_spec ->> 'nullable')::boolean, false); end if;
  case v_kind
    when 'string' then
      return v_type = 'string' and length(v_text) between (p_spec ->> 'min')::int and (p_spec ->> 'max')::int
             and ((p_spec ->> 'min')::int = 0 or v_text ~ '[^[:space:]]');
    when 'choice' then
      return v_type = 'string' and (p_spec -> 'options') ? v_text;
    when 'month' then
      return v_type = 'string' and v_text ~ '^(19[0-9]{2}|20[0-9]{2}|2100)-(0[1-9]|1[0-2])$';
    when 'number', 'integer' then
      if v_type <> 'number' then return false; end if;
      v_num := v_text::numeric;
      return v_num between (p_spec ->> 'min')::numeric and (p_spec ->> 'max')::numeric
             and (v_kind = 'number' or mod(v_num, (p_spec ->> 'step')::int) = 0);
    when 'object' then
      if v_type <> 'object' then return false; end if;
      return not exists (select 1 from jsonb_array_elements_text(p_spec -> 'required') r(key)
                         where not p_value ? r.key)
         and not exists (select 1 from jsonb_each(p_value) f
                         where not kalmex_private.business_profile_valid(f.value, p_spec -> 'fields' -> f.key));
    when 'array' then
      if v_type <> 'array' or jsonb_array_length(p_value) > (p_spec ->> 'max')::int then return false; end if;
      return not exists (select 1 from jsonb_array_elements(p_value) i(value)
                         where not kalmex_private.business_profile_valid(i.value, p_spec -> 'item'))
         and (not coalesce((p_spec ->> 'unique')::boolean, false)
              or jsonb_array_length(p_value) = (select count(distinct i.value) from jsonb_array_elements(p_value) i(value)));
    else return false;
  end case;
end $_$;

CREATE FUNCTION kalmex_private.business_zone(p_user uuid) RETURNS text
    LANGUAGE sql STABLE
    SET search_path TO ''
    AS $$
  select coalesce((
    select s.timezone from public.workspace_settings s
    where s.user_id = p_user and exists (
      select 1 from kalmex_private.zone_names z where z.name = s.timezone
    )
  ), 'UTC')
$$;

CREATE FUNCTION kalmex_private.chat_erase_counts_valid(p_counts jsonb) RETURNS boolean
    LANGUAGE sql IMMUTABLE STRICT
    SET search_path TO ''
    AS $_$
  select case when jsonb_typeof(p_counts) = 'object' then not exists (
    select 1 from jsonb_each(p_counts) e
    where jsonb_typeof(e.value) <> 'number' or e.value::text !~ '^[0-9]+$'
  ) else false end
$_$;

CREATE FUNCTION kalmex_private.chat_hidden(p_workspace uuid, p_chat uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select exists (
    select 1 from public.kalmex_chat_trash t where t.user_id = p_workspace and t.chat_id = p_chat
  )
$$;

CREATE FUNCTION kalmex_private.chat_result_cost(p_workspace uuid, p_job uuid, p_reported numeric, OUT cost_usd numeric, OUT cost_basis text, OUT ledger_table text, OUT ledger_ref uuid) RETURNS record
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_rows int;
  v_estimated int;
begin
  select count(*), count(*) filter (where l.cost_basis = 'estimated'), coalesce(sum(l.cost_usd), 0),
         (array_agg(l.id order by l.created_at desc, l.id desc))[1]
    into v_rows, v_estimated, cost_usd, ledger_ref
  from public.ai_request_log l
  where l.user_id = p_workspace and l.job_id = p_job;
  if v_rows > 0 then
    cost_basis := case when v_estimated > 0 then 'estimated' else 'measured' end;
    ledger_table := 'ai_request_log';
  elsif coalesce(p_reported, 0) > 0 then
    cost_usd := p_reported;
    cost_basis := 'reported';
    ledger_ref := null;
  else
    cost_usd := 0;
    cost_basis := 'none';
    ledger_ref := null;
  end if;
end $$;

CREATE FUNCTION kalmex_private.chat_trash_access_ready() RETURNS boolean
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $$ select true $$;

CREATE FUNCTION kalmex_private.chat_trash_blocker(p_workspace uuid, p_chat uuid) RETURNS text
    LANGUAGE sql STABLE
    SET search_path TO ''
    AS $$
  select case
    when exists (
      select 1 from public.kalmex_chat_turns t
       where t.user_id = p_workspace and t.conversation_id = p_chat and t.status = 'working'
    ) or exists (
      select 1 from public.kalmex_requests r
       where r.user_id = p_workspace and r.conversation_id = p_chat and r.state = 'received'
    ) or exists (
      select 1 from public.kalmex_jobs j
       where j.user_id = p_workspace and j.context->>'conversation_id' = p_chat::text
         and j.status not in ('completed', 'failed', 'cancelled')
    ) then 'busy'
  end
$$;

CREATE FUNCTION kalmex_private.chat_turn_left(p_status text, p_started timestamp with time zone, p_created timestamp with time zone, p_author uuid, p_session uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select p_status = 'working' and (coalesce(p_started, p_created) < now() - interval '4 minutes'
                                   or kalmex_private.turn_session_ended(p_author, p_session))
$$;

COMMENT ON FUNCTION kalmex_private.chat_turn_left(p_status text, p_started timestamp with time zone, p_created timestamp with time zone, p_author uuid, p_session uuid) IS 'Whether a working turn was left by its reply: the stale rule of kalmex_chat_begin_queued (more than 4 minutes, or its sign-in ended).';

CREATE FUNCTION kalmex_private.signed_in_person() RETURNS uuid
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select auth.uid() where kalmex_private.session_active(auth.uid(), auth.jwt() ->> 'session_id')
$$;

CREATE TABLE public.kalmex_chat_directory (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    kind text NOT NULL,
    title text DEFAULT 'New chat'::text NOT NULL,
    title_custom boolean DEFAULT false NOT NULL,
    started_at timestamp with time zone DEFAULT now() NOT NULL,
    last_message_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    author_id uuid DEFAULT kalmex_private.signed_in_person(),
    shared_at timestamp with time zone,
    shared_by uuid,
    title_source_turn_id uuid,
    CONSTRAINT kalmex_chat_directory_kind_check CHECK ((kind = ANY (ARRAY['main'::text, 'shared'::text, 'historical'::text])))
);

COMMENT ON COLUMN public.kalmex_chat_directory.user_id IS 'Tenant key: the id of the workspace (business) this row belongs to. Not a person id.';

COMMENT ON COLUMN public.kalmex_chat_directory.author_id IS 'The person whose thread this is. Only they read it unless it is shared (shared_at).';

COMMENT ON COLUMN public.kalmex_chat_directory.shared_at IS 'When the author shared the thread with the business (read only for the others); null = private.';

CREATE FUNCTION kalmex_private.chats_readable(p_workspace uuid, p_person uuid, p_server boolean) RETURNS SETOF public.kalmex_chat_directory
    LANGUAGE sql STABLE
    AS $$
  select d.* from public.kalmex_chat_directory d
  where d.user_id = p_workspace
    and (p_server or d.author_id = p_person or d.shared_at is not null)
    and not exists (select 1 from public.kalmex_chat_trash t where t.user_id = d.user_id and t.chat_id = d.id)
$$;

CREATE FUNCTION kalmex_private.chats_readable_by(p_workspace uuid, p_person uuid) RETURNS SETOF uuid
    LANGUAGE plpgsql STABLE SECURITY DEFINER ROWS 200
    SET search_path TO ''
    AS $$
begin
  return query select c.id from kalmex_private.chats_readable(p_workspace, p_person, false) c;
end $$;

CREATE TABLE public.kalmex_usage_ledger (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    period date DEFAULT (date_trunc('month'::text, (now() AT TIME ZONE 'UTC'::text)))::date NOT NULL,
    provider text NOT NULL,
    model text DEFAULT ''::text NOT NULL,
    feature text NOT NULL,
    specialist text DEFAULT ''::text NOT NULL,
    build text DEFAULT ''::text NOT NULL,
    optional boolean DEFAULT true NOT NULL,
    status text DEFAULT 'reserved'::text NOT NULL,
    basis text DEFAULT ''::text NOT NULL,
    estimate_usd numeric(18,8) NOT NULL,
    input_estimate_usd numeric(18,8) DEFAULT 0 NOT NULL,
    cost_usd numeric(18,8),
    units jsonb DEFAULT '{}'::jsonb NOT NULL,
    receipt jsonb DEFAULT '{}'::jsonb NOT NULL,
    attempt integer DEFAULT 1 NOT NULL,
    request_ref text DEFAULT ''::text NOT NULL,
    reason text DEFAULT ''::text NOT NULL,
    reserved_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone DEFAULT (now() + '00:10:00'::interval) NOT NULL,
    settled_at timestamp with time zone,
    CONSTRAINT kalmex_usage_ledger_attempt_check CHECK (((attempt >= 1) AND (attempt <= 20))),
    CONSTRAINT kalmex_usage_ledger_basis_check CHECK ((basis = ANY (ARRAY[''::text, 'measured'::text, 'estimated'::text]))),
    CONSTRAINT kalmex_usage_ledger_build_check CHECK ((char_length(build) <= 200)),
    CONSTRAINT kalmex_usage_ledger_cost_usd_check CHECK (((cost_usd >= (0)::numeric) AND (cost_usd <= (100000)::numeric))),
    CONSTRAINT kalmex_usage_ledger_estimate_usd_check CHECK (((estimate_usd >= (0)::numeric) AND (estimate_usd <= (100000)::numeric))),
    CONSTRAINT kalmex_usage_ledger_feature_check CHECK (((char_length(feature) >= 1) AND (char_length(feature) <= 200))),
    CONSTRAINT kalmex_usage_ledger_input_estimate_usd_check CHECK (((input_estimate_usd >= (0)::numeric) AND (input_estimate_usd <= (100000)::numeric))),
    CONSTRAINT kalmex_usage_ledger_model_check CHECK ((char_length(model) <= 120)),
    CONSTRAINT kalmex_usage_ledger_provider_check CHECK (((char_length(provider) >= 1) AND (char_length(provider) <= 80))),
    CONSTRAINT kalmex_usage_ledger_settled CHECK (((status = 'reserved'::text) = (cost_usd IS NULL))),
    CONSTRAINT kalmex_usage_ledger_specialist_check CHECK ((char_length(specialist) <= 120)),
    CONSTRAINT kalmex_usage_ledger_status_check CHECK ((status = ANY (ARRAY['reserved'::text, 'settled'::text, 'expired'::text]))),
    CONSTRAINT kalmex_usage_ledger_tagged CHECK (((feature <> ''::text) AND ((specialist <> ''::text) OR (build <> ''::text))))
);

COMMENT ON TABLE public.kalmex_usage_ledger IS 'One row per paid call attempt: reserved, then settled as measured or estimated. The id is the stable ledger reference. Members read; only the server-only ledger functions write.';

COMMENT ON COLUMN public.kalmex_usage_ledger.user_id IS 'The business this row belongs to (the workspace id).';

CREATE FUNCTION kalmex_private.check_usage_actor(g public.kalmex_usage_ledger, p_person uuid) RETURNS void
    LANGUAGE plpgsql STABLE
    SET search_path TO ''
    AS $$
declare
  owner_id uuid;
begin
  if p_person is null then return; end if;
  case split_part(g.build, ':', 1)
    when 'person' then owner_id := kalmex_private.usage_tag_ref(g.build, 'person');
    when 'turn' then
      select author_id into owner_id from public.kalmex_chat_turns
        where user_id = g.user_id and id = kalmex_private.usage_tag_ref(g.build, 'turn');
    when 'receipt' then
      select author_id into owner_id from public.kalmex_agent_receipts
        where user_id = g.user_id and id = kalmex_private.usage_tag_ref(g.build, 'receipt');
    when 'job' then
      select author_id into owner_id from public.kalmex_jobs
        where user_id = g.user_id and id = kalmex_private.usage_tag_ref(g.build, 'job');
      if owner_id is null then return; end if;
    else return;
  end case;
  if owner_id is distinct from p_person then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
end $$;

CREATE FUNCTION kalmex_private.connection_is_mine(p_user uuid, p_connection uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select kalmex_private.trusted_caller() or not exists (
    select 1 from public.kalmex_connections c
    where c.id = p_connection and c.user_id = p_user
      and (kalmex_private.my_role(c.user_id) = 'owner'
           or (kalmex_private.my_role(c.user_id) = 'admin' and c.created_by = kalmex_private.signed_in_person())) is not true)
$$;

CREATE FUNCTION kalmex_private.current_session_id() RETURNS uuid
    LANGUAGE sql STABLE
    SET search_path TO ''
    AS $_$
  select case when coalesce(auth.jwt() ->> 'session_id', '') ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
              then (auth.jwt() ->> 'session_id')::uuid end
$_$;

CREATE FUNCTION kalmex_private.customers_keep() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO ''
    AS $$
begin
  if tg_op = 'INSERT' then
    new.id := gen_random_uuid();
    if current_user <> 'service_role' then
      new.created_by := kalmex_private.signed_in_person();
    end if;
    new.created_at := now();
    new.updated_at := clock_timestamp();
  else
    new.id := old.id;
    new.created_by := old.created_by;
    new.created_at := old.created_at;
    new.updated_at := greatest(clock_timestamp(), old.updated_at + interval '1 microsecond');
  end if;
  return new;
end $$;

CREATE FUNCTION kalmex_private.deck_words_end_with_access() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  update public.kalmex_deck_reads r
     set state = 'connect', rows = '[]', unread = null, more = false, tried_at = now(), reading_until = 'epoch'
   where r.connection_id = new.id and r.user_id = new.user_id;
  return null;
end $$;

CREATE FUNCTION kalmex_private.erase_turn_marks() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  delete from public.kalmex_turn_marks where user_id=new.user_id and conversation_id=new.chat_id;
  return new;
end $$;

CREATE FUNCTION kalmex_private.event_seq_rule() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_next bigint;
begin
  select coalesce(max(e.seq), 0) + 1 into v_next from public.kalmex_request_events e
  where e.conversation_id = new.conversation_id;
  if new.seq <> v_next then
    raise exception 'an event of this chat must take seq % (got %)', v_next, new.seq using errcode = '23514';
  end if;
  return new;
end $$;

CREATE FUNCTION kalmex_private.event_text(p_text text) RETURNS text
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $$
  select case when octet_length(p_text) <= 16000 then p_text end
$$;

CREATE FUNCTION kalmex_private.fact_action_event() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  f public.kalmex_stated_facts;
  event_kind text;
begin
  if tg_op = 'DELETE' then
    f := old;
    event_kind := 'erased';
    -- The parent may itself be in the process of being erased.
    if not exists (select from public.workspaces where id=f.user_id) then return null; end if;
    if not exists (select from public.kalmex_chat_sessions where user_id=f.user_id and id=f.source_thread_id)
      then f.source_thread_id := null; end if;
  else
    f := new;
    if tg_op = 'INSERT' then
      -- A fact that still waits for a yes is not in force: its event is written when it is confirmed.
      event_kind := case when f.status <> 'active' then null
                         when starts_with(f.subject,'style.') then 'rule' else 'kept' end;
    elsif old.status is distinct from f.status then
      event_kind := case when f.status in ('forgotten','undone') then 'forgotten'
                         when f.status='active' and old.status='unconfirmed' then 'confirmed'
                         when f.status='active' and old.status='forgotten' then 'restored' end;
    end if;
  end if;
  if event_kind is not null then
    insert into kalmex_private.action_events(user_id,conversation_id,author_id,personal,kind,fact_id)
    values(f.user_id,f.source_thread_id,coalesce(f.person_id,kalmex_private.signed_in_person(),f.stated_by),
           f.scope='personal',event_kind,case when tg_op <> 'DELETE' then f.id end);
  end if;
  return null;
end $$;

CREATE FUNCTION kalmex_private.fact_authority(p_role text, p_pasted boolean) RETURNS smallint
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $$
  select (case when p_pasted then 1 when p_role = 'owner' then 4 when p_role = 'admin' then 3 else 2 end)::smallint
$$;

CREATE FUNCTION kalmex_private.fact_forget_open(p_user uuid, p_fact uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select exists (
    select 1 from kalmex_private.forgets g
    where g.user_id = p_user and g.state in ('begun', 'scanned') and p_fact = any(g.facts)
      and g.begun_at > clock_timestamp() - interval '10 minutes'
  )
$$;

CREATE FUNCTION kalmex_private.fact_hidden_sources(p_turns boolean) RETURNS TABLE(workspace_id uuid, source_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  with trash as materialized (
    select t.user_id, t.chat_id from public.kalmex_chat_trash t
    where (select kalmex_private.trusted_caller())
       or t.user_id in (select kalmex_private.my_workspaces())
  )
  select h.user_id, h.chat_id from trash h where not p_turns
  union all
  select h.user_id, t.id from trash h
    join public.kalmex_chat_turns t on t.conversation_id = h.chat_id
    where p_turns
$$;

CREATE FUNCTION kalmex_private.fact_may_change(p_user uuid, p_person uuid, p_fact uuid) RETURNS boolean
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  f public.kalmex_stated_facts%rowtype;
  v_role text := kalmex_private.fact_member_role(p_user, p_person);
begin
  select * into f from public.kalmex_stated_facts x where x.id = p_fact and x.user_id = p_user;
  if f.id is null or v_role is null then
    return false;
  end if;
  if f.scope = 'personal' then
    return f.person_id = p_person;
  end if;
  if v_role in ('owner', 'admin') then
    return true;
  end if;
  return not exists (select 1 from public.kalmex_stated_facts x
                     where x.user_id = p_user and x.scope = 'business' and x.subject = f.subject
                       and x.stated_by is distinct from p_person);
end $$;

CREATE FUNCTION kalmex_private.fact_member_role(p_user uuid, p_person uuid) RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select m.role from public.workspace_members m where m.workspace_id = p_user and m.user_id = p_person
$$;

CREATE FUNCTION kalmex_private.fact_numbers(p_texts text[]) RETURNS text[]
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $$
  select coalesce(array_agg(distinct m[1]), '{}'::text[])
  from unnest(coalesce(p_texts, '{}'::text[])) t, regexp_matches(coalesce(t, ''), '([0-9][0-9,.:-]*[0-9])', 'g') m
  where char_length(regexp_replace(m[1], '[^0-9]', '', 'g')) >= 3
$$;

CREATE FUNCTION kalmex_private.fact_owner_only(p_category text) RETURNS boolean
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $$
  select coalesce(p_category, '') in ('price', 'discount', 'payment_terms', 'hours', 'policy')
$$;

CREATE FUNCTION kalmex_private.fact_person_name(p_person uuid) RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select left(coalesce(nullif(btrim(u.raw_user_meta_data ->> 'full_name'), ''),
                       nullif(btrim(u.raw_user_meta_data ->> 'name'), ''),
                       split_part(coalesce(u.email, ''), '@', 1)), 200)
  from auth.users u where u.id = p_person
$$;

CREATE TABLE public.kalmex_stated_facts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    scope text NOT NULL,
    person_id uuid,
    shared boolean DEFAULT false NOT NULL,
    subject text NOT NULL,
    label text NOT NULL,
    value text NOT NULL,
    category text DEFAULT 'other'::text NOT NULL,
    valid_from date,
    valid_until date,
    status text DEFAULT 'active'::text NOT NULL,
    unconfirmed_reason text,
    authority smallint NOT NULL,
    source_kind text NOT NULL,
    source_thread_id uuid,
    source_turn_id uuid,
    source_quote text NOT NULL,
    stated_at timestamp with time zone NOT NULL,
    stated_by uuid,
    stated_by_name text DEFAULT ''::text NOT NULL,
    stated_by_role text NOT NULL,
    replaces_id uuid,
    replaced_by_id uuid,
    replaced_at timestamp with time zone,
    confirmed_by uuid,
    confirmed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    forgotten_at timestamp with time zone,
    forgotten_by uuid,
    forgotten_reason text,
    rule_kind kalmex_private.answer_kind,
    CONSTRAINT forgotten_actor CHECK ((((status = 'forgotten'::text) = (forgotten_at IS NOT NULL)) AND ((status = 'forgotten'::text) = (forgotten_by IS NOT NULL)))),
    CONSTRAINT kalmex_stated_facts_authority_check CHECK (((authority >= 1) AND (authority <= 4))),
    CONSTRAINT kalmex_stated_facts_category_check CHECK ((category ~ '^[a-z_]{1,32}$'::text)),
    CONSTRAINT kalmex_stated_facts_check CHECK (((scope = 'personal'::text) = (person_id IS NOT NULL))),
    CONSTRAINT kalmex_stated_facts_check1 CHECK (((scope = 'personal'::text) OR (NOT shared))),
    CONSTRAINT kalmex_stated_facts_check2 CHECK (((valid_until IS NULL) OR (valid_from IS NULL) OR (valid_until >= valid_from))),
    CONSTRAINT kalmex_stated_facts_check3 CHECK (((status = 'unconfirmed'::text) = (unconfirmed_reason IS NOT NULL))),
    CONSTRAINT kalmex_stated_facts_label_check CHECK (((char_length(btrim(label)) >= 1) AND (char_length(btrim(label)) <= 200))),
    CONSTRAINT kalmex_stated_facts_scope_check CHECK ((scope = ANY (ARRAY['business'::text, 'personal'::text]))),
    CONSTRAINT kalmex_stated_facts_source_kind_check CHECK ((source_kind = ANY (ARRAY['chat'::text, 'pasted'::text, 'reported'::text, 'screen'::text]))),
    CONSTRAINT kalmex_stated_facts_source_quote_check CHECK (((char_length(source_quote) >= 1) AND (char_length(source_quote) <= 4000))),
    CONSTRAINT kalmex_stated_facts_stated_by_name_check CHECK ((char_length(stated_by_name) <= 200)),
    CONSTRAINT kalmex_stated_facts_stated_by_role_check CHECK ((stated_by_role = ANY (ARRAY['owner'::text, 'admin'::text, 'member'::text]))),
    CONSTRAINT kalmex_stated_facts_status_check CHECK ((status = ANY (ARRAY['active'::text, 'replaced'::text, 'unconfirmed'::text, 'undone'::text, 'forgotten'::text]))),
    CONSTRAINT kalmex_stated_facts_subject_check CHECK ((subject ~ '^[a-z0-9][a-z0-9_.:-]{0,119}$'::text)),
    CONSTRAINT kalmex_stated_facts_unconfirmed_reason_check CHECK ((unconfirmed_reason = ANY (ARRAY['lower_source'::text, 'outranked'::text, 'owner_only'::text, 'pasted'::text, 'reported'::text]))),
    CONSTRAINT kalmex_stated_facts_value_check CHECK (((char_length(btrim(value)) >= 1) AND (char_length(btrim(value)) <= 2000)))
);

COMMENT ON TABLE public.kalmex_stated_facts IS 'The facts people stated to Kalmex, each with its source (the words, the message, when, who). status active: in force within its dates; replaced: an earlier value (history, never given to an answer); unconfirmed: pasted text, a lower source that conflicts, a member''s statement the owner must confirm, or another person''s detail told second-hand, never used as a value. Only the fact functions write.';

COMMENT ON COLUMN public.kalmex_stated_facts.user_id IS 'The business this row belongs to (the workspace id).';

COMMENT ON COLUMN public.kalmex_stated_facts.shared IS 'A personal fact its person addressed to the business: its owners and admins read it too (never other members).';

COMMENT ON COLUMN public.kalmex_stated_facts.status IS 'active: in force within its dates; replaced: an earlier value (history); unconfirmed: waits for the owner or an admin; undone: the person who saved it took it back right away (history, never in force).';

COMMENT ON COLUMN public.kalmex_stated_facts.authority IS '4 owner, 3 admin, 2 member, 1 pasted, quoted or forwarded text, or a personal detail of another person (reported). A lower authority never replaces a higher one; authority 1 is never in force before the owner or an admin confirms it.';

COMMENT ON COLUMN public.kalmex_stated_facts.source_quote IS 'The exact words of the source message that state this fact (shown as its origin).';

CREATE FUNCTION kalmex_private.fact_quiet(x public.kalmex_stated_facts) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select x.id is not null and (x.status = 'forgotten' or kalmex_private.fact_forget_open(x.user_id, x.id)
    or (x.status in ('replaced', 'undone') and exists (
      select 1 from public.kalmex_stated_facts g
      where g.user_id = x.user_id and g.status = 'forgotten' and g.scope = x.scope and g.subject = x.subject
        and g.person_id is not distinct from x.person_id and g.stated_at >= x.stated_at)))
$$;

CREATE FUNCTION kalmex_private.fact_redact(p_text text, p_terms text[]) RETURNS text
    LANGUAGE plpgsql IMMUTABLE
    SET search_path TO ''
    AS $$
declare
  v_out text := p_text;
  v_term text;
  v_pattern text;
begin
  if v_out is null or p_terms is null then
    return v_out;
  end if;
  foreach v_term in array p_terms loop
    v_pattern := kalmex_private.fact_term_pattern(v_term);
    if v_pattern is not null then
      v_out := regexp_replace(v_out, v_pattern, '\1[forgotten]', 'gi');
    end if;
  end loop;
  return v_out;
end $$;

CREATE FUNCTION kalmex_private.fact_seen_by(p_user uuid, p_person uuid, p_fact public.kalmex_stated_facts) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select p_person is not null and p_fact.user_id = p_user
     and kalmex_private.fact_member_role(p_user, p_person) is not null
     and ((coalesce(p_fact.unconfirmed_reason,p_fact.forgotten_reason) = 'reported'
           and (p_fact.stated_by = p_person or kalmex_private.fact_member_role(p_user, p_person) in ('owner', 'admin')))
          or (coalesce(p_fact.unconfirmed_reason,p_fact.forgotten_reason) is distinct from 'reported'
              and (p_fact.scope = 'business' or p_fact.person_id = p_person
                   or (p_fact.shared and kalmex_private.fact_member_role(p_user, p_person) in ('owner', 'admin')
                       and kalmex_private.fact_member_role(p_user, p_fact.person_id) is not null))))
$$;

CREATE FUNCTION kalmex_private.fact_term_pattern(p_term text) RETURNS text
    LANGUAGE plpgsql IMMUTABLE
    SET search_path TO ''
    AS $_$
declare
  -- a word character: letters and digits (any script the database knows), and the Hebrew letters
  v_word text := '[[:alnum:]_' || chr(1488) || '-' || chr(1514) || ']';
  -- the Hebrew prefix letters: vav, he, bet, lamed, mem, shin, kaf
  v_prefix text := '[' || chr(1493) || chr(1492) || chr(1489) || chr(1500) || chr(1502) || chr(1513) || chr(1499) || ']';
  v_term text := btrim(coalesce(p_term, ''));
  v_digits text := regexp_replace(coalesce(p_term, ''), '[^0-9]', '', 'g');
  v_body text;
begin
  if char_length(v_term) < 2 then
    return null;
  end if;
  if char_length(v_digits) >= 7 and v_term ~ '^[0-9 ().+-]+$' then
    v_body := regexp_replace(v_digits, '([0-9])(?=[0-9])', '\1[-. ]?', 'g');
  else
    v_body := regexp_replace(v_term, '([\\.^$|?*+()\[\]{}-])', '\\\1', 'g');
    v_body := regexp_replace(v_body, '\s+', '\\s+', 'g');
  end if;
  return '(?<!' || v_word || ')(?<![0-9][.,])(' || v_prefix || '{0,2})(?:' || v_body || ')(?!' || v_word
         || ')(?![.,][0-9])';
end $_$;

CREATE FUNCTION kalmex_private.fact_trail_add(p_user uuid, p_reader uuid, p_kind text, p_person uuid, p_facts uuid[]) RETURNS uuid[]
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_ids uuid[];
begin
  if coalesce(cardinality(p_facts), 0) > 5000 then
    raise exception 'fact_trail: at most 5000 facts in one read' using errcode = '22023';
  end if;
  perform pg_advisory_xact_lock_shared(hashtextextended('stated_facts:' || p_user::text, 0));
  v_ids := array(select f.id from public.kalmex_stated_facts f
                 where f.user_id = p_user and f.id = any(p_facts)
                   and kalmex_private.fact_seen_by(p_user, p_person, f)
                 order by f.id);
  insert into kalmex_private.fact_trail(user_id, fact_id, reader_id, reader, read_by)
  select p_user, i, p_reader, p_kind, p_person from unnest(v_ids) i
  on conflict (fact_id, reader, reader_id) do nothing;
  return v_ids;
end $$;

CREATE FUNCTION kalmex_private.fact_trash_hidden(p_user uuid, p_thread uuid, p_turn uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select exists (
    select 1 from public.kalmex_chat_trash t
    where t.user_id = p_user and t.chat_id in (
      p_thread,
      (select ct.conversation_id from public.kalmex_chat_turns ct where ct.id = p_turn)
    )
  )
$$;

CREATE FUNCTION kalmex_private.fact_write(p_user uuid, p_person uuid, p_role text, p_name text, p_fact jsonb, p_kind text, p_thread uuid, p_turn uuid, p_said_at timestamp with time zone) RETURNS TABLE(fact_id uuid, fact_status text)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_scope text := p_fact ->> 'scope';
  v_category text := coalesce(nullif(p_fact ->> 'category', ''), 'other');
  -- a personal detail (a birthday, a diet, a preference) of the business is always somebody else's: one's own is
  -- scope personal. Told by someone else, it is second-hand (reported), whatever the source given
  v_source text := case when v_scope = 'business' and v_category in ('personal', 'preference') then 'reported'
                        when p_fact ->> 'source' in ('pasted', 'reported') then p_fact ->> 'source'
                        else 'direct' end;
  v_person uuid := case when v_scope = 'personal' then p_person end;
  v_pasted boolean;
  v_auth smallint;
  v_from date := nullif(p_fact ->> 'valid_from', '')::date;
  v_until date := nullif(p_fact ->> 'valid_until', '')::date;
  v_subject text := p_fact ->> 'subject';
  -- the day the statement was made, in the business's own time zone
  v_said date := kalmex_private.local_day(p_said_at, kalmex_private.workspace_zone(p_user));
  v_target public.kalmex_stated_facts%rowtype;
  v_status text := 'active';
  v_reason text;
  v_id uuid;
begin
  if v_scope not in ('business', 'personal') then
    raise exception 'fact_scope: business or personal' using errcode = '22023';
  end if;
  if v_scope = 'personal' then
    v_source := 'direct';                 -- a person's own detail is theirs to state, pasted or not
  end if;
  v_pasted := v_source in ('pasted', 'reported');
  v_auth := kalmex_private.fact_authority(p_role, v_pasted);
  -- the fact it replaces: named (the same scope and person only), else the one in force for the same thing and dates
  if nullif(p_fact ->> 'replaces', '') is not null then
    select * into v_target from public.kalmex_stated_facts x
    where x.id = (p_fact ->> 'replaces')::uuid and x.user_id = p_user and x.status = 'active'
      and x.scope = v_scope and x.person_id is not distinct from v_person
    for update;
    if v_target.id is null then
      -- only a fact in force of the same scope and person, in this business: anything else is answered as an id that
      -- exists nowhere (another business's fact, another person's, an earlier value)
      raise exception 'fact_replaces: not found in this business' using errcode = 'P0002';
    end if;
  end if;
  if v_target.id is null then
    select * into v_target from public.kalmex_stated_facts x
    where x.user_id = p_user and x.status = 'active' and x.scope = v_scope
      and x.person_id is not distinct from v_person and x.subject = v_subject
      and x.valid_from is not distinct from v_from and x.valid_until is not distinct from v_until
    for update;
  end if;
  -- the same thing said anew, in force now and without an end (no date, or a start on the day it is said or
  -- before): it replaces the value in force of that thing that has no end either and has already started, whatever
  -- start date either carries. "As of today he is a mechanic" ends "apprentice"; it never stands beside it.
  if v_target.id is null and v_until is null and coalesce(v_from, v_said) <= v_said then
    select * into v_target from public.kalmex_stated_facts x
    where x.user_id = p_user and x.status = 'active' and x.scope = v_scope
      and x.person_id is not distinct from v_person and x.subject = v_subject
      and x.valid_until is null and (x.valid_from is null or x.valid_from <= v_said)
    order by x.valid_from desc nulls last, x.stated_at desc
    limit 1
    for update;
  end if;
  -- a change for a bounded time (an exception, a promotion) never ends the regular value, and a change from a
  -- later date does not end it early: both stay listed, each with its dates
  if v_target.id is not null and v_target.valid_until is null
     and (v_until is not null or (v_from is not null and v_from > v_said and v_target.valid_from is null)) then
    v_target := null;
  end if;
  if v_scope = 'business' then
    if v_pasted then
      -- what a person did not state directly never comes into force on its own, even when nothing conflicts:
      -- it waits for the owner or an admin to confirm it
      v_status := 'unconfirmed';
      v_reason := case when v_target.id is not null and v_auth < v_target.authority and v_source = 'pasted'
                       then 'lower_source' else v_source end;
    elsif p_role = 'member' and kalmex_private.fact_owner_only(v_category) then
      v_status := 'unconfirmed'; v_reason := 'owner_only';
    elsif v_target.id is not null and v_auth < v_target.authority then
      v_status := 'unconfirmed'; v_reason := 'outranked';
    end if;
  end if;
  if v_status = 'active' and v_target.id is not null and v_target.stated_at > p_said_at then
    -- an older statement written late: it becomes history, the newer value stays in force
    v_status := 'replaced';
  end if;
  if v_status = 'active' then
    -- the value in force for the same thing ends (the named one, and one under the same subject and dates)
    update public.kalmex_stated_facts x set status = 'replaced', replaced_at = now()
    where x.user_id = p_user and x.status = 'active' and x.scope = v_scope
      and x.person_id is not distinct from v_person
      and (x.id = v_target.id
           or (x.subject = v_subject and x.valid_from is not distinct from v_from
               and x.valid_until is not distinct from v_until));
  end if;
  insert into public.kalmex_stated_facts (user_id, scope, person_id, shared, subject, label, value, category,
      valid_from, valid_until, status, unconfirmed_reason, authority, source_kind, source_thread_id, source_turn_id,
      source_quote, stated_at, stated_by, stated_by_name, stated_by_role, replaces_id)
  values (p_user, v_scope, v_person, v_scope = 'personal' and coalesce((p_fact ->> 'shared')::boolean, false),
      v_subject, left(btrim(p_fact ->> 'label'), 200), left(btrim(p_fact ->> 'value'), 2000), v_category,
      v_from, v_until, v_status, v_reason, v_auth, case when v_pasted then v_source else p_kind end, p_thread, p_turn,
      left(coalesce(nullif(btrim(p_fact ->> 'quote'), ''), btrim(p_fact ->> 'value')), 4000), p_said_at,
      p_person, coalesce(p_name, ''), p_role, case when v_status = 'active' then v_target.id end)
  returning id into v_id;
  if v_status = 'active' and v_target.id is not null then
    update public.kalmex_stated_facts x set replaced_by_id = v_id where x.id = v_target.id;
  elsif v_status = 'replaced' and v_target.id is not null then
    update public.kalmex_stated_facts x set replaced_by_id = v_target.id, replaced_at = now() where x.id = v_id;
  end if;
  return query select v_id, v_status;
end $$;

CREATE FUNCTION kalmex_private.facts_leave_with_their_words() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  g record;
  v_near text[];
  v_chats text[];
begin
  for g in select x.user_id, array_agg(x.id) as ids, case when bool_or(x.scope = 'business') then null else min(x.person_id::text) end as person,
      array_agg(x.value) || array_remove(array_agg(nullif(x.source_quote, '[forgotten]')), null) as said
    from gone x
    where exists (select 1 from kalmex_private.forgets f where f.user_id = x.user_id and f.kind = 'erase'
                    and f.state in ('begun', 'scanned') and x.id = any(f.facts))
    group by x.user_id
  loop
    select coalesce(array_agg(distinct h.reader_id::text), '{}'), coalesce(array_agg(distinct h.conversation_id::text), '{}')
      into v_near, v_chats
      from kalmex_private.model_hidden h join kalmex_private.forgets f on f.id = h.forget_id and f.user_id = h.user_id
      where h.user_id = g.user_id and f.facts && g.ids and h.rule <> 'R5';
    -- and the chats that say it without having used the fact: a personal fact's own person's, a business fact's all
    v_chats := v_chats || array(
      select distinct t.conversation_id::text from public.kalmex_chat_turns t
      where t.user_id = g.user_id and (g.person is null or t.author_id::text = g.person) and not t.conversation_id::text = any(v_chats)
        and exists (select 1 from unnest(g.said) w where kalmex_private.words_stand_alone(w)
                      and strpos(lower(t.message || ' ' || t.reply), lower(btrim(w))) > 0));
    perform kalmex_private.remove_words(g.user_id, v_near, v_chats, g.said);
  end loop;
  return null;
end $$;

CREATE FUNCTION kalmex_private.flag_on(p_key text, p_workspace uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select p_workspace is not null and exists (
    select from public.kalmex_feature_flags f where f.key = p_key and f.enabled and f.everyone)
$$;

CREATE FUNCTION kalmex_private.forget_begin(p_user uuid, p_person uuid, p_roots uuid[]) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_facts uuid[];
  f kalmex_private.forgets;
begin
  perform pg_advisory_xact_lock(hashtextextended('stated_facts:' || p_user::text, 0));
  v_facts := kalmex_private.forget_fact_ids(p_user, p_person, p_roots);
  perform kalmex_private.require_fact_erase(p_user, p_person, v_facts);
  insert into kalmex_private.forgets(user_id, person_id, roots, facts, first_stated_at, r5_request_ids)
  select p_user, p_person, p_roots, v_facts,
    (select min(x.stated_at) from public.kalmex_stated_facts x
     where x.id = any(v_facts) and x.user_id = p_user),
    array(
      select q.id from public.kalmex_requests q
      where q.user_id = p_user and q.state = 'received'
        and q.conversation_id in (select kalmex_private.chats_readable_by(p_user, p_person))
        and exists (select 1 from public.kalmex_stated_facts x
                    where x.user_id = p_user and x.id = any(v_facts)
                      and kalmex_private.fact_seen_by(p_user, q.author_id, x))
    )
  returning * into f;
  perform kalmex_private.forget_provenance(f, true);
  return f.id;
end $$;

CREATE FUNCTION kalmex_private.forget_fact_ids(p_user uuid, p_person uuid, p_roots uuid[]) RETURNS uuid[]
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_facts uuid[];
begin
  if coalesce(cardinality(p_roots), 0) = 0 then
    raise exception 'fact_not_found: no facts named' using errcode = 'P0002';
  end if;
  if exists (select 1 from unnest(p_roots) i
             where not exists (select 1 from public.kalmex_stated_facts f where f.user_id = p_user and f.id = i)) then
    raise exception 'fact_not_found: the fact is gone' using errcode = 'P0002';
  end if;
  if exists (select 1 from unnest(p_roots) i where not kalmex_private.fact_may_change(p_user, p_person, i)) then
    raise exception 'fact_forget_role: cannot forget this fact' using errcode = '42501';
  end if;
  -- Restore can make a newer statement point back to the older one it displaced.
  -- Walk only toward earlier statements for a forgotten root, even after that reversal.
  with recursive linked(id, rep, repby, scope, person_id, subject, stated_at, backwards) as (
    select f.id, f.replaces_id, f.replaced_by_id, f.scope, f.person_id, f.subject, f.stated_at, f.status='forgotten'
    from public.kalmex_stated_facts f where f.user_id = p_user and f.id = any(p_roots)
    union
    select f.id, f.replaces_id, f.replaced_by_id, f.scope, f.person_id, f.subject, f.stated_at, l.backwards
    from public.kalmex_stated_facts f join linked l
      on f.scope = l.scope and f.person_id is not distinct from l.person_id
      and case when l.backwards then f.status='replaced' and f.replaced_by_id=l.id and f.stated_at<=l.stated_at
               else (f.id = l.rep or f.id = l.repby or f.replaces_id = l.id or f.replaced_by_id = l.id or f.subject = l.subject) end
    where f.user_id = p_user
  )
  select array_agg(distinct id order by id) into v_facts from linked;
  if exists (select 1 from public.kalmex_stated_facts f where f.id = any(v_facts)
      and (not kalmex_private.fact_may_change(p_user, p_person, f.id)
           or (f.scope = 'business' and f.stated_by is distinct from p_person
               and kalmex_private.fact_member_role(p_user, p_person) = 'member'))) then
    raise exception 'fact_forget_role: cannot forget a linked value' using errcode = '42501';
  end if;
  return v_facts;
end $$;

CREATE FUNCTION kalmex_private.forget_finish(p_user uuid, p_person uuid, p_forget uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  f kalmex_private.forgets;
  v_sources uuid[];
  v_chats uuid[];
  v_related uuid[];
  v_reqs uuid[];
  v_locked uuid[];
  v_old_turns uuid[];
  v_questions uuid[];
  v_asked uuid[];
  v_asked_turns uuid[];
  v_chat uuid;
  v_got boolean;
  v_deadline timestamptz;
  v_deleted integer;
begin
  perform pg_advisory_xact_lock(hashtextextended('stated_facts:' || p_user::text, 0));
  select * into f from kalmex_private.forgets x
    where x.id = p_forget and x.user_id = p_user and x.person_id = p_person;
  if not found or f.kind <> 'erase' or f.state = 'done' then
    raise exception 'fact_forget: forget unavailable' using errcode = '42501';
  end if;
  -- Return a refusal so the expired state commits. A raised exception would roll it back.
  if f.state = 'expired' or f.r5_request_ids is null
     or clock_timestamp() > f.begun_at + interval '10 minutes' then
    update kalmex_private.forgets set state = 'expired' where id = f.id and state <> 'expired';
    return jsonb_build_object('forgotten', 0, 'refused', 1, 'places', '{}'::jsonb,
      'code', 'forget_expired', 'detail', 'This forget expired. Start the forget again.');
  end if;
  if kalmex_private.forget_fact_ids(p_user, p_person, f.roots) is distinct from f.facts then
    raise exception 'fact_forget: facts changed, begin again' using errcode = '40001';
  end if;
  perform kalmex_private.require_fact_erase(p_user, p_person, f.facts);
  perform kalmex_private.forget_provenance(f, false);
  v_sources := array(select distinct x.source_turn_id from public.kalmex_stated_facts x
    where x.user_id = p_user and x.id = any(f.facts) and x.stated_by = p_person and x.source_turn_id is not null);

  -- Erase also removes words in related messages. Lock that whole set in the
  -- same order as remove_words before taking any individual source lock.
  -- Otherwise a receipt holding an earlier request can wait on this source
  -- while the erase waits for that earlier request.
  with facts as (
    select case when bool_or(x.scope = 'business') then null else min(x.person_id::text) end as person,
           array_agg(x.value) || array_remove(array_agg(nullif(x.source_quote, '[forgotten]')), null) as said
    from public.kalmex_stated_facts x where x.user_id = p_user and x.id = any(f.facts)
  )
  select array(
    select h.conversation_id from kalmex_private.model_hidden h
    join kalmex_private.forgets g on g.id = h.forget_id and g.user_id = h.user_id
    where h.user_id = p_user and g.facts && f.facts and h.rule <> 'R5'
    union
    select t.conversation_id from public.kalmex_chat_turns t cross join facts x
    where t.user_id = p_user and (x.person is null or t.author_id::text = x.person)
      and exists (select 1 from unnest(x.said) w where kalmex_private.words_stand_alone(w)
                  and strpos(lower(t.message || ' ' || t.reply), lower(btrim(w))) > 0)
  ) into v_chats;
  -- the messages whose answer asked to forget one of these facts: they may spell it out themselves
  select array_agg(a.request_id) into v_questions
    from kalmex_private.model_hidden h join public.kalmex_request_answers a
      on a.user_id = h.user_id and a.request_id = h.reader_id
    where cardinality(f.roots) > 0 and h.forget_id = f.id and h.user_id = p_user
      and jsonb_path_query_array(a.notes, '$[*].forget_confirm[*].ids[*]') ?| f.facts::text[];

  -- The rule's order: the messages of those chats, then the turns. The chats' own locks come last.
  select array_agg(x.id) into v_related from (
    select q.id from public.kalmex_requests q
    where q.user_id = p_user and (q.conversation_id = any(v_chats) or q.id = any(v_sources) or q.id = any(v_questions))
    order by q.id for no key update of q) x;
  perform 1 from public.kalmex_chat_turns t
    where t.user_id = p_user and t.id = any(v_related)
    order by t.id for no key update of t;
  perform 1 from public.kalmex_chat_turns t
    where t.user_id = p_user and t.conversation_id = any(v_chats)
      and not exists (select 1 from public.kalmex_requests q where q.id = t.id)
    order by t.id for no key update of t;

  -- Only the person's own source messages may be marked as removed.
  select array_agg(x.id) into v_reqs from (
    select q.id from public.kalmex_requests q
    where q.user_id = p_user and q.author_id = p_person and q.id = any(v_sources)
    order by q.id for no key update of q) x;
  select array_agg(x.id) into v_locked from (
    select t.id from public.kalmex_chat_turns t
    where t.user_id = p_user and t.author_id = p_person and t.id = any(v_reqs)
    order by t.id for no key update of t) x;
  select array_agg(x.id) into v_old_turns from (
    select t.id from public.kalmex_chat_turns t
    where t.user_id = p_user and t.author_id = p_person and t.id = any(v_sources)
      and not exists (select 1 from public.kalmex_requests q where q.id = t.id)
    order by t.id for no key update of t) x;

  insert into kalmex_private.forget_removals(request_id, user_id, forget_id)
  select q.id, p_user, f.id from public.kalmex_requests q
  where q.user_id = p_user and q.author_id = p_person and q.id = any(v_reqs) and q.removed_at is null;

  update public.kalmex_requests q set message = '-', removed_at = clock_timestamp()
  where q.user_id = p_user and exists (select 1 from kalmex_private.forget_removals m
                                      where m.request_id = q.id and m.forget_id = f.id);

  -- An existing automatic title has no source id. Its first message is the only safe fallback.
  update public.kalmex_chat_directory d set title = 'New chat', title_source_turn_id = null
  from public.kalmex_chat_turns t
  where (t.id = any(v_locked) or t.id = any(v_old_turns)) and t.user_id = p_user and d.user_id = p_user and d.id = t.conversation_id
    and not d.title_custom and d.title = left(regexp_replace(t.message, '[[:space:]]+', ' ', 'g'), 90)
    and (d.title_source_turn_id = t.id or (d.title_source_turn_id is null and t.id = (
      select first_turn.id from public.kalmex_chat_turns first_turn
      where first_turn.user_id = p_user and first_turn.conversation_id = d.id
      order by first_turn.created_at, first_turn.id limit 1)));

  update public.kalmex_chat_turns t set message = '-'
  where t.id = any(v_locked) and t.user_id = p_user and t.message <> '-';
  update public.kalmex_chat_turns t set message = '-'
  where t.id = any(v_old_turns) and t.user_id = p_user and t.message <> '-'
    and not exists (select 1 from public.kalmex_requests q where q.id = t.id);

  perform kalmex_private.mark_fact_turns(f,clock_timestamp(),null);
  delete from public.kalmex_stated_facts x where x.user_id = p_user and x.id = any(f.facts);
  get diagnostics v_deleted = row_count;
  update kalmex_private.forgets set state = 'done' where id = f.id;

  if v_questions is not null then
    select array_agg(x.id) into v_asked from (
      select q.id from public.kalmex_requests q where q.user_id = p_user and q.id = any(v_questions)
      order by q.id for no key update of q) x;
    select array_agg(x.id) into v_asked_turns from (
      select t.id from public.kalmex_chat_turns t where t.user_id = p_user and t.id = any(v_asked)
      order by t.id for no key update of t) x;
    insert into kalmex_private.forget_removals(request_id, user_id, forget_id)
      select q.id, q.user_id, f.id from public.kalmex_requests q
      where q.user_id = p_user and q.id = any(v_asked) and q.author_id = p_person and q.removed_at is null
      on conflict do nothing;
    update public.kalmex_requests q set message = '-', removed_at = clock_timestamp()
      where q.user_id = p_user and q.id = any(v_asked) and q.author_id = p_person and q.removed_at is null;
    update public.kalmex_chat_turns t set message = '-'
      where t.id = any(v_asked_turns) and t.user_id = p_user and t.author_id = p_person;
    update public.kalmex_request_answers a set text = 'A saved fact was forgotten', notes = '[{"forgotten":true}]',
      links = '[]', form = null, cannot = null, option = ''
      where a.user_id = p_user and a.request_id = any(v_asked);
    update public.kalmex_chat_turns t set reply = 'A saved fact was forgotten'
      where t.id = any(v_asked_turns) and t.user_id = p_user;
  end if;
  -- A single source quote can contain two different facts. Keep the
  -- surviving structured value without redisplaying the shared sentence.
  if cardinality(f.roots) > 0 then
    update public.kalmex_stated_facts s set source_quote = '[forgotten]'
      from kalmex_private.model_hidden h where h.forget_id = f.id and h.rule = 'R1'
        and s.user_id = h.user_id and s.source_turn_id = h.reader_id;
    update public.kalmex_chat_directory d set title = 'New chat', title_source_turn_id = null
      from kalmex_private.model_hidden h where h.forget_id = f.id and d.user_id = h.user_id
        and d.id = h.conversation_id and d.title_source_turn_id = h.reader_id and not d.title_custom
        and h.rule in ('R1', 'R2');
  end if;

  -- The events of a chat are written under its own lock, and no row is waited for any more.
  v_deadline := clock_timestamp() + interval '5 seconds';
  for v_chat in select distinct h.conversation_id from kalmex_private.model_hidden h where h.forget_id = f.id
    order by h.conversation_id
  loop
    v_got := pg_try_advisory_xact_lock(hashtextextended(v_chat::text, 0));
    while not v_got loop
      if clock_timestamp() >= v_deadline then
        raise exception 'fact_forget: a chat is busy, try again' using errcode = '40001';
      end if;
      perform pg_sleep(0.005);
      v_got := pg_try_advisory_xact_lock(hashtextextended(v_chat::text, 0));
    end loop;
    update public.kalmex_request_events e set data = jsonb_set(e.data, '{message}', 'null')
      from kalmex_private.forget_removals r where r.forget_id = f.id and r.request_id = any(v_questions)
        and e.user_id = p_user and e.conversation_id = v_chat and e.request_id = r.request_id and e.type = 'request.received';
    update public.kalmex_request_events e set data = kalmex_private.question_receipt(e.data)
      where e.user_id = p_user and e.conversation_id = v_chat and e.request_id = any(v_questions)
        and e.type = 'answer.committed' and e.data -> 'notes' @? '$[*].forget_confirm';
    if exists (
      select 1 from kalmex_private.model_hidden h
      where h.forget_id = f.id and h.conversation_id = v_chat and not exists (
        select 1 from kalmex_private.model_hidden prior
        join kalmex_private.forgets done on done.id = prior.forget_id and done.user_id = prior.user_id
        where prior.user_id = h.user_id and prior.reader_id = h.reader_id and prior.reader = h.reader
          and prior.forget_id <> f.id and done.state = 'done' and done.kind <> 'forget')) then
      perform kalmex_private.memory_hidden_note(p_user, v_chat);
    end if;
  end loop;
  return jsonb_build_object('forgotten', v_deleted, 'refused', 0, 'places', '{}'::jsonb);
end $_$;

CREATE TABLE kalmex_private.forgets (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    person_id uuid NOT NULL,
    roots uuid[] NOT NULL,
    facts uuid[] NOT NULL,
    first_stated_at timestamp with time zone NOT NULL,
    begun_at timestamp with time zone DEFAULT clock_timestamp() NOT NULL,
    state text DEFAULT 'begun'::text NOT NULL,
    r5_request_ids uuid[],
    kind text DEFAULT 'erase'::text NOT NULL,
    CONSTRAINT forgets_kind_check CHECK ((kind = ANY (ARRAY['replace'::text, 'forget'::text, 'erase'::text]))),
    CONSTRAINT forgets_state_check CHECK ((state = ANY (ARRAY['begun'::text, 'scanned'::text, 'done'::text, 'expired'::text, 'restored'::text])))
);

CREATE FUNCTION kalmex_private.forget_provenance(f kalmex_private.forgets, p_source boolean) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  with readers as (
    select x.source_turn_id as id, 'R1' as rule from public.kalmex_stated_facts x
    where p_source and x.user_id = f.user_id and x.id = any(f.facts) and x.source_turn_id is not null
    union
    select t.reader_id, 'R2' from kalmex_private.fact_trail t
    where t.user_id = f.user_id and t.fact_id = any(f.facts)
  ), hidden as (
    select q.conversation_id, q.id, 'request' as reader, r.rule
    from readers r join public.kalmex_requests q on q.id = r.id and q.user_id = f.user_id
    union
    select t.conversation_id, t.id, 'turn', r.rule
    from readers r join public.kalmex_chat_turns t on t.id = r.id and t.user_id = f.user_id
    where not exists (select 1 from public.kalmex_requests q where q.id = t.id)
    union
    select q.conversation_id, q.id, 'request', 'R5'
    from public.kalmex_requests q
    where not p_source and q.user_id = f.user_id and q.id = any(f.r5_request_ids)
      and q.conversation_id in (select kalmex_private.chats_readable_by(f.user_id, f.person_id))
  )
  insert into kalmex_private.model_hidden(forget_id, user_id, conversation_id, reader_id, reader, rule)
  select f.id, f.user_id, h.conversation_id, h.id, h.reader, h.rule from hidden h
  on conflict do nothing;
end $$;

CREATE FUNCTION kalmex_private.forgotten_answer_reads() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  delete from public.kalmex_request_reads r where r.request_id = new.request_id and r.user_id = new.user_id
    and r.part = 'answer';
  return null;
end $$;

CREATE FUNCTION kalmex_private.freeze_kalmex_usage_admission_v2() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO ''
    AS $$
declare
  trusted boolean := current_user = pg_get_userbyid((select relowner from pg_class where oid = tg_relid));
begin
  if (new.id, new.user_id, new.period, new.provider, new.feature, new.specialist, new.build, new.optional,
      new.attempt, new.reserved_at) is distinct from
     (old.id, old.user_id, old.period, old.provider, old.feature, old.specialist, old.build, old.optional,
      old.attempt, old.reserved_at)
     or ((new.estimate_usd, new.input_estimate_usd) is distinct from (old.estimate_usd, old.input_estimate_usd)
         and not (trusted and old.status = 'reserved' and new.status = 'reserved'
                  and old.feature = 'conversation' and old.specialist = 'conversation'
                  and new.estimate_usd > old.estimate_usd and new.input_estimate_usd = new.estimate_usd)) then
    raise exception 'a usage admission cannot be changed' using errcode = '42501';
  end if;
  if old.status = 'settled' and new is distinct from old
     and not (trusted and old.basis = 'estimated' and new.status = 'settled' and new.basis = 'measured'
              and (old.request_ref = '' or old.request_ref = new.request_ref)
              and new.receipt @> jsonb_build_object('previous_estimate',
                  jsonb_build_object('cost_usd', old.cost_usd, 'settled_at', old.settled_at))) then
    raise exception 'a settled charge cannot be changed' using errcode = '42501';
  end if;
  return new;
end $$;

CREATE FUNCTION kalmex_private.hidden_derivatives() RETURNS SETOF uuid
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select distinct h.reader_id from kalmex_private.model_hidden h
  join kalmex_private.forgets f on f.user_id=h.user_id and f.id=h.forget_id
  join public.kalmex_requests q on q.user_id=h.user_id and q.id=h.reader_id
  left join public.kalmex_request_answers a on a.user_id=q.user_id and a.request_id=q.id
  -- a correction (no roots) is hidden from the model only: the person keeps their messages and results
  where f.state='done' and cardinality(f.roots)>0 and h.rule in ('R1','R2') and h.reader='request'
    and h.user_id in (select kalmex_private.my_workspaces())
    and h.conversation_id in (select kalmex_private.readable_chats())
    and (q.routing->'fact_receipt') is distinct from 'true'::jsonb
    and q.routing @> '{"fact_links":1}'
    and not exists (select 1 from kalmex_private.forget_removals r where r.request_id=q.id and r.user_id=q.user_id
                    and a.notes='[{"forgotten":true}]' and a.form is null and a.links='[]')
$$;

CREATE FUNCTION kalmex_private.hide_corrected_inputs() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  f kalmex_private.forgets;
  chat uuid;
  deadline timestamptz := clock_timestamp()+interval '5 seconds';
begin
  insert into kalmex_private.forgets(user_id,person_id,roots,facts,first_stated_at,r5_request_ids,kind)
    values (old.user_id,coalesce(kalmex_private.signed_in_person(),old.stated_by),
            '{}',array[old.id],old.stated_at,'{}','replace') returning * into f;
  perform kalmex_private.forget_provenance(f,true);
  update kalmex_private.forgets set state='done' where id=f.id;
  for chat in select distinct h.conversation_id from kalmex_private.model_hidden h where h.forget_id=f.id order by 1
  loop
    while not pg_try_advisory_xact_lock(hashtextextended(chat::text,0)) loop
      if clock_timestamp() >= deadline then
        raise exception 'Chat busy, retry' using errcode='40001';
      end if;
      perform pg_sleep(0.025);
    end loop;
    perform kalmex_private.memory_hidden_note(old.user_id,chat);
  end loop;
  return new;
end $$;

CREATE FUNCTION kalmex_private.index_answer_rule() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_style text;
begin
  if tg_op = 'UPDATE' and old.rule_kind is not null then
    delete from kalmex_private.answer_rule_keys where fact_id = old.id;
  end if;
  if new.rule_kind is null then return null; end if;
  v_style := case when new.scope = 'personal' and new.subject like 'style.chat.%' then 'chat'
                  when new.scope = 'business' and new.subject like 'style.customers.%' then 'customers' end;
  if v_style is null then
    raise exception 'fact_style: invalid place' using errcode = '22023';
  end if;
  insert into kalmex_private.answer_rule_keys(fact_id, user_id, scope, person_id, style, rule_kind, status)
    values (new.id, new.user_id, new.scope, new.person_id, v_style, new.rule_kind, new.status);
  return null;
end $$;

CREATE FUNCTION kalmex_private.job_author_stamp() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO ''
    AS $$
declare
  v_me uuid;
  v_own_statement boolean := current_user in ('authenticated', 'anon');
begin
  if kalmex_private.trusted_caller() then
    return case when tg_op = 'DELETE' then old else new end;
  end if;
  v_me := kalmex_private.signed_in_person();
  if tg_op = 'INSERT' then
    if v_me is null
       or coalesce(new.author_id, v_me) <> v_me
       or coalesce(new.context ->> 'author_id', v_me::text) <> v_me::text then
      raise exception 'A job''s author is the person who writes it' using errcode = '42501', hint = 'job_author';
    end if;
    new.author_id := v_me;
    return new;
  end if;
  if v_own_statement and (v_me is null or old.author_id is distinct from v_me) then
    raise exception 'A person changes only the jobs they wrote' using errcode = '42501', hint = 'job_author';
  end if;
  if tg_op = 'DELETE' then
    return old;
  end if;
  if new.author_id is distinct from old.author_id
     or (v_own_statement and (new.context -> 'author_id') is distinct from (old.context -> 'author_id')) then
    raise exception 'A job''s author never changes' using errcode = '42501', hint = 'job_author';
  end if;
  if new.kind is distinct from old.kind then
    raise exception 'A job''s kind never changes' using errcode = '42501', hint = 'job_kind';
  end if;
  return new;
end $$;

CREATE FUNCTION kalmex_private.job_context_chat(p_context jsonb) RETURNS uuid
    LANGUAGE sql IMMUTABLE PARALLEL SAFE
    SET search_path TO ''
    AS $_$
  select case when p_context->>'conversation_id' ~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
              then (p_context->>'conversation_id')::uuid end
$_$;

CREATE FUNCTION kalmex_private.jsonb_strings(p_json jsonb) RETURNS text[]
    LANGUAGE sql IMMUTABLE PARALLEL SAFE
    SET search_path TO ''
    AS $_$
  select coalesce(array_agg(x #>> '{}'), '{}'::text[])
  from jsonb_path_query(coalesce(p_json, 'null'::jsonb), 'strict $.** ? (@.type() == "string")') x
$_$;

CREATE FUNCTION kalmex_private.kalmex_action_facts(p_user uuid, p_events uuid[], p_for_model boolean) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_person uuid := kalmex_private.signed_in_person();
  v_role text;
  v_result jsonb;
begin
  perform kalmex_private.require_workspace_access(p_user);
  v_role := kalmex_private.require_role(p_user, 'member');
  if coalesce(cardinality(p_events), 0) > 200 then
    raise exception 'action_facts: at most 200 lines at a time' using errcode = '22023';
  end if;
  with readable(id) as materialized (
    select kalmex_private.readable_chats()
  ), lines as (
    select e.id as event, e.kind as event_kind, k as f
    from kalmex_private.action_events e
    left join public.kalmex_stated_facts k on k.id = e.fact_id and k.user_id = p_user
      and kalmex_private.fact_seen_by(p_user, v_person, k)
      and (k.source_thread_id is null or k.source_thread_id in (select id from readable))
      and not kalmex_private.fact_forget_open(p_user, k.id)
      and not (coalesce(p_for_model, false) and k.source_turn_id is not null
               and kalmex_private.model_request_hidden(p_user, k.source_turn_id))
    where e.user_id = p_user and e.id = any(p_events)
      and case when e.personal then e.author_id = v_person
               when e.conversation_id is null then v_role in ('owner', 'admin') or e.author_id = v_person
               else e.conversation_id in (select id from readable) end
  ), known as (
    select l.*, (l.f).status as status, before.value as old_value,
           kalmex_private.fact_quiet(l.f) as quiet, kalmex_private.fact_quiet(before) as old_quiet,
           after.value as new_value, after.replaces_id as after_of,
           kalmex_private.fact_may_change(p_user, v_person, (l.f).id) as may,
           q.id as request, q.author_id as asked_by,
           (select m.turn_id from public.kalmex_turn_marks m
             where m.user_id = p_user and m.fact_id = (l.f).id and m.role = 'request' and m.kind = 'forgotten'
               and m.conversation_id in (select id from readable) order by m.at desc limit 1) as forget_request
    from lines l
    left join public.kalmex_stated_facts before on before.id = (l.f).replaces_id and before.user_id = p_user
      and kalmex_private.fact_seen_by(p_user, v_person, before)
      and not kalmex_private.fact_trash_hidden(p_user, before.source_thread_id, before.source_turn_id)
    left join public.kalmex_stated_facts after on after.id = (l.f).replaced_by_id and after.user_id = p_user
      and kalmex_private.fact_seen_by(p_user, v_person, after)
      and not kalmex_private.fact_trash_hidden(p_user, after.source_thread_id, after.source_turn_id)
    left join public.kalmex_requests q on q.id = (l.f).source_turn_id and q.user_id = p_user and q.removed_at is null
      and q.conversation_id in (select id from readable)
  ), read as (
    select n.*, case when (n.f).id is null then 'gone'
                     when n.status = 'active' then 'saved'
                     when n.status = 'unconfirmed' then 'waits'
                     when n.status = 'replaced' and n.after_of = (n.f).id and kalmex_private.same_words(n.new_value, n.old_value)
                       then 'undone'
                     when n.status = 'replaced' then 'changed'
                     else n.status end as state
    from known n
  )
  select coalesce(jsonb_object_agg(r.event, jsonb_strip_nulls(jsonb_build_object(
      'state', r.state, 'fact_id', (r.f).id,
      'request_id', case when r.event_kind = 'forgotten' and r.status = 'forgotten' then coalesce(r.forget_request, r.request)
                         else r.request end,
      -- a forgotten fact is shown by its review alone; the model is given which fact, never a value from here
      'label', case when r.state not in ('gone', 'forgotten') then (r.f).label end,
      'value', case when r.state <> 'gone' and not r.quiet and not coalesce(p_for_model, false) then (r.f).value end,
      'old', case when r.state in ('saved', 'waits') and not coalesce(p_for_model, false) and not r.old_quiet
                    and not kalmex_private.same_words(r.old_value, (r.f).value) then r.old_value end,
      'now', case when r.state = 'changed' and not coalesce(p_for_model, false) then
               (select a.value from public.kalmex_stated_facts a
                 where a.user_id = p_user and a.status = 'active' and a.scope = (r.f).scope and a.subject = (r.f).subject
                   and a.person_id is not distinct from (r.f).person_id and kalmex_private.fact_seen_by(p_user, v_person, a)
                   and not kalmex_private.fact_quiet(a)
                   and not kalmex_private.fact_trash_hidden(p_user, a.source_thread_id, a.source_turn_id)
                 order by a.stated_at desc limit 1) end,
      'can', to_jsonb(array_remove(array[
        case when r.may and r.state in ('saved', 'waits') and r.event_kind in ('kept', 'rule', 'confirmed')
                  and r.request is not null and r.asked_by = v_person then 'undo' end,
        case when r.may and r.state = 'saved' and r.event_kind <> 'forgotten' then 'change' end,
        case when r.may and r.state in ('saved', 'waits') and r.event_kind <> 'forgotten' then 'forget' end,
        case when r.may and r.state = 'forgotten' and ((r.f).forgotten_reason is null or v_role in ('owner', 'admin'))
             then 'restore' end], null))
    ))), '{}'::jsonb) into v_result
  from read r;
  return v_result;
end $$;

CREATE FUNCTION kalmex_private.kalmex_action_visit(p_user uuid, p_at timestamp with time zone) RETURNS void
    LANGUAGE sql SECURITY DEFINER
    SET search_path TO ''
    AS $$
  insert into public.person_preferences as prefs(person_id, action_visits)
  values (kalmex_private.signed_in_person(), jsonb_build_object(p_user::text, extract(epoch from least(p_at, now()))))
  on conflict (person_id) do update set action_visits =
    (case when jsonb_typeof(prefs.action_visits) = 'object' then prefs.action_visits else '{}'::jsonb end)
    || excluded.action_visits
  where not coalesce(jsonb_typeof(prefs.action_visits -> p_user::text) = 'number'
    and prefs.action_visits -> p_user::text between excluded.action_visits -> p_user::text
                                              and to_jsonb(extract(epoch from now())), false)
$$;

CREATE FUNCTION kalmex_private.kalmex_actions_registry_v4(p_user uuid, p_from timestamp with time zone, p_to timestamp with time zone, p_limit integer, p_error_codes jsonb, p_for_model boolean, p_keys uuid[]) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_admin boolean;
  v_limit integer := least(5000, greatest(0, coalesce(p_limit, 0)));
  v_codes jsonb := case when jsonb_typeof(p_error_codes) = 'object' then p_error_codes else '{}'::jsonb end;
  v_from timestamptz := coalesce(p_from, '-infinity'::timestamptz);
  v_to timestamptz := coalesce(p_to, 'infinity'::timestamptz);
  v_for_model boolean := coalesce(p_for_model, false);
  v_result jsonb;
  v_waits jsonb;
begin
  perform kalmex_private.require_workspace_access(p_user);
  v_admin := kalmex_private.require_role(p_user, 'member') in ('owner', 'admin');

  -- Use the reminder's author, expiry, stop and forget rules. The first
  -- link opens the request, where every decision remains available.
  if p_from is null and p_to is null then
    select coalesce(jsonb_agg(to_jsonb(i) order by i.expires_at nulls last,
             (i.kind = 'not_confirmed') desc, i.since_at, i.id), '[]'::jsonb)
      into v_waits
      from (select distinct on (coalesce(x.request_id, x.id)) x.*
            from kalmex_private.open_items(p_user) x
            order by coalesce(x.request_id, x.id), x.expires_at nulls last,
                     (x.kind = 'not_confirmed') desc, x.since_at, x.id) i;
    if v_limit = 0 then
      return jsonb_build_object('attention', v_waits);
    end if;
  end if;

  with readable(id) as materialized (
    select kalmex_private.readable_chats()
  ), attention as materialized (
    select coalesce(v ->> 'request_id', v ->> 'id')::uuid as request_key
    from jsonb_array_elements(v_waits) v
  ), receipts as (
    select r.*, coalesce(r.updated_at, r.created_at) as happened,
           r.conversation_id in (select id from readable) as can_read,
           r.status not in ('waiting_approval', 'running', 'paused', 'asked') as closed
    from public.kalmex_agent_receipts r
    where r.user_id = p_user
      and (v_admin or r.conversation_id in (select id from readable))
      and (r.kind in ('send', 'post', 'pay', 'money', 'record', 'schedule', 'delete', 'notify', 'background')
           or (r.kind = 'draft' and r.detail ? 'saved_to'))
  ), approvals as (
    select a.*,
           coalesce(a.decided_at, a.created_at) as happened,
           a.conversation_id in (select id from readable) as can_read
    from public.kalmex_chat_approvals a
    where a.user_id = p_user
      and (v_admin or a.conversation_id in (select id from readable))
      and a.status in ('pending', 'rejected', 'expired')
      and not exists (select 1 from public.kalmex_agent_receipts r where r.user_id = p_user and r.approval_id = a.id)
  ), rows_all as (
    -- a receipt
    select case when r.approval_id is not null then 'a:' || r.approval_id::text
                when r.request_id is not null and r.detail ? 'content_hash'
                  then 'h:' || r.request_id::text || ':' || (r.detail ->> 'content_hash')
                else 'r:' || r.id::text end as dkey,
           1 as src_rank, r.closed, r.happened, r.id,
           r.can_read and not coalesce(v_for_model and (
             kalmex_private.model_request_hidden(p_user, coalesce(r.request_id, r.turn_id))
             or (r.turn_id is not null and kalmex_private.model_is_hidden(p_user, 'turn', r.turn_id))), false) as words,
           case when r.job_id is not null then 'job:' || r.job_id::text
                else 'receipt:' || r.id::text end as tag,
           coalesce(r.request_id, r.turn_id, r.id) as request_key,
           jsonb_build_object('src', 'receipt', 'at', r.happened, 'kind', r.kind, 'status', r.status,
             'detail', jsonb_strip_nulls(jsonb_build_object('outcome', r.detail -> 'outcome',
               'reason_code', r.detail -> 'reason_code', 'tool', r.detail -> 'tool', 'receipt', case when r.detail ? 'receipt' then true end)),
             'has_job', r.job_id is not null, 'has_approval', r.approval_id is not null,
             'approval', (select jsonb_strip_nulls(jsonb_build_object('status', a.status, 'kind', a.kind,
                 'expires_at', a.expires_at, 'decided_at', a.decided_at, 'said', a.result ->> 'outcome',
                 'code', case when a.status = 'failed' then coalesce(
                   (select e.key from jsonb_each_text(v_codes) e where e.value = a.error limit 1),
                   case when a.error is not null then 'action_failed' end) end))
               from public.kalmex_chat_approvals a where a.id = r.approval_id and a.user_id = p_user),
             'turn', (select jsonb_build_object('status', t.status, 'created_at', t.created_at,
                 'started_at', t.started_at, 'partial_at', t.partial_at)
               from public.kalmex_chat_turns t
               where t.id = r.turn_id and t.user_id = p_user and r.status = 'running'
                 and r.job_id is null and r.approval_id is null)) as core,
           jsonb_strip_nulls(jsonb_build_object('id', r.id, 'conversation_id', r.conversation_id,
             'request_id', coalesce(r.request_id, r.turn_id),
             'author_id', r.author_id, 'action', r.action, 'summary', r.summary,
             'allowed_by', r.detail -> 'allowed_by')) as extra
    from receipts r
    union all
    -- an approval that was refused, expired or waits, with no receipt
    select 'a:' || a.id::text, 2, a.status <> 'pending', a.happened, a.id,
           a.can_read and not coalesce(v_for_model and (a.turn_id is not null and (
             kalmex_private.model_request_hidden(p_user, a.turn_id) or kalmex_private.model_is_hidden(p_user, 'turn', a.turn_id))), false),
           null, coalesce(a.turn_id, a.id),
           jsonb_build_object('src', 'approval', 'at', a.happened, 'kind', a.kind, 'status', a.status,
             'expires_at', a.expires_at, 'decided_at', a.decided_at),
           jsonb_strip_nulls(jsonb_build_object('id', a.id, 'conversation_id', a.conversation_id,
             'request_id', a.turn_id,
             'author_id', a.author_id, 'title', a.title, 'what', left((select v.what from (values
                 (1, a.payload -> 'content' ->> 'title'), (2, a.payload -> 'content' ->> 'name'),
                 (3, a.payload -> 'content' ->> 'subject'), (4, a.payload -> 'content' ->> 'summary')) v(n, what)
               where btrim(v.what) <> '' order by v.n limit 1), 200)))
    from approvals a
    union all
    select 'e:' || e.id::text, 1, true, e.happened, e.id,
           e.personal or e.conversation_id is null or e.conversation_id in (select id from readable),
           null, e.id,
           -- a save the person took back is told as that, not as something forgotten
           jsonb_build_object('src','event','at',e.happened,'kind',
             case when e.kind='forgotten' and exists (select from public.kalmex_stated_facts k
                    where k.id=e.fact_id and k.user_id=p_user and k.status='undone') then 'undone' else e.kind end,'status',
             case when e.kind='refused' then 'rejected' else 'done' end),
           jsonb_strip_nulls(jsonb_build_object('id',e.id,'author_id',e.author_id,'conversation_id',e.conversation_id,
             'request_id',e.request_id))
    from kalmex_private.action_events e
    where e.user_id=p_user and e.kind <> 'output'
      and case when e.personal then e.author_id=kalmex_private.signed_in_person()
               else v_admin or e.conversation_id in (select id from readable)
                    or (e.conversation_id is null and e.author_id=kalmex_private.signed_in_person()) end
    union all
    select 'o:' || o.id::text, 1, true, e.happened, o.id,
           o.conversation_id in (select id from readable)
              and not (v_for_model and kalmex_private.model_request_hidden(p_user,o.request_id)),
           null, o.request_id,
           jsonb_build_object('src','output','at',e.happened,'kind',o.kind,'status','done'),
           jsonb_build_object('id',o.id,'author_id',o.author_id,'conversation_id',o.conversation_id,'request_id',o.request_id,
             'summary',o.title)
    from public.kalmex_request_outputs o join kalmex_private.action_events e
      on e.user_id=o.user_id and e.id=o.id and e.kind='output'
    where o.user_id=p_user and (v_admin or o.conversation_id in (select id from readable))
  ), ranked as (
    -- one row per action: a receipt before the card it came from, a closed one before an open one, the newest
    select distinct on (x.dkey) x.* from rows_all x
    order by x.dkey, (x.src_rank = 1) desc, x.closed desc, x.happened desc, x.id desc
  ), requests as (
    select request_key, row_number() over (order by max(happened) desc, request_key) as ordinal
    from ranked where p_keys is null or request_key = any(p_keys) group by request_key
    having max(happened) >= v_from and max(happened) < v_to
  ), counted as (
    select count(*) as n from requests
  ), shown as (
    select ranked.*, requests.ordinal from ranked join requests using (request_key)
    where requests.ordinal <= v_limit
  ), costs as (
    select l.build, sum(l.cost_usd) as cost, count(*) filter (where l.cost_usd is null) as open_n
    from public.kalmex_usage_ledger l
    where l.user_id = p_user and l.build in (select tag from shown where tag is not null)
    group by l.build
  ), projected as (
    select s.happened, s.id,
           s.core
           -- the key names the row again later; a row whose words are not the caller's has none
           || case when s.words then s.extra || jsonb_build_object('key', s.request_key) else '{}'::jsonb end
           || case when s.words and v_waits is not null
                   then jsonb_build_object('attention', s.request_key in (select request_key from attention))
                   else '{}'::jsonb end
           || jsonb_build_object('words', s.words, 'ordinal', s.ordinal)
           || coalesce((select jsonb_build_object('cost', jsonb_strip_nulls(jsonb_build_object(
                          'cost_usd', c.cost, 'open', nullif(c.open_n, 0))))
                        from costs c where c.build = s.tag), '{}'::jsonb) as item
    from shown s
  )
  select jsonb_build_object(
    'attention', v_waits,
    'scope', case when v_admin then 'business' else 'readable' end,
    'count', (select n from counted),
    'cut', (select n from counted) > v_limit,
    'items', coalesce((select jsonb_agg(p.item order by p.happened desc, p.id desc) from projected p), '[]'::jsonb)
  ) into v_result;
  return v_result;
end $$;

CREATE FUNCTION kalmex_private.kalmex_agent_receipt_record(p_user uuid, p_conversation uuid, p_turn uuid, p_job uuid, p_approval uuid, p_key text, p_entry jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public'
    AS $$
declare
  v_author uuid;
  r kalmex_agent_receipts;
  v_status text := p_entry ->> 'status';
begin
  select d.author_id into v_author from kalmex_chat_directory d where d.id = p_conversation and d.user_id = p_user;
  if v_author is null then
    raise exception 'Conversation unavailable';
  end if;
  if p_entry is null or jsonb_typeof(p_entry) <> 'object' then
    raise exception 'A receipt needs its entry';
  end if;
  insert into kalmex_agent_receipts as k (user_id, conversation_id, turn_id, job_id, approval_id, author_id,
                                          outcome_key, part, action, kind, status, summary, detail)
  values (p_user, p_conversation, p_turn, p_job, p_approval, v_author, p_key,
          left(coalesce(p_entry ->> 'part', ''), 300), left(coalesce(p_entry ->> 'action', ''), 200),
          p_entry ->> 'kind', v_status, left(coalesce(p_entry ->> 'summary', ''), 2000),
          coalesce(p_entry -> 'detail', '{}'::jsonb))
  on conflict (user_id, outcome_key) do update
     set status = excluded.status, summary = excluded.summary, detail = excluded.detail,
         approval_id = coalesce(excluded.approval_id, k.approval_id), job_id = coalesce(excluded.job_id, k.job_id),
         updated_at = now()
   where k.conversation_id = excluded.conversation_id
     and (k.status in ('waiting_approval', 'running', 'paused', 'asked') or k.status = excluded.status)
  returning * into r;
  if r.id is null then
    select * into r from kalmex_agent_receipts where user_id = p_user and outcome_key = p_key;
  end if;
  return to_jsonb(r);
end $$;

CREATE FUNCTION kalmex_private.kalmex_ai_health_set(p_user uuid, p_provider text, p_state text) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  if p_state = 'clear' then
    delete from public.ai_provider_health where user_id = p_user and provider = p_provider;
  elsif p_state in ('ok', 'rejected', 'no_credit', 'not_allowed', 'unreachable') then
    insert into public.ai_provider_health (user_id, provider, state, at) values (p_user, p_provider, p_state, now())
    on conflict (user_id, provider) do update set state = excluded.state, at = excluded.at;
  else
    raise exception 'unknown state' using errcode = '22023';
  end if;
end $$;

CREATE FUNCTION kalmex_private.kalmex_ai_models_store(p_user uuid, p_provider text, p_models jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_new jsonb;
  v_retired jsonb;
  v_back jsonb;
begin
  if p_provider is null or p_provider not in ('anthropic', 'openai', 'google') then
    raise exception 'unknown provider' using errcode = '22023';
  end if;
  if p_models is null or jsonb_typeof(p_models) <> 'array' or jsonb_array_length(p_models) = 0 then
    raise exception 'a model list is a non-empty JSON array' using errcode = '22023';
  end if;
  if jsonb_array_length(p_models) > 2000 then
    raise exception 'a model list holds at most 2000 models' using errcode = '22023';
  end if;
  if exists (select 1 from jsonb_array_elements(p_models) m
             where jsonb_typeof(m) <> 'object' or coalesce(m ->> 'model', '') = ''
                or coalesce(m ->> 'status', 'current') not in ('current', 'retiring')) then
    raise exception 'every model needs a name and the status current or retiring' using errcode = '22023';
  end if;

  with listed as (
    select distinct on (m ->> 'model') m ->> 'model' as model, m
    from jsonb_array_elements(p_models) m
    order by m ->> 'model'
  )
  select coalesce(jsonb_agg(l.model order by l.model) filter (where p.id is null), '[]'::jsonb),
         coalesce(jsonb_agg(l.model order by l.model) filter (where p.status = 'retired'), '[]'::jsonb)
    into v_new, v_back
  from listed l
  left join public.ai_provider_models p on p.user_id = p_user and p.provider = p_provider and p.model = l.model;

  insert into public.ai_provider_models as p (user_id, provider, model, display_name, status, retires_on, listed_at,
                                               details, first_seen, last_seen, retired_at)
  select p_user, p_provider, l.model, left(l.m ->> 'display_name', 200), coalesce(l.m ->> 'status', 'current'),
         nullif(l.m ->> 'retires_on', '')::date, nullif(l.m ->> 'listed_at', '')::timestamptz,
         case when jsonb_typeof(l.m -> 'details') = 'object' then l.m -> 'details' else '{}'::jsonb end,
         now(), now(), null
  from (select distinct on (m ->> 'model') m ->> 'model' as model, m
        from jsonb_array_elements(p_models) m order by m ->> 'model') l
  on conflict (user_id, provider, model) do update
    set display_name = excluded.display_name, status = excluded.status, retires_on = excluded.retires_on,
        listed_at = excluded.listed_at, details = excluded.details, last_seen = now(), retired_at = null;

  with gone as (
    update public.ai_provider_models p
       set status = 'retired', retired_at = now()
     where p.user_id = p_user and p.provider = p_provider and p.status <> 'retired'
       and not exists (select 1 from jsonb_array_elements(p_models) m where m ->> 'model' = p.model)
    returning p.model
  )
  select coalesce(jsonb_agg(g.model order by g.model), '[]'::jsonb) into v_retired from gone g;

  return jsonb_build_object('new', v_new, 'retired', v_retired, 'back', v_back);
end $$;

CREATE FUNCTION kalmex_private.kalmex_ai_request_record(p_user uuid, p_entry jsonb) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_id uuid;
begin
  if p_entry is null or jsonb_typeof(p_entry) <> 'object' then
    raise exception 'a request log entry is a JSON object' using errcode = '22023';
  end if;
  insert into public.ai_request_log as l (
    user_id, person_id, job_type, feature, provider, model, model_version, chosen_by, status, error_kind,
    input_tokens, output_tokens, cache_read_tokens, cache_write_tokens, cost_usd, cost_basis, attempts,
    provider_request_id, first_token_ms, total_ms, job_id)
  values (
    p_user, nullif(p_entry ->> 'person_id', '')::uuid, p_entry ->> 'job_type', coalesce(p_entry ->> 'feature', ''),
    p_entry ->> 'provider', p_entry ->> 'model', nullif(p_entry ->> 'model_version', ''), p_entry ->> 'chosen_by',
    p_entry ->> 'status', nullif(p_entry ->> 'error_kind', ''),
    coalesce((p_entry ->> 'input_tokens')::integer, 0), coalesce((p_entry ->> 'output_tokens')::integer, 0),
    coalesce((p_entry ->> 'cache_read_tokens')::integer, 0), coalesce((p_entry ->> 'cache_write_tokens')::integer, 0),
    coalesce((p_entry ->> 'cost_usd')::numeric, 0), p_entry ->> 'cost_basis',
    coalesce((p_entry ->> 'attempts')::smallint, 1), nullif(p_entry ->> 'provider_request_id', ''),
    (p_entry ->> 'first_token_ms')::integer, (p_entry ->> 'total_ms')::integer,
    nullif(p_entry ->> 'job_id', '')::uuid)
  returning l.id into v_id;
  return v_id;
end $$;

CREATE FUNCTION kalmex_private.kalmex_brain_stats(p_user uuid, p_from date, p_to date) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    SET plan_cache_mode TO 'force_custom_plan'
    AS $$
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

CREATE FUNCTION kalmex_private.kalmex_business_pause(p_user uuid, p_paused boolean) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  if p_paused is null then
    raise exception 'Pause or resume names which' using errcode = '22023';
  end if;
  perform kalmex_private.require_admin(p_user);
  -- the stamp trigger keeps paused_at and who changed it
  insert into public.kalmex_agent_settings as s (user_id, paused) values (p_user, p_paused)
  on conflict (user_id) do update set paused = excluded.paused;
  return jsonb_build_object('paused', p_paused);
end $$;

COMMENT ON FUNCTION kalmex_private.kalmex_business_pause(p_user uuid, p_paused boolean) IS 'Pause all / Resume all (owner or admin): both switches in one transaction.';

CREATE FUNCTION kalmex_private.kalmex_chat_approval_decide(p_user uuid, p_conversation uuid, p_approval uuid, p_approve boolean, p_click uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public'
    AS $$
declare
  a kalmex_chat_approvals;
  v_me uuid := kalmex_private.signed_in_person();
  v_claim uuid;
begin
  if p_approve is null then
    raise exception 'Choose approve or reject';
  end if;
  -- the thread is part of the lookup: a decision naming another thread finds nothing and changes nothing
  select * into a from kalmex_chat_approvals
   where id = p_approval and user_id = p_user and conversation_id = p_conversation for update;
  if not found or v_me is null or a.author_id is distinct from v_me
     or a.conversation_id not in (select kalmex_private.own_chats()) then
    raise exception 'not found in this business' using errcode = '42501', hint = 'person check';
  end if;
  if a.status <> 'pending' then
    return jsonb_build_object(
      'outcome', case when p_click is not null and a.decision_click = p_click then 'repeat' else 'already_decided' end,
      'approval', to_jsonb(a) - 'claim');
  end if;
  if a.expires_at <= now() then
    update kalmex_chat_approvals set status = 'expired' where id = a.id returning * into a;
    return jsonb_build_object('outcome', 'expired', 'approval', to_jsonb(a) - 'claim');
  end if;
  v_claim := case when p_approve then gen_random_uuid() end;
  update kalmex_chat_approvals
     set status = case when p_approve then 'approved' else 'rejected' end,
         decided_by = v_me, decided_at = now(), decision_click = p_click, claim = v_claim
   where id = a.id
  returning * into a;
  return jsonb_build_object('outcome', case when p_approve then 'approved' else 'rejected' end,
                            'approval', to_jsonb(a) - 'claim', 'claim', v_claim);
end $$;

CREATE FUNCTION kalmex_private.kalmex_chat_approval_finish(p_user uuid, p_approval uuid, p_claim uuid, p_ok boolean, p_result jsonb, p_error text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public'
    AS $$
declare
  a kalmex_chat_approvals;
begin
  if p_claim is null or p_ok is null then
    raise exception 'This approval is not waiting for its result';
  end if;
  update kalmex_chat_approvals
     set status = case when p_ok then 'done' else 'failed' end, executions = executions + 1, finished_at = now(),
         result = coalesce(p_result, '{}'::jsonb), error = left(p_error, 500), claim = null
   where id = p_approval and user_id = p_user and status = 'approved' and claim = p_claim
  returning * into a;
  if not found then
    raise exception 'This approval is not waiting for its result';
  end if;
  return to_jsonb(a) - 'claim';
end $$;

CREATE FUNCTION kalmex_private.kalmex_chat_approval_propose_v2(p_user uuid, p_conversation uuid, p_turn uuid, p_kind text, p_title text, p_summary text, p_payload jsonb, p_expires_seconds integer) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public'
    AS $$
declare
  v_author uuid;
  a kalmex_chat_approvals;
begin
  select d.author_id into v_author from kalmex_chat_directory d where d.id = p_conversation and d.user_id = p_user;
  if v_author is null then
    raise exception 'Conversation unavailable';
  end if;
  if p_turn is not null and not exists (select 1 from kalmex_chat_turns t
                                        where t.id = p_turn and t.user_id = p_user and t.conversation_id = p_conversation) then
    raise exception 'Message unavailable';
  end if;
  if p_expires_seconds is null or p_expires_seconds < 60 or p_expires_seconds > 604800 then
    raise exception 'An approval expires between one minute and seven days';
  end if;
  insert into kalmex_chat_approvals (user_id, conversation_id, turn_id, author_id, kind, title, summary, payload, expires_at)
  values (p_user, p_conversation, p_turn, v_author, p_kind, p_title, coalesce(p_summary, ''),
          coalesce(p_payload, '{}'::jsonb), now() + make_interval(secs => p_expires_seconds))
  returning * into a;
  return to_jsonb(a) - 'claim';
end $$;

CREATE FUNCTION kalmex_private.kalmex_chat_erase(p_user uuid, p_chat uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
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

CREATE FUNCTION kalmex_private.kalmex_chat_erase_due(p_user uuid) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select coalesce(jsonb_agg(t.chat_id order by t.erase_after, t.chat_id), '[]'::jsonb)
  from (
    select c.chat_id, c.erase_after from public.kalmex_chat_trash c
    join public.workspaces w on w.id = c.user_id
    where c.user_id = p_user and c.erased_at is null and c.erase_after <= now() and w.deleted_at is null
    order by c.erase_after, c.chat_id limit 50
  ) t
$$;

CREATE FUNCTION kalmex_private.kalmex_chat_erase_file_status(p_user uuid) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  update public.kalmex_chat_trash t set files_pending = (
    select count(*) from kalmex_private.chat_erase_files f where (f.user_id, f.chat_id) = (t.user_id, t.chat_id)
  ) where t.user_id = p_user and t.erased_at is not null and t.files_pending > 0;
  return (select count(*) from public.kalmex_chat_blob_cleanup q where q.user_id = p_user and q.attempts > 5);
end $$;

CREATE FUNCTION kalmex_private.kalmex_chat_page(p_user uuid, p_scope text, p_person uuid, p_limit integer, p_offset integer) RETURNS SETOF public.kalmex_chat_directory
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    SET plan_cache_mode TO 'force_custom_plan'
    AS $$
declare
  v_me uuid := kalmex_private.signed_in_person();
  v_server boolean := kalmex_private.trusted_caller();
begin
  if p_scope is null or p_scope not in ('all', 'mine', 'shared') then
    raise exception 'unknown chat list scope' using errcode = '22023';
  end if;
  return query
    select c.* from kalmex_private.chats_readable(p_user, v_me, v_server) c
    where c.kind = 'shared'
      and (p_scope <> 'mine' or c.author_id = p_person)
      and (p_scope <> 'shared' or (c.shared_at is not null and c.author_id <> p_person))
    order by c.last_message_at desc, c.id
    limit least(greatest(coalesce(p_limit, 1), 1), 101) offset greatest(coalesce(p_offset, 0), 0);
end $$;

CREATE FUNCTION kalmex_private.kalmex_chat_read(p_user uuid, p_chat uuid) RETURNS SETOF public.kalmex_chat_directory
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_me uuid := kalmex_private.signed_in_person();
  v_server boolean := kalmex_private.trusted_caller();
begin
  return query select c.* from kalmex_private.chats_readable(p_user, v_me, v_server) c where c.id = p_chat;
end $$;

CREATE FUNCTION kalmex_private.kalmex_chat_release_turns(p_user uuid, p_conversation uuid) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public'
    AS $$
declare n integer;
begin
  perform pg_advisory_xact_lock(hashtextextended(p_conversation::text,0));
  -- under the chat's lock no turn is waited for; a turn whose writer holds it is not
  -- stale (by the stale rule), so it is skipped
  update kalmex_chat_turns set status = 'failed', reply = 'This reply did not finish. Your message is saved.'
  where id in (select id from kalmex_chat_turns
               where user_id = p_user and conversation_id = p_conversation and status = 'working'
                 and (created_at < now() - interval '4 minutes' or kalmex_private.turn_session_ended(author_id, session_id))
               for update skip locked);
  get diagnostics n = row_count;
  return n;
end $$;

CREATE FUNCTION kalmex_private.kalmex_chat_rename(p_user uuid, p_chat uuid, p_title text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_title text := left(btrim(regexp_replace(coalesce(p_title, ''), '[[:space:]]+', ' ', 'g')), 120);
begin
  if v_title = '' then
    raise exception 'Enter a title' using errcode = '22023';
  end if;

  update public.kalmex_chat_directory
     set title = v_title, title_custom = true
   where user_id = p_user and id = p_chat
     and author_id = kalmex_private.signed_in_person();
  if not found then
    raise exception 'Only the author of this chat can change it' using errcode = '42501';
  end if;
  return jsonb_build_object('id', p_chat, 'title', v_title);
end
$$;

CREATE FUNCTION kalmex_private.kalmex_chat_restore(p_user uuid, p_chat uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform pg_advisory_xact_lock(hashtextextended(p_chat::text, 0));
  delete from public.kalmex_chat_trash t
   where t.user_id = p_user and t.chat_id = p_chat and t.author_id = kalmex_private.signed_in_person()
     and t.erased_at is null and t.erase_after > now();
  if not found then
    return jsonb_build_object('outcome', 'not_found');
  end if;
  return jsonb_build_object('outcome', 'restored', 'id', p_chat);
end $$;

CREATE FUNCTION kalmex_private.kalmex_chat_result_share(p_user uuid, p_result uuid, p_shared boolean) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public'
    AS $$
declare r kalmex_chat_results;
begin
  update kalmex_chat_results set
    shared_at = case when p_shared then coalesce(shared_at, now()) end,
    shared_by = case when p_shared then coalesce(shared_by, kalmex_private.signed_in_person()) end
  where id = p_result and user_id = p_user
  returning * into r;
  if not found then raise exception 'Result not found'; end if;
  return jsonb_build_object('id', r.id, 'shared', r.shared_at is not null, 'shared_at', r.shared_at);
end $$;

CREATE TABLE public.kalmex_chat_sessions (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    author_id uuid DEFAULT kalmex_private.signed_in_person()
);

COMMENT ON COLUMN public.kalmex_chat_sessions.user_id IS 'Tenant key: the id of the workspace (business) this row belongs to. Not a person id.';

COMMENT ON COLUMN public.kalmex_chat_sessions.author_id IS 'The person who started this thread. Set from the signed-in session; never changes.';

CREATE FUNCTION kalmex_private.kalmex_chat_session_list(p_user uuid) RETURNS SETOF public.kalmex_chat_sessions
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select s.* from public.kalmex_chat_sessions s where s.user_id = p_user
    and s.id not in (select t.chat_id from public.kalmex_chat_trash t where t.user_id = p_user)
    and ((select kalmex_private.trusted_caller()) or s.author_id = (select kalmex_private.signed_in_person())
         or s.id in (select kalmex_private.readable_chats()))
$$;

CREATE FUNCTION kalmex_private.kalmex_chat_share(p_user uuid, p_chat uuid, p_shared boolean) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public'
    AS $$
declare d kalmex_chat_directory;
begin
  update kalmex_chat_directory set
    shared_at = case when p_shared then coalesce(shared_at, now()) end,
    shared_by = case when p_shared then coalesce(shared_by, kalmex_private.signed_in_person()) end,
    updated_at = now()
  where id = p_chat and user_id = p_user
  returning * into d;
  if not found then raise exception 'Chat not found'; end if;
  return jsonb_build_object('id', d.id, 'shared', d.shared_at is not null, 'shared_at', d.shared_at);
end $$;

CREATE FUNCTION kalmex_private.kalmex_chat_trash(p_user uuid, p_chat uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_author uuid := kalmex_private.signed_in_person();
  v_blocker text;
begin
  perform pg_advisory_xact_lock(hashtextextended(p_chat::text, 0));
  if not exists (
    select 1 from public.kalmex_chat_directory d
      where d.user_id = p_user and d.id = p_chat and d.author_id = v_author
  ) then
    return jsonb_build_object('outcome', 'not_found');
  end if;

  v_blocker := kalmex_private.chat_trash_blocker(p_user, p_chat);
  if v_blocker is not null then
    return jsonb_build_object('outcome', v_blocker);
  end if;
  insert into public.kalmex_chat_trash (user_id, chat_id, author_id, trashed_by)
    values (p_user, p_chat, v_author, v_author) on conflict (user_id, chat_id) do nothing;
  return jsonb_build_object('outcome', 'trashed', 'id', p_chat);
end $$;

CREATE FUNCTION kalmex_private.kalmex_chat_trash_list(p_user uuid) RETURNS jsonb
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select coalesce(jsonb_agg(jsonb_build_object(
    'id', t.chat_id, 'title', d.title, 'trashed_at', t.trashed_at,
    'days_left', greatest(0, ceil(extract(epoch from (t.erase_after - now())) / 86400))
  ) order by t.trashed_at desc, t.chat_id), '[]'::jsonb)
  from public.kalmex_chat_trash t join public.kalmex_chat_directory d
    on (d.user_id, d.id) = (t.user_id, t.chat_id)
  where t.user_id = p_user and t.author_id = kalmex_private.signed_in_person()
    and t.erased_at is null
$$;

CREATE FUNCTION kalmex_private.kalmex_check_worker(p_user uuid) RETURNS boolean
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.require_workspace_access(p_user);
  return exists (select 1 from kalmex_private.worker_heartbeats
                 where seen_at > now() - interval '120 seconds');
end $$;

CREATE FUNCTION kalmex_private.kalmex_connection_begin(p_user uuid, p_provider text, p_label text, p_services text[], p_scopes text[], p_state_hash text, p_connection uuid DEFAULT NULL::uuid, p_login_hint text DEFAULT NULL::text) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_label text := btrim(coalesce(p_label, ''));
  v_provider text;
  v_id uuid;
begin
  perform kalmex_private.require_admin(p_user);
  if not kalmex_private.connection_is_mine(p_user, p_connection) then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  if p_connection is not null then
    select c.label, c.provider into v_label, v_provider
    from public.kalmex_connections c where c.id = p_connection and c.user_id = p_user;
    if v_provider is null then
      raise exception 'connection_gone: this connection was removed' using errcode = 'P0002';
    end if;
    if v_provider <> p_provider then
      raise exception 'connection_provider: this connection belongs to another service' using errcode = '22023';
    end if;
  elsif exists (select 1 from public.kalmex_connections c where c.user_id = p_user and c.label = v_label) then
    raise exception 'connection_label_taken: another connection of this business has that name' using errcode = '23505';
  end if;
  -- finished or expired attempts older than a day are not kept
  delete from public.kalmex_connection_attempts a
  where a.user_id = p_user and a.created_at < now() - interval '1 day';
  insert into public.kalmex_connection_attempts (user_id, provider, label, services, scopes, connection_id,
                                                 person_id, state_hash, login_hint)
  values (p_user, p_provider, v_label, coalesce(p_services, '{}'), coalesce(p_scopes, '{}'), p_connection,
          kalmex_private.signed_in_person(), p_state_hash, p_login_hint)
  returning id into v_id;
  return v_id;
end $$;

CREATE FUNCTION kalmex_private.kalmex_connection_claim(p_user uuid, p_state_hash text) RETURNS TABLE(attempt_id uuid, provider text, label text, services text[], scopes text[], connection_id uuid, login_hint text)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
#variable_conflict use_column
begin
  perform kalmex_private.require_admin(p_user);
  return query
    update public.kalmex_connection_attempts a set claimed_at = now()
    where a.user_id = p_user and a.state_hash = p_state_hash and a.claimed_at is null and a.finished_at is null
      and a.expires_at > now()
      and (kalmex_private.trusted_caller() or a.person_id = kalmex_private.signed_in_person())
    returning a.id, a.provider, a.label, a.services, a.scopes, a.connection_id, a.login_hint;
  if not found then
    raise exception 'connection_attempt_unknown: this sign-in expired or was already used; start again from Connections'
      using errcode = 'P0002';
  end if;
end $$;

CREATE FUNCTION kalmex_private.kalmex_connection_complete(p_user uuid, p_attempt uuid, p_connection uuid, p_account text, p_account_name text, p_scopes text[], p_status text, p_reason text, p_access_expires timestamp with time zone, p_master text, p_refresh_cipher text, p_refresh_nonce text, p_refresh_hint text, p_access_cipher text, p_access_nonce text) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  a public.kalmex_connection_attempts%rowtype;
  v_existing uuid;
  v_account text;
  v_person uuid := kalmex_private.signed_in_person();
begin
  perform kalmex_private.require_admin(p_user);
  if not kalmex_private.connection_is_mine(p_user, p_connection) then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  select * into a from public.kalmex_connection_attempts x where x.id = p_attempt and x.user_id = p_user for update;
  if a.id is null or a.finished_at is not null or a.claimed_at is null
     or a.claimed_at < now() - interval '10 minutes' then
    raise exception 'connection_attempt_unknown: this sign-in expired or was already used; start again from Connections'
      using errcode = 'P0002';
  end if;
  if not kalmex_private.trusted_caller() and a.person_id is distinct from v_person then
    raise exception 'connection_attempt_unknown: this sign-in expired or was already used; start again from Connections'
      using errcode = 'P0002';
  end if;
  if p_status not in ('connected', 'needs_reconnect') then
    raise exception 'connection_status: unknown state %', p_status using errcode = '22023';
  end if;
  if coalesce(p_account, '') = '' or p_master is null or p_access_cipher is null or p_access_nonce is null then
    raise exception 'connection_incomplete: the provider did not return an account and a token' using errcode = '22023';
  end if;
  if a.connection_id is not null then                 -- a reconnect renews exactly that connection
    select c.account_id into v_account from public.kalmex_connections c
    where c.id = a.connection_id and c.user_id = p_user for update;
    if v_account is null then
      raise exception 'connection_gone: this connection was removed' using errcode = 'P0002';
    end if;
    if p_connection is distinct from a.connection_id then
      raise exception 'connection_mismatch: the sign-in was for another connection' using errcode = '22023';
    end if;
    if v_account <> p_account then
      raise exception 'connection_other_account: this connection is for another account' using errcode = '22023';
    end if;
  else
    select c.id into v_existing from public.kalmex_connections c
    where c.user_id = p_user and c.provider = a.provider and c.account_id = p_account;
    if v_existing is not null and not kalmex_private.connection_is_mine(p_user, v_existing) then
      raise exception 'connection_account_taken: this account is already connected by someone else in the business' using errcode = '42501';
    end if;
    if v_existing is not null and v_existing <> p_connection then
      raise exception 'connection_same_account:% this account is already connected here', v_existing using errcode = '23505';
    end if;
    if v_existing is null and exists (select 1 from public.kalmex_connections c where c.id = p_connection) then
      raise exception 'connection_mismatch: that connection id is in use' using errcode = '23505';
    end if;
    if v_existing is null and p_refresh_cipher is null then
      raise exception 'connection_incomplete: the provider did not return a lasting token' using errcode = '22023';
    end if;
  end if;
  insert into public.kalmex_connections as c (id, user_id, provider, label, services, account_id, account_name,
      scopes, status, status_reason, status_detail, failures, access_expires_at, token_version, checked_at,
      check_ok_at, created_by, updated_at)
  values (p_connection, p_user, a.provider, a.label, a.services, p_account, p_account_name, coalesce(p_scopes, '{}'),
          p_status, p_reason, null, 0, p_access_expires, 1, now(), case when p_status = 'connected' then now() end,
          v_person, now())
  on conflict (id) do update
    set account_name = excluded.account_name, scopes = excluded.scopes,
        services = (select array(select distinct s from unnest(c.services || excluded.services) s order by 1)),
        status = excluded.status, status_reason = excluded.status_reason, status_detail = null, failures = 0,
        access_expires_at = excluded.access_expires_at, token_version = c.token_version + 1,
        refresh_lease_until = null, refresh_lease_holder = null, checked_at = now(),
        check_ok_at = excluded.check_ok_at, updated_at = now();
  if p_refresh_cipher is not null then
    insert into public.workspace_secrets as s (user_id, name, ciphertext, nonce, key_id, hint, lookup_hash, status,
                                               updated_at, updated_by)
    values (p_user, 'conn:' || p_connection::text || ':refresh', p_refresh_cipher, p_refresh_nonce, p_master,
            p_refresh_hint, null, 'ok', now(), v_person)
    on conflict (user_id, name) do update
      set ciphertext = excluded.ciphertext, nonce = excluded.nonce, key_id = excluded.key_id, hint = excluded.hint,
          status = 'ok', updated_at = now(), updated_by = excluded.updated_by;
  end if;
  insert into public.workspace_secrets as s (user_id, name, ciphertext, nonce, key_id, hint, lookup_hash, status,
                                             updated_at, updated_by)
  values (p_user, 'conn:' || p_connection::text || ':access', p_access_cipher, p_access_nonce, p_master, null, null,
          'ok', now(), v_person)
  on conflict (user_id, name) do update
    set ciphertext = excluded.ciphertext, nonce = excluded.nonce, key_id = excluded.key_id, hint = null,
        status = 'ok', updated_at = now(), updated_by = excluded.updated_by;
  update public.kalmex_connection_attempts x set finished_at = now(), outcome = 'connected', connection_id = p_connection
  where x.id = p_attempt;
  return p_connection;
end $$;

CREATE FUNCTION kalmex_private.kalmex_connection_lease(p_user uuid, p_connection uuid, p_holder uuid, p_seconds integer) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  update public.kalmex_connections c
  set refresh_lease_until = now() + make_interval(secs => least(greatest(coalesce(p_seconds, 30), 1), 120)),
      refresh_lease_holder = p_holder
  where c.id = p_connection and c.user_id = p_user
    and (c.refresh_lease_until is null or c.refresh_lease_until < now() or c.refresh_lease_holder = p_holder);
  return found;
end $$;

CREATE FUNCTION kalmex_private.kalmex_connection_may_change(p_user uuid, p_connection uuid) RETURNS boolean
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.require_admin(p_user);
  if not kalmex_private.connection_is_mine(p_user, p_connection) then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  return exists (select 1 from public.kalmex_connections c where c.id = p_connection and c.user_id = p_user);
end $$;

COMMENT ON FUNCTION kalmex_private.kalmex_connection_may_change(p_user uuid, p_connection uuid) IS 'True when the caller may change (disconnect) this connection of the business: owners and admins only (raises otherwise). Asked before the provider is called.';

CREATE FUNCTION kalmex_private.kalmex_connection_remove(p_user uuid, p_connection uuid) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  n integer;
begin
  perform kalmex_private.require_admin(p_user);
  if not kalmex_private.connection_is_mine(p_user, p_connection) then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  delete from public.workspace_secrets s
  where s.user_id = p_user and s.name like 'conn:' || p_connection::text || ':%';
  get diagnostics n = row_count;
  delete from public.kalmex_connections c where c.id = p_connection and c.user_id = p_user;
  return n;
end $$;

CREATE FUNCTION kalmex_private.kalmex_connection_rename(p_user uuid, p_connection uuid, p_label text) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.require_admin(p_user);
  if not kalmex_private.connection_is_mine(p_user, p_connection) then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  if exists (select 1 from public.kalmex_connections c
             where c.user_id = p_user and c.label = btrim(p_label) and c.id <> p_connection) then
    raise exception 'connection_label_taken: another connection of this business has that name' using errcode = '23505';
  end if;
  update public.kalmex_connections c set label = btrim(p_label), updated_at = now()
  where c.id = p_connection and c.user_id = p_user;
end $$;

CREATE FUNCTION kalmex_private.kalmex_connection_scope_lost(p_user uuid, p_connection uuid, p_version integer, p_scopes text[]) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v integer;
begin
  update public.kalmex_connections c
  set scopes = array(select g.s from unnest(c.scopes) with ordinality as g(s, n)
                     where not (g.s = any (coalesce(p_scopes, '{}'::text[]))) order by g.n),
      updated_at = now()
  where c.id = p_connection and c.user_id = p_user and c.token_version = p_version
    and c.scopes && coalesce(p_scopes, '{}'::text[])
  returning c.token_version into v;
  return v is not null;
end $$;

COMMENT ON FUNCTION kalmex_private.kalmex_connection_scope_lost(p_user uuid, p_connection uuid, p_version integer, p_scopes text[]) IS 'Server only. The provider refused these scopes for the token of p_version: they leave what the account has granted, so only their service needs reconnecting. True when the row changed.';

CREATE FUNCTION kalmex_private.kalmex_connection_set_status(p_user uuid, p_connection uuid, p_holder uuid, p_status text, p_reason text, p_detail text) RETURNS text
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v text;
begin
  if p_status not in ('connected', 'needs_reconnect', 'unavailable') then
    raise exception 'connection_status: unknown state %', p_status using errcode = '22023';
  end if;
  update public.kalmex_connections c
  set status = case p_status when 'connected' then 'connected' when 'needs_reconnect' then 'needs_reconnect'
                 else case when c.status = 'needs_reconnect' then 'needs_reconnect'
                           when c.failures + 1 >= 3 then 'error' else c.status end end,
      failures = case when p_status = 'unavailable' then c.failures + 1 else 0 end,
      status_reason = case when p_status = 'connected' then null
                           when p_status = 'unavailable' and c.status = 'needs_reconnect' then c.status_reason
                           else left(p_reason, 60) end,
      status_detail = case when p_status = 'connected' then null
                           when p_status = 'unavailable' and c.status = 'needs_reconnect' then c.status_detail
                           else left(p_detail, 300) end,
      checked_at = now(),
      check_ok_at = case when p_status = 'connected' then now() else c.check_ok_at end,
      refresh_lease_until = case when c.refresh_lease_holder = p_holder then null else c.refresh_lease_until end,
      refresh_lease_holder = case when c.refresh_lease_holder = p_holder then null else c.refresh_lease_holder end,
      updated_at = now()
  where c.id = p_connection and c.user_id = p_user
  returning c.status into v;
  return v;
end $$;

CREATE FUNCTION kalmex_private.kalmex_connection_shared(p_user uuid, p_connection uuid) RETURNS boolean
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_provider text;
  v_account text;
begin
  select c.provider, c.account_id into v_provider, v_account
  from public.kalmex_connections c where c.id = p_connection and c.user_id = p_user;
  if v_provider is null then
    return false;
  end if;
  return exists (select 1 from public.kalmex_connections o
                 where o.provider = v_provider and o.account_id = v_account and o.id <> p_connection);
end $$;

CREATE FUNCTION kalmex_private.kalmex_connection_store_access(p_user uuid, p_connection uuid, p_holder uuid, p_master text, p_access_cipher text, p_access_nonce text, p_access_expires timestamp with time zone, p_refresh_cipher text DEFAULT NULL::text, p_refresh_nonce text DEFAULT NULL::text, p_refresh_hint text DEFAULT NULL::text) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v integer;
begin
  update public.kalmex_connections c
  set access_expires_at = p_access_expires, token_version = c.token_version + 1, status = 'connected',
      status_reason = null, status_detail = null, failures = 0, refresh_lease_until = null,
      refresh_lease_holder = null, checked_at = now(), check_ok_at = now(), updated_at = now()
  where c.id = p_connection and c.user_id = p_user and c.refresh_lease_holder = p_holder
  returning c.token_version into v;
  if v is null then
    return null;
  end if;
  insert into public.workspace_secrets as s (user_id, name, ciphertext, nonce, key_id, hint, lookup_hash, status, updated_at)
  values (p_user, 'conn:' || p_connection::text || ':access', p_access_cipher, p_access_nonce, p_master, null, null, 'ok', now())
  on conflict (user_id, name) do update
    set ciphertext = excluded.ciphertext, nonce = excluded.nonce, key_id = excluded.key_id, status = 'ok', updated_at = now();
  if p_refresh_cipher is not null then
    insert into public.workspace_secrets as s (user_id, name, ciphertext, nonce, key_id, hint, lookup_hash, status, updated_at)
    values (p_user, 'conn:' || p_connection::text || ':refresh', p_refresh_cipher, p_refresh_nonce, p_master,
            p_refresh_hint, null, 'ok', now())
    on conflict (user_id, name) do update
      set ciphertext = excluded.ciphertext, nonce = excluded.nonce, key_id = excluded.key_id, hint = excluded.hint,
          status = 'ok', updated_at = now();
  end if;
  return v;
end $$;

CREATE FUNCTION kalmex_private.kalmex_connections_owner_look(p_user uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select exists (select 1 from public.kalmex_connections c where c.user_id = p_user and c.status <> 'connected')
$$;

COMMENT ON FUNCTION kalmex_private.kalmex_connections_owner_look(p_user uuid) IS 'Server only. True when any connected account of the business is not in the state connected; nothing else (no id, label, address, provider or reason).';

CREATE FUNCTION kalmex_private.kalmex_fact_confirm(p_user uuid, p_fact uuid) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  f public.kalmex_stated_facts%rowtype;
  v_person uuid := kalmex_private.signed_in_person();
  v_earlier uuid;
begin
  perform kalmex_private.require_admin(p_user);
  if kalmex_private.trusted_caller() or v_person is null then
    raise exception 'fact_confirm: the owner or an admin confirms' using errcode = '42501';
  end if;
  perform pg_advisory_xact_lock(hashtextextended('stated_facts:' || p_user::text, 0));
  select * into f from public.kalmex_stated_facts x
  where x.id = p_fact and x.user_id = p_user and x.scope = 'business' for update;
  if f.id is null then
    raise exception 'fact_not_found: not found in this business' using errcode = 'P0002';
  end if;
  if f.status <> 'unconfirmed' then
    raise exception 'fact_not_waiting: this fact does not wait for a confirmation' using errcode = '22023';
  end if;
  -- the value in force that this confirmation ends: recorded on the confirmed fact, so it counts as a change
  select x.id into v_earlier from public.kalmex_stated_facts x
  where x.user_id = p_user and x.status = 'active' and x.scope = 'business' and x.subject = f.subject
    and x.valid_from is not distinct from f.valid_from and x.valid_until is not distinct from f.valid_until
  order by x.stated_at desc limit 1;
  update public.kalmex_stated_facts x set status = 'replaced', replaced_at = now(), replaced_by_id = f.id
  where x.user_id = p_user and x.status = 'active' and x.scope = 'business' and x.subject = f.subject
    and x.valid_from is not distinct from f.valid_from and x.valid_until is not distinct from f.valid_until;
  update public.kalmex_stated_facts x set status = 'active', unconfirmed_reason = null, confirmed_by = v_person,
    confirmed_at = now(), replaces_id = coalesce(v_earlier, x.replaces_id),
    authority = greatest(x.authority, kalmex_private.fact_authority(kalmex_private.fact_member_role(p_user, v_person), false))
  where x.id = f.id;
  return f.id;
end $$;

CREATE FUNCTION kalmex_private.kalmex_fact_correct(p_user uuid, p_fact uuid, p_value text, p_valid_from date DEFAULT NULL::date, p_valid_until date DEFAULT NULL::date) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_person uuid := kalmex_private.signed_in_person();
  v_role text;
  f public.kalmex_stated_facts%rowtype;
  w record;
begin
  if kalmex_private.trusted_caller() or v_person is null then
    raise exception 'fact_correct: a person corrects a fact' using errcode = '42501';
  end if;
  v_role := kalmex_private.fact_member_role(p_user, v_person);
  perform pg_advisory_xact_lock(hashtextextended('stated_facts:' || p_user::text, 0));
  select * into f from public.kalmex_stated_facts x where x.id = p_fact and x.user_id = p_user for update;
  if f.id is null or v_role is null or (f.scope = 'personal' and f.person_id is distinct from v_person)
     or (f.unconfirmed_reason = 'reported' and f.stated_by is distinct from v_person and v_role not in ('owner', 'admin')) then
    raise exception 'fact_not_found: not found in this business' using errcode = 'P0002';
  end if;
  if f.status <> 'active' then
    raise exception 'fact_not_in_force: only a fact in force can be corrected' using errcode = '22023';
  end if;
  if coalesce(btrim(p_value), '') = '' then
    raise exception 'fact_value: write the new value' using errcode = '22023';
  end if;
  -- a member's correction of the owner's or an admin's value waits for them (unconfirmed, in the window)
  select * into w from kalmex_private.fact_write(p_user, v_person, v_role, kalmex_private.fact_person_name(v_person),
      jsonb_build_object('replaces', f.id, 'scope', f.scope, 'shared', f.shared, 'subject', f.subject,
                         'label', f.label, 'value', btrim(p_value), 'category', f.category,
                         'valid_from', coalesce(p_valid_from, f.valid_from), 'valid_until', coalesce(p_valid_until, f.valid_until),
                         'quote', 'Corrected in the Facts window: ' || btrim(p_value), 'source', 'direct'),
      'screen', null, null, now());
  return w.fact_id;
end $$;

CREATE FUNCTION kalmex_private.kalmex_fact_forget_begin(p_user uuid, p_fact uuid) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_person uuid := kalmex_private.signed_in_person();
  f public.kalmex_stated_facts;
begin
  if v_person is null or kalmex_private.trusted_caller() then
    raise exception 'fact_forget: requires a person' using errcode = '42501';
  end if;
  select * into f from public.kalmex_stated_facts x where x.id = p_fact and x.user_id = p_user;
  if not found or not kalmex_private.fact_seen_by(p_user, v_person, f)
     or (f.scope = 'personal' and f.person_id is distinct from v_person) then
    raise exception 'fact_not_found: not found in this business' using errcode = 'P0002';
  end if;
  return kalmex_private.forget_begin(p_user, v_person, array[p_fact]);
end $$;

CREATE FUNCTION kalmex_private.kalmex_fact_forget_facts(p_user uuid, p_forget uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_person uuid := kalmex_private.signed_in_person();
  v_facts uuid[];
begin
  if v_person is null or kalmex_private.trusted_caller() then
    raise exception 'fact_forget: requires a person' using errcode = '42501';
  end if;
  select f.facts into v_facts from kalmex_private.forgets f
  where f.id = p_forget and f.user_id = p_user and f.person_id = v_person and f.state in ('begun', 'scanned');
  if not found then
    raise exception 'fact_forget: forget unavailable' using errcode = '42501';
  end if;
  return coalesce((select jsonb_agg(jsonb_build_object('id',x.id,'status',x.status,'label', x.label, 'value', x.value, 'source_quote', x.source_quote)
                                    order by x.stated_at, x.id)
                   from public.kalmex_stated_facts x where x.user_id = p_user and x.id = any(v_facts)), '[]'::jsonb);
end $$;

CREATE FUNCTION kalmex_private.kalmex_fact_forget_finish(p_user uuid, p_forget uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_person uuid := kalmex_private.signed_in_person();
begin
  if v_person is null or kalmex_private.trusted_caller() then
    raise exception 'fact_forget: requires a person' using errcode = '42501';
  end if;
  return kalmex_private.forget_finish(p_user, v_person, p_forget);
end $$;

CREATE FUNCTION kalmex_private.kalmex_fact_remember(p_user uuid, p_turn uuid, p_facts jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_person uuid := kalmex_private.signed_in_person();
  v_role text;
  t public.kalmex_chat_turns%rowtype;
  f jsonb;
  w record;
  v_out jsonb := '[]'::jsonb;
begin
  if kalmex_private.trusted_caller() or v_person is null then
    raise exception 'fact_remember: a person keeps the facts of their own message' using errcode = '42501';
  end if;
  v_role := kalmex_private.fact_member_role(p_user, v_person);
  select * into t from public.kalmex_chat_turns x where x.id = p_turn and x.user_id = p_user;
  if v_role is null or t.id is null or t.author_id is distinct from v_person then
    raise exception 'fact_turn: not found in this business' using errcode = 'P0002';
  end if;
  if jsonb_typeof(p_facts) <> 'array' or jsonb_array_length(p_facts) = 0 or jsonb_array_length(p_facts) > 20 then
    raise exception 'fact_list: one to twenty facts' using errcode = '22023';
  end if;
  perform pg_advisory_xact_lock(hashtextextended('stated_facts:' || p_user::text, 0));
  -- A delayed extraction or retry must not reactivate a forgotten source.
  if exists (select from public.kalmex_turn_marks m where m.user_id=p_user and m.turn_id=p_turn) then
    raise exception 'fact_turn: unavailable' using errcode='P0002';
  end if;
  -- a person who left the business took their personal facts with them
  delete from public.kalmex_stated_facts x
  where x.user_id = p_user and x.scope = 'personal'
    and not exists (select 1 from public.workspace_members m where m.workspace_id = p_user and m.user_id = x.person_id);
  for f in select value from jsonb_array_elements(p_facts) loop
    if jsonb_typeof(f) <> 'object' or coalesce(btrim(f ->> 'quote'), '') = ''
       or strpos(t.message, f ->> 'quote') = 0 then
      raise exception 'fact_quote: every fact quotes the message word for word' using errcode = '22023';
    end if;
    -- A retry of this source must not create a second pending approval.
    select x.id as fact_id,x.status as fact_status into w from public.kalmex_stated_facts x
      where x.user_id=p_user and x.source_turn_id=t.id and x.status='unconfirmed'
        and x.scope=f->>'scope' and x.subject=f->>'subject'
        and x.label=left(btrim(f->>'label'),200) and x.value=left(btrim(f->>'value'),2000)
        and x.valid_from is not distinct from nullif(f->>'valid_from','')::date
        and x.valid_until is not distinct from nullif(f->>'valid_until','')::date;
    if not found then
      select * into w from kalmex_private.fact_write(p_user, v_person, v_role, kalmex_private.fact_person_name(v_person),
                                                    f, 'chat', t.conversation_id, t.id, t.created_at);
    end if;
    v_out := v_out || jsonb_build_array(jsonb_build_object('id', w.fact_id, 'status', w.fact_status, 'reason',
      (select x.unconfirmed_reason from public.kalmex_stated_facts x where x.id = w.fact_id)));
  end loop;
  return v_out;
end $$;

CREATE FUNCTION kalmex_private.kalmex_fact_undo(p_user uuid, p_fact uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_person uuid := kalmex_private.signed_in_person();
  f public.kalmex_stated_facts%rowtype;
begin
  if v_person is null or kalmex_private.trusted_caller() then
    raise exception 'fact_undo: requires a person' using errcode = '42501';
  end if;
  perform pg_advisory_xact_lock(hashtextextended('stated_facts:' || p_user::text, 0));
  select * into f from public.kalmex_stated_facts x where x.id = p_fact and x.user_id = p_user for update;
  if f.id is null or not kalmex_private.fact_seen_by(p_user, v_person, f)
     or not kalmex_private.fact_may_change(p_user, v_person, p_fact) then
    raise exception 'fact_not_found: not found in this business' using errcode = 'P0002';
  end if;
  if f.status = 'undone' then
    return jsonb_build_object('id', f.id, 'status', 'undone');          -- twice is the same answer
  end if;
  if f.status not in ('active', 'unconfirmed') then
    raise exception 'fact_not_in_force: only a fact that is kept can be undone' using errcode = '22023';
  end if;
  update public.kalmex_stated_facts x set status = 'undone', unconfirmed_reason = null where x.id = f.id;
  return jsonb_build_object('id', f.id, 'status', 'undone');
end $$;

CREATE FUNCTION kalmex_private.kalmex_forget_abort(p_user uuid, p_forget uuid) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_state text;
begin
  if not kalmex_private.trusted_caller() then
    raise exception 'fact_forget: ending a forget is the server''s' using errcode = '42501';
  end if;
  perform pg_advisory_xact_lock_shared(hashtextextended('stated_facts:' || p_user::text, 0));
  update kalmex_private.forgets set state = 'expired'
  where id = p_forget and user_id = p_user and state in ('begun', 'scanned')
  returning state into v_state;
  return v_state is not null;
end $$;

CREATE FUNCTION kalmex_private.kalmex_forget_hide(p_user uuid, p_forget uuid, p_rows jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  f kalmex_private.forgets;
  v_proposed integer;
  v_hidden integer;
begin
  if not kalmex_private.trusted_caller() then
    raise exception 'fact_forget: hiding is the server''s' using errcode = '42501';
  end if;
  if jsonb_typeof(p_rows) is distinct from 'array' or jsonb_array_length(p_rows) > 2000 then
    raise exception 'fact_forget: at most 2000 rows in one call' using errcode = '22023';
  end if;
  -- the shared fact lock: a finish (exclusive) never runs between the state check and the write
  perform pg_advisory_xact_lock_shared(hashtextextended('stated_facts:' || p_user::text, 0));
  select * into f from kalmex_private.forgets x where x.id = p_forget and x.user_id = p_user;
  if not found or f.state <> 'begun' then
    raise exception 'fact_forget: forget unavailable' using errcode = '42501';
  end if;
  v_proposed := jsonb_array_length(p_rows);
  insert into kalmex_private.model_hidden(forget_id, user_id, conversation_id, reader_id, reader, rule)
  select f.id, f.user_id, q.conversation_id, q.id, 'request', r.rule
  from (select distinct (j->>'id')::uuid as id, j->>'rule' as rule
        from jsonb_array_elements(p_rows) j
        where j->>'reader' = 'request' and j->>'rule' in ('R3', 'R4')
          and (j->>'id') ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$') r
  join public.kalmex_requests q on q.id = r.id and q.user_id = f.user_id
  where case r.rule
    when 'R3' then q.created_at > f.first_stated_at
      and exists (select 1 from public.kalmex_stated_facts x
                  where x.user_id = f.user_id and x.id = any(f.facts)
                    and kalmex_private.fact_seen_by(f.user_id, q.author_id, x))
    else exists (select 1 from public.kalmex_stated_facts x
                 where x.user_id = f.user_id and x.id = any(f.facts)
                   and (x.stated_by = q.author_id
                        or (x.scope = 'business'
                            and q.conversation_id in (select kalmex_private.chats_readable_by(f.user_id, f.person_id)))))
  end
  on conflict do nothing;
  get diagnostics v_hidden = row_count;
  return jsonb_build_object('proposed', v_proposed, 'hidden', v_hidden);
end $_$;

CREATE FUNCTION kalmex_private.kalmex_forget_scan_close(p_user uuid, p_forget uuid) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_state text;
begin
  if not kalmex_private.trusted_caller() then
    raise exception 'fact_forget: the scan is the server''s' using errcode = '42501';
  end if;
  perform pg_advisory_xact_lock_shared(hashtextextended('stated_facts:' || p_user::text, 0));
  update kalmex_private.forgets set state = 'scanned'
  where id = p_forget and user_id = p_user and state = 'begun'
  returning state into v_state;
  return v_state is not null;
end $$;

CREATE FUNCTION kalmex_private.kalmex_forget_scan_page_v2(p_user uuid, p_forget uuid, p_after uuid, p_limit integer) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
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

CREATE FUNCTION kalmex_private.kalmex_front_beat(p_user uuid, p_request uuid, p_lease uuid, p_end boolean DEFAULT false) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  s kalmex_private.front_settings;
  v_chat uuid;
  v_state text;
  v_until timestamptz;
begin
  if p_lease is null then
    raise exception 'A beat names its lease' using errcode = '22023';
  end if;
  select q.conversation_id, q.state into v_chat, v_state from public.kalmex_requests q
  where q.id = p_request and q.user_id = p_user;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', v_chat);
  if coalesce(p_end, false) then
    update kalmex_private.front_leases set until = clock_timestamp() - interval '1 second'
    where request_id = p_request and user_id = p_user and token = p_lease;
    return jsonb_build_object('released', found);
  end if;
  select * into s from kalmex_private.front_settings;
  update public.kalmex_requests q set writer_at = now()
  where q.id = p_request and q.user_id = p_user and q.state = 'received'
    and exists (select 1 from kalmex_private.front_leases x where x.request_id = p_request and x.token = p_lease);
  update kalmex_private.front_leases set beat_at = clock_timestamp(),
    until = clock_timestamp() + make_interval(secs => s.lease_seconds)
  where request_id = p_request and user_id = p_user and token = p_lease
  returning until into v_until;
  if not found then
    raise exception 'Another writer holds this request' using errcode = '55000', hint = 'lease';
  end if;
  return jsonb_build_object('until', v_until, 'state', v_state);
end $$;

CREATE FUNCTION kalmex_private.kalmex_front_begin(p_user uuid, p_conversation uuid, p_request uuid, p_message text, p_origin text, p_origin_ref uuid, p_call jsonb, p_holder text DEFAULT NULL::text, p_person uuid DEFAULT NULL::uuid, p_default_cap numeric DEFAULT NULL::numeric) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  r public.kalmex_requests;
  l kalmex_private.front_leases;
  s kalmex_private.front_settings;
  v_origin text := coalesce(nullif(p_origin, ''), 'person');
  v_holder text := left(coalesce(p_holder, ''), 200);
  v_call jsonb := case when p_call = '{}'::jsonb then null else p_call end;   -- an empty call is no call
  v_call_id uuid;
  v_begun jsonb;
  v_got jsonb;
  v_writer text;
  v_token uuid;
  v_gen integer;
  v_reserved boolean;
  v_reserved_usd numeric;
  v_refusal text;
  v_amount numeric;
begin
  if not kalmex_private.trusted_caller() then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  if p_request is null or p_conversation is null then
    raise exception 'A request needs its id and its chat' using errcode = '22023';
  end if;
  if p_default_cap is null or p_default_cap = 'NaN'::numeric or p_default_cap = 'Infinity'::numeric
     or not (p_default_cap > 0) or p_default_cap > 100000 then
    raise exception 'The server names its default month cap: a positive, finite amount' using errcode = '22023';
  end if;
  select * into s from kalmex_private.front_settings;
  if v_call is not null then
    if jsonb_typeof(v_call) <> 'object'
       or exists (select 1 from jsonb_object_keys(v_call) k where k not in ('call_id', 'usd', 'model'))
       or coalesce(v_call ->> 'call_id', '') !~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
       or coalesce(jsonb_typeof(v_call -> 'usd'), '') <> 'number' or not ((v_call ->> 'usd')::numeric > 0)
       or not (coalesce(v_call ->> 'model', '') = any (s.models)) then
      raise exception 'A call names its id, its amount and a model of the routing data, nothing else'
        using errcode = '22023';
    end if;
    v_call_id := (v_call ->> 'call_id')::uuid;
  end if;
  -- a request that exists already (a replay) is locked with its front lease before the chat's lock, and the origin
  -- request is key-shared there; holding the chat's lock this trip waits for no request row again (a row that appeared
  -- since is locked without waiting: 55P03, the role tries again)
  perform 1 from public.kalmex_requests q where q.id = p_request for no key update;
  perform 1 from kalmex_private.front_leases x where x.request_id = p_request for update;
  perform 1 from public.kalmex_requests q where q.id = p_origin_ref and q.user_id = p_user for key share;
  perform pg_advisory_xact_lock(hashtextextended(p_conversation::text, 0));
  -- the person the server names writes this chat and belongs to the business
  if p_person is null
     or not exists (select 1 from public.kalmex_chat_sessions x where x.id = p_conversation and x.user_id = p_user
                      and x.author_id = p_person)
     or not exists (select 1 from public.workspace_members m where m.workspace_id = p_user and m.user_id = p_person) then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  -- a call id that names a ledger row already is only this trip's own replay
  if v_call_id is not null and exists (select 1 from public.kalmex_usage_ledger u where u.id = v_call_id
       and (u.user_id <> p_user or u.build <> 'turn:' || p_request::text or u.status <> 'reserved')) then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  select * into r from public.kalmex_requests q where q.id = p_request for no key update nowait;
  if found then
    if r.user_id <> p_user or r.conversation_id <> p_conversation or r.message <> p_message or r.origin <> v_origin then
      raise exception 'Message identity conflict' using errcode = '23505';
    end if;
    v_begun := jsonb_build_object('replay', true);
  else
    if p_origin_ref is not null and not exists (select 1 from public.kalmex_requests q
        where q.id = p_origin_ref and q.user_id = p_user and q.conversation_id = p_conversation) then
      raise exception 'not found in this business' using errcode = '42501';
    end if;
    v_begun := kalmex_private.kalmex_request_begin(p_user, p_conversation, p_request, p_message, v_origin,
                                                   p_origin_ref) || jsonb_build_object('replay', false);
    select * into r from public.kalmex_requests q where q.id = p_request for no key update nowait;
  end if;
  if r.state = 'received' then
    if v_holder <> '' and exists (select 1 from kalmex_private.front_released x
                                  where x.request_id = r.id and x.holder = v_holder) then
      v_writer := 'released';
    else
      select * into l from kalmex_private.front_leases x where x.request_id = r.id for update nowait;
      if found and l.until > clock_timestamp() then
        if v_holder <> '' and l.holder = v_holder then
          v_writer := 'yours';                     -- the same trip again (its answer was lost): the same lease
          v_token := l.token;
          v_gen := l.generation;
        else
          v_writer := 'alive';
        end if;
      else
        insert into kalmex_private.front_leases (request_id, user_id, token, generation, holder, beat_at, until)
        values (r.id, p_user, gen_random_uuid(), coalesce(l.generation, 0) + 1, v_holder, clock_timestamp(),
                clock_timestamp() + make_interval(secs => s.lease_seconds))
        on conflict (request_id) do update set token = excluded.token, generation = excluded.generation,
          holder = excluded.holder, beat_at = excluded.beat_at, until = excluded.until
        returning token, generation into v_token, v_gen;
        update public.kalmex_requests set writer_at = now() where id = r.id;
        v_writer := 'yours';
      end if;
    end if;
  end if;
  if v_writer = 'yours' and v_call is not null then
    v_amount := least((v_call ->> 'usd')::numeric, s.trip_ceiling_usd);
    v_got := kalmex_private.usage_reserve_own(p_user, v_call_id, 'anthropic', v_call ->> 'model', 'conversation',
      'conversation', 'turn:' || r.id::text, true, v_amount, v_amount, p_default_cap, 600, 1);
    v_reserved := coalesce(v_got ->> 'outcome', '') in ('reserved', 'replay');
    v_refusal := case when v_got ->> 'outcome' = 'paused' then 'month_budget' end;
    if not v_reserved and v_refusal is null then
      raise exception 'The reservation was not confirmed' using errcode = '55000', hint = 'reservation';
    end if;
    if v_reserved then                             -- what the ledger row holds: the role tops up from this
      select u.estimate_usd into v_reserved_usd from public.kalmex_usage_ledger u where u.id = v_call_id;
    end if;
  end if;
  return jsonb_build_object('request_id', r.id, 'seq', r.seq, 'event_seq', v_begun -> 'event_seq', 'state', r.state,
    'replay', coalesce((v_begun ->> 'replay')::boolean, false), 'writer', v_writer, 'lease', v_token,
    'generation', v_gen, 'reserved', v_reserved, 'reserved_usd', v_reserved_usd, 'refusal', v_refusal,
    'received', (select count(*) from public.kalmex_requests q where q.user_id = p_user
                   and q.conversation_id = p_conversation and q.state = 'received' and q.id <> r.id));
end $_$;

CREATE FUNCTION kalmex_private.kalmex_front_release(p_user uuid, p_conversation uuid, p_request uuid, p_holder text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  if p_request is null or p_conversation is null or coalesce(p_holder, '') = '' then
    raise exception 'A release names its chat, its request and its holder' using errcode = '22023';
  end if;
  -- the request, its front lease, then the chat's lock (a leased writer locks the lease
  -- before the chat's lock too, so this release never waits for it under the chat's lock)
  perform 1 from public.kalmex_requests q where q.id = p_request and q.user_id = p_user
    and q.conversation_id = p_conversation for no key update;
  perform 1 from kalmex_private.front_leases x where x.request_id = p_request and x.user_id = p_user for update;
  perform pg_advisory_xact_lock(hashtextextended(p_conversation::text, 0));
  perform kalmex_private.require_chat_access(p_user, 'write', p_conversation);
  if exists (select 1 from public.kalmex_requests q where q.id = p_request
               and (q.user_id <> p_user or q.conversation_id <> p_conversation)) then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  insert into kalmex_private.front_released (request_id, holder, user_id)
  values (p_request, left(p_holder, 200), p_user) on conflict do nothing;
  update kalmex_private.front_leases set until = clock_timestamp() - interval '1 second'
  where request_id = p_request and user_id = p_user and holder = left(p_holder, 200);
  return jsonb_build_object('released', true);
end $$;

CREATE FUNCTION kalmex_private.kalmex_model_choice_inputs(p_user uuid, p_kind text, p_chat uuid, p_models text[]) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_me uuid;
  v_author boolean;
begin
  -- the per-person check, first: a chat the call names is one the person may read (no chat named: nothing to
  -- check); nothing is read before it
  perform kalmex_private.require_chat_access(p_user, 'read', p_chat);
  v_me := kalmex_private.signed_in_person();
  v_author := kalmex_private.model_chat_author(p_user, p_chat);
  return jsonb_build_object(
    'role', kalmex_private.my_role(p_user),
    'chat_author', v_author,
    -- this chat's pick: only its author's own row (the row rule of the table, read here as the person)
    'chat', case when v_author then (
      select s.model from public.kalmex_model_settings s
      where s.user_id = p_user and s.level = 'chat' and s.chat_id = p_chat and s.person_id = v_me
        and s.kind = p_kind) end,
    'person', (select s.model from public.kalmex_model_settings s
               where s.user_id = p_user and s.level = 'person' and s.person_id = v_me and s.kind = p_kind),
    'business', (select s.model from public.kalmex_model_settings s
                 where s.user_id = p_user and s.level = 'business' and s.kind = p_kind),
    -- the names of the business's provider keys that open (never a value, never a hint)
    'keys', coalesce((
      with held as (
        select w.name, exists (
          select 1 from public.ai_provider_health h
          where h.user_id = p_user and w.name = upper(h.provider) || '_API_KEY'
            and (h.state = 'rejected' or (h.state = 'no_credit' and h.at > now() - interval '15 minutes'))) as refused
        from public.workspace_secrets w
        where w.user_id = p_user and w.status = 'ok' and w.name like '%\_API\_KEY')
      select jsonb_agg(held.name order by held.name) from held
      where not held.refused or not exists (select 1 from held o where not o.refused)), '[]'::jsonb),
    -- the providers whose model list was read at least once, and the listed status of the candidate models
    'listed', coalesce((select jsonb_agg(distinct m.provider) from public.ai_provider_models m
                        where m.user_id = p_user), '[]'::jsonb),
    'lists', coalesce((select jsonb_agg(jsonb_build_array(m.provider, m.model, m.status) order by m.provider, m.model)
                       from public.ai_provider_models m
                       where m.user_id = p_user and m.model = any (coalesce(p_models, '{}'::text[]))), '[]'::jsonb),
    -- the models the conversation's begin trip accepts while the list is kept
    'answer_models', case when p_kind = 'conversation' then
      (select to_jsonb(f.models) from kalmex_private.front_settings f where f.id) end);
end $$;

COMMENT ON FUNCTION kalmex_private.kalmex_model_choice_inputs(p_user uuid, p_kind text, p_chat uuid, p_models text[]) IS 'The inputs of services/ai/selection.py resolve for one kind, as the signed-in person may read them (a named chat only when the person may read it), in one round trip.';

CREATE FUNCTION kalmex_private.kalmex_model_measurements(p_user uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.require_workspace_access(p_user);
  return (with measured as (
    select model, jsonb_build_object('status', 'measured', 'calls', count(*),
      'median_seconds', percentile_cont(0.5) within group (order by extract(epoch from settled_at - reserved_at)),
      'median_usd', percentile_cont(0.5) within group (order by cost_usd)) figures
    from public.kalmex_usage_ledger
    where user_id = p_user and model <> '' and status = 'settled' and basis = 'measured'
      and settled_at >= reserved_at and units ? 'output_tokens'
    group by model
  )
  select coalesce(jsonb_object_agg(m.id, coalesce(measured.figures,
      jsonb_build_object('status','not_measured_yet'))), '{}'::jsonb)
  from kalmex_private.front_settings f cross join lateral unnest(f.models) m(id)
  left join measured on measured.model = m.id where f.id);
end $$;

CREATE FUNCTION kalmex_private.kalmex_model_retired_move_v2(p_user uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_server boolean;
  v_moved integer;
begin
  -- first and unconditional: the server, else an owner or admin of this business (anyone else: 42501)
  if not kalmex_private.trusted_caller() then
    perform kalmex_private.require_role(p_user, 'admin');
  end if;
  v_server := kalmex_private.trusted_caller();
  -- every setting on a model the business's own provider list marks retired (written only by the server's list store),
  -- cleared and noted in one statement; a person's own picks (person and chat levels) only by the server; a setting
  -- changed to another model in between does not match and stays
  with gone as (
    delete from public.kalmex_model_settings s
    using public.ai_provider_models r
    where s.user_id = p_user and r.user_id = p_user and r.model = s.model and r.status = 'retired'
      and (v_server or s.level = 'business')
    returning s.level, s.person_id, s.chat_id, s.kind, s.model, r.provider
  ), noted as (
    insert into public.kalmex_model_moves (user_id, level, person_id, chat_id, kind, model, provider)
    select p_user, g.level, g.person_id, g.chat_id, g.kind, g.model, g.provider from gone g
    returning 1
  )
  select count(*) into v_moved from noted;
  return jsonb_build_object('moved', v_moved);
end $$;

COMMENT ON FUNCTION kalmex_private.kalmex_model_retired_move_v2(p_user uuid) IS 'Moves the model setting off the models the business''s provider lists mark retired, one notice each: every level for the server, the business default only for an owner or admin, nobody else.';

CREATE FUNCTION kalmex_private.kalmex_pause_name(p_user uuid) RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select kalmex_private.fact_person_name(s.paused_by)
  from public.kalmex_agent_settings s
  join public.workspace_members m on m.workspace_id = s.user_id and m.user_id = s.paused_by
  where s.user_id = p_user and s.paused
$$;

CREATE FUNCTION kalmex_private.kalmex_pick_model(p_user uuid, p_chat uuid, p_kind text, p_model text, p_previous text) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  me uuid := kalmex_private.signed_in_person();
begin
  perform kalmex_private.require_chat_access(p_user, 'write', p_chat);
  if me is null or not kalmex_private.model_chat_author(p_user, p_chat) then
    raise insufficient_privilege;
  end if;

  insert into public.kalmex_model_settings(user_id, level, person_id, kind, model)
    values (p_user, 'person', me, p_kind, p_model)
    on conflict on constraint kalmex_model_settings_one do update set model = excluded.model;

  insert into public.kalmex_model_settings(user_id, level, person_id, chat_id, kind, model)
    values (p_user, 'chat', me, p_chat, p_kind, p_model)
    on conflict on constraint kalmex_model_settings_one do update set model = excluded.model;

  -- Never overwrite an explicit pick. Leave other people, other kinds and
  -- deleted chats alone. The normal resolver still checks each saved model.
  insert into public.kalmex_model_settings(user_id, level, person_id, chat_id, kind, model)
    select p_user, 'chat', me, d.id, p_kind, coalesce(last_used.model, p_previous)
    from public.kalmex_chat_directory d
    join public.kalmex_chat_sessions c on c.user_id = d.user_id and c.id = d.id
    left join lateral (
      select split_part(case p_kind when 'conversation' then r.routing->>'conversation'
                                    when 'jobs' then r.routing#>>'{work,model}' end, '@', 1) as model
      from public.kalmex_requests r
      where r.user_id = p_user and r.conversation_id = d.id and r.author_id = me
        and case p_kind when 'conversation' then r.routing->>'conversation'
                        when 'jobs' then r.routing#>>'{work,model}' end is not null
      order by r.seq desc limit 1
    ) last_used on true
    where d.user_id = p_user and d.author_id = me and d.id <> p_chat
      and (d.user_id, d.id) not in (select * from kalmex_private.trash_hidden_chats(false))
      and not exists (select from public.kalmex_model_settings s where s.user_id = p_user
                      and s.chat_id = d.id and s.person_id = me and s.kind = p_kind)
      and coalesce(last_used.model, p_previous) ~ '^[A-Za-z0-9][A-Za-z0-9._:/_-]{0,119}$'
    on conflict on constraint kalmex_model_settings_one do nothing;
  return true;
end $_$;

CREATE FUNCTION kalmex_private.kalmex_profile_save(p_workspace uuid, p_patch jsonb) RETURNS void
    LANGUAGE plpgsql
    SET search_path TO ''
    AS $$
declare
  g record;
  f record;
begin
  perform kalmex_private.require_admin(p_workspace);
  if jsonb_typeof(p_patch) is distinct from 'object' then
    raise exception 'invalid profile patch' using errcode = '22023';
  end if;
  insert into public.kalmex_business_profile (user_id) values (p_workspace) on conflict do nothing;
  perform 1 from public.kalmex_business_profile where user_id = p_workspace for update;
  for g in select * from jsonb_each(p_patch) loop
    if not kalmex_private.business_profile_valid(g.value, kalmex_private.business_profile_schema(g.key)) then
      raise exception 'invalid profile group' using errcode = '22023';
    end if;
    if jsonb_typeof(g.value) = 'array' then
      perform kalmex_private.profile_set_field(p_workspace, g.key, g.value, 'owner');
    else
      for f in select * from jsonb_each(g.value) loop
        perform kalmex_private.profile_set_field(p_workspace, g.key || '.' || f.key, f.value, 'owner');
      end loop;
    end if;
  end loop;
end $$;

CREATE FUNCTION kalmex_private.kalmex_rate_hit(p_user uuid, p_window_seconds integer DEFAULT 60) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_seconds integer := greatest(1, least(coalesce(p_window_seconds, 60), 3600));
  v_start timestamptz := to_timestamp(floor(extract(epoch from now()) / v_seconds) * v_seconds);
  v_person text := coalesce(kalmex_private.signed_in_person()::text, 'server');
  v_business integer;
  v_own integer;
begin
  insert into kalmex_private.rate_counts as r (bucket, window_start, hits)
  values ('w:' || p_user::text, v_start, 1)
  on conflict (bucket, window_start) do update set hits = r.hits + 1
  returning r.hits into v_business;
  insert into kalmex_private.rate_counts as r (bucket, window_start, hits)
  values ('p:' || v_person || ':' || p_user::text, v_start, 1)
  on conflict (bucket, window_start) do update set hits = r.hits + 1
  returning r.hits into v_own;
  return jsonb_build_object('business', v_business, 'person', v_own, 'window_seconds', v_seconds,
                            'resets_in', ceil(extract(epoch from (v_start + make_interval(secs => v_seconds) - now()))));
end $$;

CREATE FUNCTION kalmex_private.kalmex_recover_document(p_user uuid, p_document uuid, p_restore boolean DEFAULT false) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare gone timestamptz; chat uuid; author uuid; shared timestamptz;
begin
 perform kalmex_private.require_workspace_access(p_user);
 select s.deleted_at,s.conversation_id,d.author_id,d.shared_at into gone,chat,author,shared
 from public.kalmex_conversation_sources s join public.kalmex_chat_directory d
 on d.id=s.conversation_id and d.user_id=s.user_id
 where s.user_id=p_user and s.id=p_document for update of s,d;
 if not found then raise exception 'not found in this business' using errcode='42501'; end if;
 if p_restore then
  if ((shared is null and author=kalmex_private.signed_in_person()) or
      (shared is not null and kalmex_private.my_role(p_user) in ('owner','admin'))) is not true then
   raise exception 'not found in this business' using errcode='42501';
  end if;
 else
  perform kalmex_private.require_chat_access(p_user,'write',chat);
 end if;
 if p_restore and gone<=now()-interval '30 days' then raise exception 'restore expired' using errcode='22023'; end if;
 update public.kalmex_conversation_sources set deleted_at=case when p_restore then null else coalesce(deleted_at,now()) end
 where user_id=p_user and id=p_document;
end $$;

CREATE FUNCTION kalmex_private.kalmex_recovery_expire(p_user uuid) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare n integer;
begin
 insert into public.kalmex_chat_blob_cleanup(user_id,path)
 select distinct s.user_id,'sources/'||s.user_id||'/'||s.sha256
 from public.kalmex_conversation_sources s where s.user_id=p_user and s.deleted_at<=now()-interval '30 days'
 and not exists(select 1 from public.kalmex_conversation_sources keep where keep.user_id=s.user_id and keep.sha256=s.sha256
 and (keep.deleted_at is null or keep.deleted_at>now()-interval '30 days')) on conflict do nothing;
 delete from public.kalmex_conversation_sources where user_id=p_user and deleted_at<=now()-interval '30 days';
 get diagnostics n=row_count;
 return n;
end $$;

CREATE FUNCTION kalmex_private.kalmex_request_answer(p_user uuid, p_request uuid, p_answer jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  r public.kalmex_requests;
begin
  if p_answer is null or jsonb_typeof(p_answer) <> 'object' or coalesce(btrim(p_answer ->> 'text'), '') = '' then
    raise exception 'An answer needs its kind and its words' using errcode = '22023';
  end if;
  -- the writer class is never taken from a caller
  if coalesce(p_answer ->> 'written_by', 'conversation') <> 'conversation' then
    raise exception 'An answer here is the conversation''s' using errcode = '22023';
  end if;
  r := kalmex_private.request_for_write(p_user, p_request);
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  return kalmex_private.request_answer_core(p_user, p_request, p_answer);
end $$;

CREATE FUNCTION kalmex_private.kalmex_request_begin(p_user uuid, p_conversation uuid, p_request uuid, p_message text, p_origin text, p_origin_ref uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  r public.kalmex_requests;
  v_origin text := coalesce(nullif(p_origin, ''), 'person');
  v_author uuid;
  v_person uuid;
  v_seq bigint;
  v_event bigint;
  v_stale uuid;
  v_writer text;
begin
  if p_request is null or p_conversation is null then
    raise exception 'A request needs its id and its chat' using errcode = '22023';
  end if;
  -- the request itself (a replay updates it) and the origin request (key share: the new
  -- request and its event name it) before the chat's lock
  perform 1 from public.kalmex_requests q where q.id = p_request for no key update;
  perform 1 from public.kalmex_requests q where q.id = p_origin_ref and q.user_id = p_user for key share;
  perform pg_advisory_xact_lock(hashtextextended(p_conversation::text, 0));
  select * into r from public.kalmex_requests q where q.id = p_request;
  if found then
    if r.user_id <> p_user or r.conversation_id <> p_conversation or r.message <> p_message or r.origin <> v_origin then
      raise exception 'Message identity conflict' using errcode = '23505';
    end if;
    -- The same message again (the screen's outbox sends it again when it got no answer). Its first begin may have been
    -- stored while its reply was lost, so no writer was ever started: a request still waiting for its words is taken
    -- over here when no writer saved to it since it was taken (live_at, the 0.3 s saves and 5 s heartbeat) within 3 s
    -- of being taken, or none saved for 12 s ('yours': the caller starts the one writer). A writer that saves is
    -- 'alive'; one taken less than 3 s ago that has not saved yet is 'pending' (the caller asks to be sent again).
    -- Under the chat's lock, so two replays never both take it; the one answer of the request is the record's anyway.
    if r.state = 'received' then
      v_writer := case
        when r.live_at is not null and r.live_at >= r.writer_at and r.live_at > now() - interval '12 seconds' then 'alive'
        when r.writer_at > now() - interval '3 seconds' then 'pending'
        else 'yours' end;
      if v_writer = 'yours' then
        update public.kalmex_requests set writer_at = now() where id = r.id;
      end if;
    end if;
    return jsonb_build_object('replay', true, 'request_id', r.id, 'seq', r.seq, 'state', r.state, 'writer', v_writer);
  end if;
  if exists (select 1 from public.kalmex_chat_turns t where t.id = p_request) then
    raise exception 'Message identity conflict' using errcode = '23505';
  end if;
  select s.author_id into v_author from public.kalmex_chat_sessions s where s.id = p_conversation and s.user_id = p_user;
  if not found then
    raise exception 'Conversation unavailable' using errcode = '42501';
  end if;
  v_person := coalesce(kalmex_private.signed_in_person(), v_author);
  if v_person is null then
    raise exception 'A request needs its author' using errcode = '42501';
  end if;
  if v_origin not in ('person', 'retry') then
    raise exception 'A request comes from a person or a retry' using errcode = '22023';
  end if;
  if (v_origin = 'person') <> (p_origin_ref is null) then
    raise exception 'A retry names the request it belongs to' using errcode = '22023';
  end if;
  if p_origin_ref is not null and not exists (select 1 from public.kalmex_requests q
      where q.id = p_origin_ref and q.user_id = p_user and q.conversation_id = p_conversation) then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  -- a request whose writer is gone (nothing saved for 45 s: the words or the 5 s heartbeat) no longer holds the chat:
  -- it failed, its turn says so and the screen offers Retry. A row locked right now has a writer after all (it is
  -- answering it): it is skipped, never waited for, since that writer takes the chat's lock after its row (the other
  -- order would deadlock)
  for v_stale in select q.id from public.kalmex_requests q
      where q.conversation_id = p_conversation and q.user_id = p_user and q.state = 'received'
        and greatest(q.live_at, q.writer_at) < now() - interval '45 seconds'
      for no key update skip locked loop
    update public.kalmex_requests set state = 'failed', finished_at = now(), live_part = null, live_text = null,
      failure = jsonb_build_object('code', 'writer_gone', 'plain_key', 'failed')
    where id = v_stale;
    perform kalmex_private.request_mirror(p_user, v_stale, null, null);
    perform kalmex_private.request_event_append(p_user, p_conversation, v_stale, 'request.state',
      jsonb_build_object('state', 'failed', 'failure', jsonb_build_object('code', 'writer_gone', 'plain_key', 'failed')));
  end loop;
  if (select count(*) from public.kalmex_requests q where q.conversation_id = p_conversation and q.state = 'received') >= 4 then
    raise exception 'busy' using errcode = '53400', hint = 'busy';
  end if;
  select coalesce(max(q.seq), 0) + 1 into v_seq from public.kalmex_requests q where q.conversation_id = p_conversation;
  insert into public.kalmex_chat_turns (id, user_id, conversation_id, message, status, author_id)
  values (p_request, p_user, p_conversation, p_message, 'working', v_person);
  insert into public.kalmex_requests (id, user_id, conversation_id, author_id, seq, origin, origin_ref, message)
  values (p_request, p_user, p_conversation, v_person, v_seq, v_origin, p_origin_ref, p_message);
  v_event := kalmex_private.request_event_append(p_user, p_conversation, p_request, 'request.received',
    jsonb_build_object('author_id', v_person, 'message', kalmex_private.event_text(p_message), 'origin', v_origin,
                       'origin_ref', p_origin_ref, 'request_seq', v_seq));
  -- the state and whether an earlier request of the chat still waits for its words and is alive (saved to in the last
  -- 45 s), so the writer needs no second read before it starts
  return jsonb_build_object('request_id', p_request, 'seq', v_seq, 'event_seq', v_event, 'state', 'received',
    'writer', 'yours',
    'earlier_waiting', exists (select 1 from public.kalmex_requests q
      where q.conversation_id = p_conversation and q.user_id = p_user and q.state = 'received' and q.seq < v_seq
        and greatest(q.live_at, q.writer_at) > now() - interval '45 seconds'));
end $$;

CREATE FUNCTION kalmex_private.kalmex_request_fail(p_user uuid, p_request uuid, p_failure jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  r public.kalmex_requests;
  v_code text := coalesce(nullif(p_failure ->> 'code', ''), 'failed');
begin
  if v_code !~ '^[a-z][a-z0-9_]{0,63}$' then
    v_code := 'failed';
  end if;
  r := kalmex_private.request_for_write(p_user, p_request);
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  if r.state = 'failed' then
    return jsonb_build_object('replay', true, 'request_id', r.id, 'state', r.state);
  end if;
  if r.state <> 'received' then
    raise exception 'This request already ended (%)', r.state using errcode = '55000';
  end if;
  update public.kalmex_requests set state = 'failed', finished_at = now(), live_part = null, live_text = null,
    failure = jsonb_build_object('code', v_code, 'plain_key',
      case when coalesce(p_failure ->> 'plain_key', '') ~ '^[a-z][a-z0-9_.]{0,63}$' then p_failure ->> 'plain_key' else 'failed' end),
    timing = timing || case when jsonb_typeof(p_failure -> 'timing') = 'object' then p_failure -> 'timing' else '{}'::jsonb end
  where id = r.id
  returning * into r;
  perform kalmex_private.request_mirror(p_user, r.id, left(p_failure ->> 'text', 2000),
    case when jsonb_typeof(p_failure -> 'turn_metrics') = 'object' then p_failure -> 'turn_metrics' end);
  perform kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'request.state',
    jsonb_build_object('state', r.state, 'failure', r.failure));
  return jsonb_build_object('request_id', r.id, 'state', r.state);
end $_$;

CREATE FUNCTION kalmex_private.kalmex_request_fail(p_user uuid, p_request uuid, p_failure jsonb, p_lease uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  r public.kalmex_requests;
  v_code text := coalesce(nullif(p_failure ->> 'code', ''), 'failed');
begin
  if v_code !~ '^[a-z][a-z0-9_]{0,63}$' then
    v_code := 'failed';
  end if;
  r := kalmex_private.request_for_front(p_user, p_request, p_lease);
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  if r.state = 'failed' then
    return jsonb_build_object('replay', true, 'request_id', r.id, 'state', r.state);
  end if;
  if r.state <> 'received' then
    raise exception 'This request already ended (%)', r.state using errcode = '55000';
  end if;
  update public.kalmex_requests set state = 'failed', finished_at = now(), live_part = null, live_text = null,
    failure = jsonb_build_object('code', v_code, 'plain_key',
      case when coalesce(p_failure ->> 'plain_key', '') ~ '^[a-z][a-z0-9_.]{0,63}$' then p_failure ->> 'plain_key' else 'failed' end),
    timing = timing || case when jsonb_typeof(p_failure -> 'timing') = 'object' then p_failure -> 'timing' else '{}'::jsonb end
  where id = r.id
  returning * into r;
  perform kalmex_private.request_mirror(p_user, r.id, left(p_failure ->> 'text', 2000),
    case when jsonb_typeof(p_failure -> 'turn_metrics') = 'object' then p_failure -> 'turn_metrics' end);
  perform kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'request.state',
    jsonb_build_object('state', r.state, 'failure', r.failure));
  return jsonb_build_object('request_id', r.id, 'state', r.state);
end $_$;

CREATE FUNCTION kalmex_private.kalmex_request_live(p_user uuid, p_request uuid, p_part text, p_text text, p_by text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_chat uuid;
  v_state text;
begin
  if p_part is distinct from 'answer' then
    raise exception 'The live part is the answer' using errcode = '22023';
  end if;
  if p_by is null or p_by <> 'conversation' then
    raise exception 'Live words are the conversation''s' using errcode = '22023';
  end if;
  select q.conversation_id into v_chat from public.kalmex_requests q where q.id = p_request and q.user_id = p_user;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', v_chat);
  update public.kalmex_requests q set live_part = p_part, live_text = left(coalesce(p_text, ''), 200000), live_at = now()
  where q.id = p_request and q.user_id = p_user
    and q.state = 'received' and q.outcome is null
  returning q.state into v_state;
  return jsonb_build_object('saved', v_state is not null, 'state', v_state);
end $$;

CREATE FUNCTION kalmex_private.kalmex_request_live(p_user uuid, p_request uuid, p_part text, p_text text, p_by text, p_lease uuid, p_attempt integer DEFAULT NULL::integer) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  r public.kalmex_requests;
  v_gen integer;
  v_state text;
begin
  if p_part is distinct from 'answer' then
    raise exception 'The live part is the answer' using errcode = '22023';
  end if;
  if p_by is null or p_by <> 'conversation' then
    raise exception 'Leased live words are the conversation''s' using errcode = '22023';
  end if;
  if p_attempt is not null and p_attempt not between 1 and 3 then
    raise exception 'An attempt is 1 to 3' using errcode = '22023';
  end if;
  r := kalmex_private.request_for_front(p_user, p_request, p_lease);
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  select l.generation into v_gen from kalmex_private.front_leases l where l.request_id = r.id;
  update public.kalmex_requests q set live_part = p_part, live_text = left(coalesce(p_text, ''), 200000), live_at = now(),
    live_attempt = p_attempt, live_generation = v_gen
  where q.id = p_request and q.user_id = p_user and q.state = 'received' and q.outcome is null
    and not (q.live_generation is not distinct from v_gen and coalesce(q.live_attempt, 0) > coalesce(p_attempt, 0))
  returning q.state into v_state;
  return jsonb_build_object('saved', v_state is not null, 'state', v_state);
end $$;

CREATE FUNCTION kalmex_private.kalmex_request_note_v2(p_user uuid, p_request uuid, p_lease uuid, p_type text, p_data jsonb, p_event_id uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_chat uuid;
  v_seq bigint;
begin
  if p_event_id is null then
    raise exception 'A note names its id' using errcode = '22023';
  end if;
  if p_type is distinct from 'request.charged' then
    raise exception 'This event is written only by its own function' using errcode = '22023';
  end if;
  if p_lease is null then
    raise exception 'A note names its lease' using errcode = '22023';
  end if;
  if p_data is null or jsonb_typeof(p_data) <> 'object' or pg_column_size(p_data) > 8192 then
    raise exception 'A note is an object under 8 KB' using errcode = '22023';
  end if;
  select q.conversation_id into v_chat from public.kalmex_requests q
  where q.id = p_request and q.user_id = p_user;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', v_chat);
  perform pg_advisory_xact_lock(hashtextextended(v_chat::text, 0));
  select i.seq into v_seq from kalmex_private.request_event_ids i
  where i.conversation_id = v_chat and i.event_id = p_event_id and i.user_id = p_user;
  if found then
    return jsonb_build_object('seq', v_seq, 'replay', true);       -- the first ask landed: nothing more is written
  end if;
  if not exists (select 1 from kalmex_private.front_leases x
                 where x.request_id = p_request and x.user_id = p_user and x.token = p_lease
                   and x.until > clock_timestamp()) then
    raise exception 'Another writer holds this request' using errcode = '55000', hint = 'lease';
  end if;
  v_seq := kalmex_private.request_event_append(p_user, v_chat, p_request, p_type, p_data);
  insert into kalmex_private.request_event_ids (conversation_id, event_id, user_id, seq)
  values (v_chat, p_event_id, p_user, v_seq);
  return jsonb_build_object('seq', v_seq);
end $$;

COMMENT ON FUNCTION kalmex_private.kalmex_request_note_v2(p_user uuid, p_request uuid, p_lease uuid, p_type text, p_data jsonb, p_event_id uuid) IS 'kalmex_request_note with the caller''s own id: asked again it writes once and answers the first seq.';

CREATE FUNCTION kalmex_private.kalmex_request_outcome_v4(p_user uuid, p_request uuid, p_outcome jsonb, p_lease uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  r public.kalmex_requests;
  v_outcome text := p_outcome ->> 'outcome';
  v_answer jsonb;
  v_owned text[] := array['work', 'conversation', 'chosen', 'dropped'];
begin
  if p_outcome is null or jsonb_typeof(p_outcome) <> 'object' then
    raise exception 'An outcome is an object' using errcode = '22023';
  end if;
  select * into r from public.kalmex_requests q where q.id = p_request and q.user_id = p_user;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  -- the per-person check, first: before anything else of the chat is read or locked
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  if r.outcome is null and r.routing ?| v_owned then
    raise exception 'This request''s routing was written by someone other than its writer' using errcode = '55000',
      hint = 'routing';
  end if;
  if v_outcome is null or v_outcome not in ('answer', 'ask', 'cannot') then
    raise exception 'An outcome is answer, ask or cannot' using errcode = '22023';
  end if;
  r := kalmex_private.request_for_front(p_user, p_request, p_lease);
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  v_answer := (case when jsonb_typeof(p_outcome -> 'answer') = 'object' then p_outcome -> 'answer' else '{}'::jsonb end)
    || jsonb_build_object('kind', v_outcome, 'written_by', 'conversation')
    -- the outcome's own fields, as given (a null inside routing, "front null", is kept)
    || (select coalesce(jsonb_object_agg(x.key, x.value), '{}'::jsonb) from jsonb_each(p_outcome) x
        where x.key in ('basis', 'routing', 'timing', 'turn_metrics') and jsonb_typeof(x.value) <> 'null');
  if coalesce(btrim(v_answer ->> 'text'), '') = '' then
    raise exception 'An answer needs its kind and its words' using errcode = '22023';
  end if;
  return kalmex_private.request_answer_core(p_user, p_request, v_answer);
end $$;

CREATE FUNCTION kalmex_private.kalmex_request_output_put(p_user uuid, p_request uuid, p_output jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  r public.kalmex_requests;
  o public.kalmex_request_outputs;
  v_id uuid;
  v_result uuid;
  v_revision uuid;
  v_uuid constant text := '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$';
begin
  if p_output is null or jsonb_typeof(p_output) <> 'object' then
    raise exception 'An output states its kind and title' using errcode = '22023';
  end if;
  r := kalmex_private.request_for_write(p_user, p_request);
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  v_id := case when coalesce(p_output ->> 'id', '') ~* v_uuid then (p_output ->> 'id')::uuid else gen_random_uuid() end;
  select * into o from public.kalmex_request_outputs x where x.id = v_id;
  if found then
    if o.user_id <> p_user or o.request_id <> r.id then
      raise exception 'not found in this business' using errcode = '42501';
    end if;
    return to_jsonb(o) || jsonb_build_object('replay', true);
  end if;
  if p_output ? 'result_id' and p_output ->> 'result_id' is not null then
    select x.id into v_result from public.kalmex_chat_results x
    where coalesce(p_output ->> 'result_id', '') ~* v_uuid and x.id = (p_output ->> 'result_id')::uuid
      and x.user_id = p_user and x.conversation_id = r.conversation_id;
    if v_result is null then
      raise exception 'not found in this business' using errcode = '42501';
    end if;
  end if;
  if p_output ? 'revision_of' and p_output ->> 'revision_of' is not null then
    select x.id into v_revision from public.kalmex_request_outputs x
    where coalesce(p_output ->> 'revision_of', '') ~* v_uuid and x.id = (p_output ->> 'revision_of')::uuid
      and x.user_id = p_user and x.conversation_id = r.conversation_id;
    if v_revision is null then
      raise exception 'not found in this business' using errcode = '42501';
    end if;
  end if;
  insert into public.kalmex_request_outputs (id, user_id, request_id, conversation_id, author_id, kind,
    title, result_id, revision_of)
  values (v_id, p_user, r.id, r.conversation_id, r.author_id, coalesce(p_output ->> 'kind', 'document'),
    left(btrim(p_output ->> 'title'), 200), v_result, v_revision)
  returning * into o;
  if v_result is not null then
    update public.kalmex_chat_results set details = details || jsonb_build_object('request_id', r.id, 'request_seq', r.seq)
    where id = v_result and user_id = p_user;

    insert into public.kalmex_result_requests (result_id, user_id, conversation_id, request_id, request_seq)
    values (v_result, p_user, r.conversation_id, r.id, r.seq)
    on conflict (result_id) do update
      set request_id = excluded.request_id, request_seq = excluded.request_seq,
          conversation_id = excluded.conversation_id
      where excluded.request_seq < kalmex_result_requests.request_seq
        and excluded.user_id = kalmex_result_requests.user_id;
  end if;
  perform kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'output.added', jsonb_build_object(
    'output_id', o.id, 'kind', o.kind, 'title', o.title, 'result_id', o.result_id,
    'revision_of', o.revision_of));
  return to_jsonb(o);
end $_$;

COMMENT ON FUNCTION kalmex_private.kalmex_request_output_put(p_user uuid, p_request uuid, p_output jsonb) IS 'An output of a request (kalmex_request_output_add with the stop rule); nothing after a stop.';

CREATE FUNCTION kalmex_private.kalmex_request_receipt_record(p_user uuid, p_conversation uuid, p_request uuid, p_job uuid, p_approval uuid, p_key text, p_entry jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_author uuid;
  q public.kalmex_requests;
  k public.kalmex_agent_receipts;
  v_status text := p_entry ->> 'status';
  v_detail jsonb := coalesce(p_entry -> 'detail', '{}'::jsonb);
begin
  if p_entry is null or jsonb_typeof(p_entry) <> 'object' or jsonb_typeof(v_detail) <> 'object' then
    raise exception 'A receipt needs its entry' using errcode = '22023';
  end if;
  if v_detail ? 'answer' then
    raise exception 'A receipt never holds answer text' using errcode = '22023';
  end if;
  select d.author_id into v_author from public.kalmex_chat_directory d where d.id = p_conversation and d.user_id = p_user;
  if v_author is null then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  select * into q from public.kalmex_requests x where x.id = p_request and x.user_id = p_user and x.conversation_id = p_conversation;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  insert into public.kalmex_agent_receipts as r (user_id, conversation_id, turn_id, job_id, approval_id, author_id,
    outcome_key, part, action, kind, status, summary, detail, request_id)
  values (p_user, p_conversation, q.id, p_job, p_approval, v_author, p_key,
    left(coalesce(p_entry ->> 'part', ''), 300), left(coalesce(p_entry ->> 'action', ''), 200),
    p_entry ->> 'kind', v_status, left(coalesce(p_entry ->> 'summary', ''), 2000), v_detail, q.id)
  on conflict (user_id, outcome_key) do update
     set status = excluded.status, summary = excluded.summary, detail = excluded.detail,
         approval_id = coalesce(excluded.approval_id, r.approval_id), job_id = coalesce(excluded.job_id, r.job_id),
         updated_at = now()
   where r.conversation_id = excluded.conversation_id and r.request_id = excluded.request_id
     and (r.status in ('waiting_approval', 'running', 'paused', 'asked') or r.status = excluded.status)
  returning * into k;
  if k.id is null then
    select * into k from public.kalmex_agent_receipts x where x.user_id = p_user and x.outcome_key = p_key;
    if k.request_id is distinct from q.id then
      raise exception 'not found in this business' using errcode = '42501';
    end if;
    return to_jsonb(k);
  end if;
  if k.kind <> 'read' then
    perform kalmex_private.request_event_append(p_user, p_conversation, q.id, 'receipt.recorded', jsonb_build_object(
      'receipt_id', k.id, 'kind', k.kind, 'action', k.action,
      'summary', left(k.summary, 500),
      'told', case when jsonb_typeof(p_entry -> 'told') = 'object' then p_entry -> 'told'
                   else jsonb_build_object('outcome', k.detail ->> 'outcome', 'state', k.status) end,
      'allowed_by', k.detail -> 'allowed_by',
      'cost_usd', case when jsonb_typeof(p_entry -> 'cost_usd') = 'number' then p_entry -> 'cost_usd' end));
  end if;
  return to_jsonb(k);
end $$;

CREATE FUNCTION kalmex_private.kalmex_request_routing_add(p_user uuid, p_request uuid, p_routing jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  r public.kalmex_requests;
begin
  if p_routing is null or jsonb_typeof(p_routing) <> 'object' or p_routing = '{}'::jsonb
     or pg_column_size(p_routing) > 2048 then
    raise exception 'Routing is an object of new keys' using errcode = '22023';
  end if;
  r := kalmex_private.request_for_write(p_user, p_request);
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  if exists (select 1 from jsonb_object_keys(p_routing) k where r.routing ? k) then
    raise exception 'A request''s routing is written once' using errcode = '55000', hint = 'routing';
  end if;
  update public.kalmex_requests set routing = routing || p_routing where id = r.id;
  return jsonb_build_object('request_id', r.id);
end $$;

CREATE FUNCTION kalmex_private.kalmex_save_spend_cap(p_user uuid, p_cap numeric) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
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

CREATE FUNCTION kalmex_private.kalmex_usage_summary(p_user uuid, p_default_cap numeric) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public'
    AS $$
declare
  v_period date := (date_trunc('month', now() at time zone 'UTC'))::date;
  v_spent numeric;
  v_reserved numeric;
  v_cap numeric;
  v_custom boolean;
begin
  select m.spent, m.reserved into v_spent, v_reserved from kalmex_private.usage_month(p_user, v_period) m;
  select monthly_cap_usd is not null, coalesce(monthly_cap_usd, p_default_cap) into v_custom, v_cap
  from (select (select monthly_cap_usd from kalmex_spend_caps where user_id = p_user) as monthly_cap_usd) c;
  return jsonb_build_object(
    'period', v_period, 'spent_usd', round(v_spent, 6), 'reserved_usd', round(v_reserved, 6),
    'cap_usd', v_cap, 'cap_is_default', not coalesce(v_custom, false),
    'paused_jobs', (select count(*) from kalmex_jobs where user_id = p_user and status = 'waiting'
                    and paused_at >= v_period::timestamp at time zone 'UTC'),
    'estimated_usd', (select round(coalesce(sum(cost_usd), 0), 6) from kalmex_usage_ledger
                      where user_id = p_user and period = v_period and basis = 'estimated'),
    'calls', (select count(*) from kalmex_usage_ledger where user_id = p_user and period = v_period),
    'by_feature', coalesce((select jsonb_agg(f order by f.cost_usd desc) from (
        select feature, round(coalesce(sum(cost_usd), 0), 6) as cost_usd, count(*) as calls
        from kalmex_usage_ledger where user_id = p_user and period = v_period
        group by feature order by 2 desc limit 20) f), '[]'::jsonb),
    'by_provider', coalesce((select jsonb_agg(p order by p.cost_usd desc) from (
        select provider, round(coalesce(sum(cost_usd), 0), 6) as cost_usd, count(*) as calls
        from kalmex_usage_ledger where user_id = p_user and period = v_period
        group by provider) p), '[]'::jsonb));
end $$;

CREATE FUNCTION kalmex_private.kalmex_vault_put(p_user uuid, p_name text, p_ciphertext text, p_nonce text, p_master text, p_hint text DEFAULT NULL::text, p_lookup text DEFAULT NULL::text) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.require_admin(p_user);
  if p_name like 'conn:%' and not kalmex_private.trusted_caller() then     -- an account's tokens: the connection functions only
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  insert into public.workspace_secrets as s (user_id, name, ciphertext, nonce, key_id, hint, lookup_hash, status,
                                             updated_at, updated_by)
  values (p_user, p_name, p_ciphertext, p_nonce, p_master, p_hint, p_lookup, 'ok', now(), kalmex_private.signed_in_person())
  on conflict (user_id, name) do update
    set ciphertext = excluded.ciphertext, nonce = excluded.nonce, key_id = excluded.key_id, hint = excluded.hint,
        lookup_hash = excluded.lookup_hash, status = 'ok', updated_at = now(), updated_by = excluded.updated_by;
end $$;

CREATE FUNCTION kalmex_private.kalmex_vault_values(p_user uuid, p_names text[] DEFAULT NULL::text[]) RETURNS TABLE(name text, ciphertext text, nonce text, key_id text, status text)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select s.name, s.ciphertext, s.nonce, s.key_id, s.status
  from public.workspace_secrets s
  where s.user_id = p_user and (p_names is null or s.name = any(p_names))
  order by s.name
$$;

CREATE FUNCTION kalmex_private.kalmex_worker_settings(p_user uuid) RETURNS text[]
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.require_workspace_access(p_user);
  return (
    with active as (
      select configured_names from kalmex_private.worker_heartbeats where seen_at > now() - interval '120 seconds'
    )
    select case when bool_and(configured_names is not null) then
      array(select name from active cross join lateral unnest(configured_names) as setting(name)
            group by name having count(*) = (select count(*) from active) order by name)
    end from active
  );
end $$;

CREATE FUNCTION kalmex_private.keep_an_owner() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  if exists (select 1 from public.workspaces w where w.id = old.workspace_id)
     and exists (select 1 from auth.users u where u.id = old.user_id)
     and not exists (select 1 from public.workspace_members m
                     where m.workspace_id = old.workspace_id and m.role = 'owner') then
    raise exception 'a business needs at least one owner' using errcode = '23514';
  end if;
  return null;
end $$;

CREATE FUNCTION kalmex_private.keep_chat_author() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO ''
    AS $$
begin
  if new.author_id is distinct from old.author_id then
    raise exception 'the author of a chat cannot change' using errcode = '42501';
  end if;
  return new;
end $$;

CREATE FUNCTION kalmex_private.keep_draft_attempt() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO ''
    AS $$
begin
  return old;
end $$;

CREATE FUNCTION kalmex_private.keep_recoverable_blob() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
 if new.path like 'sources/%' and exists(select 1 from public.kalmex_conversation_sources s
   where s.user_id=new.user_id and s.sha256=split_part(new.path,'/',3)
   and (s.deleted_at is null or s.deleted_at>now()-interval '30 days')) then
  return null;
 end if;
 return new;
end $$;

CREATE FUNCTION kalmex_private.keep_result_author() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO ''
    AS $$
begin
  if new.author_id is distinct from old.author_id or new.job_id is distinct from old.job_id
     or new.conversation_id is distinct from old.conversation_id or new.answer is distinct from old.answer
     or new.inputs is distinct from old.inputs then
    raise exception 'a saved result cannot be rewritten' using errcode = '42501';
  end if;
  return new;
end $$;

CREATE FUNCTION kalmex_private.keep_tenant_key() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO ''
    AS $$
begin
  raise exception 'a row cannot move to another business' using errcode = '42501';
end $$;

COMMENT ON FUNCTION kalmex_private.keep_tenant_key() IS 'Refuses an UPDATE that changes a row''s tenant key (its trigger''s WHEN clause decides).';

CREATE FUNCTION kalmex_private.ledger_provider_of_model() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_provider text;
begin
  if new.provider in ('anthropic', 'openai', 'google') and coalesce(new.model, '') <> '' then
    select x.provider into v_provider from kalmex_private.provider_prefixes x
     where left(new.model, length(x.prefix)) = x.prefix order by length(x.prefix) desc limit 1;
    if v_provider is not null then
      new.provider := v_provider;
    end if;
  end if;
  return new;
end $$;

CREATE FUNCTION kalmex_private.link_fact_sources(ws uuid, target uuid, who uuid, sources jsonb) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  parents uuid[];
  direct_ids uuid[];
  inherited uuid[];
begin
  if jsonb_typeof(sources) is distinct from 'object' then return; end if;
  select array_agg(distinct v::uuid) filter (where k = 'fact'),
         array_agg(distinct v::uuid) filter (where k in ('request','turn'))
    into direct_ids, parents
  from jsonb_each(sources) s(k,a)
  cross join lateral jsonb_array_elements_text(case when jsonb_typeof(a)='array' then a else '[]' end) x(v)
  where v ~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$';
  if parents is null and direct_ids is null then return; end if;
  -- An outcome may already own the chat lock. Never wait here for a
  -- forget which needs that lock to finish.
  if not pg_try_advisory_xact_lock_shared(hashtextextended('stated_facts:' || ws::text, 0)) then
    raise exception 'Fact sources changed, retry' using errcode = '40001';
  end if;
  if parents is not null then
    -- Only inherit from readable parents. A guessed id in another
    -- person's private chat cannot be used to test what they read.
    select array_agg(distinct p.id) into parents from public.kalmex_chat_turns p
    where p.user_id = ws and p.id = any(parents)
      and (p.author_id = who or p.conversation_id in (select kalmex_private.chats_readable_by(ws,who)));
    select array_agg(distinct id) into inherited from (
      select t.fact_id as id from kalmex_private.fact_trail t where t.user_id=ws
        and t.reader_id=any(parents)
      union all
      select f.id from public.kalmex_stated_facts f where f.user_id=ws and f.source_turn_id=any(parents)
    ) linked;
  end if;
  if direct_ids is not null then
    perform kalmex_private.fact_trail_add(ws,target,'request',who,direct_ids);
  end if;
  -- A shared answer can be visible without permission to read the
  -- underlying fact. Inherit only through the verified parents above.
  if inherited is not null then
    insert into kalmex_private.fact_trail(user_id,fact_id,reader_id,reader,read_by)
      select ws,x.id,target,'request',who from public.kalmex_stated_facts x
      where x.user_id=ws and x.id=any(inherited)
    on conflict do nothing;
  end if;
  -- A read may straddle finish. A deleted fact has no trail row left.
  -- Propagate the finished hide itself, including to a colleague's work.
  insert into kalmex_private.model_hidden(forget_id,user_id,conversation_id,reader_id,reader,rule)
  select f.id, ws, q.conversation_id, target, 'request', 'R2'
    from kalmex_private.forgets f join public.kalmex_requests q on q.user_id=ws and q.id=target
    where f.user_id=ws and f.state='done' and (f.facts && direct_ids or exists (
      select 1 from kalmex_private.model_hidden h where h.user_id=ws and h.forget_id=f.id
        and h.reader_id=any(parents) and h.rule <> 'R5'))
  on conflict do nothing;
end $_$;

CREATE FUNCTION kalmex_private.link_forget_question() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  who uuid;
begin
  select author_id into who from public.kalmex_requests where id=new.request_id and user_id=new.user_id;
  perform kalmex_private.link_fact_sources(new.user_id,new.request_id,who,
    jsonb_build_object('fact',jsonb_path_query_array(new.notes,'$[*].forget_confirm[*].ids[*]')));
  return new;
end $_$;

CREATE FUNCTION kalmex_private.link_request_sources() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.link_fact_sources(new.user_id,new.id,new.author_id,new.routing->'model_sources');
  -- No private ids in routing, event replay, exports or the size-limited answer notes.
  new.routing := (new.routing - 'model_sources') || '{"fact_links":1}'::jsonb;
  return new;
end $$;

CREATE FUNCTION kalmex_private.live_audience(p_business uuid, p_audience text, p_blind text, p_chat uuid, p_row jsonb, p_gone boolean) RETURNS TABLE(person_id uuid, sees boolean)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  with chat as (
    select d.author_id, d.shared_at is not null as shared
    from public.kalmex_chat_directory d
    where p_audience = 'chat' and not p_gone and d.id = p_chat and d.user_id = p_business
    union all
    select kalmex_private.live_uuid(p_row ->> 'author_id'), coalesce(p_row ->> 'shared_at', '') <> ''
    where p_audience = 'chat' and p_gone
  ), members as (
    select m.user_id, m.role from public.workspace_members m where m.workspace_id = p_business
  ), readers as (
    select distinct m.user_id from members m join chat c on m.user_id = c.author_id or c.shared
  )
  select m.user_id, true from members m where p_audience = 'business' or (p_audience = 'owners' and m.role = 'owner')
  union all
  select r.user_id, not p_gone from readers r
  union all
  select m.user_id, false from members m
  where p_audience = 'chat' and p_blind = 'admins' and not p_gone and m.role in ('owner', 'admin')
    and exists (select 1 from chat) and m.user_id not in (select r.user_id from readers r)
$$;

CREATE FUNCTION kalmex_private.live_note_write(p_business uuid, p_source text, p_row jsonb, p_gone boolean) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_touched text := coalesce(current_setting('kalmex.live_touched', true), '') || p_business::text;
  b uuid;
  s record;
  r record;
  v_chat uuid;
  v_ref uuid;
  v_seq bigint;
begin
  for b in select distinct kalmex_private.live_uuid(x) from unnest(string_to_array(v_touched, ',')) x
           where kalmex_private.live_uuid(x) is not null order by 1 loop
    perform 1 from public.workspaces w where w.id = b for key share;
  end loop;
  for b in select distinct kalmex_private.live_uuid(x) from unnest(string_to_array(v_touched, ',')) x
           where kalmex_private.live_uuid(x) is not null order by 1 loop
    perform pg_advisory_xact_lock(hashtextextended('live:' || b::text, 0));
  end loop;
  -- a business that is gone or deleted gets no notes (nobody can read them)
  if not exists (select 1 from public.workspaces w where w.id = p_business and w.deleted_at is null) then
    return;
  end if;
  for s in select ls.kind, ls.ref, ls.chat, k.audience, k.blind
           from kalmex_private.live_sources ls join kalmex_private.live_kinds k on k.kind = ls.kind
           where ls.source = p_source order by ls.kind loop
    v_chat := case when s.chat is not null and not p_gone then kalmex_private.live_uuid(p_row ->> s.chat) end;
    v_ref := kalmex_private.live_uuid(case when s.ref like 'data.%' then p_row -> 'data' ->> substr(s.ref, 6)
                                           else p_row ->> s.ref end);
    for r in select a.person_id, a.sees
             from kalmex_private.live_audience(p_business, s.audience, s.blind, v_chat, p_row, p_gone) a
             order by a.person_id loop
      -- the person's next number, read and written under the business's note lock
      select m.seq + 1 into v_seq from kalmex_private.live_marks m
      where m.user_id = p_business and m.person_id = r.person_id;
      v_seq := coalesce(v_seq, 1);
      insert into kalmex_private.live_marks (user_id, person_id, seq, at) values (p_business, r.person_id, v_seq, now())
      on conflict (user_id, person_id) do update set seq = excluded.seq, at = excluded.at;
      insert into public.kalmex_live_notes (user_id, person_id, seq, kind, ref, chat)
      values (p_business, r.person_id, v_seq, s.kind, case when r.sees then v_ref end, case when r.sees then v_chat end);
    end loop;
  end loop;
end $$;

COMMENT ON FUNCTION kalmex_private.live_note_write(p_business uuid, p_source text, p_row jsonb, p_gone boolean) IS 'The only writer of notes and marks, at commit, under the business''s note lock (the leaf lock, taken last).';

CREATE FUNCTION kalmex_private.live_registry_note_trigger() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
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

CREATE FUNCTION kalmex_private.live_touch() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
declare
  v_business uuid;
  v_seen text := coalesce(pg_catalog.current_setting('kalmex.live_touched', true), '');
begin
  if tg_table_name = 'workspace_members' then
    if tg_op = 'DELETE' then
      v_business := old.workspace_id;
    else
      v_business := new.workspace_id;
    end if;
  elsif tg_op = 'DELETE' then
    v_business := old.user_id;
  else
    v_business := new.user_id;
  end if;
  if v_business is not null and pg_catalog.strpos(v_seen, v_business::text) = 0 then
    perform pg_catalog.set_config('kalmex.live_touched', v_seen || v_business::text || ',', true);
  end if;
  return null;
end $$;

CREATE FUNCTION kalmex_private.live_uuid(p text) RETURNS uuid
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $_$
  select case when p ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' then p::uuid end
$_$;

CREATE FUNCTION kalmex_private.local_day(p_at timestamp with time zone, p_zone text) RETURNS date
    LANGUAGE plpgsql STABLE
    SET search_path TO ''
    AS $$
begin
  if p_at is null then return null; end if;
  begin
    return (p_at at time zone coalesce(p_zone, 'UTC'))::date;
  exception when others then   -- this server has no data for the zone: the UTC day
    return (p_at at time zone 'UTC')::date;
  end;
end $$;

CREATE FUNCTION kalmex_private.mark_fact_turns(f kalmex_private.forgets, moment timestamp with time zone, question uuid) RETURNS void
    LANGUAGE sql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
  insert into public.kalmex_turn_marks(user_id,conversation_id,turn_id,role,kind,fact_id,forget_id,label,at,by)
  select distinct f.user_id,h.conversation_id,h.reader_id,
    case when h.reader_id=x.source_turn_id then 'source' else 'request' end,
    case when f.kind='erase' then 'erased' else 'forgotten' end,x.id,f.id,
    -- The fallback extractor can use the statement itself as its label. Never preserve that text.
    case when strpos(lower(x.label),lower(btrim(x.value)))>0
           or lower(btrim(x.label))=lower(btrim(x.source_quote))
           or lower(btrim(x.label))=lower(left(btrim(x.value),120))
         then '' else left(x.label,200) end,moment,f.person_id
  from public.kalmex_stated_facts x
  join kalmex_private.model_hidden h on h.user_id=x.user_id and h.forget_id=f.id
  left join public.kalmex_request_answers a on a.user_id=x.user_id and a.request_id=h.reader_id
  where x.user_id=f.user_id and x.id=any(f.facts) and
    ((h.rule='R1' and x.source_turn_id=h.reader_id)
     or (h.rule='R2' and (f.kind='erase' or h.reader_id=question)
         and jsonb_path_query_array(a.notes,'$[*].forget_confirm[*].ids[*]') ? x.id::text))
  on conflict (turn_id,role,fact_id) do update set
    kind=excluded.kind, at=excluded.at, by=excluded.by, forget_id=excluded.forget_id;
$_$;

CREATE FUNCTION kalmex_private.may_read_source_file(p_name text) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select kalmex_private.own_source_file(p_name, false) or exists (
      select 1 from public.kalmex_conversation_sources s
      where s.user_id in (select w from kalmex_private.my_workspaces() w)
        and p_name = 'sources/' || s.user_id || '/' || s.sha256
        and s.made_in is not null and s.deleted_at is null
        and s.conversation_id in (select kalmex_private.readable_chats()))
$$;

CREATE FUNCTION kalmex_private.memory_hidden_note(p_user uuid, p_chat uuid) RETURNS bigint
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_seq bigint;
begin
  select coalesce(max(e.seq), 0) + 1 into v_seq from public.kalmex_request_events e where e.conversation_id = p_chat;
  insert into public.kalmex_request_events(user_id, conversation_id, seq, request_id, type, data)
  values (p_user, p_chat, v_seq, null, 'memory.hidden', jsonb_build_object('code', 'forgotten'));
  return v_seq;
end $$;

CREATE FUNCTION kalmex_private.mind_card_replaced() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  update public.kalmex_chat_approvals x
     set status = 'rejected', decided_at = now(), result = jsonb_build_object('replaced_by', new.id)
   where x.id = (new.payload ->> 'replaces')::uuid and x.id <> new.id and x.user_id = new.user_id
     and x.conversation_id = new.conversation_id and x.author_id = new.author_id
     and x.kind = 'mind.act' and x.status = 'pending';
  return null;
end $$;

CREATE FUNCTION kalmex_private.mind_charge() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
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

CREATE FUNCTION kalmex_private.mind_job_key_goes() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  delete from kalmex_private.mind_job_keys where job_id = new.id;
  return null;
end $$;

CREATE FUNCTION kalmex_private.model_chat_affected(p_user uuid, p_chat uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select exists (
    select 1 from kalmex_private.model_hidden h
    where h.user_id = p_user and h.conversation_id = p_chat
      and case when h.reader = 'request' then kalmex_private.model_request_hidden(p_user, h.reader_id)
               else kalmex_private.model_is_hidden(p_user, h.reader, h.reader_id) end
  )
$$;

CREATE FUNCTION kalmex_private.model_chat_author(p_workspace uuid, p_chat uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select p_chat is not null and exists (
    select 1 from public.kalmex_chat_directory d
    where d.id = p_chat and d.user_id = p_workspace and d.author_id = kalmex_private.signed_in_person())
$$;

CREATE FUNCTION kalmex_private.model_is_hidden(p_user uuid, p_reader text, p_id uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select exists (select 1 from kalmex_private.model_hidden h
    join kalmex_private.forgets f on f.id = h.forget_id and f.user_id = h.user_id
    where h.user_id = p_user and h.reader = p_reader and h.reader_id = p_id and f.state = 'done')
$$;

CREATE FUNCTION kalmex_private.model_request_hidden(p_user uuid, p_id uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select exists (select 1 from kalmex_private.model_hidden h
    join kalmex_private.forgets f on f.id = h.forget_id and f.user_id = h.user_id
    where h.user_id = p_user and h.reader = 'request' and h.reader_id = p_id and f.state = 'done')
$$;

CREATE FUNCTION kalmex_private.model_settings_stamp() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  new.updated_at := now();
  new.updated_by := kalmex_private.signed_in_person();
  return new;
end $$;

CREATE FUNCTION kalmex_private.my_admin_workspace_people() RETURNS TABLE(workspace_id uuid, person_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER ROWS 40
    SET search_path TO ''
    AS $$
  select m.workspace_id, m.user_id
  from public.workspace_members m
  where m.workspace_id in (select kalmex_private.my_admin_workspaces())
$$;

COMMENT ON FUNCTION kalmex_private.my_admin_workspace_people() IS 'The members (business, person) of the businesses in which the signed-in person is an owner or admin, narrowed to the requested business. For row rules: the signed-in role cannot read workspace_members itself.';

CREATE FUNCTION kalmex_private.my_admin_workspaces() RETURNS SETOF uuid
    LANGUAGE sql STABLE SECURITY DEFINER ROWS 4
    SET search_path TO ''
    AS $$
  select m.workspace_id
  from public.workspace_members m join public.workspaces w on w.id = m.workspace_id
  where m.user_id = kalmex_private.signed_in_person()
    and w.deleted_at is null
    and kalmex_private.role_rank(m.role) >= 2
    and (kalmex_private.requested_workspace() is null
         or m.workspace_id = kalmex_private.requested_workspace())
    and kalmex_private.second_step_ok(m.workspace_id, m.role)
$$;

CREATE FUNCTION kalmex_private.my_role(p_workspace uuid) RETURNS text
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select m.role from public.workspace_members m join public.workspaces w on w.id = m.workspace_id
  where m.workspace_id = p_workspace and m.user_id = kalmex_private.signed_in_person() and w.deleted_at is null
    and kalmex_private.second_step_ok(m.workspace_id, m.role)
$$;

CREATE FUNCTION kalmex_private.my_workspaces() RETURNS SETOF uuid
    LANGUAGE sql STABLE SECURITY DEFINER ROWS 4
    SET search_path TO ''
    AS $$
  select m.workspace_id
  from public.workspace_members m join public.workspaces w on w.id = m.workspace_id
  where m.user_id = kalmex_private.signed_in_person()
    and w.deleted_at is null
    and (kalmex_private.requested_workspace() is null
         or m.workspace_id = kalmex_private.requested_workspace())
    and kalmex_private.second_step_ok(m.workspace_id, m.role)
$$;

CREATE FUNCTION kalmex_private.note_address_change() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_now timestamptz := clock_timestamp();
  v_since timestamptz;
  v_alert uuid;
begin
  -- an address nobody confirmed was never this person's
  if coalesce(old.email, '') = '' or old.email_confirmed_at is null then
    return null;
  end if;
  insert into kalmex_private.account_address_changes (person_id, old_address, new_address, changed_at)
  values (new.id, old.email, coalesce(new.email, ''), v_now);
  delete from kalmex_private.account_address_changes c
  where not exists (select 1 from kalmex_private.account_address_changes n
                    where n.person_id = c.person_id and n.changed_at > v_now - interval '30 days');
  if kalmex_private.address_may_return(new.id, old.email, new.email) then
    -- what was added to the account since the last day's first sign-in goes too: the change came from one of them
    select least(min(s.created_at), v_now - interval '10 minutes') into v_since
    from auth.sessions s where s.user_id = new.id and s.created_at > v_now - interval '1 day';
    insert into kalmex_private.account_alerts (person_id, kind, code_hash, sent_to, session_started_at)
    values (new.id, 'address_changed', kalmex_private.unknown_code_hash(), old.email, v_since) returning id into v_alert;
  end if;
  insert into kalmex_private.account_mails (person_id, kind, sent_to, alert_id, details)
  values (new.id, 'email-changed', old.email, v_alert,
          jsonb_build_object('new_address', coalesce(new.email, ''), 'at', v_now));
  return null;
end $$;

CREATE FUNCTION kalmex_private.note_person_had_business() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  insert into kalmex_private.person_had_business (person_id) values (new.user_id) on conflict do nothing;
  return new;
end $$;

CREATE FUNCTION kalmex_private.notify_fact_chats(ws uuid, changes uuid[]) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  chat uuid;
  deadline timestamptz := clock_timestamp()+interval '5 seconds';
begin
  for chat in select distinct h.conversation_id from kalmex_private.model_hidden h
              where h.user_id=ws and h.forget_id=any(changes) order by 1 loop
    while not pg_try_advisory_xact_lock(hashtextextended(chat::text,0)) loop
      if clock_timestamp() >= deadline then
        raise exception 'Chat busy, retry' using errcode='40001';
      end if;
      perform pg_sleep(0.025);
    end loop;
    perform kalmex_private.memory_hidden_note(ws,chat);
  end loop;
end $$;

CREATE FUNCTION kalmex_private.one_account_only() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform 1 from kalmex_private.sign_up_rule r where r.only_first for update;
  if found and exists (select 1 from auth.users) then
    raise exception 'This Kalmex already has its owner. New accounts are closed.' using errcode = 'PT403';
  end if;
  return new;
end $$;

CREATE FUNCTION kalmex_private.open_items(p_user uuid) RETURNS TABLE(id uuid, kind text, chat_id uuid, request_id uuid, title text, email boolean, since_at timestamp with time zone, expires_at timestamp with time zone)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    SET jit TO 'off'
    AS $$
  with me as materialized (select kalmex_private.signed_in_person() as id),
  chats as materialized (select c.id from me cross join lateral
    kalmex_private.chats_readable_by(p_user, me.id) c(id)),
  waiting as (
    select a.id, 'approval'::text as kind, a.conversation_id, a.turn_id,
           case when q.routing -> 'tainted' = 'false'::jsonb
                  and q.routing -> 'outside' is distinct from 'true'::jsonb then a.title end,
           a.kind = 'email.send', a.created_at, a.expires_at
    from public.kalmex_chat_approvals a
    join chats c on c.id = a.conversation_id
    left join public.kalmex_requests q on q.id = a.turn_id and q.user_id = a.user_id
    where a.user_id = p_user and a.author_id = (select id from me)
      and a.status = 'pending' and a.expires_at > now()
      and not kalmex_private.model_request_hidden(p_user, q.id)
      and not kalmex_private.model_is_hidden(p_user, 'turn', a.turn_id)
    union all
    select r.id, 'not_confirmed', r.conversation_id, coalesce(r.request_id, r.turn_id),
           null, false, coalesce(r.updated_at, r.created_at), null
    from public.kalmex_agent_receipts r
    join chats c on c.id = r.conversation_id
    left join public.kalmex_chat_approvals a on a.id = r.approval_id and a.user_id = r.user_id
    where r.user_id = p_user and r.author_id = (select id from me)
      and r.kind in ('send', 'post', 'pay', 'money', 'record', 'schedule', 'delete', 'notify')
      and r.status in ('done', 'failed')
      and (r.detail ->> 'outcome' = 'unknown' or r.detail ->> 'reason_code' = 'uncertain')
      and (a.id is null or a.status in ('approved', 'failed'))
      and not exists (
        select 1 from public.kalmex_agent_receipts newer
        where newer.user_id = r.user_id and newer.approval_id = r.approval_id
          and (coalesce(newer.updated_at, newer.created_at), newer.id) >
              (coalesce(r.updated_at, r.created_at), r.id)
      )
      and not kalmex_private.model_request_hidden(p_user, coalesce(r.request_id, r.turn_id))
      and not kalmex_private.model_is_hidden(p_user, 'turn', r.turn_id)
  )
  select * from waiting
  order by 8 nulls last, (kind = 'not_confirmed') desc, 7, 1
$$;

CREATE FUNCTION kalmex_private.own_chats() RETURNS SETOF uuid
    LANGUAGE plpgsql STABLE SECURITY DEFINER ROWS 100
    SET search_path TO ''
    AS $$
declare
  v_me uuid := kalmex_private.signed_in_person();
  v_workspace uuid;
begin
  for v_workspace in select w from kalmex_private.my_workspaces() w loop
    return query select c.id from kalmex_private.chats_readable(v_workspace, v_me, false) c where c.author_id = v_me;
  end loop;
end $$;

CREATE FUNCTION kalmex_private.own_source_file(p_name text, p_alone boolean) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select exists (
      select 1 from public.kalmex_conversation_sources s
      where s.user_id in (select w from kalmex_private.my_workspaces() w)
        and p_name = 'sources/' || s.user_id || '/' || s.sha256
        and s.deleted_at is null and s.conversation_id in (select kalmex_private.own_chats()))
    and not (p_alone and exists (
      select 1 from public.kalmex_conversation_sources s
      left join public.kalmex_chat_directory d on d.user_id = s.user_id and d.id = s.conversation_id
      where s.user_id in (select w from kalmex_private.my_workspaces() w)
        and p_name = 'sources/' || s.user_id || '/' || s.sha256
        and d.author_id is distinct from kalmex_private.signed_in_person()))
$$;

CREATE FUNCTION kalmex_private.password_try(p_account text, p_valid boolean) RETURNS boolean
    LANGUAGE sql SECURITY DEFINER
    SET search_path TO ''
    AS $$
  insert into kalmex_private.password_attempts as a (account_hash, window_start, attempts)
  values (p_account, now(), case when p_valid then 0 else 1 end)
  on conflict (account_hash) do update
  set attempts = case when a.window_start <= now() - interval '15 minutes' then excluded.attempts
                      else a.attempts + excluded.attempts end,
      window_start = case when a.window_start <= now() - interval '15 minutes' then now() else a.window_start end
  where a.window_start <= now() - interval '15 minutes' or a.attempts < 10
  returning true
$$;

CREATE FUNCTION kalmex_private.profile_before_write() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO ''
    AS $$
declare
  expected text := nullif(current_setting('request.headers', true), '')::jsonb ->> 'x-profile-version';
begin
  if tg_op = 'UPDATE' and expected is not null
     and current_setting('kalmex.profile_checked', true) is distinct from new.user_id::text then
    if (expected = 'empty' and old.sources <> '{}'::jsonb)
       or (expected <> 'empty' and old.updated_at is distinct from nullif(expected, 'empty')::timestamptz) then
      raise exception 'profile changed' using errcode = 'PT409';
    end if;
    perform set_config('kalmex.profile_checked', new.user_id::text, true);
  end if;
  if new.services @> '[{"price_unit":"from"}]'::jsonb then
    new.services := kalmex_private.profile_services_current(new.services);
  end if;
  return new;
end $$;

CREATE FUNCTION kalmex_private.profile_services_current(items jsonb) RETURNS jsonb
    LANGUAGE sql IMMUTABLE STRICT
    SET search_path TO ''
    AS $$
  select coalesce(jsonb_agg(case when item->>'price_unit' = 'from'
    then item || '{"price_unit":"per job","starting_price":"yes"}'::jsonb
    else item end order by position), '[]'::jsonb)
  from jsonb_array_elements(items) with ordinality as entries(item, position)
$$;

CREATE FUNCTION kalmex_private.profile_set_field(p_workspace uuid, p_field text, p_value jsonb, p_source text) RETURNS void
    LANGUAGE plpgsql
    SET search_path TO ''
    AS $_$
declare
  v_group text := split_part(p_field, '.', 1);
  v_field text := nullif(split_part(p_field, '.', 2), '');
  v_set_at timestamptz := clock_timestamp();
begin
  if v_group = 'services' and p_source is distinct from 'owner' then
    raise exception 'the list of what the business sells is written only on the approval of an owner or an admin'
      using errcode = '42501';
  end if;
  if not kalmex_private.business_profile_valid(p_value, kalmex_private.business_profile_field(p_field)) then
    raise exception 'invalid profile field or value' using errcode = '22023';
  end if;
  execute format(
    'update public.kalmex_business_profile set %1$I = %2$s,
       sources = sources || jsonb_build_object($2, jsonb_build_object(''source'', $3, ''set_at'', $4)),
       updated_at = $4, updated_by = kalmex_private.signed_in_person()
     where user_id = $5',
    v_group, case when v_field is null then '$1' else format('jsonb_set(%I, array[%L], $1)', v_group, v_field) end
  ) using p_value, p_field, p_source, v_set_at, p_workspace;
end $_$;

CREATE FUNCTION kalmex_private.protect_deleted_item() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO ''
    AS $$
begin
 if current_user in ('authenticated','anon') and
 (old.deleted_at is not null or new.deleted_at is distinct from old.deleted_at) then
  raise exception 'use the recovery action' using errcode='42501';
 end if;
 return new;
end $$;

CREATE FUNCTION kalmex_private.question_forgotten(ws uuid, notes jsonb) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $_$
  select exists (
    select 1 from kalmex_private.forgets f
    where f.user_id=ws and f.state='done' and cardinality(f.roots)>0 and
      jsonb_path_query_array(notes,'$[*].forget_confirm[*].ids[*]') ?| f.facts::text[])
$_$;

CREATE FUNCTION kalmex_private.question_receipt(data jsonb) RETURNS jsonb
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $$
  select data || jsonb_build_object('form',null,'cannot',null,'option','','outputs','[]'::jsonb,'links','[]'::jsonb) ||
    jsonb_build_object('text','A saved fact was forgotten','text_chars',length('A saved fact was forgotten'),
                       'notes','[]'::jsonb)
$$;

CREATE FUNCTION kalmex_private.rate_take(p_bucket text, p_window_seconds integer, p_limit integer) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_seconds integer := greatest(1, least(coalesce(p_window_seconds, 60), 86400));
  v_start timestamptz := to_timestamp(floor(extract(epoch from now()) / v_seconds) * v_seconds);
  v_hits integer;
begin
  insert into kalmex_private.rate_counts as r (bucket, window_start, hits)
  values (p_bucket, v_start, 1)
  on conflict (bucket, window_start) do update set hits = r.hits + 1
  returning r.hits into v_hits;
  return v_hits <= p_limit;
end $$;

CREATE FUNCTION kalmex_private.readable_chats() RETURNS SETOF uuid
    LANGUAGE plpgsql STABLE SECURITY DEFINER ROWS 200
    SET search_path TO ''
    AS $$
declare
  v_me uuid := kalmex_private.signed_in_person();
  v_workspace uuid;
begin
  for v_workspace in select w from kalmex_private.my_workspaces() w loop
    return query select c.id from kalmex_private.chats_readable(v_workspace, v_me, false) c;
  end loop;
end $$;

CREATE FUNCTION kalmex_private.record_insert_only() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  if tg_op = 'DELETE' and current_setting('kalmex.chat_erase', true) = old.conversation_id::text
     and exists (
       select 1 from public.kalmex_chat_trash t where (t.user_id, t.chat_id) = (old.user_id, old.conversation_id)
         and t.erase_started_at is not null and t.erased_at is null
     ) then
    return old;
  end if;
  if tg_op = 'UPDATE' then
    if tg_table_name='kalmex_request_answers' then
      if kalmex_private.question_forgotten(old.user_id,old.notes)
         and new.text='A saved fact was forgotten' and new.notes='[{"forgotten":true}]' and new.links='[]'
         and new.form is null and new.cannot is null and new.option=''
         and (to_jsonb(new) - array['text','notes','links','form','cannot','option']) =
             (to_jsonb(old) - array['text','notes','links','form','cannot','option']) then
        return new;
      end if;
    elsif tg_table_name='kalmex_request_events' then
      if old.type='request.received' and new.data=jsonb_set(old.data,'{message}','null')
         and (to_jsonb(new)-'data')=(to_jsonb(old)-'data')
         and exists (select 1 from kalmex_private.forget_removals r
                     where r.request_id=old.request_id and r.user_id=old.user_id
                       and r.transaction_id=pg_current_xact_id()) then
        return new;
      end if;
      if old.type='answer.committed' and kalmex_private.question_forgotten(old.user_id,old.data->'notes')
         and new.data=kalmex_private.question_receipt(old.data)
         and (to_jsonb(new)-'data')=(to_jsonb(old)-'data') then
        return new;
      end if;
    end if;
    raise exception '% rows are never changed', tg_table_name using errcode = '42501';
  end if;
  if tg_table_name = 'kalmex_request_events' then
    if exists (select 1 from public.kalmex_chat_sessions s where s.id = old.conversation_id)
       and (old.request_id is null or exists (select 1 from public.kalmex_requests q where q.id = old.request_id)) then
      raise exception 'events are removed only with their chat' using errcode = '42501';
    end if;
  elsif exists (select 1 from public.kalmex_requests q where q.id = old.request_id) then
    raise exception '% rows are removed only with their request', tg_table_name using errcode = '42501';
  end if;
  return old;
end $$;

CREATE FUNCTION kalmex_private.refresh_zone_names() RETURNS void
    LANGUAGE plpgsql
    SET search_path TO ''
    AS $$
begin
  -- Serialize refreshes without blocking Usage readers.
  lock table kalmex_private.zone_names in share row exclusive mode;
  delete from kalmex_private.zone_names;
  insert into kalmex_private.zone_names (name)
    select name from pg_catalog.pg_timezone_names;
end $$;

CREATE FUNCTION kalmex_private.refuse_named_workspace() RETURNS void
    LANGUAGE plpgsql STABLE
    SET search_path TO ''
    AS $$
begin
  if kalmex_private.requested_workspace() is not null then
    raise exception 'workspace access denied: the job worker''s own function serves no single business'
      using errcode = '42501';
  end if;
end $$;

CREATE FUNCTION kalmex_private.refused_action_event() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  insert into kalmex_private.action_events(user_id,conversation_id,author_id,personal,kind,request_id)
  select q.user_id,q.conversation_id,q.author_id,true,'refused',q.id
    from public.kalmex_requests q cross join jsonb_array_elements(new.notes) n
    cross join lateral jsonb_array_elements(case when jsonb_typeof(n->'refusals')='array'
                                                then n->'refusals' else '[]' end) r
    where q.user_id=new.user_id and q.id=new.request_id and n->>'key'='tool.refused'
      and r->>'tool' in ('remember','forget');
  return null;
end $$;

CREATE FUNCTION kalmex_private.reject_erased_chat_insert() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare chat uuid := new.conversation_id;
begin
  if chat is null then return new; end if;
  perform pg_advisory_xact_lock(hashtextextended(chat::text, 0));
  if exists (
    select 1 from public.kalmex_chat_trash t where (t.user_id, t.chat_id) = (new.user_id, chat)
      and t.erased_at is not null
  ) then
    raise exception 'Conversation unavailable' using errcode = '42501';
  end if;
  return new;
end $$;

CREATE FUNCTION kalmex_private.remove_words(p_user uuid, p_near text[], p_chats text[], p_said text[]) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  v_all text[] := kalmex_private.words_to_remove(p_said);
  v_long text[] := array(select t from unnest(v_all) t where kalmex_private.words_stand_alone(t));
  v_heads text[] := array(select distinct lower(left((regexp_match(t, '[[:alnum:]]+'))[1], 2)) from unnest(v_all) t
                          where t ~ '[[:alnum:]]');
  v_related uuid[];
  p record;
begin
  if cardinality(v_all) = 0 or coalesce(cardinality(p_chats), 0) = 0 then
    return;
  end if;
  insert into kalmex_private.word_removals default values on conflict do nothing;
  -- the requests first and in the order of their ids, then their turns: the order every writer takes
  select array_agg(x.id) into v_related from (
    select q.id from public.kalmex_requests q where q.user_id = p_user and (q.conversation_id = any(p_chats::uuid[])
      or q.id in (select t.id from public.kalmex_chat_turns t where t.user_id = p_user and t.conversation_id = any(p_chats::uuid[])))
    order by q.id for no key update of q) x;
  perform 1 from public.kalmex_chat_turns t where t.user_id = p_user and t.id = any(v_related)
    order by t.id for no key update of t;
  perform 1 from public.kalmex_chat_turns t where t.user_id = p_user and t.conversation_id = any(p_chats::uuid[])
      and not exists (select 1 from public.kalmex_requests q where q.id = t.id)
    order by t.id for no key update of t;

  -- a draft that was not sent goes whole: half a mail must never be sent. One that was sent stays, as the mail does
  delete from public.kalmex_mail_drafts d where d.user_id = p_user and d.conversation_id = any(p_chats::uuid[])
    and d.sent is null and kalmex_private.words_out(d.body, v_all) is distinct from d.body;

  for p in select w.schema_name, w.table_name, w.request, w.chat,
      (select string_agg(format('%1$I = n.%1$I', c), ', ') from unnest(w.columns) c) as sets,
      (select string_agg(format('kalmex_private.words_out(t.%1$I, x.words) as %1$I', c), ', ') from unnest(w.columns) c) as news,
      (select string_agg(format('t.%1$I is distinct from n.%1$I', c), ' or ') from unnest(w.columns) c) as differs,
      (select string_agg(format('t.%I::text', c), ', ') from unnest(w.columns) c) as texts
    from kalmex_private.word_places w order by w.schema_name, w.table_name
  loop
    execute format(
      'with x as (select t.ctid as row, case when %1$s = any($2) then $4 else $5 end as words from %2$I.%3$I t
                  where t.user_id = $1 and (%4$s = any($3) or %1$s = any($2))
                    and lower(concat_ws('' '', %5$s)) like any ($6)),
            n as (select t.ctid as row, %6$s from x join %2$I.%3$I t on t.ctid = x.row)
       update %2$I.%3$I t set %7$s from n where t.ctid = n.row and (%8$s)',
      coalesce(p.request, 'null::text'), p.schema_name, p.table_name, p.chat, p.texts, p.news, p.sets, p.differs)
    using p_user, p_near, p_chats, v_all, v_long, array(select '%' || h || '%' from unnest(v_heads) h);
  end loop;

  -- what still waits or runs with a hole in it does not go on
  update public.kalmex_chat_approvals a set status = 'expired', expires_at = least(a.expires_at, now()), decided_at = now()
    where a.user_id = p_user and a.conversation_id = any(p_chats::uuid[]) and a.status = 'pending'
      and a.payload::text like '%[forgotten]%';
  update public.kalmex_mind_jobs j set state = 'stopped', updated_at = now()
    where j.user_id = p_user and j.conversation_id = any(p_chats::uuid[]) and j.state = 'running'
      and to_jsonb(j)::text like '%[forgotten]%';
  delete from kalmex_private.word_removals where transaction_id = pg_current_xact_id();
end $_$;

CREATE FUNCTION kalmex_private.removing_words() RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select exists (select 1 from kalmex_private.word_removals r where r.transaction_id = pg_current_xact_id_if_assigned())
$$;

CREATE FUNCTION kalmex_private.request_answer_core(p_user uuid, p_request uuid, p_answer jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  r public.kalmex_requests;
  a public.kalmex_request_answers;
  v_kind text := p_answer ->> 'kind';
  v_by text := coalesce(p_answer ->> 'written_by', 'conversation');
  v_outputs jsonb;
  v_seq bigint;
  v_notes jsonb := kalmex_private.answer_notes_apart(p_answer -> 'notes');
  v_links jsonb := case when jsonb_typeof(p_answer -> 'links') = 'array' then p_answer -> 'links' else '[]'::jsonb end;
  v_data jsonb;
  v_field text;
begin
  select * into r from public.kalmex_requests q where q.id = p_request and q.user_id = p_user for no key update;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  select * into a from public.kalmex_request_answers x where x.request_id = r.id;
  if found then
    if a.kind = v_kind and a.text = p_answer ->> 'text' and a.written_by = v_by then
      return jsonb_build_object('replay', true, 'request_id', r.id, 'kind', a.kind, 'state', r.state);
    end if;
    raise exception 'This request already has its answer' using errcode = '23505', hint = 'one answer';
  end if;
  if v_by <> 'conversation' then
    raise exception 'An answer is written by the conversation' using errcode = '22023';
  end if;
  if v_kind not in ('answer', 'ask', 'cannot') or r.state <> 'received' then
    raise exception 'This answer does not fit the request (%)', r.state using errcode = '55000';
  end if;
  insert into public.kalmex_request_answers (request_id, user_id, conversation_id, kind, text, written_by,
    form, cannot, notes, links, option, cost_usd)
  values (r.id, p_user, r.conversation_id, v_kind, p_answer ->> 'text', v_by,
    case when jsonb_typeof(p_answer -> 'form') = 'object' then p_answer -> 'form' end,
    case when jsonb_typeof(p_answer -> 'cannot') = 'object' then p_answer -> 'cannot' end,
    v_notes -> 'kept', '[]'::jsonb,
    left(coalesce(p_answer ->> 'option', ''), 200),
    case when jsonb_typeof(p_answer -> 'cost_usd') = 'number' then (p_answer ->> 'cost_usd')::numeric end)
  returning * into a;
  -- what the answer was made from, in its one home; the row and the event keep the stubs
  if v_notes -> 'apart' <> '[]'::jsonb or v_links <> '[]'::jsonb then
    insert into public.kalmex_request_reads (request_id, user_id, conversation_id, part, content)
    values (r.id, p_user, r.conversation_id, 'answer', jsonb_build_object('notes', v_notes -> 'apart', 'links', v_links));
  end if;
  update public.kalmex_requests set state = 'answered', outcome = coalesce(outcome, v_kind),
    basis = coalesce(basis, p_answer ->> 'basis'),
    routing = case when jsonb_typeof(p_answer -> 'routing') = 'object' then p_answer -> 'routing' || routing else routing end,
    timing = timing || case when jsonb_typeof(p_answer -> 'timing') = 'object' then p_answer -> 'timing' else '{}'::jsonb end,
    live_part = null, live_text = null, live_at = now(), answered_at = coalesce(answered_at, now())
  where id = r.id
  returning * into r;
  perform kalmex_private.request_mirror(p_user, r.id, null,
    case when jsonb_typeof(p_answer -> 'turn_metrics') = 'object' then p_answer -> 'turn_metrics' end);
  perform kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'request.outcome',
    jsonb_build_object('outcome', r.outcome, 'basis', r.basis, 'routing', r.routing));
  select coalesce(jsonb_agg(jsonb_build_object('id', o.id, 'kind', o.kind, 'title', o.title, 'result_id', o.result_id)
                            order by o.created_at, o.id), '[]'::jsonb)
    into v_outputs from public.kalmex_request_outputs o
  where o.request_id = r.id and not exists (select 1 from public.kalmex_request_outputs n where n.revision_of = o.id);
  v_data := jsonb_build_object(
    'kind', a.kind, 'text', kalmex_private.event_text(a.text), 'text_chars', char_length(a.text),
    'written_by', a.written_by, 'form', a.form,
    'cannot', a.cannot, 'notes', a.notes, 'links', a.links, 'outputs', v_outputs, 'option', a.option,
    'cost_usd', a.cost_usd, 'reply_to_seq', r.seq,
    -- always null: a page of v0.1.x that stayed open over the update shows an answer only when both are there
    'work_item_id', null, 'control', null);
  -- a part that would make the event too long stays in the answer's row, named, and its reader takes it from there
  foreach v_field in array array['text', 'form', 'cannot'] loop
    exit when pg_column_size(v_data) <= 24576;
    continue when jsonb_typeof(v_data -> v_field) = 'null';
    v_data := v_data || jsonb_build_object(v_field, null,
      'in_row', coalesce(v_data -> 'in_row', '[]'::jsonb) || to_jsonb(v_field));
  end loop;
  v_seq := kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'answer.committed', v_data);
  perform kalmex_private.request_event_append(p_user, r.conversation_id, r.id, 'request.state',
    jsonb_build_object('state', r.state, 'failure', r.failure));
  return jsonb_build_object('request_id', r.id, 'kind', a.kind, 'state', r.state, 'seq', v_seq);
end  $$;

CREATE FUNCTION kalmex_private.request_event_append(p_user uuid, p_conversation uuid, p_request uuid, p_type text, p_data jsonb) RETURNS bigint
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_seq bigint;
begin
  perform pg_advisory_xact_lock(hashtextextended(p_conversation::text, 0));
  select coalesce(max(e.seq), 0) + 1 into v_seq from public.kalmex_request_events e
  where e.conversation_id = p_conversation;
  insert into public.kalmex_request_events (user_id, conversation_id, seq, request_id, type, data)
  values (p_user, p_conversation, v_seq, p_request, p_type, coalesce(p_data, '{}'::jsonb));
  return v_seq;
end $$;

CREATE TABLE public.kalmex_requests (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    author_id uuid NOT NULL,
    seq bigint NOT NULL,
    origin text DEFAULT 'person'::text NOT NULL,
    origin_ref uuid,
    message text NOT NULL,
    state text DEFAULT 'received'::text NOT NULL,
    outcome text,
    basis text,
    live_part text,
    live_text text,
    live_at timestamp with time zone,
    writer_at timestamp with time zone DEFAULT now() NOT NULL,
    routing jsonb DEFAULT '{}'::jsonb NOT NULL,
    timing jsonb DEFAULT '{}'::jsonb NOT NULL,
    failure jsonb,
    answered_at timestamp with time zone,
    finished_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    live_attempt smallint,
    live_generation integer,
    removed_at timestamp with time zone,
    CONSTRAINT kalmex_requests_basis_check CHECK ((basis = ANY (ARRAY['social'::text, 'chat'::text, 'board'::text, 'abilities'::text, 'knowledge'::text]))),
    CONSTRAINT kalmex_requests_failure_check CHECK (((failure IS NULL) OR ((jsonb_typeof(failure) = 'object'::text) AND (pg_column_size(failure) <= 2048)))),
    CONSTRAINT kalmex_requests_live_part_check CHECK ((live_part = 'answer'::text)),
    CONSTRAINT kalmex_requests_live_text_check CHECK ((char_length(live_text) <= 200000)),
    CONSTRAINT kalmex_requests_message_check CHECK (((char_length(message) >= 1) AND (char_length(message) <= 32000))),
    CONSTRAINT kalmex_requests_origin_check CHECK ((origin = ANY (ARRAY['person'::text, 'retry'::text, 'schedule'::text]))),
    CONSTRAINT kalmex_requests_outcome_check CHECK ((outcome = ANY (ARRAY['answer'::text, 'ask'::text, 'cannot'::text]))),
    CONSTRAINT kalmex_requests_outcome_once CHECK (((state = 'received'::text) OR (outcome IS NOT NULL) OR (state = 'failed'::text))),
    CONSTRAINT kalmex_requests_routing_check CHECK (((jsonb_typeof(routing) = 'object'::text) AND (pg_column_size(routing) <= 8192))),
    CONSTRAINT kalmex_requests_seq_check CHECK ((seq > 0)),
    CONSTRAINT kalmex_requests_state_check CHECK ((state = ANY (ARRAY['received'::text, 'answered'::text, 'failed'::text]))),
    CONSTRAINT kalmex_requests_timing_check CHECK (((jsonb_typeof(timing) = 'object'::text) AND (pg_column_size(timing) <= 8192)))
);

COMMENT ON TABLE public.kalmex_requests IS 'One row per message sent as a request, the record everything of the request hangs from. The id is the message id and the id of its kalmex_chat_turns row (the mirror). Written only by the kalmex_request_* functions.';

COMMENT ON COLUMN public.kalmex_requests.user_id IS 'The business this row belongs to (the workspace id).';

COMMENT ON COLUMN public.kalmex_requests.live_text IS 'The text being written right now (part live_part), saved every 0.3 s; cleared when it is committed.';

COMMENT ON COLUMN public.kalmex_requests.writer_at IS 'When the current writer took the request: its begin, or a replayed begin that took over a request no writer saved to (kalmex_request_begin). A writer is alive while it saves (live_at) after this.';

COMMENT ON COLUMN public.kalmex_requests.routing IS 'Why this model: written once with the outcome, never replaced.';

COMMENT ON COLUMN public.kalmex_requests.live_attempt IS 'The attempt (1 to 3) of the conversation writer whose words live_text holds; with live_generation the key a follower in another process orders replayed words by. Written only by the leased kalmex_request_live.';

COMMENT ON COLUMN public.kalmex_requests.live_generation IS 'The generation of the front lease whose writer saved live_text, set by the database from the lease row.';

CREATE FUNCTION kalmex_private.request_for_front(p_user uuid, p_request uuid, p_lease uuid) RETURNS public.kalmex_requests
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  r public.kalmex_requests;
  l kalmex_private.front_leases;
  s kalmex_private.front_settings;
begin
  if p_lease is null then
    raise exception 'A leased call names its lease' using errcode = '22023';
  end if;
  -- the request, its front lease, then the chat's lock; holding the chat's lock, a leased writer waits for no request
  -- row again
  select * into r from public.kalmex_requests q where q.id = p_request and q.user_id = p_user for no key update;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  -- the lease is checked in every state: a lapsed or foreign token writes nothing, a
  -- request that is no longer received included
  select * into l from kalmex_private.front_leases x where x.request_id = r.id for update;
  if not found then
    raise exception 'This writer holds no lease of this request' using errcode = '55000', hint = 'lease';
  end if;
  if l.token <> p_lease then
    raise exception 'Another writer holds this request' using errcode = '55000', hint = 'lease';
  end if;
  perform pg_advisory_xact_lock(hashtextextended(r.conversation_id::text, 0));
  if r.state <> 'received' then
    return r;
  end if;
  select * into s from kalmex_private.front_settings;
  update kalmex_private.front_leases set beat_at = clock_timestamp(),
    until = clock_timestamp() + make_interval(secs => s.lease_seconds)
  where request_id = r.id;
  perform set_config('kalmex.front_writer', r.id::text, true);
  return r;
end $$;

CREATE FUNCTION kalmex_private.request_for_write(p_user uuid, p_request uuid) RETURNS public.kalmex_requests
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  r public.kalmex_requests;
begin
  select * into r from public.kalmex_requests q where q.id = p_request and q.user_id = p_user for no key update;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  return r;
end $$;

CREATE FUNCTION kalmex_private.request_holder_writes() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  if exists (select 1 from kalmex_private.front_leases x where x.request_id = new.id)
     and coalesce(current_setting('kalmex.front_writer', true), '') <> new.id::text then
    raise exception 'Another writer holds this request' using errcode = '55000', hint = 'lease';
  end if;
  return new;
end $$;

CREATE FUNCTION kalmex_private.request_keep_rules() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  if tg_op = 'INSERT' then
    if new.removed_at is not null then
      raise exception 'a new request has no removal' using errcode = '42501';
    end if;
    if new.state <> 'received' or new.outcome is not null then
      raise exception 'a request starts received, without outcome' using errcode = '23514';
    end if;
    return new;
  end if;
  if new.id <> old.id or new.conversation_id <> old.conversation_id or new.author_id <> old.author_id
     or new.seq <> old.seq or new.origin <> old.origin or new.origin_ref is distinct from old.origin_ref
     or new.created_at <> old.created_at then
    raise exception 'a request''s identity cannot change' using errcode = '42501';
  end if;
  if new.message is distinct from old.message or new.removed_at is distinct from old.removed_at then
    if old.removed_at is not null or new.removed_at is null or new.message <> '-'
       or not exists (select 1 from kalmex_private.forget_removals m
         where m.request_id = old.id and m.user_id = old.user_id and m.transaction_id = pg_current_xact_id())
       or (to_jsonb(new) - 'message' - 'removed_at') is distinct from
          (to_jsonb(old) - 'message' - 'removed_at') then
      raise exception 'a request''s identity cannot change' using errcode = '42501';
    end if;
  end if;
  if new.state <> old.state and not (
       old.state = 'received' and new.state in ('answered', 'failed')) then
    raise exception 'a request cannot move from % to %', old.state, new.state using errcode = '23514';
  end if;
  if new.state = 'answered' and new.state <> old.state
     and not exists (select 1 from public.kalmex_request_answers a where a.request_id = new.id) then
    raise exception 'a request is % only with its answer', new.state using errcode = '23514';
  end if;
  if old.outcome is not null and new.outcome is distinct from old.outcome then
    raise exception 'a request''s outcome is written once' using errcode = '23514';
  end if;
  if old.basis is not null and new.basis is distinct from old.basis then
    raise exception 'a request''s basis is written once' using errcode = '23514';
  end if;
  if not (new.routing @> old.routing) then
    raise exception 'a request''s routing is written once; it may only gain a part' using errcode = '23514';
  end if;
  return new;
end $$;

CREATE FUNCTION kalmex_private.request_mirror(p_user uuid, p_request uuid, p_failed_words text, p_metrics jsonb) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  r public.kalmex_requests;
  v_answer text;
  v_reply text;
begin
  select * into r from public.kalmex_requests q where q.id = p_request and q.user_id = p_user;
  select a.text into v_answer from public.kalmex_request_answers a where a.request_id = p_request;
  v_reply := case
    when v_answer is not null then v_answer
    else coalesce(nullif(btrim(p_failed_words), ''), 'This reply did not finish. Your message is saved.') end;
  update public.kalmex_chat_turns t set
    status = case when r.state = 'received' then 'working' when r.state = 'failed' then 'failed' else 'done' end,
    reply = case when r.state = 'received' then t.reply else v_reply end,
    metrics = case when p_metrics is not null and jsonb_typeof(p_metrics) = 'object' then p_metrics else t.metrics end
  where t.id = p_request and t.user_id = p_user;
end $$;

CREATE FUNCTION kalmex_private.request_one_question_round() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  r public.kalmex_requests;
  v_kind text;
  v_form jsonb;
  v_by text;
begin
  if new.kind <> 'ask' or new.written_by <> 'conversation' or new.form is null then
    return new;
  end if;
  select * into r from public.kalmex_requests q where q.id = new.request_id and q.user_id = new.user_id;
  if not found then
    return new;                                   -- the answer's own rules refuse it
  end if;
  -- the newest earlier request of this person in this chat, with its answer if it has one yet (none: nothing asked)
  select a.kind, a.form, a.written_by into v_kind, v_form, v_by
  from public.kalmex_requests p
  left join public.kalmex_request_answers a on a.request_id = p.id and a.user_id = p.user_id
  where p.user_id = r.user_id and p.conversation_id = r.conversation_id and p.author_id = r.author_id
    and p.seq < r.seq
  order by p.seq desc
  limit 1;
  if v_kind = 'ask' and v_by = 'conversation' and v_form is not null then
    raise exception 'One round of questions: this request answers a question already'
      using errcode = '55000', hint = 'one_round';
  end if;
  return new;
end $$;

CREATE FUNCTION kalmex_private.request_reads_never_change() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO ''
    AS $$
begin
  raise exception 'what a request read is never changed' using errcode = '42501';
end $$;

CREATE FUNCTION kalmex_private.request_writer_gone(p_request uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select x.state = 'received' and greatest(x.live_at, x.writer_at) < now() - interval '45 seconds'
  from public.kalmex_requests x where x.id = p_request
$$;

CREATE FUNCTION kalmex_private.requested_workspace() RETURNS uuid
    LANGUAGE plpgsql STABLE
    SET search_path TO ''
    AS $_$
declare
  headers jsonb;
  raw text;
begin
  begin
    headers := nullif(current_setting('request.headers', true), '')::jsonb;
  exception when others then
    return '00000000-0000-0000-0000-000000000000'::uuid;
  end;
  raw := btrim(coalesce(headers ->> 'x-kalmex-workspace', ''));
  if raw = '' then
    return null;
  end if;
  if raw ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' then
    return raw::uuid;
  end if;
  return '00000000-0000-0000-0000-000000000000'::uuid;
end $_$;

COMMENT ON FUNCTION kalmex_private.requested_workspace() IS 'The workspace named by the X-Kalmex-Workspace request header; null without the header; the nil uuid (matches nothing) when malformed.';

CREATE FUNCTION kalmex_private.require_admin(p_workspace uuid) RETURNS void
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.require_workspace_access(p_workspace);
  if kalmex_private.trusted_caller() then
    return;
  end if;
  perform kalmex_private.require_role(p_workspace, 'admin');
end $$;

CREATE FUNCTION kalmex_private.require_chat_access(p_workspace uuid, p_kind text, p_id uuid) RETURNS void
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_me uuid;
  v_ok boolean;
  v_exists boolean;
begin
  if p_kind in ('read', 'write') and kalmex_private.chat_hidden(p_workspace, p_id) then
    raise exception 'not found in this business' using errcode = '42501', hint = 'person check';
  end if;
  if p_id is null or kalmex_private.trusted_caller() then
    return;
  end if;
  v_me := kalmex_private.signed_in_person();
  if p_kind in ('read', 'write') then
    select bool_or(d.author_id = v_me or (p_kind = 'read' and d.shared_at is not null)), count(*) > 0
      into v_ok, v_exists
    from public.kalmex_chat_directory d where d.id = p_id and d.user_id = p_workspace;
    if not coalesce(v_exists, false) then
      v_exists := exists (select 1 from public.kalmex_chat_sessions s where s.id = p_id);
      v_ok := false;
    end if;
  elsif p_kind = 'result' then
    select bool_or(r.author_id = v_me), count(*) > 0 into v_ok, v_exists
    from public.kalmex_chat_results r where r.id = p_id and r.user_id = p_workspace;
  else
    raise exception 'unknown chat access kind %', p_kind;
  end if;
  if coalesce(v_ok, false) or (v_me is not null and not coalesce(v_exists, false)) then
    return;
  end if;
  raise exception 'not found in this business' using errcode = '42501', hint = 'person check';
end $$;

CREATE FUNCTION kalmex_private.require_fact_erase(p_user uuid, p_person uuid, p_facts uuid[]) RETURNS void
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  if coalesce(kalmex_private.fact_member_role(p_user, p_person), '') not in ('owner', 'admin')
     and exists (select 1 from public.kalmex_stated_facts f
                 where f.user_id = p_user and f.id = any(p_facts) and f.scope = 'business') then
    raise exception 'fact_forget_role: only an owner or admin deletes a business fact for good' using errcode = '42501';
  end if;
end $$;

CREATE FUNCTION kalmex_private.require_ids_in_workspace(p_workspace uuid, p_table text, p_column text, p_ids text[]) RETURNS void
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  v_other boolean;
  v_type text;
begin
  if p_ids is null or cardinality(p_ids) = 0 then
    return;
  end if;
  select format_type(a.atttypid, null) into v_type from pg_attribute a
  where a.attrelid = format('public.%I', p_table)::regclass and a.attname = p_column and not a.attisdropped;
  if v_type is null then
    raise exception 'unknown id column %.%', p_table, p_column;
  end if;
  if v_type = 'uuid' then
    execute format('select exists (select 1 from public.%I t where t.%I = any($1::uuid[]) and t.user_id is distinct from $2)',
                   p_table, p_column) into v_other using
      array(select x from unnest(p_ids) x where x ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'), p_workspace;
  else
    execute format('select exists (select 1 from public.%I t where t.%I::text = any($1) and t.user_id is distinct from $2)',
                   p_table, p_column) into v_other using p_ids, p_workspace;
  end if;
  if v_other then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
end $_$;

COMMENT ON FUNCTION kalmex_private.require_ids_in_workspace(p_workspace uuid, p_table text, p_column text, p_ids text[]) IS 'Refuses (42501) when a row of the table with one of these ids belongs to another workspace. Used by every function guard for its id arguments.';

CREATE FUNCTION kalmex_private.require_ids_present(p_workspace uuid, p_tables text[], p_columns text[], p_ids text[]) RETURNS void
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  v_id text;
  v_found boolean;
  v_type text;
  i int;
begin
  foreach v_id in array coalesce(p_ids, '{}'::text[]) loop
    continue when v_id is null;
    v_found := false;
    for i in 1 .. cardinality(p_tables) loop
      select format_type(a.atttypid, null) into v_type from pg_attribute a
      where a.attrelid = format('public.%I', p_tables[i])::regclass and a.attname = p_columns[i] and not a.attisdropped;
      if v_type = 'uuid' then
        continue when v_id !~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$';
        execute format('select exists (select 1 from public.%I t where t.%I = $1::uuid and t.user_id = $2)',
                       p_tables[i], p_columns[i]) into v_found using v_id, p_workspace;
      else
        execute format('select exists (select 1 from public.%I t where t.%I::text = $1 and t.user_id = $2)',
                       p_tables[i], p_columns[i]) into v_found using v_id, p_workspace;
      end if;
      exit when v_found;
    end loop;
    if not v_found then
      raise exception 'not found in this business' using errcode = '42501';
    end if;
  end loop;
end $_$;

COMMENT ON FUNCTION kalmex_private.require_ids_present(p_workspace uuid, p_tables text[], p_columns text[], p_ids text[]) IS 'Refuses (42501, the same answer as for another workspace''s id) when an id that must name an existing row names none in this workspace.';

CREATE FUNCTION kalmex_private.require_role(p_workspace uuid, p_min text) RETURNS text
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_role text;
begin
  if kalmex_private.signed_in_person() is null then
    raise exception 'sign in first' using errcode = '42501';
  end if;
  v_role := kalmex_private.my_role(p_workspace);
  if v_role is null then
    raise exception 'workspace access denied' using errcode = '42501';
  end if;
  if kalmex_private.role_rank(v_role) < kalmex_private.role_rank(p_min) then
    raise exception 'this needs the % role in this workspace', p_min using errcode = '42501';
  end if;
  return v_role;
end $$;

CREATE FUNCTION kalmex_private.require_workspace_access(p_workspace uuid) RETURNS void
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  if kalmex_private.trusted_caller() then
    -- The backend calls the server-only ledger functions for one request's workspace and names it in
    -- the X-Kalmex-Workspace header: the call must be for that workspace.
    if kalmex_private.requested_workspace() is not null
       and p_workspace is distinct from kalmex_private.requested_workspace() then
      raise exception 'workspace access denied' using errcode = '42501';
    end if;
    return;
  end if;
  if p_workspace is null or kalmex_private.signed_in_person() is null
     or not exists (select 1 from kalmex_private.my_workspaces() w where w = p_workspace) then
    raise exception 'workspace access denied' using errcode = '42501';
  end if;
end $$;

CREATE FUNCTION kalmex_private.reserve_kalmex_usage(p_user uuid, p_id uuid, p_provider text, p_model text, p_feature text, p_specialist text, p_build text, p_optional boolean, p_estimate numeric, p_input_estimate numeric, p_default_cap numeric, p_ttl_seconds integer DEFAULT 600, p_attempt integer DEFAULT 1) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public'
    AS $$
declare
  v_period date := (date_trunc('month', now() at time zone 'UTC'))::date;
  v_cap numeric;
  v_spent numeric;
  v_reserved numeric;
  v_feature text := left(coalesce(nullif(trim(p_feature), ''), ''), 200);
begin
  if p_id is null or p_estimate is null or p_estimate < 0 or p_estimate > 100000
     or coalesce(p_input_estimate, 0) < 0 or coalesce(p_input_estimate, 0) > p_estimate
     or p_default_cap is null or p_default_cap <= 0 then
    raise exception 'invalid usage reservation' using errcode = '22023';
  end if;
  perform pg_advisory_xact_lock(hashtextextended('kalmex-usage:' || p_user::text || ':' || v_period::text, 0));
  if exists (select 1 from kalmex_usage_ledger where id = p_id) then
    return jsonb_build_object('outcome', 'replay');
  end if;
  select coalesce((select monthly_cap_usd from kalmex_spend_caps where user_id = p_user), p_default_cap) into v_cap;
  select m.spent, m.reserved into v_spent, v_reserved from kalmex_private.usage_month(p_user, v_period) m;
  if coalesce(p_optional, true) and v_spent + v_reserved + p_estimate > v_cap then
    return jsonb_build_object('outcome', 'paused', 'spent', v_spent, 'reserved', v_reserved, 'cap', v_cap);
  end if;
  insert into kalmex_usage_ledger (id, user_id, period, provider, model, feature, specialist, build, optional,
                                   estimate_usd, input_estimate_usd, attempt, expires_at)
  values (p_id, p_user, v_period, left(p_provider, 80), left(coalesce(p_model, ''), 120), v_feature,
          left(coalesce(p_specialist, ''), 120), left(coalesce(p_build, ''), 200), coalesce(p_optional, true),
          p_estimate, coalesce(p_input_estimate, 0), least(20, greatest(1, coalesce(p_attempt, 1))),
          now() + make_interval(secs => greatest(30, least(coalesce(p_ttl_seconds, 600), 3600))));
  return jsonb_build_object('outcome', 'reserved', 'spent', v_spent, 'reserved', v_reserved + p_estimate, 'cap', v_cap);
end $$;

CREATE FUNCTION kalmex_private.result_action_event() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  insert into kalmex_private.action_events(id,user_id,conversation_id,author_id,personal,kind)
    values(new.id,new.user_id,new.conversation_id,new.author_id,false,tg_argv[0])
    on conflict (id) do nothing;
  return null;
end $$;

CREATE FUNCTION kalmex_private.retain_deleted_item() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
 if tg_table_name = 'kalmex_conversation_sources' then
  if tg_op = 'DELETE' and current_setting('kalmex.chat_erase', true) = old.conversation_id::text
     and exists (
       select 1 from public.kalmex_chat_trash t where (t.user_id, t.chat_id) = (old.user_id, old.conversation_id)
         and t.erase_started_at is not null and t.erased_at is null
     ) then
    return old;
  end if;
 end if;
 -- A trusted business eraser has already removed the parent. Do not block its FK cascade.
 if kalmex_private.trusted_caller() and not exists(select 1 from public.workspaces where id=old.user_id) then
  return old;
 end if;
 if old.deleted_at is not null and old.deleted_at<=now()-interval '30 days'
 and kalmex_private.trusted_caller() then
  return old;
 end if;
 update public.kalmex_conversation_sources set deleted_at=coalesce(deleted_at,now()) where id=old.id;
 return null;
end $$;

CREATE FUNCTION kalmex_private.role_rank(p_role text) RETURNS integer
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $$
  select case p_role when 'owner' then 3 when 'admin' then 2 when 'member' then 1 else 0 end
$$;

CREATE FUNCTION kalmex_private.same_words(p_a text, p_b text) RETURNS boolean
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $$
  select p_a is not null and p_b is not null
     and lower(btrim(regexp_replace(p_a, '\s+', ' ', 'g'))) = lower(btrim(regexp_replace(p_b, '\s+', ' ', 'g')))
$$;

CREATE FUNCTION kalmex_private.save_chat_result() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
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
end $_$;

CREATE FUNCTION kalmex_private.second_step_ok(p_workspace uuid DEFAULT NULL::uuid, p_role text DEFAULT NULL::text) RETURNS boolean
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  if coalesce(nullif(auth.jwt() ->> 'aal', ''), 'aal1') = 'aal2' then
    return true;
  end if;
  if exists (select 1 from auth.mfa_factors f where f.user_id = auth.uid() and f.status::text = 'verified') then
    return false;
  end if;
  if p_workspace is not null and p_role in ('owner', 'admin')
     and kalmex_private.flag_on('two_step_required', p_workspace) then
    return false;
  end if;
  return true;
end $$;

CREATE FUNCTION kalmex_private.sees_business_totals(p_workspace uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select kalmex_private.trusted_caller() or coalesce(kalmex_private.my_role(p_workspace) in ('owner', 'admin'), false)
$$;

COMMENT ON FUNCTION kalmex_private.sees_business_totals(p_workspace uuid) IS 'Whether the caller sees the business''s money figures (owners, admins and the server); a member sees only what they can read.';

CREATE FUNCTION kalmex_private.session_active(p_user uuid, p_session text) RETURNS boolean
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $_$
begin
  if p_user is null or p_session is null
     or p_session !~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' then
    return false;
  end if;
  return exists (select 1 from auth.sessions s
                 where s.id = p_session::uuid and s.user_id = p_user
                   and (s.not_after is null or s.not_after > now()));
end $_$;

CREATE FUNCTION kalmex_private.settle_kalmex_usage(p_user uuid, p_id uuid, p_cost numeric, p_basis text, p_units jsonb, p_receipt jsonb, p_request_ref text, p_reason text, p_person uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  g public.kalmex_usage_ledger;
  details jsonb := coalesce(p_receipt, '{}'::jsonb);
begin
  if p_cost is null or p_cost < 0 or p_cost > 100000 or p_basis is null
     or p_basis not in ('measured', 'estimated') then
    raise exception 'invalid usage settlement' using errcode = '22023';
  end if;
  select * into g from public.kalmex_usage_ledger where id = p_id and user_id = p_user for update;
  if not found then return jsonb_build_object('outcome', 'unknown'); end if;
  perform kalmex_private.check_usage_actor(g, p_person);
  if g.status <> 'reserved' then
    if g.basis <> 'estimated' or p_basis <> 'measured'
       or (g.request_ref <> '' and g.request_ref is distinct from p_request_ref) then
      return jsonb_build_object('outcome', 'already', 'cost_usd', g.cost_usd, 'basis', g.basis);
    end if;
    details := details || jsonb_build_object('previous_estimate',
      jsonb_build_object('cost_usd', g.cost_usd, 'settled_at', g.settled_at));
  end if;
  if g.provider = 'local' and g.estimate_usd = 0 and p_cost <> 0 then
    raise exception 'invalid local cost' using errcode = '22023';
  end if;
  update public.kalmex_usage_ledger set status = 'settled', cost_usd = round(p_cost, 8), basis = p_basis,
    units = coalesce(p_units, '{}'::jsonb), receipt = details,
    request_ref = left(coalesce(p_request_ref, ''), 200), reason = left(coalesce(p_reason, ''), 300),
    settled_at = clock_timestamp()
  where id = p_id and user_id = p_user;
  return jsonb_build_object('outcome', 'settled', 'cost_usd', round(p_cost, 8), 'basis', p_basis);
end $$;

CREATE FUNCTION kalmex_private.sign_in_attempt(event jsonb, p_now timestamp with time zone) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_kind text := case when event ? 'factor_id' then 'two_step:' || coalesce(event ->> 'factor_id', '') else 'password' end;
  v_bucket text := 'signin:' || v_kind || ':' || coalesce(event ->> 'user_id', '');
  v_failures integer;
begin
  perform pg_advisory_xact_lock(hashtextextended(v_bucket, 0));      -- one decision at a time per way in
  if exists (select 1 from kalmex_private.sign_in_locks l where l.bucket = v_bucket and l.locked_until > p_now) then
    return jsonb_build_object('error', jsonb_build_object('http_code', 429,
      'message', 'Too many sign-in attempts. Wait 15 minutes and try again.'));
  end if;
  if not coalesce((event ->> 'valid')::boolean, false) then
    delete from kalmex_private.sign_in_failures f where f.bucket = v_bucket and f.at <= p_now - interval '15 minutes';
    insert into kalmex_private.sign_in_failures (bucket, at) values (v_bucket, p_now);
    select count(*) into v_failures from kalmex_private.sign_in_failures f
      where f.bucket = v_bucket and f.at > p_now - interval '15 minutes';
    if v_failures >= 10 then
      insert into kalmex_private.sign_in_locks (bucket, locked_until) values (v_bucket, p_now + interval '15 minutes')
        on conflict (bucket) do update set locked_until = excluded.locked_until;
      delete from kalmex_private.sign_in_failures f where f.bucket = v_bucket;    -- after the lock, counting starts anew
    end if;
  end if;
  return jsonb_build_object('decision', 'continue');
end $$;

CREATE FUNCTION kalmex_private.sign_in_try_hook(event jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  account text;
begin
  if event ? 'factor_id' then
    return kalmex_private.sign_in_attempt(event, now());
  end if;
  account := kalmex_private.account_of(nullif(event ->> 'user_id', '')::uuid);
  if account is null then
    return jsonb_build_object('decision', 'continue');
  end if;
  if kalmex_private.password_try(account, coalesce((event ->> 'valid')::boolean, false)) is not true then
    return jsonb_build_object('error', jsonb_build_object('http_code', 429,
      'message', 'Too many sign-in attempts. Wait 15 minutes and try again.'));
  end if;
  return jsonb_build_object('decision', 'continue');
end $$;

CREATE FUNCTION kalmex_private.task_entries_due() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_who uuid := kalmex_private.signed_in_person();
begin
  update public.kalmex_task_entries e
     set tries = 0, task_gone = e.task_gone or tg_op = 'DELETE',
         changed_by = nullif(v_who, e.person_id),
         changed_name = case when v_who <> e.person_id then kalmex_private.fact_person_name(v_who) end,
         next_try = case when e.person_id = v_who then now() + interval '30 seconds'
                         when e.next_try > now() and e.next_try <= now() + interval '5 seconds' then e.next_try
                         else now() + interval '5 seconds' end
   where e.user_id = old.user_id and e.task_id = old.id and not e.task_gone;
  return null;
end $$;

CREATE TABLE public.tasks (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    created_by text DEFAULT 'kalmex'::text,
    description text DEFAULT ''::text,
    due_date date,
    status text DEFAULT 'proposed'::text NOT NULL,
    title text NOT NULL,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    due_time text,
    calendar_event_id text
);

COMMENT ON COLUMN public.tasks.user_id IS 'Tenant key: the id of the workspace (business) this row belongs to. Not a person id.';

CREATE FUNCTION kalmex_private.task_entry_behind(t public.tasks, p_wrote jsonb) RETURNS boolean
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $$
  select kalmex_private.task_said(t) ->> 'title' is distinct from p_wrote ->> 'title'
      or (t.due_date is not null and kalmex_private.task_said(t) is distinct from p_wrote)
$$;

CREATE FUNCTION kalmex_private.task_entry_mark_is_the_servers() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO ''
    AS $$
begin
  if current_setting('role', true) in ('authenticated', 'anon') then
    new.calendar_event_id := case when tg_op = 'UPDATE' then old.calendar_event_id end;
  end if;
  return new;
end $$;

CREATE FUNCTION kalmex_private.task_keeps_its_id() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO ''
    AS $$
begin
  raise exception 'a task keeps its id' using errcode = '42501';
end $$;

CREATE FUNCTION kalmex_private.task_said(t public.tasks) RETURNS jsonb
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $$
  select jsonb_build_object('title', left(btrim(t.title, E' \t\n\r\f\x0b'), 200), 'day', t.due_date, 'time', nullif(left(t.due_time, 5), ''))
$$;

CREATE FUNCTION kalmex_private.trash_hidden_chats(keep_erased_record boolean) RETURNS TABLE(workspace_id uuid, chat_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select t.user_id, t.chat_id
  from public.kalmex_chat_trash t
  where t.user_id in (select kalmex_private.my_workspaces())
    and (not keep_erased_record or t.erased_at is null)
$$;

CREATE FUNCTION kalmex_private.trash_hidden_links(link_kind text) RETURNS TABLE(workspace_id uuid, linked_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $_$
  with hidden as materialized (
    select * from kalmex_private.trash_hidden_chats(false)
  )
  select t.user_id, t.id
    from hidden h join public.kalmex_chat_turns t
      on (t.user_id, t.conversation_id) = (h.workspace_id, h.chat_id)
    where link_kind = 'turn'
  union all
  select j.user_id, j.id
    from public.kalmex_jobs j join hidden h on j.user_id = h.workspace_id
      and case when j.context->>'conversation_id' ~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
               then (j.context->>'conversation_id')::uuid end = h.chat_id
    where link_kind = 'job'
$_$;

CREATE FUNCTION kalmex_private.trash_stops_mind_jobs() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  update public.kalmex_mind_jobs set state = 'stopped', worker = null, revision = revision + 1, updated_at = now()
    where user_id = new.user_id and conversation_id = new.chat_id and state = 'running';
  return null;
end $$;

CREATE FUNCTION kalmex_private.trusted_caller() RETURNS boolean
    LANGUAGE sql STABLE
    SET search_path TO ''
    AS $$
  select coalesce(nullif(current_setting('role', true), 'none'), '') in ('service_role', '')
         and coalesce(auth.role(), '') not in ('authenticated', 'anon')
$$;

CREATE FUNCTION kalmex_private.turn_session_ended(p_author uuid, p_session uuid) RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select p_session is not null and p_author is not null and not kalmex_private.session_active(p_author, p_session::text)
$$;

CREATE FUNCTION kalmex_private.unknown_code_hash() RETURNS text
    LANGUAGE sql
    SET search_path TO ''
    AS $$
  select encode(sha256(convert_to(gen_random_uuid()::text || gen_random_uuid()::text, 'UTF8')), 'hex')
$$;

CREATE FUNCTION kalmex_private.usage_month(p_user uuid, p_period date) RETURNS TABLE(spent numeric, reserved numeric)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select coalesce(sum(l.cost_usd) filter (where l.status <> 'reserved'), 0)::numeric,
         coalesce(sum(l.estimate_usd) filter (where l.status = 'reserved'), 0)::numeric
  from public.kalmex_usage_ledger l where l.user_id = p_user and l.period = p_period
$$;

CREATE FUNCTION kalmex_private.usage_period_bounds(p_zone text, p_period text, p_start date, p_end date, p_now timestamp with time zone) RETURNS TABLE(starts_at timestamp with time zone, ends_at timestamp with time zone)
    LANGUAGE plpgsql STABLE
    SET search_path TO ''
    AS $$
declare
  today date := (p_now at time zone p_zone)::date;
  first_day date;
  last_day date := today;
begin
  case p_period
    when 'today' then first_day := today;
    when 'yesterday' then first_day := today - 1; last_day := first_day;
    when 'last_7_days' then first_day := today - 6;
    when 'this_month' then first_day := date_trunc('month', today::timestamp)::date;
    when 'last_month' then
      last_day := date_trunc('month', today::timestamp)::date - 1;
      first_day := date_trunc('month', last_day::timestamp)::date;
    when 'this_year' then first_day := date_trunc('year', today::timestamp)::date;
    when 'custom' then
      if p_start is null or p_end is null or not isfinite(p_start) or not isfinite(p_end)
         or p_end < p_start or p_end > today then
        raise exception 'usage_range_dates' using errcode = '22023';
      end if;
      if p_end - p_start > 365 or p_end >= p_start + interval '1 year' then
        raise exception 'usage_range_year' using errcode = '22023';
      end if;
      first_day := p_start;
      last_day := p_end;
    else raise exception 'usage_range_dates' using errcode = '22023';
  end case;
  return query select first_day::timestamp at time zone p_zone,
                      (last_day + 1)::timestamp at time zone p_zone;
end $$;

CREATE FUNCTION kalmex_private.usage_reserve_own(p_user uuid, p_id uuid, p_provider text, p_model text, p_feature text, p_specialist text, p_build text, p_optional boolean, p_estimate numeric, p_input_estimate numeric, p_default_cap numeric, p_ttl_seconds integer DEFAULT 600, p_attempt integer DEFAULT 1) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_out jsonb;
  v_provider text;
  g public.kalmex_usage_ledger;
begin
  -- the provider is the model's own (its prefix row), not the caller's free text
  select x.provider into v_provider from kalmex_private.provider_prefixes x
   where left(coalesce(p_model, ''), length(x.prefix)) = x.prefix order by length(x.prefix) desc limit 1;
  v_out := kalmex_private.reserve_kalmex_usage(p_user, p_id, coalesce(v_provider, p_provider), p_model, p_feature,
    p_specialist, p_build, p_optional, p_estimate, p_input_estimate, p_default_cap, p_ttl_seconds, p_attempt);
  if v_out ->> 'outcome' = 'replay' then
    select * into g from public.kalmex_usage_ledger x where x.id = p_id;
    if g.user_id is distinct from p_user then
      raise exception 'not found in this business' using errcode = '42501';
    end if;
    if g.status <> 'reserved' or g.build <> left(coalesce(p_build, ''), 200) then
      raise exception 'This call was already ended' using errcode = '55000', hint = 'closed';
    end if;
  end if;
  return v_out;
end $$;

CREATE FUNCTION kalmex_private.usage_tag_ref(p_build text, p_cause text) RETURNS uuid
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $_$
  select case
    when p_build ~ ('^' || p_cause || ':[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$')
    then substr(p_build, char_length(p_cause) + 2)::uuid
  end
$_$;

COMMENT ON FUNCTION kalmex_private.usage_tag_ref(p_build text, p_cause text) IS 'The uuid a usage ledger tag (build) names for one cause (turn, receipt or job), or null. For the ledger''s read rule.';

CREATE FUNCTION kalmex_private.words_out(p_value jsonb, p_words text[]) RETURNS jsonb
    LANGUAGE plpgsql IMMUTABLE
    SET search_path TO ''
    AS $_$
begin
  if p_value is null then
    return null;
  end if;
  case jsonb_typeof(p_value)
    when 'string' then
      return case when p_value #>> '{}' ~* '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$' then p_value
                  else to_jsonb(kalmex_private.words_out(p_value #>> '{}', p_words)) end;
    when 'number' then
      return case when char_length(p_value #>> '{}') >= 3 and p_value #>> '{}' = any(p_words) then '"[forgotten]"'::jsonb
                  else p_value end;
    when 'object' then
      return coalesce((select jsonb_object_agg(e.key, kalmex_private.words_out(e.value, p_words)) from jsonb_each(p_value) e),
                      '{}'::jsonb);
    when 'array' then
      return coalesce((select jsonb_agg(kalmex_private.words_out(a.value, p_words) order by a.n)
                       from jsonb_array_elements(p_value) with ordinality a(value, n)), '[]'::jsonb);
    else
      return p_value;
  end case;
end $_$;

CREATE FUNCTION kalmex_private.words_out(p_text text, p_words text[]) RETURNS text
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $$
  -- a title or a line stays inside the length its column allows
  select case when char_length(r.words) > 100 then left(r.words, greatest(100, char_length(p_text))) else r.words end
  from (select kalmex_private.fact_redact(p_text, p_words) as words) r
$$;

CREATE FUNCTION kalmex_private.words_stand_alone(p_word text) RETURNS boolean
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $$
  select char_length(btrim(p_word)) >= 12
    or (char_length(btrim(p_word)) >= 5 and p_word ~ '[0-9]' and p_word ~ '[[:alpha:]]')
    or char_length(regexp_replace(p_word, '[^0-9]', '', 'g')) >= 5
$$;

CREATE FUNCTION kalmex_private.words_to_remove(p_words text[]) RETURNS text[]
    LANGUAGE sql IMMUTABLE
    SET search_path TO ''
    AS $$
  select coalesce(array_agg(x.t order by char_length(x.t) desc, x.t), '{}'::text[]) from (
    select distinct btrim(w) as t from unnest(coalesce(p_words, '{}'::text[]) || kalmex_private.fact_numbers(p_words)) w
    where char_length(btrim(w)) >= 2) x
$$;

CREATE FUNCTION kalmex_private.workspace_name_unique() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  if new.deleted_at is null and new.created_by is not null and exists (
      select 1 from public.workspaces w
      where w.created_by = new.created_by and w.id <> new.id and w.deleted_at is null
        and lower(btrim(w.name)) = lower(btrim(new.name))) then
    raise exception 'You already have a business called "%"', btrim(new.name) using errcode = '23505';
  end if;
  return new;
end $$;

CREATE FUNCTION kalmex_private.workspace_zone(p_user uuid) RETURNS text
    LANGUAGE sql STABLE
    SET search_path TO ''
    AS $$
  select coalesce((select nullif(btrim(s.timezone), '') from public.workspace_settings s where s.user_id = p_user), 'UTC')
$$;

CREATE TABLE public.kalmex_jobs (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    kind text NOT NULL,
    request text NOT NULL,
    context jsonb DEFAULT '{}'::jsonb NOT NULL,
    status text DEFAULT 'waiting'::text NOT NULL,
    result jsonb DEFAULT '{}'::jsonb NOT NULL,
    failure_reason text DEFAULT ''::text NOT NULL,
    essential boolean DEFAULT false NOT NULL,
    worker_id text,
    attempt_count integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    claimed_at timestamp with time zone,
    heartbeat_at timestamp with time zone,
    finished_at timestamp with time zone,
    run_after timestamp with time zone,
    max_attempts integer DEFAULT 3 NOT NULL,
    last_error text DEFAULT ''::text NOT NULL,
    schedule_key text,
    period text,
    paused_at timestamp with time zone,
    paused_reason text DEFAULT ''::text NOT NULL,
    author_id uuid,
    CONSTRAINT kalmex_jobs_status_check CHECK ((status = ANY (ARRAY['waiting'::text, 'working'::text, 'completed'::text, 'failed'::text, 'cancelled'::text])))
);

COMMENT ON COLUMN public.kalmex_jobs.user_id IS 'Tenant key: the id of the workspace (business) this row belongs to. Not a person id.';

COMMENT ON COLUMN public.kalmex_jobs.run_after IS 'A waiting job is not claimed before this time (retry backoff).';

COMMENT ON COLUMN public.kalmex_jobs.max_attempts IS 'Attempts (crashes and failures) before the job is failed with its reason.';

COMMENT ON COLUMN public.kalmex_jobs.schedule_key IS 'The schedule that queued this job (services/background/schedules.py), null for requested work.';

COMMENT ON COLUMN public.kalmex_jobs.period IS 'The schedule period this job runs for (one job per business, schedule and period).';

COMMENT ON COLUMN public.kalmex_jobs.paused_at IS 'A waiting job paused at the monthly spending cap; not claimed again this month (UTC) unless the cap is raised.';

COMMENT ON COLUMN public.kalmex_jobs.paused_reason IS 'Why the job is paused, for the owner.';

CREATE FUNCTION public.claim_kalmex_job_fair(p_worker text, p_kinds text[] DEFAULT '{}'::text[], p_workspace_limit integer DEFAULT 2) RETURNS SETOF public.kalmex_jobs
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public'
    AS $$
declare
  lane record;
  chosen uuid;
begin
  perform kalmex_private.refuse_named_workspace();
  if p_worker is null or length(p_worker) not between 1 and 200 then
    raise exception 'a worker id is required';
  end if;
  -- One claim at a time across every worker process: the counts below stay true while we choose.
  perform pg_advisory_xact_lock(hashtextextended('kalmex-fair-claim', 0));
  for lane in
    select w.user_id
    from (select distinct j.user_id from public.kalmex_jobs j
          where j.status = 'waiting'
            and (j.run_after is null or j.run_after <= now())
            and (j.paused_at is null or j.paused_at < date_trunc('month', now() at time zone 'UTC') at time zone 'UTC')
            and (coalesce(array_length(p_kinds, 1), 0) = 0 or j.kind = any(p_kinds))) w
    cross join lateral (select count(*) as busy from public.kalmex_jobs b
                        where b.user_id = w.user_id and b.status = 'working') b
    cross join lateral (select max(c.claimed_at) as last_claim from public.kalmex_jobs c
                        where c.user_id = w.user_id and c.claimed_at is not null) c
    where b.busy < greatest(1, coalesce(p_workspace_limit, 2))
    order by b.busy, c.last_claim nulls first, w.user_id
  loop
    select j.id into chosen from public.kalmex_jobs j
    where j.user_id = lane.user_id and j.status = 'waiting'
      and (j.run_after is null or j.run_after <= now())
      and (j.paused_at is null or j.paused_at < date_trunc('month', now() at time zone 'UTC') at time zone 'UTC')
      and (coalesce(array_length(p_kinds, 1), 0) = 0 or j.kind = any(p_kinds))
    order by j.essential desc, j.created_at, j.id
    for update skip locked
    limit 1;
    if chosen is not null then
      return query
      update public.kalmex_jobs
      set status = 'working', worker_id = p_worker, claimed_at = now(), heartbeat_at = now(),
          updated_at = now(), attempt_count = attempt_count + 1, paused_at = null, paused_reason = ''
      where id = chosen
      returning *;
      return;
    end if;
  end loop;
end $$;

CREATE FUNCTION public.enqueue_kalmex_scheduled_jobs(p_items jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public'
    AS $_$
declare
  item jsonb;
  v_user uuid;
  queued integer := 0;
  superseded integer := 0;
  n integer;
begin
  perform kalmex_private.refuse_named_workspace();
  if jsonb_typeof(p_items) is distinct from 'array' or jsonb_array_length(p_items) > 5000 then
    raise exception 'a list of at most 5000 schedule items is required';
  end if;
  for item in select * from jsonb_array_elements(p_items) loop
    v_user := (item ->> 'user_id')::uuid;
    perform kalmex_private.require_workspace_access(v_user);
    if coalesce(item ->> 'schedule', '') !~ '^[a-z][a-z0-9_]{0,63}$' or coalesce(item ->> 'period', '') = ''
       or coalesce(item ->> 'kind', '') !~ '^schedule:[a-z][a-z0-9_]{0,63}$' then
      raise exception 'invalid schedule item';
    end if;
    update public.kalmex_jobs set status = 'cancelled', finished_at = now(), updated_at = now(),
      failure_reason = 'superseded by period ' || (item ->> 'period')
    where user_id = v_user and schedule_key = item ->> 'schedule' and status = 'waiting'
      and period is distinct from item ->> 'period';
    get diagnostics n = row_count;
    superseded := superseded + n;
    -- one job per business, schedule and period: one lock per period, then queued unless it already is
    perform pg_advisory_xact_lock(hashtextextended(
      'kalmex-schedule:' || v_user::text || ':' || (item ->> 'schedule') || ':' || (item ->> 'period'), 0));
    if not exists (select 1 from public.kalmex_jobs
                   where user_id = v_user and schedule_key = item ->> 'schedule' and period = item ->> 'period') then
      insert into public.kalmex_jobs (id, user_id, kind, request, context, status, essential, max_attempts,
                                      schedule_key, period)
      values (gen_random_uuid(), v_user, item ->> 'kind', coalesce(item ->> 'request', item ->> 'schedule'),
              coalesce(item -> 'context', '{}'::jsonb) || jsonb_build_object('notify_on_finish', false),
              'waiting', coalesce((item ->> 'essential')::boolean, false),
              least(20, greatest(1, coalesce((item ->> 'max_attempts')::integer, 3))),
              item ->> 'schedule', item ->> 'period');
      queued := queued + 1;
    end if;
  end loop;
  return jsonb_build_object('queued', queued, 'superseded', superseded);
end $_$;

CREATE FUNCTION public.expire_kalmex_usage(p_limit integer DEFAULT 500) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public'
    AS $$
declare
  n integer;
begin
  perform kalmex_private.refuse_named_workspace();
  with due as (select id from kalmex_usage_ledger where status = 'reserved' and expires_at < now()
               order by expires_at limit greatest(1, least(coalesce(p_limit, 500), 5000)) for update skip locked)
  update kalmex_usage_ledger l set status = 'expired', cost_usd = l.input_estimate_usd, basis = 'estimated',
    reason = 'no result before the reservation expired; charged from the input size', settled_at = now()
  from due where l.id = due.id;
  get diagnostics n = row_count;
  return n;
end $$;

CREATE FUNCTION public.kalmex_account_mail_done(p_mail uuid) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  delete from kalmex_private.account_mails m where m.id = p_mail;
  return found;
end $$;

CREATE FUNCTION public.kalmex_account_mail_link(p_alert uuid, p_code_hash text) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  update kalmex_private.account_alerts a set code_hash = p_code_hash
  where a.id = p_alert and a.used_at is null and a.expires_at > now();
  return found;
end $$;

CREATE FUNCTION public.kalmex_account_mail_take() RETURNS TABLE(id uuid, person_id uuid, kind text, sent_to text, alert_id uuid, details jsonb, tries integer)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  delete from kalmex_private.account_mails m where m.tries >= 5 and m.next_at <= now();
  return query
    update kalmex_private.account_mails m
    set tries = m.tries + 1,
        next_at = now() + (array['2 minutes', '10 minutes', '30 minutes', '2 hours', '10 minutes'])[m.tries + 1]::interval
    where m.id = (select d.id from kalmex_private.account_mails d where d.next_at <= now()
                  order by d.next_at limit 1 for update skip locked)
    returning m.id, m.person_id, m.kind, m.sent_to, m.alert_id, m.details, m.tries;
end $$;

CREATE FUNCTION public.kalmex_action_facts(p_user uuid, p_events uuid[], p_for_model boolean) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_action_facts(p_user, p_events, p_for_model);
end $$;

CREATE FUNCTION public.kalmex_action_visit(p_user uuid, p_at timestamp with time zone) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.kalmex_action_visit(p_user, p_at);
end $$;

CREATE FUNCTION public.kalmex_actions_registry_v4(p_user uuid, p_from timestamp with time zone, p_to timestamp with time zone, p_limit integer, p_error_codes jsonb, p_for_model boolean, p_keys uuid[]) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_actions_registry_v4(p_user, p_from, p_to, p_limit, p_error_codes, p_for_model, p_keys);
end $$;

CREATE FUNCTION public.kalmex_agent_receipt_record(p_user uuid, p_conversation uuid, p_turn uuid, p_job uuid, p_approval uuid, p_key text, p_entry jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_sessions', 'id', array[p_conversation::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_sessions'], array['id'], array[p_conversation::text]);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_turns', 'id', array[p_turn::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_turns'], array['id'], array[p_turn::text]);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_jobs', 'id', array[p_job::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_jobs'], array['id'], array[p_job::text]);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_approvals', 'id', array[p_approval::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_approvals'], array['id'], array[p_approval::text]);
  return kalmex_private.kalmex_agent_receipt_record(p_user, p_conversation, p_turn, p_job, p_approval, p_key, p_entry);
end $$;

CREATE FUNCTION public.kalmex_ai_health_set(p_user uuid, p_provider text, p_state text) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.kalmex_ai_health_set(p_user, p_provider, p_state);
end $$;

CREATE FUNCTION public.kalmex_ai_models_store(p_user uuid, p_provider text, p_models jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_ai_models_store(p_user, p_provider, p_models);
end $$;

CREATE FUNCTION public.kalmex_ai_request_record(p_user uuid, p_entry jsonb) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_ai_request_record(p_user, p_entry);
end $$;

CREATE FUNCTION public.kalmex_alert_throttle_take(p_person uuid, p_mark text) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  -- only the service role names the account; everyone else is the signed-in person, and a dead session is refused
  v_person uuid := case when coalesce(auth.role(), '') = 'service_role' then p_person else kalmex_private.signed_in_person() end;
  v_taken boolean := false;
begin
  if v_person is null then
    raise exception 'an account is required' using errcode = '42501';
  end if;
  if p_mark is null or p_mark !~ '^[0-9a-f]{64}$' then
    raise exception 'a mark is required' using errcode = '22023';
  end if;
  delete from kalmex_private.account_alert_marks m
  where m.person_id = v_person and m.last_alert < now() - interval '30 days';
  insert into kalmex_private.account_alert_marks as m (person_id, mark) values (v_person, p_mark)
  on conflict (person_id, mark) do update set last_alert = now()
    where m.last_alert < now() - interval '24 hours'
  returning true into v_taken;
  return coalesce(v_taken, false);
end $_$;

CREATE FUNCTION public.kalmex_brain_stats(p_user uuid, p_from date, p_to date) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_brain_stats(p_user, p_from, p_to);
end $$;

CREATE FUNCTION public.kalmex_business_pause(p_user uuid, p_paused boolean) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_business_pause(p_user, p_paused);
end $$;

CREATE FUNCTION public.kalmex_chat_approval_decide(p_user uuid, p_conversation uuid, p_approval uuid, p_approve boolean, p_click uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_sessions', 'id', array[p_conversation::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_sessions'], array['id'], array[p_conversation::text]);
  perform kalmex_private.require_chat_access(v_workspace, 'write', p_conversation);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_approvals', 'id', array[p_approval::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_approvals'], array['id'], array[p_approval::text]);
  return kalmex_private.kalmex_chat_approval_decide(p_user, p_conversation, p_approval, p_approve, p_click);
end $$;

CREATE FUNCTION public.kalmex_chat_approval_finish(p_user uuid, p_approval uuid, p_claim uuid, p_ok boolean, p_result jsonb, p_error text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_approvals', 'id', array[p_approval::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_approvals'], array['id'], array[p_approval::text]);
  return kalmex_private.kalmex_chat_approval_finish(p_user, p_approval, p_claim, p_ok, p_result, p_error);
end $$;

CREATE FUNCTION public.kalmex_chat_approval_propose_v2(p_user uuid, p_conversation uuid, p_turn uuid, p_kind text, p_title text, p_summary text, p_payload jsonb, p_expires_seconds integer) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_sessions', 'id', array[p_conversation::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_sessions'], array['id'], array[p_conversation::text]);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_turns', 'id', array[p_turn::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_turns'], array['id'], array[p_turn::text]);
  return kalmex_private.kalmex_chat_approval_propose_v2(p_user, p_conversation, p_turn, p_kind, p_title, p_summary, p_payload, p_expires_seconds);
end $$;

CREATE FUNCTION public.kalmex_chat_context(p_user uuid, p_chat uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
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

CREATE FUNCTION public.kalmex_chat_directory_from_session() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public'
    AS $$
begin
 insert into kalmex_chat_directory(id,user_id,kind,title,started_at,last_message_at,author_id)
 values(new.id,new.user_id,'shared','New chat',new.created_at,new.created_at,new.author_id)
 on conflict(id) do nothing;
 return new;
end $$;

CREATE FUNCTION public.kalmex_chat_directory_from_turn() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER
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

CREATE FUNCTION public.kalmex_chat_erase(p_user uuid, p_chat uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_directory', 'id', array[p_chat::text]);
  return kalmex_private.kalmex_chat_erase(p_user, p_chat);
end $$;

CREATE FUNCTION public.kalmex_chat_erase_due(p_user uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_chat_erase_due(p_user);
end $$;

CREATE FUNCTION public.kalmex_chat_erase_file_status(p_user uuid) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_chat_erase_file_status(p_user);
end $$;

CREATE FUNCTION public.kalmex_chat_page(p_user uuid, p_scope text, p_person uuid, p_limit integer, p_offset integer) RETURNS SETOF public.kalmex_chat_directory
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return query select * from kalmex_private.kalmex_chat_page(p_user, p_scope, p_person, p_limit, p_offset);
end $$;

CREATE FUNCTION public.kalmex_chat_read(p_user uuid, p_chat uuid) RETURNS SETOF public.kalmex_chat_directory
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return query select * from kalmex_private.kalmex_chat_read(p_user, p_chat);
end $$;

CREATE FUNCTION public.kalmex_chat_release_turns(p_user uuid, p_conversation uuid) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_sessions', 'id', array[p_conversation::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_sessions'], array['id'], array[p_conversation::text]);
  perform kalmex_private.require_chat_access(v_workspace, 'write', p_conversation);
  return kalmex_private.kalmex_chat_release_turns(p_user, p_conversation);
end $$;

CREATE FUNCTION public.kalmex_chat_rename(p_user uuid, p_chat uuid, p_title text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_directory', 'id', array[p_chat::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_directory'], array['id'], array[p_chat::text]);
  perform kalmex_private.require_chat_access(v_workspace, 'write', p_chat);
  return kalmex_private.kalmex_chat_rename(p_user, p_chat, p_title);
end $$;

CREATE FUNCTION public.kalmex_chat_restore(p_user uuid, p_chat uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_directory', 'id', array[p_chat::text]);
  return kalmex_private.kalmex_chat_restore(p_user, p_chat);
end $$;

CREATE FUNCTION public.kalmex_chat_result_share(p_user uuid, p_result uuid, p_shared boolean) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_results', 'id', array[p_result::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_results'], array['id'], array[p_result::text]);
  perform kalmex_private.require_chat_access(v_workspace, 'result', p_result);
  return kalmex_private.kalmex_chat_result_share(p_user, p_result, p_shared);
end $$;

CREATE FUNCTION public.kalmex_chat_rows_for_model(p_user uuid, p_chat uuid, p_limit integer, p_after_seq bigint, p_before_seq bigint) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_limit integer := greatest(1, least(coalesce(p_limit, 200), 1000));
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_chat_sessions', 'id', array[p_chat::text]);
  perform kalmex_private.require_chat_access(p_user, 'read', p_chat);
  return (
    with selected as materialized (
      (select q.* from public.kalmex_requests q
       where p_after_seq is not null and q.user_id = p_user and q.conversation_id = p_chat
         and q.seq > p_after_seq and (p_before_seq is null or q.seq < p_before_seq)
       order by q.seq limit v_limit)
      union all
      (select q.* from public.kalmex_requests q
       where p_after_seq is null and q.user_id = p_user and q.conversation_id = p_chat
         and (p_before_seq is null or q.seq < p_before_seq)
       order by q.seq desc limit v_limit)
    ), history as materialized (
      select q.id, q.seq, q.message, q.state, q.outcome, q.routing, q.author_id, q.origin
      from selected q
    ), numbered as (
      select h.*, row_number() over (order by h.seq) as position
      from history h
    ), visible as (
      select n.*, n.position - lag(n.position, 1, 0::bigint) over (order by n.seq) - 1 as hidden_before
      from numbered n
      where not kalmex_private.model_request_hidden(p_user, n.id)
    )
    select jsonb_build_object(
      'forgotten_marks', (select jsonb_agg(jsonb_build_object('seq',q.seq,'label',m.label,'ref',left(m.fact_id::text,8)) order by q.seq)
        from selected q join public.kalmex_turn_marks m on m.turn_id=q.id and m.user_id=p_user
        where m.conversation_id=p_chat and m.kind='forgotten' and m.role='source'
          and not exists (select from public.kalmex_turn_marks e where e.turn_id=q.id and e.kind='erased')),
      'next_after', (select case when p_after_seq is not null and count(*) = v_limit then max(seq) end from numbered),
      'hidden_after', (select count(*) from numbered) - coalesce(max(v.position), 0),
      'rows', coalesce(jsonb_agg(
      (to_jsonb(v) - 'position') || jsonb_build_object('answer',
        case when a.request_id is not null then jsonb_build_object(
          'request_id', a.request_id, 'text', a.text, 'kind', a.kind,
          'written_by', a.written_by, 'form', a.form, 'notes', kalmex_private.answer_notes_whole(a.notes, d.content -> 'notes'),
          'links', coalesce(d.content -> 'links', a.links))
        end) order by v.seq) filter (where v.id is not null), '[]'::jsonb))
    from visible v
    left join public.kalmex_request_answers a
      on a.request_id = v.id and a.user_id = p_user and a.conversation_id = p_chat
    left join public.kalmex_request_reads d
      on d.request_id = v.id and d.user_id = p_user and d.part = 'answer'
  );
end  $$;

CREATE FUNCTION public.kalmex_chat_session_list(p_user uuid) RETURNS SETOF public.kalmex_chat_sessions
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return query select * from kalmex_private.kalmex_chat_session_list(p_user);
end $$;

CREATE FUNCTION public.kalmex_chat_share(p_user uuid, p_chat uuid, p_shared boolean) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_directory', 'id', array[p_chat::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_directory'], array['id'], array[p_chat::text]);
  perform kalmex_private.require_chat_access(v_workspace, 'write', p_chat);
  return kalmex_private.kalmex_chat_share(p_user, p_chat, p_shared);
end $$;

CREATE FUNCTION public.kalmex_chat_trash(p_user uuid, p_chat uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_directory', 'id', array[p_chat::text]);
  return kalmex_private.kalmex_chat_trash(p_user, p_chat);
end $$;

CREATE FUNCTION public.kalmex_chat_trash_list(p_user uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_chat_trash_list(p_user);
end $$;

CREATE FUNCTION public.kalmex_check_worker(p_user uuid) RETURNS boolean
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_check_worker(p_user);
end $$;

CREATE FUNCTION public.kalmex_connection_begin(p_user uuid, p_provider text, p_label text, p_services text[], p_scopes text[], p_state_hash text, p_connection uuid DEFAULT NULL::uuid, p_login_hint text DEFAULT NULL::text) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_connections', 'id', array[p_connection::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_connections'], array['id'], array[p_connection::text]);
  return kalmex_private.kalmex_connection_begin(p_user, p_provider, p_label, p_services, p_scopes, p_state_hash, p_connection, p_login_hint);
end $$;

CREATE FUNCTION public.kalmex_connection_claim(p_user uuid, p_state_hash text) RETURNS TABLE(attempt_id uuid, provider text, label text, services text[], scopes text[], connection_id uuid, login_hint text)
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return query select * from kalmex_private.kalmex_connection_claim(p_user, p_state_hash);
end $$;

CREATE FUNCTION public.kalmex_connection_complete(p_user uuid, p_attempt uuid, p_connection uuid, p_account text, p_account_name text, p_scopes text[], p_status text, p_reason text, p_access_expires timestamp with time zone, p_master text, p_refresh_cipher text, p_refresh_nonce text, p_refresh_hint text, p_access_cipher text, p_access_nonce text) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_connection_attempts', 'id', array[p_attempt::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_connection_attempts'], array['id'], array[p_attempt::text]);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_connections', 'id', array[p_connection::text]);
  return kalmex_private.kalmex_connection_complete(p_user, p_attempt, p_connection, p_account, p_account_name, p_scopes, p_status, p_reason, p_access_expires, p_master, p_refresh_cipher, p_refresh_nonce, p_refresh_hint, p_access_cipher, p_access_nonce);
end $$;

CREATE FUNCTION public.kalmex_connection_lease(p_user uuid, p_connection uuid, p_holder uuid, p_seconds integer) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_connections', 'id', array[p_connection::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_connections'], array['id'], array[p_connection::text]);
  return kalmex_private.kalmex_connection_lease(p_user, p_connection, p_holder, p_seconds);
end $$;

CREATE FUNCTION public.kalmex_connection_may_change(p_user uuid, p_connection uuid) RETURNS boolean
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_connections', 'id', array[p_connection::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_connections'], array['id'], array[p_connection::text]);
  return kalmex_private.kalmex_connection_may_change(p_user, p_connection);
end $$;

CREATE FUNCTION public.kalmex_connection_remove(p_user uuid, p_connection uuid) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_connections', 'id', array[p_connection::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_connections'], array['id'], array[p_connection::text]);
  return kalmex_private.kalmex_connection_remove(p_user, p_connection);
end $$;

CREATE FUNCTION public.kalmex_connection_rename(p_user uuid, p_connection uuid, p_label text) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_connections', 'id', array[p_connection::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_connections'], array['id'], array[p_connection::text]);
  perform kalmex_private.kalmex_connection_rename(p_user, p_connection, p_label);
end $$;

CREATE FUNCTION public.kalmex_connection_scope_lost(p_user uuid, p_connection uuid, p_version integer, p_scopes text[]) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_connections', 'id', array[p_connection::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_connections'], array['id'], array[p_connection::text]);
  return kalmex_private.kalmex_connection_scope_lost(p_user, p_connection, p_version, p_scopes);
end $$;

CREATE FUNCTION public.kalmex_connection_set_status(p_user uuid, p_connection uuid, p_holder uuid, p_status text, p_reason text, p_detail text) RETURNS text
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_connections', 'id', array[p_connection::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_connections'], array['id'], array[p_connection::text]);
  return kalmex_private.kalmex_connection_set_status(p_user, p_connection, p_holder, p_status, p_reason, p_detail);
end $$;

CREATE FUNCTION public.kalmex_connection_shared(p_user uuid, p_connection uuid) RETURNS boolean
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_connections', 'id', array[p_connection::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_connections'], array['id'], array[p_connection::text]);
  return kalmex_private.kalmex_connection_shared(p_user, p_connection);
end $$;

CREATE FUNCTION public.kalmex_connection_store_access(p_user uuid, p_connection uuid, p_holder uuid, p_master text, p_access_cipher text, p_access_nonce text, p_access_expires timestamp with time zone, p_refresh_cipher text DEFAULT NULL::text, p_refresh_nonce text DEFAULT NULL::text, p_refresh_hint text DEFAULT NULL::text) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_connections', 'id', array[p_connection::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_connections'], array['id'], array[p_connection::text]);
  return kalmex_private.kalmex_connection_store_access(p_user, p_connection, p_holder, p_master, p_access_cipher, p_access_nonce, p_access_expires, p_refresh_cipher, p_refresh_nonce, p_refresh_hint);
end $$;

CREATE FUNCTION public.kalmex_connections_owner_look(p_user uuid) RETURNS boolean
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_connections_owner_look(p_user);
end $$;

CREATE FUNCTION public.kalmex_create_first_workspace(p_name text) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_user uuid := kalmex_private.signed_in_person();
  v_id uuid;
begin
  if v_user is null then
    raise exception 'sign in first' using errcode = '42501';
  end if;
  perform pg_advisory_xact_lock(hashtext('kalmex_create_workspace'), hashtext(v_user::text));
  select m.workspace_id into v_id from public.workspace_members m join public.workspaces w on w.id = m.workspace_id
  where m.user_id = v_user and w.deleted_at is null order by m.last_used_at desc nulls last, m.created_at limit 1;
  if v_id is not null then
    return v_id;
  end if;
  if exists (select 1 from kalmex_private.person_had_business h where h.person_id = v_user) then
    raise exception 'The business named at sign-up was already made. Create a new one by name.'
      using errcode = '23514', detail = 'first_business_used';
  end if;
  return public.kalmex_create_workspace(p_name);
end $$;

CREATE FUNCTION public.kalmex_create_workspace(p_name text) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_user uuid := kalmex_private.signed_in_person();
  v_id uuid;
begin
  if v_user is null then
    raise exception 'sign in first' using errcode = '42501';
  end if;
  if char_length(btrim(coalesce(p_name, ''))) not between 1 and 80 then
    raise exception 'a business name of 1 to 80 characters is required' using errcode = '22023';
  end if;
  perform pg_advisory_xact_lock(hashtext('kalmex_create_workspace'), hashtext(v_user::text));
  if (select count(*) from public.workspace_members m join public.workspaces w on w.id = m.workspace_id
      where m.user_id = v_user and m.role = 'owner' and w.deleted_at is null) >= 25 then
    raise exception 'one person can own at most 25 businesses' using errcode = '54000';
  end if;
  insert into public.workspaces (name, created_by) values (btrim(p_name), v_user) returning id into v_id;
  insert into public.workspace_members (workspace_id, user_id, role, last_used_at)
  values (v_id, v_user, 'owner', now());
  return v_id;
end $$;

CREATE FUNCTION public.kalmex_create_workspace_with_settings(p_name text, p_first boolean, p_settings jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_user uuid := kalmex_private.signed_in_person();
  v_id uuid;
  v_key text;
begin
  if v_user is null then
    raise exception 'sign in first' using errcode = '42501';
  end if;
  if p_settings is null or jsonb_typeof(p_settings) <> 'object' then
    raise exception 'starting settings: an object' using errcode = '22023';
  end if;
  for v_key in select jsonb_object_keys(p_settings) loop
    if v_key not in ('timezone', 'currency', 'language', 'country', 'week_start') then
      raise exception 'starting settings: % is not a starting setting', v_key using errcode = '22023';
    end if;
    if jsonb_typeof(p_settings -> v_key) <> 'string' then
      raise exception 'starting settings: % must be text', v_key using errcode = '22023';
    end if;
  end loop;
  -- the same lock the two creating functions take (advisory locks of one transaction are re-entrant)
  perform pg_advisory_xact_lock(hashtext('kalmex_create_workspace'), hashtext(v_user::text));
  if coalesce(p_first, false) then
    -- the sign-up business: a person who already belongs to a live business gets that one, unchanged
    select m.workspace_id into v_id from public.workspace_members m join public.workspaces w on w.id = m.workspace_id
    where m.user_id = v_user and w.deleted_at is null order by m.last_used_at desc nulls last, m.created_at limit 1;
    if v_id is not null then
      return jsonb_build_object('id', v_id, 'created', false);
    end if;
    v_id := public.kalmex_create_first_workspace(p_name);
  else
    v_id := public.kalmex_create_workspace(p_name);
  end if;
  -- the business was made in this call, with the caller as its owner; nothing else is ever written here
  if not exists (select 1 from public.workspace_members m
                 where m.workspace_id = v_id and m.user_id = v_user and m.role = 'owner') then
    raise exception 'workspace access denied' using errcode = '42501';
  end if;
  if p_settings <> '{}'::jsonb then
    insert into public.workspace_settings (user_id, timezone, currency, language, country, week_start, updated_at, updated_by)
    values (v_id, p_settings ->> 'timezone', p_settings ->> 'currency', p_settings ->> 'language',
            p_settings ->> 'country', p_settings ->> 'week_start', now(), v_user);
  end if;
  return jsonb_build_object('id', v_id, 'created', true);
end $$;

COMMENT ON FUNCTION public.kalmex_create_workspace_with_settings(p_name text, p_first boolean, p_settings jsonb) IS 'A new business (p_first: the sign-up business, made once) and its starting settings, in one step: both or neither. Returns {id, created}; created is false when the sign-up business already existed (its settings are left as they are).';

CREATE FUNCTION public.kalmex_deck_reads_purge() RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_old bigint := extract(epoch from now() - interval '14 days');
  n integer;
begin
  perform kalmex_private.refuse_named_workspace();
  update public.kalmex_deck_reads r
     set rows = coalesce((select jsonb_agg(x.item order by x.place) from jsonb_array_elements(r.rows) with ordinality x(item, place)
                          where coalesce((x.item ->> 'at')::bigint, v_old) >= v_old), '[]')
   where r.service = 'mail' and exists (select 1 from jsonb_array_elements(r.rows) x(item) where (x.item ->> 'at')::bigint < v_old);
  get diagnostics n = row_count;
  update public.kalmex_deck_reads r set rows = '[]', state = 'reading'
   where r.service = 'calendar' and r.rows <> '[]' and r.read_at < now() - interval '3 days';
  delete from public.kalmex_deck_later l where l.until < now();
  return n;
end $$;

CREATE FUNCTION public.kalmex_delete_workspace(p_workspace uuid, p_name text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_user uuid := kalmex_private.signed_in_person();
  v_name text;
  v_live int;
begin
  perform kalmex_private.require_role(p_workspace, 'owner');
  perform 1 from public.workspace_members m join public.workspaces w on w.id = m.workspace_id
  where m.user_id = v_user and w.deleted_at is null order by w.id for update of w;
  select w.name into v_name from public.workspaces w where w.id = p_workspace and w.deleted_at is null;
  if v_name is null then
    raise exception 'workspace access denied' using errcode = '42501';
  end if;
  select count(*) into v_live from public.workspace_members m join public.workspaces w on w.id = m.workspace_id
  where m.user_id = v_user and w.deleted_at is null;
  if v_live <= 1 then
    raise exception 'This is your last business, so it cannot be deleted. You can rename it instead.'
      using errcode = '23514', detail = 'last_business';
  end if;
  if lower(btrim(coalesce(p_name, ''))) <> lower(btrim(v_name)) then
    raise exception 'the name typed does not match the business' using errcode = '22023';
  end if;
  update public.workspaces set deleted_at = now(), deleted_by = v_user, updated_at = now() where id = p_workspace;
  -- every member's sockets to this business close: the same announcement a removal makes
  insert into public.workspace_access_events (workspace_id, person_id, kind)
  select m.workspace_id, m.user_id, 'removed' from public.workspace_members m where m.workspace_id = p_workspace;
  return jsonb_build_object('id', p_workspace, 'name', v_name, 'deleted_at', now(), 'erase_at', now() + interval '30 days');
end $$;

CREATE FUNCTION public.kalmex_deleted_documents(p_user uuid) RETURNS TABLE(id uuid, name text, deleted_at timestamp with time zone)
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.require_workspace_access(p_user);
  return query
    select s.id, s.name, s.deleted_at from public.kalmex_conversation_sources s
    join public.kalmex_chat_directory d on d.user_id = s.user_id and d.id = s.conversation_id
    where s.user_id = p_user and s.deleted_at is not null
      and s.conversation_id in (select kalmex_private.readable_chats())
      and case when d.shared_at is null then d.author_id = kalmex_private.signed_in_person()
               else kalmex_private.my_role(p_user) in ('owner', 'admin') end
    order by s.deleted_at desc;
end $$;

CREATE FUNCTION public.kalmex_deleted_workspaces() RETURNS TABLE(id uuid, name text, deleted_at timestamp with time zone, erase_at timestamp with time zone)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select w.id, w.name, w.deleted_at, w.deleted_at + interval '30 days'
  from public.workspace_members m join public.workspaces w on w.id = m.workspace_id
  where m.user_id = kalmex_private.signed_in_person() and m.role = 'owner'
    and w.deleted_at is not null and w.deleted_at > now() - interval '30 days'
  order by w.deleted_at desc
$$;

CREATE FUNCTION public.kalmex_end_sign_in(p_sign_in uuid) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_user uuid := kalmex_private.signed_in_person();
  v_n integer;
begin
  if v_user is null then
    raise exception 'sign in first' using errcode = '42501';
  end if;
  -- a session that skipped its second step may end only itself, never the person's other sessions
  if p_sign_in::text is distinct from (auth.jwt() ->> 'session_id') and not kalmex_private.second_step_ok() then
    raise exception 'confirm your two-step sign-in first' using errcode = '42501';
  end if;
  delete from auth.sessions s where s.id = p_sign_in and s.user_id = v_user;
  get diagnostics v_n = row_count;
  return v_n > 0;
end $$;

CREATE FUNCTION public.kalmex_fact_confirm(p_user uuid, p_fact uuid) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_stated_facts', 'id', array[p_fact::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_stated_facts'], array['id'], array[p_fact::text]);
  return kalmex_private.kalmex_fact_confirm(p_user, p_fact);
end $$;

CREATE FUNCTION public.kalmex_fact_copy_counts(p_user uuid, p_facts uuid[]) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  who uuid := kalmex_private.signed_in_person();
  ids uuid[];
begin
  perform kalmex_private.require_workspace_access(p_user);
  if who is null or cardinality(p_facts)>200 then raise exception 'Unavailable' using errcode='42501'; end if;
  if exists (select 1 from unnest(p_facts) input(id) where not exists (
    select 1 from public.kalmex_stated_facts x where x.user_id=p_user and x.id=input.id
      and kalmex_private.fact_seen_by(p_user,who,x)
      and not kalmex_private.fact_trash_hidden(x.user_id,x.source_thread_id,x.source_turn_id)
      and not kalmex_private.fact_forget_open(x.user_id,x.id))) then
    raise exception 'not found in this business' using errcode='42501';
  end if;
  ids := kalmex_private.forget_fact_ids(p_user,who,p_facts);
  -- Return only visible facts. Never confirm a partial set.
  if exists (select from public.kalmex_stated_facts x where x.user_id=p_user and x.id=any(ids)
      and (not kalmex_private.fact_seen_by(p_user,who,x)
           or kalmex_private.fact_trash_hidden(p_user,x.source_thread_id,x.source_turn_id)
           or kalmex_private.fact_forget_open(p_user,x.id))) then
    raise exception 'Unavailable' using errcode='42501';
  end if;
  return jsonb_build_object('removing',(
    select jsonb_agg(jsonb_build_object('id',x.id,'label',x.label,'value',x.value,'status',x.status) order by x.id)
    from public.kalmex_stated_facts x where x.user_id=p_user and x.id=any(ids)
  ),'staying',(
    select jsonb_agg(jsonb_build_object('id',x.id,'label',x.label,'value',x.value) order by x.id)
    from public.kalmex_stated_facts x where x.user_id=p_user and x.status='active' and not x.id=any(ids)
      and kalmex_private.fact_seen_by(p_user,who,x)
      and not kalmex_private.fact_trash_hidden(p_user,x.source_thread_id,x.source_turn_id)
      and not kalmex_private.fact_forget_open(p_user,x.id)
      and exists (select from public.kalmex_stated_facts root where root.user_id=p_user and root.id=any(p_facts)
        and root.scope=x.scope and root.person_id is not distinct from x.person_id and root.subject=x.subject)
  )) || (
    with uses as (
      select reader_id as id from kalmex_private.fact_trail where user_id=p_user and fact_id=any(ids)
      union select source_turn_id from public.kalmex_stated_facts where user_id=p_user and id=any(ids)
    )
    select jsonb_build_object('sent',count(*) filter (where r.kind='send'),
                              'saved',count(*) filter (where r.kind='draft' and r.detail ? 'saved_to'))
      from public.kalmex_agent_receipts r
      where r.user_id=p_user and r.author_id=who and r.status='done'
        and r.conversation_id in (select kalmex_private.chats_readable_by(p_user,who))
        and coalesce(r.request_id,r.turn_id) in (select id from uses)
  );
end $$;

CREATE FUNCTION public.kalmex_fact_correct(p_user uuid, p_fact uuid, p_value text, p_valid_from date DEFAULT NULL::date, p_valid_until date DEFAULT NULL::date) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_stated_facts', 'id', array[p_fact::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_stated_facts'], array['id'], array[p_fact::text]);
  return kalmex_private.kalmex_fact_correct(p_user, p_fact, p_value, p_valid_from, p_valid_until);
end $$;

CREATE FUNCTION public.kalmex_fact_forget_begin(p_user uuid, p_fact uuid) RETURNS uuid
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_stated_facts', 'id', array[p_fact::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_stated_facts'], array['id'], array[p_fact::text]);
  return kalmex_private.kalmex_fact_forget_begin(p_user, p_fact);
end $$;

CREATE FUNCTION public.kalmex_fact_forget_facts(p_user uuid, p_forget uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_fact_forget_facts(p_user, p_forget);
end $$;

CREATE FUNCTION public.kalmex_fact_forget_finish(p_user uuid, p_forget uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_fact_forget_finish(p_user, p_forget);
end $$;

CREATE FUNCTION public.kalmex_fact_forget_soft(p_user uuid, p_person uuid, p_facts uuid[], p_request uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  item uuid;
  x public.kalmex_stated_facts;
  f kalmex_private.forgets;
  changes uuid[] := '{}';
  moment timestamptz;
begin
  perform kalmex_private.require_workspace_access(p_user);
  if p_person is null or p_person is distinct from kalmex_private.signed_in_person() or kalmex_private.trusted_caller()
     or coalesce(cardinality(p_facts),0) not between 1 and 200 then
    raise exception 'fact_forget_role' using errcode='42501';
  end if;
  perform kalmex_private.require_ids_in_workspace(p_user,'kalmex_stated_facts','id',p_facts::text[]);
  perform kalmex_private.require_ids_present(p_user,array['kalmex_stated_facts'],array['id'],p_facts::text[]);
  if p_request is not null then
    perform kalmex_private.require_ids_in_workspace(p_user,'kalmex_requests','id',array[p_request::text]);
    if not exists (select from public.kalmex_requests q where q.user_id=p_user and q.id=p_request
                   and q.author_id=p_person and q.conversation_id in (select kalmex_private.chats_readable_by(p_user,p_person))) then
      raise exception 'fact_not_found' using errcode='P0002';
    end if;
  end if;
  perform pg_advisory_xact_lock(hashtextextended('stated_facts:' || p_user::text,0));
  moment := clock_timestamp();
  foreach item in array p_facts loop
    select * into x from public.kalmex_stated_facts where user_id=p_user and id=item for update;
    if not found or not kalmex_private.fact_seen_by(p_user,p_person,x)
       or not kalmex_private.fact_may_change(p_user,p_person,item) then
      raise exception 'fact_forget_role' using errcode='42501';
    end if;
    if x.status not in ('active','unconfirmed') or kalmex_private.fact_forget_open(p_user,item) then
      raise exception 'fact_not_in_force' using errcode='22023';
    end if;
    insert into kalmex_private.forgets(user_id,person_id,roots,facts,first_stated_at,r5_request_ids,kind)
      values (p_user,p_person,'{}',array[item],x.stated_at,'{}','forget') returning * into f;
    perform kalmex_private.forget_provenance(f,true);
    perform kalmex_private.mark_fact_turns(f,moment,p_request);
    update public.kalmex_stated_facts set status='forgotten',forgotten_at=moment,forgotten_by=p_person,
      forgotten_reason=unconfirmed_reason,unconfirmed_reason=null where id=item;
    update kalmex_private.forgets set state='done' where id=f.id;
    changes := array_append(changes,f.id);
  end loop;
  perform kalmex_private.notify_fact_chats(p_user,changes);
  return jsonb_build_object('forgotten',cardinality(changes),'refused',0,'places','{}'::jsonb);
end $$;

CREATE FUNCTION public.kalmex_fact_read_v3(p_user uuid, p_statuses text[] DEFAULT NULL::text[], p_ids uuid[] DEFAULT NULL::uuid[], p_subject text DEFAULT NULL::text) RETURNS SETOF public.kalmex_stated_facts
    LANGUAGE plpgsql
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.require_workspace_access(p_user);
  if cardinality(p_ids) > 200 then
    raise exception 'fact_read_too_many_ids' using errcode = '22023';
  end if;
  perform pg_advisory_xact_lock_shared(hashtextextended('stated_facts:' || p_user::text, 0));
  return query
    select f.* from public.kalmex_stated_facts f
    where f.user_id = p_user and (p_statuses is null or f.status = any(p_statuses))
      and (p_ids is null or f.id = any(p_ids))
      and (p_subject is null or f.subject = p_subject)
      and (f.source_thread_id is null or (f.user_id, f.source_thread_id) not in
           (select * from kalmex_private.fact_hidden_sources(false)))
      and (f.source_turn_id is null or (f.user_id, f.source_turn_id) not in
           (select * from kalmex_private.fact_hidden_sources(true)))
      and not kalmex_private.fact_forget_open(f.user_id, f.id)
    order by (f.status = 'replaced'), f.stated_at desc, f.id desc
    limit 5001;
end $$;

CREATE FUNCTION public.kalmex_fact_remember(p_user uuid, p_turn uuid, p_facts jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_turns', 'id', array[p_turn::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_turns'], array['id'], array[p_turn::text]);
  return kalmex_private.kalmex_fact_remember(p_user, p_turn, p_facts);
end $$;

CREATE FUNCTION public.kalmex_fact_remember_v2(p_user uuid, p_turn uuid, p_facts jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  f jsonb;
  k kalmex_private.answer_kind;
  v_scope text;
  v_person uuid;
  v_prefix text;
  v_named uuid;
  v_target uuid;
  v_result jsonb;
  v_id uuid;
  v_status text;
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_chat_turns', 'id', array[p_turn::text]);
  perform kalmex_private.require_ids_present(p_user, array['kalmex_chat_turns'], array['id'], array[p_turn::text]);
  if jsonb_typeof(p_facts) is distinct from 'array' or jsonb_array_length(p_facts) is distinct from 1 then
    raise exception 'fact_list: expected one fact' using errcode = '22023';
  end if;
  f := p_facts->0;
  k := (f->>'rule_kind')::kalmex_private.answer_kind;
  if k is null then
    if f->>'subject' like 'style.chat.%' or f->>'subject' like 'style.customers.%' then
      raise exception 'fact_style: rule kind required' using errcode = '22023';
    end if;
    return kalmex_private.kalmex_fact_remember(p_user, p_turn, p_facts);
  end if;
  v_scope := f->>'scope';
  v_person := case when v_scope = 'personal' then kalmex_private.signed_in_person() end;
  v_prefix := case when v_scope = 'personal' then 'style.chat.' else 'style.customers.' end;
  if not starts_with(coalesce(f->>'subject',''), v_prefix)
     or (f->>'category') is distinct from (case when v_scope = 'personal' then 'preference' else 'policy' end) then
    raise exception 'fact_style: invalid place' using errcode = '22023';
  end if;
  perform pg_advisory_xact_lock(hashtextextended('stated_facts:' || p_user::text, 0));
  v_named := nullif(f->>'replaces','')::uuid;
  if v_named is not null and not exists (
    select from public.kalmex_stated_facts x where x.user_id = p_user and x.scope = v_scope
      and x.person_id is not distinct from v_person and x.id = v_named and x.status = 'active'
      and starts_with(x.subject, v_prefix) and (x.rule_kind is null or x.rule_kind = k or k = 'other')
  ) then
    raise exception 'fact_replaces: unavailable' using errcode = 'P0002';
  end if;
  if k <> 'other' then
    select x.id into v_target from public.kalmex_stated_facts x
      where x.user_id = p_user and x.scope = v_scope and x.person_id is not distinct from v_person
        and x.status = 'active' and x.rule_kind = k and starts_with(x.subject, v_prefix)
      for update;
    if v_target is not null then
      if (v_named is not null and v_named <> v_target) or f->>'expect_empty' = 'true' then
        raise exception 'fact_rule: changed' using errcode = '40001';
      end if;
      f := f || jsonb_build_object('replaces', v_target);
    end if;
  end if;
  -- The subject/date index still protects ordinary facts. A reused model key
  -- must never end a different kind, including on later window approval.
  if exists (select from public.kalmex_stated_facts x where x.user_id = p_user and x.scope = v_scope
      and x.person_id is not distinct from v_person and x.subject = f->>'subject'
      and x.status in ('active','unconfirmed') and x.rule_kind is distinct from k
      and x.id is distinct from v_named) then
    f := f || jsonb_build_object('subject', v_prefix || k::text || '.' || gen_random_uuid()::text);
  end if;
  v_result := kalmex_private.kalmex_fact_remember(p_user, p_turn, jsonb_build_array(f));
  select result.id, result.status into strict v_id, v_status
    from jsonb_to_recordset(v_result) as result(id uuid, status text);
  if v_status = 'active' and k <> 'other' then
    -- For a bounded exception the previous writer can clear its target.
    -- Never let that make a lower-authority or delayed change outrank the current rule.
    if exists (select from public.kalmex_stated_facts prior join public.kalmex_stated_facts saved
                 on saved.user_id = prior.user_id and saved.id = v_id
               where prior.user_id = p_user and prior.id = v_target and prior.status = 'active'
                 and (prior.stated_at > saved.stated_at
                      or (prior.scope = 'business' and prior.authority > saved.authority))) then
      raise exception 'fact_rule: changed' using errcode = '40001';
    end if;
    -- fact_write already ends its target for ordinary undated replacements.
    -- Identity also spans different dates, including a bounded change.
    update public.kalmex_stated_facts x set status = 'replaced', replaced_at = now(), replaced_by_id = v_id
      where x.user_id = p_user and x.scope = v_scope and x.person_id is not distinct from v_person
        and x.status = 'active' and x.rule_kind = k and x.id <> v_id;
  end if;
  update public.kalmex_stated_facts x set rule_kind = k,
    replaces_id = case when x.status = 'active' then coalesce(x.replaces_id, v_target) else x.replaces_id end
    where x.id = v_id and x.user_id = p_user and (x.rule_kind is null or x.rule_kind = k);
  if not found then
    raise exception 'fact_rule: changed' using errcode = '40001';
  end if;
  return v_result;
end $$;

CREATE FUNCTION public.kalmex_fact_restore(p_user uuid, p_person uuid, p_fact uuid, p_replace uuid DEFAULT NULL::uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  x public.kalmex_stated_facts;
  other public.kalmex_stated_facts;
  changes uuid[];
begin
  perform kalmex_private.require_workspace_access(p_user);
  if p_person is null or p_person is distinct from kalmex_private.signed_in_person() or kalmex_private.trusted_caller() then
    raise exception 'fact_forget_role' using errcode='42501';
  end if;
  perform kalmex_private.require_ids_in_workspace(p_user,'kalmex_stated_facts','id',array[p_fact::text,p_replace::text]);
  perform kalmex_private.require_ids_present(p_user,array['kalmex_stated_facts'],array['id'],array[p_fact::text]);
  perform pg_advisory_xact_lock(hashtextextended('stated_facts:' || p_user::text,0));
  select * into x from public.kalmex_stated_facts where user_id=p_user and id=p_fact for update;
  if not found or not kalmex_private.fact_seen_by(p_user,p_person,x) then
    raise exception 'fact_not_found' using errcode='P0002';
  end if;
  if not kalmex_private.fact_may_change(p_user,p_person,p_fact)
     or (x.forgotten_reason is not null and kalmex_private.fact_member_role(p_user,p_person)='member') then
    raise exception 'fact_forget_role' using errcode='42501';
  end if;
  if x.status<>'forgotten' or kalmex_private.fact_forget_open(p_user,p_fact) then
    raise exception 'fact_not_in_force' using errcode='22023';
  end if;
  select * into other from public.kalmex_stated_facts a where a.user_id=p_user and a.status='active' and x.forgotten_reason is null
    and a.scope=x.scope and a.person_id is not distinct from x.person_id and a.subject=x.subject
    and a.valid_from is not distinct from x.valid_from and a.valid_until is not distinct from x.valid_until for update;
  if found then
    if not kalmex_private.fact_may_change(p_user,p_person,other.id) or kalmex_private.fact_forget_open(p_user,other.id) then
      raise exception 'fact_forget_role' using errcode='42501';
    end if;
    if p_replace is distinct from other.id then
      raise exception 'fact_restore_conflict' using errcode='P0001',detail=other.id::text;
    end if;
    update public.kalmex_stated_facts set status='replaced',replaced_at=now(),replaced_by_id=x.id where id=other.id;
  end if;
  update public.kalmex_stated_facts set status=case when x.forgotten_reason is null then 'active' else 'unconfirmed' end,
    forgotten_by=null,forgotten_at=null,unconfirmed_reason=x.forgotten_reason,forgotten_reason=null,
    replaces_id=coalesce(other.id,x.replaces_id) where id=x.id;
  with changed as (
    update kalmex_private.forgets set state='restored' where user_id=p_user and kind='forget' and state='done'
      and facts=array[p_fact] returning id
  ) select array_agg(id) into changes from changed;
  delete from public.kalmex_turn_marks where user_id=p_user and fact_id=p_fact and kind='forgotten';
  perform kalmex_private.notify_fact_chats(p_user,changes);
  return jsonb_build_object('id',p_fact,'status',case when x.forgotten_reason is null then 'active' else 'unconfirmed' end);
end $$;

CREATE FUNCTION public.kalmex_fact_undo(p_user uuid, p_fact uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_stated_facts', 'id', array[p_fact::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_stated_facts'], array['id'], array[p_fact::text]);
  return kalmex_private.kalmex_fact_undo(p_user, p_fact);
end $$;

CREATE FUNCTION public.kalmex_flags_snapshot() RETURNS jsonb
    LANGUAGE sql STABLE
    SET search_path TO 'public'
    AS $$
  select jsonb_build_object(
    'flags', coalesce((select jsonb_agg(jsonb_build_object('key', f.key, 'enabled', f.enabled, 'everyone', f.everyone) order by f.key)
                       from kalmex_feature_flags f), '[]'::jsonb),
    'read_at', now())
$$;

CREATE FUNCTION public.kalmex_forget_abort(p_user uuid, p_forget uuid) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_forget_abort(p_user, p_forget);
end $$;

CREATE FUNCTION public.kalmex_forget_hide(p_user uuid, p_forget uuid, p_rows jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_forget_hide(p_user, p_forget, p_rows);
end $$;

CREATE FUNCTION public.kalmex_forget_scan_close(p_user uuid, p_forget uuid) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_forget_scan_close(p_user, p_forget);
end $$;

CREATE FUNCTION public.kalmex_forget_scan_page_v2(p_user uuid, p_forget uuid, p_after uuid, p_limit integer) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_forget_scan_page_v2(p_user, p_forget, p_after, p_limit);
end $$;

CREATE FUNCTION public.kalmex_front_beat(p_user uuid, p_request uuid, p_lease uuid, p_end boolean DEFAULT false) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_requests', 'id', array[p_request::text]);
  return kalmex_private.kalmex_front_beat(p_user, p_request, p_lease, p_end);
end $$;

CREATE FUNCTION public.kalmex_front_begin(p_user uuid, p_conversation uuid, p_request uuid, p_message text, p_origin text, p_origin_ref uuid, p_call jsonb, p_holder text DEFAULT NULL::text, p_person uuid DEFAULT NULL::uuid, p_default_cap numeric DEFAULT NULL::numeric) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_sessions', 'id', array[p_conversation::text]);
  perform kalmex_private.require_chat_access(v_workspace, 'write', p_conversation);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_requests', 'id', array[p_request::text]);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_turns', 'id', array[p_request::text]);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_requests', 'id', array[p_origin_ref::text]);
  return kalmex_private.kalmex_front_begin(p_user, p_conversation, p_request, p_message, p_origin, p_origin_ref, p_call, p_holder, p_person, p_default_cap);
end $$;

CREATE FUNCTION public.kalmex_front_release(p_user uuid, p_conversation uuid, p_request uuid, p_holder text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_sessions', 'id', array[p_conversation::text]);
  perform kalmex_private.require_chat_access(v_workspace, 'write', p_conversation);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_requests', 'id', array[p_request::text]);
  return kalmex_private.kalmex_front_release(p_user, p_conversation, p_request, p_holder);
end $$;

CREATE FUNCTION public.kalmex_list_workspaces() RETURNS TABLE(id uuid, name text, role text, last_used_at timestamp with time zone, member_count bigint)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select w.id, w.name, m.role, m.last_used_at,
         (select count(*) from public.workspace_members x where x.workspace_id = w.id)
  from public.workspace_members m join public.workspaces w on w.id = m.workspace_id
  where m.user_id = kalmex_private.signed_in_person() and w.deleted_at is null
  order by m.last_used_at desc nulls last, w.created_at
$$;

CREATE FUNCTION public.kalmex_live_marks(p_keys jsonb) RETURNS TABLE(user_id uuid, person_id uuid, seq bigint)
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.refuse_named_workspace();
  if p_keys is null or jsonb_typeof(p_keys) <> 'array' then
    raise exception 'p_keys is a list of [business, person] pairs' using errcode = '22023';
  end if;
  if jsonb_array_length(p_keys) > 20000 then
    raise exception 'at most 20000 pairs in one read' using errcode = '22023';
  end if;
  return query
    select m.user_id, m.person_id, m.seq
    from kalmex_private.live_marks m
    join (select distinct kalmex_private.live_uuid(k ->> 0) as b, kalmex_private.live_uuid(k ->> 1) as p
          from jsonb_array_elements(p_keys) k
          where jsonb_typeof(k) = 'array') w
      on m.user_id = w.b and m.person_id = w.p;
end $$;

COMMENT ON FUNCTION public.kalmex_live_marks(p_keys jsonb) IS 'The newest note number of each [business, person] pair the calling backend process has a live line for; service role only (scope job:live_marks), never with a business named; it only decides which local lines to wake.';

CREATE FUNCTION public.kalmex_live_marks(p_keys jsonb, p_sessions uuid[], p_after bigint) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
    changes jsonb;
    cursor_id bigint;
begin
    perform kalmex_private.refuse_named_workspace();
    select coalesce(jsonb_agg(to_jsonb(e) order by e.id), '[]'::jsonb), max(e.id)
    into changes, cursor_id
    from (
        select id, workspace_id, person_id, kind, created_at
        from public.workspace_access_events
        where case when p_after is null then created_at >= now() - interval '2 minutes'
                   else id > p_after end
        order by id limit 500
    ) e;
    return jsonb_build_object(
        'events', changes,
        'cursor', coalesce(cursor_id, p_after, (select max(id) from public.workspace_access_events), 0),
        'alive', array(select public.kalmex_live_sign_ins(p_sessions)),
        'marks', array(select to_jsonb(m) from public.kalmex_live_marks(p_keys) m)
    );
end $$;

CREATE FUNCTION public.kalmex_live_notes_purge(p_keep_seconds integer DEFAULT 3600) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  n integer;
begin
  perform kalmex_private.refuse_named_workspace();
  delete from public.kalmex_live_notes
  where created_at < now() - make_interval(secs => greatest(60, coalesce(p_keep_seconds, 3600)))
     or not exists (select 1 from auth.users u where u.id = person_id);
  get diagnostics n = row_count;
  delete from kalmex_private.live_marks m where not exists (select 1 from auth.users u where u.id = m.person_id);
  return n;
end $$;

CREATE FUNCTION public.kalmex_live_sign_ins(p_sessions uuid[]) RETURNS SETOF uuid
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select s.id from auth.sessions s
  where s.id = any(coalesce(p_sessions, '{}'::uuid[])) and (s.not_after is null or s.not_after > now())
$$;

CREATE FUNCTION public.kalmex_mind_action_again(p_user uuid, p_action uuid, p_error text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  a public.kalmex_chat_approvals;
begin
  perform kalmex_private.require_workspace_access(p_user);
  select * into a from public.kalmex_chat_approvals x where x.id = p_action and x.user_id = p_user for update;
  if not found or a.author_id is distinct from kalmex_private.signed_in_person() then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', a.conversation_id);
  if a.kind <> 'mind.act' or a.status <> 'failed' or a.error is distinct from p_error
     or a.expires_at <= clock_timestamp()
     -- Stored ACTION_ERRORS from chat_approvals. An unknown outcome is never safe to retry.
     or a.error in ('The action did not finish in time. Check it before asking again.',
                    'The result was not confirmed. It may have happened; check it before asking again.') then
    return null;
  end if;
  update public.kalmex_chat_approvals x
     set status = 'approved', claim = gen_random_uuid(), executions = 0, decided_at = now(), finished_at = null,
         result = null, error = null,
         payload = x.payload || jsonb_build_object('tries', coalesce((x.payload ->> 'tries')::int, 0) + 1)
   where x.id = a.id returning * into a;
  return to_jsonb(a);
end $$;

CREATE FUNCTION public.kalmex_mind_action_change(p_user uuid, p_action uuid, p_key text, p_value text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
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

CREATE FUNCTION public.kalmex_mind_action_event(p_user uuid, p_action uuid, p_type text, p_data jsonb, p_event_id uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  a public.kalmex_chat_approvals;
  v_seq bigint;
begin
  perform kalmex_private.require_workspace_access(p_user);
  select * into a from public.kalmex_chat_approvals x where x.id = p_action and x.user_id = p_user;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', a.conversation_id);
  if a.kind <> 'mind.act' or p_type not in ('action.opened', 'action.changed') or p_type is null or p_event_id is null
     or jsonb_typeof(p_data) is distinct from 'object' or p_data ->> 'action_id' is distinct from a.id::text then
    raise exception 'An action event names its action' using errcode = '22023';
  end if;
  perform pg_advisory_xact_lock(hashtextextended(a.conversation_id::text, 0));
  select i.seq into v_seq from kalmex_private.request_event_ids i
  where i.conversation_id = a.conversation_id and i.event_id = p_event_id and i.user_id = p_user;
  if found then
    return jsonb_build_object('seq', v_seq, 'replay', true);
  end if;
  v_seq := kalmex_private.request_event_append(p_user, a.conversation_id, a.turn_id, p_type, p_data);
  insert into kalmex_private.request_event_ids (conversation_id, event_id, user_id, seq)
  values (a.conversation_id, p_event_id, p_user, v_seq);
  return jsonb_build_object('seq', v_seq);
end $$;

CREATE FUNCTION public.kalmex_mind_action_takeover(p_user uuid, p_conversation uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_out jsonb;
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_chat_sessions', 'id', array[p_conversation::text]);
  perform kalmex_private.require_chat_access(p_user, 'write', p_conversation);
  with stuck as (
    select x.id, x.decided_at from public.kalmex_chat_approvals x
    where x.user_id = p_user and x.conversation_id = p_conversation and x.kind = 'mind.act' and x.status = 'approved'
      and x.author_id = kalmex_private.signed_in_person() and x.claim is not null
      and greatest(x.decided_at, coalesce((x.payload ->> 'taken_at')::timestamptz, x.decided_at))
          < now() - interval '90 seconds'
    for update skip locked
  ), taken as (
    update public.kalmex_chat_approvals x
       set claim = gen_random_uuid(), payload = x.payload || jsonb_build_object('taken_at', now())
      from stuck where x.id = stuck.id returning x.*
  )
  select coalesce(jsonb_agg(to_jsonb(taken)), '[]'::jsonb) into v_out from taken;
  return v_out;
end $$;

CREATE FUNCTION public.kalmex_mind_action_undone(p_user uuid, p_action uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  a public.kalmex_chat_approvals;
begin
  perform kalmex_private.require_workspace_access(p_user);
  select * into a from public.kalmex_chat_approvals x where x.id = p_action and x.user_id = p_user for update;
  if not found or a.author_id is distinct from kalmex_private.signed_in_person() then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', a.conversation_id);
  if a.kind <> 'mind.act' or a.status <> 'done' then
    raise exception 'not done' using errcode = '55000';
  end if;
  update public.kalmex_chat_approvals x
     set result = x.result || jsonb_build_object('undone_at', coalesce(x.result -> 'undone_at', to_jsonb(now())))
   where x.id = a.id returning * into a;
  return to_jsonb(a);
end $$;

CREATE FUNCTION public.kalmex_mind_answered(p_user uuid, p_question uuid, p_request uuid) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  r public.kalmex_requests;
begin
  perform kalmex_private.require_workspace_access(p_user);
  select * into r from public.kalmex_requests q where q.id = p_request and q.user_id = p_user;
  if not found or not exists (select 1 from public.kalmex_requests q where q.id = p_question and q.user_id = p_user) then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  perform pg_advisory_xact_lock(hashtextextended(r.conversation_id::text, 0));
  if not exists (select 1 from public.kalmex_requests q join public.kalmex_request_answers a on a.request_id = q.id
                 where q.id = p_question and q.conversation_id = r.conversation_id and q.author_id = r.author_id
                   and q.seq < r.seq and a.form is not null)
     -- one answer stands; one that failed before any outcome did nothing, so the next message answers the question
     or exists (select 1 from public.kalmex_request_events e
                left join public.kalmex_requests b on b.id::text = e.data ->> 'by_request_id' and b.user_id = e.user_id
                where e.conversation_id = r.conversation_id and e.request_id = p_question and e.type = 'form.answered'
                  and (b.id = r.id or (b.state = 'failed' and b.outcome is null) is not true)) then
    return false;
  end if;
  perform kalmex_private.request_event_append(p_user, r.conversation_id, p_question, 'form.answered',
    jsonb_build_object('form_request_id', p_question, 'by_request_id', p_request));
  return true;
end $$;

CREATE FUNCTION public.kalmex_mind_card_closed(p_user uuid, p_action uuid) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  a public.kalmex_chat_approvals;
begin
  perform kalmex_private.require_workspace_access(p_user);
  select * into a from public.kalmex_chat_approvals x where x.id = p_action and x.user_id = p_user for update;
  if not found or a.author_id is distinct from kalmex_private.signed_in_person() then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', a.conversation_id);
  if a.kind <> 'mind.act' or a.status <> 'pending' then
    return false;
  end if;
  update public.kalmex_chat_approvals x
     set status = 'rejected', decided_at = now(), result = jsonb_build_object('replaced_by', 'said')
   where x.id = a.id;
  return true;
end $$;

CREATE FUNCTION public.kalmex_mind_document(p_user uuid, p_request uuid, p_id uuid, p_title text, p_body text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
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

CREATE FUNCTION public.kalmex_mind_facts_back(p_user uuid, p_person uuid, p_facts uuid[]) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  item uuid;
  n integer := 0;
begin
  perform kalmex_private.require_workspace_access(p_user);
  if p_person is null or p_person is distinct from kalmex_private.signed_in_person() then
    raise exception 'fact_forget_role' using errcode = '42501';
  end if;
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_stated_facts', 'id', p_facts::text[]);
  perform kalmex_private.require_ids_present(p_user, array['kalmex_stated_facts'], array['id'], p_facts::text[]);
  perform pg_advisory_xact_lock(hashtextextended('stated_facts:' || p_user::text, 0));
  foreach item in array p_facts loop
    if exists (select 1 from public.kalmex_stated_facts x where x.id = item and x.user_id = p_user and x.status = 'forgotten') then
      perform public.kalmex_fact_restore(p_user, p_person, item, null);
      n := n + 1;
    end if;
  end loop;
  return n;
end $$;

CREATE FUNCTION public.kalmex_mind_job_end(p_user uuid, p_job uuid, p_request uuid, p_message text, p_answer jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  j public.kalmex_mind_jobs;
  r public.kalmex_requests;
  v_seq bigint;
begin
  perform kalmex_private.require_workspace_access(p_user);
  select * into j from public.kalmex_mind_jobs x where x.id = p_job and x.user_id = p_user;
  if not found or j.author_id is distinct from kalmex_private.signed_in_person() then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', j.conversation_id);
  if p_request is null or coalesce(btrim(p_message), '') = '' or jsonb_typeof(p_answer) is distinct from 'object' then
    raise exception 'The end of a job needs its words' using errcode = '22023';
  end if;
  -- the rule's order: the message (there when this is asked again), then the chat
  perform 1 from public.kalmex_requests q where q.id = p_request for no key update;
  perform 1 from public.kalmex_requests q where q.id = j.request_id for key share;
  perform pg_advisory_xact_lock(hashtextextended(j.conversation_id::text, 0));
  select * into r from public.kalmex_requests q where q.id = p_request;
  if found then
    if r.user_id <> p_user then
      raise exception 'not found in this business' using errcode = '42501';
    end if;
    if r.conversation_id <> j.conversation_id or r.origin <> 'schedule' then
      raise exception 'Message identity conflict' using errcode = '23505';
    end if;
    return jsonb_build_object('replay', true, 'request_id', r.id);
  end if;
  select coalesce(max(q.seq), 0) + 1 into v_seq from public.kalmex_requests q where q.conversation_id = j.conversation_id;
  insert into public.kalmex_chat_turns (id, user_id, conversation_id, message, status, author_id)
  values (p_request, p_user, j.conversation_id, p_message, 'working', j.author_id);
  insert into public.kalmex_requests (id, user_id, conversation_id, author_id, seq, origin, origin_ref, message)
  values (p_request, p_user, j.conversation_id, j.author_id, v_seq, 'schedule', j.request_id, p_message);
  perform kalmex_private.request_event_append(p_user, j.conversation_id, p_request, 'request.received',
    jsonb_build_object('author_id', j.author_id, 'message', kalmex_private.event_text(p_message), 'origin', 'schedule',
                       'origin_ref', j.request_id, 'request_seq', v_seq));
  return kalmex_private.request_answer_core(p_user, p_request,
    p_answer || jsonb_build_object('kind', 'answer', 'written_by', 'conversation'));
end $$;

CREATE FUNCTION public.kalmex_mind_job_holds(p_user uuid, p_job uuid, p_worker uuid) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  n integer;
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_mind_jobs', 'id', array[p_job::text]);
  if not exists (select 1 from public.kalmex_mind_jobs j where j.id = p_job and j.user_id = p_user
                   and j.author_id = kalmex_private.signed_in_person() and j.state = 'running' and j.worker = p_worker) then
    return null;
  end if;
  update public.kalmex_usage_ledger l
     set status = 'expired', cost_usd = l.input_estimate_usd, basis = 'estimated', settled_at = now(),
         reason = 'the server stopped during this call; charged from the input size'
   where l.user_id = p_user and l.build = 'mind:' || p_job::text and l.status = 'reserved';
  get diagnostics n = row_count;
  return n;
end $$;

CREATE FUNCTION public.kalmex_mind_job_key(p_user uuid, p_job uuid, p_sealed jsonb) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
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

CREATE FUNCTION public.kalmex_mind_job_limit(p_user uuid, p_action uuid) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  a public.kalmex_chat_approvals;
begin
  perform kalmex_private.require_workspace_access(p_user);
  select * into a from public.kalmex_chat_approvals x where x.id = p_action and x.user_id = p_user;
  if not found or a.author_id is distinct from kalmex_private.signed_in_person() then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  if a.kind <> 'mind.act' or a.status not in ('approved', 'done') or a.payload ->> 'tool' is distinct from 'job_limit' then
    return false;
  end if;
  update public.kalmex_mind_jobs j
     set limit_usd = greatest(j.limit_usd, (a.payload #>> '{content,limit_usd}')::numeric)
   where j.id = (a.payload #>> '{content,job}')::uuid and j.user_id = p_user and j.author_id = a.author_id
     and j.conversation_id = a.conversation_id;
  return found;
end $$;

CREATE FUNCTION public.kalmex_mind_jobs_left() RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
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

CREATE FUNCTION public.kalmex_mind_keep(p_user uuid, p_request uuid, p_part text, p_content jsonb) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  r public.kalmex_requests;
begin
  perform kalmex_private.require_workspace_access(p_user);
  select * into r from public.kalmex_requests q where q.id = p_request and q.user_id = p_user;
  if not found then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  if p_part is null or not (p_part in ('mind', 'mind_summary', 'flow') or p_part ~ '^wrong:[0-9a-f-]{36}$')
     or jsonb_typeof(p_content) is distinct from 'object' or pg_column_size(p_content) > 400000 then
    raise exception 'A read names its part and its content' using errcode = '22023';
  end if;
  insert into public.kalmex_request_reads (request_id, user_id, conversation_id, part, content)
  values (r.id, p_user, r.conversation_id, p_part, p_content) on conflict (request_id, part) do nothing;
  return true;
end $_$;

CREATE FUNCTION public.kalmex_mind_used(p_user uuid, p_request uuid, p_facts uuid[]) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  r public.kalmex_requests;
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_requests', 'id', array[p_request::text]);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_stated_facts', 'id', p_facts::text[]);
  select * into r from public.kalmex_requests q where q.id = p_request and q.user_id = p_user;
  if not found or r.author_id is distinct from kalmex_private.signed_in_person() or coalesce(cardinality(p_facts), 0) > 5000 then
    raise exception 'not found in this business' using errcode = '42501';
  end if;
  perform kalmex_private.require_chat_access(p_user, 'write', r.conversation_id);
  perform kalmex_private.link_fact_sources(p_user, r.id, r.author_id, jsonb_build_object('fact', to_jsonb(p_facts)));
  return true;
end $$;

CREATE FUNCTION public.kalmex_model_choice_inputs(p_user uuid, p_kind text, p_chat uuid, p_models text[]) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_directory', 'id', array[p_chat::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_directory'], array['id'], array[p_chat::text]);
  return kalmex_private.kalmex_model_choice_inputs(p_user, p_kind, p_chat, p_models);
end $$;

CREATE FUNCTION public.kalmex_model_measurements(p_user uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_model_measurements(p_user);
end $$;

CREATE FUNCTION public.kalmex_model_retired_move_v2(p_user uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_model_retired_move_v2(p_user);
end $$;

CREATE FUNCTION public.kalmex_model_visible_ids(p_user uuid, p_kind text, p_ids uuid[]) RETURNS uuid[]
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.require_workspace_access(p_user);
  if p_kind not in ('request', 'turn', 'chat', 'result') or p_kind is null then
    raise exception 'Invalid model source kind' using errcode = '22023';
  end if;
  perform kalmex_private.require_ids_in_workspace(p_user,
    case p_kind when 'request' then 'kalmex_requests' when 'turn' then 'kalmex_chat_turns'
                when 'result' then 'kalmex_chat_results' else 'kalmex_chat_sessions' end,
    'id', p_ids::text[]);
  return array(
    with chats as materialized (
      select d.id from public.kalmex_chat_directory d
      where d.user_id = p_user
        and not kalmex_private.chat_hidden(p_user, d.id)
        and (kalmex_private.trusted_caller() or d.shared_at is not null
             or d.author_id = (select kalmex_private.signed_in_person()))
    )
    select q.id from public.kalmex_requests q join chats c on c.id = q.conversation_id
    where p_kind = 'request' and q.user_id = p_user and q.id = any(p_ids)
      and not kalmex_private.model_request_hidden(p_user, q.id)
    union all
    select t.id from public.kalmex_chat_turns t join chats c on c.id = t.conversation_id
    where p_kind = 'turn' and t.user_id = p_user and t.id = any(p_ids)
      and not kalmex_private.model_is_hidden(p_user, 'turn', t.id)
      and not kalmex_private.model_request_hidden(p_user, t.id)
    union all
    select c.id from chats c
    where p_kind = 'chat' and c.id = any(p_ids)
      and not kalmex_private.model_chat_affected(p_user, c.id)
    union all
    select r.id from public.kalmex_chat_results r
    left join public.kalmex_result_requests q on q.result_id = r.id and q.user_id = p_user
    where p_kind = 'result' and r.user_id = p_user and r.id = any(p_ids)
      and (kalmex_private.trusted_caller() or r.shared_at is not null
           or r.author_id = (select kalmex_private.signed_in_person())
           or r.conversation_id in (select c.id from chats c))
      and not kalmex_private.chat_hidden(p_user, r.conversation_id)
      and case when q.request_id is not null then not kalmex_private.model_request_hidden(p_user, q.request_id)
               else r.conversation_id is not null and not kalmex_private.model_chat_affected(p_user, r.conversation_id)
          end
  );
end $$;

CREATE FUNCTION public.kalmex_my_sign_ins() RETURNS TABLE(id uuid, created_at timestamp with time zone, last_seen timestamp with time zone, user_agent text, aal text, device_label text, country text, current boolean)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select s.id, s.created_at,
         greatest(s.created_at, s.updated_at, s.refreshed_at::timestamptz, i.seen_at),
         s.user_agent, s.aal::text, nullif(d.label, ''), i.country,
         s.id::text = (auth.jwt() ->> 'session_id')
  from auth.sessions s
  left join kalmex_private.account_sign_ins i on i.session_id = s.id and i.person_id = s.user_id
  left join kalmex_private.account_devices d on d.id = i.device_id
  where s.user_id = kalmex_private.signed_in_person()
    and (s.not_after is null or s.not_after > now())
    and kalmex_private.second_step_ok()
  order by 3 desc
  limit 200
$$;

CREATE FUNCTION public.kalmex_not_me(p_code_hash text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  v_alert kalmex_private.account_alerts%rowtype;
  v_since timestamptz;
  v_changed timestamptz;
  v_current text;
  v_address text;
  v_outcome text := 'unchanged';
  v_factors integer;
begin
  if p_code_hash is null or p_code_hash !~ '^[0-9a-f]{64}$' then
    return null;
  end if;
  select * into v_alert from kalmex_private.account_alerts a
  where a.code_hash = p_code_hash and a.used_at is null and a.expires_at > now()
    -- a code opened by a person's own call dies with the session it was opened in, also when that call and the use of
    -- another link crossed each other
    and (a.sent_to is not null
         or not exists (select 1 from kalmex_private.account_alerts p
                        where p.person_id = a.person_id and p.used_at >= coalesce(a.session_started_at, a.created_at)))
  for update;
  if not found then
    return null;
  end if;
  update kalmex_private.account_alerts a set used_at = now() where a.id = v_alert.id;
  select u.email::text into v_current from auth.users u where u.id = v_alert.person_id for update;
  v_since := coalesce(v_alert.session_started_at,
                      (select s.created_at from auth.sessions s where s.id = v_alert.session_id),
                      v_alert.created_at - interval '10 minutes');

  v_address := coalesce(v_alert.sent_to, kalmex_private.address_at(v_alert.person_id, v_alert.created_at));
  if lower(v_address) is distinct from lower(v_current)
     and kalmex_private.address_may_return(v_alert.person_id, v_address, v_current) then
    select max(c.changed_at) into v_changed from kalmex_private.account_address_changes c
    where c.person_id = v_alert.person_id and lower(c.old_address) = lower(v_address);
    v_since := least(v_since, v_changed);
    -- a sign-up with this address that nobody ever confirmed holds nothing: it does not keep the address
    with freed as (
      update auth.users u set email = null, confirmation_token = '', updated_at = now()
      where lower(u.email) = lower(v_address) and u.id <> v_alert.person_id
        and u.email_confirmed_at is null and u.last_sign_in_at is null
      returning u.id)
    delete from auth.one_time_tokens t using freed where t.user_id = freed.id;
    begin
      update auth.users u set email = v_address, updated_at = now() where u.id = v_alert.person_id;
      update auth.identities i set identity_data = i.identity_data || jsonb_build_object('email', v_address), updated_at = now()
      where i.user_id = v_alert.person_id and i.provider = 'email';
      v_current := v_address;
      v_outcome := 'restored';
      -- mails that wait for an address the account no longer has
      delete from kalmex_private.account_mails m
      where m.person_id = v_alert.person_id and lower(m.sent_to) <> lower(v_address)
        and not kalmex_private.address_may_return(v_alert.person_id, m.sent_to, v_address);
    exception when unique_violation then
      v_outcome := 'taken';
    end;
  end if;

  -- Every other open code of the account closes with this one. One kind stays: a link that went to an address the account
  -- had before the address of this link. Otherwise somebody who moved the account to their own mailbox could press the
  -- alert that arrives there and so close the owner's way back.
  update kalmex_private.account_alerts a set used_at = now()
  where a.person_id = v_alert.person_id and a.used_at is null
    and (a.sent_to is null or not kalmex_private.address_may_return(v_alert.person_id, a.sent_to, v_address));

  delete from kalmex_private.account_devices d
  where d.person_id = v_alert.person_id
    and d.id = (select i.device_id from kalmex_private.account_sign_ins i
                where i.session_id = v_alert.session_id and i.person_id = v_alert.person_id);
  -- two-step factors, recovery codes and outside sign-ins added by that sign-in or since: the intruder's way back in
  delete from auth.mfa_factors f where f.user_id = v_alert.person_id and f.created_at >= v_since;
  get diagnostics v_factors = row_count;
  delete from kalmex_private.account_recovery_codes c where c.person_id = v_alert.person_id and c.created_at >= v_since;
  delete from auth.identities i where i.user_id = v_alert.person_id and i.provider <> 'email' and i.created_at >= v_since;
  -- the password goes too, and every link that could set one or move the address
  update auth.users u set encrypted_password = '', confirmation_token = '', recovery_token = '', reauthentication_token = '',
    email_change = '', email_change_token_new = '', email_change_token_current = '', email_change_confirm_status = 0,
    email_change_sent_at = null, updated_at = now(),
    banned_until = case when v_outcome = 'taken' then now() + interval '100 years' else u.banned_until end
  where u.id = v_alert.person_id;
  delete from auth.one_time_tokens t where t.user_id = v_alert.person_id;
  if to_regclass('auth.flow_state') is not null then      -- half-finished sign-ins, which could still become a session
    execute 'delete from auth.flow_state f where f.user_id = $1' using v_alert.person_id;
  end if;
  delete from auth.sessions s where s.user_id = v_alert.person_id;

  if v_outcome <> 'taken' and coalesce(v_current, '') <> '' then
    if v_factors > 0 then
      insert into kalmex_private.account_mails (person_id, kind, sent_to, details)
      values (v_alert.person_id, 'two-step-removed', v_current, jsonb_build_object('at', now(), 'not_me_used', true));
    end if;
    insert into kalmex_private.account_mails (person_id, kind, sent_to) values (v_alert.person_id, 'password-reset', v_current);
  end if;
  return jsonb_build_object('person_id', v_alert.person_id, 'factors_removed', v_factors, 'address', v_outcome);
end $_$;

CREATE FUNCTION public.kalmex_notice_context(p_workspace uuid DEFAULT NULL::uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_user uuid := kalmex_private.signed_in_person();
  v_ws uuid;
  v_role text;
  v_owner text;
begin
  if v_user is null then
    raise exception 'sign in first' using errcode = '42501';
  end if;
  select m.workspace_id, m.role into v_ws, v_role
  from public.workspace_members m
  where m.user_id = v_user and (p_workspace is null or m.workspace_id = p_workspace)
  order by m.last_used_at desc nulls last, m.created_at
  limit 1;
  if v_ws is null and p_workspace is not null then      -- a business named by someone outside it is refused, never answered
    raise exception 'workspace access denied' using errcode = '42501';
  end if;
  if v_ws is null then
    return '{}'::jsonb;
  end if;
  select kalmex_private.fact_person_name(o.user_id) into v_owner
  from public.workspace_members o
  where o.workspace_id = v_ws and o.role = 'owner'
  order by o.created_at
  limit 1;
  return jsonb_build_object('role', v_role, 'owner_name', v_owner);
end $$;

CREATE FUNCTION public.kalmex_open_item_claim(p_user uuid, p_chat uuid, p_request uuid, p_mode text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  me uuid := kalmex_private.signed_in_person();
  body jsonb;
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_chat_directory', 'id', array[p_chat::text]);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_requests', 'id', array[p_request::text]);
  perform kalmex_private.require_chat_access(p_user, 'write', p_chat);
  if not exists (select 1 from public.kalmex_requests q
    where q.user_id=p_user and q.id=p_request and q.author_id=me and q.conversation_id=p_chat)
    or exists (select 1 from kalmex_private.open_item_answers d
        where d.person_id=me and d.user_id=p_user and d.display_request=p_request and d.listed)
    then return '{"items":[],"more":0}'::jsonb; end if;
  body := public.kalmex_open_items_delivery(p_user,p_chat,p_request,p_mode);
  if p_mode='claim' then
    insert into kalmex_private.open_item_answers
      (person_id,user_id,display_request,item_kind,item_id,shown_at,position,more)
    select me,p_user,p_request,d.item_kind,d.item_id,d.shown_at,v.n,(body->>'more')::integer
    from jsonb_array_elements(body->'items') with ordinality v(x,n)
    join kalmex_private.open_item_delivery d on d.person_id=me and d.user_id=p_user
      and d.display_request=p_request and d.item_id=(v.x->>'id')::uuid and d.item_kind=v.x->>'kind'
    on conflict do nothing;
  elsif p_mode='dismiss' then
    -- The cursor may already point to a newer answer.
    update kalmex_private.open_item_answers d set dismissed_at=coalesce((select latest.dismissed_at
      from kalmex_private.open_item_delivery latest where latest.person_id=me and latest.user_id=p_user
        and latest.display_request=p_request and latest.item_id=d.item_id and latest.item_kind=d.item_kind),now())
    where d.person_id=me and d.user_id=p_user and d.display_request=p_request and d.dismissed_at is null;
    update kalmex_private.open_item_delivery latest set dismissed_at=clock_timestamp()
    from kalmex_private.open_item_answers d
    where d.person_id=me and d.user_id=p_user and d.display_request=p_request
      and latest.person_id=me and latest.user_id=p_user and latest.display_request<>p_request
      and latest.item_id=d.item_id and latest.item_kind=d.item_kind and latest.dismissed_at is null;
  end if;
  return body;
end $$;

CREATE FUNCTION public.kalmex_open_item_rows(p_user uuid, p_chat uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    SET jit TO 'off'
    AS $$
declare
  me uuid := kalmex_private.signed_in_person();
  result jsonb;
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_chat_directory', 'id', array[p_chat::text]);
  perform kalmex_private.require_chat_access(p_user, 'read', p_chat);
  if not exists (
    select 1 from public.kalmex_requests q join kalmex_private.open_item_answers d
      on d.user_id=q.user_id and d.display_request=q.id and d.person_id=me
    where q.user_id=p_user and q.conversation_id=p_chat
  ) then return '{}'::jsonb; end if;

  with readable as materialized (select id from kalmex_private.chats_readable_by(p_user,me) c(id)),
  delivered as materialized (
    select d.* from kalmex_private.open_item_answers d
    join public.kalmex_requests q on q.id=d.display_request and q.user_id=d.user_id
    join readable c on c.id=q.conversation_id
    where d.user_id=p_user and d.person_id=me and q.conversation_id=p_chat
      and not kalmex_private.model_request_hidden(p_user,q.id)
      and not d.listed
  ), sources as (
    select d.*,coalesce(a.conversation_id,r.conversation_id) as chat_id,
      coalesce(a.turn_id,r.request_id,r.turn_id) as request_id,
      a.title as label, a.kind='email.send' as email,
      coalesce(a.created_at,r.updated_at,r.created_at) as since_at, a.expires_at,
      case when a.status='rejected' then 'refused'
           when a.status='approved' then 'approved'
           when a.status='expired' or (a.status='pending' and a.expires_at<=now()) then 'expired'
           when a.status='failed' then 'failed'
           else 'done' end as resolved
    from delivered d
    left join public.kalmex_chat_approvals a on d.item_kind='approval' and a.id=d.item_id
      and a.user_id=p_user and a.author_id=d.person_id
    left join public.kalmex_agent_receipts r on d.item_kind='not_confirmed' and r.id=d.item_id
      and r.user_id=p_user and r.author_id=d.person_id
    where not kalmex_private.model_is_hidden(p_user,'turn',coalesce(a.turn_id,r.turn_id))
  ), lines as (
    select s.display_request, jsonb_build_object('listed',bool_or(s.listed),'more',max(s.more),
      'items',jsonb_agg(jsonb_build_object('id',s.item_id,'kind',s.item_kind,'shown_at',s.shown_at,
        'dismissed_at',s.dismissed_at,'chat_id',s.chat_id,'request_id',s.request_id,
        'since_at',s.since_at,'email',s.email,'expires_at',s.expires_at,
        'title',case when s.item_kind<>'not_confirmed' and q.routing->'tainted'='false'::jsonb
          and q.routing->'outside' is distinct from 'true'::jsonb then s.label end,
        'status',case when live.id is not null then 'waiting' else s.resolved end)
        order by s.position,s.expires_at nulls last,(s.item_kind='not_confirmed') desc,s.since_at,s.item_id)) as line
    from sources s join readable c on c.id=s.chat_id
    left join public.kalmex_requests q on q.id=s.request_id and q.user_id=p_user and q.conversation_id=s.chat_id
    left join kalmex_private.open_items(p_user) live on live.id=s.item_id and live.kind=s.item_kind
    where not kalmex_private.model_request_hidden(p_user,s.request_id)
    group by s.display_request
  )
  select coalesce(jsonb_object_agg(display_request,line),'{}'::jsonb) into result from lines;
  return result;
end $$;

CREATE FUNCTION public.kalmex_open_items(p_user uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.require_workspace_access(p_user);
  return coalesce((select jsonb_agg(to_jsonb(i) order by i.expires_at nulls last,
    (i.kind = 'not_confirmed') desc, i.since_at, i.id)
    from (select * from kalmex_private.open_items(p_user) limit 201) i), '[]'::jsonb);
end $$;

CREATE FUNCTION public.kalmex_open_items_delivery(p_user uuid, p_chat uuid, p_request uuid, p_mode text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_me uuid := kalmex_private.signed_in_person();
  v_now timestamptz := clock_timestamp();
  v_empty constant jsonb := '{"items":[],"more":0}'::jsonb;
  v_items jsonb;
  v_count integer;
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_chat_directory', 'id', array[p_chat::text]);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_requests', 'id', array[p_request::text]);
  if v_me is null or p_mode is null or p_mode not in ('claim', 'check', 'dismiss') or not exists (
    select 1 from public.kalmex_requests q
    join kalmex_private.chats_readable_by(p_user, v_me) c(id) on c.id = q.conversation_id
    where q.id = p_request and q.conversation_id = p_chat and q.user_id = p_user
      and q.author_id = v_me
  ) then return v_empty;
  end if;

  if p_mode = 'dismiss' then
    update kalmex_private.open_item_delivery
    set dismissed_at = v_now
    where person_id = v_me and user_id = p_user and display_request = p_request;
    return v_empty;
  end if;

  if p_mode = 'claim' then
    -- Decide the trigger from persisted message time and sequence, never from the client's clock.
    if not exists (
      select 1 from public.kalmex_requests q
      where q.id = p_request and q.origin = 'person'
        and q.answered_at >= v_now - interval '90 seconds'
        and not kalmex_private.model_request_hidden(p_user, q.id)
        and not exists (
          select 1 from public.kalmex_requests prior
          where prior.conversation_id = p_chat and prior.user_id = p_user and prior.seq < q.seq
            and prior.created_at > q.created_at - interval '4 hours'
        )
    ) then return v_empty;
    end if;

    if not pg_try_advisory_xact_lock(hashtextextended('open-items:' || v_me::text, 0)) then return v_empty; end if;
    if exists (
      select 1 from kalmex_private.open_item_delivery d
      where d.person_id = v_me and (d.display_request = p_request or d.shown_at > v_now - interval '10 seconds')
    ) then return v_empty;
    end if;
  end if;

  with ranked as (
    select i.*, d.display_request = p_request and (d.dismissed_at is null or d.dismissed_at < d.shown_at) as in_line
    from kalmex_private.open_items(p_user) i
    left join kalmex_private.open_item_delivery d
      on d.person_id = v_me and d.user_id = p_user and d.item_id = i.id and d.item_kind = i.kind
    where i.chat_id <> p_chat and (
      (d.display_request = p_request and (d.dismissed_at is null or d.dismissed_at < d.shown_at) and p_mode = 'check')
      or ((d.shown_at is null or d.shown_at <= v_now - interval '24 hours')
           and (d.dismissed_at is null or i.expires_at < v_now + interval '24 hours'))
    )
  ), chosen as (
    select * from ranked where p_mode = 'claim' or in_line
    order by expires_at nulls last, (kind = 'not_confirmed') desc, since_at, id limit 2
  )
  select coalesce((select jsonb_agg(to_jsonb(c) - 'in_line' order by c.expires_at nulls last,
                     (c.kind = 'not_confirmed') desc, c.since_at, c.id) from chosen c), '[]'::jsonb),
         (select count(*) from ranked)
  into v_items, v_count;

  -- a read slower than the backend waits (open_items.DELIVERY_SECONDS, 2 s) is not recorded as shown
  if jsonb_array_length(v_items) = 0 or clock_timestamp() >= v_now + interval '1500 milliseconds'
    then return v_empty;
  end if;

  if p_mode = 'claim' then
    insert into kalmex_private.open_item_delivery (user_id, person_id, item_kind, item_id, display_request, shown_at)
    select p_user, v_me, i.kind, i.id, p_request, v_now
    from jsonb_to_recordset(v_items) i(id uuid, kind text)
    on conflict (person_id, user_id, item_kind, item_id)
    do update set display_request = excluded.display_request, shown_at = excluded.shown_at;
  end if;
  return jsonb_build_object('items', v_items, 'more', greatest(0, v_count - jsonb_array_length(v_items)));
end $$;

CREATE FUNCTION public.kalmex_operator_audit(p_actor text, p_action text) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  -- These global functions must never inherit a business-bound service credential.
  if nullif(coalesce(nullif(current_setting('request.headers',true),'')::jsonb,'{}')->>'x-kalmex-workspace','') is not null then
    raise exception 'workspace access denied' using errcode='42501';
  end if;
  insert into kalmex_private.operator_audit(actor, action) values(p_actor, p_action);
  return true;
end $$;

CREATE FUNCTION public.kalmex_password_state(p_account text, p_wrong boolean, p_prune boolean) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  used integer;
  started timestamptz;
  removed integer;
  cutoff timestamptz := now() - interval '15 minutes';
begin
  if kalmex_private.requested_workspace() is not null then
    raise exception 'workspace access denied: the sign-in count serves no single business' using errcode='42501';
  end if;
  if p_prune is true then
    if p_account is not null or p_wrong then
      raise exception 'clean-up takes no account' using errcode='22023';
    end if;
    with batch as materialized (
      select a.account_hash from kalmex_private.password_attempts a
      where a.window_start <= cutoff
      order by a.window_start limit 100 for update of a skip locked)
    delete from kalmex_private.password_attempts a using batch where a.account_hash = batch.account_hash;
    get diagnostics removed = row_count;
    return to_jsonb(removed);
  end if;
  if p_account is null or p_account !~ '^[a-f0-9]{64}$' or p_wrong is null or p_prune is null then
    raise exception 'invalid sign-in state request' using errcode='22023';
  end if;
  -- the sign-in service's hook counts every address that has an account
  if p_wrong and not exists (
      select 1 from auth.users u where encode(sha256(convert_to(lower(trim(u.email)), 'UTF8')), 'hex') = p_account) then
    perform kalmex_private.password_try(p_account, false);
  end if;
  select a.attempts, a.window_start into used, started
  from kalmex_private.password_attempts a where a.account_hash = p_account;
  if not found or started <= cutoff then
    return jsonb_build_object('tries_left', 10, 'retry_after_seconds', 0);
  end if;
  return jsonb_build_object(
    'tries_left', greatest(0, 10 - used),
    'retry_after_seconds', case when used >= 10
      then greatest(1, ceil(extract(epoch from started + interval '15 minutes' - now()))::integer) else 0 end);
end $_$;

CREATE FUNCTION public.kalmex_pause_name(p_user uuid) RETURNS text
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_pause_name(p_user);
end $$;

CREATE FUNCTION public.kalmex_pick_model(p_user uuid, p_chat uuid, p_kind text, p_model text, p_previous text) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_directory', 'id', array[p_chat::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_directory'], array['id'], array[p_chat::text]);
  return kalmex_private.kalmex_pick_model(p_user, p_chat, p_kind, p_model, p_previous);
end $$;

CREATE FUNCTION public.kalmex_picture_transcription_put(p_user uuid, p_person uuid, p_key uuid, p_label text, p_kind text, p_attachment uuid, p_claim uuid, p_text text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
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

CREATE FUNCTION public.kalmex_picture_transcription_release(p_user uuid, p_key uuid, p_claim uuid) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.require_workspace_access(p_user);
  update public.kalmex_picture_transcriptions t set claim_until = now()
   where t.user_id = p_user and t.author_id = kalmex_private.signed_in_person() and t.source_key = p_key
     and t.claim_id = p_claim and t.claim_until > now() and t.text is null;
  return found;
end $$;

CREATE FUNCTION public.kalmex_profile_save(p_workspace uuid, p_patch jsonb) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_workspace;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.kalmex_profile_save(p_workspace, p_patch);
end $$;

CREATE FUNCTION public.kalmex_queue_recovery_alert(p_country text, p_user_agent text, p_workspace uuid DEFAULT NULL::uuid, p_factor_types text DEFAULT NULL::text) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  v_user uuid := kalmex_private.signed_in_person();
  v_session auth.sessions%rowtype;
  v_context jsonb := public.kalmex_notice_context(p_workspace);      -- refuses a business the person is not in
  v_alert uuid;
  v_to text;
  v_details jsonb;
begin
  select * into v_session from auth.sessions s
  where s.id = nullif(auth.jwt() ->> 'session_id', '')::uuid and s.user_id = v_user;
  if not found or not exists (select 1 from kalmex_private.account_recovery_codes c
                              where c.person_id = v_user and c.used_at > now() - interval '10 minutes') then
    return false;
  end if;
  v_to := kalmex_private.address_at(v_user, v_session.created_at);
  if coalesce(v_to, '') = '' then
    return false;
  end if;
  v_details := jsonb_build_object('at', now(), 'country', case when p_country ~ '^[A-Z]{2}$' then p_country end,
                                  'user_agent', left(p_user_agent, 500), 'workspace', p_workspace);
  if not exists (select 1 from kalmex_private.account_alerts a where a.person_id = v_user and a.session_id = v_session.id
                 and a.kind = 'recovery_code' and a.sent_to is not null) then
    insert into kalmex_private.account_alerts (person_id, session_id, kind, code_hash, sent_to, session_started_at)
    values (v_user, v_session.id, 'recovery_code', kalmex_private.unknown_code_hash(), v_to, v_session.created_at)
    returning id into v_alert;
    insert into kalmex_private.account_mails (person_id, kind, sent_to, alert_id, details)
    values (v_user, 'recovery_code', v_to, v_alert, v_details);
  end if;
  if p_factor_types is not null and kalmex_private.rate_take('notices:' || v_user::text, 3600, 5) then
    insert into kalmex_private.account_mails (person_id, kind, sent_to, alert_id, details)
    values (v_user, 'two-step-removed', v_to, v_alert,
            v_details || v_context || jsonb_build_object('factor_types', left(p_factor_types, 200)));
  end if;
  return v_alert is not null;
end $_$;

CREATE FUNCTION public.kalmex_queue_sign_in_alert(p_sign_in uuid, p_country text, p_alert boolean) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  v_session auth.sessions%rowtype;
  v_country text := case when p_country ~ '^[A-Z]{2}$' then p_country end;
  v_device uuid;
  v_kind text;
  v_to text;
  v_alert uuid;
begin
  select * into v_session from auth.sessions s where s.id = p_sign_in;
  if not found then
    return false;
  end if;
  insert into kalmex_private.account_sign_ins as i (session_id, person_id, device_new, country, checked_at)
  values (p_sign_in, v_session.user_id, true, v_country, now())
  on conflict (session_id) do update set checked_at = now(), country = coalesce(i.country, excluded.country)
    where i.device_new and i.checked_at is null
  returning i.device_id into v_device;
  if not found then      -- another worker was first, or a known device claimed it meanwhile
    return false;
  end if;
  update kalmex_private.account_devices d set told_at = now() where d.id = v_device and d.told_at is null;
  v_to := kalmex_private.address_at(v_session.user_id, v_session.created_at);
  if not coalesce(p_alert, true) or coalesce(v_to, '') = '' then
    return false;
  end if;
  v_kind := case when v_device is null then 'no_app' else 'new_device' end;
  insert into kalmex_private.account_alerts (person_id, session_id, kind, code_hash, sent_to, session_started_at)
  values (v_session.user_id, p_sign_in, v_kind, kalmex_private.unknown_code_hash(), v_to, v_session.created_at)
  returning id into v_alert;
  insert into kalmex_private.account_mails (person_id, kind, sent_to, alert_id, details)
  values (v_session.user_id, v_kind, v_to, v_alert,
          jsonb_build_object('at', v_session.created_at, 'country', v_country, 'user_agent', left(v_session.user_agent, 500)));
  return true;
end $_$;

CREATE FUNCTION public.kalmex_rate_hit(p_user uuid, p_window_seconds integer DEFAULT 60) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_rate_hit(p_user, p_window_seconds);
end $$;

CREATE FUNCTION public.kalmex_recover_document(p_user uuid, p_document uuid, p_restore boolean DEFAULT false) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_conversation_sources', 'id', array[p_document::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_conversation_sources'], array['id'], array[p_document::text]);
  perform kalmex_private.kalmex_recover_document(p_user, p_document, p_restore);
end $$;

CREATE FUNCTION public.kalmex_recovery_expire(p_user uuid) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_recovery_expire(p_user);
end $$;

CREATE FUNCTION public.kalmex_register_device(p_key_hash text, p_label text, p_country text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  v_user uuid := kalmex_private.signed_in_person();
  v_session uuid;
  v_device uuid;
  v_first boolean;
  v_new boolean;
  v_country text := case when p_country ~ '^[A-Z]{2}$' then p_country end;
begin
  if v_user is null then
    raise exception 'sign in first' using errcode = '42501';
  end if;
  if p_key_hash is null or p_key_hash !~ '^[0-9a-f]{64}$' then
    raise exception 'a device key hash is required' using errcode = '22023';
  end if;
  v_session := nullif(auth.jwt() ->> 'session_id', '')::uuid;
  if v_session is null then
    raise exception 'a sign-in session is required' using errcode = '22023';
  end if;
  v_first := not exists (select 1 from kalmex_private.account_devices d where d.person_id = v_user);
  select d.id into v_device from kalmex_private.account_devices d where d.person_id = v_user and d.key_hash = p_key_hash;
  v_new := v_device is null
           or exists (select 1 from kalmex_private.account_devices d where d.id = v_device and d.told_at is null);
  if v_device is null then
    -- at most 50 remembered devices per person: the one unseen longest is forgotten
    delete from kalmex_private.account_devices d where d.id in (
      select x.id from kalmex_private.account_devices x where x.person_id = v_user
      order by x.last_seen desc offset 49);
    insert into kalmex_private.account_devices (person_id, key_hash, label, told_at)
    values (v_user, p_key_hash, left(coalesce(p_label, ''), 120), case when v_first then now() end) returning id into v_device;
  else
    update kalmex_private.account_devices d set last_seen = now(), label = left(coalesce(nullif(p_label, ''), d.label), 120)
    where d.id = v_device;
  end if;
  insert into kalmex_private.account_sign_ins as i (session_id, person_id, device_id, device_new, country)
  values (v_session, v_user, v_device, v_new and not v_first, v_country)
  on conflict (session_id) do update
    set device_id = excluded.device_id, seen_at = now(), country = coalesce(excluded.country, i.country),
        device_new = i.device_new or excluded.device_new,
        -- another new device in a session the worker looked at already: the worker looks again
        checked_at = case when excluded.device_new and i.device_id is distinct from excluded.device_id then null else i.checked_at end
    where i.person_id = v_user;
  return jsonb_build_object('device_id', v_device, 'known', not v_new, 'first', v_first,
                            'alert', v_new and not v_first);
end $_$;

CREATE FUNCTION public.kalmex_rename_workspace(p_workspace uuid, p_name text) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.require_role(p_workspace, 'admin');
  if char_length(btrim(coalesce(p_name, ''))) not between 1 and 80 then
    raise exception 'a business name of 1 to 80 characters is required' using errcode = '22023';
  end if;
  update public.workspaces set name = btrim(p_name), updated_at = now() where id = p_workspace;
end $$;

CREATE FUNCTION public.kalmex_report_worker_settings(p_worker text, p_names text[]) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.refuse_named_workspace();
  update kalmex_private.worker_heartbeats set configured_names = p_names where worker_id = p_worker;
  return found;
end $$;

CREATE FUNCTION public.kalmex_request_answer(p_user uuid, p_request uuid, p_answer jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_requests', 'id', array[p_request::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_requests'], array['id'], array[p_request::text]);
  return kalmex_private.kalmex_request_answer(p_user, p_request, p_answer);
end $$;

CREATE FUNCTION public.kalmex_request_begin(p_user uuid, p_conversation uuid, p_request uuid, p_message text, p_origin text, p_origin_ref uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_sessions', 'id', array[p_conversation::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_sessions'], array['id'], array[p_conversation::text]);
  perform kalmex_private.require_chat_access(v_workspace, 'write', p_conversation);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_requests', 'id', array[p_request::text]);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_turns', 'id', array[p_request::text]);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_requests', 'id', array[p_origin_ref::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_requests'], array['id'], array[p_origin_ref::text]);
  return kalmex_private.kalmex_request_begin(p_user, p_conversation, p_request, p_message, p_origin, p_origin_ref);
end $$;

CREATE FUNCTION public.kalmex_request_fail(p_user uuid, p_request uuid, p_failure jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_requests', 'id', array[p_request::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_requests'], array['id'], array[p_request::text]);
  return kalmex_private.kalmex_request_fail(p_user, p_request, p_failure);
end $$;

CREATE FUNCTION public.kalmex_request_fail(p_user uuid, p_request uuid, p_failure jsonb, p_lease uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_requests', 'id', array[p_request::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_requests'], array['id'], array[p_request::text]);
  return kalmex_private.kalmex_request_fail(p_user, p_request, p_failure, p_lease);
end $$;

CREATE FUNCTION public.kalmex_request_live(p_user uuid, p_request uuid, p_part text, p_text text, p_by text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_requests', 'id', array[p_request::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_requests'], array['id'], array[p_request::text]);
  return kalmex_private.kalmex_request_live(p_user, p_request, p_part, p_text, p_by);
end $$;

CREATE FUNCTION public.kalmex_request_live(p_user uuid, p_request uuid, p_part text, p_text text, p_by text, p_lease uuid, p_attempt integer DEFAULT NULL::integer) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_requests', 'id', array[p_request::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_requests'], array['id'], array[p_request::text]);
  return kalmex_private.kalmex_request_live(p_user, p_request, p_part, p_text, p_by, p_lease, p_attempt);
end $$;

CREATE FUNCTION public.kalmex_request_note_v2(p_user uuid, p_request uuid, p_lease uuid, p_type text, p_data jsonb, p_event_id uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_requests', 'id', array[p_request::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_requests'], array['id'], array[p_request::text]);
  return kalmex_private.kalmex_request_note_v2(p_user, p_request, p_lease, p_type, p_data, p_event_id);
end $$;

CREATE FUNCTION public.kalmex_request_outcome_v4(p_user uuid, p_request uuid, p_outcome jsonb, p_lease uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_requests', 'id', array[p_request::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_requests'], array['id'], array[p_request::text]);
  return kalmex_private.kalmex_request_outcome_v4(p_user, p_request, p_outcome, p_lease);
end $$;

CREATE FUNCTION public.kalmex_request_output_put(p_user uuid, p_request uuid, p_output jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_requests', 'id', array[p_request::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_requests'], array['id'], array[p_request::text]);
  return kalmex_private.kalmex_request_output_put(p_user, p_request, p_output);
end $$;

CREATE FUNCTION public.kalmex_request_receipt_record(p_user uuid, p_conversation uuid, p_request uuid, p_job uuid, p_approval uuid, p_key text, p_entry jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_sessions', 'id', array[p_conversation::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_sessions'], array['id'], array[p_conversation::text]);
  perform kalmex_private.require_chat_access(v_workspace, 'write', p_conversation);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_requests', 'id', array[p_request::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_requests'], array['id'], array[p_request::text]);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_jobs', 'id', array[p_job::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_jobs'], array['id'], array[p_job::text]);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_chat_approvals', 'id', array[p_approval::text]);
  perform kalmex_private.require_ids_present(v_workspace, array['kalmex_chat_approvals'], array['id'], array[p_approval::text]);
  return kalmex_private.kalmex_request_receipt_record(p_user, p_conversation, p_request, p_job, p_approval, p_key, p_entry);
end $$;

CREATE FUNCTION public.kalmex_request_routing_add(p_user uuid, p_request uuid, p_routing jsonb) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_requests', 'id', array[p_request::text]);
  return kalmex_private.kalmex_request_routing_add(p_user, p_request, p_routing);
end $$;

CREATE FUNCTION public.kalmex_restore_workspace(p_workspace uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_user uuid := kalmex_private.signed_in_person();
  v_name text;
  v_final text;
  v_deleted timestamptz;
  v_label text;
  v_suffix text;
  v_try int := 0;
begin
  if v_user is null then
    raise exception 'sign in first' using errcode = '42501';
  end if;
  select w.name, w.deleted_at into v_name, v_deleted
  from public.workspace_members m join public.workspaces w on w.id = m.workspace_id
  where m.workspace_id = p_workspace and m.user_id = v_user and m.role = 'owner'
    and kalmex_private.second_step_ok(m.workspace_id, m.role)
  for update of w;
  if v_name is null then
    raise exception 'workspace access denied' using errcode = '42501';
  end if;
  if v_deleted is null then
    return jsonb_build_object('id', p_workspace, 'name', v_name, 'restored', false);
  end if;
  if v_deleted <= now() - interval '30 days' then
    raise exception 'this business can no longer be restored' using errcode = '22023';
  end if;
  select case when s.language = 'he' then 'משוחזר' else 'restored' end into v_label
  from public.workspace_settings s where s.user_id = p_workspace;
  v_label := coalesce(v_label, 'restored');
  loop
    if v_try = 0 then
      v_final := v_name;
    else
      v_suffix := ' (' || v_label || case when v_try > 1 then ' ' || v_try else '' end || ')';
      v_final := btrim(left(btrim(v_name), 80 - char_length(v_suffix))) || v_suffix;
    end if;
    begin
      update public.workspaces set name = v_final, deleted_at = null, deleted_by = null, updated_at = now()
      where id = p_workspace;
      exit;
    exception when unique_violation then
      v_try := v_try + 1;
      if v_try > 500 then
        raise;
      end if;
    end;
  end loop;
  update public.workspace_members set last_used_at = now() where workspace_id = p_workspace and user_id = v_user;
  return jsonb_build_object('id', p_workspace, 'name', v_final, 'restored', true, 'renamed', v_final <> v_name);
end $$;

CREATE FUNCTION public.kalmex_save_recovery_codes(p_hashes text[]) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare
  v_user uuid := kalmex_private.signed_in_person();
begin
  if v_user is null then
    raise exception 'sign in first' using errcode = '42501';
  end if;
  if coalesce(auth.jwt() ->> 'aal', '') <> 'aal2' then
    raise exception 'confirm your two-step sign-in first' using errcode = '42501';
  end if;
  if not exists (select 1 from auth.mfa_factors f where f.user_id = v_user and f.status::text = 'verified') then
    raise exception 'turn on two-step sign-in first' using errcode = '42501';
  end if;
  if p_hashes is null or cardinality(p_hashes) not between 8 and 16
     or exists (select 1 from unnest(p_hashes) h where h is null or h !~ '^[0-9a-f]{64}$')
     or (select count(distinct h) from unnest(p_hashes) h) <> cardinality(p_hashes) then
    raise exception '8 to 16 different code hashes are required' using errcode = '22023';
  end if;
  delete from kalmex_private.account_recovery_codes c where c.person_id = v_user;
  insert into kalmex_private.account_recovery_codes (person_id, code_hash) select v_user, h from unnest(p_hashes) h;
  return cardinality(p_hashes);
end $_$;

CREATE FUNCTION public.kalmex_save_spend_cap(p_user uuid, p_cap numeric) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_save_spend_cap(p_user, p_cap);
end $$;

CREATE FUNCTION public.kalmex_security_account_hit() RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare person uuid := kalmex_private.signed_in_person();
begin
  if person is null then raise exception 'sign in first'; end if;
  return public.kalmex_security_rate_hit('account:' || encode(sha256(convert_to(person::text,'UTF8')),'hex'));
end $$;

CREATE FUNCTION public.kalmex_security_rate_hit(p_key text) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $_$
declare n integer; w timestamptz := date_trunc('minute', now());
begin
  -- These global functions must never inherit a business-bound service credential.
  if nullif(coalesce(nullif(current_setting('request.headers',true),'')::jsonb,'{}')->>'x-kalmex-workspace','') is not null then
    raise exception 'workspace access denied' using errcode='42501';
  end if;
  if length(p_key) > 100 or p_key !~ '^(public|account|admin|callback):[a-f0-9]{64}$' then
    raise exception 'invalid counter key';
  end if;
  insert into kalmex_private.rate_counts as r(bucket, window_start, hits)
  values ('edge:' || p_key, w, 1)
  on conflict(bucket, window_start) do update set hits = r.hits + 1 returning hits into n;
  return n;
end $_$;

CREATE FUNCTION public.kalmex_session_touch() RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare person uuid := auth.uid(); sid text := auth.jwt()->>'session_id';
begin
  if not kalmex_private.session_active(person,sid) then return false; end if;
  insert into kalmex_private.session_activity(session_id,last_seen) values(sid::uuid,now())
  on conflict(session_id) do update set last_seen=excluded.last_seen;
  return true;
end $$;

CREATE FUNCTION public.kalmex_sign_in_state(p_workspace uuid DEFAULT NULL::uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_me jsonb := public.kalmex_whoami(p_workspace);
  v_user uuid := auth.uid();
  v_factors jsonb;
  v_codes integer;
begin
  if not coalesce((v_me ->> 'ok')::boolean, false) then
    return v_me;
  end if;
  select coalesce(jsonb_object_agg(x.kind, x.n), '{}'::jsonb) into v_factors
  from (select f.factor_type::text as kind, count(*) as n from auth.mfa_factors f
        where f.user_id = v_user and f.status::text = 'verified' group by 1) x;
  select count(*) into v_codes from kalmex_private.account_recovery_codes c
  where c.person_id = v_user and c.used_at is null;
  return v_me || jsonb_build_object('aal', coalesce(nullif(auth.jwt() ->> 'aal', ''), 'aal1'), 'factors', v_factors,
                                    'recovery_codes_left', v_codes, 'session_id', auth.jwt() ->> 'session_id',
                                    'two_step_required',
                                    kalmex_private.flag_on('two_step_required', (v_me ->> 'workspace_id')::uuid));
end $$;

CREATE FUNCTION public.kalmex_sign_ins_to_tell(p_settle_seconds integer DEFAULT 120, p_limit integer DEFAULT 100) RETURNS TABLE(session_id uuid, person_id uuid, user_agent text, ip text, device_key text, workspace_id uuid)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select s.id, s.user_id, s.user_agent, host(s.ip), d.key_hash,
         (select m.workspace_id from public.workspace_members m where m.user_id = s.user_id
          order by m.last_used_at desc nulls last, m.created_at limit 1)
  from auth.sessions s
  left join kalmex_private.account_sign_ins i on i.session_id = s.id
  left join kalmex_private.account_devices d on d.id = i.device_id
  where (i.device_new and i.checked_at is null and i.seen_at > now() - interval '1 day')
     or (i.session_id is null
         and s.created_at < now() - make_interval(secs => greatest(0, p_settle_seconds))
         and s.created_at > now() - interval '1 day'
         and exists (select 1 from kalmex_private.account_devices k where k.person_id = s.user_id and k.first_seen < s.created_at))
  order by s.created_at
  limit greatest(1, least(coalesce(p_limit, 100), 500))
$$;

CREATE FUNCTION public.kalmex_sign_up_open() RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
  select not exists (select 1 from kalmex_private.sign_up_rule r where r.only_first)
      or not exists (select 1 from auth.users)
$$;

CREATE FUNCTION public.kalmex_task_entries_due(p_limit integer, p_others boolean) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_due jsonb;
begin
  perform kalmex_private.refuse_named_workspace();
  if not kalmex_private.trusted_caller() then
    raise exception 'entries are followed by the server only' using errcode = '42501';
  end if;
  with due as (
    select e.user_id, e.task_id, e.person_id from public.kalmex_task_entries e
      join public.workspaces w on w.id = e.user_id and w.deleted_at is null
      left join public.tasks t on t.id = e.task_id and t.user_id = e.user_id
     where (p_others or e.changed_by is null) and e.next_try <= now() and (e.asked_until is null or e.asked_until <= now())
       and (t.id is null or e.task_gone or t.status = 'dismissed' or e.asked is not null or kalmex_private.task_entry_behind(t, e.wrote))
     order by e.next_try limit least(greatest(p_limit, 1), 100) for update of e skip locked
  ), taken as (
    update public.kalmex_task_entries e set tries = e.tries + 1,
        next_try = now() + least(interval '1 day', interval '100 seconds' * power(2, least(e.tries, 10)))
      from due where e.user_id = due.user_id and e.task_id = due.task_id and e.person_id = due.person_id
    returning e.user_id, e.task_id, e.person_id
  ) select coalesce(jsonb_agg(to_jsonb(taken)), '[]'::jsonb) into v_due from taken;
  return v_due;
end $$;

CREATE FUNCTION public.kalmex_task_entry_add(p_user uuid, p_task uuid, p_person uuid, p_connection uuid, p_event text, p_instead text, p_said jsonb, p_seconds integer, p_line text) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  t public.tasks;
  e public.kalmex_task_entries;
  v_account text;
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_connections', 'id', array[p_connection::text]);
  perform kalmex_private.require_ids_in_workspace(p_user, 'tasks', 'id', array[p_task::text]);
  select c.account_id into v_account from public.kalmex_connections c join public.workspace_members m
      on m.workspace_id = c.user_id and m.user_id = c.created_by and m.role = 'owner'
    where c.id = p_connection and c.user_id = p_user and c.created_by = p_person and 'calendar' = any (c.services);
  if v_account is null then
    raise exception 'not a calendar of this person' using errcode = '42501';
  end if;
  select * into t from public.tasks x where x.id = p_task and x.user_id = p_user for update;
  if not found or t.status = 'dismissed' or kalmex_private.task_said(t) is distinct from p_said or t.due_date is null then return false; end if;
  select * into e from public.kalmex_task_entries x where x.user_id = p_user and x.task_id = p_task and x.person_id = p_person for update;
  if e.event_id is distinct from p_instead or e.asked_until > now() then return false; end if;
  insert into public.kalmex_task_entries as x (user_id, task_id, person_id, connection_id, account_id, event_id, wrote, asked, asked_until, line, next_try)
    values (p_user, p_task, p_person, p_connection, v_account, p_event, p_said, 'add', now() + make_interval(secs => p_seconds), p_line,
            now() + make_interval(secs => p_seconds))
  on conflict (user_id, task_id, person_id) do update set connection_id = excluded.connection_id, account_id = excluded.account_id,
    event_id = excluded.event_id, link = null, wrote = excluded.wrote, asked = 'add', asked_until = excluded.asked_until, line = excluded.line,
    tries = 0, next_try = excluded.next_try, task_gone = false, changed_by = null, changed_name = null, created_at = now();
  update public.tasks x set calendar_event_id = case when x.calendar_event_id like '%:%' then x.calendar_event_id else p_event end
    where x.id = p_task and x.user_id = p_user;
  return true;
end $$;

CREATE FUNCTION public.kalmex_task_entry_ask(p_user uuid, p_task uuid, p_person uuid, p_event text, p_what text, p_seconds integer, p_line text) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.require_workspace_access(p_user);
  if p_what not in ('move', 'out') then raise exception 'no such change' using errcode = '22023'; end if;
  update public.kalmex_task_entries x
     set asked = case when p_what = 'out' then 'out' end, line = p_line,
         asked_until = case when p_what = 'out' then now() + make_interval(secs => p_seconds) end,
         next_try = greatest(x.next_try, now() + make_interval(secs => p_seconds))
   where x.user_id = p_user and x.task_id = p_task and x.person_id = p_person and x.event_id = p_event
     and (x.asked_until is null or x.asked_until <= now())
     and exists (select 1 from public.workspaces w where w.id = p_user and w.deleted_at is null);
  return found;
end $$;

CREATE FUNCTION public.kalmex_task_entry_end(p_user uuid, p_task uuid, p_person uuid, p_event text, p_end text, p_wrote jsonb, p_link text, p_connection uuid) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_there boolean;
begin
  perform kalmex_private.require_workspace_access(p_user);
  if p_end not in ('on', 'gone', 'unsure', 'later') then raise exception 'no such end' using errcode = '22023'; end if;
  if p_end = 'gone' then
    perform 1 from public.tasks x where x.id = p_task and x.user_id = p_user for update;      -- the task before its entry, as a change of the task does
    delete from public.kalmex_task_entries x where x.user_id = p_user and x.task_id = p_task and x.person_id = p_person and x.event_id = p_event;
    v_there := found;
    update public.tasks x set calendar_event_id = (select max(o.event_id) from public.kalmex_task_entries o where o.user_id = p_user and o.task_id = p_task)
      where x.id = p_task and x.user_id = p_user and x.calendar_event_id = p_event;
  else
    update public.kalmex_task_entries x
       set wrote = coalesce(p_wrote, x.wrote), link = coalesce(p_link, x.link), connection_id = coalesce((select c.id from public.kalmex_connections c
             where c.id = p_connection and c.user_id = p_user and c.created_by = p_person and c.account_id = x.account_id), x.connection_id),
           line = case when p_end = 'unsure' then x.line end,
           asked = case when p_end = 'unsure' then x.asked end, asked_until = case when p_end = 'unsure' and x.asked is not null then now() end,
           tries = case when p_end = 'on' then 0 else x.tries end,
           next_try = case when p_end = 'on' then now() else now() + least(interval '1 day', interval '20 seconds' * power(2, least(x.tries, 13))) end
     where x.user_id = p_user and x.task_id = p_task and x.person_id = p_person and x.event_id = p_event;
    v_there := found;
  end if;
  return v_there;
end $$;

CREATE FUNCTION public.kalmex_usage_account_total(p_period text, p_start date, p_end date) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  business record;
  bounds record;
  spent numeric;
  total numeric := 0;
  businesses jsonb := '[]'::jsonb;
  zones text[] := '{}';
  zone text;
  person uuid := kalmex_private.signed_in_person();
  requested uuid := kalmex_private.requested_workspace();
begin
  if person is null then
    raise exception 'sign in first' using errcode = '42501';
  end if;
  if requested is not null then
    perform kalmex_private.require_workspace_access(requested);
  end if;
  if not kalmex_private.second_step_ok() then
    raise exception 'confirm your two-step sign-in first' using errcode = '42501';
  end if;
  for business in
    select w.id, w.name, m.role from public.workspaces w
    join public.workspace_members m on m.workspace_id = w.id
    where m.user_id = person and w.deleted_at is null
      and (requested is null or requested = w.id)
      and m.role in ('owner', 'admin')
    order by w.name, w.id
  loop
    if not kalmex_private.second_step_ok(business.id, business.role) then
      raise exception 'set up two-step sign-in to see the total' using errcode = '42501';
    end if;
    perform kalmex_private.require_workspace_access(business.id);
    zone := kalmex_private.business_zone(business.id);
    select * into bounds from kalmex_private.usage_period_bounds(zone, p_period, p_start, p_end, now());
    select coalesce(sum(l.cost_usd), 0) into spent from public.kalmex_usage_ledger l
    where l.user_id = business.id and l.reserved_at >= bounds.starts_at and l.reserved_at < bounds.ends_at;
    total := total + spent;
    businesses := businesses || jsonb_build_array(jsonb_build_object(
      'id', business.id, 'name', business.name, 'spent_usd', spent));
    if not zone = any(zones) then zones := array_append(zones, zone); end if;
  end loop;
  return jsonb_build_object('businesses', businesses, 'spent_usd', total, 'mixed_zones', cardinality(zones) > 1);
end $$;

CREATE FUNCTION public.kalmex_usage_bounds(p_user uuid, p_period text, p_start date, p_end date) RETURNS TABLE(starts_at timestamp with time zone, ends_at timestamp with time zone, timezone text)
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.require_workspace_access(p_user);
  timezone := kalmex_private.business_zone(p_user);
  return query select b.starts_at, b.ends_at, timezone
  from kalmex_private.usage_period_bounds(timezone, p_period, p_start, p_end, now()) b;
end $$;

CREATE FUNCTION public.kalmex_usage_business_figures_v2(p_user uuid, p_period text, p_start date, p_end date) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  bounds record;
  result jsonb;
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_role(p_user, 'admin');
  select * into bounds from public.kalmex_usage_bounds(p_user, p_period, p_start, p_end);
  with features as (
    select l.feature, coalesce(sum(l.cost_usd), 0) as cost_usd, count(*) as calls,
      sum(l.cost_usd) filter (where l.basis = 'measured') as measured_usd,
      sum(l.cost_usd) filter (where l.basis = 'estimated') as estimated_usd
    from public.kalmex_usage_ledger l
    where l.user_id = p_user and l.reserved_at >= bounds.starts_at and l.reserved_at < bounds.ends_at
    group by l.feature
  )
  select jsonb_build_object(
    'spent_usd', coalesce(sum(cost_usd), 0), 'scope', 'business', 'timezone', bounds.timezone,
    'measured_usd', coalesce(sum(measured_usd), 0), 'estimated_usd', coalesce(sum(estimated_usd), 0),
    'by_feature', coalesce(jsonb_agg(jsonb_build_object('feature', feature, 'cost_usd', cost_usd, 'calls', calls)
      order by cost_usd desc, feature), '[]'::jsonb))
  into result from features;
  return result;
end $$;

CREATE FUNCTION public.kalmex_usage_figures_v2(p_user uuid, p_period text, p_start date, p_end date) RETURNS jsonb
    LANGUAGE plpgsql STABLE
    SET search_path TO ''
    AS $$
declare
  bounds record;
  result jsonb;
  business jsonb;
begin
  perform kalmex_private.require_workspace_access(p_user);
  select * into bounds from public.kalmex_usage_bounds(p_user, p_period, p_start, p_end);
  with features as (
    select l.feature, coalesce(sum(l.cost_usd), 0) as cost_usd, count(*) as calls
    from public.kalmex_usage_ledger l
    where l.user_id = p_user and l.reserved_at >= bounds.starts_at and l.reserved_at < bounds.ends_at
    group by l.feature
  )
  select jsonb_build_object('spent_usd', coalesce(sum(cost_usd), 0), 'scope', 'member', 'timezone', bounds.timezone,
    'by_feature', coalesce(jsonb_agg(features order by cost_usd desc, feature), '[]'::jsonb))
  into result from features;
  if kalmex_private.my_role(p_user) in ('owner', 'admin') then
    business := public.kalmex_usage_business_figures_v2(p_user, p_period, p_start, p_end);
    return business || jsonb_build_object('private_spent_usd',
      (business ->> 'spent_usd')::numeric - (result ->> 'spent_usd')::numeric);
  end if;
  return result;
end $$;

CREATE FUNCTION public.kalmex_usage_open_charges(p_user uuid, p_period text, p_start date, p_end date) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  bounds record;
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_role(p_user, 'admin');
  select * into bounds from public.kalmex_usage_bounds(p_user, p_period, p_start, p_end);
  return jsonb_build_object('by_feature', coalesce((
    select jsonb_agg(jsonb_build_object('feature', f.feature, 'open', f.open) order by f.feature)
    from (select l.feature, count(*) as open from public.kalmex_usage_ledger l
          where l.user_id = p_user and l.status = 'reserved'
            and l.reserved_at >= bounds.starts_at and l.reserved_at < bounds.ends_at
          group by l.feature) f), '[]'::jsonb));
end $$;

COMMENT ON FUNCTION public.kalmex_usage_open_charges(p_user uuid, p_period text, p_start date, p_end date) IS 'The open (reserved, not settled) charges of a period per feature; owners and admins.';

CREATE FUNCTION public.kalmex_usage_summary(p_user uuid, p_default_cap numeric) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
  v_all jsonb;
  v_reached boolean;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  v_all := kalmex_private.kalmex_usage_summary(p_user, p_default_cap);
  v_reached := coalesce((v_all ->> 'cap_usd')::numeric > 0
                        and (v_all ->> 'spent_usd')::numeric + (v_all ->> 'reserved_usd')::numeric
                            >= (v_all ->> 'cap_usd')::numeric, false);
  if kalmex_private.sees_business_totals(p_user) then
    return v_all || jsonb_build_object('scope', 'business', 'cap_reached', v_reached);
  end if;
  return jsonb_build_object('scope', 'member', 'period', v_all -> 'period', 'cap_usd', v_all -> 'cap_usd',
                            'cap_is_default', v_all -> 'cap_is_default', 'cap_reached', v_reached);
end $$;

CREATE FUNCTION public.kalmex_use_recovery_code(p_hash text) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_user uuid := kalmex_private.signed_in_person();
  v_hit integer;
begin
  if v_user is null then
    raise exception 'sign in first' using errcode = '42501';
  end if;
  if not kalmex_private.rate_take('recover:' || v_user::text, 900, 5) then
    raise exception 'too many tries; wait 15 minutes' using errcode = '54000';
  end if;
  update kalmex_private.account_recovery_codes c set used_at = now()
  where c.person_id = v_user and c.code_hash = p_hash and c.used_at is null;
  get diagnostics v_hit = row_count;
  if v_hit = 0 then
    return false;
  end if;
  delete from auth.mfa_factors f where f.user_id = v_user;
  delete from auth.sessions s where s.user_id = v_user and s.id::text is distinct from (auth.jwt() ->> 'session_id');
  return true;
end $$;

CREATE FUNCTION public.kalmex_use_recovery_code_counted(p_hash text) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_user uuid := kalmex_private.signed_in_person();
  v_count integer;
  v_kinds text;
  v_ok boolean;
begin
  if v_user is null then
    raise exception 'sign in first' using errcode = '42501';
  end if;
  select count(*), string_agg(distinct f.factor_type::text, ',') into v_count, v_kinds
  from auth.mfa_factors f where f.user_id = v_user;
  v_ok := public.kalmex_use_recovery_code(p_hash);
  return jsonb_build_object('ok', v_ok, 'factors_removed', case when v_ok then v_count else 0 end,
                            'factor_types', case when v_ok then v_kinds else null end);
end $$;

CREATE FUNCTION public.kalmex_use_workspace(p_workspace uuid) RETURNS text
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_role text;
begin
  update public.workspace_members m set last_used_at = now()
  where m.workspace_id = p_workspace and m.user_id = kalmex_private.signed_in_person()
  returning m.role into v_role;
  if v_role is null then
    raise exception 'workspace access denied' using errcode = '42501';
  end if;
  return v_role;
end $$;

CREATE FUNCTION public.kalmex_vault_put(p_user uuid, p_name text, p_ciphertext text, p_nonce text, p_master text, p_hint text DEFAULT NULL::text, p_lookup text DEFAULT NULL::text) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.kalmex_vault_put(p_user, p_name, p_ciphertext, p_nonce, p_master, p_hint, p_lookup);
end $$;

CREATE FUNCTION public.kalmex_vault_values(p_user uuid, p_names text[] DEFAULT NULL::text[]) RETURNS TABLE(name text, ciphertext text, nonce text, key_id text, status text)
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return query select * from kalmex_private.kalmex_vault_values(p_user, p_names);
end $$;

CREATE FUNCTION public.kalmex_whoami(p_workspace uuid DEFAULT NULL::uuid) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_user uuid := auth.uid();   -- whoami reports the reason itself (not signed in, session ended)
  v_ws uuid;
  v_role text;
  v_name text;
begin
  if v_user is null or coalesce(auth.role(), '') <> 'authenticated' then
    return jsonb_build_object('ok', false, 'reason', 'not_signed_in');
  end if;
  if not kalmex_private.session_active(v_user, auth.jwt() ->> 'session_id') then
    return jsonb_build_object('ok', false, 'reason', 'session_ended');
  end if;
  if p_workspace is null then
    select m.workspace_id into v_ws from public.workspace_members m join public.workspaces w on w.id = m.workspace_id
    where m.user_id = v_user and w.deleted_at is null order by m.last_used_at desc nulls last, m.created_at limit 1;
  else
    v_ws := p_workspace;
  end if;
  select m.role, w.name into v_role, v_name
  from public.workspace_members m join public.workspaces w on w.id = m.workspace_id
  where m.workspace_id = v_ws and m.user_id = v_user and w.deleted_at is null;
  return jsonb_build_object(
    'ok', true, 'person_id', v_user, 'email', auth.jwt() ->> 'email',
    'workspace_id', case when v_role is null then null else v_ws end,
    'workspace_name', v_name, 'role', v_role, 'requested_workspace', p_workspace);
end $$;

CREATE FUNCTION public.kalmex_words_shown(p_user uuid, p_items jsonb) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_out jsonb;
begin
  perform kalmex_private.require_workspace_access(p_user);
  if jsonb_typeof(p_items) is distinct from 'array' or jsonb_array_length(p_items) > 5000 then
    raise exception 'words_shown: a list of at most 5000 texts' using errcode = '22023';
  end if;
  with items as materialized (
    select i.n, i.item ->> 'text' as words, nullif(i.item ->> 'request', '')::uuid as request
    from jsonb_array_elements(p_items) with ordinality i(item, n)
  ), readable(id) as materialized (
    select kalmex_private.readable_chats()
  ), asked as materialized (
    select q.id from public.kalmex_requests q
    where q.user_id = p_user and q.id in (select request from items) and q.conversation_id in (select id from readable)
  ), linked as (
    select x.source_turn_id as request, x.id from public.kalmex_stated_facts x
    where x.user_id = p_user and x.source_turn_id in (select id from asked)
    union
    select t.reader_id, t.fact_id from kalmex_private.fact_trail t
    where t.user_id = p_user and t.reader_id in (select id from asked)
  ), quiet as materialized (
    select l.request, kalmex_private.words_to_remove(array_agg(w.words)) as words
    from linked l join public.kalmex_stated_facts x on x.id = l.id and x.user_id = p_user and kalmex_private.fact_quiet(x)
    cross join lateral unnest(array[x.value, nullif(x.source_quote, '[forgotten]')]) w(words)
    where w.words is not null
    group by l.request
  )
  select coalesce(jsonb_agg(case when i.request is null or (a.id is not null and s.words is null) then i.words
                                 when a.id is not null then kalmex_private.words_out(i.words, s.words) end order by i.n),
                  '[]'::jsonb) into v_out
  from items i left join asked a on a.id = i.request left join quiet s on s.request = i.request;
  return v_out;
end $$;

CREATE FUNCTION public.kalmex_work_sweep_v2(p_repairs boolean, p_by_holder boolean) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  q public.kalmex_requests;
  v_req public.kalmex_requests;
  v_failure jsonb;
  v_answer jsonb;
  v_cap integer;
  v_done integer;
  v_more boolean := false;
begin
  if kalmex_private.requested_workspace() is not null then
    raise exception 'workspace access denied: the work sweep serves no single business' using errcode = '42501';
  end if;
  if p_by_holder is distinct from true then
    raise exception 'This sweep judges each request by its holder''s lease (p_by_holder true)' using errcode = '22023';
  end if;
  if not pg_try_advisory_xact_lock(hashtextextended('kalmex_work_sweep', 0)) then
    v_answer := jsonb_build_object('swept', false, 'items', '[]'::jsonb);
    if coalesce(p_repairs, true) then
      v_answer := v_answer || jsonb_build_object('repairs', '[]'::jsonb);
    end if;
    return v_answer;
  end if;
  -- one run takes at most v_cap messages, so the locks it holds (one chat lock per message, until commit) and
  -- its time are bounded whatever the backlog; the answer says `more` and the caller runs again at once
  v_cap := least(greatest(coalesce(nullif(current_setting('kalmex.sweep_batch', true), '')::integer, 100), 1), 1000);

  -- a request whose writer is gone, judged by its holder's lease. The chat's lock first, then the row, each
  -- skipped when busy (the leased writers' order: the chat, the request, the front lease). After it takes a
  -- chat's lock this sweep waits for nothing more: it never deadlocks with a writer of any order.
  v_done := 0;
  for q in select x.* from public.kalmex_requests x
      where x.state = 'received' and kalmex_private.request_writer_gone(x.id) loop
    if v_done >= v_cap then
      v_more := true;
      exit;
    end if;
    continue when not pg_try_advisory_xact_lock(hashtextextended(q.conversation_id::text, 0));
    select x.* into v_req from public.kalmex_requests x where x.id = q.id and x.state = 'received'
      for no key update skip locked;
    continue when not found;
    continue when not kalmex_private.request_writer_gone(q.id);
    v_done := v_done + 1;
    v_failure := jsonb_build_object('code', 'writer_gone', 'plain_key', 'failed');
    update public.kalmex_requests set state = 'failed', finished_at = now(), live_part = null, live_text = null,
      failure = v_failure
    where id = q.id;
    perform kalmex_private.request_mirror(q.user_id, q.id, 'This reply did not finish. Your message is saved.', null);
    perform kalmex_private.request_event_append(q.user_id, q.conversation_id, q.id, 'request.state',
      jsonb_build_object('state', 'failed', 'failure', v_failure));
  end loop;
  v_answer := jsonb_build_object('swept', true, 'items', '[]'::jsonb, 'more', v_more);
  if coalesce(p_repairs, true) then
    v_answer := v_answer || jsonb_build_object('repairs', '[]'::jsonb);
  end if;
  return v_answer;
end $$;

CREATE FUNCTION public.kalmex_worker_heartbeat(p_worker text, p_release text, p_version text, p_started_at timestamp with time zone, p_jobs_done bigint) RETURNS void
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.refuse_named_workspace();
  if p_worker is null or char_length(p_worker) not between 1 and 200 then
    raise exception 'a worker id is required';
  end if;
  insert into kalmex_private.worker_heartbeats as h (worker_id, release, version, started_at, seen_at, jobs_done)
  values (p_worker, left(coalesce(p_release, ''), 120), left(coalesce(p_version, ''), 64),
          coalesce(p_started_at, now()), now(), greatest(0, coalesce(p_jobs_done, 0)))
  on conflict (worker_id) do update set release = excluded.release, version = excluded.version,
    seen_at = now(), jobs_done = excluded.jobs_done;
  delete from kalmex_private.worker_heartbeats where seen_at < now() - interval '1 day';
end $$;

CREATE FUNCTION public.kalmex_worker_settings(p_user uuid) RETURNS text[]
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  return kalmex_private.kalmex_worker_settings(p_user);
end $$;

CREATE FUNCTION public.kalmex_worker_status(p_seconds integer DEFAULT 120) RETURNS jsonb
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.refuse_named_workspace();
  return coalesce((select jsonb_agg(jsonb_build_object(
      'release', h.release, 'version', h.version, 'started_at', h.started_at,
      'seconds_since_seen', round(extract(epoch from now() - h.seen_at)::numeric, 1), 'jobs_done', h.jobs_done)
      order by h.seen_at desc)
    from kalmex_private.worker_heartbeats h
    where h.seen_at > now() - make_interval(secs => greatest(5, least(coalesce(p_seconds, 120), 86400)))), '[]'::jsonb);
end $$;

CREATE FUNCTION public.kalmex_worker_tick(p_worker text, p_kinds text[], p_workspace_limit integer, p_claim boolean, p_stale_seconds integer, p_release text, p_version text, p_started_at timestamp with time zone, p_jobs_done bigint, p_names text[]) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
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
    -- leave this read. Periods and deduplication stay in the dispatcher.
    if p_names is not null then
        with demand as materialized (
            select 'recovery_expiry' as kind, user_id from public.kalmex_conversation_sources
                where deleted_at <= now() - interval '30 days'
            union select 'chat_memory', user_id from public.kalmex_chat_blob_cleanup
            union select 'chat_erase', user_id from public.kalmex_chat_trash
                where erased_at is null and erase_after <= now()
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

CREATE FUNCTION public.kalmex_workspace_members(p_workspace uuid) RETURNS TABLE(user_id uuid, email text, role text, joined_at timestamp with time zone)
    LANGUAGE plpgsql STABLE SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.require_role(p_workspace, 'member');
  return query
    select m.user_id, u.email::text, m.role, m.created_at
    from public.workspace_members m join auth.users u on u.id = m.user_id
    where m.workspace_id = p_workspace
    order by kalmex_private.role_rank(m.role) desc, m.created_at;
end $$;

CREATE FUNCTION public.prune_kalmex_rate_counts(p_keep_seconds integer DEFAULT 900) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  n integer;
begin
  perform kalmex_private.refuse_named_workspace();
  delete from kalmex_private.rate_counts
  where window_start < now() - make_interval(secs => greatest(60, coalesce(p_keep_seconds, 900)));
  get diagnostics n = row_count;
  return n;
end $$;

CREATE FUNCTION public.record_kalmex_system_usage(p_id uuid, p_provider text, p_model text, p_feature text, p_cost numeric, p_basis text, p_units jsonb, p_reason text, p_reserve boolean) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  v_outcome text;
begin
  perform kalmex_private.refuse_named_workspace();
  if p_reserve then
    insert into kalmex_private.system_usage (id, provider, model, feature, cost_usd, basis, reason, reserved)
    values (p_id, left(p_provider, 40), left(p_model, 120), left(p_feature, 200), p_cost,
            'estimated', 'Provider call reserved at its estimated cost', true)
    on conflict (id) do nothing;
    v_outcome := case when found then 'reserved' else 'replay' end;
  else
    update kalmex_private.system_usage
      set cost_usd = p_cost, basis = p_basis, units = p_units, reason = left(p_reason, 600), reserved = false
      where id = p_id and reserved;
    v_outcome := case when found then 'settled' else 'already' end;
  end if;
  return jsonb_build_object('outcome', v_outcome);
end $$;

CREATE FUNCTION public.release_kalmex_job(p_job uuid, p_worker text) RETURNS boolean
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public'
    AS $$
declare
  n integer;
begin
  perform kalmex_private.refuse_named_workspace();
  update public.kalmex_jobs set status = 'waiting', worker_id = null, heartbeat_at = null,
    attempt_count = greatest(0, attempt_count - 1), updated_at = now()
  where id = p_job and worker_id = p_worker and status = 'working';
  get diagnostics n = row_count;
  return n = 1;
end $$;

CREATE FUNCTION public.requeue_stale_kalmex_jobs(p_stale_seconds integer DEFAULT 600, p_max_attempts integer DEFAULT 3) RETURNS integer
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public'
    AS $$
declare
  changed integer;
begin
  perform kalmex_private.refuse_named_workspace();
  update public.kalmex_jobs
  set status = case when attempt_count >= least(greatest(1, p_max_attempts), max_attempts)
                    then 'failed' else 'waiting' end,
      failure_reason = case when attempt_count >= least(greatest(1, p_max_attempts), max_attempts)
                            then 'Worker stopped repeatedly' else failure_reason end,
      last_error = 'the worker stopped while running this job',
      finished_at = case when attempt_count >= least(greatest(1, p_max_attempts), max_attempts)
                         then now() else null end,
      worker_id = null,
      heartbeat_at = null,
      updated_at = now()
  where status = 'working'
    and coalesce(heartbeat_at, claimed_at, updated_at)
        < now() - make_interval(secs => greatest(5, p_stale_seconds));
  get diagnostics changed = row_count;
  return changed;
end $$;

CREATE FUNCTION public.reserve_kalmex_usage(p_user uuid, p_id uuid, p_provider text, p_model text, p_feature text, p_specialist text, p_build text, p_optional boolean, p_estimate numeric, p_input_estimate numeric, p_default_cap numeric, p_ttl_seconds integer DEFAULT 600, p_attempt integer DEFAULT 1) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO 'public', 'extensions', 'pg_temp'
    AS $$
declare
  v_workspace uuid := p_user;
begin
  perform kalmex_private.require_workspace_access(v_workspace);
  perform kalmex_private.require_ids_in_workspace(v_workspace, 'kalmex_usage_ledger', 'id', array[p_id::text]);
  return kalmex_private.reserve_kalmex_usage(p_user, p_id, p_provider, p_model, p_feature, p_specialist, p_build, p_optional, p_estimate, p_input_estimate, p_default_cap, p_ttl_seconds, p_attempt);
end $$;

CREATE FUNCTION public.retry_kalmex_job(p_job uuid, p_worker text, p_reason text, p_delay_seconds integer, p_keep_attempt boolean, p_ledger_ceiling integer, p_permanent boolean) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
declare
  job public.kalmex_jobs;
  waits integer;
  delay integer;
  reason text := left(coalesce(nullif(trim(p_reason), ''), 'unknown failure'), 600);
  no_ledger constant text := 'This job stopped waiting for usage accounting. Try it again when service is restored.';
begin
  perform kalmex_private.refuse_named_workspace();
  select * into job from public.kalmex_jobs
    where id = p_job and worker_id = p_worker and status = 'working' for update;
  if not found then
    return jsonb_build_object('outcome', 'not_owned');
  end if;
  perform kalmex_private.require_workspace_access(job.user_id);

  -- the usage ledger did not answer: each wait is twice the one before, and the attempt does not count
  if p_ledger_ceiling is not null and not p_permanent then
    insert into kalmex_private.job_ledger_deferrals as d (id, user_id, count)
      values (p_job, job.user_id, 1) on conflict (id) do update set count = d.count + 1
      returning count into waits;
    delay := case when waits <= 6 then greatest(60, least(1920, p_delay_seconds)) * (1 << (waits - 1)) end;
    if delay <= least(1920, p_ledger_ceiling) then
      if not p_keep_attempt then
        update public.kalmex_jobs set status = 'waiting', worker_id = null, heartbeat_at = null,
          attempt_count = greatest(0, attempt_count - 1), run_after = now() + make_interval(secs => delay),
          last_error = left(p_reason, 600), updated_at = now()
        where id = p_job;
        return jsonb_build_object('outcome', 'retry');
      end if;
      p_delay_seconds := delay;
    else
      delete from kalmex_private.job_ledger_deferrals where id = p_job;
      update public.kalmex_jobs set status = 'failed', worker_id = null, heartbeat_at = null,
        failure_reason = no_ledger, last_error = no_ledger,
        attempt_count = greatest(0, attempt_count - 1), updated_at = now()
      where id = p_job;
      return jsonb_build_object('outcome', 'failed', 'reason', no_ledger);
    end if;
  else
    delete from kalmex_private.job_ledger_deferrals where id = p_job;
  end if;

  if p_permanent then
    update public.kalmex_jobs set status = 'failed', failure_reason = coalesce(nullif(p_reason, ''), 'unknown failure'),
      finished_at = now(), updated_at = now()
    where id = p_job;
    return jsonb_build_object('outcome', 'failed');
  end if;
  if job.attempt_count >= job.max_attempts then
    update public.kalmex_jobs set status = 'failed', failure_reason = reason, last_error = reason,
      finished_at = now(), worker_id = null, heartbeat_at = null, run_after = null, updated_at = now()
    where id = p_job;
    return jsonb_build_object('outcome', 'failed', 'attempts', job.attempt_count);
  end if;
  update public.kalmex_jobs set status = 'waiting', last_error = reason, worker_id = null, heartbeat_at = null,
    run_after = now() + make_interval(secs => greatest(0, least(coalesce(p_delay_seconds, 30), 3600))),
    updated_at = now()
  where id = p_job;
  return jsonb_build_object('outcome', 'retry', 'attempts', job.attempt_count);
end $$;

CREATE FUNCTION public.settle_kalmex_usage(p_user uuid, p_id uuid, p_cost numeric, p_basis text, p_units jsonb, p_receipt jsonb, p_request_ref text, p_reason text, p_person uuid) RETURNS jsonb
    LANGUAGE plpgsql SECURITY DEFINER
    SET search_path TO ''
    AS $$
begin
  perform kalmex_private.require_workspace_access(p_user);
  perform kalmex_private.require_ids_in_workspace(p_user, 'kalmex_usage_ledger', 'id', array[p_id::text]);
  perform kalmex_private.require_ids_present(p_user, array['kalmex_usage_ledger'], array['id'], array[p_id::text]);
  return kalmex_private.settle_kalmex_usage(p_user, p_id, p_cost, p_basis, p_units, p_receipt,
                                           p_request_ref, p_reason, p_person);
end $$;

CREATE TABLE kalmex_private.account_address_changes (
    id bigint NOT NULL,
    person_id uuid NOT NULL,
    old_address text NOT NULL,
    new_address text NOT NULL,
    changed_at timestamp with time zone DEFAULT clock_timestamp() NOT NULL
);

COMMENT ON TABLE kalmex_private.account_address_changes IS 'Changes of an account''s e-mail address. Kept until 30 days after the account''s last change, well past the 7 days an undo link lives.';

ALTER TABLE kalmex_private.account_address_changes ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME kalmex_private.account_address_changes_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE kalmex_private.account_alert_marks (
    person_id uuid NOT NULL,
    mark text NOT NULL,
    last_alert timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT account_alert_marks_mark_check CHECK ((mark ~ '^[0-9a-f]{64}$'::text))
);

COMMENT ON TABLE kalmex_private.account_alert_marks IS 'When a sign-in alert last went out for a hashed (account, client, network); read and written by kalmex_alert_throttle_take only.';

CREATE TABLE kalmex_private.account_alerts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    person_id uuid NOT NULL,
    session_id uuid,
    kind text NOT NULL,
    code_hash text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone DEFAULT (now() + '7 days'::interval) NOT NULL,
    used_at timestamp with time zone,
    session_started_at timestamp with time zone,
    sent_to text,
    CONSTRAINT account_alerts_code_hash_check CHECK ((code_hash ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT account_alerts_kind_check CHECK ((kind = ANY (ARRAY['new_device'::text, 'no_app'::text, 'recovery_code'::text, 'address_changed'::text])))
);

COMMENT ON TABLE kalmex_private.account_alerts IS 'Sign-in alerts e-mailed to the person; code_hash is the sha256 of the one-time code in the "this was not me" link.';

COMMENT ON COLUMN kalmex_private.account_alerts.sent_to IS 'The address this alert was sent to. "This was not me" puts it back when the account''s address was changed since.';

CREATE TABLE kalmex_private.account_devices (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    person_id uuid NOT NULL,
    key_hash text NOT NULL,
    label text DEFAULT ''::text NOT NULL,
    first_seen timestamp with time zone DEFAULT now() NOT NULL,
    last_seen timestamp with time zone DEFAULT now() NOT NULL,
    told_at timestamp with time zone,
    CONSTRAINT account_devices_key_hash_check CHECK ((key_hash ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT account_devices_label_check CHECK ((char_length(label) <= 120))
);

COMMENT ON TABLE kalmex_private.account_devices IS 'The browsers and apps a person signed in from. key_hash is the sha256 of a random key the device keeps; the key itself is never stored.';

COMMENT ON COLUMN kalmex_private.account_devices.told_at IS 'When the worker dealt with this device: its owner was mailed, or no mail was due (the first device, the 24 hour limit, alerts switched off). Empty: the device still counts as new, whatever session names it.';

CREATE TABLE kalmex_private.account_mails (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    person_id uuid NOT NULL,
    kind text NOT NULL,
    sent_to text NOT NULL,
    alert_id uuid,
    details jsonb DEFAULT '{}'::jsonb NOT NULL,
    tries integer DEFAULT 0 NOT NULL,
    next_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT account_mails_kind_check CHECK ((kind = ANY (ARRAY['new_device'::text, 'no_app'::text, 'recovery_code'::text, 'two-step-removed'::text, 'email-changed'::text, 'password-reset'::text])))
);

COMMENT ON TABLE kalmex_private.account_mails IS 'Security mails waiting for the worker. A row goes when its mail was sent or after its last try. It holds no link: the worker makes the one-time code and stores only its hash on the alert.';

CREATE TABLE kalmex_private.account_recovery_codes (
    person_id uuid NOT NULL,
    code_hash text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    used_at timestamp with time zone,
    CONSTRAINT account_recovery_codes_code_hash_check CHECK ((code_hash ~ '^[0-9a-f]{64}$'::text))
);

COMMENT ON TABLE kalmex_private.account_recovery_codes IS 'The one-time recovery codes of a person with two-step sign-in, as keyed hashes (the backend holds the key); shown once, never stored in clear.';

CREATE TABLE kalmex_private.account_sign_ins (
    session_id uuid NOT NULL,
    person_id uuid NOT NULL,
    device_id uuid,
    device_new boolean DEFAULT false NOT NULL,
    country text,
    seen_at timestamp with time zone DEFAULT now() NOT NULL,
    checked_at timestamp with time zone,
    CONSTRAINT account_sign_ins_country_check CHECK ((country ~ '^[A-Z]{2}$'::text)),
    CONSTRAINT account_sign_ins_country_current CHECK ((country IS DISTINCT FROM 'PS'::text))
);

COMMENT ON TABLE kalmex_private.account_sign_ins IS 'Which device each sign-in session (auth.sessions.id) came from and its country (from the IP, country only). A session no device claims within two minutes is checked by the alert job.';

COMMENT ON COLUMN kalmex_private.account_sign_ins.checked_at IS 'When the worker dealt with this sign-in, in the same transaction as its mail. Written by the worker only.';

CREATE TABLE kalmex_private.action_events (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    conversation_id uuid,
    author_id uuid,
    personal boolean NOT NULL,
    kind text NOT NULL,
    happened timestamp with time zone DEFAULT now() NOT NULL,
    fact_id uuid,
    request_id uuid
);

COMMENT ON COLUMN kalmex_private.action_events.request_id IS 'The message a refused save was asked in. Empty for every other kind: their own row names it.';

CREATE TABLE kalmex_private.answer_rule_keys (
    fact_id uuid NOT NULL,
    user_id uuid NOT NULL,
    scope text NOT NULL,
    person_id uuid,
    style text NOT NULL,
    rule_kind kalmex_private.answer_kind NOT NULL,
    status text NOT NULL
);

CREATE TABLE kalmex_private.chat_erase_files (
    user_id uuid NOT NULL,
    chat_id uuid NOT NULL,
    path text NOT NULL
);

CREATE TABLE kalmex_private.fact_trail (
    user_id uuid NOT NULL,
    fact_id uuid NOT NULL,
    reader_id uuid NOT NULL,
    reader text NOT NULL,
    read_by uuid NOT NULL,
    read_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT fact_trail_reader_check CHECK ((reader = ANY (ARRAY['request'::text, 'turn'::text])))
);

CREATE TABLE kalmex_private.forget_removals (
    request_id uuid NOT NULL,
    user_id uuid NOT NULL,
    forget_id uuid NOT NULL,
    transaction_id xid8 DEFAULT pg_current_xact_id() NOT NULL
);

CREATE TABLE kalmex_private.front_leases (
    request_id uuid NOT NULL,
    user_id uuid NOT NULL,
    token uuid NOT NULL,
    generation integer NOT NULL,
    holder text DEFAULT ''::text NOT NULL,
    beat_at timestamp with time zone NOT NULL,
    until timestamp with time zone NOT NULL,
    CONSTRAINT front_leases_generation_check CHECK ((generation > 0)),
    CONSTRAINT front_leases_holder_check CHECK ((char_length(holder) <= 200))
);

COMMENT ON TABLE kalmex_private.front_leases IS 'The writer lease of the conversation role, one per request. Every leased writer call names its current token (55000 otherwise).';

CREATE TABLE kalmex_private.front_released (
    request_id uuid NOT NULL,
    holder text NOT NULL,
    user_id uuid NOT NULL,
    at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT front_released_holder_check CHECK (((char_length(holder) >= 1) AND (char_length(holder) <= 200)))
);

COMMENT ON TABLE kalmex_private.front_released IS 'A route whose begin trip did not answer in time released its holder; a trip of that holder that lands later writes no lease and no reservation.';

CREATE TABLE kalmex_private.front_settings (
    id boolean DEFAULT true NOT NULL,
    trip_ceiling_usd numeric(12,2) DEFAULT 5.00 NOT NULL,
    models text[] DEFAULT ARRAY['claude-sonnet-5-5'::text, 'claude-haiku-5-5'::text, 'claude-opus-5-5'::text] NOT NULL,
    lease_seconds integer NOT NULL,
    CONSTRAINT front_settings_id_check CHECK (id),
    CONSTRAINT front_settings_lease_seconds_check CHECK (((lease_seconds >= 5) AND (lease_seconds <= 600))),
    CONSTRAINT front_settings_models_check CHECK (((cardinality(models) >= 1) AND (cardinality(models) <= 60))),
    CONSTRAINT front_settings_trip_ceiling_usd_check CHECK (((trip_ceiling_usd > (0)::numeric) AND (trip_ceiling_usd <= (100)::numeric)))
);

CREATE TABLE kalmex_private.job_ledger_deferrals (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    count integer NOT NULL
);

CREATE TABLE kalmex_private.live_kinds (
    kind text NOT NULL,
    audience text NOT NULL,
    blind text,
    CONSTRAINT live_kinds_audience_check CHECK ((audience = ANY (ARRAY['chat'::text, 'business'::text, 'owners'::text]))),
    CONSTRAINT live_kinds_check CHECK (((blind IS NULL) OR ((blind = 'admins'::text) AND (audience = 'chat'::text)))),
    CONSTRAINT live_kinds_kind_check CHECK ((kind ~ '^[a-z]+\.[a-z_]+$'::text))
);

COMMENT ON TABLE kalmex_private.live_kinds IS 'The note kinds (registry item keys) and who gets a note of each.';

CREATE TABLE kalmex_private.live_marks (
    user_id uuid NOT NULL,
    person_id uuid NOT NULL,
    seq bigint NOT NULL,
    at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT live_marks_seq_check CHECK ((seq > 0))
);

COMMENT ON TABLE kalmex_private.live_marks IS 'The newest note number per person per business. Written only by kalmex_private.live_note_write; kept while the person has an account (the purge drops a deleted account''s); read only by the server (the watcher).';

CREATE TABLE kalmex_private.live_sources (
    source text NOT NULL,
    kind text NOT NULL,
    ref text,
    chat text
);

COMMENT ON TABLE kalmex_private.live_sources IS 'Which stored change writes a note of which kind.';

CREATE TABLE kalmex_private.mind_job_keys (
    job_id uuid NOT NULL,
    user_id uuid NOT NULL,
    sealed jsonb NOT NULL,
    session_id uuid NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    CONSTRAINT mind_job_keys_sealed_check CHECK ((jsonb_typeof(sealed) = 'object'::text))
);

COMMENT ON TABLE kalmex_private.mind_job_keys IS 'A running job''s sealed sign-in, for the server''s recovery alone. Left out of every backup (tools/recovery/backup.py).';

COMMENT ON COLUMN kalmex_private.mind_job_keys.user_id IS 'Tenant key: the workspace id.';

CREATE TABLE kalmex_private.model_hidden (
    forget_id uuid NOT NULL,
    user_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    reader_id uuid NOT NULL,
    reader text NOT NULL,
    rule text NOT NULL,
    CONSTRAINT model_hidden_reader_check CHECK ((reader = ANY (ARRAY['request'::text, 'turn'::text]))),
    CONSTRAINT model_hidden_rule_check CHECK ((rule = ANY (ARRAY['R1'::text, 'R2'::text, 'R3'::text, 'R4'::text, 'R5'::text])))
);

CREATE TABLE kalmex_private.open_item_answers (
    user_id uuid NOT NULL,
    person_id uuid NOT NULL,
    display_request uuid NOT NULL,
    item_kind text NOT NULL,
    item_id uuid NOT NULL,
    shown_at timestamp with time zone NOT NULL,
    dismissed_at timestamp with time zone,
    listed boolean DEFAULT false NOT NULL,
    "position" integer,
    more integer DEFAULT 0 NOT NULL
);

CREATE TABLE kalmex_private.open_item_delivery (
    user_id uuid NOT NULL,
    person_id uuid NOT NULL,
    item_kind text NOT NULL,
    item_id uuid NOT NULL,
    display_request uuid NOT NULL,
    shown_at timestamp with time zone NOT NULL,
    dismissed_at timestamp with time zone
);

CREATE TABLE kalmex_private.operator_audit (
    id bigint NOT NULL,
    occurred_at timestamp with time zone DEFAULT now() NOT NULL,
    actor text NOT NULL,
    action text NOT NULL,
    CONSTRAINT operator_audit_action_check CHECK (((length(action) >= 1) AND (length(action) <= 300))),
    CONSTRAINT operator_audit_actor_check CHECK (((length(actor) >= 1) AND (length(actor) <= 120)))
);

ALTER TABLE kalmex_private.operator_audit ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME kalmex_private.operator_audit_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE kalmex_private.password_attempts (
    account_hash text NOT NULL,
    window_start timestamp with time zone NOT NULL,
    attempts integer NOT NULL
);

CREATE TABLE kalmex_private.person_had_business (
    person_id uuid NOT NULL,
    first_at timestamp with time zone DEFAULT now() NOT NULL
);

COMMENT ON TABLE kalmex_private.person_had_business IS 'A row once a person has belonged to any business. It outlives the business, so the sign-up business is made only once.';

CREATE TABLE kalmex_private.provider_prefixes (
    prefix text NOT NULL,
    provider text NOT NULL,
    CONSTRAINT provider_prefixes_prefix_check CHECK ((prefix <> ''::text)),
    CONSTRAINT provider_prefixes_provider_check CHECK ((provider = ANY (ARRAY['anthropic'::text, 'openai'::text, 'google'::text])))
);

CREATE UNLOGGED TABLE kalmex_private.rate_counts (
    bucket text NOT NULL,
    window_start timestamp with time zone NOT NULL,
    hits integer DEFAULT 0 NOT NULL
);

COMMENT ON TABLE kalmex_private.rate_counts IS 'Counts in fixed windows (unlogged: a crash forgets the current window, which only loosens one window): sign-in attempts, recovery codes and requests.';

CREATE TABLE kalmex_private.request_event_ids (
    conversation_id uuid NOT NULL,
    event_id uuid NOT NULL,
    user_id uuid NOT NULL,
    seq bigint NOT NULL
);

COMMENT ON TABLE kalmex_private.request_event_ids IS 'The id a caller gave an event or a note and the seq it got: asking again returns that seq, writes nothing.';

CREATE TABLE kalmex_private.session_activity (
    session_id uuid NOT NULL,
    last_seen timestamp with time zone NOT NULL
);

CREATE TABLE kalmex_private.sign_in_failures (
    id bigint NOT NULL,
    bucket text NOT NULL,
    at timestamp with time zone NOT NULL
);

COMMENT ON TABLE kalmex_private.sign_in_failures IS 'Failed sign-in tries of one way in of one account (signin:<password|two_step:factor>:<person>), each with its time; only the last 15 minutes are kept.';

ALTER TABLE kalmex_private.sign_in_failures ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY (
    SEQUENCE NAME kalmex_private.sign_in_failures_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1
);

CREATE TABLE kalmex_private.sign_in_locks (
    bucket text NOT NULL,
    locked_until timestamp with time zone NOT NULL
);

COMMENT ON TABLE kalmex_private.sign_in_locks IS 'One way in of one account is refused until locked_until, 15 minutes after its tenth failed try within 15 minutes.';

CREATE TABLE kalmex_private.sign_up_rule (
    only_first boolean NOT NULL,
    CONSTRAINT sign_up_rule_only_first_check CHECK (only_first)
);

COMMENT ON TABLE kalmex_private.sign_up_rule IS 'One row: this installation takes one account. No row: sign-up is open. Written at every start of a self-hosted installation.';

CREATE TABLE kalmex_private.system_usage (
    id uuid NOT NULL,
    at timestamp with time zone DEFAULT now() NOT NULL,
    period date DEFAULT (date_trunc('month'::text, (now() AT TIME ZONE 'UTC'::text)))::date NOT NULL,
    provider text NOT NULL,
    model text DEFAULT ''::text NOT NULL,
    feature text DEFAULT ''::text NOT NULL,
    cost_usd numeric(14,8) DEFAULT 0 NOT NULL,
    basis text NOT NULL,
    units jsonb DEFAULT '{}'::jsonb NOT NULL,
    reason text DEFAULT ''::text NOT NULL,
    reserved boolean DEFAULT false NOT NULL,
    CONSTRAINT system_usage_basis_check CHECK ((basis = ANY (ARRAY['measured'::text, 'estimated'::text]))),
    CONSTRAINT system_usage_cost_usd_check CHECK ((cost_usd >= (0)::numeric)),
    CONSTRAINT system_usage_feature_check CHECK ((char_length(feature) <= 200)),
    CONSTRAINT system_usage_model_check CHECK ((char_length(model) <= 120)),
    CONSTRAINT system_usage_provider_check CHECK (((char_length(provider) >= 1) AND (char_length(provider) <= 40))),
    CONSTRAINT system_usage_reason_check CHECK ((char_length(reason) <= 600))
);

COMMENT ON TABLE kalmex_private.system_usage IS 'Paid calls made while no business runs (system spend), outside every business''s cap.';

CREATE TABLE kalmex_private.word_places (
    schema_name name DEFAULT 'public'::name NOT NULL,
    table_name name NOT NULL,
    columns text[] NOT NULL,
    chat text NOT NULL,
    request text
);

COMMENT ON TABLE kalmex_private.word_places IS 'Every column that keeps words of a message or a chat. Delete for good takes the words of a fact out of all of them.';

CREATE TABLE kalmex_private.word_removals (
    transaction_id xid8 DEFAULT pg_current_xact_id() NOT NULL
);

CREATE TABLE kalmex_private.worker_heartbeats (
    worker_id text NOT NULL,
    release text DEFAULT ''::text NOT NULL,
    version text DEFAULT ''::text NOT NULL,
    started_at timestamp with time zone DEFAULT now() NOT NULL,
    seen_at timestamp with time zone DEFAULT now() NOT NULL,
    jobs_done bigint DEFAULT 0 NOT NULL,
    configured_names text[],
    CONSTRAINT worker_heartbeats_release_check CHECK ((char_length(release) <= 120)),
    CONSTRAINT worker_heartbeats_version_check CHECK ((char_length(version) <= 64)),
    CONSTRAINT worker_heartbeats_worker_id_check CHECK (((char_length(worker_id) >= 1) AND (char_length(worker_id) <= 200)))
);

COMMENT ON TABLE kalmex_private.worker_heartbeats IS 'Each job worker process, its release and when it was last seen (kalmex_worker_heartbeat).';

CREATE TABLE kalmex_private.zone_names (
    name text NOT NULL
);

CREATE TABLE public.ai_provider_health (
    user_id uuid NOT NULL,
    provider text NOT NULL,
    state text NOT NULL,
    at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ai_provider_health_provider_check CHECK ((provider = ANY (ARRAY['anthropic'::text, 'openai'::text, 'google'::text]))),
    CONSTRAINT ai_provider_health_state_check CHECK ((state = ANY (ARRAY['ok'::text, 'rejected'::text, 'no_credit'::text, 'not_allowed'::text, 'unreachable'::text])))
);

COMMENT ON TABLE public.ai_provider_health IS 'The last word of a provider about a business''s key: ok (a real call worked, at = when), rejected, no_credit, not_allowed or unreachable (the test call could not reach the provider); one row per business and provider, deleted when the key changes (clear). Members read; only the server writes (kalmex_ai_health_set).';

COMMENT ON COLUMN public.ai_provider_health.user_id IS 'The business this row belongs to (the workspace id).';

CREATE TABLE public.ai_provider_models (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    provider text NOT NULL,
    model text NOT NULL,
    display_name text,
    status text DEFAULT 'current'::text NOT NULL,
    retires_on date,
    listed_at timestamp with time zone,
    details jsonb DEFAULT '{}'::jsonb NOT NULL,
    first_seen timestamp with time zone DEFAULT now() NOT NULL,
    last_seen timestamp with time zone DEFAULT now() NOT NULL,
    retired_at timestamp with time zone,
    CONSTRAINT ai_provider_models_details_check CHECK ((jsonb_typeof(details) = 'object'::text)),
    CONSTRAINT ai_provider_models_display_name_check CHECK ((char_length(display_name) <= 200)),
    CONSTRAINT ai_provider_models_model_check CHECK ((model ~ '^[A-Za-z0-9][A-Za-z0-9._:/_-]{0,119}$'::text)),
    CONSTRAINT ai_provider_models_provider_check CHECK ((provider = ANY (ARRAY['anthropic'::text, 'openai'::text, 'google'::text]))),
    CONSTRAINT ai_provider_models_status_check CHECK ((status = ANY (ARRAY['current'::text, 'retiring'::text, 'retired'::text])))
);

COMMENT ON TABLE public.ai_provider_models IS 'Each provider''s model list as the business''s own key sees it, read once a day. current: listed; retiring: listed with an announced retirement (retires_on); retired: no longer listed (retired_at). Members read; only the server writes (kalmex_ai_models_store).';

COMMENT ON COLUMN public.ai_provider_models.user_id IS 'The business this row belongs to (the workspace id).';

COMMENT ON COLUMN public.ai_provider_models.details IS 'What the provider''s list says about the model (limits, capabilities, its own dates), as listed.';

CREATE TABLE public.ai_request_log (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    person_id uuid,
    job_type text NOT NULL,
    feature text DEFAULT ''::text NOT NULL,
    provider text NOT NULL,
    model text NOT NULL,
    model_version text,
    chosen_by text NOT NULL,
    status text NOT NULL,
    error_kind text,
    input_tokens integer DEFAULT 0 NOT NULL,
    output_tokens integer DEFAULT 0 NOT NULL,
    cache_read_tokens integer DEFAULT 0 NOT NULL,
    cache_write_tokens integer DEFAULT 0 NOT NULL,
    cost_usd numeric(14,8) DEFAULT 0 NOT NULL,
    cost_basis text NOT NULL,
    attempts smallint DEFAULT 1 NOT NULL,
    provider_request_id text,
    first_token_ms integer,
    total_ms integer,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    job_id uuid,
    CONSTRAINT ai_request_log_attempts_check CHECK (((attempts >= 1) AND (attempts <= 4))),
    CONSTRAINT ai_request_log_cache_read_tokens_check CHECK ((cache_read_tokens >= 0)),
    CONSTRAINT ai_request_log_cache_write_tokens_check CHECK ((cache_write_tokens >= 0)),
    CONSTRAINT ai_request_log_chosen_by_check CHECK ((chosen_by = ANY (ARRAY['request'::text, 'job_type'::text, 'default'::text, 'handover'::text]))),
    CONSTRAINT ai_request_log_cost_basis_check CHECK ((cost_basis = ANY (ARRAY['measured'::text, 'estimated'::text, 'not_billed'::text]))),
    CONSTRAINT ai_request_log_cost_usd_check CHECK ((cost_usd >= (0)::numeric)),
    CONSTRAINT ai_request_log_error_kind_check CHECK ((error_kind ~ '^[a-z_]{1,40}$'::text)),
    CONSTRAINT ai_request_log_feature_check CHECK ((char_length(feature) <= 120)),
    CONSTRAINT ai_request_log_first_token_ms_check CHECK ((first_token_ms >= 0)),
    CONSTRAINT ai_request_log_input_tokens_check CHECK ((input_tokens >= 0)),
    CONSTRAINT ai_request_log_job_type_check CHECK ((job_type ~ '^[a-z][a-z0-9_]{1,39}$'::text)),
    CONSTRAINT ai_request_log_model_check CHECK ((model ~ '^[A-Za-z0-9][A-Za-z0-9._:/_-]{0,119}$'::text)),
    CONSTRAINT ai_request_log_model_version_check CHECK ((char_length(model_version) <= 120)),
    CONSTRAINT ai_request_log_output_tokens_check CHECK ((output_tokens >= 0)),
    CONSTRAINT ai_request_log_provider_check CHECK ((provider = ANY (ARRAY['anthropic'::text, 'openai'::text, 'google'::text, 'local'::text]))),
    CONSTRAINT ai_request_log_provider_request_id_check CHECK ((char_length(provider_request_id) <= 200)),
    CONSTRAINT ai_request_log_status_check CHECK ((status = ANY (ARRAY['ok'::text, 'failed'::text]))),
    CONSTRAINT ai_request_log_total_ms_check CHECK ((total_ms >= 0))
);

COMMENT ON TABLE public.ai_request_log IS 'One row per AI request: business, person, job type, the model that ran and who chose it (request, job_type setting, default), tokens and cost (measured from the provider''s numbers, estimated when an attempt may be billed without numbers, not_billed). Members read; only the server writes (kalmex_ai_request_record).';

COMMENT ON COLUMN public.ai_request_log.user_id IS 'The business this row belongs to (the workspace id).';

COMMENT ON COLUMN public.ai_request_log.job_id IS 'The background job this call worked for (the one brain), if any.';

CREATE TABLE public.kalmex_agent_receipts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    turn_id uuid,
    job_id uuid,
    approval_id uuid,
    author_id uuid NOT NULL,
    outcome_key text NOT NULL,
    part text DEFAULT ''::text NOT NULL,
    action text NOT NULL,
    kind text NOT NULL,
    status text NOT NULL,
    summary text DEFAULT ''::text NOT NULL,
    detail jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    request_id uuid,
    CONSTRAINT kalmex_agent_receipts_action_check CHECK (((char_length(btrim(action)) >= 1) AND (char_length(btrim(action)) <= 200))),
    CONSTRAINT kalmex_agent_receipts_detail_check CHECK (((jsonb_typeof(detail) = 'object'::text) AND (pg_column_size(detail) <= 32768))),
    CONSTRAINT kalmex_agent_receipts_kind_check CHECK ((kind = ANY (ARRAY['read'::text, 'draft'::text, 'send'::text, 'post'::text, 'pay'::text, 'money'::text, 'record'::text, 'schedule'::text, 'delete'::text, 'answer'::text, 'background'::text, 'notify'::text, 'question'::text]))),
    CONSTRAINT kalmex_agent_receipts_outcome_key_check CHECK (((char_length(outcome_key) >= 1) AND (char_length(outcome_key) <= 200))),
    CONSTRAINT kalmex_agent_receipts_part_check CHECK ((char_length(part) <= 300)),
    CONSTRAINT kalmex_agent_receipts_status_check CHECK ((status = ANY (ARRAY['done'::text, 'failed'::text, 'waiting_approval'::text, 'rejected'::text, 'blocked'::text, 'not_available'::text, 'running'::text, 'expired'::text, 'paused'::text, 'asked'::text]))),
    CONSTRAINT kalmex_agent_receipts_summary_check CHECK ((char_length(summary) <= 2000))
);

COMMENT ON TABLE public.kalmex_agent_receipts IS 'One receipt per outcome of an agent turn or of its background work (what was read, drafted, waits for approval, was done, failed or refused, and why). Readable with the thread; written only by kalmex_agent_receipt_record.';

COMMENT ON COLUMN public.kalmex_agent_receipts.user_id IS 'The business this row belongs to (the workspace id).';

COMMENT ON COLUMN public.kalmex_agent_receipts.author_id IS 'The author of the thread (set from the thread, never from the request).';

COMMENT ON COLUMN public.kalmex_agent_receipts.outcome_key IS 'One outcome, one receipt: a second write of the same key updates the receipt (for example waiting_approval to done).';

COMMENT ON COLUMN public.kalmex_agent_receipts.request_id IS 'The request this receipt belongs to; null when there is no request.';

CREATE TABLE public.kalmex_agent_settings (
    user_id uuid NOT NULL,
    modes jsonb DEFAULT '{}'::jsonb NOT NULL,
    paused boolean DEFAULT false NOT NULL,
    paused_at timestamp with time zone,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by uuid,
    paused_by uuid,
    CONSTRAINT kalmex_agent_settings_modes_check CHECK (((jsonb_typeof(modes) = 'object'::text) AND (pg_column_size(modes) <= 4096) AND (NOT jsonb_path_exists(modes, '$.*?((@ != "off" && @ != "ask") && @ != "auto")'::jsonpath)) AND (COALESCE((modes ->> 'pay'::text), 'ask'::text) <> 'auto'::text) AND (COALESCE((modes ->> 'money'::text), 'off'::text) = 'off'::text)))
);

COMMENT ON TABLE public.kalmex_agent_settings IS 'The mode of each kind of action the agent takes for the business (off, ask = ask first, auto) and the one pause switch. Members read; owners and admins change it. Paying is never automatic and moving money is always off. The agent never writes this table.';

COMMENT ON COLUMN public.kalmex_agent_settings.user_id IS 'The business this row belongs to (the workspace id).';

COMMENT ON COLUMN public.kalmex_agent_settings.paused_by IS 'Who switched Pause all on (null while it is off). Set by the stamp trigger only.';

CREATE TABLE public.kalmex_business_profile (
    user_id uuid NOT NULL,
    services jsonb DEFAULT '[]'::jsonb NOT NULL,
    customers jsonb DEFAULT '{}'::jsonb NOT NULL,
    tone jsonb DEFAULT '{}'::jsonb NOT NULL,
    sources jsonb DEFAULT '{}'::jsonb NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by uuid,
    CONSTRAINT kalmex_business_profile_check CHECK (((octet_length((services)::text) <= 200000) AND (octet_length((customers)::text) <= 4096) AND (octet_length((tone)::text) <= 6144))),
    CONSTRAINT kalmex_business_profile_customers_check CHECK (kalmex_private.business_profile_valid(customers, kalmex_private.business_profile_schema('customers'::text))),
    CONSTRAINT kalmex_business_profile_services_check CHECK (kalmex_private.business_profile_valid(services, kalmex_private.business_profile_schema('services'::text))),
    CONSTRAINT kalmex_business_profile_sources_check CHECK (((jsonb_typeof(sources) = 'object'::text) AND (octet_length((sources)::text) <= 2048))),
    CONSTRAINT kalmex_business_profile_tone_check CHECK (kalmex_private.business_profile_valid(tone, kalmex_private.business_profile_schema('tone'::text)))
);

CREATE TABLE public.kalmex_chat_approvals (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    turn_id uuid,
    author_id uuid NOT NULL,
    kind text NOT NULL,
    title text NOT NULL,
    summary text DEFAULT ''::text NOT NULL,
    payload jsonb DEFAULT '{}'::jsonb NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    decided_by uuid,
    decided_at timestamp with time zone,
    decision_click uuid,
    claim uuid,
    executions integer DEFAULT 0 NOT NULL,
    finished_at timestamp with time zone,
    result jsonb,
    error text,
    request_id uuid,
    CONSTRAINT kalmex_chat_approvals_error_check CHECK ((char_length(error) <= 500)),
    CONSTRAINT kalmex_chat_approvals_executions_check CHECK (((executions >= 0) AND (executions <= 1))),
    CONSTRAINT kalmex_chat_approvals_kind_check CHECK (((char_length(kind) <= 80) AND (kind ~ '^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$'::text))),
    CONSTRAINT kalmex_chat_approvals_payload_check CHECK (((jsonb_typeof(payload) = 'object'::text) AND (pg_column_size(payload) <= 32768))),
    CONSTRAINT kalmex_chat_approvals_result_check CHECK (((result IS NULL) OR (pg_column_size(result) <= 32768))),
    CONSTRAINT kalmex_chat_approvals_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'approved'::text, 'rejected'::text, 'expired'::text, 'done'::text, 'failed'::text]))),
    CONSTRAINT kalmex_chat_approvals_summary_check CHECK ((char_length(summary) <= 2000)),
    CONSTRAINT kalmex_chat_approvals_title_check CHECK (((char_length(btrim(title)) >= 1) AND (char_length(btrim(title)) <= 200)))
);

COMMENT ON TABLE public.kalmex_chat_approvals IS 'A business action proposed in a thread that waits for its author''s Approve or Reject. One decision, at most one execution (executions 0 or 1). Readable with the thread; written only by the approval functions.';

COMMENT ON COLUMN public.kalmex_chat_approvals.user_id IS 'The business this row belongs to (the workspace id).';

COMMENT ON COLUMN public.kalmex_chat_approvals.author_id IS 'The author of the thread: the only person who may decide (set from the thread, never from the request).';

COMMENT ON COLUMN public.kalmex_chat_approvals.kind IS 'The action handler that runs it once approved (backend/services/chat_approvals.py, HANDLERS).';

COMMENT ON COLUMN public.kalmex_chat_approvals.decision_click IS 'The browser''s id of the deciding click: the same click repeated (a retried request) gets the same answer and runs nothing again.';

COMMENT ON COLUMN public.kalmex_chat_approvals.claim IS 'The execution token handed to the one decision that approved it; the result is accepted only with it.';

COMMENT ON COLUMN public.kalmex_chat_approvals.request_id IS 'The request this card was asked in; null when there is no request (turn_id is still written).';

CREATE TABLE public.kalmex_chat_blob_cleanup (
    path text NOT NULL,
    user_id uuid NOT NULL,
    queued_at timestamp with time zone DEFAULT now() NOT NULL,
    attempts integer DEFAULT 0 NOT NULL
);

COMMENT ON COLUMN public.kalmex_chat_blob_cleanup.user_id IS 'Tenant key: the id of the workspace (business) this row belongs to. Not a person id.';

CREATE TABLE public.kalmex_chat_erase_log (
    user_id uuid NOT NULL,
    chat_id uuid NOT NULL,
    erased_by uuid,
    erased_at timestamp with time zone DEFAULT now() NOT NULL,
    counts jsonb NOT NULL,
    CONSTRAINT kalmex_chat_erase_log_counts_check CHECK (kalmex_private.chat_erase_counts_valid(counts))
);

CREATE TABLE public.kalmex_chat_results (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    job_id uuid NOT NULL,
    author_id uuid,
    shared_at timestamp with time zone,
    shared_by uuid,
    kind text NOT NULL,
    title text NOT NULL,
    answer text DEFAULT ''::text NOT NULL,
    details jsonb DEFAULT '{}'::jsonb NOT NULL,
    inputs jsonb DEFAULT '{}'::jsonb NOT NULL,
    model text,
    provider text,
    usage jsonb DEFAULT '{}'::jsonb NOT NULL,
    cost_usd numeric DEFAULT 0 NOT NULL,
    cost_basis text DEFAULT 'none'::text NOT NULL,
    ledger_table text,
    ledger_ref uuid,
    completed_at timestamp with time zone DEFAULT now() NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT kalmex_chat_results_cost_basis_check CHECK ((cost_basis = ANY (ARRAY['measured'::text, 'estimated'::text, 'reported'::text, 'none'::text]))),
    CONSTRAINT kalmex_chat_results_cost_usd_check CHECK ((cost_usd >= (0)::numeric))
);

COMMENT ON TABLE public.kalmex_chat_results IS 'Saved results of finished work in a thread: what was asked, the answer, the model, the cost and the ledger entry. Written only by the database when a job completes; reopening reads this row and never calls a model.';

COMMENT ON COLUMN public.kalmex_chat_results.user_id IS 'Tenant key: the id of the workspace (business) this row belongs to. Not a person id.';

COMMENT ON COLUMN public.kalmex_chat_results.cost_basis IS 'measured: every ledger row of the job is settled; estimated: some are still reserved; reported: no ledger row, the provider''s usage figure; none: no cost recorded.';

COMMENT ON COLUMN public.kalmex_chat_results.ledger_ref IS 'The ledger entry of this result when one exists: a row id of the table named in ledger_table (today kalmex_work_spend, the job''s latest spending row).';

CREATE TABLE public.kalmex_chat_trash (
    user_id uuid NOT NULL,
    chat_id uuid NOT NULL,
    author_id uuid NOT NULL,
    trashed_at timestamp with time zone DEFAULT now() NOT NULL,
    trashed_by uuid NOT NULL,
    erase_after timestamp with time zone DEFAULT (now() + '720:00:00'::interval) NOT NULL,
    erase_started_at timestamp with time zone,
    erased_at timestamp with time zone,
    files_pending integer DEFAULT 0 NOT NULL,
    CONSTRAINT kalmex_chat_trash_files_pending_check CHECK ((files_pending >= 0))
);

CREATE TABLE public.kalmex_chat_turns (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    message text NOT NULL,
    reply text DEFAULT ''::text NOT NULL,
    status text DEFAULT 'working'::text NOT NULL,
    metrics jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    author_id uuid DEFAULT kalmex_private.signed_in_person(),
    retried_by uuid,
    session_id uuid DEFAULT kalmex_private.current_session_id(),
    partial_reply text,
    partial_at timestamp with time zone,
    started_at timestamp with time zone
);

COMMENT ON COLUMN public.kalmex_chat_turns.user_id IS 'Tenant key: the id of the workspace (business) this row belongs to. Not a person id.';

COMMENT ON COLUMN public.kalmex_chat_turns.author_id IS 'The person who wrote this message (the reply is always Kalmex''s).';

COMMENT ON COLUMN public.kalmex_chat_turns.retried_by IS 'The turn that retried this message after its reply did not finish.';

COMMENT ON COLUMN public.kalmex_chat_turns.session_id IS 'The sign-in session that sent this message. When that session ends while the reply is still working, the reply has stopped (kalmex_private.turn_session_ended).';

COMMENT ON COLUMN public.kalmex_chat_turns.partial_reply IS 'The reply written so far while the turn is working (saved as it streams); the backend clears it when the turn ends, and nothing reads it once the turn is done or failed.';

COMMENT ON COLUMN public.kalmex_chat_turns.partial_at IS 'When the answering process last saved the partial reply or its heartbeat (every 5 s).';

COMMENT ON COLUMN public.kalmex_chat_turns.started_at IS 'When a message that waited behind another reply began to be answered; null when it started at once (created_at).';

CREATE TABLE public.kalmex_connection_attempts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    provider text NOT NULL,
    label text NOT NULL,
    services text[] DEFAULT '{}'::text[] NOT NULL,
    scopes text[] DEFAULT '{}'::text[] NOT NULL,
    connection_id uuid,
    person_id uuid,
    state_hash text DEFAULT (md5((gen_random_uuid())::text) || md5((gen_random_uuid())::text)) NOT NULL,
    login_hint text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    expires_at timestamp with time zone DEFAULT (now() + '00:10:00'::interval) NOT NULL,
    claimed_at timestamp with time zone,
    finished_at timestamp with time zone,
    outcome text,
    CONSTRAINT kalmex_connection_attempts_label_check CHECK (((char_length(btrim(label)) >= 1) AND (char_length(btrim(label)) <= 80))),
    CONSTRAINT kalmex_connection_attempts_login_hint_check CHECK ((char_length(login_hint) <= 320)),
    CONSTRAINT kalmex_connection_attempts_outcome_check CHECK ((outcome = ANY (ARRAY['connected'::text, 'failed'::text]))),
    CONSTRAINT kalmex_connection_attempts_provider_check CHECK ((provider ~ '^[a-z][a-z0-9_]{1,31}$'::text)),
    CONSTRAINT kalmex_connection_attempts_scopes_check CHECK ((cardinality(scopes) <= 40)),
    CONSTRAINT kalmex_connection_attempts_services_check CHECK ((cardinality(services) <= 12)),
    CONSTRAINT kalmex_connection_attempts_state_hash_check CHECK ((state_hash ~ '^[0-9a-f]{64}$'::text))
);

COMMENT ON TABLE public.kalmex_connection_attempts IS 'One row per sign-in started at a provider (single use, 10 minutes). Holds the keyed hash of the state, never the state; the PKCE verifier is derived from the state on the server and never stored.';

COMMENT ON COLUMN public.kalmex_connection_attempts.user_id IS 'The business this row belongs to (the workspace id).';

COMMENT ON COLUMN public.kalmex_connection_attempts.connection_id IS 'A reconnect: the connection it renews; after success: the connection it made.';

CREATE TABLE public.kalmex_connections (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    provider text NOT NULL,
    label text NOT NULL,
    services text[] DEFAULT '{}'::text[] NOT NULL,
    account_id text NOT NULL,
    account_name text,
    scopes text[] DEFAULT '{}'::text[] NOT NULL,
    status text DEFAULT 'connected'::text NOT NULL,
    status_reason text,
    status_detail text,
    failures integer DEFAULT 0 NOT NULL,
    access_expires_at timestamp with time zone,
    token_version integer DEFAULT 0 NOT NULL,
    refresh_lease_until timestamp with time zone,
    refresh_lease_holder uuid,
    checked_at timestamp with time zone,
    check_ok_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by uuid,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT kalmex_connections_account_id_check CHECK (((char_length(account_id) >= 1) AND (char_length(account_id) <= 200))),
    CONSTRAINT kalmex_connections_account_name_check CHECK ((char_length(account_name) <= 320)),
    CONSTRAINT kalmex_connections_failures_check CHECK ((failures >= 0)),
    CONSTRAINT kalmex_connections_label_check CHECK (((char_length(btrim(label)) >= 1) AND (char_length(btrim(label)) <= 80))),
    CONSTRAINT kalmex_connections_provider_check CHECK ((provider ~ '^[a-z][a-z0-9_]{1,31}$'::text)),
    CONSTRAINT kalmex_connections_scopes_check CHECK ((cardinality(scopes) <= 40)),
    CONSTRAINT kalmex_connections_services_check CHECK ((cardinality(services) <= 12)),
    CONSTRAINT kalmex_connections_status_check CHECK ((status = ANY (ARRAY['connected'::text, 'needs_reconnect'::text, 'error'::text]))),
    CONSTRAINT kalmex_connections_status_detail_check CHECK ((char_length(status_detail) <= 300)),
    CONSTRAINT kalmex_connections_status_reason_check CHECK ((char_length(status_reason) <= 60)),
    CONSTRAINT kalmex_connections_token_version_check CHECK ((token_version >= 0))
);

COMMENT ON TABLE public.kalmex_connections IS 'One row per account of an outside service a business connected (several per service allowed, each with its own label). The tokens are in workspace_secrets (conn:<id>:refresh, conn:<id>:access). Members read; only the connection functions write.';

COMMENT ON COLUMN public.kalmex_connections.user_id IS 'The business this row belongs to (the workspace id).';

COMMENT ON COLUMN public.kalmex_connections.status IS 'connected: the provider accepts the grant. needs_reconnect: the provider refused the grant itself (revoked, expired, a permission declined); only signing in again fixes it. error: the provider could not be reached 3 times in a row. No row: disconnected.';

COMMENT ON COLUMN public.kalmex_connections.token_version IS 'Raised whenever the tokens in the vault change, so every backend process knows its cached access token is stale.';

COMMENT ON COLUMN public.kalmex_connections.refresh_lease_until IS 'Single flight: the one process refreshing the access token holds this lease; the others wait for its result.';

CREATE TABLE public.kalmex_conversation_sources (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    name text NOT NULL,
    sha256 text NOT NULL,
    mime text NOT NULL,
    status text DEFAULT 'queued'::text NOT NULL,
    pages jsonb DEFAULT '[]'::jsonb NOT NULL,
    error text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone,
    request_ids uuid[] DEFAULT '{}'::uuid[] NOT NULL,
    made_in uuid
);

COMMENT ON COLUMN public.kalmex_conversation_sources.user_id IS 'Tenant key: the id of the workspace (business) this row belongs to. Not a person id.';

COMMENT ON COLUMN public.kalmex_conversation_sources.made_in IS 'The request whose answer made this picture; empty for a file a person attached.';

CREATE TABLE public.kalmex_customers (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    name text NOT NULL,
    company text DEFAULT ''::text NOT NULL,
    phone text DEFAULT ''::text NOT NULL,
    phone_digits text GENERATED ALWAYS AS (regexp_replace(regexp_replace(lower(phone), '\s*(ext|extension|x|#).*$'::text, ''::text), '\D'::text, ''::text, 'g'::text)) STORED,
    email text DEFAULT ''::text NOT NULL,
    address text DEFAULT ''::text NOT NULL,
    notes text DEFAULT ''::text NOT NULL,
    search_text text GENERATED ALWAYS AS (lower(((((name || ' '::text) || company) || ' '::text) || email))) STORED,
    created_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    kind public.customer_kind DEFAULT ''::public.customer_kind NOT NULL,
    CONSTRAINT kalmex_customers_address_check CHECK ((length(address) <= 400)),
    CONSTRAINT kalmex_customers_company_check CHECK ((length(company) <= 200)),
    CONSTRAINT kalmex_customers_email_check CHECK ((length(email) <= 254)),
    CONSTRAINT kalmex_customers_name_check CHECK (((length(btrim(name)) >= 1) AND (length(btrim(name)) <= 200))),
    CONSTRAINT kalmex_customers_notes_check CHECK ((length(notes) <= 4000)),
    CONSTRAINT kalmex_customers_phone_check CHECK ((length(phone) <= 60))
);

COMMENT ON TABLE public.kalmex_customers IS 'The customers of a business (private data of the business). Members read; owners and admins write. Found by name, company, email (search_text) and by the digits of the phone (phone_digits).';

COMMENT ON COLUMN public.kalmex_customers.user_id IS 'The business this row belongs to (the workspace id).';

CREATE TABLE public.kalmex_deck_later (
    user_id uuid NOT NULL,
    person_id uuid DEFAULT auth.uid() NOT NULL,
    connection_id uuid NOT NULL,
    thread text NOT NULL,
    mail text NOT NULL,
    until timestamp with time zone NOT NULL,
    CONSTRAINT kalmex_deck_later_mail_check CHECK (((char_length(mail) >= 1) AND (char_length(mail) <= 200))),
    CONSTRAINT kalmex_deck_later_thread_check CHECK (((char_length(thread) >= 1) AND (char_length(thread) <= 200)))
);

COMMENT ON COLUMN public.kalmex_deck_later.user_id IS 'Tenant key: the workspace id.';

CREATE TABLE public.kalmex_deck_reads (
    user_id uuid NOT NULL,
    connection_id uuid NOT NULL,
    service text NOT NULL,
    state text DEFAULT 'reading'::text NOT NULL,
    rows jsonb DEFAULT '[]'::jsonb NOT NULL,
    unread integer,
    more boolean DEFAULT false NOT NULL,
    read_at timestamp with time zone,
    tried_at timestamp with time zone DEFAULT '1970-01-01 00:00:00+00'::timestamp with time zone NOT NULL,
    reading_until timestamp with time zone DEFAULT '1970-01-01 00:00:00+00'::timestamp with time zone NOT NULL,
    CONSTRAINT kalmex_deck_reads_rows_check CHECK ((jsonb_typeof(rows) = 'array'::text)),
    CONSTRAINT kalmex_deck_reads_service_check CHECK ((service = ANY (ARRAY['mail'::text, 'calendar'::text]))),
    CONSTRAINT kalmex_deck_reads_state_check CHECK ((state = ANY (ARRAY['reading'::text, 'ok'::text, 'unknown'::text, 'connect'::text]))),
    CONSTRAINT kalmex_deck_reads_unread_check CHECK ((unread >= 0))
);

COMMENT ON COLUMN public.kalmex_deck_reads.user_id IS 'Tenant key: the workspace id.';

CREATE TABLE public.kalmex_feature_flags (
    key text NOT NULL,
    description text DEFAULT ''::text NOT NULL,
    enabled boolean DEFAULT true NOT NULL,
    everyone boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT kalmex_feature_flags_description_check CHECK ((length(description) <= 500)),
    CONSTRAINT kalmex_feature_flags_key_check CHECK ((key ~ '^[a-z][a-z0-9_]{1,62}$'::text))
);

COMMENT ON TABLE public.kalmex_feature_flags IS 'The switches of the installation: one is on when enabled and everyone are both true. Service role only.';

CREATE TABLE public.kalmex_live_notes (
    user_id uuid NOT NULL,
    person_id uuid NOT NULL,
    seq bigint NOT NULL,
    kind text NOT NULL,
    ref uuid,
    chat uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT kalmex_live_notes_blind_check CHECK (((chat IS NOT NULL) OR (ref IS NULL) OR (kind = ANY (ARRAY['settings.permissions'::text, 'team.members'::text])))),
    CONSTRAINT kalmex_live_notes_kind_check CHECK ((kind = ANY (ARRAY['actions.done'::text, 'actions.waiting'::text, 'chats.chats'::text, 'chats.requests'::text, 'connections.keys'::text, 'costs.cap'::text, 'costs.charges'::text, 'deck.reads'::text, 'results.results'::text, 'settings.permissions'::text, 'team.members'::text, 'work.items'::text]))),
    CONSTRAINT kalmex_live_notes_seq_check CHECK ((seq > 0))
);

COMMENT ON TABLE public.kalmex_live_notes IS 'One note per person who may read a change of a registered record: its kind (a registry item key), the id of what changed and its chat, numbered per person per business without a gap. No text, title, amount or state. Written only by kalmex_private.live_note_write at commit; kept an hour (kalmex_live_notes_purge).';

COMMENT ON COLUMN public.kalmex_live_notes.user_id IS 'Tenant key: the workspace id.';

CREATE TABLE public.kalmex_local_model_keys (
    user_id uuid NOT NULL,
    person_id uuid NOT NULL,
    ciphertext text NOT NULL,
    nonce text NOT NULL,
    key_id text NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT kalmex_local_model_keys_ciphertext_check CHECK (((char_length(ciphertext) >= 1) AND (char_length(ciphertext) <= 12000))),
    CONSTRAINT kalmex_local_model_keys_key_id_check CHECK (((char_length(key_id) >= 1) AND (char_length(key_id) <= 64))),
    CONSTRAINT kalmex_local_model_keys_nonce_check CHECK (((char_length(nonce) >= 1) AND (char_length(nonce) <= 64)))
);

COMMENT ON TABLE public.kalmex_local_model_keys IS 'The sealed optional key of one person''s own local model server. Only that person''s row is visible to them; the key opens only with the server''s master key, for that person''s own calls.';

COMMENT ON COLUMN public.kalmex_local_model_keys.user_id IS 'The business this row belongs to (the workspace id).';

CREATE TABLE public.kalmex_local_models (
    user_id uuid NOT NULL,
    person_id uuid NOT NULL,
    address text NOT NULL,
    model text DEFAULT ''::text NOT NULL,
    jobs text[] DEFAULT '{}'::text[] NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    chat_on boolean DEFAULT false NOT NULL,
    cloud_fallback boolean DEFAULT false NOT NULL,
    check_pass jsonb,
    check_run jsonb,
    CONSTRAINT kalmex_local_models_address_check CHECK (((char_length(address) >= 1) AND (char_length(address) <= 300))),
    CONSTRAINT kalmex_local_models_check_pass_check CHECK (((check_pass IS NULL) OR ((jsonb_typeof(check_pass) = 'object'::text) AND (pg_column_size(check_pass) < 65536)))),
    CONSTRAINT kalmex_local_models_check_run_check CHECK (((check_run IS NULL) OR ((jsonb_typeof(check_run) = 'object'::text) AND (pg_column_size(check_run) < 2048)))),
    CONSTRAINT kalmex_local_models_jobs_check CHECK ((jobs <@ ARRAY['chat'::text, 'writing'::text])),
    CONSTRAINT kalmex_local_models_model_check CHECK ((model ~ '^([A-Za-z0-9][A-Za-z0-9._:/_-]{0,159})?$'::text))
);

COMMENT ON TABLE public.kalmex_local_models IS 'A model on one person''s own computer, for that person''s own requests only. Readable and writable by that person only.';

COMMENT ON COLUMN public.kalmex_local_models.user_id IS 'The business this row belongs to (the workspace id).';

COMMENT ON COLUMN public.kalmex_local_models.chat_on IS 'The person uses their own model for their chats (needs a valid check_pass, verified on the server per message).';

COMMENT ON COLUMN public.kalmex_local_models.cloud_fallback IS 'A reply continues on the normal model when the own model does not answer.';

COMMENT ON COLUMN public.kalmex_local_models.check_pass IS 'The sealed result of the check of this exact model (vault envelope; only the server can seal one).';

COMMENT ON COLUMN public.kalmex_local_models.check_run IS 'The check that is running now (state, model, started), or null; a row that says running with no live run is an interrupted check.';

CREATE TABLE public.kalmex_mail_drafts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    author_id uuid DEFAULT auth.uid() NOT NULL,
    conversation_id uuid NOT NULL,
    revision integer DEFAULT 1 NOT NULL,
    body jsonb NOT NULL,
    saving text,
    sending text,
    saved jsonb,
    sent jsonb,
    last_sender text,
    used_at timestamp with time zone,
    CONSTRAINT kalmex_mail_drafts_body_check CHECK ((jsonb_typeof(body) = 'object'::text)),
    CONSTRAINT kalmex_mail_drafts_revision_check CHECK ((revision > 0))
);

COMMENT ON COLUMN public.kalmex_mail_drafts.user_id IS 'Tenant key: the workspace id.';

CREATE TABLE public.kalmex_mind_jobs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    author_id uuid NOT NULL,
    request_id uuid NOT NULL,
    title text NOT NULL,
    goal text NOT NULL,
    known text DEFAULT ''::text NOT NULL,
    steps jsonb DEFAULT '[]'::jsonb NOT NULL,
    state text DEFAULT 'running'::text NOT NULL,
    found jsonb DEFAULT '[]'::jsonb NOT NULL,
    result text,
    cost_usd numeric(18,8) DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    limit_usd numeric(12,6),
    held_usd numeric(18,8) DEFAULT 0 NOT NULL,
    worker uuid,
    lease_until timestamp with time zone DEFAULT now() NOT NULL,
    changes jsonb DEFAULT '[]'::jsonb NOT NULL,
    waiting jsonb DEFAULT '[]'::jsonb NOT NULL,
    revision integer DEFAULT 0 NOT NULL,
    flow jsonb DEFAULT '{}'::jsonb NOT NULL,
    seen_at timestamp with time zone,
    CONSTRAINT kalmex_mind_jobs_cost_usd_check CHECK ((cost_usd >= (0)::numeric)),
    CONSTRAINT kalmex_mind_jobs_flow_check CHECK (((jsonb_typeof(flow) = 'object'::text) AND (pg_column_size(flow) <= 1000000))),
    CONSTRAINT kalmex_mind_jobs_found_check CHECK (((jsonb_typeof(found) = 'array'::text) AND (pg_column_size(found) <= 1000000))),
    CONSTRAINT kalmex_mind_jobs_goal_check CHECK (((char_length(goal) >= 1) AND (char_length(goal) <= 20000))),
    CONSTRAINT kalmex_mind_jobs_known_check CHECK ((char_length(known) <= 40000)),
    CONSTRAINT kalmex_mind_jobs_limit_usd_check CHECK ((limit_usd > (0)::numeric)),
    CONSTRAINT kalmex_mind_jobs_state_check CHECK ((state = ANY (ARRAY['running'::text, 'done'::text, 'stopped'::text, 'failed'::text]))),
    CONSTRAINT kalmex_mind_jobs_steps_check CHECK ((jsonb_typeof(steps) = 'array'::text)),
    CONSTRAINT kalmex_mind_jobs_title_check CHECK (((char_length(title) >= 1) AND (char_length(title) <= 200)))
);

CREATE TABLE public.kalmex_model_moves (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    level text NOT NULL,
    person_id uuid,
    chat_id uuid,
    kind text NOT NULL,
    model text NOT NULL,
    provider text NOT NULL,
    moved_at timestamp with time zone DEFAULT now() NOT NULL,
    seen_at timestamp with time zone,
    CONSTRAINT kalmex_model_moves_kind_check CHECK ((kind = ANY (ARRAY['conversation'::text, 'jobs'::text, 'search'::text, 'pictures'::text, 'images'::text]))),
    CONSTRAINT kalmex_model_moves_level_check CHECK ((level = ANY (ARRAY['business'::text, 'person'::text, 'chat'::text]))),
    CONSTRAINT kalmex_model_moves_level_shape CHECK ((((level = 'business'::text) AND (person_id IS NULL) AND (chat_id IS NULL)) OR ((level = 'person'::text) AND (person_id IS NOT NULL) AND (chat_id IS NULL)) OR ((level = 'chat'::text) AND (person_id IS NOT NULL) AND (chat_id IS NOT NULL)))),
    CONSTRAINT kalmex_model_moves_model_check CHECK ((model ~ '^[A-Za-z0-9][A-Za-z0-9._:/_-]{0,119}$'::text)),
    CONSTRAINT kalmex_model_moves_provider_check CHECK ((provider = ANY (ARRAY['anthropic'::text, 'openai'::text, 'google'::text])))
);

COMMENT ON TABLE public.kalmex_model_moves IS 'One notice per model setting the mover cleared because its provider retired the model. level business: read by the managers; person and chat: read by their person only. Written only by kalmex_private.kalmex_model_retired_move; its reader marks it seen.';

COMMENT ON COLUMN public.kalmex_model_moves.user_id IS 'The business this row belongs to (the workspace id).';

CREATE TABLE public.kalmex_model_settings (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    level text NOT NULL,
    person_id uuid,
    chat_id uuid,
    kind text NOT NULL,
    model text NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by uuid,
    CONSTRAINT kalmex_model_settings_kind_check CHECK ((kind = ANY (ARRAY['conversation'::text, 'jobs'::text, 'search'::text, 'pictures'::text, 'images'::text]))),
    CONSTRAINT kalmex_model_settings_level_check CHECK ((level = ANY (ARRAY['business'::text, 'person'::text, 'chat'::text]))),
    CONSTRAINT kalmex_model_settings_level_shape CHECK ((((level = 'business'::text) AND (person_id IS NULL) AND (chat_id IS NULL)) OR ((level = 'person'::text) AND (person_id IS NOT NULL) AND (chat_id IS NULL)) OR ((level = 'chat'::text) AND (person_id IS NOT NULL) AND (chat_id IS NOT NULL)))),
    CONSTRAINT kalmex_model_settings_model_check CHECK ((model ~ '^[A-Za-z0-9][A-Za-z0-9._:/_-]{0,119}$'::text))
);

COMMENT ON TABLE public.kalmex_model_settings IS 'The one model setting per kind of work. level business: the managers'' default; person: a person''s own default; chat: the quick pick of one chat, its author''s. Read by services/ai/selection.py resolve only (through kalmex_model_choice_inputs).';

COMMENT ON COLUMN public.kalmex_model_settings.user_id IS 'The business this row belongs to (the workspace id).';

CREATE TABLE public.kalmex_picture_transcriptions (
    user_id uuid NOT NULL,
    author_id uuid NOT NULL,
    source_key uuid NOT NULL,
    attachment_id uuid,
    label text NOT NULL,
    kind text NOT NULL,
    text text,
    claim_id uuid NOT NULL,
    claim_until timestamp with time zone NOT NULL,
    CONSTRAINT kalmex_picture_transcriptions_check CHECK (((kind = 'photo'::text) = (attachment_id IS NOT NULL))),
    CONSTRAINT kalmex_picture_transcriptions_kind_check CHECK ((kind = ANY (ARRAY['photo'::text, 'page picture'::text]))),
    CONSTRAINT kalmex_picture_transcriptions_label_check CHECK (((length(label) >= 1) AND (length(label) <= 2048))),
    CONSTRAINT kalmex_picture_transcriptions_text_check CHECK ((length(text) <= 5000))
);

CREATE TABLE public.kalmex_profile_pictures (
    user_id uuid NOT NULL,
    person_id uuid NOT NULL,
    pixels bytea NOT NULL,
    CONSTRAINT kalmex_profile_pictures_pixels_check CHECK ((octet_length(pixels) = 49152))
);

CREATE TABLE public.kalmex_request_answers (
    request_id uuid NOT NULL,
    user_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    kind text NOT NULL,
    text text NOT NULL,
    written_by text NOT NULL,
    form jsonb,
    cannot jsonb,
    notes jsonb DEFAULT '[]'::jsonb NOT NULL,
    links jsonb DEFAULT '[]'::jsonb NOT NULL,
    option text DEFAULT ''::text NOT NULL,
    cost_usd numeric(12,6),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT kalmex_request_answers_cannot_check CHECK (((cannot IS NULL) OR ((jsonb_typeof(cannot) = 'object'::text) AND (pg_column_size(cannot) <= 4096)))),
    CONSTRAINT kalmex_request_answers_cost_usd_check CHECK ((cost_usd >= (0)::numeric)),
    CONSTRAINT kalmex_request_answers_form_check CHECK (((form IS NULL) OR ((jsonb_typeof(form) = 'object'::text) AND (pg_column_size(form) <= 16384)))),
    CONSTRAINT kalmex_request_answers_kind_check CHECK ((kind = ANY (ARRAY['answer'::text, 'ask'::text, 'cannot'::text]))),
    CONSTRAINT kalmex_request_answers_links_check CHECK (((jsonb_typeof(links) = 'array'::text) AND (pg_column_size(links) <= 32768))),
    CONSTRAINT kalmex_request_answers_notes_check CHECK (((jsonb_typeof(notes) = 'array'::text) AND (pg_column_size(notes) <= 8192))),
    CONSTRAINT kalmex_request_answers_option_check CHECK ((char_length(option) <= 200)),
    CONSTRAINT kalmex_request_answers_text_check CHECK (((char_length(btrim(text)) >= 1) AND (char_length(btrim(text)) <= 200000))),
    CONSTRAINT kalmex_request_answers_written_by_check CHECK ((written_by = 'conversation'::text))
);

COMMENT ON TABLE public.kalmex_request_answers IS 'The one answer of a request. Primary key request_id: a second answer fails in the database. Insert only; written only by kalmex_request_answer.';

COMMENT ON COLUMN public.kalmex_request_answers.user_id IS 'Tenant key: the workspace id.';

CREATE TABLE public.kalmex_request_events (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    seq bigint NOT NULL,
    request_id uuid,
    type text NOT NULL,
    data jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT kalmex_request_events_data_check CHECK (((jsonb_typeof(data) = 'object'::text) AND (pg_column_size(data) <= 32768))),
    CONSTRAINT kalmex_request_events_seq_check CHECK ((seq > 0)),
    CONSTRAINT kalmex_request_events_type_check CHECK ((type = ANY (ARRAY['request.received'::text, 'request.outcome'::text, 'answer.committed'::text, 'request.state'::text, 'receipt.recorded'::text, 'output.added'::text, 'form.answered'::text, 'request.charged'::text, 'memory.hidden'::text, 'action.opened'::text, 'action.changed'::text])))
);

COMMENT ON TABLE public.kalmex_request_events IS 'The durable event log of a chat. seq orders the chat''s events with no gap; every event states the whole new state of its object. Written only by the record functions.';

COMMENT ON COLUMN public.kalmex_request_events.user_id IS 'Tenant key: the workspace id.';

CREATE TABLE public.kalmex_request_outputs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    request_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    author_id uuid NOT NULL,
    kind text NOT NULL,
    title text NOT NULL,
    result_id uuid,
    revision_of uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT kalmex_request_outputs_kind_check CHECK ((kind = ANY (ARRAY['document'::text, 'spreadsheet'::text, 'image'::text, 'video'::text, 'draft'::text]))),
    CONSTRAINT kalmex_request_outputs_title_check CHECK (((char_length(btrim(title)) >= 1) AND (char_length(btrim(title)) <= 200)))
);

COMMENT ON TABLE public.kalmex_request_outputs IS 'A document or other made thing of a request; result_id is where its content lives. Written only by kalmex_request_output_add.';

COMMENT ON COLUMN public.kalmex_request_outputs.user_id IS 'Tenant key: the workspace id.';

CREATE TABLE public.kalmex_request_reads (
    request_id uuid NOT NULL,
    user_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    part text NOT NULL,
    content jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT kalmex_request_reads_content_check CHECK ((jsonb_typeof(content) = 'object'::text)),
    CONSTRAINT kalmex_request_reads_part_check CHECK (((part = ANY (ARRAY['work'::text, 'answer'::text, 'mind'::text, 'mind_summary'::text, 'flow'::text])) OR (part ~ '^wrong:[0-9a-f-]{36}$'::text)))
);

COMMENT ON TABLE public.kalmex_request_reads IS 'What a request read, in one place: handed to its work (sealed) or behind its answer. Records point here and never copy it. Written only by the outcome and answer functions.';

COMMENT ON COLUMN public.kalmex_request_reads.user_id IS 'Tenant key: the workspace id.';

CREATE TABLE public.kalmex_result_requests (
    result_id uuid NOT NULL,
    user_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    request_id uuid NOT NULL,
    request_seq bigint NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT kalmex_result_requests_request_seq_check CHECK ((request_seq > 0))
);

COMMENT ON TABLE public.kalmex_result_requests IS 'The request link for a saved result, visible to readers of its chat.';

COMMENT ON COLUMN public.kalmex_result_requests.user_id IS 'Tenant key: the workspace id.';

CREATE VIEW public.kalmex_result_list WITH (security_invoker='true') AS
 SELECT id,
    user_id,
    conversation_id,
    job_id,
    author_id,
    shared_at,
    shared_by,
    kind,
    title,
    answer,
    ((details - 'request_id'::text) - 'request_seq'::text) AS details,
    inputs,
    model,
    provider,
    usage,
    cost_usd,
    cost_basis,
    ledger_table,
    ledger_ref,
    completed_at,
    created_at,
    ( SELECT d.title
           FROM public.kalmex_chat_directory d
          WHERE ((d.id = r.conversation_id) AND (d.user_id = r.user_id))) AS conversation_title,
    ( SELECT q.request_id
           FROM public.kalmex_result_requests q
          WHERE ((q.result_id = r.id) AND (q.user_id = r.user_id))) AS request_id,
    ( SELECT q.request_seq
           FROM public.kalmex_result_requests q
          WHERE ((q.result_id = r.id) AND (q.user_id = r.user_id))) AS request_seq
   FROM public.kalmex_chat_results r;

CREATE TABLE public.kalmex_spend_caps (
    user_id uuid NOT NULL,
    monthly_cap_usd numeric(12,2) NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by uuid,
    CONSTRAINT kalmex_spend_caps_monthly_cap_usd_check CHECK (((monthly_cap_usd > (0)::numeric) AND (monthly_cap_usd <= (100000)::numeric)))
);

COMMENT ON TABLE public.kalmex_spend_caps IS 'The monthly spending cap of a business (no row: the server default, KALMEX_MONTHLY_AI_BUDGET_USD). Members read; owners and admins change it through kalmex_set_spend_cap.';

COMMENT ON COLUMN public.kalmex_spend_caps.user_id IS 'The business this row belongs to (the workspace id).';

CREATE TABLE public.kalmex_task_entries (
    user_id uuid NOT NULL,
    task_id uuid NOT NULL,
    person_id uuid NOT NULL,
    connection_id uuid NOT NULL,
    account_id text NOT NULL,
    event_id text NOT NULL,
    link text,
    wrote jsonb NOT NULL,
    asked text,
    asked_until timestamp with time zone,
    line text,
    tries integer DEFAULT 0 NOT NULL,
    next_try timestamp with time zone DEFAULT now() NOT NULL,
    task_gone boolean DEFAULT false NOT NULL,
    changed_by uuid,
    changed_name text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT kalmex_task_entries_account_id_check CHECK (((char_length(account_id) >= 1) AND (char_length(account_id) <= 200))),
    CONSTRAINT kalmex_task_entries_asked_check CHECK ((asked = ANY (ARRAY['add'::text, 'out'::text]))),
    CONSTRAINT kalmex_task_entries_changed_name_check CHECK ((char_length(changed_name) <= 200)),
    CONSTRAINT kalmex_task_entries_event_id_check CHECK ((event_id ~ '^[a-v0-9]{5,200}$'::text)),
    CONSTRAINT kalmex_task_entries_line_check CHECK ((char_length(line) <= 200)),
    CONSTRAINT kalmex_task_entries_link_check CHECK ((char_length(link) <= 2000)),
    CONSTRAINT kalmex_task_entries_tries_check CHECK ((tries >= 0)),
    CONSTRAINT kalmex_task_entries_wrote_check CHECK ((jsonb_typeof(wrote) = 'object'::text))
);

COMMENT ON TABLE public.kalmex_task_entries IS 'The entry of a task in one person''s calendar: read by that person, written by the server only (services/task_calendar.py).';

COMMENT ON COLUMN public.kalmex_task_entries.user_id IS 'Tenant key: the workspace id.';

CREATE TABLE public.kalmex_turn_marks (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    conversation_id uuid NOT NULL,
    turn_id uuid NOT NULL,
    role text NOT NULL,
    kind text NOT NULL,
    fact_id uuid,
    forget_id uuid,
    label text NOT NULL,
    at timestamp with time zone NOT NULL,
    by uuid NOT NULL,
    CONSTRAINT kalmex_turn_marks_kind_check CHECK ((kind = ANY (ARRAY['forgotten'::text, 'erased'::text]))),
    CONSTRAINT kalmex_turn_marks_label_check CHECK ((char_length(label) <= 200)),
    CONSTRAINT kalmex_turn_marks_role_check CHECK ((role = ANY (ARRAY['source'::text, 'request'::text])))
);

CREATE TABLE public.person_preferences (
    person_id uuid NOT NULL,
    layout jsonb DEFAULT '{}'::jsonb NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    action_visits jsonb DEFAULT '{}'::jsonb NOT NULL,
    CONSTRAINT person_preferences_layout_check CHECK ((jsonb_typeof(layout) = 'object'::text))
);

COMMENT ON TABLE public.person_preferences IS 'What Kalmex keeps for one person, the same in every business, and when they last saw the Action log. Only that person reads or changes it.';

CREATE TABLE public.workspace_access_events (
    id bigint NOT NULL,
    workspace_id uuid NOT NULL,
    person_id uuid NOT NULL,
    kind text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT workspace_access_events_kind_check CHECK ((kind = ANY (ARRAY['removed'::text, 'role_changed'::text])))
);

COMMENT ON TABLE public.workspace_access_events IS 'System table (backend processes): membership and role changes, so every process closes the open sockets they affect. Row rules on, no rule: service role only.';

CREATE SEQUENCE public.workspace_access_events_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;

ALTER SEQUENCE public.workspace_access_events_id_seq OWNED BY public.workspace_access_events.id;

CREATE TABLE public.workspace_members (
    workspace_id uuid NOT NULL,
    user_id uuid NOT NULL,
    role text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    last_used_at timestamp with time zone,
    CONSTRAINT workspace_members_role_check CHECK ((role = ANY (ARRAY['owner'::text, 'admin'::text, 'member'::text])))
);

COMMENT ON TABLE public.workspace_members IS 'Who belongs to which workspace, with one role per workspace (owner, admin, member).';

CREATE TABLE public.workspace_secrets (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    name text NOT NULL,
    ciphertext text NOT NULL,
    nonce text NOT NULL,
    key_id text NOT NULL,
    lookup_hash text,
    hint text,
    status text DEFAULT 'ok'::text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by uuid,
    CONSTRAINT workspace_secrets_ciphertext_check CHECK ((char_length(ciphertext) <= 20000)),
    CONSTRAINT workspace_secrets_hint_check CHECK ((char_length(hint) <= 16)),
    CONSTRAINT workspace_secrets_key_id_check CHECK ((char_length(key_id) <= 64)),
    CONSTRAINT workspace_secrets_lookup_hash_check CHECK ((lookup_hash ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT workspace_secrets_name_check CHECK ((name ~ '^[A-Za-z][A-Za-z0-9_.:-]{0,79}$'::text)),
    CONSTRAINT workspace_secrets_nonce_check CHECK ((char_length(nonce) <= 64)),
    CONSTRAINT workspace_secrets_status_check CHECK ((status = ANY (ARRAY['ok'::text, 'needs_reentry'::text])))
);

COMMENT ON TABLE public.workspace_secrets IS 'API keys and connection tokens of a workspace, encrypted by the backend (AES-256-GCM, fresh nonce, master key id per value; the master key is in the server environment). Members see names, hints and status only; owners and admins write; the encrypted values are readable by the server only.';

COMMENT ON COLUMN public.workspace_secrets.lookup_hash IS 'Keyed hash (HMAC-SHA256 with a key derived from the master key) of values a verified callback presents, so the callback finds its workspace without decrypting anything.';

COMMENT ON COLUMN public.workspace_secrets.status IS 'needs_reentry: the value does not decrypt with the master keys the server has (wrong or lost master key). The value is kept; it decrypts again once the right master key is back, else an owner enters it again.';

CREATE TABLE public.workspace_settings (
    user_id uuid NOT NULL,
    timezone text,
    currency text,
    language text,
    country text,
    week_start text,
    business jsonb DEFAULT '{}'::jsonb NOT NULL,
    connections jsonb DEFAULT '{}'::jsonb NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_by uuid,
    address jsonb,
    week_start_manual boolean DEFAULT false,
    region_city kalmex_private.region_city_value,
    CONSTRAINT workspace_settings_business_check CHECK ((jsonb_typeof(business) = 'object'::text)),
    CONSTRAINT workspace_settings_connections_check CHECK ((jsonb_typeof(connections) = 'object'::text)),
    CONSTRAINT workspace_settings_country_check CHECK ((country ~ '^[A-Z]{2}$'::text)),
    CONSTRAINT workspace_settings_country_current CHECK ((country IS DISTINCT FROM 'PS'::text)),
    CONSTRAINT workspace_settings_currency_check CHECK ((currency ~ '^[A-Z]{3}$'::text)),
    CONSTRAINT workspace_settings_language_check CHECK ((language = ANY (ARRAY['en'::text, 'he'::text]))),
    CONSTRAINT workspace_settings_timezone_check CHECK (((timezone ~ '^[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+)*$'::text) AND (char_length(timezone) <= 64))),
    CONSTRAINT workspace_settings_week_start_check CHECK ((week_start = ANY (ARRAY['monday'::text, 'sunday'::text, 'saturday'::text, 'friday'::text])))
);

COMMENT ON TABLE public.workspace_settings IS 'One row per workspace (time zone, currency, language, business basics, report recipients, non-secret connection settings). A null column means the default of backend/services/locale_defaults.py. Members read; owners and admins write.';

COMMENT ON COLUMN public.workspace_settings.user_id IS 'The business this row belongs to (the workspace id).';

COMMENT ON COLUMN public.workspace_settings.connections IS 'Non-secret connection settings (account ids, addresses, origins). Keys and tokens live encrypted in workspace_secrets.';

COMMENT ON COLUMN public.workspace_settings.address IS 'The business''s postal address: {street, unit, city, region, postal_code, country} (text; country a two-letter code). Null: none saved. Written by backend/services/addresses.py; business.address keeps it on one line.';

CREATE TABLE public.workspaces (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name text NOT NULL,
    created_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    deleted_at timestamp with time zone,
    deleted_by uuid,
    CONSTRAINT workspaces_name_check CHECK (((char_length(btrim(name)) >= 1) AND (char_length(btrim(name)) <= 80)))
);

COMMENT ON TABLE public.workspaces IS 'One row per business. Every business row in the database carries the id of its workspace (column user_id, see the column comments).';

COMMENT ON COLUMN public.workspaces.deleted_at IS 'Set when an owner deleted the business; it is hidden from every member and restorable by an owner for 30 days, then erased by a background job.';

ALTER TABLE ONLY public.workspace_access_events ALTER COLUMN id SET DEFAULT nextval('public.workspace_access_events_id_seq'::regclass);

ALTER TABLE ONLY public.tasks
    ADD CONSTRAINT tasks_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.kalmex_jobs
    ADD CONSTRAINT kalmex_jobs_pkey PRIMARY KEY (id);

CREATE INDEX kalmex_jobs_user_time_idx ON public.kalmex_jobs USING btree (user_id, created_at DESC);

CREATE INDEX kalmex_jobs_waiting_idx ON public.kalmex_jobs USING btree (status, created_at) WHERE (status = 'waiting'::text);

ALTER TABLE ONLY public.kalmex_conversation_sources
    ADD CONSTRAINT kalmex_conversation_sources_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.kalmex_conversation_sources
    ADD CONSTRAINT kalmex_conversation_sources_user_id_conversation_id_sha256_key UNIQUE (user_id, conversation_id, sha256);

CREATE INDEX conversation_sources_scope ON public.kalmex_conversation_sources USING btree (user_id, conversation_id);

ALTER TABLE ONLY public.kalmex_chat_sessions
    ADD CONSTRAINT kalmex_chat_sessions_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.kalmex_chat_turns
    ADD CONSTRAINT kalmex_chat_turns_pkey PRIMARY KEY (id);

CREATE INDEX kalmex_chat_history ON public.kalmex_chat_turns USING btree (user_id, conversation_id, created_at);

ALTER TABLE ONLY public.kalmex_chat_directory
    ADD CONSTRAINT kalmex_chat_directory_pkey PRIMARY KEY (id);

CREATE INDEX kalmex_chat_directory_owner ON public.kalmex_chat_directory USING btree (user_id, last_message_at DESC, id);

ALTER TABLE ONLY public.kalmex_chat_blob_cleanup
    ADD CONSTRAINT kalmex_chat_blob_cleanup_pkey PRIMARY KEY (path);

ALTER TABLE ONLY public.workspaces
    ADD CONSTRAINT workspaces_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.workspace_members
    ADD CONSTRAINT workspace_members_pkey PRIMARY KEY (workspace_id, user_id);

CREATE INDEX workspace_members_person ON public.workspace_members USING btree (user_id, last_used_at DESC);

CREATE INDEX kalmex_chat_blob_cleanup_workspace_idx ON public.kalmex_chat_blob_cleanup USING btree (user_id);

CREATE INDEX kalmex_chat_sessions_workspace_idx ON public.kalmex_chat_sessions USING btree (user_id);

ALTER TABLE ONLY public.kalmex_chat_sessions
    ADD CONSTRAINT kalmex_chat_sessions_id_workspace_key UNIQUE (id, user_id);

ALTER TABLE ONLY public.kalmex_chat_turns
    ADD CONSTRAINT kalmex_chat_turns_id_workspace_key UNIQUE (id, user_id);

ALTER TABLE ONLY public.kalmex_jobs
    ADD CONSTRAINT kalmex_jobs_id_workspace_key UNIQUE (id, user_id);

ALTER TABLE ONLY public.kalmex_chat_directory
    ADD CONSTRAINT kalmex_chat_directory_id_workspace_key UNIQUE (id, user_id);

ALTER TABLE ONLY public.workspace_access_events
    ADD CONSTRAINT workspace_access_events_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.kalmex_feature_flags
    ADD CONSTRAINT kalmex_feature_flags_pkey PRIMARY KEY (key);

ALTER TABLE ONLY public.workspace_settings
    ADD CONSTRAINT workspace_settings_pkey PRIMARY KEY (user_id);

ALTER TABLE ONLY public.person_preferences
    ADD CONSTRAINT person_preferences_pkey PRIMARY KEY (person_id);

ALTER TABLE ONLY public.workspace_secrets
    ADD CONSTRAINT workspace_secrets_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.workspace_secrets
    ADD CONSTRAINT workspace_secrets_user_id_name_key UNIQUE (user_id, name);

CREATE INDEX workspace_secrets_lookup ON public.workspace_secrets USING btree (name, lookup_hash) WHERE (lookup_hash IS NOT NULL);

CREATE INDEX kalmex_chat_directory_author ON public.kalmex_chat_directory USING btree (user_id, author_id, last_message_at DESC, id);

CREATE INDEX kalmex_chat_directory_shared ON public.kalmex_chat_directory USING btree (user_id, last_message_at DESC, id) WHERE (shared_at IS NOT NULL);

CREATE INDEX kalmex_chat_turns_history_page ON public.kalmex_chat_turns USING btree (user_id, conversation_id, created_at, id);

ALTER TABLE ONLY public.kalmex_chat_results
    ADD CONSTRAINT kalmex_chat_results_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.kalmex_chat_results
    ADD CONSTRAINT kalmex_chat_results_one_per_job UNIQUE (user_id, job_id);

ALTER TABLE ONLY public.kalmex_chat_results
    ADD CONSTRAINT kalmex_chat_results_id_workspace_key UNIQUE (id, user_id);

CREATE INDEX kalmex_chat_results_author ON public.kalmex_chat_results USING btree (user_id, author_id, completed_at DESC, id);

CREATE INDEX kalmex_chat_results_thread ON public.kalmex_chat_results USING btree (user_id, conversation_id, completed_at DESC, id);

CREATE INDEX kalmex_chat_results_shared ON public.kalmex_chat_results USING btree (user_id, completed_at DESC, id) WHERE (shared_at IS NOT NULL);

CREATE INDEX kalmex_jobs_fair_waiting ON public.kalmex_jobs USING btree (user_id, essential DESC, created_at) WHERE (status = 'waiting'::text);

CREATE INDEX kalmex_jobs_lane_claims ON public.kalmex_jobs USING btree (user_id, claimed_at DESC) WHERE (claimed_at IS NOT NULL);

CREATE INDEX kalmex_jobs_working ON public.kalmex_jobs USING btree (user_id) WHERE (status = 'working'::text);

CREATE INDEX kalmex_jobs_schedule_periods ON public.kalmex_jobs USING btree (user_id, schedule_key, period) WHERE (schedule_key IS NOT NULL);

CREATE INDEX kalmex_jobs_paused ON public.kalmex_jobs USING btree (user_id) WHERE ((status = 'waiting'::text) AND (paused_at IS NOT NULL));

ALTER TABLE ONLY public.kalmex_usage_ledger
    ADD CONSTRAINT kalmex_usage_ledger_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.kalmex_usage_ledger
    ADD CONSTRAINT kalmex_usage_ledger_id_workspace UNIQUE (id, user_id);

CREATE INDEX kalmex_usage_ledger_month ON public.kalmex_usage_ledger USING btree (user_id, period, status);

CREATE INDEX kalmex_usage_ledger_open ON public.kalmex_usage_ledger USING btree (expires_at) WHERE (status = 'reserved'::text);

CREATE INDEX kalmex_usage_ledger_build ON public.kalmex_usage_ledger USING btree (user_id, build) WHERE (build <> ''::text);

CREATE INDEX kalmex_usage_ledger_time ON public.kalmex_usage_ledger USING btree (user_id, reserved_at DESC);

ALTER TABLE ONLY public.kalmex_spend_caps
    ADD CONSTRAINT kalmex_spend_caps_pkey PRIMARY KEY (user_id);

ALTER TABLE ONLY kalmex_private.rate_counts
    ADD CONSTRAINT rate_counts_pkey PRIMARY KEY (bucket, window_start);

ALTER TABLE ONLY kalmex_private.worker_heartbeats
    ADD CONSTRAINT worker_heartbeats_pkey PRIMARY KEY (worker_id);

ALTER TABLE ONLY kalmex_private.system_usage
    ADD CONSTRAINT system_usage_pkey PRIMARY KEY (id);

CREATE INDEX system_usage_period ON kalmex_private.system_usage USING btree (period, provider);

ALTER TABLE ONLY public.ai_provider_models
    ADD CONSTRAINT ai_provider_models_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.ai_provider_models
    ADD CONSTRAINT ai_provider_models_user_id_provider_model_key UNIQUE (user_id, provider, model);

CREATE INDEX ai_provider_models_list ON public.ai_provider_models USING btree (user_id, provider, status);

ALTER TABLE ONLY public.ai_request_log
    ADD CONSTRAINT ai_request_log_pkey PRIMARY KEY (id);

CREATE INDEX ai_request_log_recent ON public.ai_request_log USING btree (user_id, created_at DESC, id);

ALTER TABLE ONLY public.kalmex_connections
    ADD CONSTRAINT kalmex_connections_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.kalmex_connections
    ADD CONSTRAINT kalmex_connections_user_id_id_key UNIQUE (user_id, id);

ALTER TABLE ONLY public.kalmex_connections
    ADD CONSTRAINT kalmex_connections_user_id_label_key UNIQUE (user_id, label);

ALTER TABLE ONLY public.kalmex_connections
    ADD CONSTRAINT kalmex_connections_user_id_provider_account_id_key UNIQUE (user_id, provider, account_id);

CREATE INDEX kalmex_connections_by_provider ON public.kalmex_connections USING btree (user_id, provider);

ALTER TABLE ONLY public.kalmex_connection_attempts
    ADD CONSTRAINT kalmex_connection_attempts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.kalmex_connection_attempts
    ADD CONSTRAINT kalmex_connection_attempts_state_hash_key UNIQUE (state_hash);

CREATE INDEX kalmex_connection_attempts_by_time ON public.kalmex_connection_attempts USING btree (user_id, created_at);

ALTER TABLE ONLY kalmex_private.account_devices
    ADD CONSTRAINT account_devices_pkey PRIMARY KEY (id);

ALTER TABLE ONLY kalmex_private.account_devices
    ADD CONSTRAINT account_devices_person_id_key_hash_key UNIQUE (person_id, key_hash);

ALTER TABLE ONLY kalmex_private.account_sign_ins
    ADD CONSTRAINT account_sign_ins_pkey PRIMARY KEY (session_id);

CREATE INDEX account_sign_ins_person ON kalmex_private.account_sign_ins USING btree (person_id, seen_at DESC);

ALTER TABLE ONLY kalmex_private.account_recovery_codes
    ADD CONSTRAINT account_recovery_codes_pkey PRIMARY KEY (person_id, code_hash);

ALTER TABLE ONLY kalmex_private.account_alerts
    ADD CONSTRAINT account_alerts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY kalmex_private.account_alerts
    ADD CONSTRAINT account_alerts_code_hash_key UNIQUE (code_hash);

CREATE INDEX account_alerts_person ON kalmex_private.account_alerts USING btree (person_id, created_at DESC);

ALTER TABLE ONLY kalmex_private.sign_in_failures
    ADD CONSTRAINT sign_in_failures_pkey PRIMARY KEY (id);

CREATE INDEX sign_in_failures_recent ON kalmex_private.sign_in_failures USING btree (bucket, at);

ALTER TABLE ONLY kalmex_private.sign_in_locks
    ADD CONSTRAINT sign_in_locks_pkey PRIMARY KEY (bucket);

ALTER TABLE ONLY public.kalmex_chat_approvals
    ADD CONSTRAINT kalmex_chat_approvals_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.kalmex_chat_approvals
    ADD CONSTRAINT kalmex_chat_approvals_id_user_id_key UNIQUE (id, user_id);

CREATE INDEX kalmex_chat_approvals_by_thread ON public.kalmex_chat_approvals USING btree (user_id, conversation_id, created_at, id);

CREATE INDEX workspaces_deleted ON public.workspaces USING btree (deleted_at) WHERE (deleted_at IS NOT NULL);

CREATE INDEX sources_deleted ON public.kalmex_conversation_sources USING btree (user_id, deleted_at) WHERE (deleted_at IS NOT NULL);

ALTER TABLE ONLY public.kalmex_agent_receipts
    ADD CONSTRAINT kalmex_agent_receipts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.kalmex_agent_receipts
    ADD CONSTRAINT kalmex_agent_receipts_id_user_id_key UNIQUE (id, user_id);

ALTER TABLE ONLY public.kalmex_agent_receipts
    ADD CONSTRAINT kalmex_agent_receipts_user_id_outcome_key_key UNIQUE (user_id, outcome_key);

CREATE INDEX kalmex_agent_receipts_by_thread ON public.kalmex_agent_receipts USING btree (user_id, conversation_id, created_at, id);

CREATE INDEX kalmex_agent_receipts_by_job ON public.kalmex_agent_receipts USING btree (user_id, job_id) WHERE (job_id IS NOT NULL);

CREATE INDEX kalmex_agent_receipts_by_approval ON public.kalmex_agent_receipts USING btree (user_id, approval_id) WHERE (approval_id IS NOT NULL);

ALTER TABLE ONLY public.kalmex_agent_settings
    ADD CONSTRAINT kalmex_agent_settings_pkey PRIMARY KEY (user_id);

ALTER TABLE ONLY kalmex_private.person_had_business
    ADD CONSTRAINT person_had_business_pkey PRIMARY KEY (person_id);

ALTER TABLE ONLY public.kalmex_stated_facts
    ADD CONSTRAINT kalmex_stated_facts_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.kalmex_stated_facts
    ADD CONSTRAINT kalmex_stated_facts_id_user_id_key UNIQUE (id, user_id);

CREATE UNIQUE INDEX kalmex_stated_facts_one_active ON public.kalmex_stated_facts USING btree (user_id, scope, COALESCE(person_id, '00000000-0000-0000-0000-000000000000'::uuid), subject, COALESCE(valid_from, '-infinity'::date), COALESCE(valid_until, 'infinity'::date)) WHERE (status = 'active'::text);

CREATE INDEX kalmex_stated_facts_read ON public.kalmex_stated_facts USING btree (user_id, status, scope);

CREATE INDEX kalmex_stated_facts_turn ON public.kalmex_stated_facts USING btree (user_id, source_turn_id);

CREATE INDEX ai_request_log_job ON public.ai_request_log USING btree (user_id, job_id) WHERE (job_id IS NOT NULL);

CREATE UNIQUE INDEX kalmex_agent_receipts_one_action_started ON public.kalmex_agent_receipts USING btree (user_id, ((detail ->> 'content_hash'::text))) WHERE ((status = 'running'::text) AND (job_id IS NULL) AND (approval_id IS NULL) AND (turn_id IS NOT NULL) AND (detail ? 'content_hash'::text) AND (NOT (detail ? 'receipt'::text)) AND (detail ? 'claim'::text));

COMMENT ON INDEX public.kalmex_agent_receipts_one_action_started IS 'One automatic chat action started and not answered yet per business and action (content hash): the claim taken before the provider is asked.';

ALTER TABLE ONLY public.kalmex_requests
    ADD CONSTRAINT kalmex_requests_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.kalmex_requests
    ADD CONSTRAINT kalmex_requests_id_workspace_key UNIQUE (id, user_id);

ALTER TABLE ONLY public.kalmex_requests
    ADD CONSTRAINT kalmex_requests_id_chat_key UNIQUE (id, user_id, conversation_id);

ALTER TABLE ONLY public.kalmex_requests
    ADD CONSTRAINT kalmex_requests_seq_in_chat UNIQUE (conversation_id, seq);

ALTER TABLE ONLY public.kalmex_request_answers
    ADD CONSTRAINT kalmex_request_answers_pkey PRIMARY KEY (request_id);

ALTER TABLE ONLY public.kalmex_request_answers
    ADD CONSTRAINT kalmex_request_answers_id_workspace_key UNIQUE (request_id, user_id);

ALTER TABLE ONLY public.kalmex_request_outputs
    ADD CONSTRAINT kalmex_request_outputs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.kalmex_request_outputs
    ADD CONSTRAINT kalmex_request_outputs_id_workspace_key UNIQUE (id, user_id);

ALTER TABLE ONLY public.kalmex_request_events
    ADD CONSTRAINT kalmex_request_events_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.kalmex_request_events
    ADD CONSTRAINT kalmex_request_events_id_workspace_key UNIQUE (id, user_id);

ALTER TABLE ONLY public.kalmex_request_events
    ADD CONSTRAINT kalmex_request_events_seq_in_chat UNIQUE (conversation_id, seq);

CREATE UNIQUE INDEX kalmex_request_events_one_answer ON public.kalmex_request_events USING btree (request_id) WHERE (type = 'answer.committed'::text);

CREATE INDEX kalmex_requests_by_chat ON public.kalmex_requests USING btree (user_id, conversation_id, seq);

CREATE INDEX kalmex_request_events_by_chat ON public.kalmex_request_events USING btree (conversation_id, seq);

CREATE INDEX kalmex_request_outputs_by_request ON public.kalmex_request_outputs USING btree (user_id, request_id);

CREATE INDEX kalmex_request_outputs_by_result ON public.kalmex_request_outputs USING btree (user_id, result_id) WHERE (result_id IS NOT NULL);

CREATE INDEX kalmex_agent_receipts_by_request ON public.kalmex_agent_receipts USING btree (user_id, request_id) WHERE (request_id IS NOT NULL);

CREATE INDEX kalmex_chat_approvals_by_request ON public.kalmex_chat_approvals USING btree (user_id, request_id) WHERE (request_id IS NOT NULL);

ALTER TABLE ONLY kalmex_private.session_activity
    ADD CONSTRAINT session_activity_pkey PRIMARY KEY (session_id);

ALTER TABLE ONLY kalmex_private.password_attempts
    ADD CONSTRAINT password_attempts_pkey PRIMARY KEY (account_hash);

CREATE INDEX password_attempts_window ON kalmex_private.password_attempts USING btree (window_start);

ALTER TABLE ONLY kalmex_private.operator_audit
    ADD CONSTRAINT operator_audit_pkey PRIMARY KEY (id);

ALTER TABLE ONLY kalmex_private.front_leases
    ADD CONSTRAINT front_leases_pkey PRIMARY KEY (request_id);

ALTER TABLE ONLY kalmex_private.front_released
    ADD CONSTRAINT front_released_pkey PRIMARY KEY (request_id, holder);

ALTER TABLE ONLY kalmex_private.front_settings
    ADD CONSTRAINT front_settings_pkey PRIMARY KEY (id);

CREATE INDEX kalmex_requests_by_time ON public.kalmex_requests USING btree (user_id, created_at);

ALTER TABLE ONLY public.kalmex_business_profile
    ADD CONSTRAINT kalmex_business_profile_pkey PRIMARY KEY (user_id);

ALTER TABLE ONLY kalmex_private.job_ledger_deferrals
    ADD CONSTRAINT job_ledger_deferrals_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.kalmex_local_models
    ADD CONSTRAINT kalmex_local_models_pkey PRIMARY KEY (user_id, person_id);

CREATE INDEX kalmex_local_models_person ON public.kalmex_local_models USING btree (person_id);

ALTER TABLE ONLY public.kalmex_local_model_keys
    ADD CONSTRAINT kalmex_local_model_keys_pkey PRIMARY KEY (user_id, person_id);

CREATE INDEX kalmex_local_model_keys_person ON public.kalmex_local_model_keys USING btree (person_id);

ALTER TABLE ONLY public.kalmex_result_requests
    ADD CONSTRAINT kalmex_result_requests_pkey PRIMARY KEY (result_id);

CREATE INDEX kalmex_result_requests_by_request ON public.kalmex_result_requests USING btree (user_id, request_id);

ALTER TABLE ONLY kalmex_private.live_kinds
    ADD CONSTRAINT live_kinds_pkey PRIMARY KEY (kind);

ALTER TABLE ONLY kalmex_private.live_sources
    ADD CONSTRAINT live_sources_pkey PRIMARY KEY (source, kind);

ALTER TABLE ONLY public.kalmex_live_notes
    ADD CONSTRAINT kalmex_live_notes_pkey PRIMARY KEY (user_id, person_id, seq);

CREATE INDEX kalmex_live_notes_by_time ON public.kalmex_live_notes USING btree (created_at);

ALTER TABLE ONLY kalmex_private.live_marks
    ADD CONSTRAINT live_marks_pkey PRIMARY KEY (user_id, person_id);

ALTER TABLE ONLY kalmex_private.forgets
    ADD CONSTRAINT forgets_pkey PRIMARY KEY (id);

ALTER TABLE ONLY kalmex_private.forgets
    ADD CONSTRAINT forgets_id_user_id_key UNIQUE (id, user_id);

ALTER TABLE ONLY kalmex_private.model_hidden
    ADD CONSTRAINT model_hidden_pkey PRIMARY KEY (forget_id, reader, reader_id, rule);

CREATE INDEX model_hidden_reader ON kalmex_private.model_hidden USING btree (user_id, reader, reader_id);

ALTER TABLE ONLY kalmex_private.forget_removals
    ADD CONSTRAINT forget_removals_pkey PRIMARY KEY (request_id, forget_id);

ALTER TABLE ONLY kalmex_private.fact_trail
    ADD CONSTRAINT fact_trail_pkey PRIMARY KEY (fact_id, reader, reader_id);

CREATE INDEX fact_trail_by_reader ON kalmex_private.fact_trail USING btree (user_id, reader, reader_id);

ALTER TABLE ONLY kalmex_private.zone_names
    ADD CONSTRAINT zone_names_pkey PRIMARY KEY (name);

ALTER TABLE ONLY public.kalmex_model_settings
    ADD CONSTRAINT kalmex_model_settings_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.kalmex_model_settings
    ADD CONSTRAINT kalmex_model_settings_one UNIQUE NULLS NOT DISTINCT (user_id, level, person_id, chat_id, kind);

CREATE INDEX kalmex_model_settings_read ON public.kalmex_model_settings USING btree (user_id, kind, level);

CREATE INDEX kalmex_model_settings_chat ON public.kalmex_model_settings USING btree (chat_id) WHERE (chat_id IS NOT NULL);

CREATE INDEX kalmex_model_settings_person ON public.kalmex_model_settings USING btree (person_id) WHERE (person_id IS NOT NULL);

ALTER TABLE ONLY public.kalmex_model_moves
    ADD CONSTRAINT kalmex_model_moves_pkey PRIMARY KEY (id);

CREATE INDEX kalmex_model_moves_open ON public.kalmex_model_moves USING btree (user_id, person_id, moved_at DESC) WHERE (seen_at IS NULL);

CREATE INDEX kalmex_model_moves_chat ON public.kalmex_model_moves USING btree (chat_id) WHERE (chat_id IS NOT NULL);

ALTER TABLE ONLY public.kalmex_chat_trash
    ADD CONSTRAINT kalmex_chat_trash_pkey PRIMARY KEY (user_id, chat_id);

CREATE INDEX kalmex_chat_trash_due ON public.kalmex_chat_trash USING btree (user_id, erase_after, chat_id) WHERE (erased_at IS NULL);

ALTER TABLE ONLY public.kalmex_chat_erase_log
    ADD CONSTRAINT kalmex_chat_erase_log_pkey PRIMARY KEY (user_id, chat_id);

ALTER TABLE ONLY kalmex_private.chat_erase_files
    ADD CONSTRAINT chat_erase_files_pkey PRIMARY KEY (user_id, chat_id, path);

ALTER TABLE ONLY public.kalmex_picture_transcriptions
    ADD CONSTRAINT kalmex_picture_transcriptions_pkey PRIMARY KEY (user_id, author_id, source_key);

CREATE INDEX forgets_open ON kalmex_private.forgets USING btree (user_id) WHERE (state = ANY (ARRAY['begun'::text, 'scanned'::text]));

ALTER TABLE ONLY kalmex_private.request_event_ids
    ADD CONSTRAINT request_event_ids_pkey PRIMARY KEY (conversation_id, event_id);

ALTER TABLE ONLY kalmex_private.open_item_delivery
    ADD CONSTRAINT open_item_delivery_pkey PRIMARY KEY (person_id, user_id, item_kind, item_id);

CREATE INDEX open_item_delivery_by_request ON kalmex_private.open_item_delivery USING btree (person_id, user_id, display_request);

CREATE INDEX kalmex_session_activity_recent ON kalmex_private.session_activity USING btree (last_seen DESC);

ALTER TABLE ONLY kalmex_private.provider_prefixes
    ADD CONSTRAINT provider_prefixes_pkey PRIMARY KEY (prefix);

ALTER TABLE ONLY public.ai_provider_health
    ADD CONSTRAINT ai_provider_health_pkey PRIMARY KEY (user_id, provider);

CREATE INDEX requests_before_fact_links ON public.kalmex_requests USING btree (user_id, id) WHERE (NOT (routing @> '{"fact_links": 1}'::jsonb));

ALTER TABLE ONLY public.kalmex_customers
    ADD CONSTRAINT kalmex_customers_pkey PRIMARY KEY (id);

CREATE INDEX kalmex_customers_list ON public.kalmex_customers USING btree (user_id, name, id);

CREATE INDEX kalmex_customers_phone ON public.kalmex_customers USING btree (user_id, phone_digits) WHERE (phone_digits <> ''::text);

CREATE INDEX conversation_sources_requests ON public.kalmex_conversation_sources USING gin (request_ids);

ALTER TABLE ONLY public.kalmex_turn_marks
    ADD CONSTRAINT kalmex_turn_marks_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.kalmex_turn_marks
    ADD CONSTRAINT kalmex_turn_marks_turn_id_role_fact_id_key UNIQUE (turn_id, role, fact_id);

CREATE INDEX turn_marks_chat ON public.kalmex_turn_marks USING btree (user_id, conversation_id, turn_id);

CREATE INDEX turn_marks_fact ON public.kalmex_turn_marks USING btree (fact_id);

ALTER TABLE ONLY kalmex_private.open_item_answers
    ADD CONSTRAINT open_item_answers_pkey PRIMARY KEY (person_id, user_id, display_request, item_kind, item_id);

ALTER TABLE ONLY kalmex_private.answer_rule_keys
    ADD CONSTRAINT answer_rule_keys_pkey PRIMARY KEY (fact_id);

CREATE UNIQUE INDEX one_active_answer_rule ON kalmex_private.answer_rule_keys USING btree (user_id, scope, person_id, style, rule_kind) NULLS NOT DISTINCT WHERE ((status = 'active'::text) AND (rule_kind <> 'other'::kalmex_private.answer_kind));

ALTER TABLE ONLY public.kalmex_profile_pictures
    ADD CONSTRAINT kalmex_profile_pictures_pkey PRIMARY KEY (user_id, person_id);

ALTER TABLE ONLY kalmex_private.account_alert_marks
    ADD CONSTRAINT account_alert_marks_pkey PRIMARY KEY (person_id, mark);

ALTER TABLE ONLY kalmex_private.action_events
    ADD CONSTRAINT action_events_pkey PRIMARY KEY (id);

CREATE INDEX action_events_by_workspace ON kalmex_private.action_events USING btree (user_id, happened DESC);

ALTER TABLE ONLY kalmex_private.account_address_changes
    ADD CONSTRAINT account_address_changes_pkey PRIMARY KEY (id);

CREATE INDEX account_address_changes_person ON kalmex_private.account_address_changes USING btree (person_id, changed_at);

ALTER TABLE ONLY kalmex_private.account_mails
    ADD CONSTRAINT account_mails_pkey PRIMARY KEY (id);

CREATE INDEX account_mails_due ON kalmex_private.account_mails USING btree (next_at);

CREATE INDEX account_mails_person ON kalmex_private.account_mails USING btree (person_id);

CREATE INDEX account_mails_alert ON kalmex_private.account_mails USING btree (alert_id);

ALTER TABLE ONLY kalmex_private.sign_up_rule
    ADD CONSTRAINT sign_up_rule_pkey PRIMARY KEY (only_first);

CREATE INDEX action_events_by_fact ON kalmex_private.action_events USING btree (fact_id) WHERE (fact_id IS NOT NULL);

ALTER TABLE ONLY public.kalmex_request_reads
    ADD CONSTRAINT kalmex_request_reads_pkey PRIMARY KEY (request_id, part);

CREATE INDEX kalmex_request_reads_by_chat ON public.kalmex_request_reads USING btree (user_id, conversation_id);

CREATE INDEX kalmex_expired_sources ON public.kalmex_conversation_sources USING btree (deleted_at, user_id) WHERE (deleted_at IS NOT NULL);

ALTER TABLE ONLY public.kalmex_mail_drafts
    ADD CONSTRAINT kalmex_mail_drafts_pkey PRIMARY KEY (id);

CREATE INDEX mail_drafts_by_person ON public.kalmex_mail_drafts USING btree (user_id, author_id, used_at DESC);

CREATE INDEX mail_drafts_by_chat ON public.kalmex_mail_drafts USING btree (conversation_id, user_id);

ALTER TABLE ONLY public.kalmex_mind_jobs
    ADD CONSTRAINT kalmex_mind_jobs_pkey PRIMARY KEY (id);

CREATE INDEX kalmex_mind_jobs_by_chat ON public.kalmex_mind_jobs USING btree (user_id, conversation_id, created_at DESC);

CREATE INDEX mind_running ON public.kalmex_mind_jobs USING btree (lease_until) WHERE (state = 'running'::text);

ALTER TABLE ONLY kalmex_private.word_places
    ADD CONSTRAINT word_places_pkey PRIMARY KEY (schema_name, table_name);

ALTER TABLE ONLY kalmex_private.word_removals
    ADD CONSTRAINT word_removals_pkey PRIMARY KEY (transaction_id);

ALTER TABLE ONLY kalmex_private.mind_job_keys
    ADD CONSTRAINT mind_job_keys_pkey PRIMARY KEY (job_id);

ALTER TABLE ONLY public.kalmex_deck_reads
    ADD CONSTRAINT kalmex_deck_reads_pkey PRIMARY KEY (connection_id, service);

CREATE INDEX deck_reads_by_business ON public.kalmex_deck_reads USING btree (user_id, connection_id);

ALTER TABLE ONLY public.kalmex_deck_later
    ADD CONSTRAINT kalmex_deck_later_pkey PRIMARY KEY (person_id, connection_id, thread);

CREATE INDEX deck_later_by_account ON public.kalmex_deck_later USING btree (user_id, connection_id);

ALTER TABLE ONLY public.kalmex_task_entries
    ADD CONSTRAINT kalmex_task_entries_pkey PRIMARY KEY (user_id, task_id, person_id);

CREATE INDEX task_entries_by_person ON public.kalmex_task_entries USING btree (user_id, person_id, created_at);

CREATE INDEX task_entries_by_try ON public.kalmex_task_entries USING btree (next_try);

CREATE INDEX kalmex_requests_open ON public.kalmex_requests USING btree (user_id, state) WHERE (state = 'received'::text);

CREATE TRIGGER ai_request_log_job_of_its_business BEFORE INSERT OR UPDATE OF job_id ON public.ai_request_log FOR EACH ROW EXECUTE FUNCTION kalmex_private.ai_request_log_job_of_its_business();

CREATE TRIGGER answer_rule_window BEFORE INSERT OR UPDATE OF status ON public.kalmex_stated_facts FOR EACH ROW EXECUTE FUNCTION kalmex_private.answer_rule_window();

CREATE TRIGGER connection_ends_with_a_deleted_person AFTER UPDATE OF created_by ON public.kalmex_connections FOR EACH ROW WHEN (((old.created_by IS NOT NULL) AND (new.created_by IS NULL))) EXECUTE FUNCTION kalmex_private.account_ends_with_a_deleted_person();

CREATE TRIGGER deck_words_end_with_access AFTER UPDATE OF status, services, scopes ON public.kalmex_connections FOR EACH ROW WHEN ((((new.status = 'needs_reconnect'::text) AND (old.status IS DISTINCT FROM new.status)) OR (NOT (new.services @> old.services)) OR (NOT (new.scopes @> old.scopes)))) EXECUTE FUNCTION kalmex_private.deck_words_end_with_access();

CREATE TRIGGER erase_turn_marks AFTER UPDATE OF erased_at ON public.kalmex_chat_trash FOR EACH ROW WHEN (((old.erased_at IS NULL) AND (new.erased_at IS NOT NULL))) EXECUTE FUNCTION kalmex_private.erase_turn_marks();

CREATE TRIGGER fact_action_event AFTER INSERT OR DELETE OR UPDATE OF status ON public.kalmex_stated_facts FOR EACH ROW EXECUTE FUNCTION kalmex_private.fact_action_event();

CREATE TRIGGER facts_leave_with_their_words AFTER DELETE ON public.kalmex_stated_facts REFERENCING OLD TABLE AS gone FOR EACH STATEMENT EXECUTE FUNCTION kalmex_private.facts_leave_with_their_words();

CREATE TRIGGER forgotten_answer_reads AFTER UPDATE OF notes ON public.kalmex_request_answers FOR EACH ROW WHEN ((new.notes = '[{"forgotten": true}]'::jsonb)) EXECUTE FUNCTION kalmex_private.forgotten_answer_reads();

CREATE TRIGGER hide_corrected_inputs AFTER UPDATE OF status ON public.kalmex_stated_facts FOR EACH ROW WHEN (((old.status = 'active'::text) AND (new.status = 'replaced'::text))) EXECUTE FUNCTION kalmex_private.hide_corrected_inputs();

CREATE TRIGGER index_answer_rule AFTER INSERT OR UPDATE OF rule_kind, status, user_id, scope, person_id, subject ON public.kalmex_stated_facts FOR EACH ROW EXECUTE FUNCTION kalmex_private.index_answer_rule();

CREATE TRIGGER kalmex_agent_action_starts_in_its_turn BEFORE INSERT OR UPDATE OF status, detail ON public.kalmex_agent_receipts FOR EACH ROW WHEN (((new.status = 'running'::text) AND (new.job_id IS NULL) AND (new.approval_id IS NULL))) EXECUTE FUNCTION kalmex_private.agent_action_starts_in_its_turn();

CREATE TRIGGER kalmex_agent_settings_stamp BEFORE INSERT OR UPDATE ON public.kalmex_agent_settings FOR EACH ROW EXECUTE FUNCTION kalmex_private.agent_settings_stamp();

CREATE TRIGGER kalmex_chat_directory_keep_author BEFORE UPDATE OF author_id ON public.kalmex_chat_directory FOR EACH ROW EXECUTE FUNCTION kalmex_private.keep_chat_author();

CREATE TRIGGER kalmex_chat_directory_session AFTER INSERT ON public.kalmex_chat_sessions FOR EACH ROW EXECUTE FUNCTION public.kalmex_chat_directory_from_session();

CREATE TRIGGER kalmex_chat_directory_turn AFTER INSERT ON public.kalmex_chat_turns FOR EACH ROW EXECUTE FUNCTION public.kalmex_chat_directory_from_turn();

CREATE TRIGGER kalmex_chat_request_no_resurrection BEFORE INSERT ON public.kalmex_requests FOR EACH ROW EXECUTE FUNCTION kalmex_private.reject_erased_chat_insert();

CREATE TRIGGER kalmex_chat_results_keep BEFORE UPDATE ON public.kalmex_chat_results FOR EACH ROW WHEN ((NOT kalmex_private.removing_words())) EXECUTE FUNCTION kalmex_private.keep_result_author();

CREATE TRIGGER kalmex_chat_sessions_keep_author BEFORE UPDATE OF author_id ON public.kalmex_chat_sessions FOR EACH ROW EXECUTE FUNCTION kalmex_private.keep_chat_author();

CREATE TRIGGER kalmex_chat_turn_closes_its_actions AFTER UPDATE OF status ON public.kalmex_chat_turns FOR EACH ROW WHEN (((old.status = 'working'::text) AND (new.status IS DISTINCT FROM 'working'::text))) EXECUTE FUNCTION kalmex_private.agent_actions_close_with_their_turn();

CREATE TRIGGER kalmex_chat_turn_no_resurrection BEFORE INSERT ON public.kalmex_chat_turns FOR EACH ROW EXECUTE FUNCTION kalmex_private.reject_erased_chat_insert();

CREATE TRIGGER kalmex_chat_turns_keep_author BEFORE UPDATE OF author_id ON public.kalmex_chat_turns FOR EACH ROW EXECUTE FUNCTION kalmex_private.keep_chat_author();

CREATE TRIGGER kalmex_conversation_sources_no_resurrection BEFORE INSERT ON public.kalmex_conversation_sources FOR EACH ROW EXECUTE FUNCTION kalmex_private.reject_erased_chat_insert();

CREATE TRIGGER kalmex_customers_keep BEFORE INSERT OR UPDATE ON public.kalmex_customers FOR EACH ROW EXECUTE FUNCTION kalmex_private.customers_keep();

CREATE TRIGGER kalmex_jobs_author_stamp BEFORE INSERT OR DELETE OR UPDATE ON public.kalmex_jobs FOR EACH ROW EXECUTE FUNCTION kalmex_private.job_author_stamp();

CREATE TRIGGER kalmex_jobs_save_chat_result AFTER INSERT OR UPDATE OF status ON public.kalmex_jobs FOR EACH ROW EXECUTE FUNCTION kalmex_private.save_chat_result();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.ai_provider_health FOR EACH ROW WHEN ((old.user_id IS DISTINCT FROM new.user_id)) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.ai_provider_models FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.ai_request_log FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_agent_receipts FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_agent_settings FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_business_profile FOR EACH ROW WHEN ((old.user_id IS DISTINCT FROM new.user_id)) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_chat_approvals FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_chat_blob_cleanup FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_chat_directory FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_chat_erase_log FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_chat_results FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_chat_sessions FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_chat_trash FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_chat_turns FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_connection_attempts FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_connections FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_conversation_sources FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_customers FOR EACH ROW WHEN ((old.user_id IS DISTINCT FROM new.user_id)) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_deck_later FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_deck_reads FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_jobs FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_live_notes FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_local_model_keys FOR EACH ROW WHEN ((old.user_id IS DISTINCT FROM new.user_id)) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_local_models FOR EACH ROW WHEN ((old.user_id IS DISTINCT FROM new.user_id)) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_mail_drafts FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_mind_jobs FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_model_moves FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_model_settings FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_picture_transcriptions FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_profile_pictures FOR EACH ROW WHEN ((old.user_id IS DISTINCT FROM new.user_id)) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_request_answers FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_request_events FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_request_outputs FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_request_reads FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_requests FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_result_requests FOR EACH ROW WHEN ((old.user_id IS DISTINCT FROM new.user_id)) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_spend_caps FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_stated_facts FOR EACH ROW WHEN ((old.user_id IS DISTINCT FROM new.user_id)) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_task_entries FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_turn_marks FOR EACH ROW WHEN ((old.user_id IS DISTINCT FROM new.user_id)) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.kalmex_usage_ledger FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.tasks FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.workspace_secrets FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_keep_tenant_key BEFORE UPDATE ON public.workspace_settings FOR EACH ROW WHEN (((old.user_id IS NOT NULL) AND (new.user_id IS DISTINCT FROM old.user_id))) EXECUTE FUNCTION kalmex_private.keep_tenant_key();

CREATE TRIGGER kalmex_ledger_provider_of_model BEFORE INSERT ON public.kalmex_usage_ledger FOR EACH ROW EXECUTE FUNCTION kalmex_private.ledger_provider_of_model();

CREATE CONSTRAINT TRIGGER kalmex_live_note AFTER INSERT OR DELETE ON public.ai_provider_health DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION kalmex_private.live_registry_note_trigger();

CREATE CONSTRAINT TRIGGER kalmex_live_note AFTER INSERT OR UPDATE ON public.kalmex_agent_settings DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION kalmex_private.live_registry_note_trigger();

CREATE CONSTRAINT TRIGGER kalmex_live_note AFTER INSERT OR DELETE ON public.kalmex_chat_directory DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION kalmex_private.live_registry_note_trigger();

CREATE CONSTRAINT TRIGGER kalmex_live_note AFTER INSERT OR DELETE ON public.kalmex_chat_trash DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION kalmex_private.live_registry_note_trigger();

CREATE CONSTRAINT TRIGGER kalmex_live_note AFTER UPDATE ON public.kalmex_deck_reads DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (((((old.state IS DISTINCT FROM new.state) OR (old.rows IS DISTINCT FROM new.rows)) OR (old.unread IS DISTINCT FROM new.unread)) OR (old.more IS DISTINCT FROM new.more))) EXECUTE FUNCTION kalmex_private.live_registry_note_trigger();

CREATE CONSTRAINT TRIGGER kalmex_live_note AFTER INSERT OR DELETE OR UPDATE ON public.kalmex_local_models DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION kalmex_private.live_registry_note_trigger();

CREATE CONSTRAINT TRIGGER kalmex_live_note AFTER INSERT ON public.kalmex_mind_jobs DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION kalmex_private.live_registry_note_trigger();

CREATE CONSTRAINT TRIGGER kalmex_live_note AFTER INSERT ON public.kalmex_request_events DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION kalmex_private.live_registry_note_trigger();

CREATE CONSTRAINT TRIGGER kalmex_live_note AFTER INSERT OR UPDATE OF monthly_cap_usd ON public.kalmex_spend_caps DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION kalmex_private.live_registry_note_trigger();

CREATE CONSTRAINT TRIGGER kalmex_live_note AFTER INSERT OR DELETE OR UPDATE OF role ON public.workspace_members DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION kalmex_private.live_registry_note_trigger();

CREATE CONSTRAINT TRIGGER kalmex_live_note AFTER INSERT OR UPDATE ON public.workspace_secrets DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN ((new.name !~~ 'conn:%'::text)) EXECUTE FUNCTION kalmex_private.live_registry_note_trigger();

CREATE CONSTRAINT TRIGGER kalmex_live_note_change AFTER UPDATE ON public.ai_provider_health DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN ((old.state IS DISTINCT FROM new.state)) EXECUTE FUNCTION kalmex_private.live_registry_note_trigger();

CREATE CONSTRAINT TRIGGER kalmex_live_note_change AFTER UPDATE ON public.kalmex_chat_directory DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN ((((to_jsonb(old.*) - ARRAY['last_message_at'::text, 'updated_at'::text, 'title'::text, 'title_source_turn_id'::text]) IS DISTINCT FROM (to_jsonb(new.*) - ARRAY['last_message_at'::text, 'updated_at'::text, 'title'::text, 'title_source_turn_id'::text])) OR ((old.title IS DISTINCT FROM new.title) AND ((new.title_source_turn_id IS NULL) OR (NOT (new.title_source_turn_id IS DISTINCT FROM old.title_source_turn_id)))))) EXECUTE FUNCTION kalmex_private.live_registry_note_trigger();

CREATE CONSTRAINT TRIGGER kalmex_live_note_change AFTER UPDATE ON public.kalmex_mind_jobs DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (((((((old.state IS DISTINCT FROM new.state) OR (old.title IS DISTINCT FROM new.title)) OR (old.waiting IS DISTINCT FROM new.waiting)) OR (old.result IS DISTINCT FROM new.result)) OR (old.limit_usd IS DISTINCT FROM new.limit_usd)) OR (old.revision IS DISTINCT FROM new.revision))) EXECUTE FUNCTION kalmex_private.live_registry_note_trigger();

CREATE CONSTRAINT TRIGGER kalmex_live_note_gone AFTER DELETE ON public.workspace_secrets DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN ((old.name !~~ 'conn:%'::text)) EXECUTE FUNCTION kalmex_private.live_registry_note_trigger();

CREATE TRIGGER kalmex_live_touch AFTER INSERT OR DELETE ON public.ai_provider_health FOR EACH ROW EXECUTE FUNCTION kalmex_private.live_touch();

CREATE TRIGGER kalmex_live_touch AFTER INSERT OR UPDATE ON public.kalmex_agent_settings FOR EACH ROW EXECUTE FUNCTION kalmex_private.live_touch();

CREATE TRIGGER kalmex_live_touch AFTER INSERT OR DELETE ON public.kalmex_chat_directory FOR EACH ROW EXECUTE FUNCTION kalmex_private.live_touch();

CREATE TRIGGER kalmex_live_touch AFTER INSERT OR DELETE ON public.kalmex_chat_trash FOR EACH ROW EXECUTE FUNCTION kalmex_private.live_touch();

CREATE TRIGGER kalmex_live_touch AFTER UPDATE ON public.kalmex_deck_reads FOR EACH ROW WHEN (((((old.state IS DISTINCT FROM new.state) OR (old.rows IS DISTINCT FROM new.rows)) OR (old.unread IS DISTINCT FROM new.unread)) OR (old.more IS DISTINCT FROM new.more))) EXECUTE FUNCTION kalmex_private.live_touch();

CREATE TRIGGER kalmex_live_touch AFTER INSERT OR DELETE OR UPDATE ON public.kalmex_local_models FOR EACH ROW EXECUTE FUNCTION kalmex_private.live_touch();

CREATE TRIGGER kalmex_live_touch AFTER INSERT ON public.kalmex_mind_jobs FOR EACH ROW EXECUTE FUNCTION kalmex_private.live_touch();

CREATE TRIGGER kalmex_live_touch AFTER INSERT ON public.kalmex_request_events FOR EACH ROW EXECUTE FUNCTION kalmex_private.live_touch();

CREATE TRIGGER kalmex_live_touch AFTER INSERT OR UPDATE OF monthly_cap_usd ON public.kalmex_spend_caps FOR EACH ROW EXECUTE FUNCTION kalmex_private.live_touch();

CREATE TRIGGER kalmex_live_touch AFTER INSERT OR DELETE OR UPDATE OF role ON public.workspace_members FOR EACH ROW EXECUTE FUNCTION kalmex_private.live_touch();

CREATE TRIGGER kalmex_live_touch AFTER INSERT OR UPDATE ON public.workspace_secrets FOR EACH ROW WHEN ((new.name !~~ 'conn:%'::text)) EXECUTE FUNCTION kalmex_private.live_touch();

CREATE TRIGGER kalmex_live_touch_change AFTER UPDATE ON public.ai_provider_health FOR EACH ROW WHEN ((old.state IS DISTINCT FROM new.state)) EXECUTE FUNCTION kalmex_private.live_touch();

CREATE TRIGGER kalmex_live_touch_change AFTER UPDATE ON public.kalmex_chat_directory FOR EACH ROW WHEN ((((to_jsonb(old.*) - ARRAY['last_message_at'::text, 'updated_at'::text, 'title'::text, 'title_source_turn_id'::text]) IS DISTINCT FROM (to_jsonb(new.*) - ARRAY['last_message_at'::text, 'updated_at'::text, 'title'::text, 'title_source_turn_id'::text])) OR ((old.title IS DISTINCT FROM new.title) AND ((new.title_source_turn_id IS NULL) OR (NOT (new.title_source_turn_id IS DISTINCT FROM old.title_source_turn_id)))))) EXECUTE FUNCTION kalmex_private.live_touch();

CREATE TRIGGER kalmex_live_touch_change AFTER UPDATE ON public.kalmex_mind_jobs FOR EACH ROW WHEN (((((((old.state IS DISTINCT FROM new.state) OR (old.title IS DISTINCT FROM new.title)) OR (old.waiting IS DISTINCT FROM new.waiting)) OR (old.result IS DISTINCT FROM new.result)) OR (old.limit_usd IS DISTINCT FROM new.limit_usd)) OR (old.revision IS DISTINCT FROM new.revision))) EXECUTE FUNCTION kalmex_private.live_touch();

CREATE TRIGGER kalmex_live_touch_gone AFTER DELETE ON public.workspace_secrets FOR EACH ROW WHEN ((old.name !~~ 'conn:%'::text)) EXECUTE FUNCTION kalmex_private.live_touch();

CREATE TRIGGER kalmex_model_settings_stamp BEFORE INSERT OR UPDATE ON public.kalmex_model_settings FOR EACH ROW EXECUTE FUNCTION kalmex_private.model_settings_stamp();

CREATE TRIGGER kalmex_request_answers_insert_only BEFORE DELETE OR UPDATE ON public.kalmex_request_answers FOR EACH ROW WHEN ((NOT kalmex_private.removing_words())) EXECUTE FUNCTION kalmex_private.record_insert_only();

CREATE TRIGGER kalmex_request_answers_one_question_round BEFORE INSERT ON public.kalmex_request_answers FOR EACH ROW WHEN ((NOT (new.notes @> '[{"new_request": true}]'::jsonb))) EXECUTE FUNCTION kalmex_private.request_one_question_round();

CREATE TRIGGER kalmex_request_events_insert_only BEFORE DELETE OR UPDATE ON public.kalmex_request_events FOR EACH ROW WHEN ((NOT kalmex_private.removing_words())) EXECUTE FUNCTION kalmex_private.record_insert_only();

CREATE TRIGGER kalmex_request_events_seq BEFORE INSERT ON public.kalmex_request_events FOR EACH ROW EXECUTE FUNCTION kalmex_private.event_seq_rule();

CREATE TRIGGER kalmex_request_outputs_insert_only BEFORE DELETE OR UPDATE ON public.kalmex_request_outputs FOR EACH ROW WHEN ((NOT kalmex_private.removing_words())) EXECUTE FUNCTION kalmex_private.record_insert_only();

CREATE TRIGGER kalmex_request_reads_never_change BEFORE UPDATE ON public.kalmex_request_reads FOR EACH ROW WHEN ((NOT kalmex_private.removing_words())) EXECUTE FUNCTION kalmex_private.request_reads_never_change();

CREATE TRIGGER kalmex_requests_holder_writes BEFORE UPDATE ON public.kalmex_requests FOR EACH ROW WHEN (((old.state = 'received'::text) AND ((new.outcome IS DISTINCT FROM old.outcome) OR ((new.state = 'received'::text) AND ((new.live_text IS DISTINCT FROM old.live_text) OR (new.live_part IS DISTINCT FROM old.live_part)))) AND (NOT kalmex_private.removing_words()))) EXECUTE FUNCTION kalmex_private.request_holder_writes();

CREATE TRIGGER kalmex_requests_keep_rules BEFORE INSERT OR UPDATE ON public.kalmex_requests FOR EACH ROW WHEN ((NOT kalmex_private.removing_words())) EXECUTE FUNCTION kalmex_private.request_keep_rules();

CREATE TRIGGER kalmex_usage_admission_frozen BEFORE UPDATE ON public.kalmex_usage_ledger FOR EACH ROW EXECUTE FUNCTION kalmex_private.freeze_kalmex_usage_admission_v2();

CREATE TRIGGER keep_draft_attempt BEFORE UPDATE ON public.kalmex_agent_receipts FOR EACH ROW WHEN (((old.kind = 'draft'::text) AND (old.detail ? 'attempt'::text) AND (new.detail ? 'attempt'::text) AND (NOT kalmex_private.removing_words()))) EXECUTE FUNCTION kalmex_private.keep_draft_attempt();

CREATE TRIGGER keep_recoverable_blob BEFORE INSERT ON public.kalmex_chat_blob_cleanup FOR EACH ROW EXECUTE FUNCTION kalmex_private.keep_recoverable_blob();

CREATE TRIGGER link_forget_question BEFORE INSERT ON public.kalmex_request_answers FOR EACH ROW WHEN ((new.notes @? '$[*]."forget_confirm"'::jsonpath)) EXECUTE FUNCTION kalmex_private.link_forget_question();

CREATE TRIGGER link_request_sources BEFORE UPDATE OF routing ON public.kalmex_requests FOR EACH ROW WHEN ((new.routing ? 'model_sources'::text)) EXECUTE FUNCTION kalmex_private.link_request_sources();

CREATE TRIGGER mind_card_replaced AFTER INSERT ON public.kalmex_chat_approvals FOR EACH ROW WHEN (((new.kind = 'mind.act'::text) AND (new.payload ? 'replaces'::text))) EXECUTE FUNCTION kalmex_private.mind_card_replaced();

CREATE TRIGGER mind_charge AFTER INSERT OR UPDATE OF status, cost_usd ON public.kalmex_usage_ledger FOR EACH ROW WHEN (((new.build ~~ 'mind:%'::text) AND (new.build ~ '^mind:[0-9a-f-]{36}$'::text))) EXECUTE FUNCTION kalmex_private.mind_charge();

CREATE TRIGGER mind_job_key_goes AFTER UPDATE OF state ON public.kalmex_mind_jobs FOR EACH ROW WHEN ((new.state <> 'running'::text)) EXECUTE FUNCTION kalmex_private.mind_job_key_goes();

CREATE TRIGGER output_action AFTER INSERT ON public.kalmex_request_outputs FOR EACH ROW EXECUTE FUNCTION kalmex_private.result_action_event('output');

CREATE TRIGGER profile_before_write BEFORE INSERT OR UPDATE ON public.kalmex_business_profile FOR EACH ROW EXECUTE FUNCTION kalmex_private.profile_before_write();

CREATE TRIGGER protect_deleted_document BEFORE UPDATE ON public.kalmex_conversation_sources FOR EACH ROW EXECUTE FUNCTION kalmex_private.protect_deleted_item();

CREATE TRIGGER refused_action_event AFTER INSERT ON public.kalmex_request_answers FOR EACH ROW EXECUTE FUNCTION kalmex_private.refused_action_event();

CREATE TRIGGER retain_deleted_document BEFORE DELETE ON public.kalmex_conversation_sources FOR EACH ROW EXECUTE FUNCTION kalmex_private.retain_deleted_item();

CREATE TRIGGER task_entries_due AFTER UPDATE OF title, due_date, due_time, status ON public.tasks FOR EACH ROW WHEN (((((old.title IS DISTINCT FROM new.title) OR (old.due_date IS DISTINCT FROM new.due_date)) OR (old.due_time IS DISTINCT FROM new.due_time)) OR (old.status IS DISTINCT FROM new.status))) EXECUTE FUNCTION kalmex_private.task_entries_due();

CREATE TRIGGER task_entries_due_gone AFTER DELETE ON public.tasks FOR EACH ROW EXECUTE FUNCTION kalmex_private.task_entries_due();

CREATE TRIGGER task_entry_mark BEFORE INSERT OR UPDATE OF calendar_event_id ON public.tasks FOR EACH ROW EXECUTE FUNCTION kalmex_private.task_entry_mark_is_the_servers();

CREATE TRIGGER task_keeps_its_id BEFORE UPDATE OF id ON public.tasks FOR EACH ROW WHEN ((new.id IS DISTINCT FROM old.id)) EXECUTE FUNCTION kalmex_private.task_keeps_its_id();

CREATE TRIGGER trash_stops_mind_jobs AFTER INSERT ON public.kalmex_chat_trash FOR EACH ROW EXECUTE FUNCTION kalmex_private.trash_stops_mind_jobs();

CREATE CONSTRAINT TRIGGER workspace_keeps_an_owner AFTER DELETE OR UPDATE OF role ON public.workspace_members DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN ((old.role = 'owner'::text)) EXECUTE FUNCTION kalmex_private.keep_an_owner();

CREATE TRIGGER workspace_member_accounts_end AFTER DELETE ON public.workspace_members FOR EACH ROW EXECUTE FUNCTION kalmex_private.accounts_end_with_their_person();

CREATE TRIGGER workspace_member_had_business AFTER INSERT ON public.workspace_members FOR EACH ROW EXECUTE FUNCTION kalmex_private.note_person_had_business();

CREATE TRIGGER workspace_members_announce_access_change AFTER DELETE OR UPDATE OF role ON public.workspace_members FOR EACH ROW EXECUTE FUNCTION kalmex_private.announce_access_change();

CREATE TRIGGER workspace_name_unique BEFORE INSERT OR UPDATE OF name, deleted_at ON public.workspaces FOR EACH ROW EXECUTE FUNCTION kalmex_private.workspace_name_unique();

ALTER TABLE ONLY public.workspaces
    ADD CONSTRAINT workspaces_created_by_fkey FOREIGN KEY (created_by) REFERENCES auth.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.workspace_members
    ADD CONSTRAINT workspace_members_workspace_id_fkey FOREIGN KEY (workspace_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.workspace_members
    ADD CONSTRAINT workspace_members_user_id_fkey FOREIGN KEY (user_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_chat_blob_cleanup
    ADD CONSTRAINT kalmex_chat_blob_cleanup_workspace_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_chat_directory
    ADD CONSTRAINT kalmex_chat_directory_workspace_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_chat_sessions
    ADD CONSTRAINT kalmex_chat_sessions_workspace_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_chat_turns
    ADD CONSTRAINT kalmex_chat_turns_workspace_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_conversation_sources
    ADD CONSTRAINT kalmex_conversation_sources_workspace_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_jobs
    ADD CONSTRAINT kalmex_jobs_workspace_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.tasks
    ADD CONSTRAINT tasks_workspace_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_chat_turns
    ADD CONSTRAINT kalmex_chat_turns_session_same_workspace FOREIGN KEY (conversation_id, user_id) REFERENCES public.kalmex_chat_sessions(id, user_id);

ALTER TABLE ONLY public.workspace_settings
    ADD CONSTRAINT workspace_settings_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.workspace_settings
    ADD CONSTRAINT workspace_settings_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES auth.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.person_preferences
    ADD CONSTRAINT person_preferences_person_id_fkey FOREIGN KEY (person_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.workspace_secrets
    ADD CONSTRAINT workspace_secrets_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.workspace_secrets
    ADD CONSTRAINT workspace_secrets_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES auth.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.kalmex_chat_sessions
    ADD CONSTRAINT kalmex_chat_sessions_author_id_fkey FOREIGN KEY (author_id) REFERENCES auth.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.kalmex_chat_directory
    ADD CONSTRAINT kalmex_chat_directory_author_id_fkey FOREIGN KEY (author_id) REFERENCES auth.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.kalmex_chat_directory
    ADD CONSTRAINT kalmex_chat_directory_shared_by_fkey FOREIGN KEY (shared_by) REFERENCES auth.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.kalmex_chat_turns
    ADD CONSTRAINT kalmex_chat_turns_author_id_fkey FOREIGN KEY (author_id) REFERENCES auth.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.kalmex_chat_results
    ADD CONSTRAINT kalmex_chat_results_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_chat_results
    ADD CONSTRAINT kalmex_chat_results_author_id_fkey FOREIGN KEY (author_id) REFERENCES auth.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.kalmex_chat_results
    ADD CONSTRAINT kalmex_chat_results_shared_by_fkey FOREIGN KEY (shared_by) REFERENCES auth.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.kalmex_chat_results
    ADD CONSTRAINT kalmex_chat_results_session_same_workspace FOREIGN KEY (conversation_id, user_id) REFERENCES public.kalmex_chat_sessions(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_chat_results
    ADD CONSTRAINT kalmex_chat_results_job_same_workspace FOREIGN KEY (job_id, user_id) REFERENCES public.kalmex_jobs(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_usage_ledger
    ADD CONSTRAINT kalmex_usage_ledger_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_spend_caps
    ADD CONSTRAINT kalmex_spend_caps_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_spend_caps
    ADD CONSTRAINT kalmex_spend_caps_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES auth.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.ai_provider_models
    ADD CONSTRAINT ai_provider_models_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.ai_request_log
    ADD CONSTRAINT ai_request_log_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.ai_request_log
    ADD CONSTRAINT ai_request_log_person_id_fkey FOREIGN KEY (person_id) REFERENCES auth.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.kalmex_connections
    ADD CONSTRAINT kalmex_connections_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_connections
    ADD CONSTRAINT kalmex_connections_created_by_fkey FOREIGN KEY (created_by) REFERENCES auth.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.kalmex_connection_attempts
    ADD CONSTRAINT kalmex_connection_attempts_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_connection_attempts
    ADD CONSTRAINT kalmex_connection_attempts_person_id_fkey FOREIGN KEY (person_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_connection_attempts
    ADD CONSTRAINT kalmex_connection_attempts_user_id_connection_id_fkey FOREIGN KEY (user_id, connection_id) REFERENCES public.kalmex_connections(user_id, id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.account_devices
    ADD CONSTRAINT account_devices_person_id_fkey FOREIGN KEY (person_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.account_sign_ins
    ADD CONSTRAINT account_sign_ins_person_id_fkey FOREIGN KEY (person_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.account_sign_ins
    ADD CONSTRAINT account_sign_ins_device_id_fkey FOREIGN KEY (device_id) REFERENCES kalmex_private.account_devices(id) ON DELETE SET NULL;

ALTER TABLE ONLY kalmex_private.account_recovery_codes
    ADD CONSTRAINT account_recovery_codes_person_id_fkey FOREIGN KEY (person_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.account_alerts
    ADD CONSTRAINT account_alerts_person_id_fkey FOREIGN KEY (person_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_chat_approvals
    ADD CONSTRAINT kalmex_chat_approvals_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_chat_approvals
    ADD CONSTRAINT kalmex_chat_approvals_session_same_workspace FOREIGN KEY (conversation_id, user_id) REFERENCES public.kalmex_chat_sessions(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_chat_approvals
    ADD CONSTRAINT kalmex_chat_approvals_turn_same_workspace FOREIGN KEY (turn_id, user_id) REFERENCES public.kalmex_chat_turns(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.workspaces
    ADD CONSTRAINT workspaces_deleted_by_fkey FOREIGN KEY (deleted_by) REFERENCES auth.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.kalmex_agent_receipts
    ADD CONSTRAINT kalmex_agent_receipts_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_agent_receipts
    ADD CONSTRAINT kalmex_agent_receipts_session_same_workspace FOREIGN KEY (conversation_id, user_id) REFERENCES public.kalmex_chat_sessions(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_agent_receipts
    ADD CONSTRAINT kalmex_agent_receipts_turn_same_workspace FOREIGN KEY (turn_id, user_id) REFERENCES public.kalmex_chat_turns(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_agent_receipts
    ADD CONSTRAINT kalmex_agent_receipts_job_same_workspace FOREIGN KEY (job_id, user_id) REFERENCES public.kalmex_jobs(id, user_id) ON DELETE SET NULL (job_id);

ALTER TABLE ONLY public.kalmex_agent_receipts
    ADD CONSTRAINT kalmex_agent_receipts_approval_same_workspace FOREIGN KEY (approval_id, user_id) REFERENCES public.kalmex_chat_approvals(id, user_id) ON DELETE SET NULL (approval_id);

ALTER TABLE ONLY public.kalmex_agent_settings
    ADD CONSTRAINT kalmex_agent_settings_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_agent_settings
    ADD CONSTRAINT kalmex_agent_settings_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES auth.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY kalmex_private.person_had_business
    ADD CONSTRAINT person_had_business_person_id_fkey FOREIGN KEY (person_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_stated_facts
    ADD CONSTRAINT kalmex_stated_facts_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_stated_facts
    ADD CONSTRAINT kalmex_stated_facts_person_id_fkey FOREIGN KEY (person_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_stated_facts
    ADD CONSTRAINT kalmex_stated_facts_stated_by_fkey FOREIGN KEY (stated_by) REFERENCES auth.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.kalmex_stated_facts
    ADD CONSTRAINT kalmex_stated_facts_confirmed_by_fkey FOREIGN KEY (confirmed_by) REFERENCES auth.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.kalmex_stated_facts
    ADD CONSTRAINT kalmex_stated_facts_replaces_same_workspace FOREIGN KEY (replaces_id, user_id) REFERENCES public.kalmex_stated_facts(id, user_id) ON DELETE SET NULL (replaces_id);

ALTER TABLE ONLY public.kalmex_stated_facts
    ADD CONSTRAINT kalmex_stated_facts_replaced_by_same_workspace FOREIGN KEY (replaced_by_id, user_id) REFERENCES public.kalmex_stated_facts(id, user_id) ON DELETE SET NULL (replaced_by_id);

ALTER TABLE ONLY public.kalmex_stated_facts
    ADD CONSTRAINT kalmex_stated_facts_thread_same_workspace FOREIGN KEY (source_thread_id, user_id) REFERENCES public.kalmex_chat_sessions(id, user_id) ON DELETE SET NULL (source_thread_id);

ALTER TABLE ONLY public.kalmex_stated_facts
    ADD CONSTRAINT kalmex_stated_facts_turn_same_workspace FOREIGN KEY (source_turn_id, user_id) REFERENCES public.kalmex_chat_turns(id, user_id) ON DELETE SET NULL (source_turn_id);

ALTER TABLE ONLY public.ai_request_log
    ADD CONSTRAINT ai_request_log_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.kalmex_jobs(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.kalmex_requests
    ADD CONSTRAINT kalmex_requests_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_requests
    ADD CONSTRAINT kalmex_requests_session_same_workspace FOREIGN KEY (conversation_id, user_id) REFERENCES public.kalmex_chat_sessions(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_requests
    ADD CONSTRAINT kalmex_requests_turn_same_workspace FOREIGN KEY (id, user_id) REFERENCES public.kalmex_chat_turns(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_requests
    ADD CONSTRAINT kalmex_requests_origin_same_workspace FOREIGN KEY (origin_ref, user_id) REFERENCES public.kalmex_requests(id, user_id) ON DELETE SET NULL (origin_ref);

ALTER TABLE ONLY public.kalmex_request_answers
    ADD CONSTRAINT kalmex_request_answers_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_request_answers
    ADD CONSTRAINT kalmex_request_answers_request_same_workspace FOREIGN KEY (request_id, user_id, conversation_id) REFERENCES public.kalmex_requests(id, user_id, conversation_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_request_outputs
    ADD CONSTRAINT kalmex_request_outputs_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_request_outputs
    ADD CONSTRAINT kalmex_request_outputs_request_same_workspace FOREIGN KEY (request_id, user_id, conversation_id) REFERENCES public.kalmex_requests(id, user_id, conversation_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_request_outputs
    ADD CONSTRAINT kalmex_request_outputs_result_same_workspace FOREIGN KEY (result_id, user_id) REFERENCES public.kalmex_chat_results(id, user_id) ON DELETE SET NULL (result_id);

ALTER TABLE ONLY public.kalmex_request_outputs
    ADD CONSTRAINT kalmex_request_outputs_revision_same_workspace FOREIGN KEY (revision_of, user_id) REFERENCES public.kalmex_request_outputs(id, user_id) ON DELETE SET NULL (revision_of);

ALTER TABLE ONLY public.kalmex_request_events
    ADD CONSTRAINT kalmex_request_events_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_request_events
    ADD CONSTRAINT kalmex_request_events_session_same_workspace FOREIGN KEY (conversation_id, user_id) REFERENCES public.kalmex_chat_sessions(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_request_events
    ADD CONSTRAINT kalmex_request_events_request_same_workspace FOREIGN KEY (request_id, user_id, conversation_id) REFERENCES public.kalmex_requests(id, user_id, conversation_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_agent_receipts
    ADD CONSTRAINT kalmex_agent_receipts_request_ref FOREIGN KEY (request_id) REFERENCES public.kalmex_requests(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_chat_approvals
    ADD CONSTRAINT kalmex_chat_approvals_request_ref FOREIGN KEY (request_id) REFERENCES public.kalmex_requests(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.session_activity
    ADD CONSTRAINT session_activity_session_id_fkey FOREIGN KEY (session_id) REFERENCES auth.sessions(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.front_leases
    ADD CONSTRAINT front_leases_request_id_fkey FOREIGN KEY (request_id) REFERENCES public.kalmex_requests(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.front_leases
    ADD CONSTRAINT front_leases_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.front_released
    ADD CONSTRAINT front_released_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_business_profile
    ADD CONSTRAINT kalmex_business_profile_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.job_ledger_deferrals
    ADD CONSTRAINT job_ledger_deferrals_id_user_id_fkey FOREIGN KEY (id, user_id) REFERENCES public.kalmex_jobs(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_local_models
    ADD CONSTRAINT kalmex_local_models_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_local_models
    ADD CONSTRAINT kalmex_local_models_person_id_fkey FOREIGN KEY (person_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_local_models
    ADD CONSTRAINT kalmex_local_models_user_id_person_id_fkey FOREIGN KEY (user_id, person_id) REFERENCES public.workspace_members(workspace_id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_local_model_keys
    ADD CONSTRAINT kalmex_local_model_keys_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_local_model_keys
    ADD CONSTRAINT kalmex_local_model_keys_person_id_fkey FOREIGN KEY (person_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_local_model_keys
    ADD CONSTRAINT kalmex_local_model_keys_user_id_person_id_fkey FOREIGN KEY (user_id, person_id) REFERENCES public.kalmex_local_models(user_id, person_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_result_requests
    ADD CONSTRAINT kalmex_result_requests_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_result_requests
    ADD CONSTRAINT kalmex_result_requests_result_id_user_id_fkey FOREIGN KEY (result_id, user_id) REFERENCES public.kalmex_chat_results(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_result_requests
    ADD CONSTRAINT kalmex_result_requests_request_id_user_id_conversation_id_fkey FOREIGN KEY (request_id, user_id, conversation_id) REFERENCES public.kalmex_requests(id, user_id, conversation_id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.live_sources
    ADD CONSTRAINT live_sources_kind_fkey FOREIGN KEY (kind) REFERENCES kalmex_private.live_kinds(kind);

ALTER TABLE ONLY public.kalmex_live_notes
    ADD CONSTRAINT kalmex_live_notes_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.live_marks
    ADD CONSTRAINT live_marks_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.forgets
    ADD CONSTRAINT forgets_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.model_hidden
    ADD CONSTRAINT model_hidden_forget_id_user_id_fkey FOREIGN KEY (forget_id, user_id) REFERENCES kalmex_private.forgets(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.model_hidden
    ADD CONSTRAINT model_hidden_conversation_id_user_id_fkey FOREIGN KEY (conversation_id, user_id) REFERENCES public.kalmex_chat_sessions(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.forget_removals
    ADD CONSTRAINT forget_removals_request_id_user_id_fkey FOREIGN KEY (request_id, user_id) REFERENCES public.kalmex_requests(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.forget_removals
    ADD CONSTRAINT forget_removals_forget_id_user_id_fkey FOREIGN KEY (forget_id, user_id) REFERENCES kalmex_private.forgets(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.fact_trail
    ADD CONSTRAINT fact_trail_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.fact_trail
    ADD CONSTRAINT fact_trail_fact_id_user_id_fkey FOREIGN KEY (fact_id, user_id) REFERENCES public.kalmex_stated_facts(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_model_settings
    ADD CONSTRAINT kalmex_model_settings_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_model_settings
    ADD CONSTRAINT kalmex_model_settings_person_id_fkey FOREIGN KEY (person_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_model_settings
    ADD CONSTRAINT kalmex_model_settings_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES auth.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.kalmex_model_settings
    ADD CONSTRAINT kalmex_model_settings_chat_fkey FOREIGN KEY (chat_id, user_id) REFERENCES public.kalmex_chat_sessions(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_model_moves
    ADD CONSTRAINT kalmex_model_moves_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_model_moves
    ADD CONSTRAINT kalmex_model_moves_person_id_fkey FOREIGN KEY (person_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_model_moves
    ADD CONSTRAINT kalmex_model_moves_chat_fkey FOREIGN KEY (chat_id, user_id) REFERENCES public.kalmex_chat_sessions(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_chat_trash
    ADD CONSTRAINT kalmex_chat_trash_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_chat_erase_log
    ADD CONSTRAINT kalmex_chat_erase_log_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.chat_erase_files
    ADD CONSTRAINT chat_erase_files_path_fkey FOREIGN KEY (path) REFERENCES public.kalmex_chat_blob_cleanup(path) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.chat_erase_files
    ADD CONSTRAINT chat_erase_files_user_id_chat_id_fkey FOREIGN KEY (user_id, chat_id) REFERENCES public.kalmex_chat_trash(user_id, chat_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_picture_transcriptions
    ADD CONSTRAINT kalmex_picture_transcriptions_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_picture_transcriptions
    ADD CONSTRAINT kalmex_picture_transcriptions_attachment_id_fkey FOREIGN KEY (attachment_id) REFERENCES public.kalmex_conversation_sources(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_picture_transcriptions
    ADD CONSTRAINT kalmex_picture_transcriptions_user_id_author_id_fkey FOREIGN KEY (user_id, author_id) REFERENCES public.workspace_members(workspace_id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.request_event_ids
    ADD CONSTRAINT request_event_ids_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.request_event_ids
    ADD CONSTRAINT request_event_ids_conversation_id_user_id_fkey FOREIGN KEY (conversation_id, user_id) REFERENCES public.kalmex_chat_sessions(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.open_item_delivery
    ADD CONSTRAINT open_item_delivery_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.open_item_delivery
    ADD CONSTRAINT open_item_delivery_person_id_fkey FOREIGN KEY (person_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.ai_provider_health
    ADD CONSTRAINT ai_provider_health_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_customers
    ADD CONSTRAINT kalmex_customers_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_customers
    ADD CONSTRAINT kalmex_customers_created_by_fkey FOREIGN KEY (created_by) REFERENCES auth.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.kalmex_turn_marks
    ADD CONSTRAINT kalmex_turn_marks_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_turn_marks
    ADD CONSTRAINT kalmex_turn_marks_conversation_id_user_id_fkey FOREIGN KEY (conversation_id, user_id) REFERENCES public.kalmex_chat_sessions(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_turn_marks
    ADD CONSTRAINT kalmex_turn_marks_fact_id_user_id_fkey FOREIGN KEY (fact_id, user_id) REFERENCES public.kalmex_stated_facts(id, user_id) ON DELETE SET NULL (fact_id);

ALTER TABLE ONLY public.kalmex_turn_marks
    ADD CONSTRAINT kalmex_turn_marks_forget_id_user_id_fkey FOREIGN KEY (forget_id, user_id) REFERENCES kalmex_private.forgets(id, user_id) ON DELETE SET NULL (forget_id);

ALTER TABLE ONLY kalmex_private.open_item_answers
    ADD CONSTRAINT open_item_answers_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.open_item_answers
    ADD CONSTRAINT open_item_answers_person_id_fkey FOREIGN KEY (person_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.open_item_answers
    ADD CONSTRAINT open_item_answers_display_request_user_id_fkey FOREIGN KEY (display_request, user_id) REFERENCES public.kalmex_requests(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.answer_rule_keys
    ADD CONSTRAINT answer_rule_keys_fact_id_user_id_fkey FOREIGN KEY (fact_id, user_id) REFERENCES public.kalmex_stated_facts(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_profile_pictures
    ADD CONSTRAINT kalmex_profile_pictures_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_profile_pictures
    ADD CONSTRAINT kalmex_profile_pictures_user_id_person_id_fkey FOREIGN KEY (user_id, person_id) REFERENCES public.workspace_members(workspace_id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.account_alert_marks
    ADD CONSTRAINT account_alert_marks_person_id_fkey FOREIGN KEY (person_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.action_events
    ADD CONSTRAINT action_events_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.action_events
    ADD CONSTRAINT action_events_conversation_id_user_id_fkey FOREIGN KEY (conversation_id, user_id) REFERENCES public.kalmex_chat_sessions(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.account_address_changes
    ADD CONSTRAINT account_address_changes_person_id_fkey FOREIGN KEY (person_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.account_mails
    ADD CONSTRAINT account_mails_person_id_fkey FOREIGN KEY (person_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.account_mails
    ADD CONSTRAINT account_mails_alert_id_fkey FOREIGN KEY (alert_id) REFERENCES kalmex_private.account_alerts(id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.action_events
    ADD CONSTRAINT action_events_fact_id_fkey FOREIGN KEY (fact_id) REFERENCES public.kalmex_stated_facts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.kalmex_request_reads
    ADD CONSTRAINT kalmex_request_reads_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_request_reads
    ADD CONSTRAINT kalmex_request_reads_request_same_workspace FOREIGN KEY (request_id, user_id, conversation_id) REFERENCES public.kalmex_requests(id, user_id, conversation_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_mail_drafts
    ADD CONSTRAINT kalmex_mail_drafts_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_mail_drafts
    ADD CONSTRAINT kalmex_mail_drafts_author_id_fkey FOREIGN KEY (author_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_mail_drafts
    ADD CONSTRAINT kalmex_mail_drafts_chat_same_workspace FOREIGN KEY (conversation_id, user_id) REFERENCES public.kalmex_chat_directory(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_mind_jobs
    ADD CONSTRAINT kalmex_mind_jobs_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_mind_jobs
    ADD CONSTRAINT kalmex_mind_jobs_conversation_id_user_id_fkey FOREIGN KEY (conversation_id, user_id) REFERENCES public.kalmex_chat_sessions(id, user_id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_mind_jobs
    ADD CONSTRAINT kalmex_mind_jobs_request_id_user_id_conversation_id_fkey FOREIGN KEY (request_id, user_id, conversation_id) REFERENCES public.kalmex_requests(id, user_id, conversation_id) ON DELETE CASCADE;

ALTER TABLE ONLY kalmex_private.mind_job_keys
    ADD CONSTRAINT mind_job_keys_job_id_fkey FOREIGN KEY (job_id) REFERENCES public.kalmex_mind_jobs(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_deck_reads
    ADD CONSTRAINT kalmex_deck_reads_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_deck_reads
    ADD CONSTRAINT kalmex_deck_reads_user_id_connection_id_fkey FOREIGN KEY (user_id, connection_id) REFERENCES public.kalmex_connections(user_id, id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_deck_later
    ADD CONSTRAINT kalmex_deck_later_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_deck_later
    ADD CONSTRAINT kalmex_deck_later_person_id_fkey FOREIGN KEY (person_id) REFERENCES auth.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_deck_later
    ADD CONSTRAINT kalmex_deck_later_user_id_connection_id_fkey FOREIGN KEY (user_id, connection_id) REFERENCES public.kalmex_connections(user_id, id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_task_entries
    ADD CONSTRAINT kalmex_task_entries_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.workspaces(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.kalmex_task_entries
    ADD CONSTRAINT kalmex_task_entries_user_id_person_id_fkey FOREIGN KEY (user_id, person_id) REFERENCES public.workspace_members(workspace_id, user_id) ON DELETE CASCADE;

ALTER TABLE kalmex_private.account_address_changes ENABLE ROW LEVEL SECURITY;

ALTER TABLE kalmex_private.account_alert_marks ENABLE ROW LEVEL SECURITY;

ALTER TABLE kalmex_private.account_alerts ENABLE ROW LEVEL SECURITY;

ALTER TABLE kalmex_private.account_devices ENABLE ROW LEVEL SECURITY;

ALTER TABLE kalmex_private.account_mails ENABLE ROW LEVEL SECURITY;

ALTER TABLE kalmex_private.account_recovery_codes ENABLE ROW LEVEL SECURITY;

ALTER TABLE kalmex_private.account_sign_ins ENABLE ROW LEVEL SECURITY;

ALTER TABLE kalmex_private.action_events ENABLE ROW LEVEL SECURITY;

ALTER TABLE kalmex_private.fact_trail ENABLE ROW LEVEL SECURITY;

ALTER TABLE kalmex_private.forget_removals ENABLE ROW LEVEL SECURITY;

ALTER TABLE kalmex_private.forgets ENABLE ROW LEVEL SECURITY;

ALTER TABLE kalmex_private.job_ledger_deferrals ENABLE ROW LEVEL SECURITY;

ALTER TABLE kalmex_private.mind_job_keys ENABLE ROW LEVEL SECURITY;

ALTER TABLE kalmex_private.model_hidden ENABLE ROW LEVEL SECURITY;

ALTER TABLE kalmex_private.open_item_answers ENABLE ROW LEVEL SECURITY;

ALTER TABLE kalmex_private.open_item_delivery ENABLE ROW LEVEL SECURITY;

CREATE POLICY own_alerts ON kalmex_private.account_alerts FOR SELECT TO authenticated USING ((person_id = kalmex_private.signed_in_person()));

CREATE POLICY own_devices ON kalmex_private.account_devices FOR SELECT TO authenticated USING ((person_id = kalmex_private.signed_in_person()));

CREATE POLICY own_recovery_codes ON kalmex_private.account_recovery_codes FOR SELECT TO authenticated USING ((person_id = kalmex_private.signed_in_person()));

CREATE POLICY own_sign_ins ON kalmex_private.account_sign_ins FOR SELECT TO authenticated USING ((person_id = kalmex_private.signed_in_person()));

ALTER TABLE kalmex_private.sign_up_rule ENABLE ROW LEVEL SECURITY;

ALTER TABLE kalmex_private.word_places ENABLE ROW LEVEL SECURITY;

ALTER TABLE kalmex_private.word_removals ENABLE ROW LEVEL SECURITY;

CREATE POLICY agent_receipts_read ON public.kalmex_agent_receipts FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.readable_chats() AS readable_chats))));

CREATE POLICY agent_settings_insert ON public.kalmex_agent_settings FOR INSERT TO authenticated WITH CHECK ((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces)));

CREATE POLICY agent_settings_read ON public.kalmex_agent_settings FOR SELECT TO authenticated USING ((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)));

CREATE POLICY agent_settings_update ON public.kalmex_agent_settings FOR UPDATE TO authenticated USING ((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces))) WITH CHECK ((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces)));

ALTER TABLE public.ai_provider_health ENABLE ROW LEVEL SECURITY;

CREATE POLICY ai_provider_health_read ON public.ai_provider_health FOR SELECT TO authenticated USING ((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)));

ALTER TABLE public.ai_provider_models ENABLE ROW LEVEL SECURITY;

CREATE POLICY ai_provider_models_read ON public.ai_provider_models FOR SELECT TO authenticated USING ((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)));

ALTER TABLE public.ai_request_log ENABLE ROW LEVEL SECURITY;

CREATE POLICY ai_request_log_figures ON public.ai_request_log AS RESTRICTIVE FOR SELECT TO authenticated USING ((kalmex_private.sees_business_totals(user_id) OR (person_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person))));

CREATE POLICY ai_request_log_read ON public.ai_request_log FOR SELECT TO authenticated USING ((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)));

CREATE POLICY business_profile_read ON public.kalmex_business_profile FOR SELECT TO authenticated USING ((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)));

CREATE POLICY chat_change ON public.kalmex_chat_directory FOR UPDATE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (author_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person)))) WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (author_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person))));

CREATE POLICY chat_change ON public.kalmex_chat_sessions FOR UPDATE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (author_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person)))) WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (author_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person))));

CREATE POLICY chat_change ON public.kalmex_chat_turns FOR UPDATE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.own_chats() AS own_chats)))) WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.own_chats() AS own_chats))));

CREATE POLICY chat_change ON public.kalmex_conversation_sources FOR UPDATE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.own_chats() AS own_chats)))) WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.own_chats() AS own_chats))));

CREATE POLICY chat_change ON public.kalmex_jobs FOR UPDATE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (((context ->> 'conversation_id'::text) IS NULL) OR ((context ->> 'conversation_id'::text) IN ( SELECT (c.c)::text AS c
   FROM kalmex_private.own_chats() c(c)))))) WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (((context ->> 'conversation_id'::text) IS NULL) OR ((context ->> 'conversation_id'::text) IN ( SELECT (c.c)::text AS c
   FROM kalmex_private.own_chats() c(c))))));

CREATE POLICY chat_read ON public.kalmex_chat_approvals FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.readable_chats() AS readable_chats))));

CREATE POLICY chat_read ON public.kalmex_chat_directory FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((author_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person)) OR (shared_at IS NOT NULL))));

CREATE POLICY chat_read ON public.kalmex_chat_results FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((author_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person)) OR (shared_at IS NOT NULL) OR (conversation_id IN ( SELECT kalmex_private.readable_chats() AS readable_chats)))));

CREATE POLICY chat_read ON public.kalmex_chat_sessions FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((author_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person)) OR (id IN ( SELECT kalmex_private.readable_chats() AS readable_chats)))));

CREATE POLICY chat_read ON public.kalmex_chat_turns FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.readable_chats() AS readable_chats))));

CREATE POLICY chat_read ON public.kalmex_conversation_sources FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((conversation_id IN ( SELECT kalmex_private.own_chats() AS own_chats)) OR ((made_in IS NOT NULL) AND (conversation_id IN ( SELECT kalmex_private.readable_chats() AS readable_chats))))));

CREATE POLICY chat_read ON public.kalmex_jobs FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (((context ->> 'conversation_id'::text) IS NULL) OR ((context ->> 'conversation_id'::text) IN ( SELECT (c.c)::text AS c
   FROM kalmex_private.readable_chats() c(c))))));

CREATE POLICY chat_read ON public.kalmex_request_answers FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.readable_chats() AS readable_chats))));

CREATE POLICY chat_read ON public.kalmex_request_events FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.readable_chats() AS readable_chats))));

CREATE POLICY chat_read ON public.kalmex_request_outputs FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.readable_chats() AS readable_chats))));

CREATE POLICY chat_read ON public.kalmex_request_reads FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.readable_chats() AS readable_chats)) AND ((part = 'answer'::text) OR (conversation_id IN ( SELECT kalmex_private.own_chats() AS own_chats)))));

CREATE POLICY chat_read ON public.kalmex_requests FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.readable_chats() AS readable_chats))));

CREATE POLICY chat_read ON public.kalmex_result_requests FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.readable_chats() AS readable_chats))));

CREATE POLICY chat_remove ON public.kalmex_chat_turns FOR DELETE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.own_chats() AS own_chats))));

CREATE POLICY chat_remove ON public.kalmex_conversation_sources FOR DELETE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.own_chats() AS own_chats))));

CREATE POLICY chat_remove ON public.kalmex_jobs FOR DELETE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (((context ->> 'conversation_id'::text) IS NULL) OR ((context ->> 'conversation_id'::text) IN ( SELECT (c.c)::text AS c
   FROM kalmex_private.own_chats() c(c))))));

CREATE POLICY chat_trash_delete ON public.kalmex_chat_turns AS RESTRICTIVE FOR DELETE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((user_id IS NULL) OR (conversation_id IS NULL) OR (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id)))))));

CREATE POLICY chat_trash_delete ON public.kalmex_conversation_sources AS RESTRICTIVE FOR DELETE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((user_id IS NULL) OR (conversation_id IS NULL) OR (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id)))))));

CREATE POLICY chat_trash_delete ON public.kalmex_jobs AS RESTRICTIVE FOR DELETE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((kalmex_private.job_context_chat(context) IS NULL) OR (user_id IS NULL) OR (NOT ((user_id, kalmex_private.job_context_chat(context)) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id)))))));

CREATE POLICY chat_trash_delete ON public.kalmex_mail_drafts AS RESTRICTIVE FOR DELETE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))));

CREATE POLICY chat_trash_delete ON public.kalmex_mind_jobs AS RESTRICTIVE FOR DELETE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))));

CREATE POLICY chat_trash_insert ON public.kalmex_chat_directory AS RESTRICTIVE FOR INSERT TO authenticated WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((user_id IS NULL) OR (id IS NULL) OR (NOT ((user_id, id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id)))))));

CREATE POLICY chat_trash_insert ON public.kalmex_chat_sessions AS RESTRICTIVE FOR INSERT TO authenticated WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((user_id IS NULL) OR (id IS NULL) OR (NOT ((user_id, id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id)))))));

CREATE POLICY chat_trash_insert ON public.kalmex_chat_turns AS RESTRICTIVE FOR INSERT TO authenticated WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((user_id IS NULL) OR (conversation_id IS NULL) OR (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id)))))));

CREATE POLICY chat_trash_insert ON public.kalmex_conversation_sources AS RESTRICTIVE FOR INSERT TO authenticated WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((user_id IS NULL) OR (conversation_id IS NULL) OR (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id)))))));

CREATE POLICY chat_trash_insert ON public.kalmex_jobs AS RESTRICTIVE FOR INSERT TO authenticated WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((kalmex_private.job_context_chat(context) IS NULL) OR (user_id IS NULL) OR (NOT ((user_id, kalmex_private.job_context_chat(context)) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id)))))));

CREATE POLICY chat_trash_insert ON public.kalmex_mail_drafts AS RESTRICTIVE FOR INSERT TO authenticated WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))));

CREATE POLICY chat_trash_insert ON public.kalmex_mind_jobs AS RESTRICTIVE FOR INSERT TO authenticated WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))));

CREATE POLICY chat_trash_select ON public.kalmex_agent_receipts AS RESTRICTIVE FOR SELECT TO authenticated USING (((user_id IS NULL) OR (conversation_id IS NULL) OR (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(true) trash_hidden_chats(workspace_id, chat_id))))));

CREATE POLICY chat_trash_select ON public.kalmex_chat_approvals AS RESTRICTIVE FOR SELECT TO authenticated USING (((user_id IS NULL) OR (conversation_id IS NULL) OR (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))));

CREATE POLICY chat_trash_select ON public.kalmex_chat_directory AS RESTRICTIVE FOR SELECT TO authenticated USING (((user_id IS NULL) OR (id IS NULL) OR (NOT ((user_id, id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))));

CREATE POLICY chat_trash_select ON public.kalmex_chat_results AS RESTRICTIVE FOR SELECT TO authenticated USING (((user_id IS NULL) OR (conversation_id IS NULL) OR (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(true) trash_hidden_chats(workspace_id, chat_id))))));

CREATE POLICY chat_trash_select ON public.kalmex_chat_sessions AS RESTRICTIVE FOR SELECT TO authenticated USING (((user_id IS NULL) OR (id IS NULL) OR (NOT ((user_id, id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))));

CREATE POLICY chat_trash_select ON public.kalmex_chat_turns AS RESTRICTIVE FOR SELECT TO authenticated USING (((user_id IS NULL) OR (conversation_id IS NULL) OR (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))));

CREATE POLICY chat_trash_select ON public.kalmex_conversation_sources AS RESTRICTIVE FOR SELECT TO authenticated USING (((user_id IS NULL) OR (conversation_id IS NULL) OR (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))));

CREATE POLICY chat_trash_select ON public.kalmex_jobs AS RESTRICTIVE FOR SELECT TO authenticated USING (((kalmex_private.job_context_chat(context) IS NULL) OR (user_id IS NULL) OR (NOT ((user_id, kalmex_private.job_context_chat(context)) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))));

CREATE POLICY chat_trash_select ON public.kalmex_mail_drafts AS RESTRICTIVE FOR SELECT TO authenticated USING ((NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id)))));

CREATE POLICY chat_trash_select ON public.kalmex_mind_jobs AS RESTRICTIVE FOR SELECT TO authenticated USING ((NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id)))));

CREATE POLICY chat_trash_select ON public.kalmex_picture_transcriptions AS RESTRICTIVE FOR SELECT TO authenticated USING (((attachment_id IS NULL) OR (EXISTS ( SELECT 1
   FROM public.kalmex_conversation_sources s
  WHERE ((s.id = kalmex_picture_transcriptions.attachment_id) AND (s.user_id = kalmex_picture_transcriptions.user_id))))));

CREATE POLICY chat_trash_select ON public.kalmex_request_answers AS RESTRICTIVE FOR SELECT TO authenticated USING (((user_id IS NULL) OR (conversation_id IS NULL) OR (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))));

CREATE POLICY chat_trash_select ON public.kalmex_request_events AS RESTRICTIVE FOR SELECT TO authenticated USING (((user_id IS NULL) OR (conversation_id IS NULL) OR (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))));

CREATE POLICY chat_trash_select ON public.kalmex_request_outputs AS RESTRICTIVE FOR SELECT TO authenticated USING (((user_id IS NULL) OR (conversation_id IS NULL) OR (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))));

CREATE POLICY chat_trash_select ON public.kalmex_request_reads AS RESTRICTIVE FOR SELECT TO authenticated USING ((NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id)))));

CREATE POLICY chat_trash_select ON public.kalmex_requests AS RESTRICTIVE FOR SELECT TO authenticated USING (((user_id IS NULL) OR (conversation_id IS NULL) OR (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))));

CREATE POLICY chat_trash_select ON public.kalmex_stated_facts AS RESTRICTIVE FOR SELECT TO authenticated USING ((((user_id IS NULL) OR (source_thread_id IS NULL) OR (NOT ((user_id, source_thread_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))) AND ((user_id IS NULL) OR (source_turn_id IS NULL) OR (NOT ((user_id, source_turn_id) IN ( SELECT trash_hidden_links.workspace_id,
    trash_hidden_links.linked_id
   FROM kalmex_private.trash_hidden_links('turn'::text) trash_hidden_links(workspace_id, linked_id)))))));

CREATE POLICY chat_trash_select ON public.kalmex_turn_marks AS RESTRICTIVE FOR SELECT TO authenticated USING ((NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id)))));

CREATE POLICY chat_trash_update ON public.kalmex_chat_directory AS RESTRICTIVE FOR UPDATE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((user_id IS NULL) OR (id IS NULL) OR (NOT ((user_id, id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))))) WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((user_id IS NULL) OR (id IS NULL) OR (NOT ((user_id, id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id)))))));

CREATE POLICY chat_trash_update ON public.kalmex_chat_sessions AS RESTRICTIVE FOR UPDATE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((user_id IS NULL) OR (id IS NULL) OR (NOT ((user_id, id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))))) WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((user_id IS NULL) OR (id IS NULL) OR (NOT ((user_id, id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id)))))));

CREATE POLICY chat_trash_update ON public.kalmex_chat_turns AS RESTRICTIVE FOR UPDATE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((user_id IS NULL) OR (conversation_id IS NULL) OR (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))))) WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((user_id IS NULL) OR (conversation_id IS NULL) OR (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id)))))));

CREATE POLICY chat_trash_update ON public.kalmex_conversation_sources AS RESTRICTIVE FOR UPDATE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((user_id IS NULL) OR (conversation_id IS NULL) OR (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))))) WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((user_id IS NULL) OR (conversation_id IS NULL) OR (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id)))))));

CREATE POLICY chat_trash_update ON public.kalmex_jobs AS RESTRICTIVE FOR UPDATE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((kalmex_private.job_context_chat(context) IS NULL) OR (user_id IS NULL) OR (NOT ((user_id, kalmex_private.job_context_chat(context)) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))))) WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((kalmex_private.job_context_chat(context) IS NULL) OR (user_id IS NULL) OR (NOT ((user_id, kalmex_private.job_context_chat(context)) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id)))))));

CREATE POLICY chat_trash_update ON public.kalmex_mail_drafts AS RESTRICTIVE FOR UPDATE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id)))))) WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))));

CREATE POLICY chat_trash_update ON public.kalmex_mind_jobs AS RESTRICTIVE FOR UPDATE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id)))))) WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (NOT ((user_id, conversation_id) IN ( SELECT trash_hidden_chats.workspace_id,
    trash_hidden_chats.chat_id
   FROM kalmex_private.trash_hidden_chats(false) trash_hidden_chats(workspace_id, chat_id))))));

CREATE POLICY chat_write ON public.kalmex_chat_directory FOR INSERT TO authenticated WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (author_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person))));

CREATE POLICY chat_write ON public.kalmex_chat_sessions FOR INSERT TO authenticated WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (author_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person))));

CREATE POLICY chat_write ON public.kalmex_chat_turns FOR INSERT TO authenticated WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.own_chats() AS own_chats))));

CREATE POLICY chat_write ON public.kalmex_conversation_sources FOR INSERT TO authenticated WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.own_chats() AS own_chats))));

CREATE POLICY chat_write ON public.kalmex_jobs FOR INSERT TO authenticated WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (((context ->> 'conversation_id'::text) IS NULL) OR ((context ->> 'conversation_id'::text) IN ( SELECT (c.c)::text AS c
   FROM kalmex_private.own_chats() c(c))))));

CREATE POLICY customers_delete ON public.kalmex_customers FOR DELETE TO authenticated USING ((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces)));

CREATE POLICY customers_insert ON public.kalmex_customers FOR INSERT TO authenticated WITH CHECK ((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces)));

CREATE POLICY customers_read ON public.kalmex_customers FOR SELECT TO authenticated USING ((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)));

CREATE POLICY customers_update ON public.kalmex_customers FOR UPDATE TO authenticated USING ((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces))) WITH CHECK ((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces)));

CREATE POLICY fact_links ON public.kalmex_agent_receipts AS RESTRICTIVE FOR SELECT TO authenticated USING (((COALESCE(request_id, turn_id) IS NULL) OR (NOT (COALESCE(request_id, turn_id) IN ( SELECT kalmex_private.hidden_derivatives() AS hidden_derivatives)))));

CREATE POLICY fact_links ON public.kalmex_chat_approvals AS RESTRICTIVE FOR SELECT TO authenticated USING (((turn_id IS NULL) OR (NOT (turn_id IN ( SELECT kalmex_private.hidden_derivatives() AS hidden_derivatives)))));

CREATE POLICY fact_links ON public.kalmex_chat_results AS RESTRICTIVE FOR SELECT TO authenticated USING ((((details ->> 'request_id'::text) IS NULL) OR (NOT ((details ->> 'request_id'::text) IN ( SELECT (x.x)::text AS x
   FROM kalmex_private.hidden_derivatives() x(x))))));

CREATE POLICY fact_links ON public.kalmex_chat_turns AS RESTRICTIVE FOR SELECT TO authenticated USING ((NOT (id IN ( SELECT kalmex_private.hidden_derivatives() AS hidden_derivatives))));

CREATE POLICY fact_links ON public.kalmex_request_answers AS RESTRICTIVE FOR SELECT TO authenticated USING ((NOT (request_id IN ( SELECT kalmex_private.hidden_derivatives() AS hidden_derivatives))));

CREATE POLICY fact_links ON public.kalmex_request_events AS RESTRICTIVE FOR SELECT TO authenticated USING (((request_id IS NULL) OR ((NOT (request_id IN ( SELECT kalmex_private.hidden_derivatives() AS hidden_derivatives))) AND ((type <> 'request.received'::text) OR ((data ->> 'message'::text) IS NULL) OR (NOT (EXISTS ( SELECT 1
   FROM public.kalmex_requests q
  WHERE ((q.id = kalmex_request_events.request_id) AND (q.removed_at IS NOT NULL)))))))));

CREATE POLICY fact_links ON public.kalmex_request_outputs AS RESTRICTIVE FOR SELECT TO authenticated USING ((NOT (request_id IN ( SELECT kalmex_private.hidden_derivatives() AS hidden_derivatives))));

CREATE POLICY fact_links ON public.kalmex_request_reads AS RESTRICTIVE FOR SELECT TO authenticated USING ((NOT (request_id IN ( SELECT kalmex_private.hidden_derivatives() AS hidden_derivatives))));

CREATE POLICY fact_links ON public.kalmex_requests AS RESTRICTIVE FOR SELECT TO authenticated USING ((NOT (id IN ( SELECT kalmex_private.hidden_derivatives() AS hidden_derivatives))));

ALTER TABLE public.kalmex_agent_receipts ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_agent_settings ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_business_profile ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_chat_approvals ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_chat_blob_cleanup ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_chat_directory ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_chat_erase_log ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_chat_results ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_chat_sessions ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_chat_trash ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_chat_turns ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_connection_attempts ENABLE ROW LEVEL SECURITY;

CREATE POLICY kalmex_connection_attempts_read ON public.kalmex_connection_attempts FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces)) AND (person_id = kalmex_private.signed_in_person())));

ALTER TABLE public.kalmex_connections ENABLE ROW LEVEL SECURITY;

CREATE POLICY kalmex_connections_private ON public.kalmex_connections AS RESTRICTIVE FOR SELECT TO authenticated USING (((( SELECT kalmex_private.my_role(kalmex_connections.user_id) AS my_role) = 'owner'::text) OR ((( SELECT kalmex_private.my_role(kalmex_connections.user_id) AS my_role) = 'admin'::text) AND (created_by = ( SELECT kalmex_private.signed_in_person() AS signed_in_person)))));

COMMENT ON POLICY kalmex_connections_private ON public.kalmex_connections IS 'An owner reads every account of the business; an admin the ones they connected themselves; nobody else. The same rule as services/connectors/store.visible.';

CREATE POLICY kalmex_connections_read ON public.kalmex_connections FOR SELECT TO authenticated USING ((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)));

ALTER TABLE public.kalmex_conversation_sources ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_customers ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_deck_later ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_deck_reads ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_feature_flags ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_jobs ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_live_notes ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_local_model_keys ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_local_models ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_mail_drafts ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_mind_jobs ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_model_moves ENABLE ROW LEVEL SECURITY;

CREATE POLICY kalmex_model_moves_read ON public.kalmex_model_moves FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (((level = 'business'::text) AND (user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces))) OR ((level = ANY (ARRAY['person'::text, 'chat'::text])) AND (person_id = kalmex_private.signed_in_person())))));

CREATE POLICY kalmex_model_moves_seen ON public.kalmex_model_moves FOR UPDATE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (((level = 'business'::text) AND (user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces))) OR ((level = ANY (ARRAY['person'::text, 'chat'::text])) AND (person_id = kalmex_private.signed_in_person()))))) WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (((level = 'business'::text) AND (user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces))) OR ((level = ANY (ARRAY['person'::text, 'chat'::text])) AND (person_id = kalmex_private.signed_in_person())))));

ALTER TABLE public.kalmex_model_settings ENABLE ROW LEVEL SECURITY;

CREATE POLICY kalmex_model_settings_delete ON public.kalmex_model_settings FOR DELETE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (((level = 'business'::text) AND (user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces))) OR ((level = 'person'::text) AND (person_id = kalmex_private.signed_in_person())) OR ((level = 'chat'::text) AND (person_id = kalmex_private.signed_in_person()) AND kalmex_private.model_chat_author(user_id, chat_id)))));

CREATE POLICY kalmex_model_settings_insert ON public.kalmex_model_settings FOR INSERT TO authenticated WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (((level = 'business'::text) AND (user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces))) OR ((level = 'person'::text) AND (person_id = kalmex_private.signed_in_person())) OR ((level = 'chat'::text) AND (person_id = kalmex_private.signed_in_person()) AND kalmex_private.model_chat_author(user_id, chat_id)))));

CREATE POLICY kalmex_model_settings_read ON public.kalmex_model_settings FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((level = 'business'::text) OR ((level = 'person'::text) AND (person_id = kalmex_private.signed_in_person())) OR ((level = 'chat'::text) AND (person_id = kalmex_private.signed_in_person()) AND kalmex_private.model_chat_author(user_id, chat_id)))));

CREATE POLICY kalmex_model_settings_update ON public.kalmex_model_settings FOR UPDATE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (((level = 'business'::text) AND (user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces))) OR ((level = 'person'::text) AND (person_id = kalmex_private.signed_in_person())) OR ((level = 'chat'::text) AND (person_id = kalmex_private.signed_in_person()) AND kalmex_private.model_chat_author(user_id, chat_id))))) WITH CHECK (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (((level = 'business'::text) AND (user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces))) OR ((level = 'person'::text) AND (person_id = kalmex_private.signed_in_person())) OR ((level = 'chat'::text) AND (person_id = kalmex_private.signed_in_person()) AND kalmex_private.model_chat_author(user_id, chat_id)))));

ALTER TABLE public.kalmex_picture_transcriptions ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_profile_pictures ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_request_answers ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_request_events ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_request_outputs ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_request_reads ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_requests ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_result_requests ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_spend_caps ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_stated_facts ENABLE ROW LEVEL SECURITY;

CREATE POLICY kalmex_stated_facts_read ON public.kalmex_stated_facts FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (((status = ANY (ARRAY['unconfirmed'::text, 'forgotten'::text])) AND (COALESCE(unconfirmed_reason, forgotten_reason) = 'reported'::text) AND ((stated_by = ( SELECT kalmex_private.signed_in_person() AS signed_in_person)) OR (user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces)))) OR ((COALESCE(unconfirmed_reason, forgotten_reason) IS DISTINCT FROM 'reported'::text) AND ((scope = 'business'::text) OR (person_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person)) OR (shared AND ((user_id, person_id) IN ( SELECT p.workspace_id,
    p.person_id
   FROM kalmex_private.my_admin_workspace_people() p(workspace_id, person_id)))))))));

ALTER TABLE public.kalmex_task_entries ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_turn_marks ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.kalmex_usage_ledger ENABLE ROW LEVEL SECURITY;

CREATE POLICY live_notes_read ON public.kalmex_live_notes FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (person_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person)) AND ((chat IS NULL) OR (chat IN ( SELECT kalmex_private.readable_chats() AS readable_chats)))));

CREATE POLICY own_drafts ON public.kalmex_mail_drafts TO authenticated USING (((author_id = ( SELECT auth.uid() AS uid)) AND (user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (kalmex_private.my_role(user_id) = 'owner'::text) AND (conversation_id IN ( SELECT kalmex_private.own_chats() AS own_chats))));

CREATE POLICY own_jobs ON public.kalmex_mind_jobs TO authenticated USING (((author_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person)) AND (user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.own_chats() AS own_chats)))) WITH CHECK (((author_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person)) AND (user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.own_chats() AS own_chats))));

CREATE POLICY own_local_model_delete ON public.kalmex_local_models FOR DELETE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (person_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person))));

CREATE POLICY own_local_model_insert ON public.kalmex_local_models FOR INSERT TO authenticated WITH CHECK (((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces)) AND (person_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person))));

CREATE POLICY own_local_model_key_delete ON public.kalmex_local_model_keys FOR DELETE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (person_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person))));

CREATE POLICY own_local_model_key_insert ON public.kalmex_local_model_keys FOR INSERT TO authenticated WITH CHECK (((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces)) AND (person_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person))));

CREATE POLICY own_local_model_key_read ON public.kalmex_local_model_keys FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (person_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person))));

CREATE POLICY own_local_model_key_update ON public.kalmex_local_model_keys FOR UPDATE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces)) AND (person_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person)))) WITH CHECK (((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces)) AND (person_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person))));

CREATE POLICY own_local_model_read ON public.kalmex_local_models FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (person_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person))));

CREATE POLICY own_local_model_update ON public.kalmex_local_models FOR UPDATE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces)) AND (person_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person)))) WITH CHECK (((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces)) AND (person_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person))));

CREATE POLICY own_picture_transcription ON public.kalmex_picture_transcriptions FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (author_id = ( SELECT kalmex_private.signed_in_person() AS signed_in_person)) AND (text IS NOT NULL) AND ((attachment_id IS NULL) OR (EXISTS ( SELECT 1
   FROM (public.kalmex_conversation_sources s
     JOIN public.kalmex_chat_directory d ON (((d.user_id = s.user_id) AND (d.id = s.conversation_id))))
  WHERE ((s.id = kalmex_picture_transcriptions.attachment_id) AND (s.user_id = kalmex_picture_transcriptions.user_id) AND (s.deleted_at IS NULL) AND (d.author_id = kalmex_picture_transcriptions.author_id)))))));

CREATE POLICY own_picture_write ON public.kalmex_profile_pictures TO authenticated USING (((person_id = kalmex_private.signed_in_person()) AND (user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)))) WITH CHECK (((person_id = kalmex_private.signed_in_person()) AND (user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces))));

CREATE POLICY own_preferences ON public.person_preferences TO authenticated USING ((person_id = kalmex_private.signed_in_person())) WITH CHECK ((person_id = kalmex_private.signed_in_person()));

CREATE POLICY own_rows ON public.kalmex_deck_later TO authenticated USING (((person_id = ( SELECT auth.uid() AS uid)) AND (user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (kalmex_private.my_role(user_id) = 'owner'::text)));

CREATE POLICY own_rows ON public.kalmex_task_entries FOR SELECT TO authenticated USING (((person_id = ( SELECT auth.uid() AS uid)) AND (user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces))));

CREATE POLICY owners_read_and_write ON public.kalmex_deck_reads TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (kalmex_private.my_role(user_id) = 'owner'::text)));

ALTER TABLE public.person_preferences ENABLE ROW LEVEL SECURITY;

CREATE POLICY recovery_admin_only ON public.kalmex_conversation_sources AS RESTRICTIVE FOR SELECT TO authenticated USING (((deleted_at IS NULL) OR (EXISTS ( SELECT 1
   FROM public.kalmex_chat_directory d
  WHERE ((d.id = kalmex_conversation_sources.conversation_id) AND (d.user_id = kalmex_conversation_sources.user_id) AND (((d.shared_at IS NULL) AND (d.author_id = kalmex_private.signed_in_person())) OR ((d.shared_at IS NOT NULL) AND (kalmex_private.my_role(d.user_id) = ANY (ARRAY['owner'::text, 'admin'::text])))))))));

ALTER TABLE public.tasks ENABLE ROW LEVEL SECURITY;

CREATE POLICY turn_marks_read ON public.kalmex_turn_marks FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND (conversation_id IN ( SELECT kalmex_private.readable_chats() AS readable_chats))));

ALTER TABLE public.workspace_access_events ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.workspace_members ENABLE ROW LEVEL SECURITY;

CREATE POLICY workspace_members_read ON public.workspace_members FOR SELECT TO authenticated USING (((user_id = kalmex_private.signed_in_person()) OR (workspace_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces))));

CREATE POLICY workspace_picture_read ON public.kalmex_profile_pictures FOR SELECT TO authenticated USING ((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)));

CREATE POLICY workspace_rows ON public.tasks TO authenticated USING ((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces))) WITH CHECK ((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)));

CREATE POLICY workspace_rows_read ON public.kalmex_spend_caps FOR SELECT TO authenticated USING ((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)));

CREATE POLICY workspace_rows_read ON public.kalmex_usage_ledger FOR SELECT TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)) AND ((build = ''::text) OR (kalmex_private.usage_tag_ref(build, 'person'::text) = ( SELECT kalmex_private.signed_in_person() AS signed_in_person)) OR (EXISTS ( SELECT 1
   FROM public.kalmex_chat_turns t
  WHERE ((t.id = kalmex_private.usage_tag_ref(kalmex_usage_ledger.build, 'turn'::text)) AND (t.user_id = kalmex_usage_ledger.user_id)))) OR (EXISTS ( SELECT 1
   FROM public.kalmex_agent_receipts r
  WHERE ((r.id = kalmex_private.usage_tag_ref(kalmex_usage_ledger.build, 'receipt'::text)) AND (r.user_id = kalmex_usage_ledger.user_id)))) OR (EXISTS ( SELECT 1
   FROM public.kalmex_jobs j
  WHERE ((j.id = kalmex_private.usage_tag_ref(kalmex_usage_ledger.build, 'job'::text)) AND (j.user_id = kalmex_usage_ledger.user_id)))) OR (EXISTS ( SELECT 1
   FROM public.kalmex_mind_jobs m
  WHERE ((m.id = kalmex_private.usage_tag_ref(kalmex_usage_ledger.build, 'mind'::text)) AND (m.user_id = kalmex_usage_ledger.user_id)))))));

ALTER TABLE public.workspace_secrets ENABLE ROW LEVEL SECURITY;

CREATE POLICY workspace_secrets_connection_rows ON public.workspace_secrets AS RESTRICTIVE FOR SELECT TO authenticated USING (((name !~~ 'conn:%'::text) OR (EXISTS ( SELECT 1
   FROM public.kalmex_connections c
  WHERE ((c.user_id = workspace_secrets.user_id) AND ((c.id)::text = split_part(workspace_secrets.name, ':'::text, 2)))))));

COMMENT ON POLICY workspace_secrets_connection_rows ON public.workspace_secrets IS 'The vault rows of a connection (conn:<id>:...) are visible only to a person who may read that connection.';

CREATE POLICY workspace_secrets_connection_rows_delete ON public.workspace_secrets AS RESTRICTIVE FOR DELETE TO authenticated USING (((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces)) AND (name !~~ 'conn:%'::text)));

CREATE POLICY workspace_secrets_delete ON public.workspace_secrets FOR DELETE TO authenticated USING ((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces)));

CREATE POLICY workspace_secrets_insert ON public.workspace_secrets FOR INSERT TO authenticated WITH CHECK ((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces)));

CREATE POLICY workspace_secrets_read ON public.workspace_secrets FOR SELECT TO authenticated USING ((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)));

CREATE POLICY workspace_secrets_update ON public.workspace_secrets FOR UPDATE TO authenticated USING ((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces))) WITH CHECK ((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces)));

ALTER TABLE public.workspace_settings ENABLE ROW LEVEL SECURITY;

CREATE POLICY workspace_settings_insert ON public.workspace_settings FOR INSERT TO authenticated WITH CHECK ((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces)));

CREATE POLICY workspace_settings_read ON public.workspace_settings FOR SELECT TO authenticated USING ((user_id IN ( SELECT kalmex_private.my_workspaces() AS my_workspaces)));

CREATE POLICY workspace_settings_update ON public.workspace_settings FOR UPDATE TO authenticated USING ((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces))) WITH CHECK ((user_id IN ( SELECT kalmex_private.my_admin_workspaces() AS my_admin_workspaces)));

ALTER TABLE public.workspaces ENABLE ROW LEVEL SECURITY;

CREATE POLICY workspaces_read ON public.workspaces FOR SELECT TO authenticated USING ((id IN ( SELECT kalmex_private.all_my_workspaces() AS all_my_workspaces)));

do $rights$
declare
  item record;
begin
  for item in
    select format('%s %s', case c.relkind when 'S' then 'sequence' else 'table' end, c.oid::regclass) as target
    from pg_catalog.pg_class c
    where c.relnamespace = any (array['public', 'kalmex_private']::regnamespace[]) and c.relkind in ('r', 'p', 'v', 'm', 'S')
      and not exists (select 1 from pg_catalog.pg_depend d
                      where d.classid = 'pg_catalog.pg_class'::regclass and d.objid = c.oid and d.deptype = 'e')
    union all
    select format('routine %s', p.oid::regprocedure)
    from pg_catalog.pg_proc p
    where p.pronamespace = any (array['public', 'kalmex_private']::regnamespace[])
      and not exists (select 1 from pg_catalog.pg_depend d
                      where d.classid = 'pg_catalog.pg_proc'::regclass and d.objid = p.oid and d.deptype = 'e')
  loop
    execute format('revoke all on %s from public, anon, authenticated, service_role', item.target);
  end loop;
end $rights$;

grant usage on schema
  kalmex_private
  to authenticated;
grant usage on schema
  kalmex_private
  to service_role;
grant usage on schema
  kalmex_private
  to supabase_auth_admin;
grant select, update, usage on sequence
  public.workspace_access_events_id_seq
  to service_role;
grant delete on table
  public.workspace_secrets
  to authenticated;
grant delete, insert, references, select, trigger, update on table
  public.kalmex_jobs,
  public.tasks
  to authenticated;
grant delete, insert, select, update on table
  public.kalmex_chat_turns,
  public.kalmex_conversation_sources,
  public.kalmex_customers,
  public.kalmex_deck_later,
  public.kalmex_profile_pictures,
  public.person_preferences
  to authenticated;
grant delete, select on table
  public.kalmex_local_model_keys,
  public.kalmex_local_models,
  public.kalmex_model_settings
  to authenticated;
grant insert, select, update on table
  public.kalmex_chat_directory,
  public.kalmex_chat_sessions,
  public.kalmex_deck_reads,
  public.kalmex_mail_drafts,
  public.workspace_settings
  to authenticated;
grant references, select, trigger on table
  public.kalmex_result_list
  to authenticated;
grant references, trigger on table
  public.workspace_members,
  public.workspaces
  to authenticated;
grant select on table
  public.ai_provider_health,
  public.ai_provider_models,
  public.ai_request_log,
  public.kalmex_agent_receipts,
  public.kalmex_agent_settings,
  public.kalmex_business_profile,
  public.kalmex_chat_approvals,
  public.kalmex_chat_results,
  public.kalmex_connections,
  public.kalmex_live_notes,
  public.kalmex_mind_jobs,
  public.kalmex_model_moves,
  public.kalmex_picture_transcriptions,
  public.kalmex_request_answers,
  public.kalmex_request_events,
  public.kalmex_request_outputs,
  public.kalmex_request_reads,
  public.kalmex_requests,
  public.kalmex_result_requests,
  public.kalmex_spend_caps,
  public.kalmex_stated_facts,
  public.kalmex_task_entries,
  public.kalmex_turn_marks,
  public.kalmex_usage_ledger
  to authenticated;
grant delete, insert, references, select, trigger, truncate, update on table
  public.ai_provider_health,
  public.ai_provider_models,
  public.ai_request_log,
  public.kalmex_agent_receipts,
  public.kalmex_agent_settings,
  public.kalmex_business_profile,
  public.kalmex_chat_approvals,
  public.kalmex_chat_blob_cleanup,
  public.kalmex_chat_directory,
  public.kalmex_chat_erase_log,
  public.kalmex_chat_results,
  public.kalmex_chat_sessions,
  public.kalmex_chat_trash,
  public.kalmex_chat_turns,
  public.kalmex_connection_attempts,
  public.kalmex_connections,
  public.kalmex_conversation_sources,
  public.kalmex_customers,
  public.kalmex_feature_flags,
  public.kalmex_jobs,
  public.kalmex_local_model_keys,
  public.kalmex_local_models,
  public.kalmex_mind_jobs,
  public.kalmex_model_moves,
  public.kalmex_model_settings,
  public.kalmex_request_outputs,
  public.kalmex_requests,
  public.kalmex_result_list,
  public.kalmex_spend_caps,
  public.kalmex_stated_facts,
  public.kalmex_usage_ledger,
  public.person_preferences,
  public.tasks,
  public.workspace_access_events,
  public.workspace_members,
  public.workspace_secrets,
  public.workspace_settings,
  public.workspaces
  to service_role;
grant delete, insert, select, update on table
  public.kalmex_deck_later
  to service_role;
grant insert, select, update on table
  public.kalmex_deck_reads,
  public.kalmex_mail_drafts
  to service_role;
grant references, select, trigger on table
  public.kalmex_request_answers,
  public.kalmex_request_events
  to service_role;
grant select on table
  public.kalmex_live_notes,
  public.kalmex_picture_transcriptions,
  public.kalmex_request_reads,
  public.kalmex_result_requests,
  public.kalmex_task_entries
  to service_role;
grant execute on routine
  kalmex_private.removing_words(),
  public.kalmex_not_me(text),
  public.kalmex_sign_up_open()
  to anon;
grant execute on routine
  kalmex_private.all_my_workspaces(),
  kalmex_private.chats_readable_by(uuid,uuid),
  kalmex_private.current_session_id(),
  kalmex_private.fact_forget_open(uuid,uuid),
  kalmex_private.fact_hidden_sources(boolean),
  kalmex_private.fact_trash_hidden(uuid,uuid,uuid),
  kalmex_private.hidden_derivatives(),
  kalmex_private.job_context_chat(jsonb),
  kalmex_private.local_day(timestamp with time zone,text),
  kalmex_private.may_read_source_file(text),
  kalmex_private.model_chat_author(uuid,uuid),
  kalmex_private.my_admin_workspace_people(),
  kalmex_private.my_admin_workspaces(),
  kalmex_private.my_role(uuid),
  kalmex_private.my_workspaces(),
  kalmex_private.own_chats(),
  kalmex_private.own_source_file(text,boolean),
  kalmex_private.readable_chats(),
  kalmex_private.removing_words(),
  kalmex_private.requested_workspace(),
  kalmex_private.require_admin(uuid),
  kalmex_private.require_chat_access(uuid,text,uuid),
  kalmex_private.require_ids_in_workspace(uuid,text,text,text[]),
  kalmex_private.require_ids_present(uuid,text[],text[],text[]),
  kalmex_private.require_role(uuid,text),
  kalmex_private.require_workspace_access(uuid),
  kalmex_private.role_rank(text),
  kalmex_private.second_step_ok(uuid,text),
  kalmex_private.sees_business_totals(uuid),
  kalmex_private.session_active(uuid,text),
  kalmex_private.signed_in_person(),
  kalmex_private.trash_hidden_chats(boolean),
  kalmex_private.trash_hidden_links(text),
  kalmex_private.trusted_caller(),
  kalmex_private.turn_session_ended(uuid,uuid),
  kalmex_private.usage_tag_ref(text,text),
  kalmex_private.workspace_zone(uuid),
  public.kalmex_action_facts(uuid,uuid[],boolean),
  public.kalmex_action_visit(uuid,timestamp with time zone),
  public.kalmex_actions_registry_v4(uuid,timestamp with time zone,timestamp with time zone,integer,jsonb,boolean,uuid[]),
  public.kalmex_brain_stats(uuid,date,date),
  public.kalmex_business_pause(uuid,boolean),
  public.kalmex_chat_approval_decide(uuid,uuid,uuid,boolean,uuid),
  public.kalmex_chat_context(uuid,uuid),
  public.kalmex_chat_erase(uuid,uuid),
  public.kalmex_chat_page(uuid,text,uuid,integer,integer),
  public.kalmex_chat_read(uuid,uuid),
  public.kalmex_chat_release_turns(uuid,uuid),
  public.kalmex_chat_rename(uuid,uuid,text),
  public.kalmex_chat_restore(uuid,uuid),
  public.kalmex_chat_result_share(uuid,uuid,boolean),
  public.kalmex_chat_rows_for_model(uuid,uuid,integer,bigint,bigint),
  public.kalmex_chat_session_list(uuid),
  public.kalmex_chat_share(uuid,uuid,boolean),
  public.kalmex_chat_trash(uuid,uuid),
  public.kalmex_chat_trash_list(uuid),
  public.kalmex_check_worker(uuid),
  public.kalmex_connection_begin(uuid,text,text,text[],text[],text,uuid,text),
  public.kalmex_connection_claim(uuid,text),
  public.kalmex_connection_complete(uuid,uuid,uuid,text,text,text[],text,text,timestamp with time zone,text,text,text,text,text,text),
  public.kalmex_connection_may_change(uuid,uuid),
  public.kalmex_connection_remove(uuid,uuid),
  public.kalmex_connection_rename(uuid,uuid,text),
  public.kalmex_create_first_workspace(text),
  public.kalmex_create_workspace(text),
  public.kalmex_create_workspace_with_settings(text,boolean,jsonb),
  public.kalmex_delete_workspace(uuid,text),
  public.kalmex_deleted_documents(uuid),
  public.kalmex_deleted_workspaces(),
  public.kalmex_end_sign_in(uuid),
  public.kalmex_fact_confirm(uuid,uuid),
  public.kalmex_fact_copy_counts(uuid,uuid[]),
  public.kalmex_fact_correct(uuid,uuid,text,date,date),
  public.kalmex_fact_forget_begin(uuid,uuid),
  public.kalmex_fact_forget_facts(uuid,uuid),
  public.kalmex_fact_forget_finish(uuid,uuid),
  public.kalmex_fact_forget_soft(uuid,uuid,uuid[],uuid),
  public.kalmex_fact_read_v3(uuid,text[],uuid[],text),
  public.kalmex_fact_remember(uuid,uuid,jsonb),
  public.kalmex_fact_remember_v2(uuid,uuid,jsonb),
  public.kalmex_fact_restore(uuid,uuid,uuid,uuid),
  public.kalmex_fact_undo(uuid,uuid),
  public.kalmex_front_beat(uuid,uuid,uuid,boolean),
  public.kalmex_front_release(uuid,uuid,uuid,text),
  public.kalmex_list_workspaces(),
  public.kalmex_mind_action_again(uuid,uuid,text),
  public.kalmex_mind_action_change(uuid,uuid,text,text),
  public.kalmex_mind_action_event(uuid,uuid,text,jsonb,uuid),
  public.kalmex_mind_action_takeover(uuid,uuid),
  public.kalmex_mind_action_undone(uuid,uuid),
  public.kalmex_mind_answered(uuid,uuid,uuid),
  public.kalmex_mind_card_closed(uuid,uuid),
  public.kalmex_mind_document(uuid,uuid,uuid,text,text),
  public.kalmex_mind_facts_back(uuid,uuid,uuid[]),
  public.kalmex_mind_job_end(uuid,uuid,uuid,text,jsonb),
  public.kalmex_mind_job_holds(uuid,uuid,uuid),
  public.kalmex_mind_job_key(uuid,uuid,jsonb),
  public.kalmex_mind_job_limit(uuid,uuid),
  public.kalmex_mind_keep(uuid,uuid,text,jsonb),
  public.kalmex_mind_used(uuid,uuid,uuid[]),
  public.kalmex_model_choice_inputs(uuid,text,uuid,text[]),
  public.kalmex_model_measurements(uuid),
  public.kalmex_model_retired_move_v2(uuid),
  public.kalmex_model_visible_ids(uuid,text,uuid[]),
  public.kalmex_my_sign_ins(),
  public.kalmex_not_me(text),
  public.kalmex_notice_context(uuid),
  public.kalmex_open_item_claim(uuid,uuid,uuid,text),
  public.kalmex_open_item_rows(uuid,uuid),
  public.kalmex_open_items(uuid),
  public.kalmex_open_items_delivery(uuid,uuid,uuid,text),
  public.kalmex_pause_name(uuid),
  public.kalmex_pick_model(uuid,uuid,text,text,text),
  public.kalmex_picture_transcription_release(uuid,uuid,uuid),
  public.kalmex_profile_save(uuid,jsonb),
  public.kalmex_queue_recovery_alert(text,text,uuid,text),
  public.kalmex_rate_hit(uuid,integer),
  public.kalmex_recover_document(uuid,uuid,boolean),
  public.kalmex_register_device(text,text,text),
  public.kalmex_rename_workspace(uuid,text),
  public.kalmex_request_answer(uuid,uuid,jsonb),
  public.kalmex_request_begin(uuid,uuid,uuid,text,text,uuid),
  public.kalmex_request_fail(uuid,uuid,jsonb),
  public.kalmex_request_fail(uuid,uuid,jsonb,uuid),
  public.kalmex_request_live(uuid,uuid,text,text,text),
  public.kalmex_request_live(uuid,uuid,text,text,text,uuid,integer),
  public.kalmex_request_note_v2(uuid,uuid,uuid,text,jsonb,uuid),
  public.kalmex_request_outcome_v4(uuid,uuid,jsonb,uuid),
  public.kalmex_request_output_put(uuid,uuid,jsonb),
  public.kalmex_request_routing_add(uuid,uuid,jsonb),
  public.kalmex_restore_workspace(uuid),
  public.kalmex_save_recovery_codes(text[]),
  public.kalmex_save_spend_cap(uuid,numeric),
  public.kalmex_security_account_hit(),
  public.kalmex_session_touch(),
  public.kalmex_sign_in_state(uuid),
  public.kalmex_sign_up_open(),
  public.kalmex_usage_account_total(text,date,date),
  public.kalmex_usage_bounds(uuid,text,date,date),
  public.kalmex_usage_business_figures_v2(uuid,text,date,date),
  public.kalmex_usage_figures_v2(uuid,text,date,date),
  public.kalmex_usage_open_charges(uuid,text,date,date),
  public.kalmex_usage_summary(uuid,numeric),
  public.kalmex_use_recovery_code(text),
  public.kalmex_use_recovery_code_counted(text),
  public.kalmex_use_workspace(uuid),
  public.kalmex_vault_put(uuid,text,text,text,text,text,text),
  public.kalmex_whoami(uuid),
  public.kalmex_words_shown(uuid,jsonb),
  public.kalmex_worker_settings(uuid),
  public.kalmex_workspace_members(uuid)
  to authenticated;
grant execute on routine
  kalmex_private.announce_access_change(),
  kalmex_private.current_session_id(),
  kalmex_private.keep_an_owner(),
  kalmex_private.profile_before_write(),
  kalmex_private.profile_services_current(jsonb),
  kalmex_private.workspace_name_unique(),
  public.kalmex_chat_directory_from_session(),
  public.kalmex_chat_directory_from_turn()
  to public;
grant execute on routine
  kalmex_private.all_my_workspaces(),
  kalmex_private.chats_readable_by(uuid,uuid),
  kalmex_private.current_session_id(),
  kalmex_private.fact_forget_open(uuid,uuid),
  kalmex_private.fact_hidden_sources(boolean),
  kalmex_private.fact_trash_hidden(uuid,uuid,uuid),
  kalmex_private.job_context_chat(jsonb),
  kalmex_private.kalmex_ai_models_store(uuid,text,jsonb),
  kalmex_private.kalmex_ai_request_record(uuid,jsonb),
  kalmex_private.kalmex_chat_release_turns(uuid,uuid),
  kalmex_private.kalmex_chat_result_share(uuid,uuid,boolean),
  kalmex_private.kalmex_chat_share(uuid,uuid,boolean),
  kalmex_private.kalmex_rate_hit(uuid,integer),
  kalmex_private.kalmex_usage_summary(uuid,numeric),
  kalmex_private.kalmex_vault_put(uuid,text,text,text,text,text,text),
  kalmex_private.kalmex_vault_values(uuid,text[]),
  kalmex_private.local_day(timestamp with time zone,text),
  kalmex_private.model_chat_author(uuid,uuid),
  kalmex_private.my_admin_workspace_people(),
  kalmex_private.my_admin_workspaces(),
  kalmex_private.my_role(uuid),
  kalmex_private.my_workspaces(),
  kalmex_private.own_chats(),
  kalmex_private.readable_chats(),
  kalmex_private.removing_words(),
  kalmex_private.requested_workspace(),
  kalmex_private.require_admin(uuid),
  kalmex_private.require_chat_access(uuid,text,uuid),
  kalmex_private.require_ids_in_workspace(uuid,text,text,text[]),
  kalmex_private.require_ids_present(uuid,text[],text[],text[]),
  kalmex_private.require_role(uuid,text),
  kalmex_private.require_workspace_access(uuid),
  kalmex_private.reserve_kalmex_usage(uuid,uuid,text,text,text,text,text,boolean,numeric,numeric,numeric,integer,integer),
  kalmex_private.role_rank(text),
  kalmex_private.second_step_ok(uuid,text),
  kalmex_private.sees_business_totals(uuid),
  kalmex_private.session_active(uuid,text),
  kalmex_private.signed_in_person(),
  kalmex_private.trusted_caller(),
  kalmex_private.turn_session_ended(uuid,uuid),
  kalmex_private.usage_tag_ref(text,text),
  kalmex_private.workspace_zone(uuid),
  public.claim_kalmex_job_fair(text,text[],integer),
  public.enqueue_kalmex_scheduled_jobs(jsonb),
  public.expire_kalmex_usage(integer),
  public.kalmex_account_mail_done(uuid),
  public.kalmex_account_mail_link(uuid,text),
  public.kalmex_account_mail_take(),
  public.kalmex_action_facts(uuid,uuid[],boolean),
  public.kalmex_action_visit(uuid,timestamp with time zone),
  public.kalmex_actions_registry_v4(uuid,timestamp with time zone,timestamp with time zone,integer,jsonb,boolean,uuid[]),
  public.kalmex_agent_receipt_record(uuid,uuid,uuid,uuid,uuid,text,jsonb),
  public.kalmex_ai_health_set(uuid,text,text),
  public.kalmex_ai_models_store(uuid,text,jsonb),
  public.kalmex_ai_request_record(uuid,jsonb),
  public.kalmex_alert_throttle_take(uuid,text),
  public.kalmex_brain_stats(uuid,date,date),
  public.kalmex_business_pause(uuid,boolean),
  public.kalmex_chat_approval_decide(uuid,uuid,uuid,boolean,uuid),
  public.kalmex_chat_approval_finish(uuid,uuid,uuid,boolean,jsonb,text),
  public.kalmex_chat_approval_propose_v2(uuid,uuid,uuid,text,text,text,jsonb,integer),
  public.kalmex_chat_context(uuid,uuid),
  public.kalmex_chat_directory_from_session(),
  public.kalmex_chat_directory_from_turn(),
  public.kalmex_chat_erase(uuid,uuid),
  public.kalmex_chat_erase_due(uuid),
  public.kalmex_chat_erase_file_status(uuid),
  public.kalmex_chat_page(uuid,text,uuid,integer,integer),
  public.kalmex_chat_read(uuid,uuid),
  public.kalmex_chat_release_turns(uuid,uuid),
  public.kalmex_chat_rename(uuid,uuid,text),
  public.kalmex_chat_restore(uuid,uuid),
  public.kalmex_chat_result_share(uuid,uuid,boolean),
  public.kalmex_chat_rows_for_model(uuid,uuid,integer,bigint,bigint),
  public.kalmex_chat_session_list(uuid),
  public.kalmex_chat_share(uuid,uuid,boolean),
  public.kalmex_chat_trash(uuid,uuid),
  public.kalmex_chat_trash_list(uuid),
  public.kalmex_check_worker(uuid),
  public.kalmex_connection_begin(uuid,text,text,text[],text[],text,uuid,text),
  public.kalmex_connection_claim(uuid,text),
  public.kalmex_connection_complete(uuid,uuid,uuid,text,text,text[],text,text,timestamp with time zone,text,text,text,text,text,text),
  public.kalmex_connection_lease(uuid,uuid,uuid,integer),
  public.kalmex_connection_may_change(uuid,uuid),
  public.kalmex_connection_remove(uuid,uuid),
  public.kalmex_connection_rename(uuid,uuid,text),
  public.kalmex_connection_scope_lost(uuid,uuid,integer,text[]),
  public.kalmex_connection_set_status(uuid,uuid,uuid,text,text,text),
  public.kalmex_connection_shared(uuid,uuid),
  public.kalmex_connection_store_access(uuid,uuid,uuid,text,text,text,timestamp with time zone,text,text,text),
  public.kalmex_connections_owner_look(uuid),
  public.kalmex_create_first_workspace(text),
  public.kalmex_create_workspace(text),
  public.kalmex_create_workspace_with_settings(text,boolean,jsonb),
  public.kalmex_deck_reads_purge(),
  public.kalmex_delete_workspace(uuid,text),
  public.kalmex_deleted_documents(uuid),
  public.kalmex_deleted_workspaces(),
  public.kalmex_end_sign_in(uuid),
  public.kalmex_fact_confirm(uuid,uuid),
  public.kalmex_fact_correct(uuid,uuid,text,date,date),
  public.kalmex_fact_forget_begin(uuid,uuid),
  public.kalmex_fact_forget_facts(uuid,uuid),
  public.kalmex_fact_forget_finish(uuid,uuid),
  public.kalmex_fact_read_v3(uuid,text[],uuid[],text),
  public.kalmex_fact_remember(uuid,uuid,jsonb),
  public.kalmex_fact_remember_v2(uuid,uuid,jsonb),
  public.kalmex_fact_undo(uuid,uuid),
  public.kalmex_flags_snapshot(),
  public.kalmex_forget_abort(uuid,uuid),
  public.kalmex_forget_hide(uuid,uuid,jsonb),
  public.kalmex_forget_scan_close(uuid,uuid),
  public.kalmex_forget_scan_page_v2(uuid,uuid,uuid,integer),
  public.kalmex_front_beat(uuid,uuid,uuid,boolean),
  public.kalmex_front_begin(uuid,uuid,uuid,text,text,uuid,jsonb,text,uuid,numeric),
  public.kalmex_front_release(uuid,uuid,uuid,text),
  public.kalmex_list_workspaces(),
  public.kalmex_live_marks(jsonb),
  public.kalmex_live_marks(jsonb,uuid[],bigint),
  public.kalmex_live_notes_purge(integer),
  public.kalmex_live_sign_ins(uuid[]),
  public.kalmex_mind_action_again(uuid,uuid,text),
  public.kalmex_mind_action_change(uuid,uuid,text,text),
  public.kalmex_mind_action_event(uuid,uuid,text,jsonb,uuid),
  public.kalmex_mind_action_takeover(uuid,uuid),
  public.kalmex_mind_action_undone(uuid,uuid),
  public.kalmex_mind_answered(uuid,uuid,uuid),
  public.kalmex_mind_card_closed(uuid,uuid),
  public.kalmex_mind_document(uuid,uuid,uuid,text,text),
  public.kalmex_mind_facts_back(uuid,uuid,uuid[]),
  public.kalmex_mind_job_end(uuid,uuid,uuid,text,jsonb),
  public.kalmex_mind_job_holds(uuid,uuid,uuid),
  public.kalmex_mind_job_key(uuid,uuid,jsonb),
  public.kalmex_mind_job_limit(uuid,uuid),
  public.kalmex_mind_jobs_left(),
  public.kalmex_mind_keep(uuid,uuid,text,jsonb),
  public.kalmex_mind_used(uuid,uuid,uuid[]),
  public.kalmex_model_choice_inputs(uuid,text,uuid,text[]),
  public.kalmex_model_measurements(uuid),
  public.kalmex_model_retired_move_v2(uuid),
  public.kalmex_model_visible_ids(uuid,text,uuid[]),
  public.kalmex_my_sign_ins(),
  public.kalmex_not_me(text),
  public.kalmex_notice_context(uuid),
  public.kalmex_operator_audit(text,text),
  public.kalmex_password_state(text,boolean,boolean),
  public.kalmex_pause_name(uuid),
  public.kalmex_pick_model(uuid,uuid,text,text,text),
  public.kalmex_picture_transcription_put(uuid,uuid,uuid,text,text,uuid,uuid,text),
  public.kalmex_picture_transcription_release(uuid,uuid,uuid),
  public.kalmex_profile_save(uuid,jsonb),
  public.kalmex_queue_recovery_alert(text,text,uuid,text),
  public.kalmex_queue_sign_in_alert(uuid,text,boolean),
  public.kalmex_rate_hit(uuid,integer),
  public.kalmex_recover_document(uuid,uuid,boolean),
  public.kalmex_recovery_expire(uuid),
  public.kalmex_register_device(text,text,text),
  public.kalmex_rename_workspace(uuid,text),
  public.kalmex_report_worker_settings(text,text[]),
  public.kalmex_request_answer(uuid,uuid,jsonb),
  public.kalmex_request_begin(uuid,uuid,uuid,text,text,uuid),
  public.kalmex_request_fail(uuid,uuid,jsonb),
  public.kalmex_request_fail(uuid,uuid,jsonb,uuid),
  public.kalmex_request_live(uuid,uuid,text,text,text),
  public.kalmex_request_live(uuid,uuid,text,text,text,uuid,integer),
  public.kalmex_request_note_v2(uuid,uuid,uuid,text,jsonb,uuid),
  public.kalmex_request_outcome_v4(uuid,uuid,jsonb,uuid),
  public.kalmex_request_output_put(uuid,uuid,jsonb),
  public.kalmex_request_receipt_record(uuid,uuid,uuid,uuid,uuid,text,jsonb),
  public.kalmex_request_routing_add(uuid,uuid,jsonb),
  public.kalmex_restore_workspace(uuid),
  public.kalmex_save_recovery_codes(text[]),
  public.kalmex_save_spend_cap(uuid,numeric),
  public.kalmex_security_account_hit(),
  public.kalmex_security_rate_hit(text),
  public.kalmex_session_touch(),
  public.kalmex_sign_in_state(uuid),
  public.kalmex_sign_ins_to_tell(integer,integer),
  public.kalmex_sign_up_open(),
  public.kalmex_task_entries_due(integer,boolean),
  public.kalmex_task_entry_add(uuid,uuid,uuid,uuid,text,text,jsonb,integer,text),
  public.kalmex_task_entry_ask(uuid,uuid,uuid,text,text,integer,text),
  public.kalmex_task_entry_end(uuid,uuid,uuid,text,text,jsonb,text,uuid),
  public.kalmex_usage_account_total(text,date,date),
  public.kalmex_usage_bounds(uuid,text,date,date),
  public.kalmex_usage_business_figures_v2(uuid,text,date,date),
  public.kalmex_usage_figures_v2(uuid,text,date,date),
  public.kalmex_usage_open_charges(uuid,text,date,date),
  public.kalmex_usage_summary(uuid,numeric),
  public.kalmex_use_recovery_code(text),
  public.kalmex_use_recovery_code_counted(text),
  public.kalmex_use_workspace(uuid),
  public.kalmex_vault_put(uuid,text,text,text,text,text,text),
  public.kalmex_vault_values(uuid,text[]),
  public.kalmex_whoami(uuid),
  public.kalmex_words_shown(uuid,jsonb),
  public.kalmex_work_sweep_v2(boolean,boolean),
  public.kalmex_worker_heartbeat(text,text,text,timestamp with time zone,bigint),
  public.kalmex_worker_settings(uuid),
  public.kalmex_worker_status(integer),
  public.kalmex_worker_tick(text,text[],integer,boolean,integer,text,text,timestamp with time zone,bigint,text[]),
  public.kalmex_workspace_members(uuid),
  public.prune_kalmex_rate_counts(integer),
  public.record_kalmex_system_usage(uuid,text,text,text,numeric,text,jsonb,text,boolean),
  public.release_kalmex_job(uuid,text),
  public.requeue_stale_kalmex_jobs(integer,integer),
  public.reserve_kalmex_usage(uuid,uuid,text,text,text,text,text,boolean,numeric,numeric,numeric,integer,integer),
  public.retry_kalmex_job(uuid,text,text,integer,boolean,integer,boolean),
  public.settle_kalmex_usage(uuid,uuid,numeric,text,jsonb,jsonb,text,text,uuid)
  to service_role;
grant execute on routine
  kalmex_private.sign_in_try_hook(jsonb)
  to supabase_auth_admin;
grant insert (modes, paused, user_id), update (modes, paused) on table public.kalmex_agent_settings to authenticated;
grant select (claimed_at, connection_id, created_at, expires_at, finished_at, id, label, login_hint, outcome, person_id, provider, scopes, services, user_id) on table public.kalmex_connection_attempts to authenticated;
grant insert (ciphertext, key_id, nonce, person_id, updated_at, user_id), update (ciphertext, key_id, nonce, updated_at) on table public.kalmex_local_model_keys to authenticated;
grant insert (address, chat_on, check_pass, check_run, cloud_fallback, jobs, model, person_id, updated_at, user_id), update (address, chat_on, check_pass, check_run, cloud_fallback, jobs, model, updated_at) on table public.kalmex_local_models to authenticated;
grant insert (author_id, conversation_id, goal, id, known, limit_usd, request_id, steps, title, user_id), update (changes, flow, found, lease_until, result, revision, seen_at, state, updated_at, waiting, worker) on table public.kalmex_mind_jobs to authenticated;
grant update (seen_at) on table public.kalmex_model_moves to authenticated;
grant insert (chat_id, kind, level, model, person_id, user_id), update (model) on table public.kalmex_model_settings to authenticated;
grant select (created_at, hint, id, key_id, name, status, updated_at, updated_by, user_id) on table public.workspace_secrets to authenticated;

alter default privileges in schema public revoke all on tables from anon, authenticated, service_role;
alter default privileges in schema public grant references, trigger on tables to anon;
alter default privileges in schema public grant references, trigger on tables to authenticated;
alter default privileges in schema public grant delete, insert, references, select, trigger, truncate, update on tables to service_role;
alter default privileges in schema public revoke all on sequences from anon, authenticated, service_role;
alter default privileges in schema public grant select, update, usage on sequences to service_role;
alter default privileges in schema public revoke all on functions from anon, authenticated, service_role;
alter default privileges in schema public grant execute on functions to service_role;

create policy source_files_add on storage.objects as restrictive for insert to authenticated
  with check (((bucket_id <> 'kalmex-work-private'::text) OR ((storage.foldername(name))[1] IS DISTINCT FROM 'sources'::text) OR kalmex_private.own_source_file(name, false)));
create policy source_files_change on storage.objects as restrictive for update to authenticated
  using (((bucket_id <> 'kalmex-work-private'::text) OR ((storage.foldername(name))[1] IS DISTINCT FROM 'sources'::text) OR kalmex_private.own_source_file(name, true)))
  with check (((bucket_id <> 'kalmex-work-private'::text) OR ((storage.foldername(name))[1] IS DISTINCT FROM 'sources'::text) OR kalmex_private.own_source_file(name, true)));
create policy source_files_read on storage.objects as restrictive for select to authenticated
  using (((bucket_id <> 'kalmex-work-private'::text) OR ((storage.foldername(name))[1] IS DISTINCT FROM 'sources'::text) OR kalmex_private.may_read_source_file(name)));
create policy source_files_remove on storage.objects as restrictive for delete to authenticated
  using (((bucket_id <> 'kalmex-work-private'::text) OR ((storage.foldername(name))[1] IS DISTINCT FROM 'sources'::text) OR kalmex_private.own_source_file(name, true)));
create policy workspace_files on storage.objects as permissive for all to authenticated
  using (((bucket_id = 'kalmex-work-private'::text) AND ((storage.foldername(name))[1] = ANY (ARRAY['email-images'::text, 'sources'::text])) AND ((storage.foldername(name))[2] IN ( SELECT (w.w)::text AS w
   FROM kalmex_private.my_workspaces() w(w)))))
  with check (((bucket_id = 'kalmex-work-private'::text) AND ((storage.foldername(name))[1] = ANY (ARRAY['email-images'::text, 'sources'::text])) AND ((storage.foldername(name))[2] IN ( SELECT (w.w)::text AS w
   FROM kalmex_private.my_workspaces() w(w)))));

CREATE TRIGGER kalmex_note_address_change AFTER UPDATE OF email ON auth.users FOR EACH ROW WHEN ((lower((old.email)::text) IS DISTINCT FROM lower((new.email)::text))) EXECUTE FUNCTION kalmex_private.note_address_change();
CREATE TRIGGER kalmex_one_account_only BEFORE INSERT ON auth.users FOR EACH ROW EXECUTE FUNCTION kalmex_private.one_account_only();

insert into kalmex_private.front_settings (id, trip_ceiling_usd, models, lease_seconds) values
  ('true', '5.00', '{claude-opus-5-5,claude-sonnet-5-5,claude-haiku-5-5,claude-fable-5-1,claude-fable-5-2,claude-opus-4-5,gpt-6-astra,gpt-6.1-sol,gpt-6-luna,gemini-3.8-flash,gemini-3.5-flash-lite,gpt-6.3-astra,gpt-6.2-sol,gpt-6.1-terra,gemini-4-hydrogen,gemini-4-carbon,gemini-4-neon,claude-opus-5-6,claude-sonnet-5-6,gpt-6.2-astra,gemini-helium}', '30');

insert into kalmex_private.live_kinds (kind, audience, blind) values
  ('actions.done', 'chat', null),
  ('actions.waiting', 'chat', null),
  ('chats.chats', 'chat', null),
  ('chats.requests', 'chat', null),
  ('connections.keys', 'business', null),
  ('costs.cap', 'business', null),
  ('costs.charges', 'chat', 'admins'),
  ('deck.reads', 'owners', null),
  ('results.results', 'chat', null),
  ('settings.permissions', 'business', null),
  ('team.members', 'business', null),
  ('work.items', 'chat', 'admins');

insert into kalmex_private.live_sources (source, kind, ref, chat) values
  ('action.changed', 'actions.done', 'data.action_id', 'conversation_id'),
  ('action.changed', 'actions.waiting', 'data.action_id', 'conversation_id'),
  ('action.opened', 'actions.waiting', 'data.action_id', 'conversation_id'),
  ('ai_provider_health', 'connections.keys', null, null),
  ('kalmex_agent_settings', 'settings.permissions', 'user_id', null),
  ('kalmex_chat_directory', 'chats.chats', 'id', 'id'),
  ('kalmex_chat_trash', 'actions.waiting', 'chat_id', 'chat_id'),
  ('kalmex_chat_trash', 'chats.chats', 'chat_id', 'chat_id'),
  ('kalmex_chat_trash', 'work.items', 'chat_id', 'chat_id'),
  ('kalmex_deck_reads', 'deck.reads', null, null),
  ('kalmex_local_models', 'connections.keys', null, null),
  ('kalmex_mind_jobs', 'work.items', 'id', 'conversation_id'),
  ('kalmex_spend_caps', 'costs.cap', null, null),
  ('memory.hidden', 'actions.waiting', 'conversation_id', 'conversation_id'),
  ('memory.hidden', 'chats.chats', 'conversation_id', 'conversation_id'),
  ('memory.hidden', 'work.items', 'conversation_id', 'conversation_id'),
  ('output.added', 'results.results', 'data.output_id', 'conversation_id'),
  ('receipt.recorded', 'actions.done', 'data.receipt_id', 'conversation_id'),
  ('request.charged', 'costs.charges', 'request_id', 'conversation_id'),
  ('request.received', 'chats.requests', 'request_id', 'conversation_id'),
  ('workspace_members', 'team.members', 'user_id', null),
  ('workspace_secrets', 'connections.keys', null, null);

insert into kalmex_private.provider_prefixes (prefix, provider) values
  ('claude-', 'anthropic'),
  ('gemini-', 'google'),
  ('gpt-', 'openai');

insert into kalmex_private.word_places (schema_name, table_name, columns, chat, request) values
  ('public', 'kalmex_agent_receipts', '{action,summary,part,detail}', 't.conversation_id::text', 'coalesce(t.request_id, t.turn_id)::text'),
  ('public', 'kalmex_chat_approvals', '{title,summary,payload,result,error}', 't.conversation_id::text', 'coalesce(t.request_id, t.turn_id)::text'),
  ('public', 'kalmex_chat_directory', '{title}', 't.id::text', 't.title_source_turn_id::text'),
  ('public', 'kalmex_chat_results', '{title,answer,inputs,details}', 't.conversation_id::text', '(select j.context ->> ''turn_id'' from public.kalmex_jobs j where j.id = t.job_id)'),
  ('public', 'kalmex_chat_turns', '{message,reply,partial_reply,metrics}', 't.conversation_id::text', 't.id::text'),
  ('public', 'kalmex_jobs', '{request,context,result,failure_reason,last_error,paused_reason}', 't.context ->> ''conversation_id''', 't.context ->> ''turn_id'''),
  ('public', 'kalmex_mind_jobs', '{title,goal,known,steps,changes,found,result,flow}', 't.conversation_id::text', 't.request_id::text'),
  ('public', 'kalmex_request_answers', '{text,form,cannot,notes,links,option}', 't.conversation_id::text', 't.request_id::text'),
  ('public', 'kalmex_request_events', '{data}', 't.conversation_id::text', 't.request_id::text'),
  ('public', 'kalmex_request_outputs', '{title}', 't.conversation_id::text', 't.request_id::text'),
  ('public', 'kalmex_request_reads', '{content}', 't.conversation_id::text', 't.request_id::text'),
  ('public', 'kalmex_requests', '{message,live_text}', 't.conversation_id::text', 't.id::text');

select kalmex_private.refresh_zone_names();

insert into public.kalmex_feature_flags (key, description, enabled, everyone) values
  ('agent_page_reading', 'Kalmex opens and reads web pages. It needs the web search.', 'true', 'true'),
  ('agent_web_search', 'Kalmex searches the web.', 'true', 'true'),
  ('connections', 'Gmail and Google Calendar can be connected and used.', 'true', 'true'),
  ('soft_delete', 'A deleted item can be brought back for 30 days.', 'true', 'true');

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types) values
  ('kalmex-work-private', 'kalmex-work-private', 'false', '12582912', '{application/json,application/pdf,text/plain,text/csv,image/jpeg,image/png,image/webp}')
  on conflict do nothing;
