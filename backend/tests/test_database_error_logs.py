"""A database error in the logs: its code and message, never the row it was about."""
import logging
import sys

import pytest


@pytest.mark.parametrize('error', [
    {'code': '23514', 'details': 'Failing row contains (1, Dana\'s "private" note\nand more).', 'hint': None, 'message': 'violates check'},
    {'message': 'violates check', 'code': '23505', 'details': 'Key (email)=(private@example.com) already exists.', 'hint': 'private hint'},
])
def test_a_database_error_is_logged_with_its_code_and_message_never_the_row(error):
    from postgrest.exceptions import APIError
    from services import logs
    from services.background.worker import failure_text
    failed = APIError(error)
    try:
        raise failed
    except APIError:
        record = logging.LogRecord('kalmex.errors', logging.ERROR, __file__, 1, 'unhandled: %s', (failed,), sys.exc_info())
    texts = [failure_text(failed), logs.JsonFormatter().format(record), logs.EuCopyFormatter().format(record),
             logs.clean(str(failed)[:90])]                      # cut short by its caller: the open end goes too
    for text in texts:
        assert 'private' not in text and 'Dana' not in text, text
    assert all(error['code'] in text and 'violates check' in text for text in texts[:3])
