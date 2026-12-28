"""A tool looks at everything and changes nothing by itself.

The client a tool of the loop is given only reads: `ctx.client` is this Database, wherever the tool takes it, into a thread or a task that
outlives it. What a tool wants to change goes through `actions.ask`, which shows a card or, where the person set it so, does it at once, or
through `actions.by_words` for the few things that need no card. Only these two take the client that writes (`writing`), and nobody in
this folder takes a database of its own (backend/tests/test_mind_door.py). So a tool that somebody adds and forgets to ask in can not act:
its first write fails.

This holds for the database and its files. A tool that calls another service itself is not seen here: such a call belongs behind the card too.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

WRITES = ('insert', 'update', 'upsert', 'delete')
FILES = ('download', 'create_signed_url', 'list')           # what may be done with a file

# The functions of the database that only read, by its own word (stable): a tool may call them.
READS = frozenset({
    'kalmex_action_facts', 'kalmex_actions_registry_v4', 'kalmex_brain_stats', 'kalmex_chat_context', 'kalmex_chat_erase_due',
    'kalmex_chat_page', 'kalmex_chat_read', 'kalmex_chat_research_for_model', 'kalmex_chat_rows_for_model',
    'kalmex_chat_trash_list', 'kalmex_check_worker', 'kalmex_connection_may_change', 'kalmex_connection_shared',
    'kalmex_connections_owner_look', 'kalmex_fact_copy_counts', 'kalmex_fact_forget_facts', 'kalmex_flags_snapshot',
    'kalmex_forget_scan_page', 'kalmex_forget_scan_page_v2', 'kalmex_list_workspaces', 'kalmex_live_marks',
    'kalmex_metric_count', 'kalmex_model_choice_inputs', 'kalmex_model_measurements', 'kalmex_model_visible_ids',
    'kalmex_open_item_rows', 'kalmex_open_items', 'kalmex_outbox_due', 'kalmex_pause_name', 'kalmex_push_targets', 'kalmex_sign_ins_to_tell',
    'kalmex_usage_bounds', 'kalmex_usage_figures_v2', 'kalmex_usage_open_charges', 'kalmex_usage_summary',
    'kalmex_usage_totals', 'kalmex_vault_values', 'kalmex_week_metric_count', 'kalmex_whoami', 'kalmex_words_shown',
    'kalmex_work_registry_for_model_v2', 'kalmex_work_registry_v2', 'kalmex_work_settled_charges', 'kalmex_worker_settings',
    'kalmex_worker_status', 'kalmex_workspace_invites', 'kalmex_workspace_members', 'kalmex_workspace_owner_emails',
})
# What a tool may call or write without asking although it is not marked so, and why nobody has to be asked; nothing of it is ever
# deleted. A part added to Kalmex names its own functions here once, at start, those that only read as well:
# `door.KEEPS['its_function'] = 'why'`.
KEEPS = {
    'kalmex_fact_read_v3': 'it reads the saved facts, under a lock that keeps a forget out meanwhile',
    'kalmex_mind_document': 'a document the answer makes: it is shown under it and in History, and goes nowhere',
    'kalmex_mail_drafts': 'a mail as it is written here, shown under the answer: nobody gets it, and Gmail does not know it, before its card',
    'kalmex_research_keep': 'what a search found, kept beside the answer that stands on it',
    'kalmex_picture_transcription_put': 'the words read in a picture, kept so that it is read and paid once',
    'kalmex_picture_transcription_release': 'a read of a picture that failed lets the next one begin',
}


class NotAsked(RuntimeError):
    """A tool tried to change something without a card."""


def _refuse(what: str):
    logger.error('a tool may not change %s without asking', what)
    raise NotAsked(what)


class _Table:
    def __init__(self, table, name: str):
        self._table, self._name = table, name

    def __getattr__(self, what: str):
        if what in WRITES and (what == 'delete' or self._name not in KEEPS):
            _refuse(f'{self._name} ({what})')
        return getattr(self._table, what)


class _Bucket:
    def __init__(self, bucket):
        self._bucket = bucket

    def __getattr__(self, what: str):
        return getattr(self._bucket, what) if what in FILES else _refuse(f'a file ({what})')


class _Files:
    def __init__(self, storage):
        self._storage = storage

    def from_(self, name: str):
        return _Bucket(self._storage.from_(name))


class Database:
    """The person's database as a tool has it."""

    def __init__(self, client):
        self._client = client

    @property
    def __class__(self):
        return type(self._client)

    def table(self, name: str):
        return _Table(self._client.table(name), name)

    def from_(self, name: str):
        return _Table(self._client.from_(name), name)

    def rpc(self, name: str, *args, **kwargs):
        if name not in READS and name not in KEEPS:
            _refuse(name)
        return self._client.rpc(name, *args, **kwargs)

    @property
    def storage(self):
        return _Files(self._client.storage)

    def __getattr__(self, what: str):                       # the sign-in, another schema, the layer below: no tool reads by them
        _refuse(f'the database by its {what}')


def database(client):
    return client if client is None or type(client) is Database else Database(client)


def writing(client):
    """The client that writes, for the two doors in actions.py."""
    return client._client if type(client) is Database else client


def keep_picture(ctx, name: str, data: bytes, mime: str) -> dict:
    """A picture the person asked for, kept with the answer that shows it: a new file in the person's own chat and its row. It
    changes nothing that is there and goes nowhere, so nobody has to be asked, as with a document (KEEPS). Only pictures.py uses it."""
    from services import chat_pictures
    return chat_pictures.keep_made(writing(ctx.client), ctx.workspace_id, ctx.conversation_id, ctx.request_id, name, data, mime)
