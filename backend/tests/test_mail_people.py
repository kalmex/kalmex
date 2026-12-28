"""One mail with a header made to break the reader costs only itself (services/mail_people.py)."""
import ast
import base64
from pathlib import Path

import pytest

from services import mail_people
from services.connectors import gmail
from services.mind import mail

SERVICES = Path(mail_people.__file__).parent
EVIL = [':@' * 990, 'a:' * 2000, 'a:@' * 2000, ':@' * 50000]


@pytest.mark.parametrize('header', EVIL, ids=range(len(EVIL)))
def test_a_header_that_can_not_be_read_names_nobody(header):
    assert mail_people.getaddresses([header]) == [('', '')] and mail_people.parseaddr(header) == ('', '')
    assert mail._header(header) == [] and mail._from(header) == [] and '@' not in mail.writer(header)


@pytest.mark.parametrize('field', ['To', 'Cc', 'Subject', 'Content-Type', 'Content-Disposition', 'Message-ID'])
@pytest.mark.parametrize('text', ['(' * 3000, ':@' * 990, 'a:' * 3000], ids=['brackets', 'routes', 'groups'])
def test_a_whole_mail_with_such_a_header_is_not_read_and_breaks_nothing(field, text):
    raw = base64.urlsafe_b64encode(f'{field}: {text}\r\n\r\nhi'.encode()).decode()
    gmail._parsed(raw)
    assert gmail._owned_draft(raw) is False


def test_real_headers_read_as_before():
    assert mail_people.getaddresses(['"Cohen, Dana" <dana@y.example>, sales@x.example']) == [('Cohen, Dana', 'dana@y.example'), ('', 'sales@x.example')]
    many = ', '.join(f'P{n} <p{n}@x.example>' for n in range(3000))
    assert len(mail_people.getaddresses([many])) == 3000


def test_nobody_reads_people_past_it():
    past = [str(p.relative_to(SERVICES)) for p in SERVICES.rglob('*.py') if p.name != 'mail_people.py'
            for n in ast.walk(ast.parse(p.read_text(encoding='utf-8')))
            if isinstance(n, ast.ImportFrom) and n.module == 'email.utils' and {a.name for a in n.names} & {'getaddresses', 'parseaddr'}]
    assert not past
