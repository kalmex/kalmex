"""Recorded reads only, including on replay and in shared results."""
import json
from types import SimpleNamespace

from services.brain import search_proof as proof
from tests.older_rows import envelope
from services.brain.record import DbRecord


def test_shared_never_carries_mail_or_file(monkeypatch):
    from services import chat_history
    monkeypatch.setattr(chat_history, '_cost_of', lambda *args: {})
    brief = {'search_proof': [{'query': 'paper', 'pages': [
        {'url': 'https://example.org/p', 'title': 'Paper', 'mail': 'private subject'}]},
        {'mail': 'private subject'}, {'file': 'private.pdf'}]}
    row = {'inputs': {'brief': brief}, 'shared_at': 'today', 'author_id': 'a'}
    for person in ['a', 'b']:
        result = chat_history._result(None, 'ws', row, person, True)
        assert 'private' not in json.dumps(result)
        assert result['search_proof'][0]['pages'][0]['title'] == 'Paper'


def test_private_read_requires_current_account(monkeypatch):
    from services.connectors import google_tools, use
    from services import vault
    monkeypatch.setattr(vault, 'seal_resume', lambda *args: {'sealed': args[-1]})
    monkeypatch.setattr(vault, 'open_resume', lambda *args: args[-1]['sealed'])
    ctx = SimpleNamespace(workspace_id='ws', person_id='a', turn_id='r', conversation_id='c')
    row, = proof.private(ctx, {'message': {'id': 'box:abc', 'subject': 'Private', 'mailbox': 'a@example.org'}})
    monkeypatch.setattr(google_tools, 'connections', lambda *args: [{'id': 'box'}])
    monkeypatch.setattr(use, 'state', lambda *args: 'connected')
    assert proof.visible(ctx, row)[0]['title'] == 'Private'
    # a long list in a script of several bytes a character is several rows, each short enough for one line of the chat
    many = proof.private(ctx, {'messages': [{'id': f'box:{n}', 'subject': '报警' * 150} for n in range(50)]})
    assert len(many) > 1 and all(len(json.dumps(r)) < 6200 for r in many)
    assert sum(len(proof.visible(ctx, r)) for r in many) == 50
    monkeypatch.setattr(google_tools, 'connections', lambda *args: [{'id': 'other'}])
    assert not proof.visible(ctx, row)
    monkeypatch.setattr(google_tools, 'connections', lambda *args: ())
    assert not proof.visible(ctx, row)


def test_work_uses_checkpoint_results_only():
    result = {'searched': True, 'query': 'prices', 'results': [{'url': 'https://example.org', 'title': 'Price'}]}
    cp = {'research': [result], 'messages': [{'parts': [
        {'t': 'text', 'text': 'I searched for invented'},
        {'t': 'result', 'name': 'browse_page', 'content': envelope('browse_page', {'url': 'https://example.org/'})}
    ]}]}
    rows = proof.work(cp, None)
    assert len(rows) == 2 and rows[0]['query'] == 'prices'
    assert rows[1]['read'] == rows[0]['pages'][0]['url']
    assert 'invented' not in json.dumps(rows)


def test_large_search_chunks_and_unsafe_titles():
    pages = [{'title': '<img>\n' + 'z' * 300, 'url': f'https://example.org/{i}'} for i in range(40)]
    pages += [{'url': 'javascript:alert(1)'}, {'url': 'https://a:b@example.org'}]
    rows = proof.search('example', pages)
    assert len(rows['pages']) == 40
    chunks = list(proof.chunks([rows]))
    assert len(chunks) > 1
    assert all(len(json.dumps(c).encode()) < 7000 for c in chunks)
    assert sum(len(c['pages']) for c in chunks) == 40
    assert '\n' not in rows['pages'][0]['title']
    assert proof.search('empty', []) == {'query': 'empty', 'pages': []}


def test_reader_loses_access_before_open(monkeypatch):
    from services import vault
    from services.connectors import google_tools, use

    class Query:
        def __getattr__(self, _):
            return lambda *args: self

    record = DbRecord(Query(), 'ws', 'chat')
    monkeypatch.setattr(vault, 'open_resume', lambda *args: {'owner': 'one', 'items': [
        {'kind': 'calendar', 'id': 'box:123', 'title': 'Team meeting'}]})
    monkeypatch.setattr(use, 'state', lambda *args: 'connected')
    monkeypatch.setattr(google_tools, 'connections', lambda *args: [{'id': 'box', 'account_name': 'one@example.org'}])
    record._rows = lambda _: [{'type': 'lookup.done', 'data': {'asked': {'proof': {'sealed': 'opaque'}}}}]
    assert not proof.private_for(record, 'request', 'other')
    assert proof.private_for(record, 'request', 'one')[0]['title'] == 'Team meeting'
    monkeypatch.setattr(google_tools, 'connections', lambda *args: [])
    assert not proof.private_for(record, 'request', 'one')


def rows_of(found):
    """Each source once, what was opened before what was only listed."""
    opened, listed = {}, {}
    for row in found:
        if url := row.get('read') or row.get('kind') and row.get('url'):
            opened[url] = {'title': row.get('title') or '', 'read': True}
        for page in row.get('pages') or ():
            listed.setdefault(page['url'], {'title': page.get('title') or '', 'read': False})
    return [*opened.values(), *(v for k, v in listed.items() if k not in opened)]


def test_what_an_unfinished_work_found_is_its_own_readers(monkeypatch):
    """A stopped work's list comes from its saved state: pages for whoever may read the chat, a mail only for its owner,
    nothing for a forgotten work, another chat, or one that finished (that one's answer holds its sources)."""
    from services import vault
    from services.brain import model_feed
    from services.connectors import google_tools, use
    result = {'searched': True, 'query': 'prices', 'results': [{'url': 'https://example.org/a', 'title': 'A'},
                                                              {'url': 'https://example.org/b', 'title': 'B'}]}
    state = {'research': [result], 'messages': [{'parts': [
        {'t': 'result', 'name': 'browse_page', 'content': envelope('browse_page', {'url': 'https://example.org/b', 'title': 'B'})},
        {'t': 'result', 'name': 'read_email', 'content': envelope('read_email', {'message': {'id': 'box:abc', 'subject': 'Offer'}})}]}]}
    monkeypatch.setattr(vault, 'seal_resume', lambda *args: {'sealed': args[-1]})
    monkeypatch.setattr(vault, 'open_resume', lambda *args: args[-1]['sealed'])
    monkeypatch.setattr(google_tools, 'connections', lambda *args: [{'id': 'box'}])
    monkeypatch.setattr(use, 'state', lambda *args: 'connected')
    hidden = set()
    monkeypatch.setattr(model_feed, 'visible_ids', lambda client, ws, kind, ids: set(ids) - hidden)
    item = {'id': 'w', 'request_id': 'r', 'conversation_id': 'c', 'author_id': 'a', 'state': 'stopped', 'reason_code': None,
            'checkpoint': {'sealed': state}}

    class Table:
        def __init__(self):
            self.rows = [item]

        def eq(self, key, value):
            self.rows = [r for r in self.rows if key == 'user_id' or str(r[key]) == value]
            return self

        def in_(self, key, values):
            self.rows = [r for r in self.rows if r[key] in values]
            return self

        def __getattr__(self, name):
            return lambda *a, **k: self

        def execute(self):
            return SimpleNamespace(data=self.rows)
    client = SimpleNamespace(table=lambda name: Table())
    find = lambda person='a', **kw: proof.unfinished(client, 'ws', person, **{'request': 'r', **kw})  # noqa: E731
    own = rows_of(find())
    assert [(x['title'], x['read']) for x in own] == [('B', True), ('Offer', True), ('A', False)]
    assert 'Offer' not in json.dumps(find('b')) and [x['title'] for x in rows_of(find('b'))] == ['B', 'A']
    assert find(chat='another') == []
    hidden.add('w')
    assert find() == []
    hidden.clear()
    item['reason_code'] = 'forgotten'
    assert find() == []
    item.update(reason_code=None, state='done')
    assert find() == []
