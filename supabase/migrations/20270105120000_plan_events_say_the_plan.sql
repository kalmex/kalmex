-- kalmex:reviewed Same signature and rights as 20270103120000; the event gives the live release the words of the plan it reads, up to the size events are held to. Nothing is written or removed.
-- The event of a plan leaves the plan to its own row (20270103120000), and the reader of that release puts it back. The
-- release before it reads the event alone: between this change of the database and the new release, and after a way back,
-- its card stood without a title, without steps and without the most it may cost. The event says the plan again whenever it
-- fits, and leaves it to the row only when it does not; the new reader takes both.
create or replace function kalmex_private.work_plan_data(p_plan uuid) returns jsonb
language sql stable security definer set search_path = '' as $$
  select x.head || case when pg_column_size(x.head || x.words) <= 24576 then x.words else '{}'::jsonb end
  from (select jsonb_build_object('work_item_id', p.work_item_id, 'plan_id', p.id, 'version', p.version, 'kind', p.kind,
      'cost', jsonb_build_object('low_usd', p.cost_low_usd, 'high_usd', p.cost_high_usd),
      'started_under_ask_amount', p.started_under_ask_amount, 'state', p.state, 'rule', p.rule,
      'decided_by', p.decided_by, 'decided_at', p.decided_at, 'approved_usd', p.approved_usd,
      'expires_at', p.expires_at, 'provisional', coalesce((p.estimate_inputs ->> 'provisional')::boolean, true),
      'author_id', w.author_id) as head,
    jsonb_build_object('plan', p.plan, 'counts', p.counts, 'reasons', p.reasons, 'charged', p.charged,
      'not_charged', p.not_charged, 'changed', p.changed, 'edit', p.edit, 'planning_usd', p.planning_usd,
      'spent_before_usd', p.spent_before_usd, 'refused_usd', p.refused_usd) as words
    from public.kalmex_work_plans p join public.kalmex_work_items w on w.id = p.work_item_id
    where p.id = p_plan) x
$$;
