"""S18.376 point 6 (owner, 17 Dec: "Yes, with a card"): saving in a message that carries a picture.

Two marks, never a weaker `tainted`: the pictures the person attached (`picture_input`) and any other outside content
(`tainted`). A record act is proposed (and then waits for its card, whatever "Always allow" says); `remember` keeps only
what the person typed; a mail or page read in the same turn blocks as before; forget is unchanged. The scripted model;
the card and the table are proven on a real database in db/tests/test_chat_picture_acts_db.py."""
from __future__ import annotations

import json


from services import chat_pictures
from services.stated_facts import chat as facts_chat
from tests.b5_support import run
from tests.test_chat_pictures import picture_message

CARD = {'name': 'Dana Levi', 'company': 'Levi Bakery', 'phone': '050-111-2222', 'email': 'dana@levi.example'}


def send(w, words, **kw):
    rid, _ = picture_message(w, words=words, **kw)
    run(w.send(words, rid=rid))
    return rid


def routing(w, rid):
    return w.record.request(rid)['routing']


def test_the_card_names_the_picture_it_was_prepared_from():
    from services.agent import outside
    read, seen = outside.of_conversation(rows=[{'routing': {'tainted': False, 'outside': True, 'picture_input': True}}])
    assert read is True and seen == [{'source': outside.ORIGINS['picture_label'], 'from': ''}]
    assert outside.of_conversation(rows=[{'routing': {'tainted': False, 'outside': True}}]) == (True, [])


def kept_calls(monkeypatch):
    calls = []

    async def store(client, ws, person, rid, message, args, **_kw):
        calls.append(args)
        return json.dumps({'saved': True, 'id': 'aaaa1111', 'note': 'Kept.'})
    monkeypatch.setattr(facts_chat, 'remember', store)
    return calls


def test_typed_value_reads_only_the_persons_words():
    assert chat_pictures.typed_value('Remember that I am 32 years old', {'value': '32 years old'})
    assert not chat_pictures.typed_value('Remember this', {'value': '4471-22'})
    assert not chat_pictures.typed_value('Remember this', {'value': ''})
