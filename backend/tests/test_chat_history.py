"""Chat history: how a stored turn becomes messages, the paging cursor, and the stale rule.

The database parts (row rules, saved results, the 5,000-message history, retries) run against a
real database in db/tests/test_chat_history.py and db/tests/test_chat_history_isolation.py.
"""
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch
from uuid import uuid4

from services import chat_history as history

ME = str(uuid4())


def turn(status='done', *, author=ME, age=0, **extra):
    stamp = (datetime.now(timezone.utc) - timedelta(seconds=age)).isoformat()
    return {'id': str(uuid4()), 'author_id': author, 'message': 'How did the week go?', 'reply': 'Well.',
            'status': status, 'metrics': {'model': 'm', 'estimated_cost_usd': 0.002}, 'created_at': stamp,
            'retried_by': None, **extra}


class MessagesTests(unittest.TestCase):
    def test_a_finished_turn_is_the_message_and_its_answer(self):
        out = history.messages_of(turn(), ME, True)
        self.assertEqual([m['role'] for m in out], ['user', 'assistant'])
        self.assertTrue(out[1]['complete'])
        self.assertEqual(out[1]['model'], 'm')
        self.assertTrue(out[0]['mine'])

    def test_a_saved_reply_returns_only_its_routing_and_stages(self):
        figures = {'routing': {'used': 'a@low'}, 'stages': {'total_ms': 900, 'absent': {}}, 'records': [{'data': 'private'}],
                   'tools': ['x']}
        reply = history.messages_of(turn(metrics=figures), ME, True)[1]
        self.assertEqual(reply['metrics'], {'routing': {'used': 'a@low'}, 'stages': {'total_ms': 900, 'absent': {}}})

    def test_an_older_reply_without_the_records_returns_none(self):
        self.assertEqual(history.messages_of(turn(), ME, True)[1]['metrics'], {})

    def test_a_failed_reply_is_never_an_answer_and_only_its_author_may_retry(self):
        t = turn('failed', reply='This reply did not finish.')
        mine = history.messages_of(t, ME, True)
        self.assertEqual(mine[1]['role'], 'error')
        self.assertFalse(mine[1]['complete'])
        self.assertTrue(mine[1]['can_retry'])
        other = history.messages_of(t, str(uuid4()), False)
        self.assertFalse(other[1]['can_retry'])
        retried = history.messages_of({**t, 'retried_by': str(uuid4())}, ME, True)
        self.assertFalse(retried[1]['can_retry'])

    def test_a_reply_being_written_shows_no_answer(self):
        out = history.messages_of(turn('working', reply='half of a rep'), ME, True)
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0]['pending'])
        self.assertFalse(out[0]['can_retry'])

    def test_a_reply_stuck_past_the_stale_limit_has_stopped_and_offers_retry(self):
        out = history.messages_of(turn('working', age=history.STALE_SECONDS + 5), ME, True)
        self.assertEqual(out[0]['state'], 'stopped')
        self.assertTrue(out[0]['can_retry'])
        self.assertEqual(len(out), 1, 'no reply message: the stored count stays turns + ended turns')

    def test_this_process_knows_a_failure_it_could_not_save_and_a_reply_it_is_writing(self):
        t = turn('working')
        history.note_unsaved_failure(t['id'])
        try:
            self.assertEqual(history.turn_state(t), 'stopped')
        finally:
            history._unsaved_failures.pop(t['id'], None)
        old = turn('working', age=history.STALE_SECONDS + 60)
        with history.answering(old['id']):
            self.assertEqual(history.turn_state(old), 'working')
        self.assertEqual(history.turn_state(old), 'stopped')


class CursorTests(unittest.TestCase):
    def test_round_trip_and_bad_input(self):
        stamp, tid = '2026-10-17T09:00:00.123456+00:00', str(uuid4())
        self.assertEqual(history.decode_cursor(history.encode_cursor(stamp, tid)), (stamp, tid))
        for bad in ('', 'not-a-cursor', history.encode_cursor('yesterday', tid), history.encode_cursor(stamp, 'x')):
            with self.assertRaises(ValueError):
                history.decode_cursor(bad)


class PageTests(unittest.TestCase):
    def test_a_page_asks_for_one_more_row_to_know_where_it_ends(self):
        rows = [turn(age=i) for i in range(4)]
        client = Mock()
        directory = Mock()
        directory.execute.return_value.data = [{'id': 'c', 'author_id': ME}]
        q = client.table.return_value.select.return_value
        q.eq.return_value.eq.return_value.limit.return_value = directory
        page = q.eq.return_value.eq.return_value.order.return_value.order.return_value.limit
        page.return_value.execute.return_value.data = rows
        with patch.object(history, 'thread_row', return_value={'id': 'c', 'author_id': ME}), \
             patch.object(history, 'stored_message_count', return_value=8):
            out = history.messages_page(client, 'ws', ME, str(uuid4()), limit=3)
        page.assert_called_with(4)
        self.assertEqual(out['turns'], 3)
        self.assertIsNotNone(out['next_before'])
        self.assertEqual(out['message_count'], 8)
        times = [m['created_at'] for m in out['messages'] if m['role'] == 'user']
        self.assertEqual(times, sorted(times), 'a page reads oldest to newest')


def test_a_cut_title_ends_at_a_word_with_dots():
    """S14 round 6: the database cuts a chat's title at 90 letters, inside a word; the lists end it at a word."""
    from services.chat_history import shown_title
    long = 'Which tile collections sold best this autumn compared with the spring, and which ones should we sol'
    assert len(long[:90]) == 90
    got = shown_title(long[:90], first_message=long)
    assert got.endswith('...') and not got.endswith(' ...')
    assert got[:-3] == long[:90].rsplit(' ', 1)[0]
    assert shown_title('How did sales go?') == 'How did sales go?'
    assert shown_title('') == ''
    # round 7: only a title the database cut; a named title or one of another length stays whole
    assert shown_title(long[:90], True) == long[:90]
    assert shown_title(long[:89]) == long[:89]
    assert shown_title(long[:95]) == long[:95]
    assert shown_title(long[:90], first_message=long[:90]) == long[:90]
    assert shown_title(long[:90]) == long[:90]
    assert shown_title(long[:90], first_message='another message ' * 10) == long[:90]


def test_result_list_is_bounded_plain_answer_text_with_unchanged_paging():
    from services.result_preview import summary
    answer = '# **Sales**\n\n| Item | Total |\n|---|---|\n| A | 12 |\n> *Good*\n- [Source](https://example.test)\n```python\nvalue = 12\n```'
    assert summary(answer)['report_title'] == 'Sales'
    assert not any(mark in summary(answer)['preview'] for mark in '#*`_|>')
    assert len(summary('word ' * 1000)['preview']) == 240
    assert summary('No heading')['report_title'] == ''
    assert summary('```python\n# comment\n```\n## Report')['report_title'] == 'Report'
    assert summary('Before\n---\n* * *\nAfter')['preview'] == 'Before After'
    client = Mock()
    query = client.table.return_value
    query.select.return_value.eq.return_value.order.return_value.order.return_value.range.return_value.execute.return_value.data = [
        {'id': str(i), 'answer': answer, 'title': 'RAW INSTRUCTIONS', 'conversation_title': None} for i in range(21)]
    page = history.list_results(client, 'workspace', ME)
    assert len(page['results']) == 20 and page['next_offset'] == 20
    assert page['results'][0]['preview'] == summary(answer)['preview']
    assert 'answer' not in page['results'][0]
    assert 'RAW INSTRUCTIONS' not in page['results'][0]['preview']
    client.table.assert_called_once_with('kalmex_result_list')
    query.select.return_value.eq.assert_called_once_with('user_id', 'workspace')
    query.select.return_value.eq.return_value.order.return_value.order.return_value.range.assert_called_once_with(0, 20)


def test_headingless_result_never_uses_job_instructions_for_display_text():
    instructions = 'RAW INSTRUCTIONS: inspect private customer records and prepare a report'
    for answer, preview in [('Sales increased by twelve percent.', 'Sales increased by twelve percent.'), ('', '')]:
        client = Mock()
        query = client.table.return_value
        query.select.return_value.eq.return_value.order.return_value.order.return_value.range.return_value.execute.return_value.data = [
            {'id': 'headingless', 'answer': answer, 'title': instructions, 'conversation_title': None}]
        item = history.list_results(client, 'workspace', ME)['results'][0]
        assert item['report_title'] == ''
        assert item['preview'] == preview
        assert 'answer' not in item


def test_slow_title_source_keeps_recorded_title_and_propagates_refusals():
    import httpx
    row = {'id': 'chat', 'title': 'x' * history.TITLE_CUT, 'author_id': ME}
    with patch.object(history, '_chat_page', return_value=[row]), patch.object(history, '_title_sources') as sources:
        sources.side_effect = httpx.ReadTimeout('lost')
        assert history.list_threads(None, 'workspace', ME)['threads'][0]['title'] == row['title']
        sources.side_effect = PermissionError()
        with unittest.TestCase().assertRaises(PermissionError):
            history.list_threads(None, 'workspace', ME)


def test_a_database_too_slow_to_check_the_titles_still_lists_the_chats():
    """The title taken from a message is left out until it may be shown; one the person typed stays. A refusal of the
    database is never turned into a list."""
    import httpx
    import pytest
    rows = [{'id': 'a', 'title': 'The vault code is 7', 'title_source_turn_id': 't1'},
            {'id': 'b', 'title': 'My own name', 'title_custom': True, 'title_source_turn_id': 't2'}]

    class Client:
        def __init__(self, error):
            self.error = error

        def rpc(self, *_):
            return self

        def execute(self):
            raise self.error
    got = history._titles_shown(Client(httpx.ReadTimeout('slow')), 'ws', rows)
    assert [r['title'] for r in got] == ['', 'My own name'] and history._thread(got[0], None)['title'] == 'New chat'
    with pytest.raises(PermissionError):
        history._titles_shown(Client(PermissionError('refused')), 'ws', rows)
