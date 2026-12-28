-- kalmex:contract Only narrows tables this same release creates (kalmex_mail_drafts, kalmex_mind_jobs, kalmex_request_reads); no earlier release has ever written them.
-- kalmex:reviewed The release on the test site (8f39431e3) ran 246 of its own database tests on this schema on 23 Dec 2026: signatures and rights are unchanged, no write is lost. The check allows more parts; kalmex_mind_keep is new in this release.
-- The steps of an answer (backend/services/mind/flow.py): two more kinds of private reads in kalmex_request_reads.
-- 'flow': the steps of one answer, written once; 'wrong:<uuid>': a sentence of its author on one of them. The table's own
-- row rules hold for both: only the chat's author reads them, nobody while the chat is in the bin, and they go with a
-- forgotten message.
alter table public.kalmex_request_reads drop constraint kalmex_request_reads_part_check;
alter table public.kalmex_request_reads add constraint kalmex_request_reads_part_check
  check (part in ('work', 'answer', 'mind', 'mind_summary', 'flow') or part ~ '^wrong:[0-9a-f-]{36}$');

create or replace function public.kalmex_mind_keep(p_user uuid, p_request uuid, p_part text, p_content jsonb) returns boolean
language plpgsql security definer set search_path = '' as $$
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
end $$;
