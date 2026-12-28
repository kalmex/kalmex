"""One waiting security mail and the worker that sends it, for tests of what a mail says and how it travels.
The queue itself (tries, addresses, links) is proven on the real database: db/tests/test_account_mail_and_undo.py."""
import json
import os
import uuid
from pathlib import Path
from unittest.mock import patch

from services import account_security

PERSON = '00000000-0000-0000-0000-000000000098'


class Waiting:
    """The database functions the worker calls, over a list of rows."""

    def __init__(self, rows, table=None, link=True):
        self.rows, self.done, self.link, self._table = list(rows), [], link, table

    def rpc(self, name, params):
        data = {'kalmex_account_mail_take': lambda: [self.rows.pop(0)] if self.rows else [],
                'kalmex_account_mail_link': lambda: self.link,
                'kalmex_account_mail_done': lambda: self.done.append(params['p_mail']) or True}[name]()
        return type('Call', (), {'execute': lambda call: type('Answer', (), {'data': data})()})()

    def table(self, name):
        if self._table is None:
            raise RuntimeError('no table in this test')
        return self._table(name)


def send(kind, to='person@example.test', *, tries=1, linked=True, table=None, **details) -> Waiting:
    """Let the worker send one mail; the answer says whether the row is gone (`done`)."""
    row = {'id': str(uuid.uuid4()), 'person_id': PERSON, 'kind': kind, 'sent_to': to, 'tries': tries,
           'alert_id': str(uuid.uuid4()) if linked else None, 'details': details}
    db = Waiting([row], table=table)
    with patch('services.supabase_client.get_supabase', lambda: db), patch.dict(os.environ, KALMEX_LINK_SECRET='test-link-secret'):
        account_security.send_due_mails()
    return db


def captured(kind, to='person@example.test', **kw) -> dict:
    """The mail as it left, from the test sink."""
    folder = Path(os.environ['KALMEX_MAIL_CAPTURE_DIR'])
    before = set(folder.glob('*.json'))
    send(kind, to, **kw)
    path, = set(folder.glob('*.json')) - before
    return json.loads(path.read_text(encoding='utf-8'))
