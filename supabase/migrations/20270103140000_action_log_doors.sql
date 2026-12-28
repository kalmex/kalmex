-- kalmex:reviewed The release on the test site (8f39431e3) ran 246 of its own database tests on this schema on 23 Dec 2026: signatures and rights are unchanged, no write is lost. The refused action keeps its event.
-- The Action log leads to the thing: a row names its message and has a key to read it again; what a fact is now, and what
-- the caller may still do with it, is read for the rows that are shown, after the list was cut. The log still holds no
-- words of a fact. The previous release reads kalmex_actions_registry_v3, which is untouched.

-- a refused save has no fact row: its message is the only thing it can lead to
alter table kalmex_private.action_events add column request_id uuid;
comment on column kalmex_private.action_events.request_id is
  'The message a refused save was asked in. Empty for every other kind: their own row names it.';

create or replace function kalmex_private.refused_action_event() returns trigger
language plpgsql security definer set search_path = '' as $$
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

create function kalmex_private.kalmex_actions_registry_v4(
  p_user uuid, p_from timestamptz, p_to timestamptz, p_limit integer, p_error_codes jsonb, p_for_model boolean, p_work_ids uuid[],
  p_keys uuid[])
returns jsonb language plpgsql stable security definer set search_path = '' as $$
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
  if p_work_ids is null and p_from is null and p_to is null then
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
  ), targets as (
    select w.id, w.request_id from public.kalmex_work_items w
    where w.user_id = p_user and w.id = any(p_work_ids)
      and w.conversation_id in (select id from readable)
  ), receipts as (
    select r.*, coalesce(r.updated_at, r.created_at) as happened,
           r.conversation_id in (select id from readable) as can_read,
           r.status not in ('waiting_approval', 'running', 'paused', 'asked') as closed
    from public.kalmex_agent_receipts r
    where r.user_id = p_user
      and (v_admin or r.conversation_id in (select id from readable))
      and (r.kind in ('send', 'post', 'pay', 'money', 'record', 'schedule', 'delete', 'notify', 'background')
           or (r.kind = 'draft' and r.detail ? 'saved_to'))
      and (p_work_ids is null or r.work_item_id in (select id from targets)
           or r.request_id in (select request_id from targets))
      -- background work that has its work item is that item's row, not a second one
      and not (r.kind = 'background' and exists (
        select 1 from public.kalmex_work_items w
        where w.user_id = p_user and ((r.request_id is not null and w.request_id = r.request_id)
                                      or (r.job_id is not null and w.job_id = r.job_id))))
  ), approvals as (
    select a.*, parent.request_id as parent_request,
           (parent.id is not null and (parent.reason_code = 'forgotten' or kalmex_private.work_model_hidden(parent))) as hidden,
           coalesce(a.decided_at, a.created_at) as happened,
           a.conversation_id in (select id from readable) as can_read
    from public.kalmex_chat_approvals a
    left join public.kalmex_work_items parent on parent.user_id = p_user
      and parent.conversation_id = a.conversation_id and parent.author_id = a.author_id
      and parent.id = case when a.payload ->> 'work_item_id' ~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
                           then (a.payload ->> 'work_item_id')::uuid end
    where a.user_id = p_user
      and (v_admin or a.conversation_id in (select id from readable))
      and a.status in ('pending', 'rejected', 'expired')
      and not exists (select 1 from public.kalmex_agent_receipts r where r.user_id = p_user and r.approval_id = a.id)
      and (p_work_ids is null or parent.id in (select id from targets))
  ), works as (
    select w.*, coalesce(w.finished_at, w.created_at) as happened,
           w.conversation_id in (select id from readable) as can_read
    from public.kalmex_work_items w
    where w.user_id = p_user
      and (v_admin or w.conversation_id in (select id from readable))
      and (p_work_ids is not null or w.executor = 'worker' or w.kind = 'long'
           or (w.state='done' and exists (select from kalmex_private.action_events e
               where e.user_id=w.user_id and e.kind='finished' and e.id=w.id))
           or w.request_id in (select request_key from attention))
      and (p_work_ids is null or w.id in (select id from targets))
  ), rows_all as (
    -- a receipt
    select case when r.approval_id is not null then 'a:' || r.approval_id::text
                when coalesce(r.work_item_id, r.request_id) is not null and r.detail ? 'content_hash'
                  then 'h:' || coalesce(r.work_item_id, r.request_id)::text || ':' || (r.detail ->> 'content_hash')
                else 'r:' || r.id::text end as dkey,
           1 as src_rank, r.closed, r.happened, r.id,
           r.can_read and not coalesce(v_for_model and (
             kalmex_private.model_request_hidden(p_user, coalesce(r.request_id, r.turn_id))
             or (r.turn_id is not null and kalmex_private.model_is_hidden(p_user, 'turn', r.turn_id))
             or exists (select 1 from public.kalmex_work_items w
                        where w.id = r.work_item_id and w.user_id = p_user
                          and (w.reason_code = 'forgotten' or kalmex_private.work_model_hidden(w)))), false) as words,
           case when r.work_item_id is not null then null
                when r.job_id is not null then 'job:' || r.job_id::text
                else 'receipt:' || r.id::text end as tag,
           null::uuid as work_request,
           coalesce((select w.request_id from public.kalmex_work_items w
                     where w.user_id = p_user and w.conversation_id = r.conversation_id and w.id = r.work_item_id),
                    r.request_id, r.turn_id, r.id) as request_key,
           jsonb_build_object('src', 'receipt', 'at', r.happened, 'kind', r.kind, 'status', r.status,
             'detail', jsonb_strip_nulls(jsonb_build_object('outcome', r.detail -> 'outcome',
               'reason_code', r.detail -> 'reason_code', 'tool', r.detail -> 'tool', 'receipt', case when r.detail ? 'receipt' then true end)),
             'has_job', r.job_id is not null, 'has_approval', r.approval_id is not null,
             'of_work', r.work_item_id is not null,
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
             'request_id', coalesce(r.request_id, r.turn_id), 'work_item_id', r.work_item_id,
             'author_id', r.author_id, 'action', r.action, 'summary', r.summary,
             'allowed_by', r.detail -> 'allowed_by',
             'mail_result', case when p_work_ids is not null and r.kind = 'send'
                and r.detail ->> 'mail_result' = 'true' and r.status in ('done', 'failed') then r.summary end)) as extra
    from receipts r
    union all
    -- an approval that was refused, expired or waits, with no receipt
    select 'a:' || a.id::text, 2, a.status <> 'pending', a.happened, a.id,
           a.can_read and not coalesce(v_for_model and (a.hidden or kalmex_private.model_request_hidden(p_user, a.parent_request)), false)
           and not coalesce(v_for_model and (a.turn_id is not null and (
             kalmex_private.model_request_hidden(p_user, a.turn_id) or kalmex_private.model_is_hidden(p_user, 'turn', a.turn_id))), false),
           null, null::uuid, coalesce(a.parent_request, a.turn_id, a.id),
           jsonb_build_object('src', 'approval', 'at', a.happened, 'kind', a.kind, 'status', a.status,
             'expires_at', a.expires_at, 'decided_at', a.decided_at),
           jsonb_strip_nulls(jsonb_build_object('id', a.id, 'conversation_id', a.conversation_id,
             'request_id', coalesce(a.parent_request, a.turn_id),
             'author_id', a.author_id, 'title', a.title, 'what', left((select v.what from (values
                 (1, a.payload -> 'content' ->> 'title'), (2, a.payload -> 'content' ->> 'name'),
                 (3, a.payload -> 'content' ->> 'subject'), (4, a.payload -> 'content' ->> 'summary')) v(n, what)
               where btrim(v.what) <> '' order by v.n limit 1), 200)))
    from approvals a
    union all
    -- a piece of background work
    select 'w:' || w.id::text, 0, w.state in ('done', 'stopped', 'failed'), w.happened, w.id,
           w.can_read and not coalesce(v_for_model and (w.reason_code = 'forgotten' or exists (
             select 1 from public.kalmex_work_items x where x.id = w.id and kalmex_private.work_model_hidden(x))), false),
           null, w.request_id, coalesce(w.request_id, w.id),
           jsonb_build_object('src', 'work', 'at', w.happened, 'kind', w.kind, 'state', w.state,
             'waiting_for', w.waiting_for, 'finished_at', w.finished_at, 'created_at', w.created_at),
           jsonb_strip_nulls(jsonb_build_object('id', w.id, 'conversation_id', w.conversation_id, 'request_id', w.request_id,
             'author_id', w.author_id, 'title', w.title, 'number', w.item_number))
    from works w
    union all
    select 'e:' || e.id::text, 1, true, e.happened, e.id,
           e.personal or e.conversation_id is null or e.conversation_id in (select id from readable),
           null, null::uuid, e.id,
           -- a save the person took back is told as that, not as something forgotten
           jsonb_build_object('src','event','at',e.happened,'kind',
             case when e.kind='forgotten' and exists (select from public.kalmex_stated_facts k
                    where k.id=e.fact_id and k.user_id=p_user and k.status='undone') then 'undone' else e.kind end,'status',
             case when e.kind='refused' then 'rejected' else 'done' end),
           jsonb_strip_nulls(jsonb_build_object('id',e.id,'author_id',e.author_id,'conversation_id',e.conversation_id,
             'request_id',e.request_id))
    from kalmex_private.action_events e
    where e.user_id=p_user and p_work_ids is null and e.kind not in ('finished','output')
      and case when e.personal then e.author_id=kalmex_private.signed_in_person()
               else v_admin or e.conversation_id in (select id from readable)
                    or (e.conversation_id is null and e.author_id=kalmex_private.signed_in_person()) end
    union all
    select 'o:' || o.id::text, 1, true, e.happened, o.id,
           o.conversation_id in (select id from readable)
              and not (v_for_model and kalmex_private.model_request_hidden(p_user,o.request_id)),
           null, null::uuid, o.request_id,
           jsonb_build_object('src','output','at',e.happened,'kind',o.kind,'status','done'),
           jsonb_build_object('id',o.id,'author_id',o.author_id,'conversation_id',o.conversation_id,'request_id',o.request_id,
             'summary',o.title)
    from public.kalmex_request_outputs o join kalmex_private.action_events e
      on e.user_id=o.user_id and e.id=o.id and e.kind='output'
    where o.user_id=p_user and (v_admin or o.conversation_id in (select id from readable))
      and (p_work_ids is null or o.work_item_id in (select id from targets))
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
           || coalesce(
                case when s.work_request is not null then
                  (select jsonb_build_object('cost', kalmex_private.settled_work_charges(p_user, s.work_request)))
                else
                  (select jsonb_build_object('cost', jsonb_strip_nulls(jsonb_build_object(
                     'cost_usd', c.cost, 'open', nullif(c.open_n, 0))))
                   from costs c where c.build = s.tag) end, '{}'::jsonb) as item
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

create function kalmex_private.same_words(p_a text, p_b text) returns boolean
language sql immutable set search_path = '' as $$
  select p_a is not null and p_b is not null
     and lower(btrim(regexp_replace(p_a, '\s+', ' ', 'g'))) = lower(btrim(regexp_replace(p_b, '\s+', ' ', 'g')))
$$;
revoke all on function kalmex_private.same_words(text, text) from public, anon, authenticated, service_role;

-- What the fact of each named log line is now, for the caller. Every right is the one the act itself asks:
-- fact_seen_by (who may see it), fact_may_change (undo, correct, forget, restore), the restore's own rule for a fact that
-- waited, and the author of the chat for Undo, whose route is the chat's own.
create function kalmex_private.kalmex_action_facts(p_user uuid, p_events uuid[], p_for_model boolean)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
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
    select l.*, (l.f).status as status, before.value as old_value, before.status as old_status,
           after.value as new_value, after.replaces_id as after_of,
           kalmex_private.fact_may_change(p_user, v_person, (l.f).id) as may,
           q.id as request, q.author_id as asked_by,
           (select m.turn_id from public.kalmex_turn_marks m
             where m.user_id = p_user and m.fact_id = (l.f).id and m.role = 'request' and m.kind = 'forgotten'
               and m.conversation_id in (select id from readable) order by m.at desc limit 1) as forget_request
    from lines l
    left join public.kalmex_stated_facts before on before.id = (l.f).replaces_id and before.user_id = p_user
      and kalmex_private.fact_seen_by(p_user, v_person, before)
    left join public.kalmex_stated_facts after on after.id = (l.f).replaced_by_id and after.user_id = p_user
      and kalmex_private.fact_seen_by(p_user, v_person, after)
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
      'value', case when r.state not in ('gone', 'forgotten') and not coalesce(p_for_model, false) then (r.f).value end,
      'old', case when r.state in ('saved', 'waits') and not coalesce(p_for_model, false) and r.old_status <> 'forgotten'
                    and not kalmex_private.same_words(r.old_value, (r.f).value) then r.old_value end,
      'now', case when r.state = 'changed' and not coalesce(p_for_model, false) then
               (select a.value from public.kalmex_stated_facts a
                 where a.user_id = p_user and a.status = 'active' and a.scope = (r.f).scope and a.subject = (r.f).subject
                   and a.person_id is not distinct from (r.f).person_id and kalmex_private.fact_seen_by(p_user, v_person, a)
                   and not kalmex_private.fact_forget_open(p_user, a.id)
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
revoke all on function kalmex_private.kalmex_action_facts(uuid, uuid[], boolean) from public, anon, authenticated;
revoke all on function kalmex_private.kalmex_actions_registry_v4(uuid, timestamptz, timestamptz, integer, jsonb, boolean, uuid[], uuid[])
  from public, anon, authenticated;
