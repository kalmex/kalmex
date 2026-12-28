-- kalmex:contract Only adds to tables this same release creates (kalmex_mind_jobs, word_places); no earlier release has ever read or written them.
-- kalmex:reviewed The table is new in this release: the live release does not know it. One column with an empty default, readable and writable by the row rule of its author.
-- The steps of a background job (backend/services/mind/flow.py), in the job's own row: its author's alone, by the row rule
-- the table already has. One chart for a job, also when it is stopped, goes on or its server restarts.
alter table public.kalmex_mind_jobs
  add column flow jsonb not null default '{}'
    check (jsonb_typeof(flow) = 'object' and pg_column_size(flow) <= 1000000);
grant update (flow) on public.kalmex_mind_jobs to authenticated;
update kalmex_private.word_places set columns = columns || '{flow}' where table_name = 'kalmex_mind_jobs';
insert into kalmex_private.chat_erase_sources (schema_name, table_name, column_name, treatment, reason)
values ('public', 'kalmex_mind_jobs', 'flow', 'D', 'Chat-owned row: removed with its request');
