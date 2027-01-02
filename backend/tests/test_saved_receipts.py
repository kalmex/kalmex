"""A list of many shows a saved line without where to find the thing."""
from services.agent import saved
from services.brain.words import words
from services.registry.reads import _action_row


def test_a_stored_saved_line_loses_its_place_in_a_list():
    for name in ('create_task', 'save_customer', 'add_calendar_block'):
        line = 'Order sheets, Monday 28 Dec. ' + words('work.where.' + name)
        assert saved.what_only(line) == 'Order sheets, Monday 28 Dec.'
        row = _action_row({'src': 'receipt', 'kind': 'record', 'status': 'done', 'detail': {'outcome': 'done'}, 'words': True, 'summary': line}, 'p')
        assert row['title'] == 'Order sheets, Monday 28 Dec.'
    assert saved.what_only('Ordered. It is there.') == 'Ordered. It is there.' and saved.what_only(None) == ''
