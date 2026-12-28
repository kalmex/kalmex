-- kalmex:contract A narrowed read rule: a member no longer reads what a colleague's background job cost. The server adds up the business's money with its own functions, and shows a person only the rows this rule gives them.
-- What a charge paid for is named by its tag. Work of the whole business carries no tag at all; every tag names one
-- cause (a message, a receipt, a background job, a person) and is read only by a person who can read that cause. The
-- rule names the one shared case, so a kind of tag it does not know yet is nobody's to read.
alter policy workspace_rows_read on public.kalmex_usage_ledger
  using (user_id in (select kalmex_private.my_workspaces())
         and (build = ''
              or kalmex_private.usage_tag_ref(kalmex_usage_ledger.build, 'person') = (select kalmex_private.signed_in_person())
              or exists (select 1 from public.kalmex_chat_turns t
                         where t.id = kalmex_private.usage_tag_ref(kalmex_usage_ledger.build, 'turn')
                           and t.user_id = kalmex_usage_ledger.user_id)
              or exists (select 1 from public.kalmex_agent_receipts r
                         where r.id = kalmex_private.usage_tag_ref(kalmex_usage_ledger.build, 'receipt')
                           and r.user_id = kalmex_usage_ledger.user_id)
              or exists (select 1 from public.kalmex_jobs j
                         where j.id = kalmex_private.usage_tag_ref(kalmex_usage_ledger.build, 'job')
                           and j.user_id = kalmex_usage_ledger.user_id)
              or exists (select 1 from public.kalmex_mind_jobs m
                         where m.id = kalmex_private.usage_tag_ref(kalmex_usage_ledger.build, 'mind')
                           and m.user_id = kalmex_usage_ledger.user_id)));
