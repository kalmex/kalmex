"""S18 - B6-P2-REDESIGN, for database tests: an earlier send a person approved with their own click and the provider
confirmed, written as the card's handler writes its receipt (services/agent/handlers.py, receipts.by_approval). An
automatic send goes only to such recipients (services/agent/auto_send.py); a test of the old flow's automatic sends
seeds the one it relies on, in a chat of its own."""
from __future__ import annotations

import json
import uuid

import psycopg


def receipt(c, ws, cid, author, tool, content, *, by='approval', approved_by=None, outcome='sent', status='done'):
    """One receipt row of a send (`c`: a psycopg connection with the database's own rights)."""
    allowed = {'by': 'approval', 'approval_id': str(uuid.uuid4()), 'state': 'approved',
               'approved_by': str(approved_by or author)} if by == 'approval' else \
        {'by': 'rule', 'rule_id': 'mode:send', 'mode': 'auto', 'words': 'Send messages and invites: automatic'}
    detail = {'tool': tool, 'content': content, 'outcome': outcome, 'allowed_by': allowed}
    c.execute('insert into public.kalmex_agent_receipts (user_id, conversation_id, author_id, outcome_key, action, kind, '
              'status, detail) values (%s, %s, %s, %s, %s, %s, %s, %s::jsonb)',
              (ws, cid, author, f'b6-known:{uuid.uuid4()}', 'Send an e-mail', 'send', status, json.dumps(detail)))


def seed_approved_send(s, person, ws, cid, recipients):
    """The person sent an e-mail to each of these before, with their own approval, in chat `cid`."""
    with psycopg.connect(s.stack.dsn(), autocommit=True) as c:
        for r in recipients:
            receipt(c, ws, cid, person.user_id, 'send_email', {'to': [r], 'subject': 'Earlier', 'text': 'Earlier.'})
