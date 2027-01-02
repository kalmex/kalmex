"""Every column with text of a chat, and what happens to it when the chat is erased for good. A test holds the list to the database: a
new column of a table that belongs to a chat fails until it stands here.

    goes       the row goes with the chat
    wiped      the row stays, the text is emptied
    unlinked   the row stays, its pointer to the chat is cleared
    stays      no words of the chat, or something that outlives it
"""
COLUMNS = {
    'kalmex_private.action_events': dict(stays='kind'),      # one closed word for what happened
    'kalmex_private.answer_rule_keys': dict(stays='scope status style'),      # the key of an answer rule, kept with its fact
    'kalmex_private.chat_erase_files': dict(stays='path'),      # until the stored file is removed
    'kalmex_private.fact_trail': dict(goes='reader'),
    'kalmex_private.front_leases': dict(goes='holder'),
    'kalmex_private.front_released': dict(goes='holder'),
    'kalmex_private.mind_job_keys': dict(goes='sealed'),
    'kalmex_private.model_hidden': dict(goes='reader rule'),
    'kalmex_private.open_item_answers': dict(goes='item_kind'),
    'ai_request_log': dict(stays='chosen_by cost_basis error_kind feature job_type model model_version provider provider_request_id status'),      # what a call was, no text
    'kalmex_agent_receipts': dict(wiped='action detail part summary', stays='kind outcome_key status', unlinked='request_id turn_id'),
    'kalmex_chat_approvals': dict(goes='error kind payload result status summary title'),
    'kalmex_chat_blob_cleanup': dict(stays='path'),      # until the stored file is removed
    'kalmex_chat_directory': dict(goes='kind title'),
    'kalmex_chat_results': dict(stays='answer cost_basis details inputs kind ledger_table model provider title usage'),      # a saved document stays the business's
    'kalmex_chat_turns': dict(goes='message metrics partial_reply reply status'),
    'kalmex_conversation_sources': dict(goes='error mime name pages sha256 status'),
    'kalmex_jobs': dict(wiped='context failure_reason last_error paused_reason period request result schedule_key worker_id', stays='kind status'),
    'kalmex_mail_drafts': dict(goes='body last_sender saved saving sending sent'),
    'kalmex_mind_jobs': dict(goes='changes flow found goal known result state steps title waiting'),
    'kalmex_model_moves': dict(stays='kind level model provider'),      # the notice of a model that changed
    'kalmex_model_settings': dict(stays='kind level model'),      # the chat's model
    'kalmex_picture_transcriptions': dict(goes='kind label text'),
    'kalmex_request_answers': dict(goes='cannot form kind links notes option text written_by'),
    'kalmex_request_events': dict(goes='data type'),
    'kalmex_request_outputs': dict(goes='kind title'),
    'kalmex_request_reads': dict(goes='content part'),
    'kalmex_requests': dict(goes='basis failure live_part live_text message origin outcome routing state timing'),
    'kalmex_stated_facts': dict(stays='category forgotten_reason label scope source_kind stated_by_name stated_by_role status subject unconfirmed_reason value', wiped='source_quote', unlinked='source_thread_id source_turn_id'),      # a fact outlives the chat it was said in
    'kalmex_turn_marks': dict(goes='kind label role'),
    'kalmex_usage_ledger': dict(stays='basis build feature model provider reason receipt request_ref specialist status units'),      # what a call cost, no text
}


def listed(*what) -> set:
    """{(schema, table, column)} of these treatments; of all without one."""
    return {(*(table.split('.') if '.' in table else ('public', table)), column)
            for table, kinds in COLUMNS.items() for kind, columns in kinds.items() if not what or kind in what for column in columns.split()}
