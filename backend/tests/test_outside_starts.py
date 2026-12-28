"""S18 - HELD-ACTION-CARD fix round 2, rule 1: "outside text has entered" is a fact of the conversation.

Every way work starts from a conversation (services/agent/outside_starts.json) reads that fact through the one read
(services/agent/outside.py `of_conversation`) before it can act, in both runtimes. Each path is walked here through its
own entry point: a chat whose EARLIER turn (or request) read an outside e-mail (em-101, from Ruth); then the path starts
work that reads nothing itself and wants an automatic action (create_task, record mode automatic). It must wait on its
card; nothing runs. A path in the data with no walk here fails the first test.
"""
from __future__ import annotations


from services.agent import outside
from tests.test_held_action_card import _vault  # noqa: F401  (fixtures)

TASK = 'Call Ruth about the cabinet door'
RUTH = {'source': 'e-mail', 'from': 'ruth.bendavid@example.com'}


def _work_item(**extra):
    from tests.work_items import WORK_MODELS
    return {'models': WORK_MODELS, 'id': 'work', 'request_id': 'request', 'kind': 'quick', 'author_id': 'owner',
            'conversation_id': 'chat', 'title': 'Add the task', **extra}


def test_a_conversation_whose_mark_cannot_be_read_is_marked():
    class Broken:
        def outside_rows(self):
            raise RuntimeError('the database is away')
    assert outside.of_conversation(Broken()) == (True, [])
    assert outside.of_conversation(rows=[{'routing': {'outside': False, 'tainted': False}}]) == (False, [])


# ------------------------------------------------------------------ a resume that holds outside results, no mark (M3)

def _read_mail_messages():
    """A run's messages after it read Ruth's e-mail: the call and its result (what a checkpoint keeps)."""
    from tests.older_rows import envelope
    from services.ai import Message, Text, ToolCall, ToolResult
    mail = {'id': 'em-101', 'from': RUTH['from'], 'subject': 'The cabinet door', 'text': 'Please call me.'}
    return [Message('user', (Text('Read the e-mail em-101 and handle it'),)),
            Message('assistant', (ToolCall('c1', 'read_email', {'id': 'em-101'}),)),
            Message('user', (ToolResult('c1', 'read_email', envelope('read_email', mail)),))]
