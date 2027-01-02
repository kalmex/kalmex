"""Whose eyes a chat is read with, on the real database: its history is read with the person's own token. Fakes only: no provider, no model, no network."""
from __future__ import annotations


from db.tests.test_request_record import db, new_chat, team  # noqa: F401


def test_the_role_reads_access_only_with_the_persons_token(monkeypatch, request):
    """The request names its author and the chat history is read with that person's own token."""
    from db.tests.test_conversation_db import ConversationModel, outcome_block, post, ended
    from db.tests.chat_stream_fakes import business_with_a_key
    from db.tests import chat_fakes
    from db.tests.chat_record_helpers import api, new_chat as new_chat_route
    s = request.getfixturevalue('app_stack')
    from services.brain.record import DbRecord
    owner, ws = business_with_a_key(s, 'Access token business')
    model = ConversationModel()
    model.front = lambda call: outcome_block('answer', say='Hello there. Good to see you.')
    seen = []
    begin, history = DbRecord.front_begin, DbRecord.chat_rows

    def before(self, *args, **kw):
        seen.append(('begin', kw.get('person') == owner.user_id and self.workspace_id == ws))
        return begin(self, *args, **kw)

    def read(self, *args, **kw):
        token = getattr(self.client, 'access_token', None)
        seen.append(('history', bool(token) and token == owner.token and self.workspace_id == ws))
        return history(self, *args, **kw)

    monkeypatch.setattr(DbRecord, 'front_begin', before)
    monkeypatch.setattr(DbRecord, 'chat_rows', read)
    with model.installed():
        server = chat_fakes.serve(s.main.app)
        try:
            import httpx
            w = {'s': s, 'api': httpx.Client(base_url=server.url, timeout=60), 'ws': ws, 'owner': owner, 'model': model}
            cid = new_chat_route(w)
            rid, r, _ = post(w, cid, 'Hi')
            assert r.status_code == 202, r.text
            ended(w, rid)
            assert api(w, 'POST', f'/brain/v2/chats/{cid}/warm').status_code == 204
        finally:
            server.stop()
    assert set(seen) == {('begin', True), ('history', True)}
