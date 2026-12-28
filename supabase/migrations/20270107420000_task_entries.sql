-- kalmex:reviewed Three new triggers on tasks. The first keeps a person's own token from writing calendar_event_id: every other column is written as before, and the previous release, which wrote it after a card, then shows the switch as off; its next press finds the same entry at Google by its fixed id and adds none. The second only marks rows of the new table. The third refuses to give a task another id, which no release ever did. No other write is refused, no answer changes.
--
-- The entry of a task in a person's own calendar (services/task_calendar.py). One row for each person who put the task into
-- their calendar: which account of theirs holds it, its id there, and what Kalmex wrote last (`wrote`: title, day, time).
-- The server alone writes it, so nobody names an entry that Kalmex did not make. `asked` and `asked_until`: a press that is
-- on its way to Google, and until when nobody else may act on it; past that time the next look asks Google what became of it.
-- `line`: the key of the line in the Action log that is still open for it; it is closed before the row says the end, so a
-- stop in between loses no line.
-- The row outlives its task: a deleted task still has an entry to take out (`task_gone`, so a new task with the same id never
-- takes it over). `changed_by`: who changed or deleted the task last, when it was not the person whose calendar it is.
create table public.kalmex_task_entries (
  user_id uuid not null references public.workspaces(id) on delete cascade,
  task_id uuid not null,
  person_id uuid not null,
  connection_id uuid not null,
  account_id text not null check (char_length(account_id) between 1 and 200),
  event_id text not null check (event_id ~ '^[a-v0-9]{5,200}$'),
  link text check (char_length(link) <= 2000),
  wrote jsonb not null check (jsonb_typeof(wrote) = 'object'),
  asked text check (asked in ('add', 'out')),
  asked_until timestamptz,
  line text check (char_length(line) <= 200),
  tries integer not null default 0 check (tries >= 0),
  next_try timestamptz not null default now(),
  task_gone boolean not null default false,
  changed_by uuid,
  changed_name text check (char_length(changed_name) <= 200),
  created_at timestamptz not null default now(),
  primary key (user_id, task_id, person_id),
  foreign key (user_id, person_id) references public.workspace_members(workspace_id, user_id) on delete cascade
);
comment on table public.kalmex_task_entries is 'The entry of a task in one person''s calendar: read by that person, written by the server only (services/task_calendar.py).';
comment on column public.kalmex_task_entries.user_id is 'Tenant key: the workspace id.';
create index task_entries_by_person on public.kalmex_task_entries(user_id, person_id, created_at);
create index task_entries_by_try on public.kalmex_task_entries(next_try);
alter table public.kalmex_task_entries enable row level security;
revoke all on public.kalmex_task_entries from public, anon, authenticated, service_role;
grant select on public.kalmex_task_entries to authenticated, service_role;
create policy own_rows on public.kalmex_task_entries for select to authenticated using (
  person_id = (select auth.uid()) and user_id in (select kalmex_private.my_workspaces())
);
create trigger kalmex_keep_tenant_key before update on public.kalmex_task_entries
for each row when (old.user_id is not null and new.user_id is distinct from old.user_id)
execute function kalmex_private.keep_tenant_key();

-- tasks.calendar_event_id stays as a mark that a task has an entry (or, with a colon in it, the reference an earlier version
-- wrote). A person's own token cannot write it.
create function kalmex_private.task_entry_mark_is_the_servers() returns trigger
language plpgsql set search_path = '' as $$
begin
  if current_setting('role', true) in ('authenticated', 'anon') then
    new.calendar_event_id := case when tg_op = 'UPDATE' then old.calendar_event_id end;
  end if;
  return new;
end $$;
revoke all on function kalmex_private.task_entry_mark_is_the_servers() from public, anon, authenticated, service_role;
create trigger task_entry_mark before insert or update of calendar_event_id on public.tasks
  for each row execute function kalmex_private.task_entry_mark_is_the_servers();

-- Whoever changes or deletes a task, by whatever way: its entries are due. The one who changed it is served in their own
-- request; theirs is due a little later, for the case that request did not get through. Everybody else's is due in five
-- seconds, and more changes in that time move it no further: they are one write, of the last state.
create function kalmex_private.task_entries_due() returns trigger
language plpgsql security definer set search_path = '' as $$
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
revoke all on function kalmex_private.task_entries_due() from public, anon, authenticated, service_role;
create trigger task_entries_due after update of title, due_date, due_time, status on public.tasks
  for each row when ((old.title, old.due_date, old.due_time, old.status) is distinct from (new.title, new.due_date, new.due_time, new.status))
  execute function kalmex_private.task_entries_due();
create trigger task_entries_due_gone after delete on public.tasks
  for each row execute function kalmex_private.task_entries_due();

-- A task keeps its id: what hangs on it (its entry in a calendar) can not be given to another one.
create function kalmex_private.task_keeps_its_id() returns trigger
language plpgsql set search_path = '' as $$
begin
  raise exception 'a task keeps its id' using errcode = '42501';
end $$;
revoke all on function kalmex_private.task_keeps_its_id() from public, anon, authenticated, service_role;
create trigger task_keeps_its_id before update of id on public.tasks
  for each row when (new.id is distinct from old.id) execute function kalmex_private.task_keeps_its_id();

-- What a task says, in the shape of `wrote`.
create function kalmex_private.task_said(t public.tasks) returns jsonb
language sql immutable set search_path = '' as $$
  select jsonb_build_object('title', left(btrim(t.title, E' \t\n\r\f\x0b'), 200), 'day', t.due_date, 'time', nullif(left(t.due_time, 5), ''))
$$;
revoke all on function kalmex_private.task_said(public.tasks) from public, anon, authenticated, service_role;

-- Whether an entry does not say what its task says. Without a day the entry stays where it stands, and its name still follows.
create function kalmex_private.task_entry_behind(t public.tasks, p_wrote jsonb) returns boolean
language sql immutable set search_path = '' as $$
  select kalmex_private.task_said(t) ->> 'title' is distinct from p_wrote ->> 'title'
      or (t.due_date is not null and kalmex_private.task_said(t) is distinct from p_wrote)
$$;
revoke all on function kalmex_private.task_entry_behind(public.tasks, jsonb) from public, anon, authenticated, service_role;

-- A press puts the task into a calendar: the id is written down before Google is asked, by one of several presses, only into
-- an account the person connected themselves, and only while the task still says what was on the screen. false: not now.
create function public.kalmex_task_entry_add(p_user uuid, p_task uuid, p_person uuid, p_connection uuid, p_event text,
                                             p_instead text, p_said jsonb, p_seconds integer, p_line text) returns boolean
language plpgsql security definer set search_path = '' as $$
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

-- Before Google is asked to change an entry (`move`) or to take it out (`out`). false: somebody else is at it, or it is
-- another entry by now.
create function public.kalmex_task_entry_ask(p_user uuid, p_task uuid, p_person uuid, p_event text, p_what text, p_seconds integer,
                                             p_line text) returns boolean
language plpgsql security definer set search_path = '' as $$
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

-- What became of it. p_end: `on` it stands as `p_wrote`; `gone` it is out; `unsure` nobody knows
-- yet; `later` it stands as before and is tried again. Asked twice it says the same. false: this person has no such entry.
create function public.kalmex_task_entry_end(p_user uuid, p_task uuid, p_person uuid, p_event text, p_end text, p_wrote jsonb,
                                             p_link text, p_connection uuid) returns boolean
language plpgsql security definer set search_path = '' as $$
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

-- The entries that do not stand as their task does, of every business that is not deleted: the follower of the server takes them, each for a while,
-- and a try that comes to nothing waits twice as long as the one before (kalmex_task_entry_end), up to a day.
-- p_others: also what a colleague changed. Without it such an entry waits, and the owner's window says that it does not say what the task says.
create function public.kalmex_task_entries_due(p_limit integer, p_others boolean) returns jsonb
language plpgsql security definer set search_path = '' as $$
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

revoke all on function public.kalmex_task_entry_add(uuid, uuid, uuid, uuid, text, text, jsonb, integer, text) from public, anon, authenticated;
revoke all on function public.kalmex_task_entry_ask(uuid, uuid, uuid, text, text, integer, text) from public, anon, authenticated;
revoke all on function public.kalmex_task_entry_end(uuid, uuid, uuid, text, text, jsonb, text, uuid) from public, anon, authenticated;
revoke all on function public.kalmex_task_entries_due(integer, boolean) from public, anon, authenticated;
grant execute on function public.kalmex_task_entry_add(uuid, uuid, uuid, uuid, text, text, jsonb, integer, text) to service_role;
grant execute on function public.kalmex_task_entry_ask(uuid, uuid, uuid, text, text, integer, text) to service_role;
grant execute on function public.kalmex_task_entry_end(uuid, uuid, uuid, text, text, jsonb, text, uuid) to service_role;
grant execute on function public.kalmex_task_entries_due(integer, boolean) to service_role;
